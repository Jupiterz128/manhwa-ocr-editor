@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run INSTALL_WINDOWS.bat first.
  pause
  exit /b 1
)
.venv\Scripts\python.exe check_installation.py
if errorlevel 1 (
  pause
  exit /b 1
)
.venv\Scripts\python.exe web_api.py
set "APP_EXIT=%ERRORLEVEL%"
if errorlevel 1 (
  pause
  exit /b %APP_EXIT%
)
exit /b 0

