import ipaddress
import json
import os
import re
import tempfile
from pathlib import Path


DEVICE_SENSORS = {
    "WindSonic": ("windSpeed", "windDirection"),
    "Boltek EFM-100": ("electricField",),
    "MaxiMet GMX300": ("temperature", "humidity", "pressure"),
}
SENSOR_ORDER = (
    "windDirection",
    "windSpeed",
    "electricField",
    "temperature",
    "humidity",
    "pressure",
)


def _normalize_network_config(network):
    if network is None:
        network = {}
    if not isinstance(network, dict):
        raise ValueError("network must be an object")

    vlan_id = str(network.get("vlanId", "")).strip()
    if vlan_id:
        try:
            vlan_number = int(vlan_id)
        except ValueError as error:
            raise ValueError("vlanId must be between 1 and 4094") from error
        if not 1 <= vlan_number <= 4094:
            raise ValueError("vlanId must be between 1 and 4094")
        vlan_id = str(vlan_number)

    subnet = str(network.get("subnet", "")).strip()
    if subnet:
        try:
            subnet = str(ipaddress.ip_network(subnet, strict=False))
        except ValueError as error:
            raise ValueError("subnet must be a valid IP network in CIDR notation") from error

    sensor_endpoints = network.get("sensors", {})
    if not isinstance(sensor_endpoints, dict):
        raise ValueError("network sensors must be an object")
    unknown_sensors = set(sensor_endpoints) - set(SENSOR_ORDER)
    if unknown_sensors:
        raise ValueError("unknown network sensor: " + ", ".join(sorted(unknown_sensors)))

    normalized_endpoints = {}
    for sensor_id in SENSOR_ORDER:
        endpoint = sensor_endpoints.get(sensor_id, {})
        if not isinstance(endpoint, dict):
            raise ValueError(f"network endpoint for {sensor_id} must be an object")

        address = str(endpoint.get("address", "")).strip()
        if len(address) > 253 or any(character.isspace() or ord(character) < 32 for character in address):
            raise ValueError(f"address for {sensor_id} must be a host or IP address")

        raw_port = str(endpoint.get("port", "")).strip()
        if raw_port:
            try:
                port_number = int(raw_port)
            except ValueError as error:
                raise ValueError(f"port for {sensor_id} must be between 1 and 65535") from error
            if not 1 <= port_number <= 65535:
                raise ValueError(f"port for {sensor_id} must be between 1 and 65535")
            raw_port = str(port_number)

        protocol = str(endpoint.get("protocol", "")).strip()
        if len(protocol) > 48:
            raise ValueError(f"protocol for {sensor_id} must be 48 characters or fewer")

        normalized_endpoints[sensor_id] = {
            "address": address,
            "port": raw_port,
            "protocol": protocol,
        }

    return {
        "vlanId": vlan_id,
        "subnet": subnet,
        "sensors": normalized_endpoints,
    }
DEFAULT_STATIONS = []


def get_simulator_stations(stations):
    return [
        dict(station)
        for station in stations
        if station.get("enabled", True)
        and station.get("dataSource", "live") == "simulator"
    ]


def simulator_feed_path(base_directory, station_id):
    station_id = str(station_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", station_id):
        raise ValueError("invalid stationId for simulator feed")
    return Path(base_directory) / "simulator_data" / f"{station_id}.xml"


class StationConfigStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self.save(DEFAULT_STATIONS)
        self._stations = self._normalize(self._read())

    def _read(self):
        try:
            with self.path.open("r", encoding="utf-8") as source:
                return json.load(source)
        except (OSError, json.JSONDecodeError) as error:
            raise ValueError(f"Station configuration is unreadable: {error}") from error

    @staticmethod
    def _normalize(stations):
        if not isinstance(stations, list):
            raise ValueError("stations must be an array")

        normalized = []
        seen_ids = set()
        numeric_ids = [
            int(str(station.get("stationId", "")).strip())
            for station in stations
            if isinstance(station, dict)
            and str(station.get("stationId", "")).strip().isascii()
            and str(station.get("stationId", "")).strip().isdigit()
        ]
        next_numeric_id = max(numeric_ids, default=0) + 1
        for station in stations:
            if not isinstance(station, dict):
                raise ValueError("each station must be an object")

            station_id = str(station.get("stationId", "")).strip().lower()
            if not station_id:
                station_id = str(next_numeric_id)
                next_numeric_id += 1
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", station_id):
                raise ValueError("stationId must use lowercase letters, numbers, and hyphens")
            if station_id in seen_ids:
                raise ValueError(f"duplicate stationId: {station_id}")
            seen_ids.add(station_id)

            name = str(station.get("name", "")).strip()
            if not name or len(name) > 80:
                raise ValueError("station name must be between 1 and 80 characters")

            data_source = str(station.get("dataSource", "live")).strip().lower()
            if data_source not in {"simulator", "live"}:
                raise ValueError("dataSource must be simulator or live")

            devices = station.get("devices", [])
            if not isinstance(devices, list):
                raise ValueError("devices must be an array")
            clean_devices = list(dict.fromkeys(str(device) for device in devices))
            unknown_devices = set(clean_devices) - set(DEVICE_SENSORS)
            if unknown_devices:
                raise ValueError("unknown device: " + ", ".join(sorted(unknown_devices)))

            capabilities = {
                sensor
                for device in clean_devices
                for sensor in DEVICE_SENSORS[device]
            }
            normalized.append({
                "stationId": station_id,
                "name": name,
                "enabled": bool(station.get("enabled", True)),
                "dataSource": data_source,
                "devices": clean_devices,
                "sensors": [sensor for sensor in SENSOR_ORDER if sensor in capabilities],
                "network": _normalize_network_config(station.get("network")),
            })

        return normalized

    def save(self, stations):
        normalized = self._normalize(stations)
        fd, temp_path = tempfile.mkstemp(
            prefix=".station-config-",
            suffix=".json",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as target:
                json.dump(normalized, target, indent=2)
                target.write("\n")
            os.replace(temp_path, self.path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        self._stations = normalized
        return self.get_stations()

    def reload(self):
        self._stations = self._normalize(self._read())
        return self.get_stations()

    def get_stations(self):
        return [dict(station, devices=list(station["devices"]), sensors=list(station["sensors"])) for station in self._stations]

    def get_station(self, station_id):
        return next(
            (station for station in self.get_stations() if station["stationId"] == station_id),
            None,
        )
