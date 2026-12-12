import os
import subprocess
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt", "Windows ACL validation requires Windows")
class StartupSecurityTests(unittest.TestCase):
    def test_startup_acl_validation(self):
        script = Path(__file__).with_suffix(".ps1")
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Startup ACL regression checks passed.", result.stdout)
