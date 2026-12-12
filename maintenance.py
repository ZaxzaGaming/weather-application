import gzip
import json
import os
import re
import shutil
import threading
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from live_collector import load_settings as load_collector_settings
from live_collector import normalize_settings as normalize_collector_settings
from live_collector import save_settings as save_collector_settings
from station_config import StationConfigStore


DEFAULT_SETTINGS = {
    "retentionDays": 30,
    "autoMaintenance": True,
    "autoBackup": True,
    "runHour": 3,
    "dataBackupsToKeep": 3,
    "settingsBackupsToKeep": 20,
    "backupFolder": "",
}
INTEGER_LIMITS = {
    "retentionDays": (7, 3650),
    "runHour": (0, 23),
    "dataBackupsToKeep": (1, 100),
    "settingsBackupsToKeep": (1, 500),
}
BOOLEAN_SETTINGS = ("autoMaintenance", "autoBackup")
THIN_BUCKET_SECONDS = 60
SETTINGS_FORMAT = "weather-app-settings"
DATA_BACKUP_PATTERN = re.compile(r"^data-\d{8}-\d{6}\.sqlite3\.gz$")
SETTINGS_BACKUP_PATTERN = re.compile(r"^settings-\d{8}-\d{6}(-[a-z]+(-[a-z]+)?)?\.json$")


class MaintenanceBusy(RuntimeError):
    pass


def normalize_maintenance_settings(settings):
    if not isinstance(settings, dict):
        raise ValueError("settings must be an object")

    clean = dict(DEFAULT_SETTINGS)
    for key, (low, high) in INTEGER_LIMITS.items():
        value = settings.get(key, DEFAULT_SETTINGS[key])
        if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"{key} must be a whole number between {low} and {high}")
        clean[key] = value

    for key in BOOLEAN_SETTINGS:
        value = settings.get(key, DEFAULT_SETTINGS[key])
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be true or false")
        clean[key] = value

    folder = settings.get("backupFolder", "")
    if not isinstance(folder, str) or len(folder.strip()) > 260 or "\x00" in folder:
        raise ValueError("backupFolder must be a folder path of at most 260 characters")
    clean["backupFolder"] = folder.strip()
    return clean


