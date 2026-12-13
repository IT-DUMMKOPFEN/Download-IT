"""SlaxxDOWNLOAD tries other ways when one fails – tested with fake websites.

Usage: python test_methods.py <full-ffmpeg-to-make-test-files>

1. A page whose video is only mentioned in a data attribute and a JSON
   setting -> found by the page scanner (or the generic page search).
2. A page with a video and a sound file -> both are listed.
3. A website that blocks everything that doesn't look like a real browser
   -> found and downloaded by "pretending to be a normal web browser".
4. A page that is open, but whose video file is blocked for non-browsers
   -> the first download fails and the retry succeeds.
"""
import functools
import http.server
import os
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
import slaxxdownload as app  # noqa: E402

assert app.yt_dlp is not None, "yt-dlp is needed for this test"
full = sys.argv[1]
ffmpeg = app.find_ffmpeg()
ffprobe = os.path.join(os.path.dirname(ffmpeg), "ffprobe" + (".exe" if os.name == "nt" else ""))
IMP = app.impersonation_available()
print("app ffmpeg:", ffmpeg, "| browser disguise available:", IMP)


def streams(path):
    out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "stream=codec_type",
                          "-of", "csv=p=0", path], capture_output=True, text=True, check=True).stdout
    return sorted(set(out.split()))


log = []

with tempfile.TemporaryDirectory() as tmp:
    www = os.path.join(tmp, "www")
    os.makedirs(os.path.join(www, "media"))
    src = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=3",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=3"]
    subprocess.run([full, "-y", "-loglevel", "error", *src, "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", os.path.join(www, "media", "clip.mp4")], check=True)
    subprocess.run([full, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=3",
                    "-c:a", "libmp3lame", os.path.join(www, "media", "talk.mp3")], check=True)

    pages = {
        "hidden.html": """<div id="p" data-stream-url="/media/clip.mp4"></div>
            <script>window.cfg = {"sources": [{"file": "\\/media\\/clip.mp4"}]};</script>""",
        "two.html": """<div data-video-src="/media/clip.mp4"></div>
            <p><a href="/media/talk.mp3">Download the talk</a></p>""",
        "browser-only.html": '<video controls src="/media/clip.mp4"></video>',
        "open-page.html": '<video controls src="/locked/clip.mp4"></video>',
    }
    for name, body in pages.items():
        with open(os.path.join(www, name), "w") as fh:
            fh.write(f"<html><head><title>Test {name}</title></head><body>{body}</body></html>")
    os.makedirs(os.path.join(www, "locked"))
    os.link(os.path.join(www, "media", "clip.mp4"), os.path.join(www, "locked", "clip.mp4"))

    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map,
                          ".mp4": "video/mp4", ".mp3": "audio/mpeg"}

        def log_message(self, *a):
            pass

        def looks_like_browser(self):
            return "sec-ch-ua" in {k.lower() for k in self.headers.keys()}

        def do_GET(self):
            browser = self.looks_like_browser()
            log.append((self.path.split("?")[0], browser))
            blocked = (self.path.startswith("/browser-only") or self.path.startswith("/locked"))
            if blocked and not browser:
                self.send_error(403, "Forbidden")
                return
            return super().do_GET()

        do_HEAD = do_GET

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=www))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    out = os.path.join(tmp, "out")
    os.makedirs(out)
    stop = threading.Event()

    def check(page):
        statuses = []
        info, note = app.fetch_info(base + "/" + page, on_status=statuses.append)
        return info, note, statuses

    def download(info, choice, name, retries=None):
        target = os.path.join(out, name + "." + choice["ext"])
        msgs = []
        path = app.run_download(choice.get("url") or info["webpage_url"], choice, target, stop,
                                lambda pct, m: msgs.append(m), None, info.get("_slaxx_method"))
        if retries is not None:
            retries.extend(m for m in msgs if m.startswith("That didn't work"))
        return path

    # 1. hidden video
    info, note, statuses = check("hidden.html")
    choices = app.build_choices(info)
    print(f"1 hidden.html      found by '{info['_slaxx_method_name']}', tried: {statuses}")
    assert info["_slaxx_method"] in ("generic", "scan"), info["_slaxx_method"]
    path = download(info, choices[0], "hidden")
    assert streams(path) == ["audio", "video"], path
    print("  ->", os.path.basename(path), streams(path))

    # 2. two files on one page
    info, note, statuses = check("two.html")
    choices = app.build_choices(info)
    print(f"2 two.html         found by '{info['_slaxx_method_name']}', note: {note!r}")
    print("  choices:", [c["label"] for c in choices])
    if info["_slaxx_method"] == "scan":
        assert "2 videos" in note and any(c["label"].startswith("#2") for c in choices)
        mp3 = [c for c in choices if c["label"].startswith("#2")][0]
        path = download(info, mp3, "talk")
        assert streams(path) == ["audio"]
        print("  ->", os.path.basename(path), streams(path))

    # 3. a website that only answers real browsers
    if IMP:
        info, note, statuses = check("browser-only.html")
        print(f"3 browser-only     found by '{info['_slaxx_method_name']}', tried: {statuses}")
        assert info["_slaxx_method"] == "browser", info["_slaxx_method"]
        path = download(info, app.build_choices(info)[0], "browser")
        assert streams(path) == ["audio", "video"]
        print("  ->", os.path.basename(path), streams(path))

        # 4. open page, blocked video file -> retry succeeds
        info, note, statuses = check("open-page.html")
        retries = []
        path = download(info, app.build_choices(info)[0], "retry", retries)
        print(f"4 open-page.html   found by '{info['_slaxx_method_name']}', download retries: {retries}")
        assert info["_slaxx_method"] == "standard" and retries and streams(path) == ["audio", "video"]
        print("  ->", os.path.basename(path), streams(path))
    else:
        print("3/4 skipped: curl_cffi not installed")

    # 5. still nothing -> one clear message after all methods
    with open(os.path.join(www, "empty.html"), "w") as fh:
        fh.write("<html><head><title>Empty</title></head><body>No video.</body></html>")
    try:
        check("empty.html")
        raise AssertionError("should fail")
    except app.UserError as exc:
        print("5 empty.html      ->", str(exc).splitlines()[0])
        assert "No video was found" in str(exc)
    httpd.shutdown()

print("fallback methods OK")
