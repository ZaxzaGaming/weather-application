import importlib.util
import json
import ssl
import uuid
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from directory_auth import ActiveDirectoryAuth, DirectoryUnavailable, load_config


@unittest.skipUnless(importlib.util.find_spec("ldap3"), "Install requirements-ldaps.txt")
class DirectoryAuthTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        ca = base / "ca.pem"
        ca.write_text("test CA path; TLS is mocked", encoding="utf-8")
        self.config = {
            "host": "dc.example.test", "domain": "example.test",
            "baseDn": "DC=example,DC=test",
            "adminGroupDn": "CN=Weather Admins,DC=example,DC=test",
            "viewerGroupDn": "CN=Weather Viewers,DC=example,DC=test",
            "caFile": str(ca),
        }
        self.path = base / "directory.json"
        self.path.write_text(json.dumps(self.config), encoding="utf-8")
        self.auth = ActiveDirectoryAuth(self.path)
        self.connection = Mock()
        self.connection.bind.return_value = True
        self.connection.result = {"result": 0}
        self.connection.entries = []
        self.guid = uuid.UUID("12345678-1234-5678-90ab-123456789abc")
        self.entry = {"objectGUID": Mock(raw_values=[self.guid.bytes_le])}

    def test_tls_verifies_certificate_and_hostname(self):
        self.assertEqual(self.auth.tls.validate, ssl.CERT_REQUIRED)
        self.assertEqual(self.auth.tls.valid_names, ["dc.example.test"])

    def test_admin_group_takes_precedence_and_no_password_is_returned(self):
        self.connection.entries = [self.entry]
        with patch("ldap3.Connection", return_value=self.connection) as factory:
            user = self.auth.authenticate("Operator@example.test", "directory password")
        self.assertEqual(user, {
            "username": f"ad:{self.guid}", "displayName": "operator@example.test", "role": "admin",
        })
        self.assertFalse(factory.call_args.kwargs["auto_referrals"])
        self.assertIn("1.2.840.113556.1.4.1941", self.connection.search.call_args.args[1])
        self.connection.unbind.assert_called_once()

    def test_viewer_group_and_denied_membership(self):
        def search(base, query, **options):
            self.connection.entries = [self.entry] if "Weather Viewers" in query else []
        self.connection.search.side_effect = search
        with patch("ldap3.Connection", return_value=self.connection):
            self.assertEqual(self.auth.authenticate("operator", "password")["role"], "viewer")
            self.connection.search.side_effect = None
            self.connection.entries = []
            self.assertIsNone(self.auth.authenticate("operator", "password"))

    def test_upn_rename_keeps_identity_and_invalid_guid_fails_closed(self):
        self.connection.entries = [self.entry]
        with patch("ldap3.Connection", return_value=self.connection):
            before = self.auth.authenticate("oldname", "password")
            after = self.auth.authenticate("newname", "password")
            self.assertEqual(before["username"], after["username"])
            self.assertNotEqual(before["displayName"], after["displayName"])
            self.connection.entries = [{"objectGUID": Mock(raw_values=[])}]
            with self.assertRaises(DirectoryUnavailable):
                self.auth.authenticate("operator", "password")

    def test_empty_password_foreign_domain_and_filter_injection_never_bind(self):
        with patch("ldap3.Connection") as factory:
            for username, password in [
                ("operator", ""), ("operator@other.test", "password"),
                ("*)(objectClass=*)", "password"), ("DOMAIN\\operator", "password"),
            ]:
                self.assertIsNone(self.auth.authenticate(username, password))
            factory.assert_not_called()

    def test_invalid_credentials_and_directory_outage_are_distinct(self):
        self.connection.bind.return_value = False
        with patch("ldap3.Connection", return_value=self.connection):
            self.connection.result = {"result": 49}
            self.assertIsNone(self.auth.authenticate("operator", "wrong"))
            self.connection.result = {"result": 81}
            with self.assertRaises(DirectoryUnavailable):
                self.auth.authenticate("operator", "password")

    def test_failed_search_does_not_grant_access(self):
        self.connection.entries = [Mock()]
        self.connection.result = {"result": 50}
        with patch("ldap3.Connection", return_value=self.connection):
            with self.assertRaises(DirectoryUnavailable):
                self.auth.authenticate("operator", "password")

    def test_config_rejects_same_groups_and_missing_ca(self):
        for update in [
            {"viewerGroupDn": self.config["adminGroupDn"]},
            {"caFile": str(self.path.parent / "missing.pem")},
            {"host": "ldap://dc.example.test"},
        ]:
            self.path.write_text(json.dumps({**self.config, **update}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(self.path)
