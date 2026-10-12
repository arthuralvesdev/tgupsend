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
echo [1/4] Setting up isolated build environment...
if not exist ".build_venv" (
    python -m venv .build_venv
)
call .build_venv\Scripts\activate.bat

:: 3. Upgrade pip and install build dependencies
echo [2/4] Installing project dependencies and PyInstaller...
python -m pip install --upgrade pip >nul 2>&1
python -m pip install -r requirements.txt pyinstaller

:: 4. Build executable
echo [3/4] Packaging standalone executable via PyInstaller...
pyinstaller --clean -y tgupsend.spec

:: 5. Verification
if exist "dist\tgupsend.exe" (
    echo.
    echo ===================================================
    echo   [SUCCESS] Build complete!
    echo   Executable located at: dist\tgupsend.exe
    echo ===================================================
) else (
    echo.
    echo [ERROR] Build failed. Please check the logs above.
    pause
    exit /b 1
)

pause
