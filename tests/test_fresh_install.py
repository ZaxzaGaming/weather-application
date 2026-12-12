import json
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from access_control import AccessControl
from app_paths import initialize_data_directory
from recovery import backup, restore
from tls_test_support import create_certificate


@unittest.skipUnless(os.name == "nt", "Windows deployment acceptance test")
class FreshInstallTests(unittest.TestCase):
    def test_isolated_https_setup_collection_restart_and_recovery(self):
        program = Path(os.environ.get(
            "WEATHER_ACCEPTANCE_PROGRAM_DIR", str(Path(__file__).resolve().parent.parent)
        )).resolve()
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            data = base / "data"
            initialize_data_directory(data)
            certificate, key = create_certificate(base)
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
            config = {
                "formatVersion": 1, "programDirectory": str(program), "pythonPath": sys.executable,
                "host": "127.0.0.1", "port": port, "serverName": "weather.example.test",
                "certificateFile": str(certificate), "privateKeyFile": str(key),
                "caFile": str(certificate),
            }
            (data / "deployment.json").write_text(json.dumps(config), encoding="utf-8")
            environment = {**os.environ, "WEATHER_DATA_DIR": str(data), "PYTHONDONTWRITEBYTECODE": "1"}
            context = ssl.create_default_context(cafile=str(certificate))
            url = f"https://localhost:{port}"
            log_path = base / "acceptance.log"

            def start():
                log = log_path.open("ab")
                process = subprocess.Popen(
                    [sys.executable, "-B", str(program / "launcher.py"), "--no-browser"],
                    cwd=base, env=environment, stdout=log, stderr=subprocess.STDOUT,
                )
                log.close()
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        self.fail(log_path.read_text(encoding="utf-8"))
                    try:
                        with urlopen(url + "/api/auth/status", context=context, timeout=1) as response:
                            return process, json.loads(response.read())
                    except (URLError, OSError):
                        time.sleep(0.1)
                stop(process)
                self.fail("Isolated installed server did not become ready")

            def stop(process):
                (data / ".stop-request").write_text(str(process.pid), encoding="ascii")
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    # Preserve the log and exact process identity for explicit cleanup.
                    self.fail(f"Launcher PID {process.pid} did not honor graceful stop; log: {log_path}")

            def request(path, payload=None, headers=None):
                request = Request(
                    url + path, data=json.dumps(payload).encode() if payload is not None else None,
                    headers={"Content-Type": "application/json", **(headers or {})},
                )
                with urlopen(request, context=context, timeout=5) as response:
                    return response, json.loads(response.read())

            process, status = start()
            device_stop = threading.Event()
            device = socket.socket()
            device.bind(("127.0.0.1", 0))
            device.listen(1)
            device.settimeout(10)

            def send_sensor_data():
                try:
                    connection, _ = device.accept()
                    with connection:
                        body = "Q,180,010.00,M,00,"
                        checksum = 0
                        for character in body:
                            checksum ^= ord(character)
                        frame = f"\x02{body}\x03{checksum:02X}\r\n".encode("ascii")
                        while not device_stop.is_set():
                            connection.sendall(frame)
                            device_stop.wait(0.2)
                except OSError:
                    if not device_stop.is_set():
                        raise

            sensor = threading.Thread(target=send_sensor_data)
            sensor.start()
            try:
                self.assertTrue(status["setupRequired"])
                self.assertEqual(json.loads((data / "station_config.json").read_text()), [])
                self.assertFalse((data / "simulator_data").exists())
                response, auth = request("/api/auth/bootstrap", {
                    "username": "installedadmin", "password": "test-only installed account password",
                }, {"X-Setup-Token": status["setupToken"]})
                cookie = response.headers["Set-Cookie"].split(";", 1)[0]
                headers = {"Cookie": cookie, "X-CSRF-Token": auth["csrfToken"]}
                station_request = Request(
                    url + "/api/station-config",
                    data=json.dumps({"stations": [{
                        "stationId": "west", "name": "West", "devices": ["WindSonic"], "dataSource": "live",
                        "network": {"sensors": {
                            name: {"address": "127.0.0.1", "port": str(device.getsockname()[1]), "protocol": "WindSonic"}
                            for name in ("windSpeed", "windDirection")
                        }},
                    }]}).encode(),
                    headers={"Content-Type": "application/json", **headers}, method="PUT",
                )
                with urlopen(station_request, context=context, timeout=5) as configured:
                    self.assertEqual(configured.status, 200)
                preference_request = Request(
                    url + "/api/preferences", data=b'{"temperatureUnit":"f"}',
                    headers={"Content-Type": "application/json", **headers}, method="PUT",
                )
                with urlopen(preference_request, context=context, timeout=5) as saved:
                    self.assertEqual(saved.status, 200)
                request("/api/readings", {"stationId": "west", "readings": {"windSpeed": 12}}, headers)
                self.assertFalse((base / "users.json").exists())
                self.assertTrue((data / "users.json").exists())
                with self.assertRaises(HTTPError) as denied:
                    request("/api/readings", {"stationId": "west", "readings": {"windSpeed": 99}})
                self.assertEqual(denied.exception.code, 401)
                deadline = time.monotonic() + 15
                readings = []
                while time.monotonic() < deadline:
                    _, result = request("/api/history?stationId=west", headers=headers)
                    readings = result["readings"]
                    if any(abs(reading["windSpeed"] - 19.43844) < 0.0001 for reading in readings):
                        break
                    time.sleep(0.2)
                self.assertTrue(
                    any(abs(reading["windSpeed"] - 19.43844) < 0.0001 for reading in readings),
                    "Built-in collector did not post authenticated, verified-TLS sensor data",
                )
                device_stop.set()
                device.close()
                sensor.join(timeout=12)
                response, action = request(
                    "/api/admin/server-action", {"action": "restart"}, headers,
                )
                self.assertEqual(response.status, 202)
                self.assertEqual(action["action"], "restart")
                deadline = time.monotonic() + 15
                restarted = False
                while time.monotonic() < deadline:
                    try:
                        request("/api/auth/me", headers=headers)
                    except HTTPError as error:
                        if error.code != 401:
                            raise
                        restarted = True
                        break
                    time.sleep(0.1)
                self.assertTrue(restarted, "Server did not restart after the administrator request")
                _, restarted_status = request("/api/auth/status")
                self.assertFalse(restarted_status["setupRequired"])
            finally:
                device_stop.set()
                device.close()
                sensor.join(timeout=12)
                stop(process)
            backup(data, base / "full-recovery.zip")
            restore(base / "restored", base / "full-recovery.zip")
            accounts = AccessControl(base / "restored" / "users.json")
            self.assertIsNotNone(accounts.authenticate("installedadmin", "test-only installed account password"))
            self.assertEqual(accounts.profiles.preferences("installedadmin")["temperatureUnit"], "f")
            process, status = start()
            try:
                self.assertFalse(status["setupRequired"])
            finally:
                stop(process)
