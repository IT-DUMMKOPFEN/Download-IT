"""Live streams that send picture and sound as two separate streams.

Usage: python test_live_split.py <ffmpeg-for-the-app> <full-ffmpeg-to-make-test-video>

The fake sound stream starts one piece (2 s) EARLIER than the picture, so the
result must show the sound starting 2 s before the picture – that proves they
were joined in sync and not simply both from 0. Tested with sound as MPEG-TS
and as "packed AAC" with ID3 timestamps (both are common).
"""
import contextlib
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
except ImportError:
    tk = types.ModuleType("tkinter")
    for sub in ("ttk", "filedialog", "messagebox"):
        setattr(tk, sub, types.ModuleType("tkinter." + sub))
        sys.modules["tkinter." + sub] = getattr(tk, sub)
    sys.modules["tkinter"] = tk
import youtube_downloader as app  # noqa: E402

app_ffmpeg, full_ffmpeg = sys.argv[1], sys.argv[2]
ffprobe = os.path.join(os.path.dirname(app_ffmpeg), "ffprobe" + (".exe" if os.name == "nt" else ""))
SEG, COUNT = 2.0, 8

if app.yt_dlp is None:
    # no yt-dlp here: give the app a tiny stand-in for its networking
    class _Resp:
        def __init__(self, url):
            self.r = urllib.request.urlopen(url, timeout=10)

        def __enter__(self):
            return self.r

        def __exit__(self, *a):
            self.r.close()

    class _YDL:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def urlopen(self, url):
            return _Resp(url)

    app.yt_dlp = types.SimpleNamespace(YoutubeDL=_YDL)
    app.YtRequest = lambda url, headers=None: url
    print("networking: stand-in (urllib)")
else:
    print("networking: yt-dlp", app.yt_dlp.version.__version__)


def run(*args, capture=False):
    r = subprocess.run(args, check=True, capture_output=True, text=True)
    return r.stdout


def id3_priv(pts90k):
    owner = b"com.apple.streaming.transportStreamTimestamp\x00"
    payload = owner + (pts90k & ((1 << 33) - 1)).to_bytes(8, "big")
    def synchsafe(n):
        return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])
    frame = b"PRIV" + synchsafe(len(payload)) + b"\x00\x00" + payload
    return b"ID3\x04\x00\x00" + synchsafe(len(frame)) + frame


def make_media(folder):
    src = ["-f", "lavfi", "-i", f"testsrc=size=320x240:rate=25:duration={SEG * COUNT}",
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={SEG * COUNT}"]
    run(full_ffmpeg, "-y", "-loglevel", "error", *src, "-map", "0:v", "-c:v", "libx264", "-bf", "0",
        "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-pix_fmt", "yuv420p",
        "-f", "segment", "-segment_time", str(SEG), "-segment_format", "mpegts",
        os.path.join(folder, "v%d.ts"))
    run(full_ffmpeg, "-y", "-loglevel", "error", *src, "-map", "1:a", "-c:a", "aac",
        "-f", "segment", "-segment_time", str(SEG), "-segment_format", "mpegts",
        os.path.join(folder, "a%d.ts"))
    for i in range(COUNT):           # the same sound as packed AAC with an ID3 timestamp
        ts = os.path.join(folder, f"a{i}.ts")
        start = float(run(ffprobe, "-v", "error", "-show_entries",
                          "format=start_time", "-of", "csv=p=0", ts).strip())
        aac = os.path.join(folder, f"p{i}.raw")
        run(full_ffmpeg, "-y", "-loglevel", "error", "-i", ts, "-c", "copy", "-f", "adts", aac)
        with open(aac, "rb") as fh:
            raw = fh.read()
        with open(os.path.join(folder, f"p{i}.aac"), "wb") as fh:
            fh.write(id3_priv(round(start * 90000)) + raw)


def serve(folder, sound_prefix, sound_ext):
    t0 = time.time() + 3       # nothing changes for 3 s, so both start from the same snapshot

    def playlist(prefix, ext, available):
        first = max(0, available - 4)
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", f"#EXT-X-TARGETDURATION:{int(SEG)}",
                 f"#EXT-X-MEDIA-SEQUENCE:{first}"]
        for i in range(first, available):
            lines += [f"#EXTINF:{SEG:.3f},", f"{prefix}{i}.{ext}"]
        if available == COUNT:
            lines.append("#EXT-X-ENDLIST")
        return "\n".join(lines) + "\n"

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            grown = max(0, int(time.time() - t0))
            name = self.path.split("?")[0].lstrip("/")
            if name == "video.m3u8":
                body = playlist("v", "ts", min(COUNT, 4 + grown)).encode()
            elif name == "sound.m3u8":
                body = playlist(sound_prefix, sound_ext, min(COUNT, 3 + grown)).encode()
            else:
                with open(os.path.join(folder, name), "rb") as fh:
                    body = fh.read()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def starts(path):
    out = run(ffprobe, "-v", "error", "-show_entries", "stream=codec_type,start_time",
              "-of", "csv=p=0", path)
    res = {}
    for line in out.split():
        kind, start = line.split(",")
        res[kind] = float(start)
    return res


with tempfile.TemporaryDirectory() as tmp:
    make_media(tmp)
    for label, prefix, ext in (("sound as MPEG-TS", "a", "ts"), ("sound as packed AAC + ID3", "p", "aac")):
        httpd = serve(tmp, prefix, ext)
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        info = {"title": "Split live", "live_status": "is_live", "formats": [
            {"format_id": "v720", "protocol": "m3u8_native", "url": base + "/video.m3u8", "ext": "mp4",
             "vcodec": "avc1.64001f", "acodec": "none", "height": 720, "width": 1280, "tbr": 2000},
            {"format_id": "audio-en", "protocol": "m3u8_native", "url": base + "/sound.m3u8",
             "ext": "mp4", "vcodec": "none", "language": "en"}]}
        assert app.live_has_separate_sound(info)
        choice = app.build_live_choices(info)[0]
        assert choice["audio_fmt"]["format_id"] == "audio-en" and "separate sound" in choice["label"]
        statuses = []
        target = os.path.join(tmp, f"rec-{prefix}.mp4")
        final, note = app.record_live(choice, target, threading.Event(), statuses.append)
        s = starts(final)
        offset = s["video"] - s["audio"]
        dur = float(run(ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                        final))
        print(f"{label:<26} -> streams {sorted(s)}, sound starts {offset:.2f} s before picture, "
              f"{dur:.1f} s, note: {note!r}")
        print("   last status:", statuses[-2] if len(statuses) > 1 else statuses)
        assert sorted(s) == ["audio", "video"], s
        assert 1.8 < offset < 2.3, offset                  # in sync (sound began one piece earlier)
        assert "no sound" not in note
        assert not [f for f in os.listdir(tmp) if f.endswith(".part")]
        httpd.shutdown()

    # a stream without any sound -> the recording says so
    httpd = serve(tmp, "a", "ts")
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    info = {"title": "Silent", "live_status": "is_live", "formats": [
        {"format_id": "v", "protocol": "m3u8_native", "url": base + "/video.m3u8", "ext": "mp4",
         "vcodec": "avc1", "acodec": "none", "height": 720}]}
    choice = app.build_live_choices(info)[0]
    assert "audio_fmt" not in choice and not app.live_has_separate_sound(info)
    final, note = app.record_live(choice, os.path.join(tmp, "silent.mp4"), threading.Event(), lambda m: None)
    print("silent stream ->", repr(note))
    assert "no sound" in note
    httpd.shutdown()

print("separate sound OK")
