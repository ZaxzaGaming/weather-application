@echo off

title Weather Dashboard Launcher

echo.
echo ========================================
echo      WEATHER DASHBOARD STARTUP
echo ========================================
echo.

REM ----------------------------------------
REM Verify Python
REM ----------------------------------------

python --version >nul 2>&1

if errorlevel 1 (
    echo ERROR:
    echo Python is not installed or not in PATH.
    echo.
    if not "%WEATHER_LAUNCH_SILENT%"=="1" pause
    exit /b 1
)

echo Python Found
echo.

REM ----------------------------------------
REM Start Dashboard
REM ----------------------------------------

echo Starting Dashboard...

python launcher.py

echo.
echo Dashboard stopped.
echo.

if not "%WEATHER_LAUNCH_SILENT%"=="1" pause