[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [string]$PackagePath,
    [Parameter(Mandatory = $true)]
    [string]$ProgramDirectory,
    [Parameter(Mandatory = $true)]
    [string]$DataDirectory,
    [Parameter(Mandatory = $true)]
    [string]$PythonPath,
    [string]$CertificateFile,
    [string]$PrivateKeyFile,
    [string]$CaFile,
    [string]$HostAddress = "0.0.0.0",
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [string]$ServerName,
    [switch]$EnableStartup,
    [switch]$EnableLdaps,
    [switch]$CreateDesktopShortcut,
    [switch]$AdoptRestoredData
)

$ErrorActionPreference = "Stop"

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run this installer from an elevated PowerShell session."
    }
}

function Assert-MachinePython {
    param([string]$Path)

    if (-not [IO.Path]::IsPathRooted($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "PythonPath must name an absolute path to a machine-wide Python executable."
    }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if ($resolved -match '(?i)\\WindowsApps\\|\\Users\\') {
        throw "Use machine-wide Python; Store aliases and per-user installations are not supported."
    }
    $versionText = & $resolved -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ($LASTEXITCODE -ne 0) {
        throw "PythonPath could not run."
    }
    $version = [version]$versionText.Trim()
    if ($version -lt [version]"3.10") {
        throw "Python 3.10 or newer is required; found $version."
    }
    return $resolved
}

function Assert-AdministratorProtectedDirectory {
    param([string]$Path)

    $fullPath = [IO.Path]::GetFullPath($Path)
    $item = Get-Item -LiteralPath $fullPath -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Installation directories must not be reparse points: $fullPath"
    }
    if (-not $item) {
        New-Item -ItemType Directory -Path $fullPath -Force | Out-Null
    }
    return $fullPath
}

function Assert-SeparateFromReleaseSource {
    param([string]$Path, [string]$SourceRoot)

    $target = [IO.Path]::GetFullPath($Path).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $source = [IO.Path]::GetFullPath($SourceRoot).TrimEnd([IO.Path]::DirectorySeparatorChar)
    $separator = [IO.Path]::DirectorySeparatorChar
    if ($target.Equals($source, [StringComparison]::OrdinalIgnoreCase) -or
        $target.StartsWith($source + $separator, [StringComparison]::OrdinalIgnoreCase) -or
        $source.StartsWith($target + $separator, [StringComparison]::OrdinalIgnoreCase)) {
        throw "ProgramDirectory and DataDirectory must not overlap the release source tree; source ACLs and contents are never changed."
    }
}

function Set-DirectoryAcl {
    param(
        [string]$Path,
        [ValidateSet("Program", "Data", "Certificates")]
        [string]$Kind
    )

    $system = New-Object Security.Principal.SecurityIdentifier("S-1-5-18")
    $administrators = New-Object Security.Principal.SecurityIdentifier("S-1-5-32-544")
    $localService = New-Object Security.Principal.SecurityIdentifier("S-1-5-19")
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner($administrators)
    $inherit = [Security.AccessControl.InheritanceFlags]::ContainerInherit -bor `
        [Security.AccessControl.InheritanceFlags]::ObjectInherit
    $propagation = [Security.AccessControl.PropagationFlags]::None
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule -ArgumentList @(
        $system, [Security.AccessControl.FileSystemRights]::FullControl, $inherit, $propagation, "Allow")))
    $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule -ArgumentList @(
        $administrators, [Security.AccessControl.FileSystemRights]::FullControl, $inherit, $propagation, "Allow")))
    if ($Kind -eq "Program") {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule -ArgumentList @(
            $localService, [Security.AccessControl.FileSystemRights]::ReadAndExecute, $inherit, $propagation, "Allow")))
    } elseif ($Kind -eq "Data") {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule -ArgumentList @(
            $localService, [Security.AccessControl.FileSystemRights]::Modify, $inherit, $propagation, "Allow")))
    } else {
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule -ArgumentList @(
            $localService, [Security.AccessControl.FileSystemRights]::ReadAndExecute, $inherit, $propagation, "Allow")))
    }
    Set-Acl -LiteralPath $Path -AclObject $acl
    & icacls.exe $Path /setowner "*S-1-5-32-544" /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not set the protected $Kind directory owner on '$Path'."
    }
    & icacls.exe $Path /inheritance:r /grant:r `
        "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" `
        $(if ($Kind -eq "Data") { "*S-1-5-19:(OI)(CI)M" } else { "*S-1-5-19:(OI)(CI)RX" }) `
        /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not apply protected $Kind directory ACLs to '$Path'."
    }
}

