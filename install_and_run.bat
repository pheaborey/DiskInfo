@echo off
title DiskinfoBT2 - Installer
echo ============================================
echo   DiskinfoBT2 - Setup ^& Launch
echo ============================================
echo.

:: Check for Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.10 through 3.14 from https://python.org
    pause
    exit /b 1
)

python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 15) else 1)"
if errorlevel 1 (
    echo [ERROR] Built-in NTFS recovery requires Python 3.10 through 3.14.
    pause
    exit /b 1
)

:: Install dependencies
echo [*] Installing dependencies...
pip install -r requirements.txt --quiet
if errorlevel 1 (
    echo [ERROR] Could not install application dependencies.
    pause
    exit /b 1
)
echo [OK] Dependencies installed.
echo.

:: Launch app (will auto-request admin)
echo [*] Launching DiskinfoBT2...
echo     (UAC prompt may appear for Administrator access)
echo.
python app.py
pause

