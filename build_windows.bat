@echo off
setlocal enabledelayedexpansion

echo ===================================================
echo   tgupsend — Windows Standalone Executable Builder
echo ===================================================
echo.

:: 1. Check Python installation
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python is not installed or not in PATH.
    echo Please install Python 3.9+ from https://www.python.org/
    pause
    exit /b 1
)

:: 2. Create isolated build environment
echo [1/5] Setting up isolated build environment...
if not exist ".build_venv" (
    python -m venv .build_venv
)
call .build_venv\Scripts\activate.bat

:: 3. Upgrade pip and install build dependencies
echo [2/5] Installing project dependencies and PyInstaller...
python -m pip install --upgrade pip >nul 2>&1
python -m pip install -r requirements.txt pyinstaller

:: 4. Build executable
echo [3/5] Packaging standalone executable via PyInstaller...
pyinstaller --clean -y tgupsend.spec

:: 5. Verification
if exist "dist\tgupsend.exe" (
    echo [4/5] Executable generated: dist\tgupsend.exe
) else (
    echo [ERROR] Build failed: dist\tgupsend.exe not found.
    pause
    exit /b 1
)

:: 5. Compile Windows Installer if Inno Setup is installed
echo [5/5] Checking for Inno Setup compiler...
set "ISCC_EXE="
if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC_EXE=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if exist "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" set "ISCC_EXE=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if exist "C:\Program Files\Inno Setup 6\ISCC.exe" set "ISCC_EXE=C:\Program Files\Inno Setup 6\ISCC.exe"

if defined ISCC_EXE (
    echo Compiling Windows setup installer via Inno Setup...
    "!ISCC_EXE!" installer\tgupsend.iss
    echo.
    echo ===================================================
    echo   [SUCCESS] Build complete!
    echo   Standalone: dist\tgupsend.exe
    echo   Installer : dist\tgupsend-setup-v3.3.0.exe
    echo ===================================================
) else (
    echo [INFO] Inno Setup compiler (ISCC.exe) not found. Skipping installer.
    echo Install Inno Setup 6 to compile installer: winget install JRSoftware.InnoSetup
    echo.
    echo ===================================================
    echo   [SUCCESS] Standalone executable build complete!
    echo   Executable located at: dist\tgupsend.exe
    echo ===================================================
)

pause
