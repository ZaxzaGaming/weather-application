# Weather Operations Dashboard

A lightweight weather monitoring dashboard designed for:

- Boltek EFM-100 Atmospheric Electric Field Monitor
- Gill WindSonic Ultrasonic Anemometer
- Gill MaxiMet GMX300 Weather Station

The system provides:

- Live weather dashboard
- Custom dashboard layouts with widgets that can mix several locations side by side, per-user layout assignment, and a layout switcher
- Animated wind direction dial
- Animated wind speed gauge
- Electric field monitoring
- Temperature, humidity and pressure displays
- XML weather feed
- SQLite historical readings with station IDs
- Date-range and nearest-reading queries
- Station/date-range reports with sensor statistics and CSV export
- Per-station sensor health and alert transitions
- Password-protected administrator and viewer accounts
- Live-only, read-only client access over HTTPS
- Per-user themes and alert thresholds
- Windows-friendly startup and shutdown

For operator instructions and maintenance procedures, see [USER_MANUAL.md](USER_MANUAL.md).

Locations and user accounts are commissioned after installation and may differ
at each site. Fresh installations start with no locations or diagnostic workers.
Administrators configure
the actual equipment and sensor endpoints in **Settings**, and create accounts
and assign viewer dashboard layouts in **Users**. No location name, station ID,
username or password in an example should be treated as a production value.
See **Commissioning after installation** in the user manual.

For release packaging, protected Windows installation, upgrades, rollback and
full recovery, use [RELEASE_GUIDE.md](RELEASE_GUIDE.md). Do not deploy a copy of
this development folder. Installed deployments require organisation-issued
HTTPS credentials and separate protected program and operational-data folders.
The source-folder startup instructions below remain available for development
and existing installations; they are not the fresh-install deployment procedure.

An offline x64 Windows EXE wizard can be built with
`build_windows_exe.py --output <external EXE path> --cache <build cache>`.
It bundles verified Python 3.13.17 and asks for the organisation-issued HTTPS
certificate/key during setup. The target does not need Python preinstalled.
See the release guide for UAC, runtime retention, signing and commissioning.

Optional Microsoft Active Directory sign-in is available over verified LDAPS
with separate administrator/viewer security groups and a local recovery
administrator. Install `requirements-ldaps.txt` and run `configure_ldaps.py`
during commissioning; no directory setup is enabled by default. Application
HTTPS is required. See **Optional Active Directory sign-in (LDAPS)** in
[USER_MANUAL.md](USER_MANUAL.md) for certificate trust, group mapping, session
expiry and the directory viewer layout-access policy.

Local and AD users' themes, display units and alert thresholds are saved on the
server and follow them across browsers. Existing browser preferences are not
imported; new profiles start with defaults. AD profiles use the stable
objectGUID and appear in **Users** after first sign-in. AD viewers use the default
layout until an administrator assigns layouts; passwords and group-based
roles remain managed in AD. Back up `user_profiles.json` alongside `users.json`.

---

# Project Structure

```text
WeatherDashboard/

├── index.html
├── history.html
├── reports.html
├── settings.html
├── preferences.html
├── login.html
├── users.html
├── style.css
├── app.js
├── history.js
├── reports.js
├── theme.js
├── speed-units.js
├── app-version.js
├── app-version.json
├── login.js
├── users.js
├── preferences.js
├── access_control.py
├── USER_MANUAL.md
├── favicon.svg
├── weather-app.ico
│
├── history_live.sqlite3        (created on startup)
├── history_simulator.sqlite3   (created when diagnostics run)
├── station_config.json    (created on startup; local configuration)
├── users.json              (created at first admin setup; ignored by git)
│
├── simulator.py
├── launcher.py
├── simulator_collection_loop.py
├── history_collector.py
├── history_store.py
├── weather_server.py
├── tests/
│
├── start_weather_app.bat
├── launch_weather_app.vbs
├── create_desktop_shortcut.ps1
```

---

# Requirements

## Windows

- Windows 10 or later
- Python 3.10+

## Verify Python

Open Command Prompt:

```cmd
python --version
```

Expected output:

```text
Python 3.x.x
```

If Python is not installed:

https://www.python.org/downloads/

During installation:

✅ Add Python to PATH

---

# Installation

Choose an installation folder and copy all project files into it. No particular
drive or folder name is required. In this documentation, **installation folder**
means the folder containing `launcher.py` and `start_weather_app.bat`. File and
subfolder references are relative to that folder unless stated otherwise.

Open command shells in the installation folder before running the examples.
In File Explorer, open that folder and type `cmd` or `powershell` in the address
bar to open the corresponding shell there. Do not move or rename the folder
while the application is running; recreate the desktop shortcut if it is moved.

The installation folder contains:

```text
index.html
history.html
settings.html
style.css
app.js
history.js
theme.js
simulator.py
launcher.py
simulator_collection_loop.py
history_collector.py
history_store.py
weather_server.py
start_weather_app.bat
```

