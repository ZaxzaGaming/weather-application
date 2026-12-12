 # Hebrides Range Weather Dashboard

## User and Maintenance Manual

This manual covers the Windows dashboard, its local history service, and routine recovery procedures. It does not replace the manufacturer manuals or site safety procedures for instruments, masts, cabling, power, or network equipment.

### Installation folder and file references

The **program folder** (also called the installation folder) contains `launcher.py` and the application code. Fresh deployments have a separate **data folder**, selected by the installer and passed as `WEATHER_DATA_DIR`. Databases, local accounts, profiles, location/collector/AD settings, simulator feeds and runtime logs belong to the data folder; HTML, JavaScript, scripts and manuals belong to the program folder. Certificate and private-key files are separate protected files referenced by deployment configuration. Never put a CA private key in either folder.

Folder drives and names depend on your installation. Consult the installed `deployment.json` in the data folder and your commissioning record for the actual paths. Existing source-folder installations without `WEATHER_DATA_DIR` retain their existing colocated data; these are not migrated automatically.

For a new production installation, upgrade, rollback or full recovery, follow [RELEASE_GUIDE.md](RELEASE_GUIDE.md). Do not copy a working development folder onto the target computer.

The Windows EXE setup wizard includes its own Python runtime and asks for the organisation-issued server certificate/key, optional CA chain, client DNS name, program/data folders and startup choices. No target-machine Python installation or Internet download is needed. It requires administrator approval and does not automatically start the server or open the firewall. The release guide describes the unsigned build's signing requirements and target-site commissioning checks.

For EXE installations, the setup wizard creates a **Weather Operations Dashboard** desktop shortcut by default. After setup and commissioning, double-click it to start the installed app and open its dashboard in the browser. Keep the launched console window open while it runs; close it or press Ctrl+C there to stop the app. This shortcut does not enable automatic Windows startup.

Run command examples from the installation folder. In File Explorer, open that folder and type `cmd` or `powershell` in the address bar to open the corresponding shell there. Certificate and private-key paths are configured separately and must point to the actual files supplied for your installation.

## System Overview

Locations, equipment assignments and user accounts are configured by the site administrator after installation. Their names, number, station IDs, data sources and access permissions may differ between installations. Check **Settings** for the actual location configuration and **Users** for the actual accounts and permissions; this manual does not prescribe a fixed location list or any usernames or passwords.

Fresh installations have no locations, accounts or automatically enabled simulator. Existing installations retain their saved configuration. Examples in this manual illustrate formats only; substitute your configured values.

The dashboard, API and built-in collector run together on the Windows computer. Each location can be switched between Live and the simulator in Settings.

The **Diagnostic simulator** produces synthetic readings. **Live sensor collector** uses the built-in collector (`live_collector.py`, started by the launcher), which reads each sensor through its MOXA NPort endpoint and posts the readings to the local API. Configure it in **Settings > Live Data Collector** (see the step-by-step sensor setup section).

## Login and Access Administration

On a fresh installed deployment, open `https://localhost:<configured port>` on the dashboard computer. The organisation-issued certificate must be trusted and valid for both `localhost` and the configured client server name. Create the initial administrator there; first-admin setup requires a local setup challenge and is rejected from network clients. Use a unique password of at least 12 characters. The password is stored as a salted PBKDF2 hash in the data folder's `users.json`; include this file in protected backups. Existing source-folder development installations may still use loopback-only HTTP when TLS has not been configured; this is not the installed production mode.

After signing in, administrators can open **Users** to create accounts with either role:

- **Administrator**: can view simulator and live data, change location/equipment settings, and manage accounts.
- **Viewer**: can view enabled Live locations referenced by visible location-specific widgets in their assigned dashboard layouts, along with their history, reports, and events. If no layouts are assigned, the default layout determines access. Hidden widgets and all-locations widgets do not grant access. Viewers cannot access Settings, simulator data, or write APIs.

Administrators can use **Settings > Server Control** to restart the web server and live data collector, or stop the dashboard. Restarting keeps the diagnostic simulator running and reloads the page when the server is available again. Stopping disconnects all users; start the dashboard again from its shortcut or launcher on the server computer. These controls are available when the dashboard was started by its launcher.

Administrators can change local roles, assign layouts, reset another local user's password, and disable accounts. Layout assignments and edits determine viewer location access on each request; previous per-user location restrictions no longer apply. A visible widget that follows the first location grants access to the first enabled Live location. The dashboard, station-health list, history, reports, and events all honor this access. At least one enabled local administrator must remain. Local user changes revoke that user's active sessions; directory disablement is checked on each request. Local sessions expire after eight hours and directory sessions after 15 minutes; use **Sign out** on shared computers.

### Commissioning after installation

1. Create the initial administrator on the server computer, choosing the site's own username and password. If accounts already exist, use an authorized existing administrator account instead.
2. In **Settings**, add locations to match the site, and select only the equipment actually installed at each location. New locations default to Live; diagnostics must be explicitly selected.
3. Configure each live location's Moxa host/IP, TCP port, protocol and collector options. Enable the required locations and select **Live sensor collector** for production readings. Use the simulator only for diagnostics.
4. In **Users**, create the required administrator and viewer accounts and assign their dashboard layouts. Review the visible location-specific widgets in those layouts and in the default layout; recheck access when layouts or locations change.
5. Verify the available location lists, incoming readings, History and Reports using the intended accounts before handing the installation over to operators.

### Enable secure VLAN access