function Get-OwnedTaskName {
    param([string]$Path)

    $normalized = [IO.Path]::GetFullPath($Path).ToLowerInvariant()
    $bytes = [Text.Encoding]::UTF8.GetBytes($normalized)
    $hash = [Security.Cryptography.SHA256]::Create()
    try {
        $suffix = ([BitConverter]::ToString($hash.ComputeHash($bytes))).Replace("-", "").Substring(0, 12)
    } finally {
        $hash.Dispose()
    }
    return "Weather Operations Dashboard - $suffix"
}

function Assert-OrganizationTlsInputs {
    param([string]$Certificate, [string]$PrivateKey, [string]$Ca, [string]$Name, [string]$Address)

    if (-not $Certificate -or -not $PrivateKey -or -not $Name) {
        throw "Fresh installs and restored-data adoption require an organisation certificate, private key, and -ServerName."
    }
    if ($Address -notin @("0.0.0.0", "127.0.0.1", "localhost")) {
        throw "HostAddress must be 0.0.0.0, 127.0.0.1, or localhost."
    }
    foreach ($certificatePath in @($Certificate, $PrivateKey) + @($Ca | Where-Object { $_ })) {
        if (-not [IO.Path]::IsPathRooted($certificatePath) -or
            -not (Test-Path -LiteralPath $certificatePath -PathType Leaf)) {
            throw "TLS certificate and key inputs must be existing absolute file paths."
        }
    }
    if ($Name -notmatch '^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?$') {
        throw "ServerName must be a DNS name."
    }
}

function Write-DeploymentFile {
    param([string]$Path, [object]$Deployment)

    $temporary = $Path + ".installing"
    if (Test-Path -LiteralPath $temporary) {
        throw "Refusing to overwrite an existing deployment staging file: $temporary"
    }
    $content = $Deployment | ConvertTo-Json -Depth 6
    [IO.File]::WriteAllText($temporary, $content + [Environment]::NewLine, (New-Object Text.UTF8Encoding($false)))
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        $previous = $Path + ".previous-" + [Guid]::NewGuid().ToString("N") + ".json"
        [IO.File]::Replace($temporary, $Path, $previous)
    } else {
        [IO.File]::Move($temporary, $Path)
    }
}

function Copy-OrganizationCertificate {
    param([string]$Source, [string]$Destination)

    if (Test-Path -LiteralPath $Destination -PathType Leaf) {
        $sourceHash = (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash
        $destinationHash = (Get-FileHash -LiteralPath $Destination -Algorithm SHA256).Hash
        if ($sourceHash -ne $destinationHash) {
            throw "Refusing to overwrite an existing certificate or key file: $Destination"
        }
        return $null
    }
    Copy-Item -LiteralPath $Source -Destination $Destination
    return $Destination
}

function Test-OwnedStartupTask {
    param([string]$TaskName, [string]$ProgramPath, [string]$DataPath)

    $task = Get-ScheduledTask -TaskName $TaskName -TaskPath "\" -ErrorAction SilentlyContinue
    if (-not $task) {
        return $false
    }
    $runner = Join-Path $ProgramPath "run_windows_startup.ps1"
    $actions = @($task.Actions)
    if ($actions.Count -ne 1 -or $task.Principal.UserId -notin @("NT AUTHORITY\LOCAL SERVICE", "S-1-5-19")) {
        throw "A task named '$TaskName' exists but is not this installation's LocalService startup task."
    }
    $arguments = [string]$actions[0].Arguments
    if ($actions[0].Execute -notmatch '(?i)\\powershell\.exe$' -or
        $arguments -notlike "*-File `"$runner`"* -DataDirectory `"$DataPath`"*") {
        throw "A task named '$TaskName' exists but its action does not match this installation."
    }
    return $task
}

function Invoke-PythonTool {
    param([string]$Python, [string]$Tool, [string[]]$Arguments)

    & $Python $Tool @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed: $Python $Tool $($Arguments -join ' ')"
    }
}