---

# First Startup

Double-click the **Weather Operations Dashboard** desktop shortcut for a hidden launch, or run the batch file from a visible Command Prompt:

```cmd
start_weather_app.bat
```

The startup sequence will:

1. Verify Python
2. Create missing folders
3. Start the simulator and history worker
4. Start the local dashboard/API server
5. Open the sign-in page automatically
6. On first startup, prompt the local operator to create the initial administrator

See the **Start and Stop** section in [USER_MANUAL.md](USER_MANUAL.md) for shutdown and reset/restart commands.

---

# Version and Desktop Shortcut

Update the `version` value in `app-version.json` and refresh the dashboard pages to display the new version.

The desktop shortcut is named **Weather Operations Dashboard** and starts the app without showing a console window. To recreate it and regenerate its icon, run this from the installation folder in PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\create_desktop_shortcut.ps1
```

The execution-policy override applies only to that PowerShell process. To start with a visible console for troubleshooting, run `start_weather_app.bat` directly.

---

# Manual Startup

Open Command Prompt in the installation folder.

For unattended startup before Windows sign-in, see **Automatic startup at
Windows boot** in [USER_MANUAL.md](USER_MANUAL.md). The optional
`configure_windows_startup.ps1` installer creates a scheduled task; it is not
enabled automatically. `run_windows_startup.ps1` runs the launcher without a
browser and records startup logs.

Start the application and its managed workers:

```cmd
python launcher.py
```

Browse to:

```text
http://localhost:8000
```

---

# Dashboard Layout

## Wind Direction

Displays:

- WindSonic bearing
- Degree labels
- Major tick marks
- Minor tick marks
- Animated direction needle

Example:

```text
247°
```

---

## Wind Speed

Displays:

- Wind speed
- Animated needle
- Graduated gauge
- Knots

Example:

```text
18.4 kts
```

---

## Electric Field

Displays:

- Boltek EFM-100 value
- Status indication

States:

```text
NORMAL
```

```text
STORM WATCH
```

```text
LIGHTNING DANGER
```

---

## Weather Widgets

Displays:

- Temperature
- Humidity
- Pressure
- UTC Timestamp
- System Status

---

# XML Format

The dashboard reads:

```xml
<weather>

    <timestamp>
        2026-10-28T22:41:00Z
    </timestamp>

    <electricField>
        4.5
    </electricField>

    <wind>

        <speed>
            18.2
        </speed>

        <direction>
            247
        </direction>

    </wind>

    <temperature>
        13.8
    </temperature>

    <humidity>
        76.5
    </humidity>

    <pressure>
        1009.2
    </pressure>

</weather>
```

---

# Simulator

The simulator generates:

- Random wind speed
- Random wind direction
- Random temperature
- Random humidity
- Random pressure
- Random electric field

Storm events are randomly introduced to test:

- Electric field alarms
- Wind increases
- Pressure changes

Start simulator manually:

```cmd
python simulator.py
```

---

# History Logging

Live readings are stored in `history_live.sqlite3`; diagnostic simulator readings are stored separately in `history_simulator.sqlite3` and automatically pruned after ten minutes. Both are keyed by station ID and timestamp, and the History/Reports APIs route to the database selected for that station.

The authenticated local API provides:

- `GET /api/stations` for station names, last-seen age, sensor states, and active alerts
- `GET /api/station-config` and `PUT /api/station-config` for location names, enablement, and installed devices
- `GET /api/history?stationId=<configured station ID>&start=...&end=...` for a date range
- `GET /api/history/nearest?stationId=<configured station ID>&timestamp=...` for the nearest saved sample
- `GET /api/reports?stationId=<configured station ID>&start=...&end=...` for sensor statistics and transition counts
- `GET /api/events?stationId=<configured station ID>` for station-scoped sensor and alert transitions

Replace placeholders with the actual location ID from Settings and URL-encode
query values when constructing requests.
- `POST /api/readings` for a collector to submit station readings
- `POST /api/alerts` for a collector or dashboard to submit active alert state

The web server is loopback-only unless both `WEATHER_TLS_CERT_FILE` and `WEATHER_TLS_KEY_FILE` point to a valid TLS certificate and private key. With TLS configured, it listens on IPv4 interfaces by default. Allow inbound TCP port 8000 in Windows Firewall only from the approved VLAN subnet. Remote browsers must use `https://<server-name>:8000`; the certificate must be trusted by clients and include the server name (or IP) in its subject alternative names. Do not expose this service to the internet or an untrusted network.