For fresh installed deployments, HTTPS, the port and listener are defined in the data folder's `deployment.json`. Run the deployment check described in the release guide after certificate renewal or configuration changes. The collector verifies certificate trust and the `localhost` name; its verification cannot be disabled in installed mode. The environment-variable instructions below describe existing source-folder deployments.

Without TLS configuration, the server binds only to loopback. Do not enable HTTP login on the VLAN. Obtain a server certificate and private key in PEM format from the organization's certificate authority. The certificate must be trusted by client computers and include the DNS name used by clients (and `localhost` if the server browser will use HTTPS locally). If clients will use an IP address, that IP must also be in the certificate's subject alternative names.

Set these environment variables for the launcher process. For repeated desktop-icon use, configure them in Windows **Environment Variables** so the launcher inherits them; for a one-time console launch, use the example below from the installation folder. Replace the placeholders with the actual full file paths (including drive and filename) before running it:

```cmd
set "WEATHER_TLS_CERT_FILE=<full path to server certificate PEM file>"
set "WEATHER_TLS_KEY_FILE=<full path to private key PEM file>"
start_weather_app.bat
```

When a certificate is configured, the server listens on IPv4 interfaces by default and the launcher opens `https://localhost:8000`. To use another port, set `WEATHER_APP_PORT` too. Do not set `WEATHER_APP_HOST` to a non-loopback address without both TLS variables; the server will refuse to start. TLS 1.2 or newer is required.

Have the network administrator allow inbound TCP port `8000` only from the approved VLAN subnet, using the appropriate Domain/Private profile. Do not use `Any`, enable the rule on a Public profile, or configure router port forwarding. The service is intended for a trusted VLAN, not the public internet.

Run `ipconfig` on the dashboard computer to identify its VLAN adapter address. Client browsers then use:

```text
https://<server-DNS-name>:8000
```

The certificate must match the name in the URL. Sign in with an administrator-created viewer account. Using `localhost` or `127.0.0.1` on the server computer reaches that computer's local service; a remote device's `localhost` refers to itself.

### Optional Active Directory sign-in (LDAPS)

Local accounts remain the default. During installation, an administrator can enable Microsoft Active Directory authentication using encrypted LDAPS on TCP port 636. Plain LDAP and unverified certificates are not supported. The browser must also use HTTPS, including on the server computer. This option does not issue certificates or configure a private CA.

1. Configure HTTPS for the application and verify it works with a trusted server certificate. Create and test the initial **local recovery administrator** before using directory sign-in; keep that account available during directory outages.
2. Ask the directory administrator for the domain controller's certificate DNS name, the users' UPN suffix, the search-base distinguished name (DN), and two distinct security-group DNs for application administrators and viewers. Use dedicated groups, not broad groups such as Domain Users. The domain controller must accept authenticated user searches for the configured base and group membership.
3. Obtain the directory's issuing CA certificate chain in PEM format. Store it at a protected local path accessible to the application runtime account. Only the public CA certificates belong here, never a CA private key. The controller certificate must match its configured DNS name.
4. From the installation folder, install the optional dependency into the Python installation that runs the app:

```cmd
python -m pip install -r requirements-ldaps.txt
```

5. Run the setup command below with values supplied for your installation. Placeholders are not production values. Group and search-base values must be full DNs, not friendly display names:

```cmd
python configure_ldaps.py --host "<domain controller DNS name>" --domain "<UPN suffix>" --base-dn "<directory search base DN>" --admin-group-dn "<administrator group DN>" --viewer-group-dn "<viewer group DN>" --ca-file "<full path to directory CA PEM file>"
```

The command creates `directory_auth.json` in the configured data folder (`WEATHER_DATA_DIR`) and refuses to overwrite an existing file. Without that variable, existing source-folder deployments use the installation folder. No bind/service-account password is needed or saved: the user's supplied credentials bind directly over LDAPS. Protect configuration files against unauthorized changes. The setup command validates settings but does not test a real directory connection. Restart the app after configuration changes. If LDAPS is configured without application HTTPS, startup fails explicitly.

6. On the sign-in page select **Active Directory**, then use your directory username or `user@domain` and directory password. Only the configured UPN suffix is accepted; `DOMAIN\user` is not accepted. Users outside both groups are denied. Nested group membership is supported through Active Directory's matching-in-chain lookup; primary-group membership alone is not supported. Administrator membership takes precedence when a user belongs to both groups.
7. Test a directory administrator, a viewer, a user outside both groups, and the local recovery administrator. A directory profile appears in **Users** after the user's first successful sign-in. Directory viewers use the default layout until an administrator assigns layouts. Verify that only enabled Live locations referenced by visible widgets in those layouts appear in Dashboard, History and Reports, and that viewers cannot access Settings or Users.

Directory profiles are linked to Active Directory's stable **objectGUID**, not the username, so an account rename preserves its preferences and layout assignments. The current directory sign-in name is displayed in Users, with an Active Directory label; passwords are never saved. Manage passwords and group-based roles in Active Directory. In application **Users**, administrators can assign layouts or disable a directory profile's application access; changes apply to existing sessions on their next request. Directory roles are read-only in Users. Administrators retain access to all locations.

Directory sessions last **15 minutes**; AD group changes or AD account disablement take effect on the next sign-in, so an existing session can retain its group role until it expires. Disabling a profile in the application takes effect immediately on subsequent requests. Local sessions retain their existing eight-hour lifetime. Directory connection failures produce an explicit unavailable message; there is no automatic fallback to local authentication. Select **Local account** explicitly for recovery.

