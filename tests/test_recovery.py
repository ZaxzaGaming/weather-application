import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from access_control import AccessControl
from app_paths import initialize_data_directory
from history_store import HistoryStore
from recovery import backup, restore
from runtime_lock import locked_data
from station_config import StationConfigStore


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.data = self.base / "data"
        initialize_data_directory(self.data)
        self.archive = self.base / "recovery.zip"
        self.destination = self.base / "restored"

    def test_full_backup_restores_users_profiles_config_and_both_databases(self):
        accounts = AccessControl(self.data / "users.json")
        accounts.create_initial_admin("recoveryadmin", "test-only recovery password")
        accounts.profiles.save_preferences("recoveryadmin", {"temperatureUnit": "f"})
        accounts.profiles.directory_login({
            "username": "ad:12345678-1234-5678-90ab-123456789abc",
            "displayName": "operator@example.test", "role": "viewer",
        })
        accounts.profiles.update_directory(
            "ad:12345678-1234-5678-90ab-123456789abc", True, ["west"]
        )
        StationConfigStore(self.data / "station_config.json").save([
            {"stationId": "west", "name": "West", "devices": ["WindSonic"]}
        ])
        for name in ("history_live.sqlite3", "history_simulator.sqlite3"):
            HistoryStore(self.data / name).record_reading(
                "west", "West", "2026-11-01T10:00:00Z", {"windSpeed": 12}
            )
        for name in ("collector_config.json", "directory_auth.json", "maintenance_config.json"):
            (self.data / name).write_text('{"test": true}', encoding="utf-8")
        (self.data / "not-for-backup.key").write_text("excluded-test-value", encoding="ascii")
        backup(self.data, self.archive)
        with zipfile.ZipFile(self.archive) as source:
            self.assertNotIn("not-for-backup.key", source.namelist())
        restore(self.destination, self.archive)
        restored = AccessControl(self.destination / "users.json")
        self.assertIsNotNone(restored.authenticate("recoveryadmin", "test-only recovery password"))
        self.assertEqual(restored.profiles.preferences("recoveryadmin")["temperatureUnit"], "f")
        self.assertEqual(restored.list_users()[1]["allowedStationIds"], ["west"])
        self.assertEqual(StationConfigStore(self.destination / "station_config.json").get_station("west")["name"], "West")
        for name in ("history_live.sqlite3", "history_simulator.sqlite3"):
            self.assertEqual(HistoryStore(self.destination / name).get_history("west")[0]["windSpeed"], 12)

    def test_running_app_and_existing_restore_data_are_not_overwritten(self):
        with locked_data(self.data):
            with self.assertRaises(RuntimeError):
                backup(self.data, self.archive)
        backup(self.data, self.archive)
        with self.assertRaises(ValueError):
            backup(self.data, self.archive)
        with self.assertRaises(ValueError):
            restore(self.data, self.archive)
        with self.assertRaises(ValueError):
            backup(self.data, self.data / "unsafe.zip")

    def test_future_data_format_is_rejected(self):
        (self.data / "data-format.json").write_text('{"format":"weather-app-data","version":2}')
        with self.assertRaises(ValueError):
            backup(self.data, self.archive)
        self.assertFalse(self.archive.exists())

    def test_tampered_backup_and_path_traversal_are_rejected_before_restore(self):
        backup(self.data, self.archive)
        with zipfile.ZipFile(self.archive) as source:
            entries = {name: source.read(name) for name in source.namelist()}
        for mutation in ("checksum", "traversal", "version"):
            broken = self.base / f"{mutation}.zip"
            changed = dict(entries)
            if mutation == "checksum":
                changed["data-format.json"] = b"{}"
            elif mutation == "traversal":
                changed["../outside.json"] = b"{}"
            else:
                manifest = json.loads(changed["manifest.json"])
                manifest["dataVersion"] = 2
                changed["manifest.json"] = json.dumps(manifest).encode()
            with zipfile.ZipFile(broken, "w") as archive:
                for name, body in changed.items():
                    archive.writestr(name, body)
            with self.subTest(mutation=mutation):
                with self.assertRaises(ValueError):
                    restore(self.destination, broken)
                self.assertEqual([path.name for path in self.destination.iterdir()], [".launcher.lock"])
