import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from access_control import AccessControl


class AccessControlTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "users.json"
        self.accounts = AccessControl(self.path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_bootstrap_persists_hashed_admin_and_is_one_time(self):
        admin = self.accounts.create_initial_admin("WeatherAdmin", "correct horse battery")

        self.assertEqual(admin, {
            "username": "weatheradmin",
            "role": "admin",
            "enabled": True,
            "allowedStationIds": None,
        })
        saved = json.loads(self.path.read_text(encoding="utf-8"))["users"][0]
        self.assertNotIn("correct horse battery", self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["username"], "weatheradmin")
        self.assertTrue(self.accounts.has_users())
        with self.assertRaises(ValueError):
            self.accounts.create_initial_admin("secondadmin", "another secure password")

    def test_password_validation_and_authentication(self):
        with self.assertRaises(ValueError):
            self.accounts.create_initial_admin("admin", "short")

        self.accounts.create_initial_admin("admin", "correct horse battery")
        self.assertIsNotNone(self.accounts.authenticate("admin", "correct horse battery"))
        self.assertIsNone(self.accounts.authenticate("admin", "wrong password"))
        self.assertIsNone(self.accounts.authenticate("unknown", "wrong password"))

    def test_user_can_change_password_with_current_password(self):
        self.accounts.create_initial_admin("admin", "correct horse battery")
        token, _ = self.accounts.create_session("admin")

        self.assertFalse(
            self.accounts.change_password(
                "admin",
                "incorrect current password",
                "new secure password value",
            )
        )
        self.assertTrue(
            self.accounts.change_password(
                "admin",
                "correct horse battery",
                "new secure password value",
            )
        )
        self.assertIsNone(self.accounts.get_session(token))
        self.assertIsNone(self.accounts.authenticate("admin", "correct horse battery"))
        self.assertIsNotNone(self.accounts.authenticate("admin", "new secure password value"))

    def test_viewer_role_and_disable_revoke_sessions(self):
        self.accounts.create_initial_admin("admin", "correct horse battery")
        viewer = self.accounts.create_user("operator", "another secure password", "viewer")
        self.assertEqual(viewer["role"], "viewer")

        token, _ = self.accounts.create_session("operator")
        self.assertEqual(self.accounts.get_session(token)["role"], "viewer")
        self.accounts.update_user("operator", enabled=False)
        self.assertIsNone(self.accounts.get_session(token))
        self.assertIsNone(self.accounts.authenticate("operator", "another secure password"))

    def test_viewer_location_access_persists_and_revokes_sessions_when_changed(self):
        self.accounts.create_initial_admin("admin", "correct horse battery")
        viewer = self.accounts.create_user(
            "operator",
            "another secure password",
            "viewer",
            allowed_station_ids=["2", "1", "2"],
        )
        self.assertEqual(viewer["allowedStationIds"], ["1", "2"])

        token, session = self.accounts.create_session("operator")
        self.assertEqual(session["allowedStationIds"], ["1", "2"])

        reloaded_accounts = AccessControl(self.path)
        self.assertEqual(
            reloaded_accounts.list_users()[1]["allowedStationIds"],
            ["1", "2"],
        )

        updated = self.accounts.update_user(
            "operator",
            allowed_station_ids=["2"],
        )
        self.assertEqual(updated["allowedStationIds"], ["2"])
        self.assertIsNone(self.accounts.get_session(token))

    def test_invalid_viewer_location_access_is_rejected(self):
        with self.assertRaises(ValueError):
            self.accounts.create_user(
                "operator",
                "another secure password",
                allowed_station_ids=["../private"],
            )

    def test_cannot_disable_or_demote_last_enabled_admin(self):
        self.accounts.create_initial_admin("admin", "correct horse battery")
        with self.assertRaises(ValueError):
            self.accounts.update_user("admin", enabled=False)
        with self.assertRaises(ValueError):
            self.accounts.update_user("admin", role="viewer")

    def test_session_logout_revokes_token(self):
        self.accounts.create_initial_admin("admin", "correct horse battery")
        token, session = self.accounts.create_session("admin")

        self.assertEqual(session["role"], "admin")
        self.assertIsNotNone(self.accounts.get_session(token))
        self.accounts.revoke_session(token)
        self.assertIsNone(self.accounts.get_session(token))

    def test_directory_session_is_separate_short_lived_and_not_persisted(self):
        self.accounts.create_initial_admin("recovery", "correct horse battery")
        user = {
            "username": "ad:12345678-1234-5678-90ab-123456789abc",
            "displayName": "operator@example.test", "role": "viewer",
        }
        with patch("access_control.time.time", return_value=1000):
            token, session = self.accounts.create_session(user["username"], directory_user=user)
            self.assertEqual(session["expiresAt"], 1900)
            self.assertEqual(self.accounts.get_session(token)["authSource"], "directory")
            self.assertEqual(session["allowedStationIds"], [])
        with patch("access_control.time.time", return_value=1900):
            self.assertIsNone(self.accounts.get_session(token))
        self.assertEqual(len(self.accounts.list_users()), 2)
        self.assertNotIn("operator", self.path.read_text(encoding="utf-8"))
        self.assertIsNotNone(self.accounts.authenticate("recovery", "correct horse battery"))

    def test_directory_allocation_persists_and_updates_active_sessions(self):
        user = {
            "username": "ad:12345678-1234-5678-90ab-123456789abc",
            "displayName": "operator@example.test", "role": "viewer",
        }
        token, _ = self.accounts.create_session(user["username"], directory_user=user)
        self.accounts.update_user(user["username"], allowed_station_ids=["2"])
        self.assertEqual(self.accounts.get_session(token)["allowedStationIds"], ["2"])
        restarted = AccessControl(self.path)
        renamed = {**user, "displayName": "renamed@example.test"}
        _, session = restarted.create_session(user["username"], directory_user=renamed)
        self.assertEqual(session["allowedStationIds"], ["2"])
        self.accounts.update_user(user["username"], allowed_station_ids=[])
        self.assertEqual(self.accounts.get_session(token)["allowedStationIds"], [])
        self.accounts.update_user(user["username"], enabled=False)
        self.assertIsNone(self.accounts.get_session(token))
        with self.assertRaises(ValueError):
            self.accounts.create_session(user["username"], directory_user=user)
        for change in ({"role": "admin"}, {"password": "unauthorized reset"}, {"allowed_station_ids": None}):
            with self.assertRaises(ValueError):
                self.accounts.update_user(user["username"], **change)

    def test_login_throttle_resets_after_success(self):
        self.assertTrue(self.accounts.login_allowed("127.0.0.1", now=1000))
        for attempt in range(10):
            self.accounts.record_login_failure("127.0.0.1", now=1000 + attempt)
        self.assertFalse(self.accounts.login_allowed("127.0.0.1", now=1010))
        self.accounts.clear_login_failures("127.0.0.1")
        self.assertTrue(self.accounts.login_allowed("127.0.0.1", now=1010))


if __name__ == "__main__":
    unittest.main()
