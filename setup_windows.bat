@echo off
setlocal
title Install Smart Attendance System
cd /d "%~dp0"
set "SMART_ATTENDANCE_HOME=%~dp0"
set "SMART_ATTENDANCE_PORT=5001"
set "PYTHON="

echo ===================================================================
echo   Smart Attendance System -- One-time Windows setup
echo   Project: %~dp0
echo ===================================================================
echo.

if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON=%~dp0.venv\Scripts\python.exe"
    goto install_packages
)

where py >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m venv "%~dp0.venv"
    if not errorlevel 1 (
        set "PYTHON=%~dp0.venv\Scripts\python.exe"
        goto install_packages
    )
    py -3 -m venv "%~dp0.venv"
    if not errorlevel 1 (
        set "PYTHON=%~dp0.venv\Scripts\python.exe"
        goto install_packages
    )
)

where python >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python 3.10 or later was not found.
    echo Install Python from https://www.python.org/downloads/windows/
    echo During installation, select "Add Python to PATH", then rerun this file.
    pause
    exit /b 1
)

python -m venv "%~dp0.venv"
if errorlevel 1 (
    echo ERROR: Could not create the project's private Python environment.
    echo Check your Python installation and available disk space, then retry.
    pause
    exit /b 1
)
set "PYTHON=%~dp0.venv\Scripts\python.exe"

:install_packages
echo Installing required packages into the project's private environment...
"%PYTHON%" -m pip install --upgrade pip
if errorlevel 1 (
    echo ERROR: Could not prepare pip. Check your internet connection and rerun setup.
    pause
    exit /b 1
)
"%PYTHON%" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo ERROR: Dependency installation failed.
    echo Check your internet connection, then run setup_windows.bat again.
    pause
    exit /b 1
)

echo Checking Flask, OpenCV LBPH, and application dependencies...
"%PYTHON%" -c "import cv2, flask, mysql.connector, numpy, openpyxl, PIL, tkcalendar; assert hasattr(cv2, 'face'), 'OpenCV LBPH is missing'; print('Python dependencies and OpenCV LBPH are ready.')"
if errorlevel 1 (
    echo ERROR: A required Python package did not pass its import check.
    echo Run setup_windows.bat again to repair the installation.
    pause
    exit /b 1
)

echo Creating desktop and Windows sign-in shortcuts...
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $projectRoot=$env:SMART_ATTENDANCE_HOME.TrimEnd('\'); $shell=New-Object -ComObject WScript.Shell; $targets=@(@{Folder=[Environment]::GetFolderPath('Desktop');Name='Smart Attendance System.lnk'},@{Folder=[Environment]::GetFolderPath('Startup');Name='Smart Attendance System.lnk'}); foreach($target in $targets){$link=$shell.CreateShortcut((Join-Path $target.Folder $target.Name));$link.TargetPath=(Join-Path $projectRoot 'start_app.bat');$link.WorkingDirectory=$projectRoot;$link.Description='Run the laptop-only Smart Attendance System';$link.WindowStyle=7;$link.Save();Write-Output ('Created '+(Join-Path $target.Folder $target.Name))}"
if errorlevel 1 (
    echo ERROR: Shortcut creation failed.
    echo You can still start the app by double-clicking start_app.bat.
    pause
    exit /b 1
)

echo.
echo Setup complete. Starting Smart Attendance now...
echo The desktop icon can be used whenever you want. VS Code is not required.
echo The sign-in shortcut runs the app when your Windows account starts.
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $listener=Get-NetTCPConnection -State Listen -LocalPort 5001 -ErrorAction SilentlyContinue | Select-Object -First 1; if($listener){$process=Get-CimInstance Win32_Process -Filter ('ProcessId = '+$listener.OwningProcess); if($process.ExecutablePath -match 'python\.exe$' -and $process.CommandLine -match 'app\.py') {Stop-Process -Id ([int]$listener.OwningProcess); Start-Sleep -Seconds 2; Write-Output 'Restarted the existing USB attendance server to load the installed environment.'}}"
start "" "%~dp0start_app.bat"
powershell -NoProfile -Command "$deadline=(Get-Date).AddSeconds(35); do { try { $page=Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:5001/teacher-access' -TimeoutSec 2; if($page.Content -match '<title>Teacher Login - Smart Attendance System</title>'){Start-Process 'http://127.0.0.1:5001/teacher-access'; exit 0} } catch {}; Start-Sleep -Seconds 1 } while((Get-Date) -lt $deadline); exit 1"
if errorlevel 1 (
    echo ERROR: The app did not become ready. Run start_app.bat and review its server window.
    pause
    exit /b 1
)
echo.
echo If the browser did not open, use http://127.0.0.1:5001/teacher-access
echo Keep the Smart Attendance server window running while using the app.
echo Setup is complete. You can close this setup window.
exit /b 0