For boot-time startup, install the dependency for the machine-wide Python interpreter and ensure Local System can read the directory CA file as well as the HTTPS certificate/key. Check network access to the controller's LDAPS port before commissioning. To disable directory sign-in, stop the app, move `directory_auth.json` out of the installation folder, and restart; local accounts and saved data remain unchanged.

## Start and Stop

### Start with the desktop icon

Double-click **Weather Operations Dashboard** on the Windows desktop. The hidden launcher starts the services and opens the dashboard in the browser, normally at `http://localhost:8000`. Closing the browser does not stop the services.

### Start with a visible console

The batch-file instructions below are for existing source-folder deployments.
For installed deployments, use the data-directory launch command in
[RELEASE_GUIDE.md](RELEASE_GUIDE.md); do not launch against the program folder
as if it contained operational data.

For troubleshooting, open Command Prompt in the installation folder and run:

```cmd
start_weather_app.bat
```

The console shows startup errors and worker output. The launcher starts one simulator/collector pair for every enabled Simulator station. A second launcher for this installation exits without starting duplicate workers.

### Automatic startup at Windows boot

This optional setup runs before anyone signs in. It does not open a browser and is not enabled by installing the application files alone.

1. Install Python for all users. Use the actual machine-wide executable, not a Microsoft Store alias or a per-user Python installation.
2. Put the application in a local installation folder available before sign-in. Restrict changes to application scripts to trusted administrators. Fresh installed startup runs as **LocalService**, with read/execute access to Python and the program folder and write access to its separate data folder. Existing source-folder startup is a separate legacy configuration. Do not use mapped drives or assume the signed-in user's network credentials are available.

   The production installer prepares protected program and data permissions. Startup refuses unsafe program/Python permissions: these trees must be owned by Administrators, SYSTEM or TrustedInstaller; ordinary users and the runtime account may not change executable code. Reparse points and unsafe ancestors are rejected. A user-writable extracted folder is not a suitable permanent program installation. Repeat validation after upgrades. Run manual maintenance elevated when the protected installation requires it.
3. For installed deployments, pass the data folder to the installed startup tooling; `deployment.json` supplies HTTPS and listener configuration. For existing source-folder deployments, configure required `WEATHER_*` variables as Windows **system** variables, not user variables. Give the configured runtime account read access to the server certificate and private key. Use a certificate valid for the client server name and `localhost`, and install the issuing CA certificate in the appropriate machine/client trust stores. Do not place the CA private key in the application folder. Startup tooling does not create certificates.
4. Stop any existing desktop or console instance. Open PowerShell **as Administrator**, change to the installation folder, and run the following command after replacing the Python-path placeholder:

```powershell
.\configure_windows_startup.ps1 -PythonPath '<full path to machine-wide python.exe>'
```

The installer creates the **Weather Operations Dashboard** task in Windows Task Scheduler. It does not start it immediately or replace an existing task. Reboot to test startup with the system environment and network available. To start the registered task manually:

```powershell
Start-ScheduledTask -TaskName 'Weather Operations Dashboard'
```

After startup, open the configured dashboard URL and verify station timestamps advance. The task runs continuously without a time limit and does not stop when the user signs out. For installed startup, consult the release guide for the data-folder logs, rotation, retry policy and maintenance stop procedure. Check Task Scheduler's status and Last Run Result if startup fails. This is a scheduled task, not a Windows service.

For maintenance, stop the task in Task Scheduler (or use the command below), confirm its launcher and workers have exited, and only then start a manual instance:

```powershell
Stop-ScheduledTask -TaskName 'Weather Operations Dashboard'
```

To disable future boot-time startup, run the following as Administrator from the installation folder:

```powershell
.\configure_windows_startup.ps1 -Remove
```

Removing the task does not stop an already running instance or delete accounts, settings or history. If the installation folder or Python executable moves, remove the old task and install it again with the new paths. Do not register multiple tasks for the same installation.

### Stop a visible launcher

In the same Command Prompt that started the app, press `Ctrl+C` once and wait for `Shutdown complete` before closing the window. Closing the browser does not stop the launcher.

### Stop a hidden desktop launcher

Open PowerShell in the installation folder. The example sets `$project` from the current folder, finds launcher processes whose parent batch file belongs to that folder, then stops only those launcher trees and their workers:

```powershell
$project = (Get-Location).Path
$batchPath = Join-Path $project 'start_weather_app.bat'
$processes = @(Get-WmiObject Win32_Process)
$launcherIds = foreach ($process in $processes) {
  if ($process.CommandLine -match 'launcher\.py') {
    $parent = $processes | Where-Object {
      $_.ProcessId -eq $process.ParentProcessId
    } | Select-Object -First 1
    if ($parent -and $parent.CommandLine.IndexOf(
      $batchPath,
      [StringComparison]::OrdinalIgnoreCase
    ) -ge 0) {
      $process.ProcessId
    }
  }
}
if ($launcherIds) {
  $launcherIds | ForEach-Object { taskkill.exe /PID $_ /T /F }
} else {
  Write-Output 'No launcher for this project is running.'
}
```

Use the visible-console `Ctrl+C` method when possible; the hidden-launcher command force-stops its process tree.

### Reset or restart the launcher

Reset means stop the launcher and start it again. It does **not** reset user accounts, passwords, station settings, themes, thresholds, or history. After stopping it, open PowerShell in the installation folder and run:

```powershell
$project = (Get-Location).Path
$env:WEATHER_APP_PORT = '8000'
Start-Process -FilePath "$env:SystemRoot\System32\wscript.exe" `
  -ArgumentList ('"' + (Join-Path $project 'launch_weather_app.vbs') + '"') `
  -WorkingDirectory $project
```

