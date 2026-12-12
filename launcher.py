import os
import secrets
import json
import sys
import time
import signal
import atexit
import webbrowser
import subprocess
from pathlib import Path
from deployment_check import configure_environment

deployment = configure_environment()
if deployment and Path(deployment["programDirectory"]).resolve() != Path(__file__).resolve().parent:
    raise ValueError("Deployment programDirectory does not match this launcher")

from app_paths import DATA_DIR, initialize_data_directory
from runtime_lock import acquire_data_lock
if os.name == "nt":
    import msvcrt
else:
    import fcntl
from simulator_supervisor import SimulatorSupervisor

# ==================================================
# CONFIGURATION
# ==================================================

HTTP_PORT = int(os.environ.get("WEATHER_APP_PORT", "8000"))

BASE_DIR = os.path.dirname(
    os.path.abspath(__file__)
)


def dashboard_url():
    scheme = "https" if os.environ.get("WEATHER_TLS_CERT_FILE") else "http"
    return f"{scheme}://localhost:{HTTP_PORT}"


def open_dashboard():
    if "--no-browser" in sys.argv:
        return
    url = dashboard_url()
    print(f"Opening {url}")
    try:
        webbrowser.open(url)
    except Exception as ex:
        print(f"Browser launch failed: {ex}")


def acquire_instance_lock():
    initialize_data_directory()
    try:
        lock_file = acquire_data_lock(DATA_DIR)
    except RuntimeError:
        print("Weather dashboard launcher is already running.")
        open_dashboard()
        sys.exit(0)
    return lock_file


launcher_lock = acquire_instance_lock()
os.environ["WEATHER_COLLECTOR_TOKEN"] = secrets.token_urlsafe(32)
os.environ["WEATHER_LAUNCHER_PID"] = str(os.getpid())
status_path = DATA_DIR / "runtime-status.json"
stop_path = DATA_DIR / ".stop-request"
restart_path = DATA_DIR / ".restart-request"
if stop_path.exists():
    stop_path.unlink()
if restart_path.exists():
    restart_path.unlink()
status_path.write_text(json.dumps({"launcherPid": os.getpid(), "port": HTTP_PORT}), encoding="utf-8")

simulator_supervisor = SimulatorSupervisor(
    BASE_DIR,
    DATA_DIR / "station_config.json",
    data_directory=DATA_DIR,
)

# ==================================================
# PROCESS STORAGE
# ==================================================

processes = []

running = True
exit_code = 0

# ==================================================
# PROCESS HELPERS
# ==================================================

def terminate_process(proc):

    if proc is None:
        return

    try:

        if proc.poll() is None:

            print(
                f"Stopping PID "
                f"{proc.pid}"
            )

            if os.name == "nt":

                try:

                    proc.send_signal(
                        signal.CTRL_BREAK_EVENT
                    )

                except Exception:

                    proc.terminate()

            else:

                proc.terminate()

            proc.wait(
                timeout=5
            )

    except Exception:

        try:
            proc.kill()
        except Exception:
            pass

# ==================================================
# CLEANUP
# ==================================================

