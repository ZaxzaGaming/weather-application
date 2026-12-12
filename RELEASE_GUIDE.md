# Windows deployment and release guide

## Release status and scope

This release separates protected program files from operational data, starts
with no locations or accounts, requires verified HTTPS in installed mode, and
provides allowlisted packaging, Windows installation/startup, offline full
recovery and upgrade/rollback tools.

An isolated installation acceptance test runs on the development computer. It
does **not** certify a clean target Windows image, organisation certificate,
real Moxa instruments, domain controller, Windows boot or firewall policy.
Complete the target-machine checklist below before production handover.

Do not install from a copy of the development folder. Never distribute local
accounts, profiles, location settings, databases, logs, backups, TLS keys or
generated simulator feeds. Release archives contain only explicitly allowed
application files and a versioned checksum manifest. Obtain them through an
approved trusted channel: an embedded checksum manifest detects corruption but
is not a publisher signature.

## Deployment prerequisites

The EXE setup bundles its own checksum-verified **Python 3.13.17 x64** runtime
and optional LDAP dependencies. No preinstalled Python or installation-time
Internet access is needed for that route. It targets 64-bit Windows with
.NET Framework 4.8 (normally present on Windows 10/11); certify the chosen
Windows Server image separately. The manual PowerShell/ZIP route below still
requires a machine-wide Python installation.

- An approved Windows computer with machine-wide Python 3.10 or later.
  The current automated run uses Python 3.10; certify the selected target
  runtime on the target image. Store aliases and per-user installations are
  not suitable for unattended startup.
- Separate, non-nested absolute program and data directories on local storage.
  Select paths according to site policy; no fixed drive or installation name
  is required. Do not select an existing operational installation for testing.
- Organisation-issued server certificate chain and unencrypted server private
  key in PEM format, at separately protected paths. The runtime must read
  these files without an interactive password prompt. Never supply a CA
  private key.
- Certificate SAN entries for the client DNS name **and `localhost`**.
  A trusted issuing CA chain must be available to Python through the configured
  PEM CA file or its system trust configuration, and to all client browsers.
  The deployment check performs a real verified local TLS handshake for both
  names, rejecting mismatched keys, expired certificates and untrusted issuers.
- Approved inbound firewall access only from the required client subnet and
  outbound access to the configured instruments. Firewall rules are not opened
  automatically; never use Public-profile/Internet exposure as a shortcut.
- For optional AD authentication, install `requirements-ldaps.txt` using the
  selected machine-wide Python from an approved dependency source. No network
  dependency installation is performed silently by the deployment tools.

Keep application code writable only by trusted administrators. The data folder
contains password hashes, profile allocations and device configuration; give
ordinary browser users no direct write access. Protect certificates, backups and
any external backup folder to the same standard.

## Build, install, upgrade and remove

### EXE setup wizard (recommended for a fresh machine)

Run `WeatherApp-Setup-1.0.0.exe` and approve the Windows administrator/UAC
prompt. Choose separate program and data folders, select the organisation's
PEM certificate chain and unencrypted server key, optionally select its public
issuer CA chain, and enter the client DNS name. The certificate must also
cover `localhost`. Select a port/listener and optionally register automatic
startup or enable the AD dependency check.

The **Create a desktop shortcut** option is selected by default; clear it if
you do not want a shortcut. Click **Install**. The wizard shows validation and
installation output; use **Save log** to retain it. Certificate verification
cannot be bypassed.
Installation neither starts the server nor opens firewall ports. Follow the
commissioning instructions below after setup succeeds.

Python is installed in a protected, versioned sibling of the selected program
folder, named `<program folder>.runtime-3.13.17`. It is independent of other
Python installations and does not change PATH. It contains the Python licence
and bundled dependencies' licence metadata. Application uninstall retains this
runtime as well as operational data; remove it only through a deliberate
administrator action after verifying no retained installation uses it.

For an existing installation originally created by this EXE, stop it, choose
the same program/data folders and select **Upgrade**. This retains its recorded
TLS settings and bundled Python path. The wizard will not silently migrate an
installation using a different Python runtime; use the documented planned
migration/recovery workflow instead.

