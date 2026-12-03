"""Tests the live-stream recorder against a fake live stream on localhost.

Usage: python test_live.py <ffmpeg-for-the-app> <full-ffmpeg-to-make-test-video>

A local web server pretends to be a live stream: every second a new 2-second
piece appears in the playlist (like YouTube's live HLS). We record, press
"Stop" after a few seconds, and check that a playable MP4 / MP3 comes out.
A second run lets the stream end on its own (#EXT-X-ENDLIST).
"""
import http.server
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
try:
    import tkinter  # noqa: F401
except ImportError:  # headless test machine: the GUI part is not needed here
    tk = types.ModuleType("tkinter")
    for sub in ("ttk", "filedialog", "messagebox"):
        setattr(tk, sub, types.ModuleType("tkinter." + sub))
        sys.modules["tkinter." + sub] = getattr(tk, sub)
    sys.modules["tkinter"] = tk
import youtube_downloader as app  # noqa: E402

app_ffmpeg, full_ffmpeg = sys.argv[1], sys.argv[2]
SEG = 2.0
COUNT = 10


def probe_duration(path):
    ffprobe = os.path.join(os.path.dirname(app_ffmpeg), "ffprobe" + (".exe" if os.name == "nt" else ""))
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type",
                          "-of", "default=nw=1", path], capture_output=True, text=True, check=True).stdout
    dur = float([l for l in out.splitlines() if l.startswith("duration=")][0].split("=")[1])
    kinds = sorted(l.split("=")[1] for l in out.splitlines() if l.startswith("codec_type="))
    return dur, kinds


def make_segments(folder):
    subprocess.run([full_ffmpeg, "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"testsrc=size=320x240:rate=25:duration={SEG * COUNT}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={SEG * COUNT}",
                    "-c:v", "libx264", "-g", "50", "-keyint_min", "50", "-sc_threshold", "0",
                    "-pix_fmt", "yuv420p", "-c:a", "aac",
                    "-f", "segment", "-segment_time", str(SEG), "-segment_format", "mpegts",
                    os.path.join(folder, "seg%d.ts")], check=True)


class FakeLive:
    def __init__(self, folder, end_after_all=False, encrypted=False):
        self.folder, self.end_after_all, self.t0 = folder, end_after_all, time.time()
        self.encrypted = encrypted

    def playlist(self):
        available = min(COUNT, 3 + int(time.time() - self.t0))   # one new piece per second
        first = max(0, available - 4)                              # sliding window of 4
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{int(SEG)}",
                 f"#EXT-X-MEDIA-SEQUENCE:{first}"]
        if self.encrypted:      # no IV given: the sequence number is the IV
            lines.append('#EXT-X-KEY:METHOD=AES-128,URI="key.bin"')
        prefix = "enc" if self.encrypted else "seg"
        for i in range(first, available):
            lines += [f"#EXTINF:{SEG:.3f},", f"{prefix}{i}.ts?sq={i}"]
        if self.end_after_all and available == COUNT:
            lines.append("#EXT-X-ENDLIST")
        return "\n".join(lines) + "\n"


def serve(folder, live):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path = self.path.split("?")[0].lstrip("/")
            if path == "master.m3u8":
                body = (b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=500000\nlow.m3u8\n"
                        b"#EXT-X-STREAM-INF:BANDWIDTH=900000\nlive.m3u8\n")
            elif path in ("live.m3u8", "low.m3u8"):
                body = live.playlist().encode()
            else:
                try:
                    with open(os.path.join(folder, os.path.basename(path)), "rb") as fh:
                        body = fh.read()
                except OSError:
                    self.send_response(404)
                    self.end_headers()
                    return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


if app.yt_dlp is not None:
    # exactly the way the app fetches: through yt-dlp's own networking
    _ydl = app.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})

    def fetch(url):
        with _ydl.urlopen(app.YtRequest(url, headers={"User-Agent": "test"})) as resp:
            return resp.read()
    print("fetching through yt-dlp", app.yt_dlp.version.__version__)
else:
    def fetch(url):
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.read()


