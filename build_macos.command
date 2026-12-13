#!/bin/bash
# SlaxxDOWNLOAD 0.1a by IT-Dummkopfen - macOS build (double-click me)
set -e
cd "$(dirname "$0")"

if ! python3 -c "import tkinter" >/dev/null 2>&1; then
  echo "Python 3 with Tkinter was not found."
  echo "Easiest fix: install Python from https://www.python.org/downloads/macos/"
  echo "(Homebrew users: brew install python-tk)"
  read -r -p "Press Enter to close."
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
  --osx-bundle-identifier de.itdummkopfen.slaxxdownload \
  --collect-submodules yt_dlp --collect-all imageio_ffmpeg --add-data "assets:assets" --icon packaging/icon.icns "${EXTRA[@]}" slaxxdownload.py

ditto -c -k --keepParent "dist/SlaxxDOWNLOAD.app" "dist/SlaxxDOWNLOAD-0.1a-macOS.zip"

echo
echo "Done! The app is in: dist/SlaxxDOWNLOAD.app"
echo "Zip for passing on:  dist/SlaxxDOWNLOAD-0.1a-macOS.zip"
echo "First start: right-click the app > Open (it is not signed by Apple)."
read -r -p "Press Enter to close."
