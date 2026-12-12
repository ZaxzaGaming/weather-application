#!/usr/bin/env python3
"""Build and safely switch Weather Operations Dashboard release packages."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import stat
import sys
import time
import uuid
import zipfile
from pathlib import Path, PurePosixPath


PACKAGE_FORMAT_VERSION = 1
RELEASE_MARKER = ".weather-release.json"
LOCK_FILE = ".launcher.lock"
MAX_PACKAGE_BYTES = 256 * 1024 * 1024
MAX_FILE_BYTES = 64 * 1024 * 1024
ROOT = Path(__file__).resolve().parent

# Deliberately explicit: new runtime files must be reviewed before they ship.
PACKAGE_FILES = (
    "access_control.py",
    "app-version.js",
    "app-version.json",
    "app.js",
    "app_paths.py",
    "configure_windows_startup.ps1",
    "configure_ldaps.py",
    "deployment_check.py",
    "directory_auth.py",
    "favicon.svg",
    "history.html",
    "history.js",
    "history_collector.py",
    "history_store.py",
    "index.html",
    "install_weather_app.ps1",
    "launcher.py",
    "launch_installed_app.vbs",
    "live_collector.py",
    "login.html",
    "login.js",
    "maintenance.py",
    "preferences.html",
    "preferences.js",
    "recovery.py",
    "RELEASE_GUIDE.md",
    "release_tool.py",
    "reports.html",
    "reports.js",
    "requirements-ldaps.txt",
    "run_windows_startup.ps1",
    "runtime_lock.py",
    "settings.html",
    "simulator.py",
    "simulator_collection_loop.py",
    "simulator_supervisor.py",
    "speed-units.js",
    "startup_security.ps1",
    "station_config.py",
    "style.css",
    "theme.js",
    "uninstall_weather_app.ps1",
    "USER_MANUAL.md",
    "USER_MANUAL.pdf",
    "user_profiles.py",
    "users.html",
    "users.js",
    "weather-app.ico",
    "weather_server.py",
)


class ReleaseError(RuntimeError):
    """A package or installation failed a safety check."""


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _version_from_source(source_root: Path) -> str:
    try:
        value = json.loads((source_root / "app-version.json").read_text(encoding="utf-8"))
        version = value["version"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ReleaseError("app-version.json must contain a version string") from error
    if not isinstance(version, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}", version):
        raise ReleaseError("app-version.json contains an invalid version")
    return version


def _safe_archive_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ReleaseError("Package contains an invalid path")
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value or any(part in ("", ".", "..") for part in path.parts):
        raise ReleaseError(f"Package path escapes the installation directory: {value!r}")
    if value not in PACKAGE_FILES:
        raise ReleaseError(f"Package contains a file not in the source allowlist: {value!r}")
    return path


def _manifest_for_files(source_root: Path, files: tuple[str, ...]) -> dict:
    if len(set(files)) != len(files):
        raise ReleaseError("The package allowlist contains duplicate paths")
    if set(files) - set(PACKAGE_FILES):
        raise ReleaseError("The package allowlist contains unapproved paths")
    entries = []
    total = 0
    for relative in sorted(files):
        path = _safe_archive_path(relative)
        candidate = source_root.joinpath(*path.parts)
        if candidate.is_symlink() or not candidate.is_file():
            raise ReleaseError(f"Required release file is missing or is a symlink: {relative}")
        size = candidate.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ReleaseError(f"Release file exceeds size limit: {relative}")
        total += size
        entries.append({"path": relative, "size": size, "sha256": _sha256_file(candidate)})
    if not entries or total > MAX_PACKAGE_BYTES:
        raise ReleaseError("The release package is empty or exceeds its size limit")
    return {
        "formatVersion": PACKAGE_FORMAT_VERSION,
        "version": _version_from_source(source_root),
        "files": entries,
    }


def build_package(output: Path, source_root: Path = ROOT, files: tuple[str, ...] = PACKAGE_FILES) -> dict:
    """Build deterministic ZIP from the reviewed allowlist and return its manifest."""
    output = Path(output).expanduser().resolve()
    source_root = Path(source_root).resolve()
    if output == source_root or source_root in output.parents:
        raise ReleaseError("Package output must not be written inside the source tree")
    manifest = _manifest_for_files(source_root, files)
    output.parent.mkdir(parents=True, exist_ok=True)
    partial = output.with_name(output.name + ".partial")
    if partial.exists():
        raise ReleaseError(f"Refusing to overwrite an existing partial package: {partial}")
    try:
        with zipfile.ZipFile(partial, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for entry in manifest["files"]:
                info = zipfile.ZipInfo(entry["path"], date_time=(2020, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                archive.writestr(info, source_root.joinpath(*PurePosixPath(entry["path"]).parts).read_bytes())
            info = zipfile.ZipInfo("manifest.json", date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(
                info,
                (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            )
        os.replace(partial, output)
    except Exception:
        with contextlib.suppress(FileNotFoundError):
            partial.unlink()
        raise
    return manifest


def read_package(archive_path: Path) -> tuple[dict, list[zipfile.ZipInfo]]:
    try:
        archive_path = Path(archive_path)
        if archive_path.stat().st_size > 2 * MAX_PACKAGE_BYTES:
            raise ReleaseError("Package exceeds the compressed size limit")
        archive = zipfile.ZipFile(archive_path, "r")
    except (OSError, zipfile.BadZipFile) as error:
        raise ReleaseError(f"Cannot read release package: {error}") from error
    with archive:
        infos = archive.infolist()
        if len(infos) > len(PACKAGE_FILES) + 1:
            raise ReleaseError("Package contains too many entries")
        if len({item.filename for item in infos}) != len(infos):
            raise ReleaseError("Package contains duplicate entries")
        manifest_infos = [item for item in infos if item.filename == "manifest.json"]
        if len(manifest_infos) != 1:
            raise ReleaseError("Package must contain exactly one manifest.json")
        if manifest_infos[0].file_size > 1024 * 1024:
            raise ReleaseError("Package manifest exceeds the size limit")
        try:
            manifest = json.loads(archive.read(manifest_infos[0]).decode("utf-8"))
        except (ValueError, UnicodeDecodeError, KeyError) as error:
            raise ReleaseError("Package manifest is invalid") from error
        if not isinstance(manifest, dict) or manifest.get("formatVersion") != PACKAGE_FORMAT_VERSION:
            raise ReleaseError("Unsupported package manifest format")
        version = manifest.get("version")
        if not isinstance(version, str) or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}", version):
            raise ReleaseError("Package manifest version is invalid")
        entries = manifest.get("files")
        if not isinstance(entries, list) or not entries:
            raise ReleaseError("Package manifest has no files")
        expected = {}
        total = 0
        for entry in entries:
            if not isinstance(entry, dict):
                raise ReleaseError("Package manifest file entry is invalid")
            relative = entry.get("path")
            _safe_archive_path(relative)
            size, digest = entry.get("size"), entry.get("sha256")
            if type(size) is not int or size < 0 or size > MAX_FILE_BYTES:
                raise ReleaseError(f"Invalid size for package file: {relative}")
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ReleaseError(f"Invalid SHA-256 for package file: {relative}")
            if relative in expected:
                raise ReleaseError(f"Duplicate manifest path: {relative}")
            expected[relative] = (size, digest)
            total += size
        if total > MAX_PACKAGE_BYTES:
            raise ReleaseError("Package exceeds the uncompressed size limit")
        archive_names = {item.filename for item in infos if item.filename != "manifest.json"}
        if archive_names != set(expected):
            raise ReleaseError("Package entries do not match the manifest")
        for item in infos:
            if item.filename == "manifest.json":
                continue
            mode = (item.external_attr >> 16) & 0xFFFF
            if stat.S_IFMT(mode) not in (0, stat.S_IFREG):
                raise ReleaseError(f"Package contains a non-regular file: {item.filename}")
            if item.file_size != expected[item.filename][0] or item.file_size > MAX_FILE_BYTES:
                raise ReleaseError(f"Package file size does not match manifest: {item.filename}")
            digest = hashlib.sha256()
            actual_size = 0
            with archive.open(item) as source:
                for block in iter(lambda: source.read(1024 * 1024), b""):
                    actual_size += len(block)
                    if actual_size > MAX_FILE_BYTES:
                        raise ReleaseError(f"Package file exceeds size limit: {item.filename}")
                    digest.update(block)
            if actual_size != expected[item.filename][0]:
                raise ReleaseError(f"Package file size does not match manifest: {item.filename}")
            if digest.hexdigest() != expected[item.filename][1]:
                raise ReleaseError(f"Package file hash does not match manifest: {item.filename}")
        version_file = "app-version.json"
        if version_file in expected:
            try:
                version_content = json.loads(archive.read(version_file).decode("utf-8"))
            except (ValueError, UnicodeDecodeError, KeyError) as error:
                raise ReleaseError("Package app-version.json is invalid") from error
            if not isinstance(version_content, dict) or version_content.get("version") != manifest["version"]:
                raise ReleaseError("Package manifest version does not match app-version.json")
        return manifest, infos


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _write_package_to_directory(archive_path: Path, destination: Path, manifest: dict) -> None:
    expected = {entry["path"]: entry for entry in manifest["files"]}
    with zipfile.ZipFile(archive_path, "r") as archive:
        for relative in sorted(expected):
            entry = expected[relative]
            content = archive.read(relative)
            if len(content) != entry["size"] or _sha256_bytes(content) != entry["sha256"]:
                raise ReleaseError(f"Package changed after verification: {relative}")
            target = destination.joinpath(*PurePosixPath(relative).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(content)
    marker = destination / RELEASE_MARKER
    marker.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _validate_directory(path: Path, *, allow_missing: bool = False) -> Path:
    path = Path(path).expanduser()
    if not path.is_absolute():
        raise ReleaseError(f"Installation directory must be absolute: {path}")
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    while probe != probe.parent:
        try:
            attributes = probe.lstat().st_file_attributes
        except AttributeError:
            attributes = 0
        if probe.is_symlink() or attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
            raise ReleaseError(f"Installation path contains a symlink or reparse point: {probe}")
        probe = probe.parent
    path = path.resolve(strict=False)
    if path == Path(path.anchor) or path.parent == path:
        raise ReleaseError(f"Refusing to use a filesystem root as an installation directory: {path}")
    if path.exists() and not path.is_dir():
        raise ReleaseError(f"Installation path is not a directory: {path}")
    if not allow_missing and not path.is_dir():
        raise ReleaseError(f"Installation directory does not exist: {path}")
    return path


def _remove_stage(stage: Path, manifest: dict) -> None:
    known_files = [entry["path"] for entry in manifest["files"]]
    known_files.append(RELEASE_MARKER)
    for relative in known_files:
        target = stage.joinpath(*PurePosixPath(relative).parts)
        if target.is_file() and not target.is_symlink():
            target.unlink()
    if stage.exists():
        for directory in sorted(
            (path for path in stage.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            with contextlib.suppress(OSError):
                directory.rmdir()
        with contextlib.suppress(OSError):
            stage.rmdir()


def _read_install_marker(program_dir: Path) -> dict:
    marker_path = program_dir / RELEASE_MARKER
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReleaseError(f"Existing directory is not a managed Weather installation: {program_dir}") from error
    if not isinstance(marker, dict) or marker.get("formatVersion") != PACKAGE_FORMAT_VERSION:
        raise ReleaseError(f"Unsupported or malformed installed release marker: {marker_path}")
    files = marker.get("files")
    if not isinstance(files, list) or not files:
        raise ReleaseError("Installed release marker does not list managed files")
    expected = {entry.get("path") for entry in files if isinstance(entry, dict)}
    if len(expected) != len(files) or not expected:
        raise ReleaseError("Installed release marker contains invalid paths")
    for entry in files:
        relative = entry.get("path")
        _safe_archive_path(relative)
        candidate = program_dir.joinpath(*PurePosixPath(relative).parts)
        if candidate.is_symlink() or not candidate.is_file():
            raise ReleaseError(f"Managed installation file is missing or unsafe: {relative}")
        if type(entry.get("size")) is not int or entry["size"] != candidate.stat().st_size:
            raise ReleaseError(f"Managed installation size does not match marker: {relative}")
        if not isinstance(entry.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]):
            raise ReleaseError(f"Managed installation hash is invalid: {relative}")
        if _sha256_file(candidate) != entry["sha256"]:
            raise ReleaseError(f"Managed installation file has changed: {relative}")
    allowed = expected | {RELEASE_MARKER, LOCK_FILE}
    for item in program_dir.rglob("*"):
        relative = item.relative_to(program_dir).as_posix()
        if item.is_symlink():
            raise ReleaseError(f"Managed installation contains a symlink: {relative}")
        if item.is_dir():
            raise ReleaseError(f"Managed installation contains an unknown directory: {relative}")
        if item.is_file() and relative not in allowed:
            raise ReleaseError(f"Refusing to replace installation containing unknown file: {relative}")
    return marker


@contextlib.contextmanager
def _operational_lock_check(data_directory: Path, program_directory: Path | None = None):
    data_directory = _validate_directory(data_directory)
    try:
        from runtime_lock import locked_data

        with locked_data(data_directory):
            if program_directory is not None:
                # Transitional compatibility with the earlier program-local lock.
                legacy_lock = program_directory / LOCK_FILE
                if legacy_lock.exists():
                    with _exclusive_file_lock(legacy_lock):
                        yield
                    return
            yield
    except RuntimeError as error:
        raise ReleaseError("The Weather app is running; stop it before upgrading or uninstalling") from error


@contextlib.contextmanager
def _exclusive_file_lock(lock_path: Path):
    stream = lock_path.open("a+b")
    try:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise ReleaseError("The Weather app is running; stop it before upgrading or uninstalling") from error
        yield
    finally:
        try:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        stream.close()


def _choose_rollback_path(program_dir: Path, requested: Path | None) -> Path:
    if requested is not None:
        rollback = _validate_directory(requested, allow_missing=True)
        if rollback.parent != program_dir.parent or rollback == program_dir:
            raise ReleaseError("Rollback directory must be a distinct sibling of ProgramDirectory")
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        rollback = program_dir.with_name(f"{program_dir.name}.rollback-{stamp}")
        if rollback.exists():
            rollback = program_dir.with_name(f"{program_dir.name}.rollback-{stamp}-{uuid.uuid4().hex[:8]}")
    if rollback.exists():
        raise ReleaseError(f"Rollback directory already exists: {rollback}")
    return rollback


def install_program(
    archive_path: Path,
    program_directory: Path,
    rollback_directory: Path | None = None,
    data_directory: Path | None = None,
) -> Path | None:
    manifest, _ = read_package(archive_path)
    program_dir = _validate_directory(program_directory, allow_missing=True)
    program_dir.parent.mkdir(parents=True, exist_ok=True)
    old_exists = program_dir.exists()
    if old_exists and any(program_dir.iterdir()):
        _read_install_marker(program_dir)
        if data_directory is None:
            raise ReleaseError("Upgrading a managed installation requires its DataDirectory lock path")
        _validate_directory(data_directory)
    rollback = _choose_rollback_path(program_dir, rollback_directory) if old_exists and any(program_dir.iterdir()) else None
    stage = program_dir.with_name(f".{program_dir.name}.stage-{uuid.uuid4().hex}")
    moved_old = False
    try:
        stage.mkdir()
        _write_package_to_directory(Path(archive_path), stage, manifest)
        if old_exists and any(program_dir.iterdir()):
            with _operational_lock_check(data_directory, program_dir):
                _read_install_marker(program_dir)
                program_dir.rename(rollback)
                moved_old = True
        elif old_exists:
            program_dir.rmdir()
        stage.rename(program_dir)
    except Exception:
        if moved_old and not program_dir.exists() and rollback.exists():
            rollback.rename(program_dir)
        raise
    finally:
        if stage.exists():
            _remove_stage(stage, manifest)
    return rollback


def rollback_program(program_directory: Path, rollback_directory: Path, data_directory: Path) -> Path:
    program_dir = _validate_directory(program_directory)
    rollback = _validate_directory(rollback_directory)
    if rollback.parent != program_dir.parent or rollback == program_dir:
        raise ReleaseError("Rollback directory must be a distinct sibling of ProgramDirectory")
    _read_install_marker(program_dir)
    _read_install_marker(rollback)
    failed_version = _choose_rollback_path(program_dir, None)
    with _operational_lock_check(data_directory, program_dir):
        _read_install_marker(program_dir)
        program_dir.rename(failed_version)
        try:
            rollback.rename(program_dir)
        except Exception:
            failed_version.rename(program_dir)
            raise
    return failed_version


def validate_install_paths(program_directory: Path, data_directory: Path) -> tuple[Path, Path]:
    program = _validate_directory(program_directory, allow_missing=True)
    data = _validate_directory(data_directory, allow_missing=True)
    if program == data or program in data.parents or data in program.parents:
        raise ReleaseError("ProgramDirectory and DataDirectory must be distinct, non-overlapping paths")
    return program, data


def validate_python_executable(python_path: Path) -> Path:
    path = Path(python_path).expanduser()
    if not path.is_absolute() or not path.is_file():
        raise ReleaseError("PythonPath must be an absolute path to a Python executable")
    normalized = str(path).casefold().replace("/", "\\")
    if "\\windowsapps\\" in normalized or "\\users\\" in normalized:
        raise ReleaseError("PythonPath must be machine-wide, not a Store alias or per-user installation")
    return path.resolve()


def _build_command(args: argparse.Namespace) -> int:
    manifest = build_package(Path(args.output), Path(args.source_root), tuple(PACKAGE_FILES))
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


def _verify_command(args: argparse.Namespace) -> int:
    manifest, _ = read_package(Path(args.package))
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


def _install_command(args: argparse.Namespace) -> int:
    rollback = install_program(
        Path(args.package),
        Path(args.program_directory),
        Path(args.rollback_directory) if args.rollback_directory else None,
        Path(args.data_directory) if args.data_directory else None,
    )
    print(f"Installed version into {Path(args.program_directory).resolve()}")
    if rollback is not None:
        print(f"Previous program files retained at {rollback}")
    return 0


def _rollback_command(args: argparse.Namespace) -> int:
    failed = rollback_program(
        Path(args.program_directory), Path(args.rollback_directory), Path(args.data_directory))
    print(f"Rollback complete. Former program files retained at {failed}")
    return 0


def _check_stopped_command(args: argparse.Namespace) -> int:
    program_dir = _validate_directory(Path(args.program_directory))
    data_dir = _validate_directory(Path(args.data_directory))
    _read_install_marker(program_dir)
    with _operational_lock_check(data_dir, program_dir):
        pass
    print("No running Weather app owns the launcher lock.")
    return 0


def _check_data_stopped_command(args: argparse.Namespace) -> int:
    data_dir = _validate_directory(Path(args.data_directory))
    with _operational_lock_check(data_dir):
        pass
    print("No running Weather app owns the data-directory launcher lock.")
    return 0


def _uninstall_command(args: argparse.Namespace) -> int:
    program_dir = _validate_directory(Path(args.program_directory))
    data_dir = _validate_directory(Path(args.data_directory))
    _read_install_marker(program_dir)
    with _operational_lock_check(data_dir, program_dir):
        marker = _read_install_marker(program_dir)
        for entry in sorted(marker["files"], key=lambda item: len(PurePosixPath(item["path"]).parts), reverse=True):
            target = program_dir.joinpath(*PurePosixPath(entry["path"]).parts)
            target.unlink()
        (program_dir / RELEASE_MARKER).unlink()
        with contextlib.suppress(OSError):
            program_dir.rmdir()
    with contextlib.suppress(FileNotFoundError):
        (program_dir / LOCK_FILE).unlink()
    with contextlib.suppress(OSError):
        program_dir.rmdir()
    print(f"Removed managed program files from {program_dir}; data and certificates were not touched.")
    return 0


def _validate_command(args: argparse.Namespace) -> int:
    program, data = validate_install_paths(Path(args.program_directory), Path(args.data_directory))
    python_path = validate_python_executable(Path(args.python_path))
    print(json.dumps({"programDirectory": str(program), "dataDirectory": str(data), "pythonPath": str(python_path)}, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="build an allowlisted ZIP release")
    build.add_argument("--output", required=True, help="output ZIP path")
    build.add_argument("--source-root", default=str(ROOT), help=argparse.SUPPRESS)
    build.set_defaults(handler=_build_command)

    verify = commands.add_parser("verify", help="verify a release ZIP and print its manifest")
    verify.add_argument("--package", required=True)
    verify.set_defaults(handler=_verify_command)

    install = commands.add_parser("install-program", help="transactionally install program files")
    install.add_argument("--package", required=True)
    install.add_argument("--program-directory", required=True)
    install.add_argument("--data-directory")
    install.add_argument("--rollback-directory")
    install.set_defaults(handler=_install_command)

    rollback = commands.add_parser("rollback", help="switch to a retained previous program directory")
    rollback.add_argument("--program-directory", required=True)
    rollback.add_argument("--rollback-directory", required=True)
    rollback.add_argument("--data-directory", required=True)
    rollback.set_defaults(handler=_rollback_command)

    check = commands.add_parser("check-stopped", help="refuse changes while the launcher lock is held")
    check.add_argument("--program-directory", required=True)
    check.add_argument("--data-directory", required=True)
    check.set_defaults(handler=_check_stopped_command)

    check_data = commands.add_parser(
        "check-data-stopped",
        help="refuse data adoption while the data-directory launcher lock is held",
    )
    check_data.add_argument("--data-directory", required=True)
    check_data.set_defaults(handler=_check_data_stopped_command)

    uninstall = commands.add_parser("uninstall-program", help="remove only managed program files")
    uninstall.add_argument("--program-directory", required=True)
    uninstall.add_argument("--data-directory", required=True)
    uninstall.set_defaults(handler=_uninstall_command)

    validate = commands.add_parser("validate-install", help="validate explicit installer paths")
    validate.add_argument("--program-directory", required=True)
    validate.add_argument("--data-directory", required=True)
    validate.add_argument("--python-path", required=True)
    validate.set_defaults(handler=_validate_command)

    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (ReleaseError, OSError, ValueError) as error:
        print(f"release_tool: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