The build is **not Authenticode-signed**. An embedded checksum is not a
publisher signature, and Windows may show an unknown-publisher/SmartScreen
warning. Before wider production distribution, sign the EXE using the
organisation's approved code-signing process and distribute it through a
trusted channel. Do not instruct users to disable Windows security checks.

To reproduce the EXE from reviewed sources, using an existing build-machine
Python and Windows .NET Framework compiler:

```powershell
python .\build_windows_exe.py `
    --output '<release output directory>\WeatherApp-Setup-1.0.0.exe' `
    --cache '<build cache directory>'
```

The output must be outside the source tree. The builder downloads Python from
python.org and verifies its pinned published SHA-256; LDAP wheels are pinned
with hashes in `requirements-installer.txt`. It embeds only the allowlisted
application package, runtime, third-party notices and setup tools. No user/site
configuration or certificate/key files are embedded. A `.build.json` sidecar
records the EXE checksum, Python source/version and unsigned status.

Python 3.10 remains the source compatibility floor. Automated tests are run
on Python 3.10 and the bundled 3.13.17; intermediate versions are not separately
certified. The newer runtime required explicit SQLite connection closing to
avoid Windows file locks during recovery. Optional LDAP dependency imports
emit upstream pyasn1 deprecation warnings; these are not suppressed and real
AD commissioning is still required.

### PowerShell/ZIP setup

Build from the reviewed source folder:

```powershell
python .\release_tool.py build --output '<release output directory>\Weather.zip'
python .\release_tool.py verify --package '<release output directory>\Weather.zip'
```

Keep the archive and its reported hash in the release record. Extract to a
temporary deployment-tools folder, then run its installer from elevated
PowerShell. Substitute actual selected paths:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '<extracted tools>\install_weather_app.ps1' `
    -PackagePath '<release output directory>\Weather.zip' `
    -ProgramDirectory '<new protected program directory>' `
    -DataDirectory '<new operational data directory>' `
    -PythonPath '<machine-wide python.exe>' `
    -CertificateFile '<server certificate chain.pem>' `
    -PrivateKeyFile '<server private key.pem>' `
    -CaFile '<trusted public issuer chain.pem>' `
    -ServerName '<client DNS name>'
```

Omit `-CaFile` only when the issuing chain is already trusted by the selected
Python runtime and the deployment check succeeds. Use `-EnableLdaps` to check
the optional dependency is available; configure the actual directory connection
separately. Use `-EnableStartup` only after deciding to register boot startup.
The installed task runs as **LocalService**, not SYSTEM. The installer protects
the program tree and grants the runtime access to operational data. It does
not silently install dependencies or open firewall ports.

The default listener is `0.0.0.0:8000`; use `-HostAddress` and `-Port` to
choose an approved listener and port. The installer copies supplied
certificate/key/CA files into the data folder's protected `certificates`
subfolder. Their source files must be readable by the elevated installer;
installed copies are readable by LocalService, SYSTEM and Administrators.
Keep a separate protected backup of this certificate material.

Boot startup is registration-only: `-EnableStartup` does not start the task
immediately. Start it explicitly after commissioning or verify it at the next
boot. Scheduler crash recovery allows three retries, one minute apart.
Installed output is written to the data folder's `logs\startup.log`, rotated
at approximately 5 MiB with five retained rotated files (`.1` through `.5`).
Upgrades preserve the registered task's enabled/disabled state unless
`-EnableStartup` explicitly re-enables it; keep it disabled until maintenance
and validation have completed.

### Upgrade

Stop and disable any automatic startup/retry while performing maintenance.
Run the new archive's installer with the **same program and data directories**
and selected Python, but omit certificate/key/name arguments to retain the
existing deployment configuration. Supply TLS arguments only when intentionally
changing that configuration.

The tooling checks the stopped-app lock, validates the package and supported
data format, makes a complete pre-upgrade data backup and retains the previous
program directory as a rollback sibling. Keep the printed backup/rollback paths
in the maintenance record. Existing users, locations, preferences and readings
are not replaced with defaults. No automatic migration to an unknown data
format is attempted.

To switch back to a retained previous release while stopped:

```powershell
& '<machine-wide python.exe>' '<program directory>\release_tool.py' rollback `
    --program-directory '<program directory>' `
    --rollback-directory '<retained previous program directory>' `
    --data-directory '<data directory>'
```

