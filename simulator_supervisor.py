import os
import subprocess
import sys
import time
from pathlib import Path

from station_config import StationConfigStore, get_simulator_stations, simulator_feed_path


class SimulatorSupervisor:
    def __init__(
        self,
        base_directory,
        config_path,
        process_factory=None,
        max_simulator_seconds=600,
        clock=None,
        data_directory=None,
    ):
        self.base_directory = Path(base_directory)
        self.config_path = Path(config_path)
        self.data_directory = Path(data_directory or self.base_directory)
        self.process_factory = process_factory or subprocess.Popen
        self.max_simulator_seconds = max_simulator_seconds
        self.clock = clock or time.monotonic
        self.workers = {}

    @staticmethod
    def _stop_process(process):
        if process.poll() is not None:
            return
        try:
            process.terminate()
            process.wait(timeout=5)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    def _stop_station(self, station_id):
        worker = self.workers.pop(station_id, None)
        if worker is None:
            return
        for process in reversed(worker["processes"]):
            self._stop_process(process)

    def _start_station(self, station):
        station_id = station["stationId"]
        weather_file = simulator_feed_path(self.data_directory, station_id)
        weather_file.parent.mkdir(parents=True, exist_ok=True)
        environment = {
            **os.environ,
            "WEATHER_SIMULATOR_STATION_ID": station_id,
            "WEATHER_SIMULATOR_STATION_NAME": station["name"],
            "WEATHER_SIMULATOR_XML": str(weather_file),
        }
        creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        processes = []

        try:
            for script in ("simulator.py", "simulator_collection_loop.py"):
                process = self.process_factory(
                    [sys.executable, script],
                    cwd=str(self.base_directory),
                    creationflags=creation_flags,
                    env=environment,
                )
                processes.append(process)
        except Exception:
            for process in reversed(processes):
                self._stop_process(process)
            raise

        self.workers[station_id] = {
            "name": station["name"],
            "weatherFile": str(weather_file),
            "startedAt": self.clock(),
            "processes": processes,
        }

    def reconcile(self):
        config_store = StationConfigStore(self.config_path)
        stations = config_store.get_stations()
        current_time = self.clock()
        expired_station_ids = {
            station_id
            for station_id, worker in self.workers.items()
            if station_id in {station["stationId"] for station in stations}
            and current_time - worker["startedAt"] >= self.max_simulator_seconds
        }
        if expired_station_ids:
            for station in stations:
                if station["stationId"] in expired_station_ids and station["dataSource"] == "simulator":
                    station["dataSource"] = "live"
            stations = config_store.save(stations)

        desired = {
            station["stationId"]: station
            for station in get_simulator_stations(stations)
        }

        for station_id, worker in list(self.workers.items()):
            worker_exited = any(
                process.poll() is not None
                for process in worker["processes"]
            )
            config_changed = desired.get(station_id, {}).get("name") != worker["name"]
            if station_id not in desired or worker_exited or config_changed:
                self._stop_station(station_id)

        for station_id, station in desired.items():
            if station_id not in self.workers:
                self._start_station(station)

        return sorted(self.workers)

    def stop_all(self):
        for station_id in list(self.workers):
            self._stop_station(station_id)
