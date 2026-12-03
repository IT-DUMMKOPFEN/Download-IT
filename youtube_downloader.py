#!/usr/bin/env python3
"""
YouTube Downloader 0.1a
by IT-Dummkopfen

A deliberately simple YouTube downloader:
  1. paste a link, 2. check the video, 3. pick a quality (or any single stream),
  4. choose where to save.
Live streams can be recorded with a Start and a Stop button.

Powered by yt-dlp (downloading), FFmpeg (joining video + audio / MP3) and Deno.
"""

import glob
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from urllib.parse import urljoin

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "YouTube Downloader"
VERSION = "0.1a"
AUTHOR = "IT-Dummkopfen"
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".itd_youtube_downloader.json")

# Windowed builds (PyInstaller --windowed) have no console; give libraries a
# harmless place to write so nothing crashes.
if sys.stdout is None:
    sys.stdout = io.StringIO()
if sys.stderr is None:
    sys.stderr = io.StringIO()

try:
    import yt_dlp
    from yt_dlp.networking import Request as YtRequest
    from yt_dlp.utils import DownloadCancelled
except ImportError:  # handled nicely in the GUI
    yt_dlp = None
    YtRequest = None

    class DownloadCancelled(Exception):
        pass


# --------------------------------------------------------------------------
# Helpers: finding the bundled tools
# --------------------------------------------------------------------------

def _make_executable(path):
    """Bundled binaries can lose their exec bit on macOS/Linux; restore it."""
    try:
        if path and os.name != "nt" and not os.access(path, os.X_OK):
            os.chmod(path, os.stat(path).st_mode | 0o755)
    except OSError:
        pass
    return path


def _bundle_dirs():
    return [d for d in (getattr(sys, "_MEIPASS", None),
                        os.path.dirname(os.path.abspath(sys.executable)),
                        os.path.dirname(os.path.abspath(__file__))) if d]


def find_ffmpeg():
    """The small FFmpeg bundled with the app first, then an installed one."""
    exe = ".exe" if os.name == "nt" else ""
    for base in _bundle_dirs():
        candidate = os.path.join(base, "ffmpeg_bin", "ffmpeg" + exe)
        if os.path.isfile(candidate):
            _make_executable(os.path.join(base, "ffmpeg_bin", "ffprobe" + exe))
            return _make_executable(candidate)
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg
        return _make_executable(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        return None


def find_deno():
    """Deno is the JavaScript runtime yt-dlp needs for full YouTube support."""
    names = ("deno.exe", "deno") if os.name == "nt" else ("deno",)
    # 1. the copy bundled into the packaged app
    for base in _bundle_dirs():
        for name in names:
            candidate = os.path.join(base, "deno_bin", name)
            if os.path.isfile(candidate):
                return _make_executable(candidate)
    # 2. an installed Deno
    path = shutil.which("deno")
    if path:
        return path
    # 3. the pip package "deno"
    try:
        import deno as deno_pkg
        base = os.path.dirname(os.path.abspath(deno_pkg.__file__))
        for root, _dirs, files in os.walk(base):
            for name in ("deno.exe", "deno"):
                if name in files:
                    return _make_executable(os.path.join(root, name))
    except Exception:
        pass
    return None


class _QuietLogger:
    """Collects yt-dlp messages instead of printing them."""

    def __init__(self):
        self.last_error = ""

    def debug(self, msg):
        pass

    def info(self, msg):
        pass

    def warning(self, msg):
        pass

    def error(self, msg):
        self.last_error = str(msg)


def base_options(logger):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,      # a playlist link downloads just the one video
        "logger": logger,
    }
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        folder = os.path.dirname(ffmpeg)
        has_probe = any(os.path.isfile(os.path.join(folder, n)) for n in ("ffprobe", "ffprobe.exe"))
        # a folder lets yt-dlp find ffmpeg *and* ffprobe
        opts["ffmpeg_location"] = folder if has_probe else ffmpeg
    deno = find_deno()
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    return opts


# --------------------------------------------------------------------------
# Helpers: turning yt-dlp data into choices
# --------------------------------------------------------------------------

