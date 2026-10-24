<#
.SYNOPSIS
    tgupsend - Standalone Windows Executable Build Script
.DESCRIPTION
    Builds a single-file tgupsend.exe with PySide6 GUI and native icon embedding.
#>

[CmdletBinding()]
param(
    [switch]$SkipVenvCreation = $false
)

$ErrorActionPreference = "Stop"

Write-Host "===================================================" -ForegroundColor Cyan
Write-Host "  tgupsend - Windows Executable Build Script" -ForegroundColor Cyan
Write-Host "===================================================" -ForegroundColor Cyan
Write-Host ""

# Stop any running instance before building
Get-Process -Name "tgupsend" -ErrorAction SilentlyContinue | Stop-Process -Force

# 1. Check Python
try {
    $pythonVersion = python --version 2>&1
    Write-Host "[OK] Found $pythonVersion" -ForegroundColor Green
} catch {
    Write-Error "Python is not installed or not in PATH. Please install Python 3.9+."
    exit 1
}

# 2. Check FFmpeg (warning only)
try {
    $ffmpegVersion = ffmpeg -version 2>&1 | Select-Object -First 1
    Write-Host "[OK] Found $ffmpegVersion" -ForegroundColor Green
} catch {
    Write-Host "[!] Warning: ffmpeg not detected in PATH. It will be required at runtime for video compression." -ForegroundColor Yellow
}

# 3. Virtual environment setup
$venvDir = ".build_venv"
if (-not $SkipVenvCreation) {
    if (-not (Test-Path $venvDir)) {
        Write-Host "[1/5] Creating virtual environment ($venvDir)..." -ForegroundColor Yellow
        python -m venv $venvDir
    }
    Write-Host "[2/5] Activating virtual environment..." -ForegroundColor Yellow
    & "$venvDir\Scripts\Activate.ps1"
}

# 4. Install dependencies
Write-Host "[3/5] Installing dependencies and PyInstaller..." -ForegroundColor Yellow
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt pyinstaller --quiet

# 5. Build with PyInstaller
Write-Host "[4/5] Building standalone executable with PyInstaller..." -ForegroundColor Yellow
python -m PyInstaller --clean -y tgupsend.spec
if ($LASTEXITCODE -ne 0) {
    Write-Error "PyInstaller build failed."
    exit 1
}

# 6. Result verification
$exePath = "dist\tgupsend.exe"
if (Test-Path $exePath) {
    $item = Get-Item $exePath
    $sizeMb = [math]::Round($item.Length / 1MB, 2)
    Write-Host ""
    Write-Host "===================================================" -ForegroundColor Green
    Write-Host "  [SUCCESS] Binary successfully generated!" -ForegroundColor Green
    Write-Host "  Location: $exePath" -ForegroundColor White
    Write-Host "  Size    : $sizeMb MB" -ForegroundColor White
    Write-Host "===================================================" -ForegroundColor Green
} else {
    Write-Error "Build finished but dist\tgupsend.exe was not found."
    exit 1
}

# 7. Build Inno Setup Installer if compiler is present
Write-Host ""
Write-Host "[5/5] Checking for Inno Setup compiler..." -ForegroundColor Yellow
$isccCandidates = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
)
$isccPath = $isccCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($isccPath) {
    Write-Host "Compiling setup installer with Inno Setup ($isccPath)..." -ForegroundColor Yellow
    & $isccPath "installer\tgupsend.iss"
    $setupExe = Get-ChildItem "dist\tgupsend-setup-*.exe" -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if ($setupExe) {
        $setupSizeMb = [math]::Round($setupExe.Length / 1MB, 2)
        Write-Host ""
        Write-Host "===================================================" -ForegroundColor Green
        Write-Host "  [SUCCESS] Windows Setup Installer generated!" -ForegroundColor Green
        Write-Host "  Location: $($setupExe.FullName)" -ForegroundColor White
        Write-Host "  Size    : $setupSizeMb MB" -ForegroundColor White
        Write-Host "===================================================" -ForegroundColor Green
    }
} else {
    Write-Host "[INFO] Inno Setup compiler (ISCC.exe) not found. Skipping installer generation." -ForegroundColor Yellow
    Write-Host "To build the setup wizard installer, install Inno Setup 6: winget install JRSoftware.InnoSetup" -ForegroundColor Gray
}
