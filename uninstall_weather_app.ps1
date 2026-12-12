[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory = $true)]
    [string]$ProgramDirectory,
    [Parameter(Mandatory = $true)]
    [string]$DataDirectory
)

$ErrorActionPreference = "Stop"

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

function Assert-OwnedStartupTask {
    param([string]$TaskName, [string]$ProgramPath, [string]$DataPath)

    $task = Get-ScheduledTask -TaskName $TaskName -TaskPath "\" -ErrorAction SilentlyContinue
    if (-not $task) {
        return $null
    }
    $runner = Join-Path $ProgramPath "run_windows_startup.ps1"
    $actions = @($task.Actions)
    if ($actions.Count -ne 1 -or $task.Principal.UserId -notin @("NT AUTHORITY\LOCAL SERVICE", "S-1-5-19")) {
        throw "Task '$TaskName' does not match the LocalService task owned by this installation."
    }
    $arguments = [string]$actions[0].Arguments
    if ($actions[0].Execute -notmatch '(?i)\\powershell\.exe$' -or
        $arguments -notlike "*-File `"$runner`"* -DataDirectory `"$DataPath`"*") {
        throw "Task '$TaskName' action does not match this installation; it was not removed."
    }
    return $task
}

if (-not [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "Run uninstall from an elevated PowerShell session."
}

$program = [IO.Path]::GetFullPath($ProgramDirectory)
$data = [IO.Path]::GetFullPath($DataDirectory)
$markerPath = Join-Path $program ".weather-release.json"
$deploymentPath = Join-Path $data "deployment.json"
if (-not (Test-Path -LiteralPath $markerPath -PathType Leaf)) {
    throw "ProgramDirectory is not a managed Weather installation."
}
if (-not (Test-Path -LiteralPath $deploymentPath -PathType Leaf)) {
    throw "DataDirectory has no deployment.json; refusing to remove an unverified installation."
}
$deployment = Get-Content -LiteralPath $deploymentPath -Raw | ConvertFrom-Json
if ($deployment.formatVersion -ne 1 -or
    [IO.Path]::GetFullPath([string]$deployment.programDirectory) -ne $program) {
    throw "DataDirectory does not belong to this installation."
}

$python = [string]$deployment.pythonPath
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "The recorded Python executable is unavailable; verify the app is stopped and remove it with release_tool.py."
}
$taskName = Get-OwnedTaskName $program
$ownedTask = Assert-OwnedStartupTask $taskName $program $data
$tool = Join-Path $program "release_tool.py"
if (-not (Test-Path -LiteralPath $tool -PathType Leaf)) {
    throw "The managed release tool is missing; no files or task were removed."
}
& $python $tool check-stopped --program-directory $program --data-directory $data
if ($LASTEXITCODE -ne 0) {
    throw "The app is running or its installation cannot be verified; no task or program files were removed."
}

if ($PSCmdlet.ShouldProcess($program, "Uninstall only managed Weather program files")) {
    $restoreTask = $false
    if ($ownedTask) {
        $restoreTask = [string]$ownedTask.State -eq "Ready"
        if ([string]$ownedTask.State -eq "Running") {
            throw "The owned startup task is running. Stop the app normally and retry; no process was terminated."
        }
        if ($restoreTask) {
            Disable-ScheduledTask -TaskName $taskName -TaskPath "\" | Out-Null
        }
    }
    try {
        & $python $tool check-stopped --program-directory $program --data-directory $data
        if ($LASTEXITCODE -ne 0) {
            throw "The app started during uninstall; no process was terminated."
        }
        if ($ownedTask) {
            Unregister-ScheduledTask -TaskName $taskName -TaskPath "\" -Confirm:$false
        }
        & $python $tool uninstall-program --program-directory $program --data-directory $data
        if ($LASTEXITCODE -ne 0) {
            throw "Managed program file removal failed."
        }
    } catch {
        if ($ownedTask -and $restoreTask -and (Get-ScheduledTask -TaskName $taskName -TaskPath "\" -ErrorAction SilentlyContinue)) {
            Enable-ScheduledTask -TaskName $taskName -TaskPath "\" | Out-Null
        }
        throw
    }
    Write-Output "Uninstalled managed program files and the startup task owned by this installation."
    Write-Output "Data, user configuration, databases, certificates, and rollback directories were retained at their existing locations."
}