Change `WEATHER_APP_PORT` to the port used by your installation. Set any required TLS environment variables in this PowerShell session or as Windows user/system environment variables before starting. The launcher lock prevents duplicate instances; stop the existing one before retrying if it reports that another launcher is running.

### Requirements

- Windows 10 or later
- Python 3.10 or later available as `python` on `PATH`
- Project files kept together in the same folder

The dashboard version appears in the header. To change it, edit the `version` value in `app-version.json` and refresh the browser.

## Using the Dashboard

The navigation order is **Dashboard, History, Reports, Settings, Preferences, Users** on every page. **Settings** and **Users** are visible only to administrators. Account identity and **Sign out** follow the page links.

### Dashboard

- Use **Layout** to switch between the dashboard layouts available to your account. A layout is a saved arrangement of widgets, and each widget can show a different location, so one layout can mix sensors from several locations.
- Each widget shows a location badge so you always know which station a reading belongs to.
- Administrators can press **Edit layout** to rearrange widgets, add or remove widgets (including the same widget for several locations), pick the location each widget shows, hide widgets, create or delete layouts, and set the default layout everyone sees. Administrators assign viewer layouts from the **Users** page; administrator accounts can access all layouts, so their assignment controls are disabled.
- Existing widgets that were set to follow the first available location continue to do so; the editor displays the location they currently follow. Select a location to bind a widget to it instead.
- Check the system state and **Last updated** time before relying on a reading. These summarise every location shown by the current layout.
- Check **Station Health** for each installed sensor's state and the station's last-reading age.
- Review **Active Alerts** and **Sensor Events** for current conditions and recent state changes.

Station health is `ONLINE` when the last reading is no more than 10 seconds old, `WARNING` when it is more than 10 and no more than 30 seconds old, and `OFFLINE` when it is older than 30 seconds or no reading exists. Individual sensors can also show `NO DATA` or `FAILED` even while another sensor at the station is working.

Wind speed is stored in knots. Choose knots, miles per hour, kilometres per hour, or metres per second from **Preferences > Wind speed units**; the dashboard, history readings, dials, charts, and wind-speed alert values use the selected unit. Alert thresholds remain configured in knots. The timestamp is UTC.

Temperature is stored in Celsius. Choose Celsius or Fahrenheit from **Preferences > Temperature units**; dashboard and history temperatures, temperature alert values, report statistics and CSV exports use the selected unit. Temperature alert thresholds remain configured and evaluated in Celsius, so changing display units does not change alert severity.

### History and Reports

- **History**: choose a station and date/time, then select **View reading**. The page displays the nearest saved sample and available history for that station.
- **Reports**: choose a station and time range, generate the report, and use **Export CSV** to download the results.
- Historical records are separated by station ID and data source.

Simulator history is diagnostic only and is automatically pruned after ten minutes. Do not use it as long-term evidence or as a substitute for live measurements.

### Settings

Successful changes on Settings, Preferences, Users and the dashboard show a brief notification in the bottom-right corner. Errors remain visible beside the relevant controls.

- **Location**: choose a station, change its display name, enable or disable it, and save.
- **Data source**: choose Simulator or Live. Changes are applied by the running launcher within a few seconds; a launcher restart is not normally required.
- **Installed equipment**: select the equipment actually assigned to the station. This controls which measurements the UI expects and displays; it does not install or configure a hardware driver.
- **Live sensor endpoints**: for each installed measurement, record the sensor or gateway host/IP, TCP port, and documented protocol. Wind direction and wind speed have separate entries even if they come from the same instrument.

- **Add, save and delete locations**: the buttons at the top of the section add a numbered location, save the selected one, or delete it. Deleting asks you to type the location ID, offers a CSV download of its readings and events first, and permanently removes its saved history. When no enabled locations exist, the dashboard shows a notice directing administrators to Settings.

These fields are saved as station configuration metadata for the collector to use. They do not assign switch ports to VLANs, change firewall/routing rules, or connect to a sensor by themselves. Actual live data still requires a collector configured for the instrument's documented protocol and network path. Do not enter passwords or other secrets in these fields; keep credentials in the collector's protected configuration.

No VLAN ID or subnet entry is needed in the app. Configure VLAN membership and IP addressing on the network switch, Windows computer and Moxa instead. The collector uses the configured host/IP and TCP port.

### Reading sensors through a MOXA NPort

A MOXA NPort is a serial-to-Ethernet device server that carries each sensor's serial stream over TCP/IP. Gather the following before configuring a live station.

**From the NPort**

- **IP address** on the sensor VLAN, with subnet mask and gateway. The collector computer must be able to reach that subnet.
- **TCP port for each serial port**. Defaults are usually 4001 for serial port 1, 4002 for port 2, and so on; confirm in the NPort web console.
- **Operation mode**: *TCP Server* (the NPort listens and the collector connects; the simplest option), *TCP Client* (the NPort connects out to an IP and port, so the collector must listen), or *Real COM / Virtual COM* (the MOXA driver presents a Windows COM port).
- **Serial settings** matching the sensor: baud rate, data bits, parity, stop bits, and interface (RS-232, RS-422 or RS-485).

**From each sensor's manual**

- **Output format and protocol**, for example WindSonic (continuous ASCII, with the format and baud rate set in the sensor), Boltek EFM-100 (serial ASCII, commonly 9600 baud), and MaxiMet GMX300 (ASCII with a selectable message format, baud rate and interface).
- **Streaming or polled output**: whether the sensor sends continuously or only replies to commands.
- **Units and scaling**, such as m/s versus knots, so values are converted correctly.