function New-InstalledDesktopShortcut {
    param([string]$ProgramPath, [string]$Python, [string]$DataPath)

    $launcher = Join-Path $ProgramPath "launch_installed_app.vbs"
    if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
        throw "The installed desktop shortcut launcher is missing: $launcher"
    }
    if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
        throw "The configured Python runtime for the desktop shortcut is missing: $Python"
    }
    $desktop = [Environment]::GetFolderPath("Desktop")
    if (-not $desktop -or -not (Test-Path -LiteralPath $desktop -PathType Container)) {
        throw "The current user's desktop folder is unavailable."
    }
    $shortcutPath = Join-Path $desktop "Weather Operations Dashboard.lnk"
    $windowsScriptHost = Join-Path $env:SystemRoot "System32\wscript.exe"
    $shell = New-Object -ComObject WScript.Shell
    try {
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = $windowsScriptHost
        $shortcut.Arguments = '"' + $launcher + '" "' + $Python + '" "' + $DataPath + '"'
        $shortcut.WorkingDirectory = $ProgramPath
        $icon = Join-Path $ProgramPath "weather-app.ico"
        if (Test-Path -LiteralPath $icon -PathType Leaf) {
            $shortcut.IconLocation = "$icon,0"
        }
        $shortcut.Description = "Weather Operations Dashboard"
        $shortcut.Save()
    } finally {
        if ($shortcut) {
            [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shortcut)
        }
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($shell)
    }
    Write-Output "Created desktop shortcut: $shortcutPath"
}

Assert-Administrator
$previousWeatherDataDirectory = $env:WEATHER_DATA_DIR
$python = Assert-MachinePython $PythonPath
$package = (Resolve-Path -LiteralPath $PackagePath -ErrorAction Stop).Path
$program = [IO.Path]::GetFullPath($ProgramDirectory)
$data = [IO.Path]::GetFullPath($DataDirectory)
Assert-SeparateFromReleaseSource $program $PSScriptRoot
Assert-SeparateFromReleaseSource $data $PSScriptRoot
$tool = Join-Path $PSScriptRoot "release_tool.py"
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
    throw "release_tool.py must be beside the installer."
}
Invoke-PythonTool $python $tool @("validate-install", "--program-directory", $program, "--data-directory", $data, "--python-path", $python)
Invoke-PythonTool $python $tool @("verify", "--package", $package)

