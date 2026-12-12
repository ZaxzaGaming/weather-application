import tempfile
import unittest
from pathlib import Path
from station_fixtures import STATIONS

from station_config import (
    DEFAULT_STATIONS,
    StationConfigStore,
    get_simulator_stations,
    simulator_feed_path,
)


class StationConfigStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.path = Path(self.temp_dir.name) / "station_config.json"
        self.config = StationConfigStore(self.path)
        self.config.save(STATIONS)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_fresh_install_has_no_locations_or_simulator(self):
        blank = StationConfigStore(Path(self.temp_dir.name) / "blank.json")
        self.assertEqual(DEFAULT_STATIONS, [])
        self.assertEqual(blank.get_stations(), [])
        self.assertEqual(get_simulator_stations(blank.get_stations()), [])

    def test_configured_locations_and_capabilities(self):
        stations = self.config.get_stations()
        self.assertEqual([station["stationId"] for station in stations], ["0", "1", "2"])
        self.assertEqual(stations[0]["devices"], ["WindSonic", "Boltek EFM-100", "MaxiMet GMX300"])
        self.assertEqual(stations[0]["dataSource"], "simulator")
        self.assertEqual(stations[1]["dataSource"], "live")
        self.assertEqual(stations[2]["dataSource"], "live")
        self.assertCountEqual(stations[0]["sensors"], ["windSpeed", "windDirection", "electricField", "temperature", "humidity", "pressure"])
        self.assertCountEqual(stations[1]["sensors"], ["windSpeed", "windDirection"])
        self.assertCountEqual(stations[2]["sensors"], ["windSpeed", "windDirection"])

    def test_all_locations_can_be_deleted(self):
        self.assertEqual(self.config.save([]), [])
        self.assertEqual(StationConfigStore(self.path).get_stations(), [])

    def test_new_locations_without_id_get_sequential_numeric_ids(self):
        stations = self.config.get_stations()
        stations.append({"name": "First new", "devices": ["WindSonic"]})
        stations.append({"stationId": "7", "name": "Seven"})
        stations.append({"stationId": "", "name": "After seven"})
        saved = self.config.save(stations)
        self.assertEqual([s["stationId"] for s in saved[3:]], ["8", "7", "9"])

    def test_configuration_persists_name_enabled_and_devices(self):
        changed = self.config.get_stations()
        changed[1]["name"] = "BOTH Hill"
        changed[1]["enabled"] = False
        changed[1]["devices"] = ["WindSonic", "Boltek EFM-100"]

        self.config.save(changed)
        reloaded = StationConfigStore(self.path).get_station("1")

        self.assertEqual(reloaded["name"], "BOTH Hill")
        self.assertFalse(reloaded["enabled"])
        self.assertCountEqual(reloaded["sensors"], ["windSpeed", "windDirection", "electricField"])

    def test_configuration_persists_vlan_and_per_sensor_network_endpoints(self):
        stations = self.config.get_stations()
        stations[0]["network"] = {
            "vlanId": "120",
            "subnet": "192.168.120.14/24",
            "sensors": {
                "windSpeed": {
                    "address": "192.168.120.21",
                    "port": "502",
                    "protocol": "Modbus TCP",
                },
            },
        }

        self.config.save(stations)
        reloaded = StationConfigStore(self.path).get_station("0")

        self.assertEqual(reloaded["network"]["vlanId"], "120")
        self.assertEqual(reloaded["network"]["subnet"], "192.168.120.0/24")
        self.assertEqual(
            reloaded["network"]["sensors"]["windSpeed"],
            {"address": "192.168.120.21", "port": "502", "protocol": "Modbus TCP"},
        )
        self.assertEqual(reloaded["network"]["sensors"]["windDirection"]["address"], "")

    def test_invalid_vlan_port_and_subnet_are_rejected(self):
        for network in (
            {"vlanId": "4095"},
            {"subnet": "not-a-subnet"},
            {"sensors": {"windSpeed": {"port": "70000"}}},
        ):
            with self.subTest(network=network):
                stations = self.config.get_stations()
                stations[0]["network"] = network
                with self.assertRaises(ValueError):
                    self.config.save(stations)

    def test_invalid_duplicate_station_id_does_not_replace_configuration(self):
        original = self.config.get_stations()
        invalid = [original[0], dict(original[1], stationId=original[0]["stationId"])]

        with self.assertRaises(ValueError):
            self.config.save(invalid)

        self.assertEqual(self.config.get_stations(), original)

    def test_unknown_device_is_rejected(self):
        station = self.config.get_stations()
        station[0]["devices"] = ["Unknown sensor"]
        with self.assertRaises(ValueError):
            self.config.save(station)

    def test_simulator_can_be_assigned_to_any_enabled_location(self):
        stations = self.config.get_stations()
        stations[1]["dataSource"] = "simulator"
        stations[2]["dataSource"] = "simulator"
        saved = self.config.save(stations)
        self.assertEqual(
            [station["stationId"] for station in get_simulator_stations(saved)],
            ["0", "1", "2"],
        )

        feed_paths = {
            str(simulator_feed_path(self.temp_dir.name, station["stationId"]))
            for station in get_simulator_stations(saved)
        }
        self.assertEqual(len(feed_paths), 3)

    def test_disabled_simulator_station_is_not_launched(self):
        stations = self.config.get_stations()
        stations[1]["dataSource"] = "simulator"
        stations[1]["enabled"] = False
        self.assertEqual(
            [station["stationId"] for station in get_simulator_stations(stations)],
            ["0"],
        )


if __name__ == "__main__":
    unittest.main()