**Entering them in Settings**

| Settings field | Value |
|---|---|
| Host / IP | The NPort's IP address |
| TCP port | The NPort TCP port, for example `4001` (not the physical serial port number) |
| Protocol | Choose from the drop-down, for example `WindSonic`, `NMEA MWV`, `EFM-100` or `CSV` |

These entries only record the endpoint details; the collector (below) does the reading. Choose **Protocol** from the drop-down rather than typing a label.

**Checking the connection**

1. Have the network administrator allow the collector computer to reach the NPort on the TCP port.
2. Confirm reachability with `Test-NetConnection <NPort IP> -Port 4001`, or open a raw TCP connection with a terminal tool such as PuTTY and check that sensor text appears.
3. The built-in live data collector (`live_collector.py`, started and restarted automatically by the launcher) reads these endpoints and posts readings to the dashboard. See below.

### Step-by-step sensor setup

Follow these steps once per piece of equipment. The sensor settings below are the usual factory values; confirm them against each manufacturer's manual and your own unit before relying on them, because firmware and orders differ.

**Steps common to every sensor**

1. **Wire the sensor to a spare NPort serial port** using the interface the sensor is set to (RS-232, RS-422 or RS-485), and note which NPort serial port it uses.
2. **Set the NPort serial port** in its web console: baud rate, data bits, parity and stop bits must match the sensor exactly, and the interface must match the wiring.
3. **Set the NPort operation mode to TCP Server** for that port, and note the **TCP port** (normally 4001 for serial port 1, 4002 for port 2, and so on). Set the NPort's TCP alive check and inactivity timeout so an idle connection is not dropped.
4. **Check the stream** from the collector computer: `Test-NetConnection <NPort IP> -Port <TCP port>`, then open a raw TCP session (PuTTY, "Raw") and confirm readable text appears. Fix this before touching the app; the collector can only read what the terminal can.
5. In the app, open **Settings > Locations** as an administrator. Choose the location, tick the equipment under **Installed equipment**, set **Data source** to **Live**, and make sure the location is enabled.
6. Under **Live sensor endpoints**, enter the NPort **Host / IP**, the **TCP port** and the **Protocol** for each measurement the equipment provides. Click **Save location**.
7. Open **Settings > Live Data Collector**, click **Reload**, and find the block headed with the equipment name. Set the options listed for that equipment below, then click **Save**. Changes apply within a few seconds.
8. **Confirm it works**: the launcher console shows `connected` and `receiving data (<parser> parser)` for that endpoint, and the location's value appears on the Dashboard within a few seconds. If not, see the console messages listed at the end of the next section.

**Gill WindSonic (wind speed and direction)**

Equipment settings (using Gill's WindCom software or the unit's configuration mode):

1. Set the unit's output format to **ASCII polar** (the default) or **NMEA 0183 MWV**. Pick the one you will select as the Protocol in step 6.
2. Set the baud rate (commonly 9600), 8 data bits, no parity, 1 stop bit, and the interface (RS-232 or RS-422) to match the NPort.
3. Choose the message mode: **Continuous** (the unit sends readings by itself, the default) or **Polled** (the unit only answers when asked, needed on some network setups). Note the unit identifier letter (default `Q`) if you use Polled.
4. Set the speed units (m/s, knots and so on) and make sure speed and direction are both output.

App settings:

1. Protocol: **WindSonic (Gill ASCII)** for ASCII polar output, or **NMEA 0183 MWV** for NMEA output. Apply it to both **Wind Speed** and **Wind Direction**, using the same Host / IP and TCP port.
2. In **Live Data Collector**, **Parser** matches the output format (WindSonic or NMEA); leave **Automatic** unless the block shows the wrong one.
3. **Continuous mode:** leave **Poll every** blank.
4. **Polled mode:** enter **Poll every (seconds)**, for example `1`, and set **Poll command** to `?` followed by the unit identifier, for example `?Q`. The collector sends the command on connect and then at that interval.
5. Leave **Scale factors** blank unless you need a calibration correction, for example `windSpeed=1.02`. Speed units in the data (M, N, K, P, F) are converted to knots automatically.

**Boltek EFM-100 (electric field)**

Equipment settings:

1. Connect the EFM-100 serial output (RS-232, commonly 9600 baud, 8 data bits, no parity, 1 stop bit) to the NPort.
2. Check it outputs the serial ASCII format `$+01.23,0*hh`: field in kV/m, status `0` meaning good.

App settings:

1. Protocol: **Boltek EFM-100** for **Electric Field**, with the NPort Host / IP and TCP port.
2. In **Live Data Collector**, the block is headed **Boltek EFM-100** with **Parser** set to EFM-100 (Automatic follows the installed equipment).
3. **Field scale factor:** leave blank when the unit reports kV/m. Enter `-1` to invert polarity, or `0.001` if the unit reports V/m. Readings with a non-zero status are ignored by the collector.

**MaxiMet GMX300 (temperature, humidity, pressure)**

Equipment settings:

1. Using the GMX's configuration software, choose a **text message format** (ASCII/CSV) and a serial interface (RS-232, RS-422 or RS-485) to match the NPort. Set the baud rate (the factory value is commonly 19200), 8 data bits, no parity, 1 stop bit.
2. Set the message to be sent **continuously** at a regular interval, and select temperature, humidity and pressure in it. Note the **units** it uses (°C, %, hPa) because the dashboard stores temperature in °C, humidity in % and pressure in hPa.
3. Capture one full line from the terminal (step 4 of the common steps) and write down the **column order**, separator and any leading or trailing characters.

