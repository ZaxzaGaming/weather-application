"""Live sensor collector.

Reads sensor text streams over TCP (for example from a MOXA NPort), merges the
latest values for each live location, and posts them to the dashboard's
/api/readings endpoint. Endpoints come from Settings > Live sensor endpoints;
tuning options live in collector_config.json.
"""
import codecs
import copy
import json
import math
import os
import re
import signal
import socket
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from station_config import StationConfigStore
from app_paths import DATA_DIR, INSTALLED

CONFIG_PATH = DATA_DIR / "collector_config.json"
STATION_CONFIG_PATH = DATA_DIR / "station_config.json"

DEFAULT_CONFIG = {
    "apiBaseUrl": "",
    "verifyTls": True,
    "postIntervalSeconds": 2,
    "staleAfterSeconds": 10,
    "connectTimeoutSeconds": 5,
    "readTimeoutSeconds": 30,
    "reconnectDelaySeconds": 5,
    "configReloadSeconds": 5,
    "endpoints": {},
}

# Per-endpoint options (key is "host:port"), all optional:
#   mode            "client" (default: connect to the NPort in TCP Server mode)
#                   or "server" (listen for an NPort in TCP Client mode)
#   parser          windsonic | nmea | efm100 | csv (default: chosen from the protocol label)
#   windSpeedUnit   unit for csv/unlabelled wind speed: knots (default), m/s, km/h, mph, ft/min
#   csvFields       sensor name per column, null to skip, for the csv parser
#   csvDelimiter    column separator for the csv parser (default ",")
#   scale           {"sensor": factor} multiplier applied after parsing
#   encoding        text encoding of the stream (default "ascii")
#   pollIntervalSeconds  poll the device instead of reading a continuous stream: send
#                   pollCommand this often (for WindSonic units in Polled mode)
#   pollCommand     text sent to request a reading, CR+LF is added (default "?Q")

KNOTS_PER_UNIT = {
    "M": 1.943844,
    "N": 1.0,
    "K": 0.539957,
    "P": 0.868976,
    "S": 0.868976,
    "F": 0.00987473,
}
UNIT_NAMES = {
    "m/s": "M",
    "knots": "N",
    "kts": "N",
    "kn": "N",
    "km/h": "K",
    "kph": "K",
    "mph": "P",
    "ft/min": "F",
}
HOLD = object()
DEFAULT_POLL_COMMAND = "?Q"
SENSORS = (
    "windDirection", "windSpeed", "electricField",
    "temperature", "humidity", "pressure",
)