def cleanup(*args):

    global running

    running = False

    print()
    print(
        "Shutting down dashboard..."
    )

    simulator_supervisor.stop_all()

    for proc in processes:

        terminate_process(
            proc
        )

    if not launcher_lock.closed:
        status_path.unlink(missing_ok=True)
        stop_path.unlink(missing_ok=True)
        restart_path.unlink(missing_ok=True)
        try:
            launcher_lock.seek(0)
            if os.name == "nt":
                msvcrt.locking(launcher_lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(launcher_lock.fileno(), fcntl.LOCK_UN)
        except (OSError, ValueError):
            pass
        launcher_lock.close()

    print(
        "Shutdown complete"
    )

try:

    atexit.register(
        cleanup
    )

except Exception:
    pass

# ==================================================
# SIGNAL HANDLERS
# ==================================================

def signal_handler(
    signum,
    frame
):
    cleanup()
    sys.exit(0)

signal.signal(
    signal.SIGINT,
    signal_handler
)

try:

    signal.signal(
        signal.SIGTERM,
        signal_handler
    )

except Exception:
    pass

if os.name == "nt":

    try:

        signal.signal(
            signal.SIGBREAK,
            signal_handler
        )

    except Exception:
        pass

try:
    active_simulators = simulator_supervisor.reconcile()
    if active_simulators:
        print("Diagnostic simulators started: " + ", ".join(active_simulators))
    else:
        print("Diagnostic simulators disabled; waiting for live station collectors.")
except Exception as ex:
    print(f"Failed to start diagnostic simulators: {ex}")
    cleanup()
    sys.exit(1)

# ==================================================
# WAIT FOR FIRST DIAGNOSTIC UPDATE
# ==================================================

if active_simulators:
    time.sleep(2)

# ==================================================
# START WEB SERVER
# ==================================================

try:

    print(
        "Starting web server..."
    )

    flags = 0

    if os.name == "nt":

        flags = (
            subprocess
            .CREATE_NEW_PROCESS_GROUP
        )

    def start_web_services():
        global web_server, live_collector
        service_environment = {
            **os.environ,
            "WEATHER_APP_PORT": str(HTTP_PORT),
        }
        web_server = subprocess.Popen(
            [sys.executable, "weather_server.py"],
            cwd=BASE_DIR,
            creationflags=flags,
            env=service_environment,
        )
        processes.append(web_server)
        print(f"Web server started (PID {web_server.pid})")

        live_collector = subprocess.Popen(
            [sys.executable, "live_collector.py"],
            cwd=BASE_DIR,
            creationflags=flags,
            env=service_environment,
        )
        processes.append(live_collector)
        print(f"Live data collector started (PID {live_collector.pid})")

    start_web_services()

except Exception as ex:

    print(
        f"Failed to start web "
        f"server: {ex}"
    )

    cleanup()

    sys.exit(1)

# ==================================================
# OPEN DASHBOARD
# ==================================================

time.sleep(2)

open_dashboard()

# ==================================================
# STATUS
# ==================================================

print()
print(
    "================================"
)

print(
    "Weather Dashboard Running"
)

print(
    "Simulator:"
)

print(
    "  WindSonic"
)

print(
    "  EFM-100"
)

print(
    "  GMX300"
)

print(
    "Live data collector:"
)

print(
    "  reads sensors configured in Settings"
)

print()

print(
    "Press Ctrl+C "
    "to stop"
)

print(
    "================================"
)

print()

# ==================================================
# PROCESS MONITOR
# ==================================================

while running:

    try:
        if stop_path.exists():
            if stop_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                print("Administrator requested graceful shutdown.")
                cleanup()
                break
            print("Ignoring an invalid or stale shutdown request.")
            stop_path.unlink()

        if restart_path.exists():
            if restart_path.read_text(encoding="ascii").strip() == str(os.getpid()):
                print("Administrator requested service restart.")
                restart_path.unlink()
                terminate_process(web_server)
                terminate_process(live_collector)
                processes.remove(web_server)
                processes.remove(live_collector)
                try:
                    start_web_services()
                except Exception as ex:
                    print(f"Failed to restart web services: {ex}")
                    cleanup()
                    exit_code = 1
                    break
            else:
                print("Ignoring an invalid or stale restart request.")
                restart_path.unlink()

        active_simulators = simulator_supervisor.reconcile()

        if (
            web_server.poll()
            is not None
        ):
            print(
                "Web server "
                "exited "
                "unexpectedly"
            )

            cleanup()

            exit_code = 1
            break

        if live_collector.poll() is not None:
            print(
                "Live data collector exited; restarting"
            )

            processes.remove(live_collector)

            live_collector = subprocess.Popen(
                [
                    sys.executable,
                    "live_collector.py"
                ],
                cwd=BASE_DIR,
                creationflags=flags,
                env={
                    **os.environ,
                    "WEATHER_APP_PORT": str(HTTP_PORT),
                }
            )

            processes.append(
                live_collector
            )

        time.sleep(2)

    except KeyboardInterrupt:

        cleanup()

        break

# ==================================================
# FINAL EXIT
# ==================================================

sys.exit(exit_code)