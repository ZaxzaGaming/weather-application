[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [string]$PythonPath,
    [Parameter(Mandatory = $true)]
    [string]$DataDirectory,
    [string]$TaskName = "Weather Operations Dashboard",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"

function Assert-Administrator {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "Run PowerShell as Administrator to configure boot-time startup."
    }
}

function Get-ResolvedMachinePython {
    param([string]$Path)

    if (-not [IO.Path]::IsPathRooted($Path) -or -not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Provide -PythonPath with the full path to a machine-wide Python executable."
    }
    $resolved = (Resolve-Path -LiteralPath $Path).Path
    if ($resolved -match '(?i)\\WindowsApps\\|\\Users\\') {
        throw "Use a machine-wide Python installation, not a Store alias or per-user installation."
    }
    $versionText = & $resolved -c "import sys; print('%d.%d' % sys.version_info[:2])"
    if ($LASTEXITCODE -ne 0 -or [version]$versionText.Trim() -lt [version]"3.10") {
        throw "Machine-wide Python 3.10 or newer is required."
    }
    return $resolved
}

function Get-Task {
    param([string]$Name)

    return Get-ScheduledTask -TaskName $Name -TaskPath "\" -ErrorAction SilentlyContinue
}

function Assert-OwnedTask {
    param([string]$Name, [string]$Runner, [string]$DataPath)

    $task = Get-Task $Name
    if (-not $task) {
        return $null
    }
    $actions = @($task.Actions)
    if ($actions.Count -ne 1 -or
        $task.Principal.UserId -notin @("NT AUTHORITY\LOCAL SERVICE", "S-1-5-19")) {
        throw "A task named '$Name' exists but is not this installation's LocalService task."
    }
    $arguments = [string]$actions[0].Arguments
    if ($actions[0].Execute -notmatch '(?i)\\powershell\.exe$' -or
        $arguments -notlike "*-File `"$Runner`"* -DataDirectory `"$DataPath`"*") {
        throw "A task named '$Name' exists but its action does not match this installation."
    }
    return $task
}

Assert-Administrator
$PythonPath = Get-ResolvedMachinePython $PythonPath
if (-not [IO.Path]::IsPathRooted($DataDirectory)) {
    throw "DataDirectory must be an absolute path."
}
$DataDirectory = [IO.Path]::GetFullPath($DataDirectory)
$runner = Join-Path $PSScriptRoot "run_windows_startup.ps1"
$deploymentCheck = Join-Path $PSScriptRoot "deployment_check.py"
if ($PythonPath.Contains('"') -or $runner.Contains('"') -or $DataDirectory.Contains('"')) {
    throw "Installation paths must not contain quotation marks."
}

. (Join-Path $PSScriptRoot "startup_security.ps1")
Assert-ProtectedStartupPath -Path $PSScriptRoot
Assert-ProtectedStartupPath -Path (Split-Path -Parent $PythonPath)
Assert-ProtectedDataPath -Path $DataDirectory

$task = Assert-OwnedTask $TaskName $runner $DataDirectory
if ($Remove) {
    if (-not $task) {
        Write-Output "No startup task named '$TaskName' exists."
        return
    }
    if ($PSCmdlet.ShouldProcess($TaskName, "Remove this installation's Windows startup task")) {
        Unregister-ScheduledTask -TaskName $TaskName -TaskPath "\" -Confirm:$false
        Write-Output "Removed the owned startup task. A running process is not stopped."
    }
    return
}

$previousWeatherDataDirectory = $env:WEATHER_DATA_DIR
$env:WEATHER_DATA_DIR = $DataDirectory
try {
    & $PythonPath $deploymentCheck --data-directory $DataDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Deployment settings and trusted HTTPS certificate validation failed."
    }
    $deployment = Get-Content -LiteralPath (Join-Path $DataDirectory "deployment.json") -Raw | ConvertFrom-Json
    if ($deployment.formatVersion -ne 1 -or
        -not ([IO.Path]::GetFullPath([string]$deployment.programDirectory).Equals(
            [IO.Path]::GetFullPath($PSScriptRoot), [StringComparison]::OrdinalIgnoreCase)) -or
        -not ([IO.Path]::GetFullPath([string]$deployment.pythonPath).Equals(
            $PythonPath, [StringComparison]::OrdinalIgnoreCase))) {
        throw "deployment.json does not match this program and Python installation."
    }
} finally {
    if ($null -eq $previousWeatherDataDirectory) {
        Remove-Item Env:\WEATHER_DATA_DIR -ErrorAction SilentlyContinue
    } else {
        $env:WEATHER_DATA_DIR = $previousWeatherDataDirectory
    }
}

if ($task) {
    throw "The owned startup task already exists; preserve it or remove it explicitly before reconfiguring."
}

$powershell = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
$action = New-ScheduledTaskAction -Execute $powershell -WorkingDirectory $PSScriptRoot `
    -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$runner`" -PythonPath `"$PythonPath`" -DataDirectory `"$DataDirectory`""
$trigger = New-ScheduledTaskTrigger -AtStartup
$account = New-ScheduledTaskPrincipal -UserId "NT AUTHORITY\LOCAL SERVICE" -LogonType ServiceAccount -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)

if ($PSCmdlet.ShouldProcess($TaskName, "Register Windows boot-time startup task as LocalService")) {
    Register-ScheduledTask -TaskName $TaskName -TaskPath "\" -Action $action -Trigger $trigger `
        -Principal $account -Settings $settings `
        -Description "Starts the HTTPS weather dashboard and collector as LocalService before sign-in." | Out-Null
    Write-Output "Installed startup task. It will run at the next boot; it has not been started now."
}
