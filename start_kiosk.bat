@echo off
title Smart Attendance System - Kiosk
cd /d "%~dp0"
set "SMART_ATTENDANCE_PORT=5001"
echo ===================================================================
echo   Smart Attendance System -- Section Attendance
echo ===================================================================
echo   Attendance sessions must be started and finished by a teacher
echo   so students who were not recognised can be marked absent.
echo   The browser page will guide the section-based attendance flow.
echo ===================================================================
python recognitionStep2.py
if %errorlevel% neq 0 (
    echo.
    echo [Notice] Python exited with code %errorlevel%.
    pause
)
