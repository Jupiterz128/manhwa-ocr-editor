@echo off
chcp 65001 >nul
setlocal
set "REPO=Jupiterz128/manhwa-ocr-releases"
set "APP_DIR=%~dp0"

echo ================================================
echo   Build Friend Update - Manhwa OCR Editor
echo ================================================
set /p "VER=Version (e.g. 5.0.0 or 5.1.0): "
if "%VER%"=="" (
  echo [Cancel] Version is empty.
  pause
  exit /b 1
)
set /p "LOG=Changelog (optional, separate items with |, Thai OK): "
if "%LOG%"=="" set "LOG=Update v%VER%"

echo.
echo Building v%VER% ...
"%APP_DIR%.venv\Scripts\python.exe" "%APP_DIR%build_friend_release.py" --version "%VER%" --changelog "%LOG%" --manifest-url "https://github.com/%REPO%/releases/latest/download/version.json" --download-url "https://github.com/%REPO%/releases/download/v%VER%/ManhwaOCREditor_Update_%VER%.zip"
if errorlevel 1 (
  echo.
  echo [ERROR] Build failed.
  pause
  exit /b 1
)

echo.
echo [DONE] Opening dist folder and GitHub Releases...
explorer "%APP_DIR%dist"
start "" "https://github.com/%REPO%/releases/new?tag=v%VER%&title=v%VER%"
echo.
echo Upload these 2 files from dist folder:
echo   1. version.json
echo   2. ManhwaOCREditor_Update_%VER%.zip
echo.
echo After clicking 'Publish release' on GitHub, press [Y] to send Discord notification (or [N] to skip)
choice /C YN /N /M "Send Discord notification now? [Y/N]: "
if errorlevel 2 (
  echo [Skip] Discord notification skipped.
  goto :done
)
echo.
echo Sending Discord release notification for v%VER% ...
"%APP_DIR%.venv\Scripts\python.exe" "%APP_DIR%build_friend_release.py" --notify-only --version "%VER%" --changelog "%LOG%" --repo "%REPO%" --manifest-url "https://github.com/%REPO%/releases/latest/download/version.json" --download-url "https://github.com/%REPO%/releases/download/v%VER%/ManhwaOCREditor_Update_%VER%.zip"
if errorlevel 1 (
  echo [WARN] Discord notification failed. Check your webhook URL and try again.
)

:done
echo.
pause
