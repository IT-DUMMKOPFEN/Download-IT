@echo off
rem SlaxxDOWNLOAD 0.1a by IT-Dummkopfen - Windows build (double-click me)
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
  echo Python with Tkinter was not found.
  echo Please install Python 3 from https://www.python.org/downloads/
  echo and tick "Add python.exe to PATH" during setup.
  pause
  exit /b 1
)

echo Creating build environment...
%PY% -m venv .venv || (pause & exit /b 1)
call .venv\Scripts\activate.bat

python -m pip install --upgrade pip
pip install --upgrade "yt-dlp[default,curl-cffi]" imageio-ffmpeg pyinstaller || (pause & exit /b 1)
pip install --upgrade deno || echo Note: Deno could not be installed - YouTube may offer fewer qualities.

set "EXTRA="
python -c "import deno" >nul 2>nul && set "EXTRA=%EXTRA% --collect-all deno"
python -c "import yt_dlp_ejs" >nul 2>nul && set "EXTRA=%EXTRA% --collect-all yt_dlp_ejs"

echo Building...
pyinstaller --noconfirm --clean --windowed --onedir --name "SlaxxDOWNLOAD" ^
  --collect-submodules yt_dlp --collect-all imageio_ffmpeg --add-data "assets;assets" --icon packaging\icon.ico %EXTRA% slaxxdownload.py || (pause & exit /b 1)

echo.
echo Done! The program is in:  dist\SlaxxDOWNLOAD\SlaxxDOWNLOAD.exe
echo (Pass on the whole "SlaxxDOWNLOAD" folder, not just the .exe.)
pause