QUALITY_NAMES = {4320: "8K", 2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD"}

VIDEO_CODECS = (("avc", "H.264"), ("hev", "H.265"), ("hvc", "H.265"), ("vp09", "VP9"),
                ("vp9", "VP9"), ("vp8", "VP8"), ("av01", "AV1"), ("av1", "AV1"))
AUDIO_CODECS = (("mp4a", "AAC"), ("aac", "AAC"), ("opus", "Opus"), ("vorbis", "Vorbis"),
                ("mp3", "MP3"), ("ac-3", "AC-3"), ("ec-3", "E-AC-3"), ("flac", "FLAC"))


def human_size(num_bytes):
    if not num_bytes:
        return "size unknown"
    for unit in ("bytes", "KB", "MB", "GB"):
        if num_bytes < 1024 or unit == "GB":
            if unit in ("bytes", "KB"):
                return f"~{num_bytes:.0f} {unit}"
            return f"~{num_bytes:.1f} {unit}" if num_bytes < 10 else f"~{num_bytes:.0f} {unit}"
        num_bytes /= 1024
    return "size unknown"


def human_duration(seconds):
    if not seconds:
        return ""
    seconds = int(seconds)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _size_of(fmt):
    if not fmt:
        return 0
    return fmt.get("filesize") or fmt.get("filesize_approx") or 0


def _has_video(f):
    return f.get("vcodec") not in (None, "none")


def _has_audio(f):
    return f.get("acodec") not in (None, "none")


def _codec_name(raw, table):
    raw = (raw or "").lower()
    for key, name in table:
        if raw.startswith(key):
            return name
    return raw.split(".")[0].upper() if raw and raw != "none" else "?"


def _usable(f):
    """Real media streams only (no storyboards / thumbnails)."""
    if f.get("ext") == "mhtml" or "storyboard" in (f.get("format_note") or "").lower():
        return False
    if not _has_video(f) and not _has_audio(f):
        # some sites don't say; keep it if it has a resolution or bitrate
        return bool(f.get("height") or f.get("tbr"))
    return True


def _is_live(info):
    return info.get("live_status") == "is_live" or bool(info.get("is_live"))


def _is_hls(f):
    return (f.get("protocol") or "").startswith("m3u8")


def _quality_name(f):
    width, height = f.get("width"), f.get("height") or 0
    label_px = min(width, height) if width and height else height   # vertical videos
    fps = f.get("fps") or 0
    name = f"{label_px}p" + ("60" if fps >= 50 else "")
    return name, QUALITY_NAMES.get(label_px)


def _best_audio(formats):
    audio_only = [f for f in formats if _usable(f) and not _has_video(f) and _has_audio(f)]
    return max(audio_only,
               key=lambda f: (f.get("language_preference") or 0, f.get("ext") == "m4a",
                              f.get("abr") or 0),
               default=None)


def build_choices(info):
    """The simple list: one entry per resolution plus MP3.

    Each choice is a dict: label, selector, kind ('video'/'audio'), ext.
    """
    if _is_live(info):
        return build_live_choices(info, all_streams=False)
    formats = [f for f in (info.get("formats") or []) if _usable(f)]
    best_audio = _best_audio(formats)

    # one representative format per height (prefer MP4, then higher bitrate)
    by_height = {}
    for f in formats:
        height = f.get("height")
        if not height or not _has_video(f):
            continue
        current = by_height.get(height)
        key = (f.get("ext") == "mp4", f.get("tbr") or 0)
        if current is None or key > (current.get("ext") == "mp4", current.get("tbr") or 0):
            by_height[height] = f

    choices = []
    for height in sorted(by_height, reverse=True):
        f = by_height[height]
        name, nice = _quality_name(f)
        if nice:
            name += f"  ({nice})"
        total = _size_of(f)
        if not _has_audio(f):
            total += _size_of(best_audio)
        choices.append({
            "label": f"Video {name}  –  MP4  –  {human_size(total)}",
            "selector": (f"bv*[height={height}][ext=mp4]+ba[ext=m4a]/"
                         f"bv*[height={height}]+ba/b[height={height}]"),
            "kind": "video",
            "ext": "mp4",
            "height": height,
        })

    if best_audio or choices:
        choices.append({
            "label": f"Audio only  –  MP3  –  {human_size(_size_of(best_audio))}",
            "selector": "ba/b",
            "kind": "audio",
            "ext": "mp3",
        })
    return choices


def describe_stream(f, add_sound=False):
    """One fixed-width line describing a single stream."""
    has_v, has_a = _has_video(f), _has_audio(f)
    ext = "MP4" if add_sound else (f.get("ext") or "?").upper()
    size = human_size(_size_of(f)).replace("size unknown", "?")
    fid = f"[{f.get('format_id')}]"
    lang = f.get("language") or ""
    note = (f.get("format_note") or "")
    if "original" in note.lower():
        lang = f"{lang} original".strip()

    if has_v:
        name, _nice = _quality_name(f)
        fps = f.get("fps")
        if fps and fps not in (25, 30, 24, 50, 60):
            name += f" {fps:g}fps"
        if (f.get("dynamic_range") or "SDR") != "SDR":
            name += " HDR"
        vcodec = _codec_name(f.get("vcodec"), VIDEO_CODECS)
        if has_a:
            what = f"+ {_codec_name(f.get('acodec'), AUDIO_CODECS)} sound"
        elif add_sound:
            what = "+ best sound"
        else:
            what = "video only"
        rate = f.get("vbr") or f.get("tbr")
        rate_s = f"{rate / 1000:.1f} Mbit/s" if rate else ""
        text = f"{name:<12} {vcodec:<6} {what:<14} {ext:<5} {rate_s:>11}  {size:>9}"
    else:
        acodec = _codec_name(f.get("acodec"), AUDIO_CODECS)
        rate = f.get("abr") or f.get("tbr")
        rate_s = f"{rate:.0f} kbit/s" if rate else ""
        text = f"{'Audio':<12} {acodec:<6} {'sound only':<14} {ext:<5} {rate_s:>11}  {size:>9}"
    if lang:
        text += f"  {lang}"
    return f"{text}  {fid}"


def build_all_choices(info, add_sound=True):
    """Every single stream YouTube offers, best first."""
    if _is_live(info):
        return build_live_choices(info, all_streams=True)
    formats = [f for f in (info.get("formats") or []) if _usable(f)]

    def sort_key(f):
        group = 0 if _has_video(f) else 1
        return (group, -(f.get("height") or 0), -(f.get("fps") or 0),
                -(f.get("tbr") or f.get("abr") or 0))

    choices = []
    for f in sorted(formats, key=sort_key):
        fid = f.get("format_id")
        has_v, has_a = _has_video(f), _has_audio(f)
        merged = has_v and not has_a and add_sound
        label = describe_stream(f, add_sound=merged)
        if merged:
            selector, ext, kind = f"{fid}+ba[ext=m4a]/{fid}+ba", "mp4", "video"
        else:
            selector, ext, kind = fid, (f.get("ext") or "mp4"), ("video" if has_v else "stream")
        choices.append({
            "label": label,
            "selector": selector,
            "kind": kind,
            "ext": ext,
            "height": f.get("height") or 0,
        })
    return choices


def build_live_choices(info, all_streams=False):
    """Recordable qualities of a running live stream (HLS)."""
    formats = [f for f in (info.get("formats") or []) if _usable(f) and _is_hls(f) and f.get("url")]
    video = [f for f in formats if _has_video(f)]
    # prefer streams that already contain sound
    muxed = [f for f in video if _has_audio(f)] or video
    audio = [f for f in formats if not _has_video(f) and _has_audio(f)]

    choices = []
    if all_streams:
        pool = sorted(formats, key=lambda f: (0 if _has_video(f) else 1, -(f.get("height") or 0),
                                              -(f.get("tbr") or 0)))
        for f in pool:
            mp3 = not _has_video(f)
            choices.append({"label": "● LIVE  " + describe_stream(f), "kind": "live", "fmt": f,
                            "ext": "mp3" if mp3 else "mp4", "mp3": mp3,
                            "height": f.get("height") or 0})
        return choices

    by_height = {}
    for f in muxed:
        h = f.get("height") or 0
        if h not in by_height or (f.get("tbr") or 0) > (by_height[h].get("tbr") or 0):
            by_height[h] = f
    for h in sorted(by_height, reverse=True):
        f = by_height[h]
        name, nice = _quality_name(f)
        if nice:
            name += f"  ({nice})"
        choices.append({"label": f"● Record live {name}  –  MP4", "kind": "live", "fmt": f,
                        "ext": "mp4", "mp3": False, "height": h})
    sound_src = (max(audio, key=lambda f: f.get("abr") or f.get("tbr") or 0) if audio
                 else (min(muxed, key=lambda f: f.get("tbr") or 0) if muxed else None))
    if sound_src:
        choices.append({"label": "● Record live sound only  –  MP3", "kind": "live",
                        "fmt": sound_src, "ext": "mp3", "mp3": True, "height": 0})
    return choices


def default_pick(choices):
    """Preselect 1080p (or the best below it)."""
    for i, c in enumerate(choices):
        if c.get("height") and c["height"] <= 1080:
            return i
    return 0


def friendly_error(text):
    t = (text or "").lower()
    if "private video" in t:
        return "This video is private."
    if "sign in to confirm your age" in t or "age-restricted" in t:
        return "This video is age-restricted and can't be downloaded without signing in."
    if "members-only" in t or "join this channel" in t:
        return "This video is for channel members only."
    if "live event will begin" in t or "premieres in" in t or "is_upcoming" in t:
        return "This live stream or premiere hasn't started yet. Try again when it is live."
    if "video unavailable" in t or "not available" in t:
        return "This video is not available (deleted, blocked in your country, or the link is wrong)."
    if "unsupported url" in t or "is not a valid url" in t:
        return "That doesn't look like a YouTube link."
    if "ffmpeg" in t:
        return "FFmpeg is missing, so video and sound can't be joined."
    if "sign in to confirm you" in t and "bot" in t:
        return "YouTube is asking for a bot check right now. Please try again later."
    if "http error 403" in t or "forbidden" in t:
        return "YouTube refused the download (error 403). Please click Check video again and retry."
    if "getaddrinfo" in t or "network" in t or "timed out" in t or "connection" in t:
        return "No connection to YouTube. Please check your internet."
    first_line = (text or "Something went wrong.").strip().splitlines()[0]
    first_line = re.sub(r"^ERROR:\s*", "", first_line)
    return first_line[:300]


def looks_like_youtube(url):
    return bool(re.search(r"(youtube\.com|youtu\.be|youtube-nocookie\.com)", url, re.I))


def safe_filename(title):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", title or "video").strip(" ._")
    return (name or "video")[:120]


def remove_leftovers(stem):
    """Delete the half-finished pieces yt-dlp leaves behind after a cancel."""
    for path in glob.glob(glob.escape(stem) + ".*"):
        name = os.path.basename(path)
        if (name.endswith((".part", ".ytdl", ".temp")) or ".part-Frag" in name
                or re.search(r"\.f\d[\w-]*\.\w+(\.part)?$", name[len(os.path.basename(stem)):])):
            try:
                os.remove(path)
            except OSError:
                pass


# --------------------------------------------------------------------------
# Live stream recording (HLS): fetch the playlist again and again and append
# every new piece to one file; Stop ends it and FFmpeg turns it into MP4/MP3.
# --------------------------------------------------------------------------

class LiveStreamEnded(Exception):
    pass


def parse_media_playlist(text, base_url):
    """Return dict(segments=[(seq, url, duration)], init=url|None,
    target=float, ended=bool, variants=[(bandwidth, url)])."""
    seq = 0
    duration = None
    out = {"segments": [], "init": None, "target": 5.0, "ended": False, "variants": []}
    pending_variant = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            seq = int(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            out["target"] = float(line.split(":", 1)[1])
        elif line.startswith("#EXT-X-MAP:"):
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                out["init"] = urljoin(base_url, m.group(1))
        elif line.startswith("#EXT-X-KEY:") and "METHOD=NONE" not in line:
            raise RuntimeError("This live stream is encrypted and can't be recorded.")
        elif line.startswith("#EXTINF:"):
            try:
                duration = float(line.split(":", 1)[1].split(",")[0])
            except ValueError:
                duration = None
        elif line.startswith("#EXT-X-ENDLIST"):
            out["ended"] = True
        elif line.startswith("#EXT-X-STREAM-INF:"):
            m = re.search(r"BANDWIDTH=(\d+)", line)
            pending_variant = int(m.group(1)) if m else 0
        elif not line.startswith("#"):
            if pending_variant is not None:
                out["variants"].append((pending_variant, urljoin(base_url, line)))
                pending_variant = None
            else:
                out["segments"].append((seq, urljoin(base_url, line), duration or 0.0))
                seq += 1
                duration = None
    return out


def record_hls(fetch, playlist_url, part_path, stop_event, report, start_segments=3,
               max_failures=8):
    """Record a live HLS stream into part_path until stop_event is set or the
    stream ends. fetch(url) -> bytes. report(seconds, bytes) is called after
    each piece. Returns 'stopped' or 'ended'."""
    last_seq = None
    recorded_seconds = 0.0
    written = 0
    failures = 0
    init_written = False
    with open(part_path, "wb") as out:
        while True:
            try:
                pl = parse_media_playlist(fetch(playlist_url).decode("utf-8", "replace"),
                                          playlist_url)
                failures = 0
            except RuntimeError:
                raise
            except Exception:
                failures += 1
                if failures >= max_failures:
                    if written:
                        return "lost"
                    raise
                if stop_event.wait(2):
                    return "stopped"
                continue

            if pl["variants"] and not pl["segments"]:
                # a master playlist: take the best variant
                playlist_url = max(pl["variants"])[1]
                continue

            if pl["init"] and not init_written:
                data = fetch(pl["init"])
                out.write(data)
                written += len(data)
                init_written = True

            segments = pl["segments"]
            if last_seq is None:          # start at the live edge
                segments = segments[-start_segments:]
            for seq, url, dur in segments:
                if stop_event.is_set():
                    return "stopped"
                if last_seq is not None and seq <= last_seq:
                    continue
                for attempt in range(3):
                    try:
                        data = fetch(url)
                        break
                    except Exception:
                        if attempt == 2:
                            data = b""
                        else:
                            time.sleep(1)
                if data:
                    out.write(data)
                    out.flush()
                    written += len(data)
                    recorded_seconds += dur
                last_seq = seq
                report(recorded_seconds, written)

            if pl["ended"]:
                return "ended"
            if stop_event.wait(max(1.0, pl["target"] / 2)):
                return "stopped"


def finalize_recording(ffmpeg, part_path, target, mp3):
    """Turn the recorded pieces into a proper MP4 (or MP3). Returns the final path."""
    if mp3:
        args = [ffmpeg, "-y", "-loglevel", "error", "-i", part_path, "-vn",
                "-c:a", "libmp3lame", "-b:a", "192k", target]
    else:
        args = [ffmpeg, "-y", "-loglevel", "error", "-i", part_path, "-map", "0:v?", "-map", "0:a?",
                "-c", "copy", "-movflags", "+faststart", target]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=flags)
    if result.returncode != 0 or not os.path.isfile(target) or os.path.getsize(target) == 0:
        # keep the raw recording so nothing is lost
        fallback = os.path.splitext(target)[0] + ".ts"
        shutil.move(part_path, fallback)
        raise RuntimeError("The recording could not be converted, so it was kept as:\n" + fallback)
    os.remove(part_path)
    return target


# --------------------------------------------------------------------------
# Settings (last folder, all-streams view)
# --------------------------------------------------------------------------

def load_settings():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_settings(settings):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=2)
    except Exception:
        pass