$programWasManaged = $false
if (Test-Path -LiteralPath $program -PathType Container) {
    $marker = Join-Path $program ".weather-release.json"
    if (Test-Path -LiteralPath $marker -PathType Leaf) {
        $programWasManaged = $true
    } elseif (@(Get-ChildItem -LiteralPath $program -Force).Count -gt 0) {
        throw "ProgramDirectory is non-empty and is not a managed Weather installation."
    }
}
$deploymentPath = Join-Path $data "deployment.json"
$hasDeployment = Test-Path -LiteralPath $deploymentPath -PathType Leaf
$isAdoptingRestoredData = $false
$writeDeployment = $false
if ($hasDeployment) {
    try {
        $deployment = Get-Content -LiteralPath $deploymentPath -Raw | ConvertFrom-Json
    } catch {
        throw "DataDirectory contains an invalid deployment.json."
    }
    if ($deployment.formatVersion -ne 1) {
        throw "DataDirectory has an unsupported deployment format."
    }
    $storedProgram = [IO.Path]::GetFullPath([string]$deployment.programDirectory)
    if (-not $storedProgram.Equals($program, [StringComparison]::OrdinalIgnoreCase)) {
        if (-not $AdoptRestoredData -or $programWasManaged) {
            throw "DataDirectory belongs to another ProgramDirectory; use -AdoptRestoredData only for a restored backup and a fresh ProgramDirectory."
        }
        $formatPath = Join-Path $data "data-format.json"
        if (-not (Test-Path -LiteralPath $formatPath -PathType Leaf)) {
            throw "Restored data has no data-format.json; refusing adoption."
        }
        $dataFormat = Get-Content -LiteralPath $formatPath -Raw | ConvertFrom-Json
        if ($dataFormat.format -ne "weather-app-data" -or $dataFormat.version -ne 1) {
            throw "Restored data format is unknown or newer than this installer supports."
        }
        Assert-OrganizationTlsInputs $CertificateFile $PrivateKeyFile $CaFile $ServerName $HostAddress
        $isAdoptingRestoredData = $true
        $writeDeployment = $true
        $deployment.programDirectory = $program
        $deployment.pythonPath = $python
        $deployment.host = $HostAddress
        $deployment.port = $Port
        $deployment.serverName = $ServerName
        $deployment.certificateFile = Join-Path $data "certificates\server-certificate.pem"
        $deployment.privateKeyFile = Join-Path $data "certificates\server-private-key.pem"
        $deployment.caFile = if ($CaFile) { Join-Path $data "certificates\issuer-ca.pem" } else { $null }
    } else {
        if ($AdoptRestoredData) {
            throw "-AdoptRestoredData is only for restored data whose recorded ProgramDirectory differs."
        }
        if (-not (Test-Path -LiteralPath ([string]$deployment.certificateFile) -PathType Leaf) -or
            -not (Test-Path -LiteralPath ([string]$deployment.privateKeyFile) -PathType Leaf)) {
            throw "The existing deployment certificate or private key is missing."
        }
        if ($CertificateFile -or $PrivateKeyFile -or $CaFile -or $ServerName) {
            throw "TLS settings are immutable during upgrade. Configure a separate installation to change certificates or names."
        }
        if (-not ([string]$deployment.pythonPath).Equals($python, [StringComparison]::OrdinalIgnoreCase)) {
            throw "Upgrades must use the recorded machine-wide PythonPath; change Python only through a separately planned migration."
        }
    }
} else {
    if ($AdoptRestoredData) {
        throw "-AdoptRestoredData requires a recovery backup already restored into DataDirectory."
    }
    if ($programWasManaged) {
        throw "Existing ProgramDirectory has no matching deployment.json; refusing an unsafe upgrade."
    }
    if ((Test-Path -LiteralPath $data -PathType Container) -and
        @(Get-ChildItem -LiteralPath $data -Force).Count -gt 0) {
        throw "A fresh DataDirectory must be empty; existing data is never overwritten."
    }
    Assert-OrganizationTlsInputs $CertificateFile $PrivateKeyFile $CaFile $ServerName $HostAddress
    $writeDeployment = $true
    $deployment = [pscustomobject]@{
        formatVersion = 1
        programDirectory = $program
        pythonPath = $python
        host = $HostAddress
        port = $Port
        serverName = $ServerName
        certificateFile = Join-Path $data "certificates\server-certificate.pem"
        privateKeyFile = Join-Path $data "certificates\server-private-key.pem"
        caFile = if ($CaFile) { Join-Path $data "certificates\issuer-ca.pem" } else { $null }
    }
}

