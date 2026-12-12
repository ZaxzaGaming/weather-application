"""Versioned full operational backups; run only while the launcher is stopped."""

import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from app_paths import DATA_VERSION
from runtime_lock import locked_data


FILES = (
    "data-format.json", "deployment.json", "users.json", "user_profiles.json",
    "station_config.json", "collector_config.json", "directory_auth.json",
    "maintenance_config.json", "maintenance_state.json", "dashboard_layout.json",
    "history_live.sqlite3", "history_simulator.sqlite3",
)
FORMAT = "weather-app-recovery"


def _checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def validate_data_version(directory):
    marker = Path(directory) / "data-format.json"
    if marker.exists() and json.loads(marker.read_text(encoding="utf-8")) != {
        "format": "weather-app-data", "version": DATA_VERSION,
    }:
        raise ValueError("Unsupported data format")


def _validate_file(path):
    if path.suffix == ".json":
        json.loads(path.read_text(encoding="utf-8"))
    elif path.suffix == ".sqlite3":
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
            if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError(f"Invalid database: {path.name}")


def backup(data_directory, output):
    directory = Path(data_directory).resolve(strict=True)
    output = Path(output).absolute()
    if output.exists():
        raise ValueError("Backup destination already exists")
    if output.is_relative_to(directory):
        raise ValueError("Store full recovery backups outside the operational data directory")
    with locked_data(directory):
        validate_data_version(directory)
        with tempfile.TemporaryDirectory(prefix="weather-recovery-", dir=output.parent) as temporary:
            staging = Path(temporary)
            manifest = {
                "format": FORMAT, "version": 1, "dataVersion": DATA_VERSION,
                "createdAt": datetime.now(timezone.utc).isoformat(), "files": {},
            }
            for name in FILES:
                source = directory / name
                if not source.exists():
                    continue
                if source.is_symlink() or not source.is_file():
                    raise ValueError(f"Not a regular operational file: {name}")
                destination = staging / name
                if source.suffix == ".sqlite3":
                    with closing(sqlite3.connect(f"{source.as_uri()}?mode=ro", uri=True)) as original:
                        with closing(sqlite3.connect(destination)) as target:
                            original.backup(target)
                else:
                    destination.write_bytes(source.read_bytes())
                _validate_file(destination)
                manifest["files"][name] = _checksum(destination)
            candidate = staging / "recovery.zip"
            with zipfile.ZipFile(candidate, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                for name in manifest["files"]:
                    archive.write(staging / name, name)
            # Exclusive destination creation avoids overwriting an existing backup.
            with output.open("xb") as target, candidate.open("rb") as source:
                try:
                    shutil.copyfileobj(source, target)
                except OSError:
                    target.close()
                    output.unlink()
                    raise
    return output


def restore(data_directory, archive):
    directory = Path(data_directory).absolute()
    directory.mkdir(parents=True, exist_ok=True)
    with locked_data(directory):
        if any(path.name != ".launcher.lock" for path in directory.iterdir()):
            raise ValueError("Restore requires an empty data directory; preserve the old directory for rollback")
        with zipfile.ZipFile(archive) as source:
            names = source.namelist()
            if len(names) != len(set(names)) or set(names) - set(FILES) - {"manifest.json"}:
                raise ValueError("Unexpected or duplicate archive entries")
            if source.getinfo("manifest.json").file_size > 1024 * 1024:
                raise ValueError("Recovery manifest exceeds the safety limit")
            manifest = json.loads(source.read("manifest.json"))
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != FORMAT or manifest.get("version") != 1
                or manifest.get("dataVersion") != DATA_VERSION
                or not isinstance(manifest.get("files"), dict)
                or set(manifest["files"]) != set(names) - {"manifest.json"}
            ):
                raise ValueError("Invalid or unsupported recovery manifest")
            if sum(item.file_size for item in source.infolist()) > 32 * 1024**3:
                raise ValueError("Recovery archive exceeds the 32 GiB safety limit")
            with tempfile.TemporaryDirectory(prefix=".restore-", dir=directory) as temporary:
                staging = Path(temporary)
                for name, checksum in manifest["files"].items():
                    path = staging / name
                    with source.open(name) as original, path.open("xb") as target:
                        shutil.copyfileobj(original, target, 1024 * 1024)
                    if _checksum(path) != checksum:
                        raise ValueError(f"Recovery checksum mismatch: {name}")
                    _validate_file(path)
                validate_data_version(staging)
                installed = []
                try:
                    for name in manifest["files"]:
                        os.replace(staging / name, directory / name)
                        installed.append(directory / name)
                except OSError:
                    for path in installed:
                        path.unlink()
                    raise
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("backup", "restore"):
        command = commands.add_parser(action)
        command.add_argument("--data-directory", required=True, type=Path)
        command.add_argument("--output" if action == "backup" else "--archive", required=True, type=Path)
    args = parser.parse_args()
    result = (
        backup(args.data_directory, args.output) if args.action == "backup"
        else restore(args.data_directory, args.archive)
    )
    print(f"{args.action.capitalize()} complete: {result}")
    print("Protect backups as account data. TLS keys and external CA files must be backed up separately.")


if __name__ == "__main__":
    main()
