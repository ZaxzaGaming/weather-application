$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Drawing

$appDirectory = $PSScriptRoot
$iconPath = Join-Path $appDirectory "weather-app.ico"
$hiddenLauncherPath = Join-Path $appDirectory "launch_weather_app.vbs"
$wscriptPath = Join-Path $env:SystemRoot "System32\wscript.exe"
$versionPath = Join-Path $appDirectory "app-version.json"
$desktopPath = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktopPath "Weather Operations Dashboard.lnk"

$bitmap = New-Object System.Drawing.Bitmap 64, 64
$graphics = [System.Drawing.Graphics]::FromImage($bitmap)
$graphics.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::AntiAlias
$graphics.Clear([System.Drawing.Color]::FromArgb(24, 35, 48))

$arrowPoints = [System.Drawing.Point[]]@(
    (New-Object System.Drawing.Point 32, 12),
    (New-Object System.Drawing.Point 48, 40),
    (New-Object System.Drawing.Point 32, 34),
    (New-Object System.Drawing.Point 16, 40)
)
$arrowBrush = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(0, 255, 136))
$graphics.FillPolygon($arrowBrush, $arrowPoints)

$iconHandle = $bitmap.GetHicon()
$icon = [System.Drawing.Icon]::FromHandle($iconHandle)
$iconStream = [System.IO.File]::Create($iconPath)
$icon.Save($iconStream)
$iconStream.Dispose()
$icon.Dispose()
$arrowBrush.Dispose()
$graphics.Dispose()
$bitmap.Dispose()

$version = (Get-Content -Raw $versionPath | ConvertFrom-Json).version
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $wscriptPath
$shortcut.Arguments = "`"$hiddenLauncherPath`""
$shortcut.WorkingDirectory = $appDirectory
$shortcut.IconLocation = "$iconPath,0"
$shortcut.Description = "Weather Operations Dashboard v$version"
$shortcut.Save()

Write-Output "Created desktop shortcut: $shortcutPath"