Program rollback does not erase new readings or revert account changes. If a
future release changes the data format, use a matching supported program/data
backup pair instead of forcing an incompatible downgrade.

### Adopt recovered data

Restore the full recovery archive into a new empty data directory first. Then
use the installer with `-AdoptRestoredData`, the restored data path, a separate
program path and the target computer's explicit TLS inputs. This reapplies the
runtime permissions and deployment paths without replacing the recovered users,
locations, profiles or history. Normal fresh install refuses an existing data
set rather than silently adopting it.

### Uninstall

Stop the app and run elevated:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File '<program directory>\uninstall_weather_app.ps1' `
    -ProgramDirectory '<program directory>' -DataDirectory '<data directory>'
```

Only the matching managed startup task and manifest-managed program files are
removed. Operational data, external certificates and backups are retained.
Unrecognized program files are not recursively erased. Removal of retained
data is a separate deliberate site-administration operation.

## Installed runtime and first commissioning

The installed launcher receives `WEATHER_DATA_DIR` and reads `deployment.json`
there. Version 1 records the program directory, Python executable, listener,
client server name and HTTPS certificate/key/CA paths. It is not a secret store
for passwords or collector credentials.

`data-format.json` records operational format version 1. Unknown or newer
versions fail closed; this release has no destructive automatic schema
migration. Existing source-folder installations are not silently moved or
converted.

Installed mode:

- Requires HTTPS even when bound only to loopback.
- Creates databases/settings in the data directory, never in the code tree.
- Starts with an empty location list and no simulator workers.
- Shares a newly generated in-memory collector token with its child processes.
  It does not write that token into deployment files, logs or browser code.
- Verifies the collector's HTTPS certificate; leave its API address blank.
- Uses the data-directory launcher lock to exclude offline deployment/recovery.

To validate configuration after installation or certificate renewal, run from
the program directory with the selected Python executable:

```powershell
& '<machine-wide python.exe>' .\deployment_check.py --data-directory '<data directory>'
```

After commissioning, double-click **Weather Operations Dashboard** on the
current user's desktop. The shortcut uses the bundled Python runtime, sets the
installed data directory, starts the launcher and opens the dashboard in the
browser. Keep the launched console window open while the app is running; close
it or press Ctrl+C there to stop the app gracefully. The shortcut does not
enable automatic Windows startup.

For an attended diagnostic launch without the shortcut, set the data folder in
that PowerShell process before starting the installed launcher:

```powershell
$env:WEATHER_DATA_DIR = '<data directory>'
& '<machine-wide python.exe>' .\launcher.py
```

Do not use the development batch file or desktop launcher without the installed
data-directory configuration.

1. Open `https://localhost:<configured port>` on the server computer.
2. Create the local recovery administrator. Setup uses a local-only challenge;
   network clients cannot claim the first administrator.
3. Add the site's locations and installed equipment in **Settings**. Configure
   endpoints and protocols before enabling production collection. Newly added
   locations default to Live; diagnostics are opt-in.
4. Create local users or configure optional verified LDAPS. Keep and test the
   local recovery account. Run `configure_ldaps.py` with `WEATHER_DATA_DIR` set,
   or supply `--output` pointing to the data folder's `directory_auth.json`.
5. After each AD user's first successful sign-in, assign that viewer's locations
   in **Users**. New AD viewers have no locations until assigned.
6. Test the intended accounts, location restrictions, preferences, incoming
   timestamps, History, Reports and exports before operator handover.

## Complete offline recovery

Stop the launcher gracefully and wait for its workers to exit. Recovery and
upgrade tools refuse a locked/running installation. A stopped scheduled task
must remain stopped throughout maintenance; do not let an automatic retry race
an administrative operation.

For an installed background launcher, use the data-folder status file to
request its exact process to stop, then wait for `runtime-status.json` to
disappear:

