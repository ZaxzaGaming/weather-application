import csv
import json
import io
import hmac
import ipaddress
import os
import secrets
import ssl
import threading
import time
from http.cookies import SimpleCookie
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from access_control import AccessControl
from dashboard_layout import DashboardLayoutStore, station_ids_for_user
from operations import AuditLog, build_health
from directory_auth import ActiveDirectoryAuth, DirectoryUnavailable
from history_store import DEFAULT_STATION_ID, HistoryStore, normalize_timestamp
from live_collector import load_settings, save_settings
from maintenance import MaintenanceBusy, MaintenanceManager
from station_config import StationConfigStore
from app_paths import DATA_DIR, PROGRAM_DIR, INSTALLED, initialize_data_directory


BASE_DIR = PROGRAM_DIR
LIVE_DATABASE_PATH = DATA_DIR / "history_live.sqlite3"
SIMULATOR_DATABASE_PATH = DATA_DIR / "history_simulator.sqlite3"
PORT = int(os.environ.get("WEATHER_APP_PORT", "8000"))
HOST = os.environ.get("WEATHER_APP_HOST")
TLS_CERT_FILE = os.environ.get("WEATHER_TLS_CERT_FILE")
TLS_KEY_FILE = os.environ.get("WEATHER_TLS_KEY_FILE")
SESSION_COOKIE = "weather_session"
PUBLIC_STATIC_FILES = {
    "/login.html",
    "/login.js",
    "/style.css",
    "/app-version.js",
    "/app-version.json",
    "/favicon.svg",
    "/weather-app.ico",
}
AUTHENTICATED_STATIC_FILES = {
    "/index.html",
    "/history.html",
    "/reports.html",
    "/preferences.html",
    "/app.js",
    "/history.js",
    "/reports.js",
    "/preferences.js",
    "/theme.js",
    "/speed-units.js",
}
ADMIN_STATIC_FILES = {
    "/settings.html",
    "/users.html",
    "/users.js",
    "/health.html",
    "/health.js",
}


class WeatherHTTPServer(ThreadingHTTPServer):
    def __init__(self, *args, **kwargs):
        self.simulator_prune_lock = threading.Lock()
        self.server_action_lock = threading.Lock()
        self.last_simulator_prune = None
        self.setup_token = secrets.token_urlsafe(32)
        super().__init__(*args, **kwargs)