with tempfile.TemporaryDirectory() as tmp:
    make_segments(tmp)

    # 1. Start, press Stop after ~4 s, save as MP4 and as MP3 ---------------
    live = FakeLive(tmp)
    httpd = serve(tmp, live)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    stop = threading.Event()
    reports = []
    threading.Timer(4.5, stop.set).start()
    part = os.path.join(tmp, "rec.part")
    result = app.record_hls(fetch, base + "/master.m3u8", part, stop,
                            lambda s, b: reports.append((s, b)))
    assert result == "stopped", result
    seconds, written = reports[-1]
    print(f"stopped: {seconds:.0f}s recorded, {written} bytes, {len(reports)} pieces")
    assert len(reports) >= 5, reports          # 3 at the live edge + new ones while running

    import shutil
    shutil.copy(part, part + ".copy")
    mp4 = app.finalize_recording(app_ffmpeg, part, os.path.join(tmp, "rec.mp4"), mp3=False)
    dur, kinds = probe_duration(mp4)
    print("mp4:", round(dur, 1), "s", kinds)
    assert kinds == ["audio", "video"] and abs(dur - seconds) < 2.5, (dur, seconds, kinds)
    assert not os.path.exists(part)

    mp3 = app.finalize_recording(app_ffmpeg, part + ".copy", os.path.join(tmp, "rec.mp3"), mp3=True)
    dur3, kinds3 = probe_duration(mp3)
    print("mp3:", round(dur3, 1), "s", kinds3)
    assert kinds3 == ["audio"] and dur3 > 4

    # pieces must be in order and without gaps: one per sequence number
    assert [round(s / SEG) for s, _ in reports] == list(range(1, len(reports) + 1))
    httpd.shutdown()

    # 2. The stream ends by itself ------------------------------------------
    live = FakeLive(tmp, end_after_all=True)
    httpd = serve(tmp, live)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    reports = []
    result = app.record_hls(fetch, base + "/live.m3u8", part, threading.Event(),
                            lambda s, b: reports.append((s, b)))
    assert result == "ended", result
    mp4 = app.finalize_recording(app_ffmpeg, part, os.path.join(tmp, "ended.mp4"), mp3=False)
    dur, kinds = probe_duration(mp4)
    print("ended:", round(dur, 1), "s", kinds, len(reports), "pieces")
    assert kinds == ["audio", "video"] and len(reports) >= COUNT - 4
    httpd.shutdown()

    # 2b. AES-128 encrypted live stream (needs yt-dlp's AES code) -----------
    if app.yt_dlp is not None:
        from Cryptodome.Cipher import AES
        key = os.urandom(16)
        with open(os.path.join(tmp, "key.bin"), "wb") as fh:
            fh.write(key)
        for i in range(COUNT):
            with open(os.path.join(tmp, f"seg{i}.ts"), "rb") as fh:
                plain = fh.read()
            pad = 16 - len(plain) % 16
            enc = AES.new(key, AES.MODE_CBC, i.to_bytes(16, "big")).encrypt(plain + bytes([pad]) * pad)
            with open(os.path.join(tmp, f"enc{i}.ts"), "wb") as fh:
                fh.write(enc)
        live = FakeLive(tmp, end_after_all=True, encrypted=True)
        httpd = serve(tmp, live)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        reports = []
        result = app.record_hls(fetch, base + "/live.m3u8", part, threading.Event(),
                                lambda s, b: reports.append((s, b)))
        mp4 = app.finalize_recording(app_ffmpeg, part, os.path.join(tmp, "enc.mp4"), mp3=False)
        dur, kinds = probe_duration(mp4)
        print("encrypted:", result, round(dur, 1), "s", kinds, len(reports), "pieces")
        assert result == "ended" and kinds == ["audio", "video"] and dur > 10
        httpd.shutdown()

    # 3. Nothing reachable -> clear error, no file left behind --------------
    try:
        app.record_hls(fetch, "http://127.0.0.1:9/none.m3u8", part, threading.Event(),
                       lambda s, b: None, max_failures=2)
        raise AssertionError("should have failed")
    except AssertionError:
        raise
    except Exception as exc:
        print("unreachable ->", type(exc).__name__)

print("live recording OK")
