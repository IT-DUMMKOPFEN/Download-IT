<p align="center"><img src="assets/logo-256.png" width="180" alt="SlaxxDOWNLOAD"></p>

# SlaxxDOWNLOAD 0.1a

by **IT-Dummkopfen** – part of the Slaxx tools (formerly “YouTube Downloader”)

A deliberately simple video downloader for Windows, macOS and Linux –
for YouTube, many other websites and any page with a video on it.

1. Paste the link (or click **Paste**) – YouTube or any other page with a video
2. Click **Check video** – the app lists every available quality with its approximate size
3. Pick a quality (or **Audio only – MP3**)
4. Click **Download…**, choose where to save, done

**Show all streams** lists every single stream a website offers – each resolution,
frame rate and codec (H.264, VP9, AV1, HDR), every sound track (AAC, Opus, other
languages) with bitrate and size. Video-only streams get the best sound added
automatically (switch it off with **Add sound to video-only streams**).

**Live streams:** paste the link of a running live stream, pick a quality and
click **● Start recording**. Click **■ Stop recording** whenever you like – the
recording is saved as MP4 (or MP3 for sound only). If the stream ends by itself,
the recording is saved automatically. Recording starts at the current moment.
Some websites send picture and sound as two separate streams – the app notices
this when checking the link, records both and joins them in sync.

**Other websites:** thanks to yt-dlp the app knows well over a thousand video
websites (Vimeo, Dailymotion, Twitch, ARD/ZDF Mediathek, arte, X/Twitter,
Reddit, SoundCloud, Bandcamp, …) and looks for a video in any other page.
For websites that only show videos to logged-in users, log in there in your
browser and pick it under **Settings › Use login from browser** (Firefox works
best). Copy-protected (DRM) videos, e.g. from Netflix, can't be downloaded.

**If something doesn't work, SlaxxDOWNLOAD tries other ways by itself:**

1. the normal way (yt-dlp knows the website)
2. pretending to be a normal web browser (for websites that block programs)
3. other YouTube players (YouTube only)
4. looking for a video player in the page
5. its own page scanner: finds video and sound files mentioned anywhere in the
   page – `<video>` tags, links, player settings, data attributes, embedded
   players. If it finds several, all of them are listed.

Downloads that fail are retried the same way, if needed with a simpler format.
The status line shows which way is being tried.

Normal downloads can be stopped with **■ Cancel**. The app remembers the last
folder you saved to. Help › About shows the version.

## Download

Ready-made programs are on the [Releases page](../../releases):

| System | File |
|---|---|
| Windows | `SlaxxDOWNLOAD-0.1a-windows-x64.zip` |
| macOS (Apple Silicon) | `SlaxxDOWNLOAD-0.1a-macos-silicon.zip` |
| Linux (AppImage) | `SlaxxDOWNLOAD-0.1a-linux-x86_64.AppImage` |
| Linux (folder) | `SlaxxDOWNLOAD-0.1a-linux-x86_64.tar.xz` |

FFmpeg, Deno and curl_cffi are built in. Everything is built automatically by GitHub Actions,
including a tiny FFmpeg that only knows MP4, WebM and MP3 (see `packaging/build_ffmpeg.sh`).

## Building it yourself

Note: the local build scripts use the full FFmpeg from `imageio-ffmpeg`, so
their result is bigger than the official downloads.

Each program has to be built on the system it is meant for. Every build script
downloads what it needs (yt-dlp, FFmpeg, Deno, PyInstaller) into a local
`.venv` folder and puts the finished program into `dist/`.

| System  | What to do | Result |
|---------|-----------|--------|
| Windows | Install Python 3 from python.org ("Add to PATH"), then double-click `build_windows.bat` | `dist\SlaxxDOWNLOAD\SlaxxDOWNLOAD.exe` |
| macOS   | Install Python 3 from python.org, then double-click `build_macos.command` (first time: right-click › Open) | `dist/SlaxxDOWNLOAD.app` + zip |
| Linux   | `sudo apt install python3-tk python3-venv`, then `./build_linux.sh` | `dist/SlaxxDOWNLOAD/` + tar.gz |

FFmpeg and Deno are bundled into the program, so users don't install anything.

## Running without building

```
pip install "yt-dlp[default,curl-cffi]" imageio-ffmpeg deno
python3 slaxxdownload.py
```

## Good to know

- Websites change things regularly. When downloads stop working, rebuild the
  app – that pulls the newest yt-dlp.
- Deno is the JavaScript runtime yt-dlp needs for full YouTube support.
  Without it, fewer qualities may show up.
- Only download videos you made yourself or are allowed to download.
  Many websites' terms of service restrict downloading.

## License

MIT License – see [LICENSE](LICENSE). © 2026 IT-Dummkopfen