# --------------------------------------------------------------------------
# The window
# --------------------------------------------------------------------------

class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.info = None
        self.choices = []
        self.busy = False
        self.job = None              # None, "check", "download", "live"
        self.stop_event = threading.Event()
        self.quit_when_done = False
        self.settings = load_settings()

        root.title(f"{APP_NAME} {VERSION}")
        root.minsize(640, 500)
        if sys.platform.startswith("linux"):
            try:
                ttk.Style().theme_use("clam")
            except tk.TclError:
                pass

        self._build_menu()
        self._build_widgets()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(100, self._poll_events)

        if yt_dlp is None:
            messagebox.showerror(APP_NAME, "The yt-dlp library is missing.\n\n"
                                           "Please install it with:\n  pip install \"yt-dlp[default]\"")

    # ---- layout ---------------------------------------------------------

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Quit", command=self.on_close)
        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label=f"About {APP_NAME}", command=self.show_about)
        menubar.add_cascade(label="File", menu=file_menu)
        menubar.add_cascade(label="Help", menu=help_menu)
        self.root.config(menu=menubar)

    def _build_widgets(self):
        pad = {"padx": 14}
        frame = ttk.Frame(self.root, padding=(0, 12, 0, 12))
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="1.  Paste the YouTube link (video or live stream):").pack(anchor="w", **pad)
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(4, 8), **pad)
        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(row, textvariable=self.url_var)
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _e: self.check_video())
        self.paste_btn = ttk.Button(row, text="Paste", command=self.paste_url)
        self.paste_btn.pack(side="left", padx=(6, 0))

        self.check_btn = ttk.Button(frame, text="2.  Check video", command=self.check_video)
        self.check_btn.pack(anchor="w", pady=(0, 10), **pad)

        self.title_var = tk.StringVar(value="")
        self.title_label = ttk.Label(frame, textvariable=self.title_var,
                                     font=("TkDefaultFont", 11, "bold"),
                                     wraplength=600, justify="left")
        self.title_label.pack(anchor="w", **pad)

        head = ttk.Frame(frame)
        head.pack(fill="x", pady=(8, 4), **pad)
        ttk.Label(head, text="3.  Choose a quality:").pack(side="left")
        self.all_var = tk.BooleanVar(value=bool(self.settings.get("all_streams")))
        self.sound_var = tk.BooleanVar(value=self.settings.get("add_sound", True))
        self.sound_chk = ttk.Checkbutton(head, text="Add sound to video-only streams",
                                         variable=self.sound_var, command=self.refresh_list)
        self.sound_chk.pack(side="right")
        self.all_chk = ttk.Checkbutton(head, text="Show all streams", variable=self.all_var,
                                       command=self.refresh_list)
        self.all_chk.pack(side="right", padx=(0, 12))

        list_frame = ttk.Frame(frame)
        list_frame.pack(fill="both", expand=True, **pad)
        self.listbox = tk.Listbox(list_frame, height=10, activestyle="none",
                                  exportselection=False)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        xscroll = ttk.Scrollbar(list_frame, orient="horizontal", command=self.listbox.xview)
        self.listbox.configure(yscrollcommand=scroll.set, xscrollcommand=xscroll.set)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        list_frame.rowconfigure(0, weight=1)
        list_frame.columnconfigure(0, weight=1)
        self.listbox.bind("<Double-Button-1>", lambda _e: self.start_download())
        self._normal_font = self.listbox.cget("font")

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(10, 8), **pad)
        self.download_btn = ttk.Button(buttons, text="4.  Download…", command=self.start_download,
                                       state="disabled")
        self.download_btn.pack(side="left")
        self.stop_btn = ttk.Button(buttons, text="■  Stop", command=self.stop_job, state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))

        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress.pack(fill="x", **pad)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(frame, textvariable=self.status_var, foreground="#555").pack(
            anchor="w", pady=(4, 0), **pad)

        self._update_sound_checkbox()
        self.url_entry.focus_set()

    def _update_sound_checkbox(self):
        live = bool(self.info and _is_live(self.info))
        self.sound_chk.config(state="normal" if self.all_var.get() and not live and not self.busy
                              else "disabled")

    # ---- small actions ------------------------------------------------

    def paste_url(self):
        try:
            text = self.root.clipboard_get().strip()
        except tk.TclError:
            text = ""
        if text:
            self.url_var.set(text)
            self.check_video()
        else:
            self.status_var.set("The clipboard is empty.")

    def show_about(self):
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME}\nVersion {VERSION}\nby {AUTHOR}\n\n"
            "Free software under the MIT License.\n"
            "Powered by yt-dlp, FFmpeg and Deno.\n\n"
            "Please only download videos you made yourself or are allowed to "
            "download. YouTube's terms of service restrict downloading.",
        )

    def set_busy(self, busy, job=None):
        self.busy = busy
        self.job = job if busy else None
        state = "disabled" if busy else "normal"
        self.check_btn.config(state=state)
        self.paste_btn.config(state=state)
        self.url_entry.config(state=state)
        self.all_chk.config(state=state)
        self.listbox.config(state=state)
        self.download_btn.config(state="disabled" if busy or not self.choices else "normal")
        stoppable = busy and job in ("download", "live")
        self.stop_btn.config(state="normal" if stoppable else "disabled",
                             text="■  Stop recording" if job == "live" else "■  Cancel")
        self._update_sound_checkbox()

    def stop_job(self):
        if self.job in ("download", "live") and not self.stop_event.is_set():
            self.stop_event.set()
            self.stop_btn.config(state="disabled")
            self.status_var.set("Finishing the recording…" if self.job == "live" else "Cancelling…")

    def on_close(self):
        if self.job in ("download", "live"):
            what = "recording" if self.job == "live" else "download"
            if not messagebox.askyesno(APP_NAME, f"A {what} is running.\n\nStop it and quit?"):
                return
            self.quit_when_done = True
            self.stop_job()
            return
        self.root.destroy()

    # ---- step 2: check video ------------------------------------------

    def check_video(self):
        if self.busy or yt_dlp is None:
            return
        url = self.url_var.get().strip()
        if not url:
            self.status_var.set("Please paste a YouTube link first.")
            return
        if not looks_like_youtube(url):
            messagebox.showwarning(APP_NAME, "That doesn't look like a YouTube link.\n\n"
                                             "Example: https://www.youtube.com/watch?v=…")
            return
        self.info = None
        self.choices = []
        self.listbox.delete(0, "end")
        self.title_var.set("")
        self.progress.config(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("Asking YouTube which qualities are available…")
        self.set_busy(True, "check")
        threading.Thread(target=self._worker_check, args=(url,), daemon=True).start()

    def _worker_check(self, url):
        logger = _QuietLogger()
        try:
            with yt_dlp.YoutubeDL(base_options(logger)) as ydl:
                info = ydl.extract_info(url, download=False)
            if info.get("_type") == "playlist":
                entries = [e for e in (info.get("entries") or []) if e]
                if not entries:
                    raise RuntimeError("This playlist is empty.")
                info = entries[0]
            self.events.put(("checked", info))
        except Exception as exc:
            self.events.put(("error", friendly_error(logger.last_error or str(exc))))

    def _on_checked(self, info):
        self.info = info
        title = info.get("title") or "Untitled video"
        if _is_live(info):
            # yt-dlp adds the date/time to live titles; keep it short
            title = re.sub(r"\s\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", "", title)
            self.title_var.set(f"● LIVE   {title}")
            self.title_label.config(foreground="#c62828")
        else:
            dur = human_duration(info.get("duration"))
            self.title_var.set(f"{title}  ({dur})" if dur else title)
            self.title_label.config(foreground="")
        self.refresh_list()

    def refresh_list(self):
        self.settings["all_streams"] = bool(self.all_var.get())
        self.settings["add_sound"] = bool(self.sound_var.get())
        save_settings(self.settings)
        self._update_sound_checkbox()
        if not self.info:
            return
        live = _is_live(self.info)
        if self.all_var.get():
            self.choices = build_all_choices(self.info, add_sound=self.sound_var.get())
            self.listbox.config(font="TkFixedFont")
        else:
            self.choices = build_choices(self.info)
            self.listbox.config(font=self._normal_font)
        self.listbox.delete(0, "end")
        for choice in self.choices:
            self.listbox.insert("end", "  " + choice["label"])
        self.download_btn.config(text="4.  ● Start recording…" if live else "4.  Download…",
                                 state="normal" if self.choices and not self.busy else "disabled")
        if self.choices:
            pick = default_pick(self.choices)
            self.listbox.selection_set(pick)
            self.listbox.see(pick)
            if live:
                self.status_var.set("This is a live stream. Pick a quality, then Start recording "
                                    "– Stop ends it.")
            else:
                n = len(self.choices)
                self.status_var.set(f"{n} streams. Pick one and click Download." if self.all_var.get()
                                    else "Pick a quality and click Download.")
        else:
            self.status_var.set("This live stream can't be recorded (no HLS stream offered)."
                                if live else "No downloadable formats found for this video.")

    # ---- step 4: download / record --------------------------------------

    def start_download(self):
        if self.busy or not self.choices:
            return
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Please choose a quality first.")
            return
        choice = self.choices[sel[0]]

        needs_ffmpeg = choice["kind"] in ("video", "audio", "live") or "+" in choice.get("selector", "")
        if needs_ffmpeg and not find_ffmpeg():
            messagebox.showerror(APP_NAME, "FFmpeg was not found, so video and sound can't be "
                                           "joined (and MP3 can't be made).\n\n"
                                           "Please install FFmpeg or use the packaged app.")
            return

        ext = choice["ext"]
        base_name = safe_filename(self.info.get("title"))
        if choice["kind"] == "live":
            base_name = safe_filename(re.sub(r"\s\d{4}-\d{2}-\d{2} \d{2}:\d{2}$", "",
                                             self.info.get("title") or "live"))
            base_name += time.strftime(" %Y-%m-%d %H-%M")
        initial_dir = self.settings.get("last_folder") or os.path.expanduser("~")
        if not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")
        target = filedialog.asksaveasfilename(
            title="Where should the file be saved?",
            initialdir=initial_dir,
            initialfile=f"{base_name}.{ext}",
            defaultextension=f".{ext}",
            filetypes=[(ext.upper(), f"*.{ext}"), ("All files", "*.*")],
        )
        if not target:
            return
        if not target.lower().endswith("." + ext):
            target += "." + ext
        self.settings["last_folder"] = os.path.dirname(target)
        save_settings(self.settings)

        self.stop_event.clear()
        self.progress.stop()
        if choice["kind"] == "live":
            self.progress.config(mode="indeterminate")
            self.progress.start(20)
            self.status_var.set("Connecting to the live stream…")
            self.set_busy(True, "live")
            threading.Thread(target=self._worker_live, args=(choice, target), daemon=True).start()
        else:
            self.progress.config(mode="determinate", value=0)
            self.status_var.set("Starting download…")
            self.set_busy(True, "download")
            url = self.info.get("webpage_url") or self.url_var.get().strip()
            threading.Thread(target=self._worker_download, args=(url, choice, target),
                             daemon=True).start()

    def _worker_download(self, url, choice, target):
        logger = _QuietLogger()
        stem, _ext = os.path.splitext(target)
        parts = {"n": 0, "current": None}
        merging = "+" in choice["selector"]

        def progress_hook(d):
            if self.stop_event.is_set():
                raise DownloadCancelled()
            status = d.get("status")
            if status == "downloading":
                filename = d.get("filename")
                if filename != parts["current"]:
                    parts["current"] = filename
                    parts["n"] += 1
                done = d.get("downloaded_bytes") or 0
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                pct = (done / total * 100) if total else 0
                bits = []
                if total:
                    bits.append(f"{pct:.0f}%")
                if d.get("speed"):
                    bits.append(f"{human_size(d['speed']).lstrip('~')}/s")
                if d.get("eta") is not None:
                    bits.append(f"{human_duration(d['eta']) or '0:00'} left")
                if choice["kind"] == "audio":
                    what = "sound"
                elif merging:
                    what = "video" if parts["n"] == 1 else "sound"
                else:
                    what = "stream"
                self.events.put(("progress", pct, f"Downloading {what}…  " + "  ·  ".join(bits)))

        def pp_hook(d):
            if d.get("status") == "started":
                msg = ("Converting to MP3…" if choice["kind"] == "audio"
                       else "Joining video and sound…" if merging else "Finishing…")
                self.events.put(("progress", 100, msg))

        opts = base_options(logger)
        opts.update({
            "format": choice["selector"],
            "outtmpl": stem.replace("%", "%%") + ".%(ext)s",
            "overwrites": True,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [pp_hook],
        })
        if choice["kind"] == "audio":
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }]
        elif merging:
            opts["merge_output_format"] = "mp4"

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            final = f"{stem}.{choice['ext']}"
            if not os.path.isfile(final):
                found = [p for p in glob.glob(glob.escape(stem) + ".*")
                         if not p.endswith((".part", ".ytdl"))]
                final = found[0] if found else final
            self.events.put(("done", final))
        except Exception as exc:
            if self.stop_event.is_set() or isinstance(exc, DownloadCancelled):
                remove_leftovers(stem)
                self.events.put(("cancelled", None))
            else:
                self.events.put(("error", friendly_error(logger.last_error or str(exc))))

    def _worker_live(self, choice, target):
        logger = _QuietLogger()
        fmt = choice["fmt"]
        headers = dict(fmt.get("http_headers") or {})
        part = os.path.splitext(target)[0] + ".recording.part"
        started = time.time()

        def report(seconds, written):
            self.events.put(("live", f"● Recording…  {human_duration(seconds) or '0:00'} recorded"
                                     f"  ·  {human_size(written).lstrip('~')}"
                                     f"  ·  running for {human_duration(time.time() - started) or '0:00'}"))

        try:
            with yt_dlp.YoutubeDL(base_options(logger)) as ydl:
                def fetch(url):
                    with ydl.urlopen(YtRequest(url, headers=headers)) as resp:
                        return resp.read()

                result = record_hls(fetch, fmt["url"], part, self.stop_event, report)
        except Exception as exc:
            if os.path.isfile(part) and os.path.getsize(part) > 0:
                result = "lost"
            else:
                try:
                    os.remove(part)
                except OSError:
                    pass
                self.events.put(("error", friendly_error(logger.last_error or str(exc))))
                return

        if not os.path.isfile(part) or os.path.getsize(part) == 0:
            try:
                os.remove(part)
            except OSError:
                pass
            self.events.put(("cancelled", "Nothing was recorded."))
            return

        self.events.put(("live", "Saving the recording…"))
        try:
            final = finalize_recording(find_ffmpeg(), part, target, choice.get("mp3"))
        except Exception as exc:
            self.events.put(("error", str(exc)))
            return
        note = {"ended": "The live stream has ended.",
                "lost": "The connection to the live stream was lost."}.get(result, "")
        self.events.put(("done", final if not note else f"{final}\n\n{note}"))

    # ---- event loop between worker threads and the window -----------------

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "checked":
                    self._stop_spinner()
                    self.set_busy(False)
                    self._on_checked(event[1])
                elif kind == "progress":
                    self.progress.config(value=event[1])
                    self.status_var.set(event[2])
                elif kind == "live":
                    self.status_var.set(event[1])
                elif kind == "done":
                    self._stop_spinner()
                    self.set_busy(False)
                    self.progress.config(value=100)
                    path = event[1].split("\n")[0]
                    self.status_var.set("Done!  Saved as " + os.path.basename(path))
                    if self.quit_when_done:
                        self.root.destroy()
                        return
                    messagebox.showinfo(APP_NAME, f"Finished!\n\n{event[1]}")
                elif kind == "cancelled":
                    self._stop_spinner()
                    self.set_busy(False)
                    self.status_var.set(event[1] or "Cancelled.")
                    if self.quit_when_done:
                        self.root.destroy()
                        return
                elif kind == "error":
                    self._stop_spinner()
                    self.set_busy(False)
                    self.progress.config(value=0)
                    self.status_var.set("Something went wrong.")
                    if self.quit_when_done:
                        self.root.destroy()
                        return
                    messagebox.showerror(APP_NAME, event[1])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _stop_spinner(self):
        self.progress.stop()
        self.progress.config(mode="determinate", value=0)


def main():
    if sys.platform == "win32":
        try:  # sharp text on high-DPI screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
