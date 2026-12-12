import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from access_control import AccessControl
from dashboard_layout import DashboardLayoutStore
from history_store import HistoryStore
from maintenance import MaintenanceManager
from station_config import StationConfigStore
from weather_server import WeatherHTTPServer, WeatherRequestHandler
from directory_auth import DirectoryUnavailable
from station_fixtures import STATIONS


class QuietHandler(WeatherRequestHandler):
    def log_message(self, format_string, *args):
        pass


class WeatherServerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        base_path = Path(self.temp_dir.name)
        self.store = HistoryStore(base_path / "history.sqlite3")
        self.simulator_store = HistoryStore(base_path / "simulator.sqlite3")
        self.station_config = StationConfigStore(base_path / "station_config.json")
        self.station_config.save(STATIONS)
        (base_path / "preferences.html").write_text("Alert thresholds", encoding="utf-8")
        (base_path / "speed-units.js").write_text("window.WindSpeedUnits = {};", encoding="utf-8")
        self.access_control = AccessControl(base_path / "users.json")
        self.access_control.create_initial_admin("testadmin", "a test administrator password")
        handler = type(
            "TestWeatherHandler",
            (QuietHandler,),
            {
                "store": self.store,
                "simulator_store": self.simulator_store,
                "station_config": self.station_config,
                "access_control": self.access_control,
                "collector_token": "test-collector-token",
                "maintenance": MaintenanceManager(
                    base_path,
                    self.store,
                    self.station_config,
                    base_path / "collector_config.json",
                ),
                "collector_config_path": base_path / "collector_config.json",
                "directory": str(base_path),
                "data_directory": base_path,
            },
        )
        self.handler_class = handler
        self.server = WeatherHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

        remote_handler = type(
            "RemoteTestWeatherHandler",
            (handler,),
            {
                "_is_secure_transport": lambda request_handler: True,
                "_is_loopback_request": lambda request_handler: False,
            },
        )
        self.remote_server = WeatherHTTPServer(("127.0.0.1", 0), remote_handler)
        self.remote_thread = threading.Thread(
            target=self.remote_server.serve_forever,
            daemon=True,
        )
        self.remote_thread.start()
        self.remote_base_url = f"http://127.0.0.1:{self.remote_server.server_port}"
        self.admin_cookie, self.admin_csrf = self._login(
            self.base_url,
            "testadmin",
            "a test administrator password",
        )
        self.remote_cookie = None
        self.remote_csrf = None

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.remote_server.shutdown()
        self.remote_server.server_close()
        self.remote_thread.join(timeout=2)
        self.temp_dir.cleanup()

    @staticmethod
    def _login(base_url, username, password):
        request = Request(
            base_url + "/api/auth/login",
            data=json.dumps({"username": username, "password": password}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=3) as response:
            payload = json.loads(response.read())
            cookie = response.headers.get("Set-Cookie").split(";", 1)[0]
            return cookie, payload["csrfToken"]

    def request_json(self, path, method="GET", payload=None):
        data = None
        headers = {"Cookie": self.admin_cookie}
        if method in {"POST", "PUT"}:
            headers["X-CSRF-Token"] = self.admin_csrf
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        request = Request(
            self.base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        with urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read())

    def request_as_client(self, path, method="GET", payload=None):
        data = None
        headers = {}
        if self.remote_cookie:
            headers["Cookie"] = self.remote_cookie
        if self.remote_csrf and method in {"POST", "PUT"}:
            headers["X-CSRF-Token"] = self.remote_csrf
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(
            self.remote_base_url + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=3) as response:
                result = json.loads(response.read())
                if path == "/api/auth/login" and response.status == 200:
                    self.remote_cookie = response.headers.get("Set-Cookie").split(";", 1)[0]
                    self.remote_csrf = result["csrfToken"]
                return response.status, result
        except HTTPError as error:
            body = error.read()
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = body.decode("utf-8", errors="replace")
            return error.code, payload

    def test_directory_login_uses_group_role_and_keeps_recovery_local(self):
        provider = Mock()
        provider.authenticate.return_value = {
            "username": "ad:12345678-1234-5678-90ab-123456789abc",
            "displayName": "operator@example.test", "role": "viewer",
        }
        self.handler_class.directory_auth = provider
        status, payload = self.request_as_client("/api/auth/login", "POST", {
            "username": "operator", "password": "directory password",
            "authSource": "directory",
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["role"], "viewer")
        status, session = self.request_as_client("/api/auth/me")
        self.assertEqual(session["authSource"], "directory")
        self.assertEqual(len(self.access_control.list_users()), 2)
        _, stations = self.request_as_client("/api/stations")
        self.assertEqual([station["stationId"] for station in stations["stations"]], ["1"])
        timestamp = datetime.now(timezone.utc).isoformat()
        denied_query = urlencode({"stationId": "2", "start": timestamp, "end": timestamp})
        for path in (
            f"/api/history?{denied_query}", f"/api/reports?{denied_query}",
            "/api/events?stationId=2",
            "/api/history/nearest?" + urlencode({"stationId": "2", "timestamp": timestamp}),
        ):
            status, _ = self.request_as_client(path)
            self.assertEqual(status, 404, path)
        status, _ = self.request_as_client("/api/preferences", "PUT", {
            "temperatureUnit": "f", "theme": "ocean",
        })
        self.assertEqual(status, 200)
        layout = DashboardLayoutStore(Path(self.temp_dir.name) / "dashboard_layout.json")
        self.handler_class.dashboard_layout = layout
        layout.save_state({"Second": {"widgets": [
            {"id": "wind-speed", "type": "wind-speed", "station": "2"},
        ], "hidden": []}}, "Second")
        _, stations = self.request_as_client("/api/stations")
        self.assertEqual([station["stationId"] for station in stations["stations"]], ["2"])
        status, _ = self.request_as_client("/api/admin/users")
        self.assertEqual(status, 403)
        status, _ = self.request_as_client("/api/auth/change-password", "POST", {
            "currentPassword": "directory password", "newPassword": "new directory password",
        })
        self.assertEqual(status, 403)
        stable_identity = provider.authenticate.return_value["username"]
        provider.authenticate.return_value["displayName"] = "renamed@example.test"
        status, _ = self.request_as_client("/api/auth/login", "POST", {
            "username": "renamed", "password": "directory password", "authSource": "directory",
        })
        self.assertEqual(status, 200)
        _, preferences = self.request_as_client("/api/preferences")
        self.assertEqual(preferences["preferences"]["temperatureUnit"], "f")
        _, stations = self.request_as_client("/api/stations")
        self.assertEqual([station["stationId"] for station in stations["stations"]], ["2"])
        self.request_json("/api/admin/users", "PUT", {
            "username": stable_identity, "enabled": False,
        })
        status, _ = self.request_as_client("/api/preferences")
        self.assertEqual(status, 401)
        provider.authenticate.side_effect = DirectoryUnavailable("test outage")
        status, _ = self.request_as_client("/api/auth/login", "POST", {
            "username": "operator", "password": "password", "authSource": "directory",
        })
        self.assertEqual(status, 503)
        status, local = self.request_as_client("/api/auth/login", "POST", {
            "username": "testadmin", "password": "a test administrator password",
        })
        self.assertEqual(status, 200)
        self.assertEqual(local["role"], "admin")

    def test_directory_login_rejects_plain_http_even_on_loopback(self):
        provider = Mock()
        self.handler_class.directory_auth = provider
        with self.assertRaises(HTTPError) as raised:
            self.request_json("/api/auth/login", "POST", {
                "username": "operator", "password": "password", "authSource": "directory",
            })
        self.assertEqual(raised.exception.code, 403)
        provider.authenticate.assert_not_called()

    def test_dashboard_layout_is_admin_editable_and_shared(self):
        self.handler_class.dashboard_layout = DashboardLayoutStore(
            Path(self.temp_dir.name) / "dashboard_layout.json"
        )
        _, initial = self.request_json("/api/dashboard-layout")
        self.assertEqual(initial["order"], [])
        self.request_json("/api/dashboard-layout", "PUT", {"order": ["b", "a"]})
        self.access_control.create_user("viewer", "a viewer password")
        self.request_as_client("/api/auth/login", "POST", {
            "username": "viewer", "password": "a viewer password",
        })
        _, shared = self.request_as_client("/api/dashboard-layout")
        self.assertEqual(shared["order"], ["b", "a"])
        status, _ = self.request_as_client("/api/dashboard-layout", "PUT", {"order": ["a"]})
        self.assertEqual(status, 403)
        for bad in ({"order": ["a", "a"]}, {"order": "a"}, {"order": ["bad id"]}):
            with self.assertRaises(HTTPError) as raised:
                self.request_json("/api/dashboard-layout", "PUT", bad)
            self.assertEqual(raised.exception.code, 400)

    def test_layouts_support_hidden_widgets_and_named_layouts(self):
        self.handler_class.dashboard_layout = DashboardLayoutStore(
            Path(self.temp_dir.name) / "dashboard_layout.json"
        )
        layouts = {
            "Default": {"order": ["a", "b"], "hidden": []},
            "Compact": {"order": ["b"], "hidden": ["a"]},
        }
        _, saved = self.request_json(
            "/api/dashboard-layout", "PUT", {"layouts": layouts, "active": "Compact"},
        )
        self.assertEqual(saved["hidden"], ["a"])
        _, loaded = self.request_json("/api/dashboard-layout")
        self.assertEqual(loaded["active"], "Compact")
        self.assertEqual(set(loaded["layouts"]), {"Default", "Compact"})
        with self.assertRaises(HTTPError) as raised:
            self.request_json(
                "/api/dashboard-layout", "PUT", {"layouts": layouts, "active": "Missing"},
            )
        self.assertEqual(raised.exception.code, 400)

    def test_layout_widgets_bind_stations_and_assignments_support_lists(self):
        self.handler_class.dashboard_layout = DashboardLayoutStore(
            Path(self.temp_dir.name) / "dashboard_layout.json"
        )
        layouts = {
            "Default": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": "0"},
                {"id": "wind-speed-2", "type": "wind-speed", "station": "2"},
            ], "hidden": ["wind-speed-2"]},
            "Wall": {"widgets": [
                {"id": "wind-direction", "type": "wind-direction", "station": ""},
            ], "hidden": []},
        }
        _, saved = self.request_json(
            "/api/dashboard-layout", "PUT", {"layouts": layouts, "active": "Default"},
        )
        self.assertEqual(
            saved["layouts"]["Default"]["widgets"][1],
            {"id": "wind-speed-2", "type": "wind-speed", "station": "2"},
        )
        self.assertEqual(saved["order"], ["wind-speed", "wind-speed-2"])
        for bad in (
            {"widgets": [{"id": "a", "type": "a"}, {"id": "a", "type": "b"}]},
            {"widgets": [{"id": "a", "type": "bad type!"}]},
            {"widgets": [{"id": "a", "type": "a", "station": "bad station!"}]},
        ):
            with self.assertRaises(HTTPError) as raised:
                self.request_json(
                    "/api/dashboard-layout", "PUT",
                    {"layouts": {"Default": bad}, "active": "Default"},
                )
            self.assertEqual(raised.exception.code, 400)

        self.access_control.create_user("viewer", "a viewer password")
        self.request_json("/api/dashboard-layout/assignment", "PUT", {
            "username": "viewer", "layouts": ["Wall", "Default"],
        })
        self.request_as_client("/api/auth/login", "POST", {
            "username": "viewer", "password": "a viewer password",
        })
        _, shared = self.request_as_client("/api/dashboard-layout")
        self.assertEqual(shared["assigned"], ["Wall", "Default"])
        self.assertEqual(set(shared["layouts"]), {"Wall", "Default"})
        self.assertEqual(shared["assignments"], {})

        self.request_json("/api/dashboard-layout/assignment", "PUT", {
            "username": "viewer", "layouts": [],
        })
        _, unassigned = self.request_as_client("/api/dashboard-layout")
        self.assertEqual(unassigned["assigned"], [])
        self.assertEqual(set(unassigned["layouts"]), {"Default"})

    def test_health_and_audit_log_are_admin_only_and_record_changes(self):
        store = DashboardLayoutStore(Path(self.temp_dir.name) / "layout_assign.json")
        store.save_state({"Default": {"order": [], "hidden": []}, "Wall": {"order": ["a"], "hidden": []}}, "Default")
        store.set_assignment("Viewer", "Wall")
        self.assertEqual(store.get_state()["assignments"], {"viewer": ["Wall"]})
        store.save_state({"Default": {"order": [], "hidden": []}}, "Default")
        self.assertEqual(store.get_state()["assignments"], {})
        with self.assertRaises(ValueError):
            store.set_assignment("viewer", "Nope")

        from operations import AuditLog
        self.handler_class.audit_log = AuditLog(Path(self.temp_dir.name) / "audit.jsonl")
        self.handler_class.dashboard_layout = DashboardLayoutStore(
            Path(self.temp_dir.name) / "dashboard_layout.json"
        )
        self.request_json("/api/dashboard-layout", "PUT", {"order": ["a"]})
        _, audit = self.request_json("/api/admin/audit")
        self.assertEqual(audit["entries"][0]["user"], "testadmin")
        self.assertIn("/api/dashboard-layout", audit["entries"][0]["action"])
        _, health = self.request_json("/api/health")
        self.assertIn("warnings", health)
        self.assertIn("disks", health)
        self.assertEqual(
            {station["stationId"] for station in health["stations"]},
            {station["stationId"] for station in STATIONS if station.get("enabled", True)},
        )
        self.access_control.create_user("viewer", "a viewer password")
        self.request_as_client("/api/auth/login", "POST", {
            "username": "viewer", "password": "a viewer password",
        })
        for path in ("/api/health", "/api/admin/audit"):
            status, _ = self.request_as_client(path)
            self.assertEqual(status, 403)

    def test_server_control_is_admin_csrf_and_launcher_protected(self):
        request = Request(
            self.base_url + "/api/admin/server-action",
            data=b'{"action":"stop"}',
            headers={
                "Cookie": self.admin_cookie,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as missing_csrf:
            urlopen(request, timeout=3)
        self.assertEqual(missing_csrf.exception.code, 403)

        with patch.dict(os.environ, {"WEATHER_LAUNCHER_PID": str(os.getpid())}):
            with patch("weather_server.os.getppid", return_value=os.getpid()):
                for action, filename in (
                    ("restart", ".restart-request"),
                    ("stop", ".stop-request"),
                ):
                    status, payload = self.request_json(
                        "/api/admin/server-action", "POST", {"action": action},
                    )
                    self.assertEqual(status, 202)
                    self.assertEqual(payload, {"ok": True, "action": action})
                    request_path = Path(self.temp_dir.name) / filename
                    self.assertEqual(request_path.read_text(encoding="ascii"), str(os.getpid()))
                    request_path.unlink()

                with self.assertRaises(HTTPError) as invalid:
                    self.request_json(
                        "/api/admin/server-action", "POST", {"action": "anything"},
                    )
                self.assertEqual(invalid.exception.code, 400)

        with patch.dict(os.environ, {"WEATHER_LAUNCHER_PID": ""}):
            with self.assertRaises(HTTPError) as not_supervised:
                self.request_json(
                    "/api/admin/server-action", "POST", {"action": "restart"},
                )
            self.assertEqual(not_supervised.exception.code, 503)

        self.access_control.create_user("viewer", "a viewer password", "viewer")
        status, _ = self.request_as_client("/api/auth/login", "POST", {
            "username": "viewer", "password": "a viewer password",
        })
        self.assertEqual(status, 200)
        status, _ = self.request_as_client(
            "/api/admin/server-action", "POST", {"action": "stop"},
        )
        self.assertEqual(status, 403)

    def test_preferences_are_private_persistent_and_csrf_protected(self):
        _, payload = self.request_json("/api/preferences")
        self.assertEqual(payload["preferences"]["temperatureUnit"], "c")
        self.request_json("/api/preferences", "PUT", {
            "temperatureUnit": "f", "theme": "ocean",
        })
        cookie, token = self._login(
            self.base_url, "testadmin", "a test administrator password",
        )
        self.admin_cookie, self.admin_csrf = cookie, token
        _, saved = self.request_json("/api/preferences")
        self.assertEqual(saved["preferences"]["temperatureUnit"], "f")
        self.assertEqual(saved["preferences"]["theme"], "ocean")
        with self.assertRaises(HTTPError) as invalid:
            self.request_json("/api/preferences", "PUT", {"username": "other-user"})
        self.assertEqual(invalid.exception.code, 400)
        self.access_control.create_user("viewer", "a viewer password")
        self.request_as_client("/api/auth/login", "POST", {
            "username": "viewer", "password": "a viewer password",
        })
        _, viewer = self.request_as_client("/api/preferences")
        self.assertEqual(viewer["preferences"]["temperatureUnit"], "c")
        self.remote_csrf = None
        status, _ = self.request_as_client("/api/preferences", "PUT", {"theme": "ember"})
        self.assertEqual(status, 403)
        status, _ = self.request_as_client("/api/preferences", "PUT", {"username": "testadmin"})
        self.assertEqual(status, 403)
        self.remote_cookie = None
        status, _ = self.request_as_client("/api/preferences")
        self.assertEqual(status, 401)

    def test_remote_clients_are_read_only_and_limited_to_live_data(self):
        _, local_access = self.request_json("/api/auth/me")
        self.assertEqual(local_access["role"], "admin")

        status, _ = self.request_as_client("/api/stations")
        self.assertEqual(status, 401)
        self.access_control.create_user("vlanviewer", "a test viewer password", "viewer")
        status, login = self.request_as_client(
            "/api/auth/login",
            "POST",
            {"username": "vlanviewer", "password": "a test viewer password"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(login["role"], "viewer")

        timestamp = datetime.now(timezone.utc).isoformat()
        self.simulator_store.record_reading(
            "0",
            "St. Kilda TOTH",
            timestamp,
            {"windSpeed": 15},
        )
        self.store.record_reading(
            "1",
            "St. Kilda BOTH",
            timestamp,
            {"windSpeed": 22},
        )
        self.store.record_reading(
            "legacy-orphan",
            "Unconfigured Legacy Station",
            timestamp,
            {"windSpeed": 88},
        )

        status, access = self.request_as_client("/api/access")
        self.assertEqual(status, 200)
        self.assertEqual(access["role"], "viewer")
        self.assertTrue(access["readOnly"])

        preferences_request = Request(
            self.remote_base_url + "/preferences.html",
            headers={"Cookie": self.remote_cookie},
        )
        with urlopen(preferences_request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"Alert thresholds", response.read())

        speed_units_request = Request(
            self.remote_base_url + "/speed-units.js",
            headers={"Cookie": self.remote_cookie},
        )
        with urlopen(speed_units_request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"WindSpeedUnits", response.read())

        status, payload = self.request_as_client("/api/stations")
        self.assertEqual(status, 200)
        self.assertEqual(payload["access"], "viewer")
        stations = {station["stationId"]: station for station in payload["stations"]}
        self.assertEqual(set(stations), {"1"})
        self.assertTrue(all(station["dataSource"] == "live" for station in stations.values()))

        live_query = urlencode({
            "stationId": "1",
            "start": timestamp,
            "end": timestamp,
        })
        status, history = self.request_as_client(f"/api/history?{live_query}")
        self.assertEqual(status, 200)
        self.assertEqual(history["readings"][0]["windSpeed"], 22)

        simulator_query = urlencode({
            "stationId": "0",
            "start": timestamp,
            "end": timestamp,
        })
        status, _ = self.request_as_client(f"/api/history?{simulator_query}")
        self.assertEqual(status, 404)

        orphan_query = urlencode({
            "stationId": "legacy-orphan",
            "start": timestamp,
            "end": timestamp,
        })
        status, _ = self.request_as_client(f"/api/history?{orphan_query}")
        self.assertEqual(status, 404)

        simulator_timestamp_query = urlencode({
            "stationId": "0",
            "timestamp": timestamp,
        })
        simulator_range_query = urlencode({
            "stationId": "0",
            "start": timestamp,
            "end": timestamp,
        })
        for path in (
            f"/api/history/nearest?{simulator_timestamp_query}",
            f"/api/reports?{simulator_range_query}",
            f"/api/events?{simulator_range_query}",
        ):
            with self.subTest(path=path):
                status, _ = self.request_as_client(path)
                self.assertEqual(status, 404)

        for path in (
            "/settings.html",
            "/api/station-config",
            "/history_live.sqlite3",
            "/station_config.json",
            "/weather_server.py",
            "/weather.xml",
            "/simulator_data/0.xml",
        ):
            with self.subTest(path=path):
                status, _ = self.request_as_client(path)
                self.assertIn(status, {403, 404})

        status, _ = self.request_as_client(
            "/api/station-config",
            "PUT",
            {"stations": self.station_config.get_stations()},
        )
        self.assertEqual(status, 403)

        for path, payload in (
            ("/api/readings", {"stationId": "1", "readings": {"windSpeed": 1}}),
            ("/api/alerts", {"stationId": "1", "alerts": []}),
        ):
            with self.subTest(path=path):
                status, _ = self.request_as_client(path, "POST", payload)
                self.assertEqual(status, 403)

    def test_admin_can_create_update_and_disable_viewer_accounts(self):
        status, created = self.request_json(
            "/api/admin/users",
            "POST",
            {
                "username": "shiftviewer",
                "password": "a strong viewer password",
                "role": "viewer",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["user"]["role"], "viewer")
        self.assertNotIn("passwordHash", created["user"])

        status, users = self.request_json("/api/admin/users")
        self.assertEqual(status, 200)
        self.assertIn("shiftviewer", [user["username"] for user in users["users"]])

        status, updated = self.request_json(
            "/api/admin/users",
            "PUT",
            {"username": "shiftviewer", "password": "reset viewer password"},
        )
        self.assertEqual(status, 200)
        self.assertTrue(updated["user"]["enabled"])

        status, _ = self.request_as_client(
            "/api/auth/login",
            "POST",
            {"username": "shiftviewer", "password": "reset viewer password"},
        )
        self.assertEqual(status, 200)

        status, updated = self.request_json(
            "/api/admin/users",
            "PUT",
            {"username": "shiftviewer", "enabled": False},
        )
        self.assertEqual(status, 200)
        self.assertFalse(updated["user"]["enabled"])

        status, _ = self.request_as_client(
            "/api/auth/login",
            "POST",
            {"username": "shiftviewer", "password": "reset viewer password"},
        )
        self.assertEqual(status, 401)

    def test_viewer_locations_follow_visible_widgets_in_assigned_layouts(self):
        layout = DashboardLayoutStore(Path(self.temp_dir.name) / "dashboard_layout.json")
        self.handler_class.dashboard_layout = layout
        layouts = {
            "Default": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": "1"},
            ], "hidden": []},
            "Second": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": "2"},
                {"id": "wind-direction", "type": "wind-direction", "station": "1"},
                {"id": "station-overview", "type": "station-overview", "station": "1"},
            ], "hidden": ["wind-direction"]},
            "Automatic": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": ""},
                {"id": "environmental", "type": "environmental", "station": "0"},
            ], "hidden": []},
        }
        layout.save_state(layouts, "Default")
        self.access_control.create_user(
            "layoutviewer", "a strong viewer password", "viewer", allowed_station_ids=[]
        )
        self.request_as_client("/api/auth/login", "POST", {
            "username": "layoutviewer", "password": "a strong viewer password",
        })

        def stations():
            status, payload = self.request_as_client("/api/stations")
            self.assertEqual(status, 200)
            return [station["stationId"] for station in payload["stations"]]

        self.assertEqual(stations(), ["1"])
        layout.set_assignment("layoutviewer", ["Second"])
        self.assertEqual(stations(), ["2"])
        timestamp = datetime.now(timezone.utc).isoformat()
        for endpoint in ("history", "reports", "events", "history/nearest"):
            query = urlencode({
                "stationId": "1", "start": timestamp, "end": timestamp, "timestamp": timestamp,
            })
            status, _ = self.request_as_client(f"/api/{endpoint}?{query}")
            self.assertEqual(status, 404, endpoint)

        layout.set_assignment("layoutviewer", ["Second", "Automatic"])
        self.assertEqual(stations(), ["1", "2"])
        layouts["Second"]["hidden"] = ["wind-speed"]
        layout.save_state(layouts, "Default")
        self.assertEqual(stations(), ["1"])
        layout.set_assignment("layoutviewer", ["Second"])
        self.assertEqual(stations(), ["1"])
        layouts["Second"]["hidden"] = ["wind-speed", "wind-direction"]
        layout.save_state(layouts, "Default")
        self.assertEqual(stations(), [])
        layout.set_assignment("layoutviewer", [])
        self.assertEqual(stations(), ["1"])
        layout.set_assignment("layoutviewer", ["Automatic"])
        configured = self.station_config.get_stations()
        configured[1]["enabled"] = False
        self.station_config.save(configured)
        self.assertEqual(stations(), ["2"])
        configured[2]["enabled"] = False
        self.station_config.save(configured)
        self.assertEqual(stations(), [])

    def test_viewer_location_access_limits_station_health_history_and_reports(self):
        layout = DashboardLayoutStore(Path(self.temp_dir.name) / "dashboard_layout.json")
        self.handler_class.dashboard_layout = layout
        layout.save_state({
            "First": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": "1"},
            ], "hidden": []},
            "Second": {"widgets": [
                {"id": "wind-speed", "type": "wind-speed", "station": "2"},
            ], "hidden": []},
        }, "First")
        self.access_control.create_user(
            "locationviewer",
            "a strong viewer password",
            "viewer",
            allowed_station_ids=["1"],
        )
        timestamp = datetime.now(timezone.utc).isoformat()
        for station_id in ("1", "2"):
            self.store.record_reading(
                station_id,
                f"Location {station_id}",
                timestamp,
                {"windSpeed": 12},
            )

        status, _ = self.request_as_client(
            "/api/auth/login",
            "POST",
            {
                "username": "locationviewer",
                "password": "a strong viewer password",
            },
        )
        self.assertEqual(status, 200)

        status, payload = self.request_as_client("/api/stations")
        self.assertEqual(status, 200)
        self.assertEqual(
            [station["stationId"] for station in payload["stations"]],
            ["1"],
        )

        allowed_query = urlencode({
            "stationId": "1",
            "start": timestamp,
            "end": timestamp,
        })
        allowed_nearest_query = urlencode({
            "stationId": "1",
            "timestamp": timestamp,
        })
        restricted_query = urlencode({
            "stationId": "2",
            "start": timestamp,
            "end": timestamp,
        })
        restricted_nearest_query = urlencode({
            "stationId": "2",
            "timestamp": timestamp,
        })
        for path in (
            f"/api/history?{allowed_query}",
            f"/api/history/nearest?{allowed_nearest_query}",
            f"/api/reports?{allowed_query}",
            f"/api/events?{allowed_query}",
        ):
            with self.subTest(path=path):
                status, _ = self.request_as_client(path)
                self.assertEqual(status, 200)

        for path in (
            f"/api/history?{restricted_query}",
            f"/api/history/nearest?{restricted_nearest_query}",
            f"/api/reports?{restricted_query}",
            f"/api/events?{restricted_query}",
        ):
            with self.subTest(path=path):
                status, _ = self.request_as_client(path)
                self.assertEqual(status, 404)

        status, _ = self.request_json("/api/dashboard-layout/assignment", "PUT", {
            "username": "locationviewer", "layouts": ["Second"],
        })
        self.assertEqual(status, 200)

        status, _ = self.request_as_client("/api/stations")
        self.assertEqual(status, 200)
        status, payload = self.request_as_client("/api/stations")
        self.assertEqual(status, 200)
        self.assertEqual(
            [station["stationId"] for station in payload["stations"]],
            ["2"],
        )

    def test_admin_rejects_obsolete_location_access_updates(self):
        for method in ("POST", "PUT"):
            request = Request(
                self.base_url + "/api/admin/users",
                data=json.dumps({
                    "username": "locationviewer",
                    "password": "a strong viewer password",
                    "role": "viewer",
                    "allowedStationIds": ["1"],
                }).encode("utf-8"),
                headers={
                    "Cookie": self.admin_cookie,
                    "X-CSRF-Token": self.admin_csrf,
                    "Content-Type": "application/json",
                },
                method=method,
            )
            with self.subTest(method=method):
                with self.assertRaises(HTTPError) as raised:
                    urlopen(request, timeout=3)
                self.assertEqual(raised.exception.code, 400)
                self.assertIn("layout assignments", raised.exception.read().decode())

    def test_user_can_change_password_and_old_session_is_revoked(self):
        status, response = self.request_json(
            "/api/auth/change-password",
            "POST",
            {
                "currentPassword": "a test administrator password",
                "newPassword": "a replacement administrator password",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(response["ok"])

        request = Request(
            self.base_url + "/api/auth/me",
            headers={"Cookie": self.admin_cookie},
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 401)

        new_cookie, _ = self._login(
            self.base_url,
            "testadmin",
            "a replacement administrator password",
        )
        request = Request(
            self.base_url + "/api/auth/me",
            headers={"Cookie": new_cookie},
        )
        with urlopen(request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["username"], "testadmin")

    def test_password_change_rejects_incorrect_current_password(self):
        request = Request(
            self.base_url + "/api/auth/change-password",
            data=json.dumps({
                "currentPassword": "incorrect current password",
                "newPassword": "a replacement administrator password",
            }).encode("utf-8"),
            headers={
                "Cookie": self.admin_cookie,
                "X-CSRF-Token": self.admin_csrf,
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 400)

    def test_configuration_write_requires_csrf_token(self):
        request = Request(
            self.base_url + "/api/station-config",
            data=json.dumps({"stations": self.station_config.get_stations()}).encode("utf-8"),
            headers={
                "Cookie": self.admin_cookie,
                "Content-Type": "application/json",
            },
            method="PUT",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 403)

    def test_admin_cannot_lock_out_own_account(self):
        request = Request(
            self.base_url + "/api/admin/users",
            data=json.dumps({"username": "testadmin", "enabled": False}).encode("utf-8"),
            headers={
                "Cookie": self.admin_cookie,
                "X-CSRF-Token": self.admin_csrf,
                "Content-Type": "application/json",
            },
            method="PUT",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 400)
        response = json.loads(raised.exception.read())
        self.assertIn("another administrator", response["error"])

    def test_admin_can_open_preferences(self):
        request = Request(
            self.base_url + "/preferences.html",
            headers={"Cookie": self.admin_cookie},
        )
        with urlopen(request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"Alert thresholds", response.read())

    def test_only_admin_can_fetch_enabled_simulator_feed(self):
        self.handler_class.data_directory = Path(self.temp_dir.name) / "operational"
        feed_directory = self.handler_class.data_directory / "simulator_data"
        feed_directory.mkdir(parents=True)
        feed_path = feed_directory / "0.xml"
        feed_path.write_text("<weather><wind><speed>12</speed></wind></weather>", encoding="utf-8")

        admin_request = Request(
            self.base_url + "/simulator_data/0.xml",
            headers={"Cookie": self.admin_cookie},
        )
        with urlopen(admin_request, timeout=3) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"<speed>12</speed>", response.read())
        head_request = Request(admin_request.full_url, headers={"Cookie": self.admin_cookie}, method="HEAD")
        with urlopen(head_request, timeout=3) as response:
            self.assertEqual(int(response.headers["Content-Length"]), feed_path.stat().st_size)
            self.assertEqual(response.read(), b"")

        self.access_control.create_user("feedviewer", "a viewer password value", "viewer")
        status, _ = self.request_as_client(
            "/api/auth/login",
            "POST",
            {"username": "feedviewer", "password": "a viewer password value"},
        )
        self.assertEqual(status, 200)
        status, _ = self.request_as_client("/simulator_data/0.xml")
        self.assertEqual(status, 404)

    def test_history_endpoint_filters_range_and_nearest_lookup(self):
        for minute, speed in ((0, 10), (1, 20), (2, 30)):
            self.store.record_reading(
                "north",
                "North",
                f"2026-11-01T10:0{minute}:00Z",
                {"windSpeed": speed, "windDirection": 180},
            )

        query = urlencode({
            "stationId": "north",
            "start": "2026-11-01T10:01:00Z",
            "end": "2026-11-01T10:02:00Z",
        })
        status, response = self.request_json(f"/api/history?{query}")
        self.assertEqual(status, 200)
        self.assertEqual([row["windSpeed"] for row in response["readings"]], [20, 30])

        query = urlencode({
            "stationId": "north",
            "timestamp": "2026-11-01T10:01:40Z",
        })
        _, response = self.request_json(f"/api/history/nearest?{query}")
        self.assertEqual(response["reading"]["windSpeed"], 30)

    def test_ingest_and_alert_transition_endpoints(self):
        self.station_config.save(
            self.station_config.get_stations() + [{
                "stationId": "west",
                "name": "West Ridge",
                "enabled": True,
                "dataSource": "live",
                "devices": ["WindSonic"],
            }]
        )
        reading = {
            "stationId": "west",
            "stationName": "West Ridge",
            "timestamp": "2026-11-01T10:00:00Z",
            "readings": {"windSpeed": 48.5, "windDirection": 225},
        }
        status, inserted = self.request_json("/api/readings", "POST", reading)
        self.assertEqual(status, 201)
        self.assertTrue(inserted["inserted"])

        duplicate_status, duplicate = self.request_json("/api/readings", "POST", reading)
        self.assertEqual(duplicate_status, 200)
        self.assertFalse(duplicate["inserted"])

        alert_status, alert_response = self.request_json(
            "/api/alerts",
            "POST",
            {
                "stationId": "west",
                "timestamp": "2026-11-01T10:00:01Z",
                "alerts": [
                    {"sensor": "windSpeed", "severity": "WARNING", "value": 48.5, "threshold": 40}
                ],
            },
        )
        self.assertEqual(alert_status, 200)
        self.assertEqual(alert_response["transitions"], 1)

        query = urlencode({"stationId": "west", "order": "asc"})
        _, events = self.request_json(f"/api/events?{query}")
        self.assertIn(
            "ALERT_TRIGGERED",
            [event["event_type"] for event in events["events"]],
        )

        _, station_payload = self.request_json("/api/stations")
        west_station = next(
            station
            for station in station_payload["stations"]
            if station["stationId"] == "west"
        )
        self.assertEqual(west_station["name"], "West Ridge")

    def test_invalid_ingest_is_rejected(self):
        request = Request(
            self.base_url + "/api/readings",
            data=b'{"stationId":"","readings":{}}',
            headers={"Content-Type": "application/json", "X-Collector-Token": "test-collector-token"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 400)

    def test_station_health_reports_sensor_and_staleness_state(self):
        self.station_config.save(
            self.station_config.get_stations() + [{
                "stationId": "north",
                "name": "North Ridge",
                "enabled": True,
                "dataSource": "live",
                "devices": ["WindSonic"],
            }]
        )
        self.store.record_reading(
            "north",
            "North Ridge",
            "2026-11-01T10:00:00Z",
            {"windSpeed": 18.0, "windDirection": None},
        )

        status, response = self.request_json("/api/stations")

        self.assertEqual(status, 200)
        station = next(item for item in response["stations"] if item["stationId"] == "north")
        self.assertEqual(station["name"], "North Ridge")
        self.assertEqual(station["sensors"]["windSpeed"]["status"], "OK")
        self.assertEqual(station["sensors"]["windDirection"]["status"], "FAILED")

    def test_station_api_includes_configured_locations_and_device_capabilities(self):
        status, response = self.request_json("/api/stations")
        stations = {station["stationId"]: station for station in response["stations"]}

        self.assertEqual(status, 200)
        self.assertEqual(stations["0"]["name"], "St. Kilda TOTH")
        self.assertIn("electricField", stations["0"]["sensors"])
        self.assertNotIn("temperature", stations["1"]["sensors"])
        self.assertEqual(stations["1"]["status"], "OFFLINE")

    def test_station_api_hides_locations_not_in_configuration(self):
        self.store.record_reading(
            "deleted-location",
            "Deleted Location",
            "2026-11-01T10:00:00Z",
            {"windSpeed": 18},
        )
        self.simulator_store.record_reading(
            "deleted-simulator",
            "Deleted Simulator",
            "2026-11-01T10:00:00Z",
            {"windSpeed": 18},
        )

        status, response = self.request_json("/api/stations")

        self.assertEqual(status, 200)
        station_ids = {station["stationId"] for station in response["stations"]}
        self.assertEqual(station_ids, {"0", "1", "2"})

    def test_collector_configuration_can_be_read_saved_and_validated(self):
        status, payload = self.request_json("/api/collector-config")
        self.assertEqual(status, 200)
        settings = payload["settings"]
        self.assertEqual(settings["postIntervalSeconds"], 2)

        settings["staleAfterSeconds"] = 20
        settings["endpoints"] = {"10.0.0.5:4001": {"parser": "csv", "csvFields": ["windSpeed", None], "scale": {"windSpeed": 2}}}
        status, saved = self.request_json("/api/collector-config", "PUT", {"settings": settings})
        self.assertEqual(status, 200)
        self.assertEqual(saved["settings"]["endpoints"]["10.0.0.5:4001"]["csvFields"], ["windSpeed", None])
        _, reread = self.request_json("/api/collector-config")
        self.assertEqual(reread["settings"]["staleAfterSeconds"], 20)

        settings["staleAfterSeconds"] = 0
        with self.assertRaises(HTTPError) as error:
            self.request_json("/api/collector-config", "PUT", {"settings": settings})
        self.assertEqual(error.exception.code, 400)

    def test_maintenance_backup_restore_and_validation_endpoints(self):
        status, payload = self.request_json("/api/maintenance")
        self.assertEqual(status, 200)
        self.assertEqual(payload["settings"]["retentionDays"], 30)

        settings = dict(payload["settings"], retentionDays=45)
        status, saved = self.request_json("/api/maintenance", "PUT", {"settings": settings})
        self.assertEqual(saved["settings"]["retentionDays"], 45)
        with self.assertRaises(HTTPError) as error:
            self.request_json("/api/maintenance", "PUT", {"settings": dict(settings, retentionDays=1)})
        self.assertEqual(error.exception.code, 400)

        _, created = self.request_json("/api/maintenance/backup-settings", "POST", {})
        name = created["result"]["name"]
        self.assertIn(name, [item["name"] for item in created["status"]["backups"]["settings"]])

        stations = self.station_config.get_stations()
        stations[0]["name"] = "Changed after backup"
        self.station_config.save(stations)
        _, restored = self.request_json("/api/maintenance/restore-settings", "POST", {"name": name})
        self.assertIn("locations", restored["result"]["restored"])
        self.assertNotEqual(self.station_config.get_stations()[0]["name"], "Changed after backup")

        with self.assertRaises(HTTPError) as error:
            self.request_json("/api/maintenance/restore-settings", "POST", {"name": "../users.json"})
        self.assertEqual(error.exception.code, 400)

        self.store.record_reading("1", "St. Kilda BOTH", "2026-11-01T10:00:00Z", {"windSpeed": 22})
        _, data = self.request_json("/api/maintenance/backup-data", "POST", {})
        self.assertTrue(data["result"]["name"].endswith(".sqlite3.gz"))

    def test_viewer_cannot_use_maintenance_endpoints(self):
        self.access_control.create_user("viewer2", "a viewer password long enough", "viewer")
        self.request_as_client("/api/auth/login", "POST", {"username": "viewer2", "password": "a viewer password long enough"})
        for method, path in (("GET", "/api/maintenance"), ("POST", "/api/maintenance/thin")):
            try:
                status, _ = self.request_as_client(path, method, {} if method == "POST" else None)
            except HTTPError as error:
                status = error.code
            self.assertIn(status, {401, 403})

    def test_viewer_cannot_read_or_change_collector_configuration(self):
        self.access_control.create_user("viewer1", "a viewer password long enough", "viewer")
        self.request_as_client("/api/auth/login", "POST", {"username": "viewer1", "password": "a viewer password long enough"})
        for method, payload in (("GET", None), ("PUT", {"settings": {}})):
            try:
                status, _ = self.request_as_client("/api/collector-config", method, payload)
            except HTTPError as error:
                status = error.code
            self.assertIn(status, {401, 403})

    def test_location_data_can_be_exported_as_csv_then_deleted(self):
        self.store.record_reading("1", "St. Kilda BOTH", "2026-11-01T10:00:00Z", {"windSpeed": 22})
        request = Request(
            self.base_url + "/api/station-config/export?stationId=1",
            headers={"Cookie": self.admin_cookie},
        )
        with urlopen(request, timeout=3) as response:
            body = response.read().decode("utf-8-sig")
            self.assertIn("text/csv", response.headers["Content-Type"])
            self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn("recordType,stationId", body)
        self.assertIn("reading,1,St. Kilda BOTH,2026-11-01T10:00:00.000000+00:00,22.0", body)

        _, payload = self.request_json("/api/station-config")
        remaining = [s for s in payload["stations"] if s["stationId"] != "1"]
        status, _ = self.request_json("/api/station-config", "PUT", {"stations": remaining})
        self.assertEqual(status, 200)
        self.assertEqual(self.store.get_history("1"), [])
        _, station_payload = self.request_json("/api/stations")
        self.assertNotIn(
            "1",
            {station["stationId"] for station in station_payload["stations"]},
        )

    def test_station_configuration_can_be_saved(self):
        _, payload = self.request_json("/api/station-config")
        stations = payload["stations"]
        stations[1]["name"] = "BOTH Hill"

        status, response = self.request_json(
            "/api/station-config",
            "PUT",
            {"stations": stations},
        )

        self.assertEqual(status, 200)
        self.assertEqual(response["stations"][1]["name"], "BOTH Hill")

    def test_station_network_endpoints_can_be_saved_through_api(self):
        _, payload = self.request_json("/api/station-config")
        stations = payload["stations"]
        stations[1]["network"] = {
            "vlanId": "120",
            "subnet": "192.168.120.0/24",
            "sensors": {
                "windSpeed": {
                    "address": "192.168.120.21",
                    "port": "502",
                    "protocol": "Modbus TCP",
                },
            },
        }

        status, response = self.request_json(
            "/api/station-config",
            "PUT",
            {"stations": stations},
        )

        both_network = response["stations"][1]["network"]
        self.assertEqual(status, 200)
        self.assertEqual(both_network["vlanId"], "120")
        self.assertEqual(both_network["subnet"], "192.168.120.0/24")
        self.assertEqual(both_network["sensors"]["windSpeed"]["port"], "502")

    def test_api_reloads_station_source_saved_by_another_instance(self):
        external_config = StationConfigStore(self.station_config.path)
        stations = external_config.get_stations()
        stations[1]["dataSource"] = "simulator"
        external_config.save(stations)

        _, response = self.request_json("/api/station-config")
        both = next(
            station
            for station in response["stations"]
            if station["stationId"] == "1"
        )

        self.assertEqual(both["dataSource"], "simulator")

    def test_configured_locations_appear_without_readings_and_expose_capabilities(self):
        status, response = self.request_json("/api/stations")
        stations = {station["stationId"]: station for station in response["stations"]}

        self.assertEqual(status, 200)
        self.assertEqual(set(stations), {"0", "1", "2"})
        self.assertCountEqual(stations["1"]["capabilities"], ["windSpeed", "windDirection"])
        self.assertEqual(set(stations["1"]["sensors"]), {"windSpeed", "windDirection"})
        self.assertEqual(stations["1"]["status"], "OFFLINE")
        self.assertEqual(stations["1"]["sensors"]["windSpeed"]["status"], "NO DATA")

    def test_simulator_and_live_station_data_use_separate_databases(self):
        timestamp = datetime.now(timezone.utc).isoformat()
        self.simulator_store.record_reading(
            "0", "St. Kilda TOTH", timestamp, {"windSpeed": 15}
        )
        self.store.record_reading(
            "0", "St. Kilda TOTH", timestamp, {"windSpeed": 99}
        )
        self.store.record_reading(
            "1", "St. Kilda BOTH", timestamp, {"windSpeed": 22}
        )

        query = urlencode({"stationId": "0", "start": timestamp, "end": timestamp})
        _, simulator_response = self.request_json(f"/api/history?{query}")
        self.assertEqual(simulator_response["readings"][0]["windSpeed"], 15)

        query = urlencode({"stationId": "1", "start": timestamp, "end": timestamp})
        _, live_response = self.request_json(f"/api/history?{query}")
        self.assertEqual(live_response["readings"][0]["windSpeed"], 22)

    def test_live_collector_cannot_write_into_simulator_station(self):
        request = Request(
            self.base_url + "/api/readings",
            data=json.dumps({
                "stationId": "0",
                "timestamp": "2026-11-01T10:00:00Z",
                "readings": {"windSpeed": 20},
            }).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Collector-Token": "test-collector-token"},
            method="POST",
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 409)

    def test_collector_requires_credential_and_rejects_cross_origin_posts(self):
        body = json.dumps({
            "stationId": "1", "readings": {"windSpeed": 20}
        }).encode("utf-8")
        for headers, code in (
            ({"Content-Type": "text/plain", "Origin": "https://attacker.example"}, 403),
            ({"Content-Type": "application/json"}, 401),
            ({"Content-Type": "application/json", "X-Collector-Token": "incorrect"}, 401),
            ({"Content-Type": "application/json", "X-Collector-Token": "test-collector-token",
              "Sec-Fetch-Site": "cross-site"}, 403),
        ):
            with self.subTest(headers=headers):
                request = Request(self.base_url + "/api/readings", data=body, headers=headers)
                with self.assertRaises(HTTPError) as raised:
                    urlopen(request, timeout=3)
                self.assertEqual(raised.exception.code, code)
        self.assertEqual(self.store.get_history("1"), [])
        request = Request(self.base_url + "/api/readings", data=body, headers={
            "Content-Type": "application/json", "X-Collector-Token": "test-collector-token"
        })
        with urlopen(request, timeout=3) as response:
            self.assertEqual(response.status, 201)
        self.assertEqual(len(self.store.get_history("1")), 1)
        remote_request = Request(self.remote_base_url + "/api/readings", data=body, headers={
            "Content-Type": "application/json", "X-Collector-Token": "test-collector-token"
        })
        with self.assertRaises(HTTPError) as raised:
            urlopen(remote_request, timeout=3)
        self.assertEqual(raised.exception.code, 401)
        self.handler_class.collector_token = ""
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 401)

    def test_fresh_setup_requires_local_host_and_setup_challenge(self):
        self.handler_class.access_control = AccessControl(
            Path(self.temp_dir.name) / "fresh" / "users.json"
        )
        with urlopen(self.base_url + "/api/auth/status", timeout=3) as response:
            status = json.loads(response.read())
        self.assertTrue(status["setupRequired"])
        token = status["setupToken"]
        body = json.dumps({
            "username": "firstadmin", "password": "a fresh administrator password"
        }).encode("utf-8")
        for headers in (
            {"Content-Type": "text/plain", "Origin": "https://attacker.example"},
            {"Content-Type": "application/json"},
            {"X-Setup-Token": "incorrect"},
            {"X-Setup-Token": token, "Origin": "null"},
            {"X-Setup-Token": token, "Host": "attacker.example"},
            {"X-Setup-Token": token, "Sec-Fetch-Site": "cross-site"},
        ):
            with self.subTest(headers=headers):
                with self.assertRaises(HTTPError) as raised:
                    urlopen(Request(self.base_url + "/api/auth/bootstrap", data=body, headers=headers), timeout=3)
                self.assertEqual(raised.exception.code, 403)
        rebound = Request(self.base_url + "/api/auth/status", headers={"Host": "attacker.example"})
        with urlopen(rebound, timeout=3) as response:
            self.assertNotIn("setupToken", json.loads(response.read()))
        request = Request(self.base_url + "/api/auth/bootstrap", data=body, headers={
            "Content-Type": "application/json", "X-Setup-Token": token, "Origin": self.base_url,
        })
        with urlopen(request, timeout=3) as response:
            self.assertEqual(response.status, 200)
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 400)
        with urlopen(self.base_url + "/api/auth/status", timeout=3) as response:
            self.assertNotIn("setupToken", json.loads(response.read()))

    def test_simulator_history_api_prunes_data_older_than_ten_minutes(self):
        now = datetime.now(timezone.utc)
        old_timestamp = (now - timedelta(minutes=11)).isoformat()
        self.simulator_store.record_reading(
            "0",
            "St. Kilda TOTH",
            old_timestamp,
            {"windSpeed": 10},
        )
        query = urlencode({
            "stationId": "0",
            "start": (now - timedelta(minutes=15)).isoformat(),
            "end": now.isoformat(),
        })

        status, response = self.request_json(f"/api/history?{query}")

        self.assertEqual(status, 200)
        self.assertEqual(response["readings"], [])
        self.assertEqual(self.simulator_store.get_history("0"), [])

    def test_simulator_pruning_throttle_is_per_server_and_expires(self):
        handler = object.__new__(self.handler_class)
        handler.server = self.server
        other_handler = object.__new__(self.handler_class)
        other_handler.server = self.remote_server
        with patch("weather_server.time.monotonic", return_value=0) as clock:
            with patch.object(self.simulator_store, "prune_before") as prune:
                handler._prune_simulator_store()
                handler._prune_simulator_store()
                self.assertEqual(prune.call_count, 1)
                other_handler._prune_simulator_store()
                self.assertEqual(prune.call_count, 2)
                clock.return_value = 14.999
                handler._prune_simulator_store()
                self.assertEqual(prune.call_count, 2)
                clock.return_value = 15
                handler._prune_simulator_store()
                self.assertEqual(prune.call_count, 3)

    def test_failed_simulator_pruning_is_retried_without_throttling(self):
        handler = object.__new__(self.handler_class)
        handler.server = self.server
        with patch("weather_server.time.monotonic", return_value=0):
            with patch.object(
                self.simulator_store, "prune_before", side_effect=[OSError("test failure"), {}]
            ) as prune:
                with self.assertRaisesRegex(OSError, "test failure"):
                    handler._prune_simulator_store()
                self.assertIsNone(self.server.last_simulator_prune)
                handler._prune_simulator_store()
                self.assertEqual(prune.call_count, 2)
                self.assertEqual(self.server.last_simulator_prune, 0)

    def test_report_endpoint_returns_range_aggregates(self):
        for minute, speed in ((0, 10), (1, 30)):
            self.store.record_reading(
                "north",
                "North Ridge",
                f"2026-11-01T10:0{minute}:00Z",
                {"windSpeed": speed, "windDirection": 180},
            )

        query = urlencode({
            "stationId": "north",
            "start": "2026-11-01T10:00:00Z",
            "end": "2026-11-01T10:01:00Z",
        })
        status, response = self.request_json(f"/api/reports?{query}")

        self.assertEqual(status, 200)
        self.assertEqual(response["report"]["sampleCount"], 2)
        self.assertEqual(response["report"]["sensors"]["windSpeed"]["average"], 20)

    def test_report_endpoint_rejects_reversed_range(self):
        query = urlencode({
            "stationId": "north",
            "start": "2026-11-01T10:01:00Z",
            "end": "2026-11-01T10:00:00Z",
        })
        request = Request(
            self.base_url + f"/api/reports?{query}",
            headers={"Cookie": self.admin_cookie},
        )
        with self.assertRaises(HTTPError) as raised:
            urlopen(request, timeout=3)
        self.assertEqual(raised.exception.code, 400)


if __name__ == "__main__":
    unittest.main()
