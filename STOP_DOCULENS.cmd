@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0stop_app.ps1"
timeout /t 2 /nobreak >nul
