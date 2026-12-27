@echo off
title WMS Simulator Web App
cd /d "%~dp0"
echo Starting WMS Simulator Web App...
echo Opening http://127.0.0.1:8000 in your default browser shortly.
echo Press Ctrl+C (or close this window) to stop the server.
echo.
start "" cmd /c "timeout /t 2 /nobreak >nul && start http://127.0.0.1:8000"
.\.venv\Scripts\python.exe run_web.py
pause
