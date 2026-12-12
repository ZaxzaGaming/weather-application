import tempfile
import unittest
from pathlib import Path

from simulator_supervisor import SimulatorSupervisor
from station_config import StationConfigStore
from station_fixtures import STATIONS


class FakeProcess:
    def __init__(self, command, **options):
        self.command = command
        self.options = options
        self.stopped = False

    def poll(self):
        return 0 if self.stopped else None

    def terminate(self):
        self.stopped = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self.stopped = True


class SimulatorSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.base_path = Path(self.temp_dir.name)
        self.config_path = self.base_path / "station_config.json"
        self.config = StationConfigStore(self.config_path)
        self.config.save(STATIONS)
        self.processes = []

        def create_process(command, **options):
            process = FakeProcess(command, **options)
            self.processes.append(process)
            return process

        self.supervisor = SimulatorSupervisor(
            self.base_path,
            self.config_path,
            process_factory=create_process,
        )

    def tearDown(self):
        self.supervisor.stop_all()
        self.temp_dir.cleanup()

    def test_running_launcher_reconciles_source_changes_without_restart(self):
        self.assertEqual(self.supervisor.reconcile(), ["0"])
        self.assertEqual(len(self.processes), 2)
        self.assertEqual(
            [process.command[1] for process in self.processes],
            ["simulator.py", "simulator_collection_loop.py"],
        )
        self.assertTrue(
            (Path(__file__).resolve().parent.parent / self.processes[1].command[1]).is_file()
        )

        stations = self.config.get_stations()
        stations[1]["dataSource"] = "simulator"
        self.config.save(stations)
        self.assertEqual(
            self.supervisor.reconcile(),
            ["0", "1"],
        )
        self.assertEqual(len(self.processes), 4)
        station_feeds = {
            process.options["env"]["WEATHER_SIMULATOR_XML"]
            for process in self.processes
            if process.command[1] == "simulator.py"
        }
        self.assertEqual(len(station_feeds), 2)

        stations[1]["dataSource"] = "live"
        self.config.save(stations)
        self.assertEqual(self.supervisor.reconcile(), ["0"])
        self.assertTrue(all(process.stopped for process in self.processes[2:]))

        stations[0]["dataSource"] = "live"
        self.config.save(stations)
        self.assertEqual(self.supervisor.reconcile(), [])
        self.assertTrue(all(process.stopped for process in self.processes))

    def test_simulator_writes_to_data_directory_but_runs_protected_program(self):
        self.supervisor.data_directory = self.base_path / "operational"
        self.supervisor.reconcile()
        for process in self.processes:
            self.assertEqual(process.options["cwd"], str(self.base_path))
            self.assertEqual(
                Path(process.options["env"]["WEATHER_SIMULATOR_XML"]).parent,
                self.supervisor.data_directory / "simulator_data",
            )

    def test_simulator_automatically_returns_to_live_after_ten_minutes(self):
        now = [100.0]
        self.supervisor = SimulatorSupervisor(
            self.base_path,
            self.config_path,
            process_factory=lambda command, **options: self._create_process(command, **options),
            clock=lambda: now[0],
        )

        self.assertEqual(self.supervisor.reconcile(), ["0"])
        self.assertEqual(self.config.get_station("0")["dataSource"], "simulator")

        now[0] += 599
        self.assertEqual(self.supervisor.reconcile(), ["0"])

        now[0] += 1
        self.assertEqual(self.supervisor.reconcile(), [])
        self.assertEqual(self.config.reload()[0]["dataSource"], "live")
        self.assertTrue(all(process.stopped for process in self.processes))

    def _create_process(self, command, **options):
        process = FakeProcess(command, **options)
        self.processes.append(process)
        return process


if __name__ == "__main__":
    unittest.main()
