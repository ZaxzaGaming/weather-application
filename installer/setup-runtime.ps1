param([Parameter(Mandatory = $true)][string]$ConfigurationFile)
$ErrorActionPreference = "Stop"
$config = Get-Content -LiteralPath $ConfigurationFile -Raw | ConvertFrom-Json
$program = [IO.Path]::GetFullPath([string]$config.programDirectory).TrimEnd('\')
$data = [IO.Path]::GetFullPath([string]$config.dataDirectory).TrimEnd('\')
$runtime = $program + ".runtime-3.13.17"
$app = Join-Path $PSScriptRoot "app"
$runtimeSource = Join-Path $PSScriptRoot "runtime"
$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot "runtime-manifest.json") -Raw | ConvertFrom-Json
if ($manifest.version -ne "3.13.17" -or $manifest.files.Count -lt 1) {
    throw "Invalid bundled runtime manifest."
}
if ($program -eq [IO.Path]::GetPathRoot($program) -or $data -eq [IO.Path]::GetPathRoot($data) -or
    $program -match '(?i)\\Users\\|\\Windows\\' -or
    $runtime.StartsWith($data + '\', [StringComparison]::OrdinalIgnoreCase) -or
    $data.StartsWith($runtime + '\', [StringComparison]::OrdinalIgnoreCase) -or $data -eq $runtime) {
    throw "Choose separate local program and data directories; program/runtime files cannot be installed in user or Windows folders."
}
. (Join-Path $app "startup_security.ps1")
if (Test-Path -LiteralPath $runtime) {
    if (-not (Test-Path -LiteralPath (Join-Path $runtime ".weather-runtime.json"))) {
        throw "The runtime directory already exists and is not owned by this setup. Choose a different program directory."
    }
    Assert-ProtectedStartupPath -Path $runtime
} else {
    $parent = Split-Path -Parent $runtime
    Assert-ProtectedStartupPath -Path $parent -RootOnly
    New-Item -ItemType Directory -Path $runtime | Out-Null
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true, $false)
    $admins = New-Object Security.Principal.SecurityIdentifier("S-1-5-32-544")
    $acl.SetOwner($admins)
    foreach ($sid in @("S-1-5-18", "S-1-5-32-544", "S-1-5-19")) {
        $rights = if ($sid -eq "S-1-5-19") { "ReadAndExecute" } else { "FullControl" }
        $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule(
            (New-Object Security.Principal.SecurityIdentifier($sid)), $rights,
            "ContainerInherit, ObjectInherit", "None", "Allow"
        )))
    }
    Set-Acl -LiteralPath $runtime -AclObject $acl
    foreach ($file in $manifest.files) {
        $relative = [string]$file.path
        if ($relative -match '(^[\\/]|(^|[\\/])\.\.([\\/]|$)|:)' ) { throw "Invalid runtime file path." }
        $target = Join-Path $runtime $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $target) -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $runtimeSource $relative) -Destination $target
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot "runtime-manifest.json") -Destination (Join-Path $runtime ".weather-runtime.json")
    & icacls.exe $runtime /setowner "*S-1-5-32-544" /T /C /Q | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not set bundled runtime ownership." }
}
foreach ($file in $manifest.files) {
    $path = Join-Path $runtime ([string]$file.path)
    if (-not (Test-Path -LiteralPath $path -PathType Leaf) -or
        (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash -ne $file.sha256) {
        throw "Bundled runtime verification failed: $($file.path). No application installation was attempted."
    }
}
Assert-ProtectedStartupPath -Path $runtime
$arguments = @{
    PackagePath = Join-Path $PSScriptRoot "Weather.zip"
    ProgramDirectory = $program
    DataDirectory = $data
    PythonPath = Join-Path $runtime "python.exe"
}
if (-not $config.upgrade) {
    $arguments.CertificateFile = [string]$config.certificateFile
    $arguments.PrivateKeyFile = [string]$config.privateKeyFile
    $arguments.ServerName = [string]$config.serverName
    $arguments.HostAddress = [string]$config.hostAddress
    $arguments.Port = [int]$config.port
    if ($config.caFile) { $arguments.CaFile = [string]$config.caFile }
}
if ($config.enableStartup) { $arguments.EnableStartup = $true }
if ($config.enableLdaps) { $arguments.EnableLdaps = $true }
if ($config.createDesktopShortcut) { $arguments.CreateDesktopShortcut = $true }
& (Join-Path $app "install_weather_app.ps1") @arguments
Write-Output "Bundled Python: $runtime"
Write-Output "Setup completed. Use the release guide to launch and commission the application."
