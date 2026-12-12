"""Build an offline x64 Windows setup wizard with a checksum-pinned Python runtime."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from release_tool import ROOT, build_package


PYTHON_VERSION = "3.13.17"
PYTHON_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/python-{PYTHON_VERSION}-amd64.zip"
# Published by python.org/ftp/python/3.13.17/windows-3.13.17.json (pythoncore-3.13-64).
PYTHON_SHA256 = "b26ca4b4ee51e157836049934d2b8eabd55939be296f3130254251b6df96ec2f"


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_archive(archive, directory):
    with zipfile.ZipFile(archive) as source:
        for entry in source.infolist():
            path = PurePosixPath(entry.filename)
            if (
                path.is_absolute() or ".." in path.parts or ":" in entry.filename
                or "\\" in entry.filename
            ):
                raise ValueError(f"Unsafe runtime/wheel path: {entry.filename}")
        source.extractall(directory)


def build(output, cache):
    if os.name != "nt":
        raise RuntimeError("The Windows .NET Framework compiler is required to build setup")
    output = Path(output).resolve()
    if output.is_relative_to(ROOT) or output.exists():
        raise ValueError("Choose a new EXE output path outside the source tree")
    cache = Path(cache).resolve()
    cache.mkdir(parents=True, exist_ok=True)
    archive = cache / f"python-{PYTHON_VERSION}-amd64.zip"
    if not archive.exists():
        candidate = archive.with_suffix(".downloading")
        try:
            with urllib.request.urlopen(PYTHON_URL, timeout=60) as source, candidate.open("xb") as target:
                shutil.copyfileobj(source, target)
            if checksum(candidate) != PYTHON_SHA256:
                raise ValueError("Official Python runtime checksum mismatch")
            candidate.replace(archive)
        finally:
            candidate.unlink(missing_ok=True)
    if checksum(archive) != PYTHON_SHA256:
        raise ValueError("Cached Python runtime checksum mismatch; remove the corrupt archive explicitly")
    wheels = cache / "wheels"
    wheels.mkdir(exist_ok=True)
    subprocess.run([
        sys.executable, "-m", "pip", "download", "--only-binary=:all:", "--no-deps", "--require-hashes",
        "--requirement", str(ROOT / "requirements-installer.txt"), "--dest", str(wheels),
    ], check=True)
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    if not compiler.is_file():
        raise RuntimeError("Install the Windows .NET Framework 4.x compiler before building")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="weather-exe-build-", dir=cache) as temporary:
        staging = Path(temporary)
        runtime = staging / "runtime"
        extract_archive(archive, runtime)
        site = runtime / "Lib" / "site-packages"
        wheel_names = ("ldap3-2.9.1-py2.py3-none-any.whl", "pyasn1-0.6.1-py3-none-any.whl")
        for name in wheel_names:
            wheel = wheels / name
            if not wheel.is_file():
                raise ValueError(f"Required approved wheel missing: {name}")
            extract_archive(wheel, site)
        subprocess.run([
            str(runtime / "python.exe"), "-B", "-c",
            "import ldap3, pyasn1, ssl, sqlite3; print('Bundled runtime and LDAP dependencies verified')",
        ], check=True)
        package = staging / "Weather.zip"
        build_package(package)
        app = staging / "app"
        extract_archive(package, app)
        shutil.copyfile(ROOT / "installer" / "setup-runtime.ps1", staging / "setup-runtime.ps1")
        runtime_files = [
            path for path in sorted(runtime.rglob("*")) if path.is_file()
            and "__pycache__" not in path.parts and path.suffix not in {".pyc", ".pyo"}
        ]
        manifest = {
            "version": PYTHON_VERSION, "source": PYTHON_URL, "sourceSha256": PYTHON_SHA256,
            "files": [
                {"path": path.relative_to(runtime).as_posix(), "sha256": checksum(path)}
                for path in runtime_files
            ],
        }
        (staging / "runtime-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        payload = staging / "payload.zip"
        with zipfile.ZipFile(payload, "w", compression=zipfile.ZIP_DEFLATED) as target:
            for path in runtime_files:
                target.write(path, "runtime/" + path.relative_to(runtime).as_posix())
            for path in sorted(app.iterdir()):
                target.write(path, "app/" + path.name)
            for name in ("Weather.zip", "setup-runtime.ps1", "runtime-manifest.json"):
                target.write(staging / name, name)
        hash_path = staging / "payload.sha256"
        hash_path.write_text(checksum(payload), encoding="ascii")
        subprocess.run([
            str(compiler), "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
            "/reference:System.Windows.Forms.dll", "/reference:System.Drawing.dll",
            "/reference:System.Web.Extensions.dll", "/reference:System.IO.Compression.dll",
            "/reference:System.IO.Compression.FileSystem.dll",
            f"/win32manifest:{ROOT / 'installer' / 'setup.manifest'}",
            f"/win32icon:{ROOT / 'weather-app.ico'}",
            f"/resource:{payload},payload.zip", f"/resource:{hash_path},payload.sha256",
            f"/out:{output}", str(ROOT / "installer" / "Setup.cs"),
        ], check=True)
    metadata = {
        "file": output.name, "sha256": checksum(output), "pythonVersion": PYTHON_VERSION,
        "pythonSource": PYTHON_URL, "pythonSourceSha256": PYTHON_SHA256,
        "signed": False, "architecture": "x64", "offlineInstallation": True,
    }
    output.with_suffix(".build.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metadata, indent=2))
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--cache", required=True, type=Path)
    args = parser.parse_args()
    build(args.output, args.cache)


if __name__ == "__main__":
    main()
