import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

from build_windows_exe import extract_archive


class ExeBuilderTests(unittest.TestCase):
    def test_unsafe_runtime_archive_paths_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("../escape.txt", "/absolute.txt", "C:/file.txt", "folder\\..\\..\\escape.txt"):
                with self.subTest(name=name):
                    archive = root / "bad.zip"
                    with zipfile.ZipFile(archive, "w") as target:
                        target.writestr(zipfile.ZipInfo(name), "invalid")
                    with self.assertRaises(ValueError):
                        extract_archive(archive, root / "output")

    @unittest.skipUnless(os.environ.get("WEATHER_SETUP_EXE"), "Set WEATHER_SETUP_EXE to validate a built setup")
    def test_compiled_wizard_and_embedded_payload(self):
        executable = Path(os.environ["WEATHER_SETUP_EXE"])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            wizard = root / "wizard.txt"
            subprocess.run([str(executable), "--test-wizard", str(wizard)], check=True, timeout=30)
            self.assertEqual(wizard.read_text(), "Wizard controls verified.")
            output = root / "payload"
            subprocess.run([str(executable), "--verify-payload", str(output)], check=True, timeout=120)
            self.assertEqual((output / "verified.txt").read_text(), "Payload checksums verified.")
            python = output / "runtime" / "python.exe"
            result = subprocess.run(
                [str(python), "-B", "-c", "import sys, ldap3, sqlite3, ssl; print(sys.version_info[:2])"],
                check=True, capture_output=True, text=True, timeout=30,
            )
            self.assertIn("(3, 13)", result.stdout)
            with zipfile.ZipFile(output / "Weather.zip") as archive:
                self.assertNotIn("users.json", archive.namelist())
                self.assertIn("configure_ldaps.py", archive.namelist())
                self.assertIn("launch_installed_app.vbs", archive.namelist())