class MaintenanceManager:
    def __init__(
        self,
        base_dir,
        store,
        station_config,
        collector_config_path,
        settings_path=None,
        state_path=None,
    ):
        self.base_dir = Path(base_dir)
        self.store = store
        self.station_config = station_config
        self.collector_config_path = Path(collector_config_path)
        self.settings_path = Path(settings_path or self.base_dir / "maintenance_config.json")
        self.state_path = Path(state_path or self.base_dir / "maintenance_state.json")
        self._lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    # ----- settings and state -----

    def load_settings(self):
        try:
            loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
            return normalize_maintenance_settings({**DEFAULT_SETTINGS, **loaded})
        except (OSError, ValueError):
            return dict(DEFAULT_SETTINGS)

    def save_settings(self, settings):
        clean = normalize_maintenance_settings({**self.load_settings(), **(settings or {})})
        self._write_json(self.settings_path, clean)
        return clean

    def _read_state(self):
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _record(self, action, ok, detail):
        with self._state_lock:
            state = self._read_state()
            state["lastRun"] = {
                "action": action,
                "ok": ok,
                "detail": detail,
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            self._write_json(self.state_path, state)

    @staticmethod
    def _write_json(path, payload):
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, path)

    # ----- backup folder -----

    def backup_directory(self, settings=None):
        settings = settings or self.load_settings()
        folder = settings["backupFolder"]
        directory = Path(folder) if folder else self.base_dir / "backups"
        if not directory.is_absolute():
            directory = self.base_dir / directory
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def list_backups(self):
        try:
            directory = self.backup_directory()
        except OSError:
            return {"data": [], "settings": [], "folderError": "Backup folder is not available"}

        def describe(pattern):
            items = []
            for path in directory.iterdir():
                if path.is_file() and pattern.match(path.name):
                    info = path.stat()
                    items.append({
                        "name": path.name,
                        "bytes": info.st_size,
                        "created": datetime.fromtimestamp(
                            info.st_mtime, timezone.utc
                        ).isoformat(timespec="seconds"),
                    })
            return sorted(items, key=lambda item: item["name"], reverse=True)

        return {
            "data": describe(DATA_BACKUP_PATTERN),
            "settings": describe(SETTINGS_BACKUP_PATTERN),
        }

    def _rotate(self, directory, pattern, keep):
        names = sorted(
            (path for path in directory.iterdir() if path.is_file() and pattern.match(path.name)),
            key=lambda path: path.name,
            reverse=True,
        )
        for path in names[keep:]:
            try:
                path.unlink()
            except OSError:
                pass

    @staticmethod
    def _stamp():
        return datetime.now().strftime("%Y%m%d-%H%M%S")

    # ----- backups -----

    def backup_data(self):
        with self._exclusive():
            return self._backup_data()

    def _backup_data(self):
        settings = self.load_settings()
        directory = self.backup_directory(settings)
        name = f"data-{self._stamp()}.sqlite3.gz"
        raw_path = directory / (name + ".copy")
        temporary = directory / (name + ".tmp")
        try:
            self.store.backup_to(raw_path)
            with raw_path.open("rb") as source, gzip.open(temporary, "wb", compresslevel=6) as target:
                shutil.copyfileobj(source, target, 1024 * 1024)
            os.replace(temporary, directory / name)
        finally:
            for leftover in (raw_path, temporary):
                try:
                    leftover.unlink()
                except OSError:
                    pass
        self._rotate(directory, DATA_BACKUP_PATTERN, settings["dataBackupsToKeep"])
        return name

    def backup_settings(self, label=None):
        with self._exclusive():
            return self._backup_settings(label)

    def _backup_settings(self, label=None):
        settings = self.load_settings()
        directory = self.backup_directory(settings)
        suffix = f"-{label}" if label else ""
        name = f"settings-{self._stamp()}{suffix}.json"
        if not SETTINGS_BACKUP_PATTERN.match(name):
            raise ValueError("invalid backup label")

        self.station_config.reload()
        payload = {
            "format": SETTINGS_FORMAT,
            "version": 1,
            "createdAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "stationConfig": self.station_config.get_stations(),
            "collectorConfig": load_collector_settings(self.collector_config_path),
            "maintenanceConfig": settings,
        }
        self._write_json(directory / name, payload)
        self._rotate(directory, SETTINGS_BACKUP_PATTERN, settings["settingsBackupsToKeep"])
        return name

    def restore_settings(self, name):
        if not isinstance(name, str) or not SETTINGS_BACKUP_PATTERN.match(name):
            raise ValueError("choose a settings backup from the list")

        with self._exclusive():
            directory = self.backup_directory()
            path = directory / name
            if not path.is_file():
                raise ValueError("that backup no longer exists")

            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                raise ValueError(f"backup file is unreadable: {error}") from error
            if not isinstance(payload, dict) or payload.get("format") != SETTINGS_FORMAT:
                raise ValueError("this is not a weather app settings backup")

            # Validate every section before changing anything.
            stations = payload.get("stationConfig")
            if stations is not None:
                StationConfigStore._normalize(stations)
            maintenance = payload.get("maintenanceConfig")
            if maintenance is not None:
                maintenance = normalize_maintenance_settings({**DEFAULT_SETTINGS, **maintenance})
            collector = payload.get("collectorConfig")
            if collector is not None:
                normalize_collector_settings(collector)

            safety = self._backup_settings("pre-restore")
            restored = []
            if stations is not None:
                self.station_config.save(stations)
                restored.append("locations")
            if collector is not None:
                save_collector_settings(self.collector_config_path, collector)
                restored.append("live collector")
            if maintenance is not None:
                self._write_json(self.settings_path, maintenance)
                restored.append("backup and retention")

        self._record("restore-settings", True, f"Restored {name}")
        return {"restored": restored, "safetyBackup": safety}

    # ----- retention -----

    def run_thinning(self):
        with self._exclusive():
            return self._run_thinning()

    def _run_thinning(self):
        settings = self.load_settings()
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings["retentionDays"])
        removed = self.store.thin_readings_before(cutoff, THIN_BUCKET_SECONDS)
        freed = self.store.compact() if removed else 0
        result = {"rowsRemoved": removed, "bytesFreed": freed}
        self._record(
            "thin",
            True,
            f"Removed {removed:,} readings older than {settings['retentionDays']} days, "
            f"freed {freed / 1048576:.1f} MB",
        )
        return result

    # ----- scheduling -----

    class _Exclusive:
        def __init__(self, lock):
            self.lock = lock

        def __enter__(self):
            if not self.lock.acquire(blocking=False):
                raise MaintenanceBusy("another maintenance task is already running")

        def __exit__(self, *exc):
            self.lock.release()

    def _exclusive(self):
        return self._Exclusive(self._lock)

    def run_scheduled(self, now=None):
        now = now or datetime.now()
        settings = self.load_settings()
        today = now.date().isoformat()

        with self._state_lock:
            state = self._read_state()
            if now.hour < settings["runHour"] or state.get("lastScheduledDate") == today:
                return False
            state["lastScheduledDate"] = today
            self._write_json(self.state_path, state)

        # Back up first so the backup still has the full-detail readings.
        if settings["autoBackup"]:
            for action, task in (("auto-backup-settings", self.backup_settings), ("auto-backup-data", self.backup_data)):
                try:
                    name = task()
                    self._record(action, True, f"Created {name}")
                except Exception as error:
                    self._record(action, False, str(error))
        if settings["autoMaintenance"]:
            try:
                self.run_thinning()
            except Exception as error:
                self._record("thin", False, str(error))
        return True

    def start(self):
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="maintenance", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.wait(60):
            try:
                self.run_scheduled()
            except Exception:
                traceback.print_exc()

    def status(self):
        settings = self.load_settings()
        state = self._read_state()
        try:
            storage = self.store.get_storage_stats()
        except Exception:
            storage = None
        try:
            folder = str(self.backup_directory(settings))
        except OSError:
            folder = None
        return {
            "storage": storage,
            "backupFolder": folder,
            "backups": self.list_backups(),
            "lastRun": state.get("lastRun"),
            "lastScheduledDate": state.get("lastScheduledDate"),
            "busy": self._lock.locked(),
        }