App settings:

1. Protocol: **CSV / delimited text** for **Temperature**, **Humidity** and **Pressure**, all with the same Host / IP and TCP port.
2. In **Live Data Collector**, the block is headed **MaxiMet GMX300** with **Parser** CSV.
3. **CSV delimiter:** the separator in your captured line (comma by default).
4. **CSV columns in order:** list the sensor for each column in the order of your captured line, leaving an entry blank to skip a column. For example, if the line is `Q,22.4,55,1013.2,...` enter `, temperature, humidity, pressure`. A column that is not listed or not a number is ignored.
5. A trailing checksum is handled automatically: for `<STX>...<ETX>hh` framing the collector verifies the checksum (a bad line is dropped) and removes it, and a trailing `*hh` is stripped, so the last column reads normally. List the leading unit letter as a blank column.
6. **Scale factors** correct units, for example `pressure=10` if the unit reports kPa, or `pressure=0.01` if it reports Pa.
7. **Text encoding** stays on ASCII unless the unit sends symbols such as °; then choose Latin-1 or Windows-1252.

**Final check for each location**

- The Dashboard **Station Health** shows each sensor as reporting; a sensor with no recent data shows as lost after 10 seconds.
- Compare each live value with a trusted reference reading at least once, to confirm units and polarity.
- After replacing equipment, repeat the steps for that unit only, and keep the location ID unchanged to preserve history.

### Live data collector

The collector runs for every enabled location whose **Data source** is **Live**. It reads the **Host / IP** and **TCP port** saved for each measurement in Settings, opens a TCP connection to the NPort (TCP Server mode on the NPort), parses the sensor text, merges the latest values per location, and posts them every two seconds. Readings older than 10 seconds are dropped, so a silent sensor shows as lost. The collector re-reads Settings every few seconds, so endpoint changes apply without a restart. Its output appears in the launcher console.

Choose the **Protocol** from the drop-down in Settings so the collector uses the right parser (the list is filtered to the protocols that suit each measurement; a previously saved custom value is kept and marked "custom"):

| Protocol | Reads |
|---|---|
| `WindSonic` | Gill ASCII polar output (`<STX>Q,dir,speed,unit,status,<ETX>checksum`). Checksum and status are verified; speed units M, N, K, P, F are converted to knots. |
| `NMEA MWV` | NMEA 0183 wind sentences with checksum verification. |
| `EFM-100` | Boltek EFM-100 output (`$+01.23,0*hh`) in kV/m; non-zero status readings are ignored. |
| `CSV` | Delimited text (for example MaxiMet) using columns you define in `collector_config.json`. |

If the label is unrecognised, or does not suit the installed equipment (for example `CSV` on a Boltek EFM-100), the parser follows the equipment: wind sensors use WindSonic (or NMEA if the label says so), electric field uses EFM-100, and temperature, humidity and pressure use CSV. The dashboard stores wind speed in knots, electric field in kV/m, temperature in °C, humidity in % and pressure in hPa, so the CSV parser needs the correct units configured.

Extra options live in `collector_config.json`, created with defaults the first time the collector runs. Administrators can edit them in **Settings > Live Data Collector** (global options plus one block per active live endpoint (enabled locations set to Live with a Port); options saved for endpoints that are no longer active are kept but not shown; click **Reload** after changing endpoints above), or edit the file directly. Each block is headed with the equipment name (for example WindSonic or Boltek EFM-100) and only shows the options that apply to that type: WindSonic and NMEA wind outputs offer polling and scale (the unit and plain-ASCII text are part of the data); EFM-100 offers a single electric field scale factor (for example `-1` to invert polarity); CSV offers wind speed unit (only when the endpoint carries wind speed), delimiter, columns, scale and text encoding (ASCII by default, with Latin-1, Windows-1252 and UTF-8 in a drop-down for sensors that send symbols such as °). Connection mode and Parser are always shown; the Parser drop-down lists only the formats the installed equipment can send (WindSonic: WindSonic or NMEA; EFM-100: EFM-100; GMX300: CSV). Options hidden for the current type are not saved. Changes apply within a few seconds. Invalid values are rejected with a message instead of being saved. In the per-endpoint form, enter CSV columns as a comma-separated list in order (leave an entry blank to skip a column) and scale factors as `sensor=factor` pairs.

| Option | Default | Meaning |
|---|---|---|
| `apiBaseUrl` | blank (auto) | Dashboard address. Blank uses `http(s)://127.0.0.1:<port>`; the collector must run on the dashboard computer. |
| `verifyTls` | `true` | Verify the dashboard certificate when HTTPS is enabled. Required in installed deployments. |
| `postIntervalSeconds` | 2 | How often readings are sent. |
| `staleAfterSeconds` | 10 | Age after which a value is treated as lost. |
| `connectTimeoutSeconds` | 5 | TCP connect timeout. |
| `readTimeoutSeconds` | 30 | Reconnect if no data arrives for this long. |
| `reconnectDelaySeconds` | 5 | Wait before reconnecting. |
| `endpoints` | `{}` | Per-endpoint overrides, keyed by `"host:port"`. |

Per-endpoint options (all optional):

```json
"endpoints": {
  "192.168.20.15:4003": {
    "mode": "client",
    "parser": "csv",
    "csvFields": ["windDirection", "windSpeed", "temperature", "humidity", "pressure"],
    "csvDelimiter": ",",
    "windSpeedUnit": "m/s",
    "scale": {"pressure": 1.0},
    "encoding": "ascii",
    "pollIntervalSeconds": 1,
    "pollCommand": "?Q"
  }
}
```

