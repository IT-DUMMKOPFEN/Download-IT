#!/usr/bin/env bash
# SlaxxDOWNLOAD 0.1a by IT-Dummkopfen - Linux build
set -e
cd "$(dirname "$0")"

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
  echo "Tkinter is missing. Install it first, e.g.:"
  echo "  Debian/Ubuntu/Mint:  sudo apt install python3-tk python3-venv"
  echo "  Fedora:              sudo dnf install python3-tkinter"
  echo "  Arch:                sudo pacman -S tk"
  exit 1
fi

echo "Creating build environment..."
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install --upgrade "yt-dlp[default,curl-cffi]" imageio-ffmpeg pyinstaller
pip install --upgrade deno || echo "Note: Deno could not be installed - YouTube may offer fewer qualities."

EXTRA=()
python -c "import deno" >/dev/null 2>&1 && EXTRA+=(--collect-all deno)
python -c "import yt_dlp_ejs" >/dev/null 2>&1 && EXTRA+=(--collect-all yt_dlp_ejs)

echo "Building..."
pyinstaller --noconfirm --clean --windowed --onedir --name "SlaxxDOWNLOAD" \
  --collect-submodules yt_dlp --collect-all imageio_ffmpeg --add-data "assets:assets" "${EXTRA[@]}" slaxxdownload.py

tar -czf "dist/SlaxxDOWNLOAD-0.1a-linux-$(uname -m).tar.gz" -C dist SlaxxDOWNLOAD

echo
echo "Done! Start it with: dist/SlaxxDOWNLOAD/SlaxxDOWNLOAD"
echo "Archive for passing on: dist/SlaxxDOWNLOAD-0.1a-linux-$(uname -m).tar.gz"
