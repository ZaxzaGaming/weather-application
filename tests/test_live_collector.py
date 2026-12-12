import json
import socket
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import live_collector
from live_collector import (
    HOLD,
    Collector,
    SensorState,
    build_endpoint_specs,
    choose_parser,
    load_settings,
    parse_csv,
    parse_efm100,
    parse_nmea,
    parse_windsonic,
)
from station_config import StationConfigStore
from station_fixtures import STATIONS


def gill_line(body):
    checksum = 0
    for character in body:
        checksum ^= ord(character)
    return f"\x02{body}\x03{checksum:02X}"


def nmea_line(body):
    checksum = 0
    for character in body:
        checksum ^= ord(character)
    return f"${body}*{checksum:02X}"


class ParserTests(unittest.TestCase):
    def test_windsonic_converts_units_to_knots(self):
        values = parse_windsonic(gill_line("Q,229,010.00,M,00,"), {})
        self.assertEqual(values["windDirection"], 229)
        self.assertAlmostEqual(values["windSpeed"], 19.43844, places=4)
        knots = parse_windsonic(gill_line("Q,010,012.50,N,00,"), {})
        self.assertEqual(knots["windSpeed"], 12.5)

    def test_windsonic_rejects_bad_checksum_and_fault_status(self):
        self.assertEqual(parse_windsonic("\x02Q,229,010.00,M,00,\x0300", {}), {})
        self.assertEqual(parse_windsonic(gill_line("Q,229,010.00,M,60,"), {}), {})
        self.assertEqual(parse_windsonic("garbage", {}), {})

    def test_windsonic_blank_direction_holds_last_direction(self):
        values = parse_windsonic(gill_line("Q,,000.00,N,00,"), {})
        self.assertIs(values["windDirection"], HOLD)
        self.assertEqual(values["windSpeed"], 0.0)

    def test_nmea_mwv(self):
        values = parse_nmea(nmea_line("IIMWV,320,R,10.0,N,A"), {})
        self.assertEqual(values, {"windSpeed": 10.0, "windDirection": 320.0})
        self.assertEqual(parse_nmea(nmea_line("IIMWV,320,R,10.0,N,V"), {}), {})
        self.assertEqual(parse_nmea("$IIMWV,320,R,10.0,N,A*00", {}), {})

    def test_efm100(self):
        self.assertEqual(parse_efm100("$+01.23,0*3B", {}), {"electricField": 1.23})
        self.assertEqual(parse_efm100("$-00.50,0*00", {}), {"electricField": -0.5})
        self.assertEqual(parse_efm100("$+01.23,1*00", {}), {})

    def test_csv_uses_configured_columns_and_units(self):
        options = {
            "csvFields": ["windDirection", "windSpeed", None, "temperature"],
            "windSpeedUnit": "m/s",
        }
        values = parse_csv("90,5.0,x,18.5", options)
        self.assertEqual(values["windDirection"], 90)
        self.assertAlmostEqual(values["windSpeed"], 9.71922, places=4)
        self.assertEqual(values["temperature"], 18.5)
        self.assertEqual(parse_csv("1,2", {}), {})

    def test_csv_handles_framing_and_checksums(self):
        options = {"csvFields": [None, "temperature", "humidity", "pressure"]}
        expected = {"temperature": 22.4, "humidity": 55.0, "pressure": 1013.2}
        self.assertEqual(parse_csv(gill_line("Q,22.4,55,1013.2"), options), expected)
        self.assertEqual(parse_csv(nmea_line("Q,22.4,55,1013.2"), options), expected)
        self.assertEqual(parse_csv("Q,22.4,55,1013.2*5F", options), expected)
        bad = "\x02Q,22.4,55,1013.2\x03" + "00"
        self.assertEqual(parse_csv(bad, options), {})

    def test_parser_choice_follows_protocol_label(self):
        self.assertEqual(choose_parser("WindSonic", {"windSpeed"}, {}), "windsonic")
        self.assertEqual(choose_parser("NMEA MWV", {"windSpeed"}, {}), "nmea")
        self.assertEqual(choose_parser("Boltek EFM-100", {"electricField"}, {}), "efm100")
        self.assertEqual(choose_parser("TCP", {"windSpeed", "windDirection"}, {}), "windsonic")
        self.assertEqual(choose_parser("TCP", {"temperature"}, {}), "csv")
        self.assertEqual(choose_parser("TCP", {"windSpeed"}, {"parser": "nmea"}), "nmea")
        # Equipment wins over a mismatched protocol label.
        self.assertEqual(choose_parser("CSV", {"electricField"}, {}), "efm100")
        self.assertEqual(choose_parser("WindSonic", {"temperature", "humidity"}, {}), "csv")
        self.assertEqual(choose_parser("EFM-100", {"windSpeed", "windDirection"}, {}), "windsonic")


