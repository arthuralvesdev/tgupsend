#!/usr/bin/env bash
set -euo pipefail

echo "==================================================="
echo "  tgupsend — Linux Standalone Executable Builder"
echo "==================================================="
echo

# 1. Detect Python / uv
if command -v uv >/dev/null 2>&1; then
    echo "[1/3] Using uv environment..."
    if [ ! -d ".venv" ]; then
        uv venv .venv --python 3.12
    fi
    uv pip install -r requirements.txt pyinstaller==6.22.3
    PYINSTALLER=".venv/bin/pyinstaller"
elif command -v python3 >/dev/null 2>&1; then
    echo "[1/3] Setting up Python virtual environment..."
    if [ ! -d ".build_venv" ]; then
        python3 -m venv .build_venv
    fi
    .build_venv/bin/python -m pip install --upgrade pip
    .build_venv/bin/python -m pip install -r requirements.txt pyinstaller==6.22.3
    PYINSTALLER=".build_venv/bin/pyinstaller"
else
    echo "[ERROR] Neither uv nor python3 found in PATH." >&2
    exit 1
fi

# 2. Build with PyInstaller
echo "[2/3] Packaging standalone executable via PyInstaller..."
"$PYINSTALLER" --clean -y tgupsend.spec

# 3. Verification
if [ -f "dist/tgupsend" ]; then
    chmod +x dist/tgupsend
    echo
    echo "==================================================="
    echo "  [SUCCESS] Build complete!"
    echo "  Executable located at: dist/tgupsend"
    echo "==================================================="
else
    echo "[ERROR] Build failed." >&2
    exit 1
fi