```powershell
$data = '<data directory>'
$status = Get-Content -LiteralPath (Join-Path $data 'runtime-status.json') -Raw | ConvertFrom-Json
[IO.File]::WriteAllText((Join-Path $data '.stop-request'), [string]$status.launcherPid)
```

Do not terminate processes by executable name or edit databases while a
collector is running. A stale PID file is not proof of a running process;
the maintenance commands verify the shared lock.

From the program directory:

```powershell
& '<machine-wide python.exe>' .\recovery.py backup `
    --data-directory '<stopped data directory>' `
    --output '<protected backup directory>\full-recovery.zip'
```

The output must be new and outside the operational data folder. Included files:

- Local accounts and password hashes (`users.json`).
- Personal preferences and directory identities (`user_profiles.json`).
- Dashboard layouts and user assignments (`dashboard_layout.json`).
- Location, collector, maintenance and optional AD configuration.
- Deployment configuration and data-format version.
- Both SQLite databases, using SQLite-consistent snapshots.

Generated simulator XML, sessions, collector tokens, logs and previous backup
archives are not required to recover operation and are not included. **External
TLS private keys and CA files are not included**: maintain a separate protected
backup and the appropriate renewal/reissue procedure. Recovery ZIP files are
not encrypted by the app; use approved encrypted storage and access controls.

Restore into a new empty data directory:

```powershell
& '<machine-wide python.exe>' .\recovery.py restore `
    --data-directory '<new empty data directory>' `
    --archive '<protected backup directory>\full-recovery.zip'
```

Restore verifies versions, allowed filenames, checksums, JSON and database
integrity before publishing files. It refuses to overwrite an existing data
folder. Keep the original data directory unchanged for rollback. The recovery
format has a 32 GiB expanded-size safety limit; plan a separately approved
database recovery procedure if the operational set exceeds that limit.

Before starting on another machine, review `deployment.json` paths and names,
install the required trust chain, provision the separately backed-up server
key, review AD CA paths, and apply the installed runtime account's ACLs to the
restored data. Do not start using paths copied from the old host unchanged.
Re-run deployment validation and commissioning checks.

## Target-machine acceptance checklist

Run this on the actual clean Windows image, recording the release manifest,
Python version, selected directories, certificate expiry and commissioning
results. The installer must not carry over any development data.

- [ ] Inspect archive contents and verify the checksum manifest.
- [ ] Install into new protected program/data folders with no existing users,
      locations, readings, simulator feeds, profiles or site endpoints.
- [ ] Confirm missing/untrusted/expired certificates and an incorrect DNS name
      prevent installed startup. Confirm plain HTTP cannot expose the app.
- [ ] Confirm server and client HTTPS trust without bypassing browser warnings.
- [ ] Create the first local administrator on the server; verify setup is
      rejected remotely and cannot be repeated.
- [ ] Configure actual instruments and verify units, UTC timestamps, sensor
      health, alerts, reports, exports, outage detection and reconnection.
- [ ] Verify viewer location restrictions on every reading/report/event API;
      verify changes to app disablement and allocations take effect.
- [ ] Test optional LDAPS using the real controller and dedicated groups,
      including wrong passwords, unauthorized users, nested membership,
      directory outage and local recovery sign-in.
- [ ] Enable startup only after commissioning; reboot before Windows sign-in.
      Verify the runtime identity, permissions, approved firewall profile,
      data-folder logs and advancing readings.
- [ ] In an approved test window, exercise crash recovery and confirm no
      duplicate launcher, orphaned collector or uncontrolled restart loop.
- [ ] Exercise log rotation and verify logs contain no passwords or tokens.
- [ ] Back up, restore onto a separate location/machine, and verify users,
      preferences, AD allocations, settings and live history.
- [ ] Upgrade a test installation, verify settings/data survive, then exercise
      rollback. Reject corrupted packages and newer unsupported data formats.
- [ ] Uninstall a test installation; verify task/program removal does not
      delete operational data, external certificates or recovery archives.

Do not mark unexecuted checks as passed. Real boot, AD, hardware and
organisation-certificate commissioning remain deployment acceptance work even
when the automated suite passes.