$ldapsConfigured = $EnableLdaps -or (Test-Path -LiteralPath (Join-Path $data "directory_auth.json") -PathType Leaf)
if ($ldapsConfigured) {
    & $python -c "import ldap3"
    if ($LASTEXITCODE -ne 0) {
        throw "LDAPS is configured but ldap3 is not installed. Install the approved dependency from requirements-ldaps.txt using your organisation's package source; this installer never downloads packages."
    }
}

$taskName = Get-OwnedTaskName $program
$taskAlreadyOwned = Test-OwnedStartupTask $taskName $program $data
if ($isAdoptingRestoredData -and $taskAlreadyOwned) {
    throw "A startup task already exists for the target ProgramDirectory; review/remove it explicitly before adopting restored data."
}
if ($taskAlreadyOwned -and [string]$taskAlreadyOwned.State -eq "Running") {
    throw "The owned startup task is running; stop the app normally and retry the upgrade."
}
$taskWasEnabled = $taskAlreadyOwned -and [string]$taskAlreadyOwned.State -ne "Disabled"
$enableTask = $EnableStartup -or $taskWasEnabled

if ($programWasManaged) {
    Invoke-PythonTool $python $tool @("check-stopped", "--program-directory", $program, "--data-directory", $data)
    $recovery = Join-Path $program "recovery.py"
    if (-not (Test-Path -LiteralPath $recovery -PathType Leaf)) {
        throw "The existing release cannot make the required pre-upgrade data backup."
    }
} elseif ($isAdoptingRestoredData) {
    Invoke-PythonTool $python $tool @("check-data-stopped", "--data-directory", $data)
}

