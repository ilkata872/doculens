@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_app.ps1"
if errorlevel 1 (
  echo.
  echo DocuLens could not start. Check the error above.
  pause
)
