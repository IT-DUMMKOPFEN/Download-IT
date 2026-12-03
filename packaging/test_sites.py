"""Downloads from fake websites on localhost, the way the app does it.

Usage: python test_sites.py <full-ffmpeg-to-make-test-files>

Needs yt-dlp installed. The app's own (bundled or system) FFmpeg is used for
the downloads; the full FFmpeg only creates the test videos.
"""
import functools
import http.server
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import types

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

assert app.yt_dlp is not None, "yt-dlp is needed for this test"
full = sys.argv[1]
ffmpeg = app.find_ffmpeg()
ffprobe = os.path.join(os.path.dirname(ffmpeg), "ffprobe" + (".exe" if os.name == "nt" else ""))
print("app ffmpeg:", ffmpeg)


def run(*args):
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def streams(path):
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    return sorted(set(out.split()))


SRC = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=4",
       "-f", "lavfi", "-i", "sine=frequency=440:duration=4"]

with tempfile.TemporaryDirectory() as tmp:
    www = os.path.join(tmp, "www")
    os.makedirs(www)

    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                          ".flv": "video/x-flv", ".m3u8": "application/vnd.apple.mpegurl",
                          ".ts": "video/mp2t", ".webm": "video/webm", ".mp4": "video/mp4"}

        def log_message(self, *a):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=www))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    # --- test media -------------------------------------------------------
    run(full, "-y", "-loglevel", "error", *SRC, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        os.path.join(www, "clip.mp4"))
    run(full, "-y", "-loglevel", "error", *SRC, "-c:v", "libvpx-vp9", "-b:v", "200k", "-c:a", "libopus",
        os.path.join(www, "clip.webm"))
    run(full, "-y", "-loglevel", "error", *SRC, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-f", "flv", os.path.join(www, "clip.flv"))
    with open(os.path.join(www, "key.bin"), "wb") as fh:
        fh.write(secrets.token_bytes(16))
    with open(os.path.join(tmp, "keyinfo"), "w") as fh:
        fh.write(f"{base}/key.bin\n{os.path.join(www, 'key.bin')}\n")
    run(full, "-y", "-loglevel", "error", *SRC, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-f", "hls", "-hls_time", "1", "-hls_playlist_type", "vod",
        "-hls_key_info_file", os.path.join(tmp, "keyinfo"),
        "-hls_segment_filename", os.path.join(www, "enc_%d.ts"), os.path.join(www, "vod.m3u8"))
    assert "AES-128" in open(os.path.join(www, "vod.m3u8")).read()

    pages = {
        "video.html": '<video controls src="clip.mp4"></video>',
        "two.html": '<video controls src="clip.mp4"></video><video controls src="clip.webm"></video>',
        "hls.html": '<video controls><source src="vod.m3u8" type="application/x-mpegURL"></video>',
        "nothing.html": "<p>Just text, no video here.</p>",
    }
    for name, body in pages.items():
        with open(os.path.join(www, name), "w") as fh:
            fh.write(f"<html><head><title>Page {name}</title></head><body>{body}</body></html>")

    out = os.path.join(tmp, "out")
    os.makedirs(out)
    stop = threading.Event()

    def download(url, pick=None, mp3=False, all_streams=False):
        info, note = app.fetch_info(app.normalize_url(url))
        choices = app.build_all_choices(info) if all_streams else app.build_choices(info)
        assert choices, (url, info.get("formats"))
        if mp3:
            choice = next(c for c in choices if c["kind"] == "audio")
        else:
            choice = choices[app.default_pick(choices) if pick is None else pick]
        target = os.path.join(out, app.safe_filename(info.get("title")) + "." + choice["ext"])
        path = app.run_download(info.get("webpage_url") or url, choice, target, stop, lambda *a: None)
        kinds = streams(path)
        print(f"{url.rsplit('/', 1)[1]:<12} '{info.get('title')}' -> {os.path.basename(path)} {kinds}"
              + (f"  note: {note}" if note else ""))
        print("             choices:", [c["label"] for c in choices])
        return path, kinds, note, info

    # 1. a page with one video
    path, kinds, note, info = download(base + "/video.html")
    assert kinds == ["audio", "video"] and not note

    # 2. the same page, sound only as MP3
    path, kinds, _, _ = download(base + "/video.html", mp3=True)
    assert path.endswith(".mp3") and kinds == ["audio"]

    # 3. a page with two videos -> first one, with a note
    path, kinds, note, _ = download(base + "/two.html")
    assert "several videos" in note and kinds == ["audio", "video"]

    # 4. encrypted HLS (AES-128), fixed up into MP4 by the app's FFmpeg
    path, kinds, _, info = download(base + "/hls.html")
    assert kinds == ["audio", "video"]
    assert path.endswith(".mp4"), path

    # 5. a direct link to an FLV file, typed without https://
    path, kinds, _, _ = download(base.replace("http://", "") + "/clip.flv")
    assert "video" in kinds

    # 6. every stream view on the WebM page
    path, kinds, _, _ = download(base + "/two.html", all_streams=True, pick=0)
    assert "video" in kinds

    # 7. no video on the page -> a clear message
    try:
        app.fetch_info(base + "/nothing.html")
        raise AssertionError("should have failed")
    except app.UserError as exc:
        print("nothing.html ->", str(exc).splitlines()[0])
        assert "No video was found" in str(exc)

    # 8. an address that doesn't exist -> a clear message
    try:
        app.fetch_info("https://this-site-does-not-exist.invalid/video")
        raise AssertionError("should have failed")
    except app.UserError as exc:
        print("bad host     ->", str(exc).splitlines()[0])
        assert "connection" in str(exc).lower() or "not found" in str(exc).lower(), str(exc)

    httpd.shutdown()

print("other websites OK")