if ($PSCmdlet.ShouldProcess($program, "Install Weather Operations Dashboard release files")) {
    $null = Assert-AdministratorProtectedDirectory $program
    $null = Assert-AdministratorProtectedDirectory $data
    Set-DirectoryAcl $program "Program"
    Set-DirectoryAcl $data "Data"
    . (Join-Path $PSScriptRoot "startup_security.ps1")
    Assert-ProtectedStartupPath -Path $program
    Assert-ProtectedDataPath -Path $data

    if ($programWasManaged -or $isAdoptingRestoredData) {
        $backupRoot = Join-Path (Split-Path -Parent $data) ((Split-Path -Leaf $data) + ".preupgrade-backups")
        New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
        Set-DirectoryAcl $backupRoot "Data"
        $backupName = "preupgrade-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff") + "-" +
            [Guid]::NewGuid().ToString("N").Substring(0, 8) + ".zip"
        $backupPath = Join-Path $backupRoot $backupName
        if ($programWasManaged) {
            $backupTool = Join-Path $program "recovery.py"
        } else {
            $backupTool = Join-Path $PSScriptRoot "recovery.py"
        }
        Invoke-PythonTool $python $backupTool @("backup", "--data-directory", $data, "--output", $backupPath)
    }

    $previousDeploymentJson = $null
    if ($isAdoptingRestoredData) {
        $previousDeploymentJson = Get-Content -LiteralPath $deploymentPath -Raw
    }
    $copiedCertificates = @()
    if (-not $hasDeployment -or $isAdoptingRestoredData) {
        $certificateDirectory = Join-Path $data "certificates"
        New-Item -ItemType Directory -Path $certificateDirectory -Force | Out-Null
        Set-DirectoryAcl $certificateDirectory "Certificates"
        $copiedCertificate = Copy-OrganizationCertificate $CertificateFile $deployment.certificateFile
        if ($copiedCertificate) { $copiedCertificates += $copiedCertificate }
        $copiedCertificate = Copy-OrganizationCertificate $PrivateKeyFile $deployment.privateKeyFile
        if ($copiedCertificate) { $copiedCertificates += $copiedCertificate }
        if ($CaFile) {
            $copiedCertificate = Copy-OrganizationCertificate $CaFile $deployment.caFile
            if ($copiedCertificate) { $copiedCertificates += $copiedCertificate }
        }
    }

    if ($writeDeployment) {
        Write-DeploymentFile $deploymentPath $deployment
    }
    if (-not $hasDeployment -or $isAdoptingRestoredData) {
        $env:WEATHER_DATA_DIR = $data
        Push-Location $PSScriptRoot
        try {
            & $python -c "from app_paths import initialize_data_directory; initialize_data_directory()"
            if ($LASTEXITCODE -ne 0) {
                throw "Could not initialize the new data directory."
            }
            Invoke-PythonTool $python (Join-Path $PSScriptRoot "deployment_check.py") @("--data-directory", $data)
        } catch {
            if ($isAdoptingRestoredData -and $previousDeploymentJson) {
                $originalDeployment = $previousDeploymentJson | ConvertFrom-Json
                Write-DeploymentFile $deploymentPath $originalDeployment
                foreach ($path in $copiedCertificates) {
                    if (Test-Path -LiteralPath $path -PathType Leaf) {
                        Remove-Item -LiteralPath $path -Force
                    }
                }
            } elseif (-not $hasDeployment) {
                foreach ($path in @(
                    $deploymentPath,
                    (Join-Path $data "data-format.json")
                ) + $copiedCertificates) {
                    if (Test-Path -LiteralPath $path -PathType Leaf) {
                        Remove-Item -LiteralPath $path -Force
                    }
                }
                $certificateDirectory = Join-Path $data "certificates"
                if (Test-Path -LiteralPath $certificateDirectory -PathType Container) {
                    Remove-Item -LiteralPath $certificateDirectory -Force -ErrorAction SilentlyContinue
                }
            }
            throw
        } finally {
            if ($null -eq $previousWeatherDataDirectory) {
                Remove-Item Env:\WEATHER_DATA_DIR -ErrorAction SilentlyContinue
            } else {
                $env:WEATHER_DATA_DIR = $previousWeatherDataDirectory
            }
        }
    } else {
        $env:WEATHER_DATA_DIR = $data
        try {
            Invoke-PythonTool $python (Join-Path $PSScriptRoot "deployment_check.py") @("--data-directory", $data)
        } finally {
            if ($null -eq $previousWeatherDataDirectory) {
                Remove-Item Env:\WEATHER_DATA_DIR -ErrorAction SilentlyContinue
            } else {
                $env:WEATHER_DATA_DIR = $previousWeatherDataDirectory
            }
        }
    }

    Invoke-PythonTool $python $tool @(
        "install-program", "--package", $package, "--program-directory", $program, "--data-directory", $data)
    Set-DirectoryAcl $program "Program"
    if ($CreateDesktopShortcut) {
        New-InstalledDesktopShortcut $program $python $data
    }
    if ($EnableStartup -and $taskAlreadyOwned -and [string]$taskAlreadyOwned.State -eq "Disabled") {
        Enable-ScheduledTask -TaskName $taskName -TaskPath "\" | Out-Null
        $taskWasEnabled = $true
        $enableTask = $true
    } elseif ($EnableStartup -and -not $taskAlreadyOwned) {
        $configure = Join-Path $program "configure_windows_startup.ps1"
        $powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
        & $powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $configure `
            -PythonPath $python -DataDirectory $data -TaskName $taskName
        if ($LASTEXITCODE -ne 0) {
            throw "Could not enable the requested startup task."
        }
    }
    Write-Output "Installation complete. Program files: $program"
    Write-Output "Persistent data and certificates: $data"
    if (-not $enableTask) {
        Write-Output "Startup is disabled. Rerun with -EnableStartup only when boot-time startup is desired."
    } elseif ($taskWasEnabled) {
        Write-Output "The existing LocalService startup task remains enabled."
    } elseif ($taskAlreadyOwned) {
        Write-Output "The existing LocalService startup task remains disabled."
    } else {
        Write-Output "Startup is enabled as NT AUTHORITY\LOCAL SERVICE."
    }
}
