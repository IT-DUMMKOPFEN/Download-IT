# YouTube Downloader 0.1a

by **IT-Dummkopfen**

A deliberately simple YouTube downloader for Windows, macOS and Linux.

1. Paste the YouTube link (or click **Paste**)
2. Click **Check video** – the app lists every available quality with its approximate size
3. Pick a quality (or **Audio only – MP3**)
4. Click **Download…**, choose where to save, done

**Show all streams** lists every single stream YouTube offers – each resolution,
frame rate and codec (H.264, VP9, AV1, HDR), every sound track (AAC, Opus, other
languages) with bitrate and size. Video-only streams get the best sound added
automatically (switch it off with **Add sound to video-only streams**).

**Live streams:** paste the link of a running live stream, pick a quality and
click **● Start recording**. Click **■ Stop recording** whenever you like – the
recording is saved as MP4 (or MP3 for sound only). If the stream ends by itself,
the recording is saved automatically. Recording starts at the current moment.

Normal downloads can be stopped with **■ Cancel**. The app remembers the last
folder you saved to. Help › About shows the version.

## Download

Ready-made programs are on the [Releases page](../../releases):

| System | File |
|---|---|
| Windows | `YouTube-Downloader-0.1a-windows-x64.zip` |
| macOS (Apple Silicon) | `YouTube-Downloader-0.1a-macos-silicon.zip` |
| Linux (AppImage) | `YouTube-Downloader-0.1a-linux-x86_64.AppImage` |
| Linux (folder) | `YouTube-Downloader-0.1a-linux-x86_64.tar.xz` |

FFmpeg and Deno are built in. Everything is built automatically by GitHub Actions,
including a tiny FFmpeg that only knows MP4, WebM and MP3 (see `packaging/build_ffmpeg.sh`).

## Building it yourself

Note: the local build scripts use the full FFmpeg from `imageio-ffmpeg`, so
their result is bigger than the official downloads.

Each program has to be built on the system it is meant for. Every build script
downloads what it needs (yt-dlp, FFmpeg, Deno, PyInstaller) into a local
`.venv` folder and puts the finished program into `dist/`.

| System  | What to do | Result |
|---------|-----------|--------|
| Windows | Install Python 3 from python.org ("Add to PATH"), then double-click `build_windows.bat` | `dist\YouTube-Downloader\YouTube-Downloader.exe` |
| macOS   | Install Python 3 from python.org, then double-click `build_macos.command` (first time: right-click › Open) | `dist/YouTube-Downloader.app` + zip |
| Linux   | `sudo apt install python3-tk python3-venv`, then `./build_linux.sh` | `dist/YouTube-Downloader/` + tar.gz |

FFmpeg and Deno are bundled into the program, so users don't install anything.

## Running without building

```
pip install "yt-dlp[default]" imageio-ffmpeg deno
python3 youtube_downloader.py
```

## Good to know

- YouTube changes things regularly. When downloads stop working, rebuild the
  app – that pulls the newest yt-dlp.
- Deno is the JavaScript runtime yt-dlp needs for full YouTube support.
  Without it, fewer qualities may show up.
- Only download videos you made yourself or are allowed to download.
  YouTube's terms of service restrict downloading.

## License

MIT License – see [LICENSE](LICENSE). © 2026 IT-Dummkopfen
