<#
.SYNOPSIS
    tgupsend — Standalone Windows Executable Build Script
.DESCRIPTION
    Builds a single-file tgupsend.exe with PySide6 GUI and native icon embedding.
#>

[CmdletBinding()]
param(
    [switch]$SkipVenvCreation = $false
)

$ErrorActionPreference = "Stop"

Write-Host "===================================================" -ForegroundColor Cyan
Write-Host "  tgupsend — Windows Executable Build Script" -ForegroundColor Cyan
Write-Host "===================================================" -ForegroundColor Cyan
Write-Host ""

# 1. Check Python
try {
    $pythonVersion = python --version 2>&1
    Write-Host "[✓] Found $pythonVersion" -ForegroundColor Green
} catch {
    Write-Error "Python is not installed or not in PATH. Please install Python 3.9+."
    exit 1
}

# 2. Check FFmpeg (warning only)
try {
    $ffmpegVersion = ffmpeg -version 2>&1 | Select-Object -First 1
    Write-Host "[✓] Found $ffmpegVersion" -ForegroundColor Green
} catch {
    Write-Host "[!] Warning: ffmpeg not detected in PATH. It will be required at runtime for video compression." -ForegroundColor Yellow
}

# 3. Virtual environment setup
$venvDir = ".build_venv"
if (-not $SkipVenvCreation) {
    if (-not (Test-Path $venvDir)) {
        Write-Host "[1/4] Creating virtual environment ($venvDir)..." -ForegroundColor Yellow
        python -m venv $venvDir
    }
    Write-Host "[2/4] Activating virtual environment..." -ForegroundColor Yellow
    & "$venvDir\Scripts\Activate.ps1"
}

# 4. Install dependencies
Write-Host "[3/4] Installing dependencies and PyInstaller..." -ForegroundColor Yellow
python -m pip install --upgrade pip --quiet
python -m pip install -r requirements.txt pyinstaller --quiet

# 5. Build with PyInstaller
Write-Host "[4/4] Building standalone executable with PyInstaller..." -ForegroundColor Yellow
pyinstaller --clean -y tgupsend.spec

# 6. Result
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