class WeatherRequestHandler(SimpleHTTPRequestHandler):
    directory_auth = None
    collector_token = os.environ.get("WEATHER_COLLECTOR_TOKEN", "")
    store = None
    simulator_store = None
    station_config = None
    access_control = None
    maintenance = None
    dashboard_layout = None
    audit_log = None
    collector_config_path = DATA_DIR / "collector_config.json"
    data_directory = DATA_DIR
    directory = str(BASE_DIR)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=self.directory, **kwargs)

    def end_headers(self):
        if not any(
            header.lower().startswith(b"cache-control:")
            for header in getattr(self, "_headers_buffer", [])
        ):
            # Static files must revalidate so UI updates appear without a hard refresh.
            self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        super().end_headers()

    def _send_json(self, status_code, payload, headers=None):
        self._response_status = status_code
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _one(query, key, default=None):
        values = query.get(key)
        return values[0] if values else default

    def _store_for_station(self, station_id):
        station = (
            self.station_config.get_station(station_id)
            if self.station_config is not None
            else None
        )
        if (
            station
            and station.get("dataSource") == "simulator"
            and self.simulator_store is not None
        ):
            self._prune_simulator_store()
            return self.simulator_store
        return self.store

    def _prune_simulator_store(self):
        # Pruning is a write; throttle it instead of running on every request.
        with self.server.simulator_prune_lock:
            now = time.monotonic()
            last_prune = self.server.last_simulator_prune
            if last_prune is not None and now - last_prune < 15:
                return
            self.simulator_store.prune_before(
                datetime.now(timezone.utc) - timedelta(minutes=10)
            )
            self.server.last_simulator_prune = now

    def _is_local_admin(self):
        session = self._current_session()
        return bool(session and session["role"] == "admin")

    def _is_loopback_request(self):
        try:
            address = self.client_address[0].split("%", 1)[0]
            return ipaddress.ip_address(address).is_loopback
        except (IndexError, ValueError):
            return False

    def _is_secure_transport(self):
        return isinstance(self.connection, ssl.SSLSocket)

    def _allow_browser_write(self):
        origin = self.headers.get("Origin")
        scheme = "https" if self._is_secure_transport() else "http"
        expected = f"{scheme}://{self.headers.get('Host', '')}"
        if (
            self.headers.get("Sec-Fetch-Site") == "cross-site"
            or (origin is not None and origin != expected)
        ):
            self._send_json(403, {"error": "cross-origin writes are not allowed"})
            return False
        return True


    def _is_local_setup_request(self):
        return (
            self._is_loopback_request()
            and self.headers.get("Host", "").lower() in {
                f"localhost:{self.server.server_port}",
                f"127.0.0.1:{self.server.server_port}",
                f"[::1]:{self.server.server_port}",
            }
        )


    def _session_token(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
            morsel = cookie.get(SESSION_COOKIE)
            return morsel.value if morsel else None
        except Exception:
            return None

    def _current_session(self):
        if self.access_control is None:
            return None
        return self.access_control.get_session(self._session_token())

    def _require_session(self, admin=False, csrf=False):
        session = self._current_session()
        if session is None:
            self._send_json(401, {"error": "login required"})
            return None
        if admin and session["role"] != "admin":
            self._send_json(403, {"error": "administrator access required"})
            return None
        if csrf:
            supplied = self.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(supplied, session["csrfToken"]):
                self._send_json(403, {"error": "invalid CSRF token"})
                return None
        return session

    def _client_can_read_station(self, station_id, session):
        if session["role"] == "admin":
            return True
        if not hasattr(self, "_layout_station_ids"):
            if self.station_config is not None:
                live_stations = [
                    station for station in self.station_config.get_stations()
                    if station["enabled"] and station["dataSource"] == "live"
                ]
            else:
                live_stations = self.store.get_stations()
            first_live = live_stations[0]["stationId"] if live_stations else None
            self._layout_station_ids = station_ids_for_user(
                self._dashboard_layout_state(), session["username"], first_live,
            )
        if station_id not in self._layout_station_ids:
            return False
        station = (
            self.station_config.get_station(station_id)
            if self.station_config is not None
            else None
        )
        if station is not None:
            return station["enabled"] and station["dataSource"] == "live"

        if self.station_config is not None:
            return False
        return any(item["stationId"] == station_id for item in self.store.get_stations())

    def _dashboard_layout_state(self):
        return (
            self.dashboard_layout.get_state() if self.dashboard_layout
            else {"order": [], "widgets": [], "hidden": [], "active": "Default",
                  "assignments": {},
                  "layouts": {"Default": {"widgets": [], "order": [], "hidden": []}}}
        )

    def _is_admin_simulator_feed(self, path, session):
        prefix = "/simulator_data/"
        if (
            session is None
            or session["role"] != "admin"
            or self.station_config is None
            or not path.startswith(prefix)
            or not path.endswith(".xml")
        ):
            return False
        station_id = path[len(prefix):-4]
        station = self.station_config.get_station(station_id)
        return bool(
            station
            and station["enabled"]
            and station["dataSource"] == "simulator"
        )

    def _deny_client(self, message="read-only client access"):
        self._send_json(403, {"error": message})

    def _session_cookie_header(self, token):
        secure = "; Secure" if self._is_secure_transport() else ""
        return f"{SESSION_COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800{secure}"

    def _clear_session_cookie_header(self):
        secure = "; Secure" if self._is_secure_transport() else ""
        return f"{SESSION_COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0{secure}"

    def _send_login_redirect(self):
        self.send_response(303)
        self.send_header("Location", "/login.html")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def _read_json_payload(self):
        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("invalid Content-Length") from error
        if content_length < 1 or content_length > 65536:
            raise ValueError("request body must be between 1 and 65536 bytes")
        payload = json.loads(self.rfile.read(content_length))
        if not isinstance(payload, dict):
            raise ValueError("JSON body must be an object")
        self._last_payload = payload
        return payload

    AUDIT_SKIP_PREFIXES = ("/api/auth/", "/api/readings", "/api/alerts")

    def _audited(self, handler):
        self._response_status = None
        self._last_payload = None
        handler()
        status = self._response_status
        if self.audit_log is None or status is None or not 200 <= status < 300:
            return
        path = urlsplit(self.path).path
        if path.startswith(self.AUDIT_SKIP_PREFIXES):
            return
        payload = self._last_payload or {}
        if path == "/api/preferences" and "thresholds" not in payload:
            return
        session = self._current_session()
        if session is None:
            return
        detail = ""
        if payload:
            detail = "fields: " + ", ".join(sorted(str(key) for key in payload)[:12])
            if isinstance(payload.get("username"), str):
                detail += f"; user: {payload['username']}"
        try:
            self.audit_log.record(
                session["username"], f"{self.command} {path}", detail,
            )
        except OSError as error:
            self.log_error("Audit log write failed: %s", error)

    def _serve_simulator_feed(self, path, head=False):
        station_id = path[len("/simulator_data/"):-4]
        feed = self.data_directory / "simulator_data" / f"{station_id}.xml"
        try:
            body = feed.read_bytes()
        except FileNotFoundError:
            self.send_error(404, "Simulator feed not available")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _serve_static_get(self, parsed):
        if parsed.path == "/":
            if self._current_session() is None:
                self._send_login_redirect()
                return
            self.path = "/index.html" + ("?" + parsed.query if parsed.query else "")
            super().do_GET()
            return

        if parsed.path in PUBLIC_STATIC_FILES:
            super().do_GET()
            return

        session = self._current_session()
        if session is None:
            self._send_login_redirect()
            return
        if self._is_admin_simulator_feed(parsed.path, session):
            self._serve_simulator_feed(parsed.path)
            return
        if parsed.path in ADMIN_STATIC_FILES and session["role"] != "admin":
            self.send_error(403, "Administrator access required")
            return
        if parsed.path not in AUTHENTICATED_STATIC_FILES | ADMIN_STATIC_FILES:
            self.send_error(404, "Not found")
            return

        super().do_GET()

    def do_HEAD(self):
        parsed = urlsplit(self.path)
        if parsed.path in PUBLIC_STATIC_FILES:
            super().do_HEAD()
            return
        if parsed.path == "/":
            if self._current_session() is None:
                self.send_error(401, "Login required")
                return
            self.path = "/index.html" + ("?" + parsed.query if parsed.query else "")
            super().do_HEAD()
            return
        session = self._current_session()
        if session is None:
            self.send_error(401, "Login required")
            return
        if self._is_admin_simulator_feed(parsed.path, session):
            self._serve_simulator_feed(parsed.path, head=True)
            return
        if parsed.path in ADMIN_STATIC_FILES and session["role"] != "admin":
            self.send_error(403, "Administrator access required")
            return
        if parsed.path not in AUTHENTICATED_STATIC_FILES | ADMIN_STATIC_FILES:
            self.send_error(404, "Not found")
            return
        super().do_HEAD()

    def do_GET(self):
        if hasattr(self, "_layout_station_ids"):
            del self._layout_station_ids
        parsed = urlsplit(self.path)
        query = parse_qs(parsed.query)

        if not parsed.path.startswith("/api/"):
            self._serve_static_get(parsed)
            return

        try:
            if parsed.path == "/api/auth/status":
                status = {
                    "setupRequired": not self.access_control.has_users(),
                    "directoryEnabled": self.directory_auth is not None,
                }
                if status["setupRequired"] and self._is_local_setup_request():
                    status["setupToken"] = self.server.setup_token
                self._send_json(200, status)
                return

            if parsed.path in {"/api/auth/me", "/api/access"}:
                session = self._require_session()
                if session is not None:
                    self._send_json(200, {
                        "username": session["username"],
                        "role": session["role"],
                        "readOnly": session["role"] != "admin",
                        "csrfToken": session["csrfToken"],
                        "authSource": session.get("authSource", "local"),
                        "displayName": session.get("displayName", session["username"]),
                    })
                return

            if parsed.path == "/api/preferences":
                session = self._require_session()
                if session is None:
                    return
                self._send_json(200, {
                    "preferences": self.access_control.profiles.preferences(session["username"]),
                })
                return

            if parsed.path == "/api/dashboard-layout":
                session = self._require_session()
                if session is None:
                    return
                state = self._dashboard_layout_state()
                assigned = state["assignments"].get(session["username"].lower()) or []
                if session["role"] != "admin":
                    visible = assigned or [state["active"]]
                    state["layouts"] = {
                        name: state["layouts"][name]
                        for name in visible if name in state["layouts"]
                    }
                    if state["layouts"]:
                        state.update(next(iter(state["layouts"].values())))
                    state["assignments"] = {}
                state["assigned"] = assigned
                self._send_json(200, state)
                return

            if parsed.path == "/api/admin/users":
                if self._require_session(admin=True) is not None:
                    self._send_json(200, {"users": self.access_control.list_users()})
                return

            if parsed.path == "/api/admin/audit":
                if self._require_session(admin=True) is not None:
                    entries = self.audit_log.recent(200) if self.audit_log else []
                    self._send_json(200, {"entries": entries})
                return

            if parsed.path == "/api/health":
                if self._require_session(admin=True) is not None:
                    if self.station_config is not None:
                        self.station_config.reload()
                    configs = (
                        self.station_config.get_stations()
                        if self.station_config is not None else []
                    )
                    self._send_json(200, build_health(
                        configs, self._store_for_station,
                        self.maintenance, self.data_directory,
                    ))
                return

            session = self._require_session()
            if session is None:
                return
            is_local_admin = session["role"] == "admin"

            if self.station_config is not None:
                self.station_config.reload()

            if parsed.path == "/api/stations":
                if self.simulator_store is not None:
                    self._prune_simulator_store()
                live_stations = self.store.get_stations()
                simulator_stations = (
                    self.simulator_store.get_stations()
                    if self.simulator_store is not None
                    else []
                )
                live_by_id = {
                    station["stationId"]: station
                    for station in live_stations
                }
                simulator_by_id = {
                    station["stationId"]: station
                    for station in simulator_stations
                }

                if self.station_config is None:
                    stations = live_stations if not is_local_admin else live_stations + simulator_stations
                    stations = [
                        station
                        for station in stations
                        if self._client_can_read_station(
                            station["stationId"],
                            session,
                        )
                    ]
                    self._send_json(200, {
                        "stations": stations,
                        "access": session["role"],
                        "csrfToken": session["csrfToken"],
                    })
                    return

                stations = []
                configured = self.station_config.get_stations()

                for config in configured:
                    station_id = config["stationId"]
                    source_stations = (
                        simulator_by_id
                        if config.get("dataSource") == "simulator"
                        else live_by_id
                    )
                    stored = source_stations.get(station_id, {})
                    stored_sensors = stored.get("sensors", {})
                    sensors = {
                        sensor_id: stored_sensors.get(sensor_id, {
                            "status": "NO DATA",
                            "value": None,
                            "updatedAt": None,
                        })
                        for sensor_id in config["sensors"]
                    }
                    station = {
                        **stored,
                        **config,
                        "capabilities": list(config["sensors"]),
                        "status": stored.get("status", "OFFLINE"),
                        "ageSeconds": stored.get("ageSeconds"),
                        "firstSeen": stored.get("firstSeen"),
                        "lastSeen": stored.get("lastSeen"),
                        "sensors": sensors,
                        "activeAlerts": [
                            alert
                            for alert in stored.get("activeAlerts", [])
                            if alert["sensor"] in config["sensors"]
                        ],
                        "current": stored.get("current"),
                    }
                    stations.append(station)

                stations = [
                    station
                    for station in stations
                    if self._client_can_read_station(
                        station["stationId"],
                        session,
                    )
                ]
                self._send_json(200, {
                    "stations": stations,
                    "access": session["role"],
                    "csrfToken": session["csrfToken"],
                })
                return

            if parsed.path == "/api/station-config/export":
                if not is_local_admin:
                    self._deny_client("administrator access required")
                    return
                if self.station_config is None:
                    self._send_json(503, {"error": "station configuration unavailable"})
                    return
                station_id = str(self._one(query, "stationId", "")).strip()
                station = self.station_config.get_station(station_id)
                if station is None:
                    self._send_json(404, {"error": "location not found"})
                    return

                buffer = io.StringIO(newline="")
                writer = csv.writer(buffer)
                writer.writerow([
                    "recordType", "stationId", "stationName", "timestamp",
                    "windSpeed", "windDirection", "electricField",
                    "temperature", "humidity", "pressure",
                    "eventType", "sensor", "severity", "value", "threshold",
                ])
                for history_store in (self.store, self.simulator_store):
                    if history_store is None:
                        continue
                    readings, events = history_store.export_station_rows(station_id)
                    for reading in readings:
                        writer.writerow([
                            "reading", station_id, station["name"], reading["timestamp"],
                            reading["windSpeed"], reading["windDirection"],
                            reading["electricField"], reading["temperature"],
                            reading["humidity"], reading["pressure"],
                            "", "", "", "", "",
                        ])
                    for event in events:
                        writer.writerow([
                            "event", station_id, station["name"], event["timestamp"],
                            "", "", "", "", "", "",
                            event["event_type"], event["sensor_id"],
                            event["severity"], event["value"], event["threshold"],
                        ])
                body = buffer.getvalue().encode("utf-8-sig")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="location-{station_id}-data.csv"',
                )
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/collector-config":
                if not is_local_admin:
                    self._deny_client("administrator access required")
                    return
                self._send_json(200, {"settings": load_settings(self.collector_config_path)})
                return

            if parsed.path == "/api/maintenance":
                if not is_local_admin:
                    self._deny_client("administrator access required")
                    return
                if self.maintenance is None:
                    self._send_json(503, {"error": "maintenance unavailable"})
                    return
                self._send_json(200, {
                    "settings": self.maintenance.load_settings(),
                    "status": self.maintenance.status(),
                })
                return

            if parsed.path == "/api/station-config":
                if not is_local_admin:
                    self._deny_client("administrator access required")
                    return
                if self.station_config is None:
                    self._send_json(503, {"error": "station configuration unavailable"})
                    return
                self._send_json(200, {"stations": self.station_config.get_stations()})
                return

            if (
                not is_local_admin
                and parsed.path in {
                    "/api/history",
                    "/api/history/nearest",
                    "/api/reports",
                    "/api/events",
                }
            ):
                station_id = self._one(query, "stationId", DEFAULT_STATION_ID)
                if not self._client_can_read_station(station_id, session):
                    self.send_error(404, "Station not found")
                    return

            if parsed.path == "/api/history/nearest":
                station_id = self._one(query, "stationId", DEFAULT_STATION_ID)
                timestamp = self._one(query, "timestamp")
                if not timestamp:
                    self._send_json(400, {"error": "timestamp is required"})
                    return
                reading = self._store_for_station(station_id).nearest_reading(station_id, timestamp)
                if reading is None:
                    self._send_json(404, {"error": "no reading for station"})
                    return
                self._send_json(200, {"reading": reading})
                return

            if parsed.path == "/api/history":
                station_id = self._one(query, "stationId", DEFAULT_STATION_ID)
                readings = self._store_for_station(station_id).get_history(
                    station_id,
                    start=self._one(query, "start"),
                    end=self._one(query, "end"),
                    limit=self._one(query, "limit", 5000),
                )
                self._send_json(200, {"stationId": station_id, "readings": readings})
                return

            if parsed.path == "/api/reports":
                station_id = self._one(query, "stationId", DEFAULT_STATION_ID)
                start = self._one(query, "start")
                end = self._one(query, "end")
                if not start or not end:
                    self._send_json(400, {"error": "start and end are required"})
                    return
                report = self._store_for_station(station_id).get_report(station_id, start, end)
                self._send_json(200, {"report": report})
                return

            if parsed.path == "/api/events":
                station_id = self._one(query, "stationId", DEFAULT_STATION_ID)
                events = self._store_for_station(station_id).get_events(
                    station_id,
                    start=self._one(query, "start"),
                    end=self._one(query, "end"),
                    limit=self._one(query, "limit", 100),
                    order=self._one(query, "order", "desc"),
                )
                self._send_json(200, {"stationId": station_id, "events": events})
                return

            self._send_json(404, {"error": "API route not found"})
        except (ValueError, OverflowError) as error:
            self._send_json(400, {"error": str(error)})
        except Exception as error:
            self.log_error("API request failed: %s", error)
            self._send_json(500, {"error": "internal server error"})

    def do_POST(self):
        self._audited(self._do_POST)

    def _do_POST(self):
        if not self._allow_browser_write():
            return
        parsed = urlsplit(self.path)
        if parsed.path == "/api/admin/server-action":
            if self._require_session(admin=True, csrf=True) is None:
                return
            action = "requested"
            try:
                payload = self._read_json_payload()
                action = payload.get("action")
                if not isinstance(action, str) or action not in {"stop", "restart"}:
                    raise ValueError("action must be stop or restart")
                launcher_pid = os.environ.get("WEATHER_LAUNCHER_PID", "")
                if not launcher_pid.isdecimal() or launcher_pid != str(os.getppid()):
                    self._send_json(503, {"error": "server controls require the application launcher"})
                    return
                request_path = self.data_directory / (
                    ".stop-request" if action == "stop" else ".restart-request"
                )
                other_request_path = self.data_directory / (
                    ".restart-request" if action == "stop" else ".stop-request"
                )
                with self.server.server_action_lock:
                    if request_path.exists() or other_request_path.exists():
                        self._send_json(409, {"error": "a server action is already pending"})
                        return
                    try:
                        with request_path.open("x", encoding="ascii") as request_file:
                            request_file.write(launcher_pid)
                    except FileExistsError:
                        self._send_json(409, {"error": "a server action is already pending"})
                        return
                self._send_json(202, {"ok": True, "action": action})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Server %s request failed: %s", action, error)
                self._send_json(500, {"error": "could not submit server action"})
            return

        if parsed.path in {"/api/auth/login", "/api/auth/bootstrap"}:
            if not self._is_loopback_request() and not self._is_secure_transport():
                self._send_json(403, {"error": "HTTPS is required for network logins"})
                return
            if parsed.path == "/api/auth/bootstrap":
                if not self._is_local_setup_request():
                    self._deny_client("first administrator must be created using localhost on the server computer")
                    return
                if not hmac.compare_digest(
                    self.headers.get("X-Setup-Token", "").encode("utf-8"),
                    self.server.setup_token.encode("utf-8")
                ):
                    self._send_json(403, {"error": "invalid setup challenge; reload the sign-in page"})
                    return
            client_key = self.client_address[0]
            if parsed.path == "/api/auth/login" and not self.access_control.login_allowed(client_key):
                self._send_json(429, {"error": "too many login attempts; try again in 15 minutes"})
                return
            try:
                payload = self._read_json_payload()
                directory_user = None
                if parsed.path == "/api/auth/bootstrap":
                    user = self.access_control.create_initial_admin(
                        payload.get("username"),
                        payload.get("password"),
                    )
                else:
                    source = payload.get("authSource", "local")
                    if source not in {"local", "directory"}:
                        raise ValueError("Unknown authentication source")
                    if source == "directory" and not self._is_secure_transport():
                        self._send_json(403, {"error": "HTTPS is required for directory sign-in"})
                        return
                    if source == "directory" and self.directory_auth is None:
                        self._send_json(400, {"error": "Directory sign-in is not configured"})
                        return
                    if source == "directory" and not self.access_control.has_users():
                        self._send_json(403, {"error": "Create the local recovery administrator first"})
                        return
                    provider = self.directory_auth if source == "directory" else self.access_control
                    user = provider.authenticate(
                        payload.get("username"),
                        payload.get("password"),
                    )
                    if user is None:
                        self.access_control.record_login_failure(client_key)
                        self._send_json(401, {"error": "username or password is incorrect"})
                        return
                    self.access_control.clear_login_failures(client_key)
                    if source == "directory":
                        directory_user = user

                token, session = self.access_control.create_session(
                    user["username"],
                    directory_user=directory_user,
                )
                self._send_json(200, {
                    "username": session["username"],
                    "displayName": session.get("displayName", session["username"]),
                    "role": session["role"],
                    "csrfToken": session["csrfToken"],
                }, headers={"Set-Cookie": self._session_cookie_header(token)})
            except DirectoryUnavailable as error:
                self.log_error("Directory authentication unavailable: %s", error)
                self._send_json(503, {"error": "Directory sign-in is unavailable. Contact your administrator."})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except Exception as error:
                self.log_error("Authentication failed: %s", error)
                self._send_json(500, {"error": "authentication service error"})
            return

        if parsed.path == "/api/auth/logout":
            session = self._require_session(csrf=True)
            if session is None:
                return
            self.access_control.revoke_session(self._session_token())
            self._send_json(200, {"ok": True}, headers={
                "Set-Cookie": self._clear_session_cookie_header(),
            })
            return

        if parsed.path == "/api/auth/change-password":
            session = self._require_session(csrf=True)
            if session is None:
                return
            if session.get("authSource") == "directory":
                self._send_json(403, {"error": "Change directory passwords through your organization's account tools"})
                return
            try:
                payload = self._read_json_payload()
                changed = self.access_control.change_password(
                    session["username"],
                    payload.get("currentPassword"),
                    payload.get("newPassword"),
                )
                if not changed:
                    self._send_json(400, {"error": "Current password is incorrect"})
                    return
                self._send_json(200, {"ok": True}, headers={
                    "Set-Cookie": self._clear_session_cookie_header(),
                })
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            return

        if parsed.path == "/api/admin/users":
            if self._require_session(admin=True, csrf=True) is None:
                return
            try:
                payload = self._read_json_payload()
                if "allowedStationIds" in payload:
                    raise ValueError("Location access is determined by dashboard layout assignments")
                user = self.access_control.create_user(
                    payload.get("username"),
                    payload.get("password"),
                    payload.get("role", "viewer"),
                )
                self._send_json(201, {"user": user})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            return

        if parsed.path.startswith("/api/maintenance/"):
            if self._require_session(admin=True, csrf=True) is None:
                return
            if self.maintenance is None:
                self._send_json(503, {"error": "maintenance unavailable"})
                return
            action = parsed.path.rsplit("/", 1)[1]
            try:
                if action == "thin":
                    result = self.maintenance.run_thinning()
                elif action == "backup-data":
                    result = {"name": self.maintenance.backup_data()}
                elif action == "backup-settings":
                    result = {"name": self.maintenance.backup_settings()}
                elif action == "restore-settings":
                    payload = self._read_json_payload()
                    result = self.maintenance.restore_settings(payload.get("name"))
                else:
                    self._send_json(404, {"error": "API route not found"})
                    return
                self._send_json(200, {
                    "result": result,
                    "status": self.maintenance.status(),
                    "settings": self.maintenance.load_settings(),
                })
            except MaintenanceBusy as error:
                self._send_json(409, {"error": str(error)})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except Exception as error:
                self.log_error("Maintenance task %s failed: %s", action, error)
                self._send_json(500, {"error": f"{action} failed: {error}"})
            return

        if parsed.path not in {"/api/readings", "/api/alerts"}:
            self._send_json(404, {"error": "API route not found"})
            return

        session = self._current_session()
        local_collector = (
            parsed.path == "/api/readings"
            and session is None
            and self._is_loopback_request()
            and bool(self.collector_token)
            and hmac.compare_digest(
                self.headers.get("X-Collector-Token", "").encode("utf-8"),
                self.collector_token.encode("utf-8")
            )
        )
        if not local_collector:
            session = self._require_session(admin=True, csrf=True)
            if session is None:
                return

        if self.station_config is not None:
            self.station_config.reload()

        try:
            payload = self._read_json_payload()

            station_id = str(payload.get("stationId", "")).strip()
            if not station_id:
                raise ValueError("stationId is required")

            station_name = str(payload.get("stationName") or station_id).strip()
            timestamp = normalize_timestamp(
                payload.get("timestamp") or datetime.now(timezone.utc)
            )

            if parsed.path == "/api/alerts":
                alerts = payload.get("alerts")
                if not isinstance(alerts, list):
                    raise ValueError("alerts must be an array")
                transitions = self._store_for_station(station_id).record_alert_state(
                    station_id,
                    timestamp,
                    alerts,
                )
                self._send_json(200, {
                    "stationId": station_id,
                    "timestamp": timestamp,
                    "transitions": transitions,
                })
                return

            readings = payload.get("readings")
            if not isinstance(readings, dict):
                raise ValueError("readings must be an object")

            station_config = (
                self.station_config.get_station(station_id)
                if self.station_config is not None
                else None
            )
            if station_config and station_config["dataSource"] == "simulator":
                self._send_json(409, {
                    "error": "station is using the diagnostic simulator; live ingest is disabled"
                })
                return

            inserted = self._store_for_station(station_id).record_reading(
                station_id,
                station_name,
                timestamp,
                readings,
            )

            if "alerts" in payload:
                alerts = payload["alerts"]
                if not isinstance(alerts, list):
                    raise ValueError("alerts must be an array")
                self._store_for_station(station_id).record_alert_state(station_id, timestamp, alerts)

            self._send_json(201 if inserted else 200, {
                "stationId": station_id,
                "timestamp": timestamp,
                "inserted": inserted,
            })
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError, OverflowError) as error:
            self._send_json(400, {"error": str(error)})
        except Exception as error:
            self.log_error("Reading ingest failed: %s", error)
            self._send_json(500, {"error": "internal server error"})

    def do_PUT(self):
        self._audited(self._do_PUT)

    def _do_PUT(self):
        if not self._allow_browser_write():
            return
        parsed = urlsplit(self.path)
        if parsed.path == "/api/preferences":
            session = self._require_session(csrf=True)
            if session is None:
                return
            try:
                payload = self._read_json_payload()
                preferences = self.access_control.profiles.save_preferences(
                    session["username"], payload,
                )
                self._send_json(200, {"preferences": preferences})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Preference save failed: %s", error)
                self._send_json(500, {"error": "Could not save preferences"})
            return
        if parsed.path == "/api/dashboard-layout/assignment":
            if self._require_session(admin=True, csrf=True) is None:
                return
            if self.dashboard_layout is None:
                self._send_json(503, {"error": "dashboard layout unavailable"})
                return
            try:
                payload = self._read_json_payload()
                state = self.dashboard_layout.set_assignment(
                    payload.get("username"),
                    payload["layouts"] if "layouts" in payload else payload.get("layout"),
                )
                self._send_json(200, {"assignments": state["assignments"]})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Layout assignment failed: %s", error)
                self._send_json(500, {"error": "could not save assignment"})
            return
        if parsed.path == "/api/dashboard-layout":
            if self._require_session(admin=True, csrf=True) is None:
                return
            if self.dashboard_layout is None:
                self._send_json(503, {"error": "dashboard layout unavailable"})
                return
            try:
                payload = self._read_json_payload()
                if "layouts" in payload:
                    state = self.dashboard_layout.save_state(
                        payload["layouts"], payload.get("active"),
                    )
                else:
                    self.dashboard_layout.save_order(payload.get("order"))
                    state = self.dashboard_layout.get_state()
                self._send_json(200, state)
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Dashboard layout save failed: %s", error)
                self._send_json(500, {"error": "could not save dashboard layout"})
            return
        if parsed.path == "/api/admin/users":
            if self._require_session(admin=True, csrf=True) is None:
                return
            try:
                payload = self._read_json_payload()
                if "allowedStationIds" in payload:
                    raise ValueError("Location access is determined by dashboard layout assignments")
                username = str(payload.get("username", "")).strip().lower()
                current_session = self._current_session()
                if username == current_session["username"] and (
                    payload.get("role") not in (None, "admin")
                    or payload.get("enabled") is False
                    or payload.get("password") is not None
                ):
                    raise ValueError("Use another administrator account to change your account")
                user = self.access_control.update_user(
                    username,
                    role=payload.get("role"),
                    enabled=payload.get("enabled"),
                    password=payload.get("password"),
                )
                self._send_json(200, {"user": user})
            except KeyError as error:
                self._send_json(404, {"error": str(error).strip("'")})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            return

        if parsed.path == "/api/collector-config":
            if self._require_session(admin=True, csrf=True) is None:
                return
            try:
                payload = self._read_json_payload()
                settings = save_settings(self.collector_config_path, payload.get("settings"))
                self._send_json(200, {"settings": settings})
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Collector config save failed: %s", error)
                self._send_json(500, {"error": "could not save collector configuration"})
            return

        if parsed.path == "/api/maintenance":
            if self._require_session(admin=True, csrf=True) is None:
                return
            if self.maintenance is None:
                self._send_json(503, {"error": "maintenance unavailable"})
                return
            try:
                payload = self._read_json_payload()
                settings = self.maintenance.save_settings(payload.get("settings"))
                self._send_json(200, {
                    "settings": settings,
                    "status": self.maintenance.status(),
                })
            except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
                self._send_json(400, {"error": str(error)})
            except OSError as error:
                self.log_error("Maintenance settings save failed: %s", error)
                self._send_json(500, {"error": "could not save maintenance settings"})
            return

        if parsed.path != "/api/station-config":
            self._send_json(404, {"error": "API route not found"})
            return
        if self._require_session(admin=True, csrf=True) is None:
            return
        if self.station_config is None:
            self._send_json(503, {"error": "station configuration unavailable"})
            return

        self.station_config.reload()

        try:
            payload = self._read_json_payload()
            if not isinstance(payload.get("stations"), list):
                raise ValueError("stations must be an array")
            previous_ids = {
                station["stationId"] for station in self.station_config.get_stations()
            }
            stations = self.station_config.save(payload["stations"])
            removed_ids = previous_ids - {station["stationId"] for station in stations}
            for removed_id in removed_ids:
                for history_store in (self.store, self.simulator_store):
                    if history_store is not None:
                        history_store.delete_station(removed_id)
            self._send_json(200, {"stations": stations})
        except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
            self._send_json(400, {"error": str(error)})
        except Exception as error:
            self.log_error("Station config save failed: %s", error)
            self._send_json(500, {"error": "internal server error"})


