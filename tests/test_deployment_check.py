import json
import os
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from deployment_check import configure_environment, load_deployment, validate_tls
from tls_test_support import create_certificate


@unittest.skipUnless(os.name == "nt", "Ephemeral test certificate generation uses Windows .NET")
class DeploymentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.directory = Path(cls.temporary.name)
        cls.certificate, cls.key = create_certificate(cls.directory)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def config(self):
        return {
            "formatVersion": 1, "programDirectory": str(Path(__file__).resolve().parent.parent),
            "pythonPath": sys.executable, "host": "127.0.0.1", "port": 8000,
            "serverName": "weather.example.test", "certificateFile": str(self.certificate),
            "privateKeyFile": str(self.key), "caFile": str(self.certificate),
        }

    def test_trusted_certificate_and_both_dns_names_validate(self):
        validate_tls(str(self.certificate), str(self.key), str(self.certificate), "weather.example.test")

    def test_unknown_ca_and_wrong_name_fail_closed(self):
        for ca, name in ((None, "weather.example.test"), (str(self.certificate), "wrong.example.test")):
            with self.subTest(ca=ca, name=name):
                with self.assertRaises(ssl.SSLCertVerificationError):
                    validate_tls(str(self.certificate), str(self.key), ca, name)

    def test_expired_certificate_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            cert, key = create_certificate(Path(temporary), expired=True)
            with self.assertRaises(ssl.SSLCertVerificationError):
                validate_tls(str(cert), str(key), str(cert), "weather.example.test")

    def test_localhost_name_is_required(self):
        with tempfile.TemporaryDirectory() as temporary:
            cert, key = create_certificate(Path(temporary), names=("weather.example.test",))
            with self.assertRaises(ssl.SSLCertVerificationError):
                validate_tls(str(cert), str(key), str(cert), "weather.example.test")

    def test_configuration_sets_installed_environment_and_rejects_future_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "deployment.json"
            config = self.config()
            path.write_text(json.dumps(config), encoding="utf-8")
            with patch.dict(os.environ, {}, clear=False):
                configure_environment(directory)
                self.assertEqual(os.environ["WEATHER_REQUIRE_HTTPS"], "1")
                self.assertEqual(os.environ["WEATHER_DATA_DIR"], str(directory))
                self.assertEqual(os.environ["WEATHER_TLS_CA_FILE"], str(self.certificate))
            config["formatVersion"] = 2
            path.write_text(json.dumps(config), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_deployment(directory)
