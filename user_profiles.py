import copy
import json
import math
import os
import tempfile
import threading
import re
import uuid
from pathlib import Path


THRESHOLD_DEFAULTS = {
    "windSpeedWarning": 40, "windSpeedDanger": 50,
    "electricFieldWarning": 8, "electricFieldDanger": 15,
    "humidityWarning": 90, "humidityDanger": 95,
    "pressureWarning": 1000, "pressureDanger": 990,
    "temperatureWarning": 30, "temperatureDanger": 35,
}
PREFERENCE_DEFAULTS = {
    "theme": "signal", "windSpeedUnit": "kts", "temperatureUnit": "c",
    "thresholds": THRESHOLD_DEFAULTS,
}


def validate_preferences(patch, current):
    if not isinstance(patch, dict) or set(patch) - set(PREFERENCE_DEFAULTS):
        raise ValueError("Unknown or invalid preference fields")
    result = copy.deepcopy(current)
    for key, choices in (
        ("theme", ("signal", "daylight", "ocean", "ember", "graphite")),
        ("windSpeedUnit", ("kts", "mph", "kmh", "ms")),
        ("temperatureUnit", ("c", "f")),
    ):
        if key in patch:
            if patch[key] not in choices:
                raise ValueError(f"Invalid {key}")
            result[key] = patch[key]
    if "thresholds" in patch:
        values = patch["thresholds"]
        if not isinstance(values, dict) or set(values) != set(THRESHOLD_DEFAULTS):
            raise ValueError("All alert thresholds must be supplied")
        for key, value in values.items():
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"Invalid threshold: {key}")
            minimum, maximum = (
                (-50, 100) if key.startswith("temperature") else
                (900, 1100) if key.startswith("pressure") else
                (0, 100) if key.startswith("humidity") else (0, None)
            )
            if value < minimum or (maximum is not None and value > maximum):
                raise ValueError(f"Threshold out of range: {key}")
        for sensor in ("windSpeed", "electricField", "humidity", "temperature", "pressure"):
            warning, danger = values[sensor + "Warning"], values[sensor + "Danger"]
            if (warning > danger if sensor != "pressure" else danger > warning):
                raise ValueError("Warning and dangerous thresholds are in the wrong order")
        result["thresholds"] = dict(values)
    return result


class UserProfiles:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.data = {"preferences": {}, "directoryUsers": {}}
        if self.path.exists():
            with self.path.open(encoding="utf-8") as source:
                self.data = json.load(source)
            if (
                not isinstance(self.data, dict)
                or set(self.data) != {"preferences", "directoryUsers"}
                or not all(isinstance(value, dict) for value in self.data.values())
            ):
                raise ValueError("Invalid user profile database")
            for identity, value in self.data["preferences"].items():
                self.data["preferences"][identity] = validate_preferences(value, PREFERENCE_DEFAULTS)
            for identity, value in self.data["directoryUsers"].items():
                if (
                    not isinstance(value, dict) or value.get("username") != identity
                    or value.get("role") not in {"admin", "viewer"}
                    or not isinstance(value.get("enabled"), bool)
                    or not isinstance(value.get("displayName"), str)
                    or not isinstance(value.get("allowedStationIds"), list)
                    or any(
                        not isinstance(station, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", station)
                        for station in value["allowedStationIds"]
                    )
                ):
                    raise ValueError("Invalid directory profile")
                if not identity.startswith("ad:") or str(uuid.UUID(identity[3:])) != identity[3:]:
                    raise ValueError("Directory profile requires a stable objectGUID")

    def _save(self, data):
        descriptor, temporary = tempfile.mkstemp(prefix=".profiles-", suffix=".json", dir=self.path.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as target:
                json.dump(data, target, indent=2, allow_nan=False)
                target.write("\n")
            os.replace(temporary, self.path)
            self.data = data
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def preferences(self, identity):
        with self.lock:
            return copy.deepcopy(self.data["preferences"].get(identity, PREFERENCE_DEFAULTS))

    def save_preferences(self, identity, patch):
        with self.lock:
            value = validate_preferences(patch, self.preferences(identity))
            data = copy.deepcopy(self.data)
            data["preferences"][identity] = value
            self._save(data)
            return copy.deepcopy(value)

    def directory_login(self, user):
        with self.lock:
            data = copy.deepcopy(self.data)
            profile = data["directoryUsers"].setdefault(user["username"], {
                "username": user["username"], "enabled": True, "allowedStationIds": [],
                "authSource": "directory",
            })
            profile.update(role=user["role"], displayName=user["displayName"])
            self._save(data)
            return copy.deepcopy(profile)

    def directory_user(self, identity):
        with self.lock:
            return copy.deepcopy(self.data["directoryUsers"].get(identity))

    def directory_users(self):
        with self.lock:
            return copy.deepcopy(list(self.data["directoryUsers"].values()))

    def update_directory(self, identity, enabled, allowed_station_ids):
        with self.lock:
            data = copy.deepcopy(self.data)
            profile = data["directoryUsers"].get(identity)
            if profile is None:
                raise KeyError("Directory profile not found; the user must sign in first")
            if enabled is not None:
                if not isinstance(enabled, bool):
                    raise ValueError("Enabled must be a boolean")
                profile["enabled"] = enabled
            if allowed_station_ids is not None:
                profile["allowedStationIds"] = allowed_station_ids
            self._save(data)
            return copy.deepcopy(profile)
