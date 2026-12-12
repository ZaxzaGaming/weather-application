import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import release_tool


ROOT = Path(__file__).resolve().parent.parent


class ReleasePackageTests(unittest.TestCase):
    def test_build_uses_only_the_explicit_release_allowlist(self):
        with tempfile.TemporaryDirectory() as temporary:
            package = Path(temporary) / "weather-release.zip"
            manifest = release_tool.build_package(package)
            self.assertEqual(manifest["formatVersion"], 1)
            self.assertTrue(manifest["version"])
            self.assertEqual(
                {item["path"] for item in manifest["files"]},
                set(release_tool.PACKAGE_FILES),
            )
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
            self.assertEqual(names, set(release_tool.PACKAGE_FILES) | {"manifest.json"})
            self.assertFalse(any(name.startswith("tests/") for name in names))
            self.assertFalse(any(name.startswith("backups/") for name in names))
            self.assertIn("USER_MANUAL.md", names)
            self.assertIn("USER_MANUAL.pdf", names)
            for excluded in (
                "station_config.json",
                "users.json",
                "user_profiles.json",
                "collector_config.json",
                "history_live.sqlite3",
                "history_simulator.sqlite3",
                "directory_auth.json",
                ".launcher.lock",
            ):
                self.assertNotIn(excluded, names)
            verified, _ = release_tool.read_package(package)
            self.assertEqual(verified, manifest)

    def test_upgrade_retains_old_program_and_rollback_restores_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            version_file = source / "app-version.json"
            app_file = source / "launcher.py"
            package_one = root / "one.zip"
            package_two = root / "two.zip"
            data = root / "Data"
            data.mkdir()
            files = ("app-version.json", "launcher.py")

            version_file.write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            app_file.write_text("version = 1\n", encoding="utf-8")
            release_tool.build_package(package_one, source, files)
            program = root / "Program"
            self.assertIsNone(release_tool.install_program(package_one, program))

            version_file.write_text('{"version":"2.0.0"}\n', encoding="utf-8")
            app_file.write_text("version = 2\n", encoding="utf-8")
            release_tool.build_package(package_two, source, files)
            rollback = release_tool.install_program(package_two, program, data_directory=data)
            self.assertIsNotNone(rollback)
            self.assertEqual((program / "launcher.py").read_text(encoding="utf-8"), "version = 2\n")
            self.assertEqual((rollback / "launcher.py").read_text(encoding="utf-8"), "version = 1\n")

            failed_version = release_tool.rollback_program(program, rollback, data)
            self.assertEqual((program / "launcher.py").read_text(encoding="utf-8"), "version = 1\n")
            self.assertEqual((failed_version / "launcher.py").read_text(encoding="utf-8"), "version = 2\n")

    def test_upgrade_refuses_unknown_program_files_without_deleting_them(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "app-version.json").write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            (source / "launcher.py").write_text("pass\n", encoding="utf-8")
            package = root / "release.zip"
            release_tool.build_package(package, source, ("app-version.json", "launcher.py"))
            program = root / "Program"
            release_tool.install_program(package, program)
            unknown = program / "user-file.txt"
            unknown.write_text("preserve", encoding="utf-8")

            with self.assertRaisesRegex(release_tool.ReleaseError, "unknown file"):
                release_tool.install_program(package, program, data_directory=root / "Data")
            self.assertEqual(unknown.read_text(encoding="utf-8"), "preserve")

    def test_upgrade_refuses_a_held_runtime_lock_and_preserves_current_program(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "app-version.json").write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            (source / "launcher.py").write_text("current\n", encoding="utf-8")
            package = root / "release.zip"
            release_tool.build_package(package, source, ("app-version.json", "launcher.py"))
            program, data = root / "Program", root / "Data"
            data.mkdir()
            release_tool.install_program(package, program)

            helper = (
                "import sys; from runtime_lock import acquire_data_lock; "
                "handle=acquire_data_lock(sys.argv[1]); print('locked', flush=True); "
                "sys.stdin.readline(); handle.close()"
            )
            process = subprocess.Popen(
                [sys.executable, "-c", helper, str(data)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                self.assertEqual(process.stdout.readline().strip(), "locked")
                with self.assertRaisesRegex(release_tool.ReleaseError, "running"):
                    release_tool.install_program(package, program, data_directory=data)
                self.assertEqual((program / "launcher.py").read_text(encoding="utf-8"), "current\n")
            finally:
                if process.stdin:
                    process.stdin.write("\n")
                    process.stdin.close()
                self.assertEqual(process.wait(timeout=10), 0)
                process.stdout.close()
                process.stderr.close()

    def test_installer_path_refusals_do_not_touch_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            program = root / "Program"
            data = program / "data"
            with self.assertRaisesRegex(release_tool.ReleaseError, "non-overlapping"):
                release_tool.validate_install_paths(program, data)
            self.assertFalse(program.exists())

            program.mkdir()
            (program / "unmanaged.txt").write_text("preserve", encoding="utf-8")
            source = root / "source"
            source.mkdir()
            (source / "app-version.json").write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            (source / "launcher.py").write_text("pass\n", encoding="utf-8")
            package = root / "release.zip"
            release_tool.build_package(package, source, ("app-version.json", "launcher.py"))
            with self.assertRaisesRegex(release_tool.ReleaseError, "not a managed"):
                release_tool.install_program(package, program)
            self.assertTrue((program / "unmanaged.txt").is_file())

    def test_uninstall_removes_managed_program_and_preserves_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "app-version.json").write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            (source / "launcher.py").write_text("pass\n", encoding="utf-8")
            package = root / "release.zip"
            release_tool.build_package(package, source, ("app-version.json", "launcher.py"))
            program, data = root / "Program", root / "Data"
            data.mkdir()
            retained = data / "station_config.json"
            retained.write_text("[]\n", encoding="utf-8")
            release_tool.install_program(package, program)

            self.assertEqual(
                release_tool.main([
                    "uninstall-program",
                    "--program-directory", str(program),
                    "--data-directory", str(data),
                ]),
                0,
            )
            self.assertFalse(program.exists())
            self.assertEqual(retained.read_text(encoding="utf-8"), "[]\n")

    def test_package_rejects_modified_file_hashes_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            (source / "app-version.json").write_text('{"version":"1.0.0"}\n', encoding="utf-8")
            (source / "launcher.py").write_text("safe\n", encoding="utf-8")
            package = root / "release.zip"
            release_tool.build_package(package, source, ("app-version.json", "launcher.py"))
            tampered = root / "tampered.zip"
            with zipfile.ZipFile(package) as original, zipfile.ZipFile(tampered, "w") as changed:
                for item in original.infolist():
                    content = original.read(item.filename)
                    if item.filename == "launcher.py":
                        content = b"evil\n"
                    changed.writestr(item.filename, content)
            with self.assertRaisesRegex(release_tool.ReleaseError, "does not match"):
                release_tool.read_package(tampered)
            with self.assertRaisesRegex(release_tool.ReleaseError, "escapes"):
                release_tool._safe_archive_path("../outside.py")

    def test_build_refuses_existing_partial_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "release.zip"
            partial = output.with_name(output.name + ".partial")
            partial.write_text("preserve", encoding="utf-8")
            with self.assertRaisesRegex(release_tool.ReleaseError, "partial package"):
                release_tool.build_package(output)
            self.assertEqual(partial.read_text(encoding="utf-8"), "preserve")


if __name__ == "__main__":
    unittest.main()
