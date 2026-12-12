[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PythonPath,
    [Parameter(Mandatory = $true)]
    [string]$DataDirectory
)

$ErrorActionPreference = "Stop"

function Rotate-StartupLog {
    param([string]$Path)

    $limit = 5MB
    $retention = 5
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf) -or (Get-Item -LiteralPath $Path).Length -lt $limit) {
        return
    }
    for ($index = $retention - 1; $index -ge 1; $index--) {
        $source = "$Path.$index"
        $destination = "$Path.$($index + 1)"
        if (Test-Path -LiteralPath $source -PathType Leaf) {
            if (Test-Path -LiteralPath $destination -PathType Leaf) {
                Remove-Item -LiteralPath $destination -Force
            }
            Move-Item -LiteralPath $source -Destination $destination
        }
    }
    $first = "$Path.1"
    if (Test-Path -LiteralPath $first -PathType Leaf) {
        Remove-Item -LiteralPath $first -Force
    }
    Move-Item -LiteralPath $Path -Destination $first
}

function Write-StartupLog {
    param([string]$Path, [string]$Message)

    $line = "$([DateTime]::UtcNow.ToString('o')) $Message" + [Environment]::NewLine
    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and
        ((Get-Item -LiteralPath $Path).Length + [Text.Encoding]::UTF8.GetByteCount($line)) -ge 5MB) {
        Rotate-StartupLog $Path
    }
    [IO.File]::AppendAllText($Path, $line, (New-Object Text.UTF8Encoding($false)))
}

function Get-Deployment {
    param([string]$Path, [string]$ExpectedPython, [string]$ExpectedProgram)

    $deploymentFile = Join-Path $Path "deployment.json"
    if (-not (Test-Path -LiteralPath $deploymentFile -PathType Leaf)) {
        throw "DataDirectory has no deployment.json."
    }
    try {
        $config = Get-Content -LiteralPath $deploymentFile -Raw | ConvertFrom-Json
    } catch {
        throw "DataDirectory has an invalid deployment.json."
    }
    if ($config.formatVersion -ne 1 -or
        -not ([IO.Path]::GetFullPath([string]$config.programDirectory).Equals(
            [IO.Path]::GetFullPath($ExpectedProgram), [StringComparison]::OrdinalIgnoreCase)) -or
        -not ([IO.Path]::GetFullPath([string]$config.pythonPath).Equals(
            [IO.Path]::GetFullPath($ExpectedPython), [StringComparison]::OrdinalIgnoreCase))) {
        throw "deployment.json does not match this program and Python installation."
    }
    return $config
}

if (-not [IO.Path]::IsPathRooted($PythonPath) -or -not [IO.Path]::IsPathRooted($DataDirectory)) {
    throw "PythonPath and DataDirectory must be absolute paths."
}
$PythonPath = [IO.Path]::GetFullPath($PythonPath)
$DataDirectory = [IO.Path]::GetFullPath($DataDirectory)
$launcher = Join-Path $PSScriptRoot "launcher.py"
$logDirectory = Join-Path $DataDirectory "logs"
$logPath = Join-Path $logDirectory "startup.log"
. (Join-Path $PSScriptRoot "startup_security.ps1")
Assert-ProtectedStartupPath -Path $PSScriptRoot
Assert-ProtectedStartupPath -Path (Split-Path -Parent $PythonPath)
Assert-ProtectedDataPath -Path $DataDirectory
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "The managed launcher.py is missing."
}
$deployment = Get-Deployment $DataDirectory $PythonPath $PSScriptRoot
New-Item -ItemType Directory -Path $logDirectory -Force | Out-Null

$environmentNames = @(
    "WEATHER_DATA_DIR",
    "WEATHER_REQUIRE_HTTPS",
    "WEATHER_TLS_CERT_FILE",
    "WEATHER_TLS_KEY_FILE",
    "WEATHER_TLS_CA_FILE",
    "WEATHER_APP_HOST",
    "WEATHER_APP_PORT",
    "WEATHER_SERVER_NAME"
)
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}

$env:WEATHER_DATA_DIR = $DataDirectory
$env:WEATHER_REQUIRE_HTTPS = "1"
$env:WEATHER_TLS_CERT_FILE = [string]$deployment.certificateFile
$env:WEATHER_TLS_KEY_FILE = [string]$deployment.privateKeyFile
$env:WEATHER_TLS_CA_FILE = [string]$deployment.caFile
$env:WEATHER_APP_HOST = [string]$deployment.host
$env:WEATHER_APP_PORT = [string]$deployment.port
$env:WEATHER_SERVER_NAME = [string]$deployment.serverName

$exitCode = 1
try {
    Write-StartupLog $logPath "Starting launcher PID $PID."
    & $PythonPath -u $launcher --no-browser 2>&1 | ForEach-Object {
        Write-StartupLog $logPath ([string]$_)
    }
    $exitCode = [int]$LASTEXITCODE
    Write-StartupLog $logPath "Launcher exited with code $exitCode."
} catch {
    try {
        Write-StartupLog $logPath ("Startup runner failed: " + $_.Exception.Message)
    } catch {
    }
    $exitCode = 1
} finally {
    foreach ($name in $environmentNames) {
        if ($null -eq $previousEnvironment[$name]) {
            Remove-Item -LiteralPath ("Env:\" + $name) -ErrorAction SilentlyContinue
        } else {
            [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], "Process")
        }
    }
}
exit $exitCode
