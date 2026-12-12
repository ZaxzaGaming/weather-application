import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from history_store import HistoryStore
from history_collector import ingest_weather_file


class HistoryStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "history.sqlite3"
        self.store = HistoryStore(self.database_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def sample(self, speed=12.5, direction=210.0):
        return {
            "windSpeed": speed,
            "windDirection": direction,
            "electricField": 2.3,
            "temperature": 18.4,
            "humidity": 72.0,
            "pressure": 1011.5,
        }

    def test_station_and_timestamp_key_deduplicates_without_merging_stations(self):
        timestamp = "2026-11-01T10:00:00Z"

        self.assertTrue(
            self.store.record_reading("north", "North", timestamp, self.sample())
        )
        self.assertFalse(
            self.store.record_reading("north", "North", timestamp, self.sample(99))
        )
        self.assertTrue(
            self.store.record_reading("south", "South", timestamp, self.sample(20))
        )

        north = self.store.get_history("north")
        south = self.store.get_history("south")
        self.assertEqual(len(north), 1)
        self.assertEqual(north[0]["windSpeed"], 12.5)
        self.assertEqual(south[0]["windSpeed"], 20)

    def test_collector_parses_weather_xml_and_skips_duplicate_timestamp(self):
        weather_path = Path(self.temp_dir.name) / "weather.xml"
        weather_path.write_text(
            """<weather>
                <timestamp>2026-11-01T10:00:00Z</timestamp>
                <electricField>2.3</electricField>
                <wind><speed>18.4</speed><direction>225</direction></wind>
                <temperature>18.4</temperature>
                <humidity>72</humidity>
                <pressure>1011.5</pressure>
            </weather>""",
            encoding="utf-8",
        )

        inserted = ingest_weather_file(weather_path, self.store)
        duplicate = ingest_weather_file(weather_path, self.store)

        self.assertTrue(inserted)
        self.assertFalse(duplicate)
        reading = self.store.get_history("0")[0]
        self.assertEqual(reading["windSpeed"], 18.4)
        self.assertEqual(reading["windDirection"], 225)

    def test_simulator_retention_prunes_old_rows_without_touching_live_store(self):
        live_store = HistoryStore(Path(self.temp_dir.name) / "live.sqlite3")
        for store, station in ((self.store, "0"), (live_store, "0")):
            store.record_reading(
                station,
                "St. Kilda TOTH",
                "2026-11-01T10:00:00Z",
                {"windSpeed": 10},
            )
            store.record_reading(
                station,
                "St. Kilda TOTH",
                "2026-11-01T10:11:00Z",
                {"windSpeed": 20},
            )

        removed = self.store.prune_before("2026-11-01T10:10:00Z")

        self.assertEqual(removed["readings"], 1)
        self.assertEqual(len(self.store.get_history("0")), 1)
        self.assertEqual(len(live_store.get_history("0")), 2)

    def test_delete_station_removes_only_that_station(self):
        for station in ("0", "1"):
            self.store.record_reading(
                station, "Station", "2026-11-01T10:00:00Z", {"windSpeed": 10}
            )

        self.store.delete_station("0")

        self.assertEqual(self.store.get_history("0"), [])
        self.assertEqual(len(self.store.get_history("1")), 1)
        self.assertEqual([s["stationId"] for s in self.store.get_stations()], ["1"])

    def test_history_range_and_nearest_reading(self):
        values = [
            ("2026-11-01T10:00:00Z", 10),
            ("2026-11-01T10:01:00Z", 20),
            ("2026-11-01T10:02:00Z", 30),
        ]
        for timestamp, speed in values:
            self.store.record_reading(
                "north", "North", timestamp, self.sample(speed=speed)
            )

        ranged = self.store.get_history(
            "north",
            start="2026-11-01T10:01:00Z",
            end="2026-11-01T10:02:00Z",
        )
        nearest = self.store.nearest_reading("north", "2026-11-01T10:01:40Z")

        self.assertEqual([row["windSpeed"] for row in ranged], [20, 30])
        self.assertEqual(nearest["windSpeed"], 30)

    def test_sensor_loss_and_recovery_events_are_station_scoped(self):
        self.store.record_reading(
            "north", "North", "2026-11-01T10:00:00Z", self.sample()
        )
        missing_speed = self.sample(speed=None)
        self.store.record_reading(
            "north", "North", "2026-11-01T10:01:00Z", missing_speed
        )
        invalid_speed = self.sample(speed="not-a-number")
        self.store.record_reading(
            "north", "North", "2026-11-01T10:01:30Z", invalid_speed
        )
        self.store.record_reading(
            "north", "North", "2026-11-01T10:02:00Z", self.sample()
        )

        events = self.store.get_events("north", order="asc")
        self.assertEqual(
            [event["event_type"] for event in events if event["sensor_id"] == "windSpeed"],
            ["SENSOR_LOSS", "SENSOR_RESTORED"],
        )
        self.assertEqual(self.store.get_events("south", order="asc"), [])

    def test_alert_transitions_are_recorded_once_and_cleared(self):
        warning = [{"sensor": "windSpeed", "severity": "WARNING", "value": 42, "threshold": 40}]
        dangerous = [{"sensor": "windSpeed", "severity": "DANGEROUS", "value": 52, "threshold": 50}]

        self.store.record_alert_state("north", "2026-11-01T10:00:00Z", warning)
        self.store.record_alert_state("north", "2026-11-01T10:00:01Z", warning)
        self.store.record_alert_state("north", "2026-11-01T10:00:02Z", dangerous)
        self.store.record_alert_state("north", "2026-11-01T10:00:03Z", [])

        events = self.store.get_events("north", order="asc")
        self.assertEqual(
            [event["event_type"] for event in events],
            ["ALERT_TRIGGERED", "ALERT_ESCALATED", "ALERT_CLEARED"],
        )

    def test_active_alert_values_refresh_without_duplicate_transitions(self):
        self.store.record_alert_state(
            "north",
            "2026-11-01T10:00:00Z",
            [{"sensor": "windSpeed", "severity": "WARNING", "value": 42, "threshold": 40}],
        )
        self.store.record_alert_state(
            "north",
            "2026-11-01T10:00:01Z",
            [{"sensor": "windSpeed", "severity": "WARNING", "value": 44, "threshold": 40}],
        )

        station = self.store.get_stations(now="2026-11-01T10:00:01Z")[0]
        events = self.store.get_events("north", order="asc")

        self.assertEqual(station["activeAlerts"][0]["value"], 44)
        self.assertEqual(
            [event["event_type"] for event in events if event["event_type"].startswith("ALERT_")],
            ["ALERT_TRIGGERED"],
        )

    def test_report_aggregates_measurements_and_transition_counts(self):
        self.store.record_reading(
            "north",
            "North Ridge",
            "2026-11-01T10:00:00Z",
            {"windSpeed": 10, "windDirection": 350, "humidity": 70},
        )
        self.store.record_reading(
            "north",
            "North Ridge",
            "2026-11-01T10:01:00Z",
            {"windSpeed": 30, "windDirection": 10, "humidity": None},
        )
        self.store.record_alert_state(
            "north",
            "2026-11-01T10:01:00Z",
            [{"sensor": "windSpeed", "severity": "WARNING", "value": 30, "threshold": 25}],
        )

        report = self.store.get_report(
            "north",
            "2026-11-01T10:00:00Z",
            "2026-11-01T10:01:00Z",
        )

        self.assertEqual(report["sampleCount"], 2)
        self.assertEqual(report["stationName"], "North Ridge")
        self.assertEqual(report["sensors"]["windSpeed"]["average"], 20)
        self.assertEqual(report["sensors"]["humidity"]["missing"], 1)
        self.assertIn(report["sensors"]["windDirection"]["circularMean"], (0, 360))
        self.assertEqual(report["events"]["alertTransitions"], 1)
        gusts = report["windGusts"]
        self.assertEqual(gusts["peakGust"]["speed"], 30)
        self.assertEqual(gusts["peakGust"]["direction"], 10)
        self.assertEqual(gusts["highestAverage1"]["speed"], 20)
        self.assertEqual(gusts["highestAverage10"]["speed"], 20)

    def test_report_gusts_are_empty_without_wind_data(self):
        report = self.store.get_report(
            "north", "2026-11-01T10:00:00Z", "2026-11-01T10:01:00Z"
        )
        self.assertIsNone(report["windGusts"]["peakGust"])

    def test_station_stale_and_recovery_transitions_are_deduplicated(self):
        self.store.record_reading(
            "north", "North", "2026-11-01T10:00:00Z", self.sample()
        )

        self.store.get_stations(now="2026-11-01T10:00:00Z")
        self.store.get_stations(now="2026-11-01T10:00:11Z")
        self.store.get_stations(now="2026-11-01T10:00:31Z")
        self.store.get_stations(now="2026-11-01T10:00:40Z")
        self.store.record_reading(
            "north", "North", "2026-11-01T10:00:41Z", self.sample()
        )
        self.store.get_stations(now="2026-11-01T10:00:41Z")

        events = self.store.get_events("north", order="asc")
        station_events = [
            event["event_type"]
            for event in events
            if event["sensor_id"] == "station"
        ]
        self.assertEqual(
            station_events,
            ["STATION_ONLINE", "STATION_WARNING", "STATION_OFFLINE", "STATION_RECOVERED"],
        )

    def test_legacy_xml_migration_is_idempotent(self):
        legacy_path = Path(self.temp_dir.name) / "history.xml"
        root = ET.Element("history")
        for speed in (10.0, 20.0):
            reading = ET.SubElement(root, "reading")
            ET.SubElement(reading, "timestamp").text = "2026-11-01T10:00:00Z"
            ET.SubElement(reading, "windSpeed").text = str(speed)
            ET.SubElement(reading, "windDirection").text = "180"
        ET.ElementTree(root).write(legacy_path, encoding="utf-8", xml_declaration=True)

        imported = self.store.migrate_legacy([legacy_path])
        repeated = self.store.migrate_legacy([legacy_path])

        self.assertEqual(imported, 1)
        self.assertEqual(repeated, 0)
        self.assertEqual(len(self.store.get_history("0")), 1)

    def test_migration_skips_malformed_xml_and_imports_valid_archive(self):
        malformed_path = Path(self.temp_dir.name) / "malformed.xml"
        malformed_path.write_text("<history><reading>", encoding="utf-8")

        valid_path = Path(self.temp_dir.name) / "valid.xml"
        root = ET.Element("history")
        reading = ET.SubElement(root, "reading")
        ET.SubElement(reading, "timestamp").text = "2026-11-01T10:00:00Z"
        ET.SubElement(reading, "windSpeed").text = "16"
        ET.ElementTree(root).write(valid_path, encoding="utf-8", xml_declaration=True)

        imported = self.store.migrate_legacy([malformed_path, valid_path])

        self.assertEqual(imported, 1)
        self.assertEqual(self.store.get_history("0")[0]["windSpeed"], 16)

    def test_migration_imports_archive_files_added_after_initial_run(self):
        first_path = Path(self.temp_dir.name) / "history.xml"
        second_path = Path(self.temp_dir.name) / "history_2026_10.xml"

        for path, timestamp, speed in (
            (first_path, "2026-11-01T10:00:00Z", 16),
            (second_path, "2026-10-31T10:00:00Z", 12),
        ):
            root = ET.Element("history")
            reading = ET.SubElement(root, "reading")
            ET.SubElement(reading, "timestamp").text = timestamp
            ET.SubElement(reading, "windSpeed").text = str(speed)
            ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)

        self.assertEqual(self.store.migrate_legacy([first_path]), 1)
        self.assertEqual(self.store.migrate_legacy([first_path, second_path]), 1)
        self.assertEqual(len(self.store.get_history("0")), 2)

    def test_legacy_alert_feed_is_migrated_as_station_events(self):
        alerts_path = Path(self.temp_dir.name) / "alerts.xml"
        root = ET.Element("alerts")
        alert = ET.SubElement(root, "alert")
        ET.SubElement(alert, "sensor").text = "electricField"
        ET.SubElement(alert, "severity").text = "HAZARDOUS"
        ET.SubElement(alert, "reading").text = "18.7"
        ET.SubElement(alert, "threshold").text = "15.0"
        ET.SubElement(alert, "timestamp").text = "2026-11-01T10:00:00Z"
        ET.ElementTree(root).write(alerts_path, encoding="utf-8", xml_declaration=True)

        self.store.migrate_legacy([], alert_files=[alerts_path])

        events = self.store.get_events("0")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["event_type"], "ALERT_RECORDED")
        self.assertEqual(events[0]["severity"], "DANGEROUS")

    def test_legacy_migration_collapses_repeated_sensor_state_events(self):
        events_path = Path(self.temp_dir.name) / "sensor_events.xml"
        root = ET.Element("sensorEvents")
        event_data = [
            ("LOSS", "10:00:00"),
            ("LOSS", "10:00:01"),
            ("LOSS", "10:00:02"),
            ("RESTORED", "10:00:03"),
            ("RESTORED", "10:00:04"),
            ("LOSS", "10:00:05"),
        ]
        for event_type, time_value in event_data:
            event = ET.SubElement(root, "event")
            ET.SubElement(event, "sensor").text = "windSpeed"
            ET.SubElement(event, "type").text = event_type
            ET.SubElement(event, "timestamp").text = f"2026-11-01T{time_value}Z"
        ET.ElementTree(root).write(events_path, encoding="utf-8", xml_declaration=True)

        self.store.migrate_legacy([], [events_path])

        events = self.store.get_events("0", order="asc")
        self.assertEqual(
            [event["event_type"] for event in events],
            ["SENSOR_LOSS", "SENSOR_RESTORED", "SENSOR_LOSS"],
        )


if __name__ == "__main__":
    unittest.main()