class SensorStateTests(unittest.TestCase):
    def test_installed_collector_requires_tls_and_local_api_address(self):
        with patch("live_collector.INSTALLED", True):
            self.assertTrue(live_collector.normalize_settings({})["verifyTls"])
            for settings in (
                {"verifyTls": False},
                {"apiBaseUrl": "https://external.example"},
                {"apiBaseUrl": "http://localhost:8000"},
            ):
                with self.subTest(settings=settings):
                    with self.assertRaises(ValueError):
                        live_collector.normalize_settings(settings)
            with tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "collector_config.json"
                for content in ('{"verifyTls":false}', '{"verifyTls":"false"}', '[]', '{invalid'):
                    path.write_text(content, encoding="utf-8")
                    with self.subTest(content=content):
                        with self.assertRaises(ValueError):
                            live_collector.load_settings(path)

    def test_stale_values_expire_and_hold_refreshes(self):
        now = [100.0]
        state = SensorState(clock=lambda: now[0])
        state.update("1", {"windDirection": 90.0, "windSpeed": 5.0})
        now[0] = 108.0
        state.update("1", {"windDirection": HOLD})
        now[0] = 115.0
        self.assertEqual(state.snapshot("1", 10), {"windDirection": 90.0})


class CollectorEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.posts = []
        self.post_headers = []
        posts = self.posts
        post_headers = self.post_headers
        environment = patch.dict("os.environ", {"WEATHER_COLLECTOR_TOKEN": "test-collector-token"})
        environment.start()
        self.addCleanup(environment.stop)

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                posts.append(json.loads(self.rfile.read(length)))
                post_headers.append(dict(self.headers))
                self.send_response(201)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        self.api = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.api.serve_forever, daemon=True).start()
        self.addCleanup(self.api.server_close)
        self.addCleanup(self.api.shutdown)

        self.nport = socket.socket()
        self.nport.bind(("127.0.0.1", 0))
        self.nport.listen(1)
        self.addCleanup(self.nport.close)
        self.nport_port = self.nport.getsockname()[1]

    def test_missing_collector_credential_is_reported_without_posting(self):
        collector = Collector(settings={
            **live_collector.DEFAULT_CONFIG,
            "apiBaseUrl": f"http://127.0.0.1:{self.api.server_address[1]}",
        })
        with patch.dict("os.environ", {"WEATHER_COLLECTOR_TOKEN": ""}):
            with patch("live_collector._log") as log:
                collector._post("1", "Test station", {"windSpeed": 10})
        self.assertEqual(self.posts, [])
        self.assertIn("collector authentication is unavailable", collector.post_status["1"])
        log.assert_called_once()

    def test_station_endpoints_are_read_merged_and_posted(self):
        config_path = Path(self.temp_dir.name) / "station_config.json"
        store = StationConfigStore(config_path)
        store.save(STATIONS)
        stations = store.get_stations()
        stations[1]["network"] = {
            "vlanId": "",
            "subnet": "",
            "sensors": {
                sensor: {"address": "127.0.0.1", "port": str(self.nport_port), "protocol": "WindSonic"}
                for sensor in ("windSpeed", "windDirection")
            },
        }
        store.save(stations)

        specs = build_endpoint_specs(StationConfigStore(config_path).get_stations())
        self.assertEqual(len(specs), 1)
        self.assertEqual(next(iter(specs.values()))["sensors"], {"windSpeed", "windDirection"})

        settings = {
            **live_collector.DEFAULT_CONFIG,
            "apiBaseUrl": f"http://127.0.0.1:{self.api.server_address[1]}",
            "postIntervalSeconds": 0.2,
            "configReloadSeconds": 60,
            "reconnectDelaySeconds": 0.2,
        }
        collector = Collector(
            settings=settings,
            station_config_path=config_path,
            settings_path=Path(self.temp_dir.name) / "collector_config.json",
        )
        (Path(self.temp_dir.name) / "collector_config.json").write_text(
            json.dumps(settings), encoding="utf-8"
        )
        thread = threading.Thread(target=collector.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(collector.stop_event.set)

        self.nport.settimeout(5)
        connection, _ = self.nport.accept()
        self.addCleanup(connection.close)
        connection.sendall((gill_line("Q,180,010.00,N,00,") + "\r\n").encode("ascii"))

        deadline = time.monotonic() + 5
        while not self.posts and time.monotonic() < deadline:
            time.sleep(0.1)

        self.assertTrue(self.posts, "collector did not post a reading")
        self.assertEqual(self.post_headers[0]["X-Collector-Token"], "test-collector-token")
        post = self.posts[0]
        self.assertEqual(post["stationId"], "1")
        self.assertEqual(post["readings"], {"windSpeed": 10.0, "windDirection": 180.0})

    def test_polled_mode_sends_command_and_reads_reply(self):
        config_path = Path(self.temp_dir.name) / "station_config.json"
        store = StationConfigStore(config_path)
        store.save(STATIONS)
        stations = store.get_stations()
        stations[1]["network"] = {
            "vlanId": "",
            "subnet": "",
            "sensors": {
                sensor: {"address": "127.0.0.1", "port": str(self.nport_port), "protocol": "WindSonic"}
                for sensor in ("windSpeed", "windDirection")
            },
        }
        store.save(stations)

        settings = {
            **live_collector.DEFAULT_CONFIG,
            "apiBaseUrl": f"http://127.0.0.1:{self.api.server_address[1]}",
            "postIntervalSeconds": 0.2,
            "configReloadSeconds": 60,
            "reconnectDelaySeconds": 0.2,
            "endpoints": {
                f"127.0.0.1:{self.nport_port}": {"pollIntervalSeconds": 0.5, "pollCommand": "?Q"}
            },
        }
        settings_path = Path(self.temp_dir.name) / "collector_config.json"
        settings_path.write_text(json.dumps(settings), encoding="utf-8")
        collector = Collector(
            settings=settings, station_config_path=config_path, settings_path=settings_path
        )
        thread = threading.Thread(target=collector.run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(collector.stop_event.set)

        self.nport.settimeout(5)
        connection, _ = self.nport.accept()
        self.addCleanup(connection.close)
        connection.settimeout(5)
        self.assertEqual(connection.recv(16), b"?Q\r\n")
        connection.sendall((gill_line("Q,090,005.00,N,00,") + "\r\n").encode("ascii"))

        deadline = time.monotonic() + 5
        while not self.posts and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertTrue(self.posts, "collector did not post a polled reading")
        self.assertEqual(self.posts[0]["readings"], {"windSpeed": 5.0, "windDirection": 90.0})


class SettingsTests(unittest.TestCase):
    def test_normalize_settings_validates_and_cleans(self):
        clean = live_collector.normalize_settings({
            "apiBaseUrl": " http://127.0.0.1:8000 ",
            "endpoints": {"10.0.0.5:4001": {"mode": "SERVER", "parser": "", "csvFields": ["windSpeed", "", None]}},
        })
        self.assertEqual(clean["apiBaseUrl"], "http://127.0.0.1:8000")
        self.assertEqual(clean["endpoints"]["10.0.0.5:4001"], {"mode": "server", "csvFields": ["windSpeed", None, None]})
        self.assertEqual(clean["postIntervalSeconds"], 2)

        for bad in (
            {"apiBaseUrl": "ftp://x"},
            {"postIntervalSeconds": 0},
            {"staleAfterSeconds": "5"},
            {"endpoints": {"nocolon": {}}},
            {"endpoints": {"h:99999": {}}},
            {"endpoints": {"h:1": {"parser": "bogus"}}},
            {"endpoints": {"h:1": {"scale": {"windSpeed": 0}}}},
            {"endpoints": {"h:1": {"csvFields": ["nope"]}}},
            {"endpoints": {"h:1": {"encoding": "not-a-codec"}}},
            {"endpoints": {"h:1": {"pollIntervalSeconds": 0}}},
            {"endpoints": {"h:1": {"pollIntervalSeconds": "1"}}},
            {"endpoints": {"h:1": {"pollCommand": "x" * 33}}},
        ):
            with self.assertRaises(ValueError, msg=str(bad)):
                live_collector.normalize_settings(bad)

        polled = live_collector.normalize_settings(
            {"endpoints": {"h:1": {"pollIntervalSeconds": 2, "pollCommand": " ?Q "}}}
        )
        self.assertEqual(
            polled["endpoints"]["h:1"], {"pollIntervalSeconds": 2, "pollCommand": "?Q"}
        )

    def test_defaults_file_is_created_and_invalid_values_fall_back(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collector_config.json"
            settings = load_settings(path)
            self.assertTrue(path.exists())
            self.assertEqual(settings["postIntervalSeconds"], 2)

            path.write_text(json.dumps({"postIntervalSeconds": -5, "staleAfterSeconds": 20}), encoding="utf-8")
            settings = load_settings(path)
            self.assertEqual(settings["postIntervalSeconds"], 2)
            self.assertEqual(settings["staleAfterSeconds"], 20)


if __name__ == "__main__":
    unittest.main()
