import gzip
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from history_store import HistoryStore
from maintenance import MaintenanceBusy, MaintenanceManager, normalize_maintenance_settings
from station_config import StationConfigStore
from station_fixtures import STATIONS


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base = Path(self.temp_dir.name)
        self.store = HistoryStore(self.base / "live.sqlite3")
        self.stations = StationConfigStore(self.base / "station_config.json")
        self.stations.save(STATIONS)
        self.manager = MaintenanceManager(
            self.base, self.store, self.stations, self.base / "collector_config.json"
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def add_minute(self, station, minute, speed, direction=None):
        for second in (0, 20, 40):
            self.store.record_reading(
                station,
                "Station",
                f"2026-09-01T10:{minute:02d}:{second:02d}Z",
                {"windSpeed": speed + second / 20, "windDirection": direction, "humidity": 50},
            )

    def count(self):
        with closing(sqlite3.connect(self.store.database_path)) as connection:
            return connection.execute("SELECT COUNT(*) FROM readings").fetchone()[0]

    def test_thinning_averages_old_readings_and_keeps_recent_ones(self):
        self.add_minute("1", 0, 10, 350)
        self.add_minute("1", 1, 20, 10)
        self.store.record_reading("1", "Station", "2026-11-01T10:00:00Z", {"windSpeed": 5})
        self.store.record_reading("1", "Station", "2026-11-01T10:00:10Z", {"windSpeed": 6})

        cutoff = datetime(2026, 10, 1, tzinfo=timezone.utc)
        self.assertEqual(self.store.thin_readings_before(cutoff), 4)
        self.assertEqual(self.count(), 4)

        readings = self.store.get_history("1", "2026-09-01T00:00:00Z", "2026-09-02T00:00:00Z")
        self.assertEqual(len(readings), 2)
        self.assertAlmostEqual(readings[0]["windSpeed"], 11)
        self.assertEqual(readings[0]["humidity"], 50)
        self.assertAlmostEqual(readings[0]["windDirection"], 350)

        # Running again changes nothing.
        self.assertEqual(self.store.thin_readings_before(cutoff), 0)
        self.assertEqual(self.count(), 4)

    def test_thinning_uses_circular_mean_for_wind_direction(self):
        for second, direction in ((0, 350), (30, 10)):
            self.store.record_reading(
                "1", "Station", f"2026-09-01T10:00:{second:02d}Z", {"windDirection": direction}
            )
        self.store.thin_readings_before(datetime(2026, 10, 1, tzinfo=timezone.utc))
        reading = self.store.get_history("1")[0]
        self.assertTrue(reading["windDirection"] > 359.9 or reading["windDirection"] < 0.1)

    def test_thinning_keeps_stations_separate_and_compacts(self):
        self.add_minute("1", 0, 10)
        self.add_minute("2", 0, 30)
        cutoff = datetime(2026, 10, 1, tzinfo=timezone.utc)
        self.assertEqual(self.store.thin_readings_before(cutoff), 4)
        self.assertEqual(self.count(), 2)
        self.assertGreaterEqual(self.store.compact(), 0)
        stats = self.store.get_storage_stats()
        self.assertEqual(stats["totalReadings"], 2)

    def test_settings_validation(self):
        self.assertEqual(normalize_maintenance_settings({})["retentionDays"], 30)
        for bad in ({"retentionDays": 3}, {"runHour": 24}, {"autoBackup": "yes"}, {"retentionDays": True}):
            with self.assertRaises(ValueError):
                normalize_maintenance_settings(bad)

    def test_data_backup_is_a_readable_compressed_copy_and_is_rotated(self):
        self.add_minute("1", 0, 10)
        self.manager.save_settings({"dataBackupsToKeep": 1})
        first = self.manager.backup_data()
        directory = self.manager.backup_directory()
        (directory / first).rename(directory / "data-20200101-000000.sqlite3.gz")
        second = self.manager.backup_data()
        names = [item["name"] for item in self.manager.list_backups()["data"]]
        self.assertEqual(names, [second])

        restored = self.base / "restored.sqlite3"
        restored.write_bytes(gzip.decompress((directory / second).read_bytes()))
        with closing(sqlite3.connect(restored)) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM readings").fetchone()[0], 3)

    def test_settings_backup_and_restore_round_trip_with_safety_copy(self):
        name = self.manager.backup_settings()
        stations = self.stations.get_stations()
        stations[0]["name"] = "Renamed"
        self.stations.save(stations)
        self.manager.save_settings({"retentionDays": 90})

        result = self.manager.restore_settings(name)

        self.assertNotEqual(self.stations.get_stations()[0]["name"], "Renamed")
        self.assertEqual(self.manager.load_settings()["retentionDays"], 30)
        self.assertIn("pre-restore", result["safetyBackup"])
        safety = json.loads((self.manager.backup_directory() / result["safetyBackup"]).read_text("utf-8"))
        self.assertEqual(safety["stationConfig"][0]["name"], "Renamed")

    def test_restore_rejects_bad_names_and_invalid_backups_without_changes(self):
        for bad in ("../x.json", "settings-1.json", None):
            with self.assertRaises(ValueError):
                self.manager.restore_settings(bad)

        directory = self.manager.backup_directory()
        broken = directory / "settings-20200101-000000.json"
        broken.write_text(json.dumps({
            "format": "weather-app-settings",
            "stationConfig": [{"stationId": "Bad Id", "name": "x"}],
        }), encoding="utf-8")
        before = self.stations.get_stations()
        with self.assertRaises(ValueError):
            self.manager.restore_settings(broken.name)
        self.assertEqual(self.stations.get_stations(), before)

    def test_scheduled_run_happens_once_per_day_after_the_run_hour(self):
        self.add_minute("1", 0, 10)
        early = datetime(2026, 11, 3, 2, 0)
        self.assertFalse(self.manager.run_scheduled(early))
        on_time = datetime(2026, 11, 3, 3, 5)
        self.assertTrue(self.manager.run_scheduled(on_time))
        self.assertFalse(self.manager.run_scheduled(on_time))
        self.assertEqual(self.count(), 1)
        backups = self.manager.list_backups()
        self.assertEqual(len(backups["data"]), 1)
        self.assertEqual(len(backups["settings"]), 1)
        self.assertTrue(self.manager.status()["lastRun"]["ok"])

    def test_concurrent_task_is_rejected(self):
        with self.manager._exclusive():
            with self.assertRaises(MaintenanceBusy):
                self.manager.backup_settings()


if __name__ == "__main__":
    unittest.main()