`mode` is `client` (the collector connects to an NPort in TCP Server mode, the default) or `server` (the collector listens on the Port for an NPort in TCP Client mode, accepting only the configured Host / IP). Each line must end with a carriage return or line feed.

**Polled mode (WindSonic over the network):** a WindSonic set to Polled mode only replies when asked. Set **Poll every (seconds)** (`pollIntervalSeconds`, 0.5 to 3600) for that endpoint and the collector sends the **Poll command** (`pollCommand`, default `?Q`, where `Q` is the unit identifier; CR+LF is added) on connect and then at that interval, parsing each reply as normal. Leave the interval blank for units that stream continuously. Set the unit itself to Polled mode with Gill's configuration software first; the collector does not change device settings. Because it works over the existing TCP connection, it applies to both `client` and `server` modes.

If a location shows no data, check the launcher console for lines such as `cannot connect`, `no data received` or `dashboard rejected readings`.

### Preferences

All signed-in users, local and Active Directory, can open **Preferences** to set their dashboard theme, wind speed units, temperature units and alert thresholds. These are stored on the server for the signed-in identity and follow the user between computers and browsers. New server profiles start with defaults; old browser preferences are **not imported**. Default alert thresholds are restored with **Reset defaults**. Preferences are fetched when a page opens and refreshed in visible tabs every 30 seconds or when a tab becomes visible. Save failures are shown explicitly; do not assume a change was saved if an error appears.

Preferences and directory profiles are stored in `user_profiles.json` in the data folder (the installation folder for existing source-folder deployments). Layout assignments are stored in `dashboard_layout.json`. Directory identities use the AD objectGUID; local identities use their local usernames. Directory profiles appear after first sign-in and do not contain a separate application password. Back up these files alongside `users.json`; losing them resets preferences or layout assignments. Do not copy one user's browser storage to another user's machine.

Users can also change their password from **Preferences** by entering the current password and confirming a new password of at least 12 characters. After it changes, the application signs the account out on all sessions; sign in again with the new password.

If a user has lost their password, an administrator can enter a replacement in that user's row on **Users** and select **Save**. The reset invalidates that user's existing sessions. Administrators cannot reset their own password from the Users page; they must use **Preferences** while signed in, or ask another administrator to reset it.

The **Users** page includes shortcuts to Dashboard, History, Reports, Settings, and account management.

Keep station IDs stable when renaming a location or replacing equipment. Changing an ID creates a separate history identity.

## Network Outage Recovery

First determine whether the dashboard itself is unavailable or only a station has stopped reporting.

### Dashboard does not open

1. On the dashboard computer, open `http://127.0.0.1:8000`.
2. If it does not load, start the desktop icon once. If an error is still present, run `start_weather_app.bat` from Command Prompt to see the startup output.
3. Check that Python is installed with `python --version` and that the installation folder has not been moved or renamed since the desktop shortcut was created. If it has moved, recreate the shortcut from the new installation folder.
4. If the console reports that the port is already in use, check for another running dashboard instance before starting another. Do not terminate unrelated Python processes.

