@echo off
setlocal
cd /d "%~dp0"

echo ============================================
echo   DiskinfoBT2 - Build Windows Installer
echo ============================================
echo.

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python 3.10 through 3.14 is required and must be on PATH.
    pause
    exit /b 1
)

python -c "import sys; raise SystemExit(0 if (3, 10) <= sys.version_info[:2] < (3, 15) else 1)"
if errorlevel 1 (
    echo [ERROR] Built-in NTFS recovery requires Python 3.10 through 3.14.
    pause
    exit /b 1
)

echo [*] Installing build dependencies...
python -m pip install -r requirements-build.txt
if errorlevel 1 (
    echo [ERROR] Could not install build dependencies.
    pause
    exit /b 1
)

echo.
echo [*] Building desktop application...
python -m PyInstaller --noconfirm --clean --windowed --onedir --name DiskinfoBT2 --specpath build --icon "%~dp0assets\DiskinfoBT2.ico" --add-data "%~dp0assets\DiskinfoBT2.ico;assets" --collect-all customtkinter --collect-all dissect.ntfs --collect-all dissect.cstruct --collect-all dissect.util app.py
if errorlevel 1 (
    echo [ERROR] Application build failed.
    pause
    exit /b 1
)

set "ISCC="
if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"

if not defined ISCC (
    echo [ERROR] Inno Setup 6 or 7 was not found.
    echo Install it from https://jrsoftware.org/isinfo.php, then run this script again.
    pause
    exit /b 1
)

echo.
echo [*] Creating setup executable...
"%ISCC%" DiskinfoBT2.iss
if errorlevel 1 (
    echo [ERROR] Installer compilation failed.
    pause
    exit /b 1
)

echo.
echo [OK] Installer created: dist\DiskinfoBT2-Setup.exe
pause
