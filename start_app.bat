@echo off
setlocal
title Smart Attendance System
cd /d "%~dp0"
set "SMART_ATTENDANCE_PORT=5001"
set "APP_URL=http://127.0.0.1:5001/teacher-access"
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
    where python >nul 2>&1
    if errorlevel 1 (
        echo ERROR: This USB copy cannot find Python.
        echo Run setup_windows.bat first, or install Python 3.10 or newer.
        pause
        exit /b 1
    )
    set "PYTHON=python"
)
echo ===================================================================
echo   Smart Attendance System -- Web Server
echo   USB project: http://127.0.0.1:5001/teacher-access
echo   Leave this window open while using the app.
echo ===================================================================

powershell -NoProfile -Command "try { $page = Invoke-WebRequest -UseBasicParsing '%APP_URL%' -TimeoutSec 2; if ($page.Content -match '<title>Teacher Login - Smart Attendance System</title>') { exit 0 }; exit 1 } catch { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    start "" "%APP_URL%"
    exit /b 0
)

:restart
"%PYTHON%" app.py
echo.
echo Smart Attendance stopped. Restarting in 5 seconds...
timeout /t 5 /nobreak >nul
goto restart