On a client PC, use the HTTPS server name and port described in [Enable secure VLAN access](#enable-secure-vlan-access). Check certificate trust and the scoped firewall rule if the browser cannot connect.

### Dashboard opens but a station is warning or offline

1. Note the station, last-updated time, and affected sensor states. Do not switch a Live station to Simulator if you need to preserve the distinction between synthetic and real readings.
2. Check the Windows computer's network link, the approved sensor VLAN path, and any switch or gateway involved. Follow site procedures before changing IP addresses, VLANs, or firewall rules.
3. Check the built-in collector, which the launcher runs and restarts automatically. Confirm the endpoint's Host/IP and TCP port in **Settings** match the NPort, and that the NPort is reachable from the dashboard computer.
4. Once connectivity is restored, the collector reconnects by itself; restart the launcher if it does not. Wait for a new timestamp and verify that the station returns to `ONLINE` and the affected sensors report `OK`.
5. Check **History** for readings after recovery. Missing samples during an outage are not automatically reconstructed; backfill is possible only if the collector or instrument has its own stored data and a separate approved backfill process.

The endpoint `http://127.0.0.1:8000/api/stations` displays the configured stations, last-reading age, sensor states, and current values as JSON. It is a useful local check when the dashboard page is unclear.

### Use the simulator as an application check

Select **Diagnostic simulator** for an enabled station in Settings and save. Within a few seconds, the launcher should start that station's simulator and collector workers. Check that the dashboard timestamp advances and synthetic readings appear. Each simulator run automatically ends after ten minutes and saves the station's source back to **Live sensor collector**. If no real collector is configured, the station will then show offline or waiting for live readings. Simulator readings go to a separate database and do not prove that a physical sensor or network connection is working.

To deliberately inject simulated sensor failures for testing, start the launcher with `WEATHER_SIMULATOR_SENSOR_FAILURES=1` set in its environment. Normal simulator mode provides readings without injected failures.

## Sensor Maintenance and Replacement

### Before maintenance

1. Notify users that the affected station may show warnings or missing measurements.
2. Record the station name, stable station ID, selected data source, installed equipment, and current sensor states.
3. Export a report or CSV for the required pre-maintenance period if site procedures require it.
4. Follow the instrument manufacturer's maintenance instructions and site safety requirements. Mast, rooftop, electrical, and lightning-exposure work must be performed by qualified personnel.

### After maintenance or replacement

1. Confirm power, cabling, network link, and instrument configuration using the manufacturer's and site's procedures.
2. If the replacement is a different supported device type, update **Installed equipment** for that location in **Settings**, then save. Supported device entries are WindSonic, Boltek EFM-100, and MaxiMet GMX300.
3. Update the endpoint and collector options for the replacement instrument (Host/IP, TCP port, parser and options in **Settings > Live Data Collector**) to match its documented interface, and set the NPort serial settings accordingly.
4. Keep the station's existing ID if it is the same physical station. Use a new ID only when establishing a genuinely separate location and after planning how it should appear in history and reports.
5. Confirm the location is enabled and set to **Live sensor collector** after its endpoint is configured. Save; the launcher applies the source change automatically.
6. Confirm the collector is sending a UTC timestamp and all expected measurement keys. The readings API is `POST /api/readings` and accepts JSON shaped like the example below. Replace `stationId` and `stationName` with the selected location's actual ID and display name from Settings; do not assume the example ID exists:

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

The supported sensor keys are `windSpeed`, `windDirection`, `electricField`, `temperature`, `humidity`, and `pressure`. The API returns `201` for a new reading and `200` for a duplicate timestamp. It returns `409` if Live readings are posted to a station configured for Simulator, and `400` for malformed or incomplete requests.

The built-in collector authenticates automatically using a random credential shared by the launcher with its child processes. Unauthenticated loopback requests are rejected. A custom collector must run locally and send the `X-Collector-Token` header matching `WEATHER_COLLECTOR_TOKEN` in the server environment. For manually started components, set the same strong random token in both environments. Never publish or log it; restarting the launcher rotates its credential. Administrator-session writes still require the session CSRF token.

7. Verify the timestamp advances, station health becomes `ONLINE`, and each replaced sensor reports `OK`. Check a new History sample and review Events for failure/recovery transitions.

If the replacement is not one of the currently supported equipment entries, do not select a different device just to make a widget appear. A collector mapping and possibly application changes are required first.

## Data Backup and Restore

### Automatic retention and backups (Settings > Data Retention and Backups)

- **Retention:** readings are kept at full detail for 30 days by default (configurable, minimum 7). Older readings are combined into one-minute averages (wind direction uses a circular mean) and the database file is compacted. Old gust peaks are therefore smoothed. Events are not thinned.
- **Nightly job:** after the configured hour (default 03:00, computer time) the app first backs up settings and data, then thins old readings. If the app was off at that time, the job runs the next time the app is running after that hour. **Apply retention now** runs the thinning on demand.
- **Backups** are saved in the data folder's `backups` subfolder unless a different folder is set (beside the app in existing source-folder deployments). To use another location, enter the full path to your chosen backup folder and ensure the application has permission to write there. Oldest backups are removed beyond the configured counts (3 data, 20 settings by default).
- **Data backups** (`data-*.sqlite3.gz`) are consistent compressed copies of the live readings, made while the app is running. To use one, stop the application, unzip it, and replace `history_live.sqlite3` (delete any `-wal` and `-shm` files beside it).
- **Settings backups** (`settings-*.json`) hold locations, sensor endpoints, collector options and the retention options. Use **Restore selected settings** to revert; the current settings are saved first as a `pre-restore` backup, so a restore can be undone. Restoring does not change saved readings. User accounts and profiles are not included; back up `users.json` and `user_profiles.json` separately using the manual procedure below.
- Thinning needs free disk space roughly equal to the database size while compacting.

### Manual file backup

For complete operational recovery, prefer the stopped-application `recovery.py` backup/restore commands in [RELEASE_GUIDE.md](RELEASE_GUIDE.md). These include local accounts, server profiles and layout assignments, locations, collector/maintenance/deployment settings and both SQLite databases. Archives are checksummed and versioned; restore refuses to overwrite an existing data folder. Protect them as sensitive account data. TLS private keys and external CA files are not included and require a separate protected backup.

Important local files include:

- `station_config.json`: station names, IDs, enabled state, data source, and installed devices.
- `history_live.sqlite3`: live readings and events.
- `history_simulator.sqlite3`: short-retention simulator readings and events.
- `maintenance_config.json`: retention and backup options.
- `app-version.json`: displayed application version.
- `users.json`: local accounts and password hashes; protect the backup.
- `user_profiles.json`: server preferences and directory profiles.
- `directory_auth.json`, if enabled: directory connection and group configuration. Preserve the referenced public CA certificate separately.

Automatic backups are described above. For a consistent manual file backup, start the application in visible mode if necessary, stop it with `Ctrl+C`, wait for shutdown, then copy the files above to approved backup storage. Include any matching SQLite `-wal` or `-shm` files if they remain. Do not copy or replace a database while the application is writing to it.

To restore manually, stop the application first and restore operational files into the configured data folder, not the protected program folder. Keep a separate copy of the pre-restore files. Review deployment certificate paths and runtime-account permissions before starting on another computer.

## Routine Checks

At the start of an operating period:

- Confirm the browser shows the expected Hebrides Range application version.
- Confirm the selected station and data source are correct.
- Confirm the last-update time is advancing and station health is as expected.
- Check active alerts and sensor events.

After maintenance or a network change:

- Confirm the collector is running and the station's readings are fresh.
- Confirm all expected sensor states are `OK`.
- Confirm a new sample appears in History and, where required, in a generated report.
- Record the maintenance time and any outage gap according to site procedures.