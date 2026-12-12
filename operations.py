import json
import shutil
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from history_store import normalize_timestamp


MAX_AUDIT_ENTRIES = 2000
DISK_WARNING_PERCENT = 10
DISK_DANGER_PERCENT = 5
DISK_WARNING_BYTES = 2 * 1024 ** 3
DISK_DANGER_BYTES = 512 * 1024 ** 2
BACKUP_STALE_HOURS = 48


class AuditLog:
    """Append-only record of administrator changes. Values are never stored."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def record(self, username, action, detail=""):
        entry = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "user": str(username)[:128],
            "action": str(action)[:128],
            "detail": str(detail)[:300],
        }
        with self._lock:
            lines = self._read_lines()
            lines.append(json.dumps(entry, separators=(",", ":")))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                "\n".join(lines[-MAX_AUDIT_ENTRIES:]) + "\n", encoding="utf-8",
            )

    def _read_lines(self):
        try:
            return [
                line for line in self.path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]
        except OSError:
            return []

    def recent(self, limit=200):
        with self._lock:
            lines = self._read_lines()
        entries = []
        for line in reversed(lines[-max(1, min(int(limit), MAX_AUDIT_ENTRIES)):]):
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
        return entries


def disk_status(path):
    usage = shutil.disk_usage(path)
    percent_free = usage.free / usage.total * 100 if usage.total else 0
    if percent_free < DISK_DANGER_PERCENT or usage.free < DISK_DANGER_BYTES:
        level = "danger"
    elif percent_free < DISK_WARNING_PERCENT or usage.free < DISK_WARNING_BYTES:
        level = "warning"
    else:
        level = "ok"
    return {
        "path": str(path), "totalBytes": usage.total, "freeBytes": usage.free,
        "percentFree": round(percent_free, 1), "level": level,
    }


def backup_status(maintenance_status, settings, now):
    backups = maintenance_status.get("backups") or {}
    data_backups = backups.get("data") or []
    newest = data_backups[0]["created"] if data_backups else None
    last_run = maintenance_status.get("lastRun")
    warnings = []
    if backups.get("folderError"):
        warnings.append(("danger", backups["folderError"]))
    if last_run and not last_run.get("ok"):
        warnings.append((
            "danger", f"Last {last_run.get('action', 'maintenance')} task failed: "
            f"{last_run.get('detail', 'unknown error')}",
        ))
    if settings.get("autoBackup"):
        if newest is None:
            warnings.append(("warning", "No data backups exist yet"))
        else:
            age = now - datetime.fromisoformat(newest)
            if age > timedelta(hours=BACKUP_STALE_HOURS):
                warnings.append((
                    "warning",
                    f"The newest data backup is {int(age.total_seconds() // 3600)} hours old",
                ))
    return {
        "autoBackup": bool(settings.get("autoBackup")),
        "newestDataBackup": newest,
        "dataBackupCount": len(data_backups),
        "lastRun": last_run,
    }, warnings


def station_health(config, store, now):
    station_id = config["stationId"]
    stored = next(
        (item for item in store.get_stations() if item["stationId"] == station_id), {},
    )
    stored_sensors = stored.get("sensors", {})
    day_cutoff = normalize_timestamp((now - timedelta(days=1)).isoformat())
    events = store.get_events(
        station_id, start=(now - timedelta(days=7)).isoformat(), limit=1000,
    )
    sensors = []
    for sensor_id in config["sensors"]:
        state = stored_sensors.get(sensor_id, {})
        losses = [
            event for event in events
            if event["sensor_id"] == sensor_id and event["event_type"] == "SENSOR_LOSS"
        ]
        sensors.append({
            "sensor": sensor_id,
            "status": state.get("status", "NO DATA"),
            "lastReported": state.get("updatedAt"),
            "dropouts24h": sum(1 for event in losses if event["timestamp"] >= day_cutoff),
            "dropouts7d": len(losses),
        })
    return {
        "stationId": station_id,
        "name": config.get("name", station_id),
        "status": stored.get("status", "OFFLINE"),
        "lastSeen": stored.get("lastSeen"),
        "ageSeconds": stored.get("ageSeconds"),
        "sensors": sensors,
    }


def build_health(station_configs, store_for_station, maintenance, data_directory):
    now = datetime.now(timezone.utc)
    warnings = []
    stations = []
    for config in station_configs:
        if config.get("enabled") is False:
            continue
        item = station_health(config, store_for_station(config["stationId"]), now)
        stations.append(item)
        if item["status"] == "OFFLINE":
            warnings.append({"level": "danger", "area": item["name"], "message": "Station is offline"})
        elif item["status"] != "ONLINE":
            warnings.append({"level": "warning", "area": item["name"], "message": f"Station is {item['status'].lower()}"})
        for sensor in item["sensors"]:
            if sensor["status"] == "FAILED":
                warnings.append({"level": "danger", "area": item["name"], "message": f"{sensor['sensor']} has lost data"})

    disks = {"data": disk_status(data_directory)}
    backups = None
    if maintenance is not None:
        settings = maintenance.load_settings()
        status = maintenance.status()
        try:
            disks["backup"] = disk_status(maintenance.backup_directory(settings))
        except OSError:
            pass
        backups, backup_warnings = backup_status(status, settings, now)
        warnings.extend(
            {"level": level, "area": "Backups", "message": message}
            for level, message in backup_warnings
        )
        storage = status.get("storage") or {}
        backups["databaseBytes"] = storage.get("databaseBytes")
    for name, disk in disks.items():
        if disk["level"] != "ok":
            warnings.append({
                "level": disk["level"], "area": "Disk",
                "message": f"Only {disk['percentFree']}% free on the {name} drive",
            })
    warnings.sort(key=lambda warning: warning["level"] != "danger")
    return {
        "generatedAt": now.isoformat(timespec="seconds"),
        "warnings": warnings, "stations": stations, "disks": disks, "backups": backups,
    }