def serve():
    initialize_data_directory()
    if INSTALLED and os.environ.get("WEATHER_LAUNCHER_PID") != str(os.getppid()):
        raise RuntimeError("Start installed deployments through launcher.py so offline maintenance is locked")
    if (INSTALLED or os.environ.get("WEATHER_REQUIRE_HTTPS") == "1") and not (
        TLS_CERT_FILE and TLS_KEY_FILE
    ):
        raise RuntimeError("Installed deployments require HTTPS certificate and key")
    if bool(TLS_CERT_FILE) != bool(TLS_KEY_FILE):
        raise RuntimeError("Set both WEATHER_TLS_CERT_FILE and WEATHER_TLS_KEY_FILE")

    tls_context = None
    if TLS_CERT_FILE and TLS_KEY_FILE:
        host = HOST or "0.0.0.0"
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
        tls_context.load_cert_chain(TLS_CERT_FILE, TLS_KEY_FILE)
    else:
        host = HOST or "127.0.0.1"
        try:
            is_loopback = host.lower() == "localhost" or ipaddress.ip_address(host).is_loopback
        except ValueError:
            is_loopback = False
        if not is_loopback:
            raise RuntimeError("TLS certificate and key are required for non-loopback binding")

    store = HistoryStore(LIVE_DATABASE_PATH)
    simulator_store = HistoryStore(SIMULATOR_DATABASE_PATH)
    station_config = StationConfigStore(DATA_DIR / "station_config.json")
    access_control = AccessControl(DATA_DIR / "users.json")
    directory_path = DATA_DIR / "directory_auth.json"
    directory_auth = ActiveDirectoryAuth(directory_path) if directory_path.exists() else None
    if directory_auth is not None and tls_context is None:
        raise RuntimeError("HTTPS must be configured before enabling LDAPS sign-in")
    maintenance = MaintenanceManager(
        DATA_DIR,
        store,
        station_config,
        DATA_DIR / "collector_config.json",
    )
    maintenance.start()
    dashboard_layout = DashboardLayoutStore(DATA_DIR / "dashboard_layout.json")
    audit_log = AuditLog(DATA_DIR / "audit_log.jsonl")

    handler = type(
        "DashboardRequestHandler",
        (WeatherRequestHandler,),
        {
            "audit_log": audit_log,
            "store": store,
            "simulator_store": simulator_store,
            "station_config": station_config,
            "access_control": access_control,
            "directory_auth": directory_auth,
            "maintenance": maintenance,
            "dashboard_layout": dashboard_layout,
        },
    )
    server = WeatherHTTPServer((host, PORT), handler)
    if tls_context is not None:
        server.socket = tls_context.wrap_socket(server.socket, server_side=True)
    scheme = "https" if tls_context is not None else "http"
    print(f"Weather dashboard listening on {host}:{PORT}")
    print(f"Local administrator setup/access: {scheme}://localhost:{PORT}")
    if not access_control.has_users():
        print("First administrator account must be created from this computer.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        maintenance.stop()
        server.server_close()


if __name__ == "__main__":
    serve()