def _log(message):
    print(f"[collector {datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def _number(text):
    try:
        value = float(str(text).strip())
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _xor_checksum(text):
    checksum = 0
    for byte in text.encode("ascii", "ignore"):
        checksum ^= byte
    return checksum


def _speed_to_knots(speed_text, unit_letter, options):
    speed = _number(speed_text)
    if speed is None:
        return None
    letter = (unit_letter or "").strip().upper()
    if letter not in KNOTS_PER_UNIT:
        configured = str(options.get("windSpeedUnit", "knots")).strip().lower()
        letter = UNIT_NAMES.get(configured, "N")
    return speed * KNOTS_PER_UNIT[letter]


def parse_windsonic(line, options):
    """Gill WindSonic ASCII polar: <STX>Q,dir,speed,unit,status,<ETX>checksum"""
    start = line.find("\x02")
    end = line.find("\x03")
    if start < 0 or end < start:
        return {}
    body = line[start + 1:end]
    trailer = line[end + 1:end + 3].strip()
    if len(trailer) == 2:
        try:
            if int(trailer, 16) != _xor_checksum(body):
                return {}
        except ValueError:
            return {}

    fields = [field.strip() for field in body.split(",")]
    if len(fields) < 5 or fields[4] != "00":
        return {}

    speed = _speed_to_knots(fields[2], fields[3], options)
    if speed is None:
        return {}
    direction = _number(fields[1])
    # Gill units omit direction at near-zero wind; keep the last direction alive.
    return {
        "windSpeed": speed,
        "windDirection": direction if direction is not None else HOLD,
    }


def parse_nmea(line, options):
    """NMEA 0183 MWV wind sentence: $xxMWV,angle,ref,speed,unit,A*hh"""
    match = re.search(r"\$([A-Z]{2}MWV,[^*\r\n]*)\*([0-9A-Fa-f]{2})", line)
    if not match:
        return {}
    body = match.group(1)
    if int(match.group(2), 16) != _xor_checksum(body):
        return {}
    fields = body.split(",")
    if len(fields) < 6 or fields[5].strip().upper() != "A":
        return {}

    speed = _speed_to_knots(fields[3], fields[4], options)
    if speed is None:
        return {}
    direction = _number(fields[1])
    return {
        "windSpeed": speed,
        "windDirection": direction if direction is not None else HOLD,
    }


def parse_efm100(line, options):
    """Boltek EFM-100 serial output: $+01.23,0*hh (kV/m, status 0 = good)"""
    match = re.search(r"\$([+-]?\d+(?:\.\d+)?),(\d)", line)
    if not match or match.group(2) != "0":
        return {}
    return {"electricField": float(match.group(1))}


def parse_csv(line, options):
    fields = options.get("csvFields")
    if not isinstance(fields, list):
        return {}
    delimiter = options.get("csvDelimiter") or ","
    start = line.find("\x02")
    end = line.find("\x03")
    if start >= 0 and end > start:
        # Gill/MaxiMet framing: <STX>body<ETX>checksum. Verify and drop the checksum.
        trailer = line[end + 1:end + 3].strip()
        body = line[start + 1:end]
        if len(trailer) == 2:
            try:
                if int(trailer, 16) != _xor_checksum(body):
                    return {}
            except ValueError:
                return {}
        line = body
    else:
        # NMEA-style trailing checksum: ...,value*hh
        line = re.sub(r"\*[0-9A-Fa-f]{2}\s*$", "", line)
    columns = [column.strip() for column in line.strip("\x02\x03 \t").split(delimiter)]
    values = {}
    for sensor, text in zip(fields, columns):
        if sensor not in SENSORS:
            continue
        number = _number(text)
        if number is None:
            continue
        if sensor == "windSpeed":
            number = _speed_to_knots(text, "", options)
        values[sensor] = number
    return values


PARSERS = {
    "windsonic": parse_windsonic,
    "nmea": parse_nmea,
    "efm100": parse_efm100,
    "csv": parse_csv,
}


def _parser_from_label(protocol):
    label = re.sub(r"[^a-z0-9]", "", str(protocol or "").lower())
    if "nmea" in label or "mwv" in label:
        return "nmea"
    if "windsonic" in label or "gill" in label:
        return "windsonic"
    if "efm" in label or "boltek" in label:
        return "efm100"
    if "csv" in label or "maximet" in label or "gmx" in label:
        return "csv"
    return None


def parsers_for_sensors(sensors):
    """Parsers the equipment behind these sensors can use, or None if the sensors mix equipment."""
    sensors = set(sensors)
    if sensors and sensors <= {"windSpeed", "windDirection"}:
        return ["windsonic", "nmea"]
    if sensors == {"electricField"}:
        return ["efm100"]
    if sensors and sensors <= {"temperature", "humidity", "pressure"}:
        return ["csv"]
    return None


def choose_parser(protocol, sensors, options):
    forced = str(options.get("parser", "")).strip().lower()
    if forced in PARSERS:
        return forced

    from_label = _parser_from_label(protocol)
    allowed = parsers_for_sensors(sensors)
    # The installed equipment decides: a protocol label that does not suit it is ignored.
    if allowed:
        return from_label if from_label in allowed else allowed[0]
    return from_label or "csv"


class SensorState:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.values = {}

    def update(self, station_id, values):
        now = self.clock()
        with self.lock:
            station = self.values.setdefault(station_id, {})
            for sensor, value in values.items():
                if value is HOLD:
                    if sensor in station:
                        station[sensor] = (station[sensor][0], now)
                else:
                    station[sensor] = (value, now)

    def snapshot(self, station_id, stale_after):
        now = self.clock()
        with self.lock:
            station = self.values.get(station_id, {})
            return {
                sensor: value
                for sensor, (value, seen) in station.items()
                if now - seen <= stale_after
            }

    def forget(self, station_id):
        with self.lock:
            self.values.pop(station_id, None)


class EndpointWorker(threading.Thread):
    def __init__(self, spec, options, settings, state, stop_event):
        super().__init__(daemon=True, name=f"endpoint-{spec['stationId']}-{spec['address']}:{spec['port']}")
        self.spec = spec
        self.options = options
        self.settings = settings
        self.state = state
        self.stop_event = stop_event
        self.parser_name = choose_parser(spec["protocol"], spec["sensors"], options)
        self.parser = PARSERS[self.parser_name]
        self.scale = options.get("scale") if isinstance(options.get("scale"), dict) else {}
        self.encoding = options.get("encoding") or "ascii"
        self.poll_interval = _number(options.get("pollIntervalSeconds")) or 0
        command = str(options.get("pollCommand") or DEFAULT_POLL_COMMAND)
        self.poll_request = command.encode("ascii", "ignore") + b"\r\n"
        self.last_error = None

    def _note(self, message):
        if message != self.last_error:
            self.last_error = message
            _log(f"{self.spec['stationName']} {self.spec['address']}:{self.spec['port']} - {message}")

    def handle_line(self, raw_line):
        try:
            line = raw_line.decode(self.encoding, "ignore")
        except LookupError:
            line = raw_line.decode("ascii", "ignore")
        parsed = self.parser(line, self.options)
        values = {}
        for sensor, value in parsed.items():
            if sensor not in self.spec["sensors"]:
                continue
            if value is not HOLD and sensor in self.scale:
                factor = _number(self.scale[sensor])
                if factor is not None:
                    value *= factor
            values[sensor] = value
        if values:
            self.state.update(self.spec["stationId"], values)
        return values

    def _read(self, connection):
        buffer = b""
        last_data = time.monotonic()
        next_poll = 0.0
        connection.settimeout(1.0)
        while not self.stop_event.is_set():
            if self.poll_interval and time.monotonic() >= next_poll:
                connection.sendall(self.poll_request)
                next_poll = time.monotonic() + self.poll_interval
            try:
                chunk = connection.recv(4096)
            except socket.timeout:
                if time.monotonic() - last_data > self.settings["readTimeoutSeconds"]:
                    self._note("no data received; reconnecting")
                    return
                continue
            if not chunk:
                self._note("connection closed by remote device")
                return

            last_data = time.monotonic()
            self._note(f"receiving data ({self.parser_name} parser)")
            buffer += chunk
            *lines, buffer = re.split(rb"[\r\n]+", buffer)
            for line in lines:
                if line.strip(b"\x00 \t"):
                    self.handle_line(line)
            if len(buffer) > 4096:
                buffer = b""

    def _run_client(self):
        while not self.stop_event.is_set():
            try:
                connection = socket.create_connection(
                    (self.spec["address"], int(self.spec["port"])),
                    timeout=self.settings["connectTimeoutSeconds"],
                )
            except OSError as error:
                self._note(f"cannot connect: {error}")
                self.stop_event.wait(self.settings["reconnectDelaySeconds"])
                continue
            with connection:
                self._note("connected")
                try:
                    self._read(connection)
                except OSError as error:
                    self._note(f"connection error: {error}")
            self.stop_event.wait(self.settings["reconnectDelaySeconds"])

    def _run_server(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(("0.0.0.0", int(self.spec["port"])))
            listener.listen(1)
        except OSError as error:
            self._note(f"cannot listen on port {self.spec['port']}: {error}")
            listener.close()
            return
        listener.settimeout(1.0)
        with listener:
            while not self.stop_event.is_set():
                try:
                    connection, peer = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                if self.spec["address"] and peer[0] != self.spec["address"]:
                    self._note(f"rejected connection from {peer[0]}")
                    connection.close()
                    continue
                with connection:
                    self._note(f"device connected from {peer[0]}")
                    try:
                        self._read(connection)
                    except OSError as error:
                        self._note(f"connection error: {error}")

    def run(self):
        if str(self.options.get("mode", "client")).lower() == "server":
            self._run_server()
        else:
            self._run_client()


def load_settings(path=CONFIG_PATH):
    settings = copy.deepcopy(DEFAULT_CONFIG)
    path = Path(path)
    if not path.exists():
        path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
        return settings
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        if INSTALLED:
            raise ValueError(f"Installed collector configuration is unreadable: {error}") from error
        _log(f"collector_config.json unreadable, using defaults: {error}")
        return settings
    if INSTALLED:
        return normalize_settings(loaded)
    if isinstance(loaded, dict):
        for key, default in DEFAULT_CONFIG.items():
            value = loaded.get(key, default)
            if isinstance(default, bool):
                settings[key] = bool(value)
            elif isinstance(default, (int, float)):
                settings[key] = value if isinstance(value, (int, float)) and value > 0 else default
            elif isinstance(default, dict):
                settings[key] = value if isinstance(value, dict) else default
            else:
                settings[key] = str(value or "")
    return settings


NUMBER_LIMITS = {
    "postIntervalSeconds": (0.5, 60),
    "staleAfterSeconds": (2, 300),
    "connectTimeoutSeconds": (1, 60),
    "readTimeoutSeconds": (5, 600),
    "reconnectDelaySeconds": (1, 300),
    "configReloadSeconds": (2, 300),
}
ENDPOINT_KEY = re.compile(r"^[^\s:]{0,253}:\d{1,5}$")


def _positive_number(value, label, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return value


def _normalize_endpoint_options(key, options):
    if not isinstance(options, dict):
        raise ValueError(f"options for {key} must be an object")
    clean = {}

    mode = str(options.get("mode") or "").strip().lower()
    if mode:
        if mode not in {"client", "server"}:
            raise ValueError(f"mode for {key} must be client or server")
        clean["mode"] = mode

    parser = str(options.get("parser") or "").strip().lower()
    if parser:
        if parser not in PARSERS:
            raise ValueError(f"parser for {key} must be one of: {', '.join(PARSERS)}")
        clean["parser"] = parser

    unit = str(options.get("windSpeedUnit") or "").strip().lower()
    if unit:
        if unit not in UNIT_NAMES:
            raise ValueError(f"windSpeedUnit for {key} must be one of: {', '.join(UNIT_NAMES)}")
        clean["windSpeedUnit"] = unit

    fields = options.get("csvFields")
    if fields not in (None, []):
        if not isinstance(fields, list) or len(fields) > 30:
            raise ValueError(f"csvFields for {key} must be a list of up to 30 columns")
        cleaned_fields = []
        for field in fields:
            if field in (None, ""):
                cleaned_fields.append(None)
            elif field in SENSORS:
                cleaned_fields.append(field)
            else:
                raise ValueError(f"csvFields for {key} has unknown sensor: {field}")
        clean["csvFields"] = cleaned_fields

    delimiter = options.get("csvDelimiter")
    if delimiter not in (None, ""):
        if not isinstance(delimiter, str) or len(delimiter) > 3:
            raise ValueError(f"csvDelimiter for {key} must be 1 to 3 characters")
        clean["csvDelimiter"] = delimiter

    scale = options.get("scale")
    if scale not in (None, {}):
        if not isinstance(scale, dict):
            raise ValueError(f"scale for {key} must be an object")
        clean_scale = {}
        for sensor, factor in scale.items():
            if sensor not in SENSORS:
                raise ValueError(f"scale for {key} has unknown sensor: {sensor}")
            if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not math.isfinite(factor) or factor == 0:
                raise ValueError(f"scale for {sensor} on {key} must be a non-zero number")
            clean_scale[sensor] = factor
        clean["scale"] = clean_scale

    encoding = str(options.get("encoding") or "").strip()
    if encoding:
        try:
            codecs.lookup(encoding)
        except LookupError as error:
            raise ValueError(f"encoding for {key} is not recognised: {encoding}") from error
        clean["encoding"] = encoding

    interval = options.get("pollIntervalSeconds")
    if interval not in (None, ""):
        clean["pollIntervalSeconds"] = _positive_number(
            interval, f"pollIntervalSeconds for {key}", 0.5, 3600
        )

    command = str(options.get("pollCommand") or "").strip()
    if command:
        if len(command) > 32 or not command.isascii() or not command.isprintable():
            raise ValueError(f"pollCommand for {key} must be up to 32 printable ASCII characters")
        clean["pollCommand"] = command

    return clean


def normalize_settings(data):
    """Strictly validate settings submitted from the dashboard."""
    if not isinstance(data, dict):
        raise ValueError("collector settings must be an object")

    clean = copy.deepcopy(DEFAULT_CONFIG)

    base_url = str(data.get("apiBaseUrl") or "").strip()
    if base_url:
        parts = urlsplit(base_url)
        if parts.scheme not in {"http", "https"} or not parts.netloc or len(base_url) > 200:
            raise ValueError("apiBaseUrl must be an http:// or https:// address")
    clean["apiBaseUrl"] = base_url

    verify_tls = data.get("verifyTls", DEFAULT_CONFIG["verifyTls"])
    if not isinstance(verify_tls, bool):
        raise ValueError("verifyTls must be true or false")
    if INSTALLED and not verify_tls:
        raise ValueError("Installed deployments require verified collector TLS")
    if INSTALLED and base_url:
        expected = f"https://localhost:{os.environ.get('WEATHER_APP_PORT', '8000')}"
        if base_url.rstrip("/") != expected:
            raise ValueError("Installed collector API address must be empty or the local HTTPS dashboard URL")
    clean["verifyTls"] = verify_tls
    for name, (low, high) in NUMBER_LIMITS.items():
        clean[name] = _positive_number(data.get(name, DEFAULT_CONFIG[name]), name, low, high)

    endpoints = data.get("endpoints") or {}
    if not isinstance(endpoints, dict):
        raise ValueError("endpoints must be an object")
    clean_endpoints = {}
    for key, options in endpoints.items():
        if not ENDPOINT_KEY.match(str(key)):
            raise ValueError(f"endpoint key must look like host:port, got {key!r}")
        port = int(str(key).rsplit(":", 1)[1])
        if not 1 <= port <= 65535:
            raise ValueError(f"port in {key} must be between 1 and 65535")
        normalized = _normalize_endpoint_options(key, options)
        if normalized:
            clean_endpoints[str(key)] = normalized
    clean["endpoints"] = clean_endpoints
    return clean


def save_settings(path, settings):
    path = Path(path)
    clean = normalize_settings(settings)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)
    return clean


def build_endpoint_specs(stations):
    specs = {}
    for station in stations:
        if not station.get("enabled", True) or station.get("dataSource") != "live":
            continue
        endpoints = station.get("network", {}).get("sensors", {})
        grouped = {}
        for sensor in station.get("sensors", []):
            endpoint = endpoints.get(sensor, {})
            address = str(endpoint.get("address", "")).strip()
            port = str(endpoint.get("port", "")).strip()
            if not port:
                continue
            key = (address, port, str(endpoint.get("protocol", "")).strip())
            grouped.setdefault(key, set()).add(sensor)
        for (address, port, protocol), sensors in grouped.items():
            specs[(station["stationId"], address, port, protocol)] = {
                "stationId": station["stationId"],
                "stationName": station["name"],
                "address": address,
                "port": port,
                "protocol": protocol,
                "sensors": sensors,
            }
    return specs


class Collector:
    def __init__(self, settings=None, station_config_path=STATION_CONFIG_PATH, settings_path=CONFIG_PATH):
        self.settings_path = settings_path
        self.settings = settings or load_settings(settings_path)
        self.station_config_path = station_config_path
        self.state = SensorState()
        self.stop_event = threading.Event()
        self.workers = {}
        self.stations = {}
        self.post_status = {}

    def api_url(self):
        base = self.settings["apiBaseUrl"].strip()
        if not base:
            scheme = "https" if os.environ.get("WEATHER_TLS_CERT_FILE") else "http"
            base = f"{scheme}://localhost:{os.environ.get('WEATHER_APP_PORT', '8000')}"
        return base.rstrip("/") + "/api/readings"

    def reconcile(self):
        self.settings = load_settings(self.settings_path)
        try:
            stations = StationConfigStore(self.station_config_path).get_stations()
        except ValueError as error:
            _log(f"station configuration unavailable: {error}")
            return
        specs = build_endpoint_specs(stations)
        self.stations = {
            station["stationId"]: station["name"]
            for station in stations
            if station.get("enabled", True) and station.get("dataSource") == "live"
        }

        for key in list(self.workers):
            worker, stop_event = self.workers[key]
            options = self.settings["endpoints"].get(f"{key[1]}:{key[2]}", {})
            if (
                key not in specs
                or not worker.is_alive()
                or worker.options != options
                or worker.spec != specs[key]
            ):
                stop_event.set()
                del self.workers[key]
                if key not in specs:
                    _log(f"stopped endpoint {key[1]}:{key[2]} for location {key[0]}")

        for key, spec in specs.items():
            if key in self.workers:
                continue
            options = self.settings["endpoints"].get(f"{spec['address']}:{spec['port']}", {})
            options = options if isinstance(options, dict) else {}
            stop_event = threading.Event()
            worker = EndpointWorker(spec, options, self.settings, self.state, stop_event)
            self.workers[key] = (worker, stop_event)
            worker.start()
            _log(
                f"started {worker.parser_name} reader for {spec['stationName']} "
                f"({spec['address']}:{spec['port']}, {', '.join(sorted(spec['sensors']))})"
            )

        for station_id in list(self.state.values):
            if station_id not in self.stations:
                self.state.forget(station_id)

    def post_readings(self):
        for station_id, name in self.stations.items():
            readings = self.state.snapshot(station_id, self.settings["staleAfterSeconds"])
            if not readings:
                continue
            self._post(station_id, name, readings)

    def _post(self, station_id, name, readings):
        body = json.dumps({
            "stationId": station_id,
            "stationName": name,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "readings": readings,
        }).encode("utf-8")
        url = self.api_url()
        token = os.environ.get("WEATHER_COLLECTOR_TOKEN", "")
        if not token:
            status = "collector authentication is unavailable; start with launcher.py or configure WEATHER_COLLECTOR_TOKEN"
            if self.post_status.get(station_id) != status:
                self.post_status[station_id] = status
                _log(status)
            return
        request = Request(url, data=body, headers={
            "Content-Type": "application/json",
            "X-Collector-Token": token,
        }, method="POST")
        context = None
        if url.startswith("https"):
            context = ssl.create_default_context(cafile=os.environ.get("WEATHER_TLS_CA_FILE") or None)
            if not self.settings["verifyTls"] and not INSTALLED:
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
        try:
            with urlopen(request, timeout=5, context=context) as response:
                response.read()
            status = "ok"
        except HTTPError as error:
            status = f"dashboard rejected readings for {name}: HTTP {error.code} {error.read()[:120]!r}"
        except (URLError, OSError) as error:
            status = f"dashboard unreachable at {urlsplit(url).netloc}: {error}"
        if self.post_status.get(station_id) != status:
            self.post_status[station_id] = status
            _log(f"posting for {name} recovered" if status == "ok" else status)

    def run(self):
        _log("live collector started")
        next_reconcile = 0.0
        while not self.stop_event.is_set():
            now = time.monotonic()
            if now >= next_reconcile:
                self.reconcile()
                next_reconcile = now + self.settings["configReloadSeconds"]
            self.post_readings()
            self.stop_event.wait(self.settings["postIntervalSeconds"])
        self.shutdown()

    def shutdown(self):
        for _, stop_event in self.workers.values():
            stop_event.set()
        self.workers.clear()
        _log("live collector stopped")


def main():
    collector = Collector()

    def stop(*_):
        collector.stop_event.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), stop)
            except (ValueError, OSError):
                pass
    collector.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