On first run, create the initial administrator on the server computer at `http://localhost:8000` before TLS is configured, or `https://localhost:8000` when it is. Administrators manage accounts and assign dashboard layouts in **Users**. Viewers can access enabled Live locations referenced by visible widgets in their assigned layouts, or the default layout when none are assigned. Dashboard, station health, history, reports, and events are restricted accordingly. Existing per-user location restrictions no longer apply. Directory passwords and roles remain managed in AD. The last enabled local administrator cannot be disabled or demoted. Viewers cannot access settings, writes, simulator data, or internal project files. Local passwords are stored as salted PBKDF2 hashes in the ignored `users.json` file. Local sessions expire after eight hours; directory sessions expire after 15 minutes. A live sensor collector should run on the dashboard host and can post readings locally:

```json
{
    "stationId": "<configured station ID>",
    "stationName": "<configured location name>",
    "timestamp": "2026-11-01T10:00:00Z",
    "readings": {
        "windSpeed": 18.4,
        "windDirection": 225.0
    }
}
```

---

# Tests

Run the storage and API tests with:

```cmd
python -m unittest discover -s tests -v
```

For the browser-side temperature unit regression tests, open
[tests/temperature_units.html](tests/temperature_units.html) directly in a browser.
It checks Celsius/Fahrenheit conversion, invalid units and existing wind-speed
conversion using an isolated mock preference store. Server profile tests cover
account isolation, persistence and directory profiles.
The shared browser unit helpers are in `speed-units.js`, which is already
served to authenticated users.

Users can choose Celsius or Fahrenheit under **Preferences > Temperature units**.
The choice applies to dashboard and history temperatures, temperature alerts,
report statistics and CSV exports. Stored readings and configured temperature
alert thresholds remain in Celsius.

Collectors and simulator workers use the selected location's configured station
ID; no particular ID is reserved by these instructions. Real collectors need
the actual stable station ID and device-specific connection settings before
they can publish readings. Replace the ID and name placeholders in JSON
examples with values from Settings.

Each location has a **Data source** setting selected during commissioning. Check Settings for the actual source; do not infer it from a location name or ID. Any enabled location can use the simulator. The launcher reconciles one simulator and collector pair per simulated location every two seconds, each with a separate generated feed, so source changes apply without restarting the launcher. Each simulator run ends after ten minutes and automatically saves that station's source as Live; the dashboard refreshes its station configuration every five seconds. Live readings then require a configured collector posting to `/api/readings`; without one, the station will show no fresh data. To inject sensor failures for testing, start the launcher with `WEATHER_SIMULATOR_SENSOR_FAILURES=1`. Simulator readings use the separate simulator database, are pruned after ten minutes, and never enter live station reports.

---

# Real Sensor Integration

Run a collector on the dashboard host. It should use the device's documented interface, validate each sample, and submit it to `POST /api/readings` with a stable station ID.

The launcher generates a fresh, in-memory collector credential and passes it to
the server and built-in collector automatically. Loopback alone does not grant
write access. Custom collectors must send `X-Collector-Token` with the matching
`WEATHER_COLLECTOR_TOKEN` configured in both server and collector environments;
keep this secret out of source, logs and browser code. When starting components
manually, generate a strong random token and supply the same value to both
processes. Restarting the launcher rotates its token. Collector-token access is
loopback-only and limited to readings (including their alert state); other writes
require an administrator session and CSRF token.

Example reading payload:

```json
{
    "stationId": "<configured station ID>",
    "stationName": "<configured location name>",
    "timestamp": "2026-11-01T10:00:00Z",
    "readings": {
        "windSpeed": 18.4,
        "windDirection": 225.0
    },
    "alerts": []
}
```

The API stores station history and health. The History page can select any station recorded by the collector. The dashboard reads the selected station's generated feed in Simulator mode and the latest API reading in Live mode. Device network addresses, output formats, and serial gateway settings must come from the actual instrument configuration; they are not assumed by this project.

---

# Troubleshooting

## Dashboard does not update

Check the selected station's **Data source** and **Last updated** time. On the dashboard computer, inspect the station API:

```text
http://127.0.0.1:8000/api/stations
```

For Simulator mode, the station feed is `simulator_data/<stationId>.xml`. For Live mode, check the separate collector and its connection to `/api/readings`. See [USER_MANUAL.md](USER_MANUAL.md) for network recovery steps.

For a visible startup log, run:

```cmd
start_weather_app.bat
```

---

## Browser shows OFFLINE

The last reading is more than 30 seconds old or no reading has been received. Check the station's source and sensor states in the dashboard. For a live station, verify the collector and network path; for a simulator station, verify its per-station feed and launcher output.

---

## Port Already In Use

Set an alternate port before starting the launcher:

```cmd
set WEATHER_APP_PORT=8001
start_weather_app.bat
```

---

# Shutdown

Close the launcher window or press:

```text
Ctrl+C
```

The launcher:

- Stops simulator
- Stops web server
- Updates status
- Cleans up processes

---

# Future Enhancements

Recommended additions:

- Wind rose display
- Beaufort scale widget
- Min/max temperatures
- Daily rainfall support
- NMEA WindSonic direct support
- Real-time WebSocket updates

---

End of README