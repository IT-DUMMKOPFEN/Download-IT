#!/usr/bin/env python3
"""
SlaxxDOWNLOAD 0.1a
by IT-Dummkopfen

A deliberately simple video downloader for YouTube and 1000+ other websites:
  1. paste a link, 2. check the video, 3. pick a quality (or any single stream),
  4. choose where to save.
Live streams can be recorded with a Start and a Stop button.

Powered by yt-dlp (downloading), FFmpeg (joining video + audio / MP3), Deno and
curl_cffi (looking like a normal web browser). If one way fails, others are tried.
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
from urllib.parse import urljoin, urlparse

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

APP_NAME = "SlaxxDOWNLOAD"
VERSION = "0.1a"
AUTHOR = "IT-Dummkopfen"
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".slaxxdownload.json")
OLD_CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".itd_youtube_downloader.json")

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


BROWSERS = (("None", None), ("Firefox", "firefox"), ("Chrome", "chrome"), ("Edge", "edge"),
            ("Safari", "safari"), ("Brave", "brave"), ("Opera", "opera"),
            ("Vivaldi", "vivaldi"), ("Chromium", "chromium"))


def base_options(logger, browser=None, extra=None):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,      # a playlist link downloads just the one video
        "playlist_items": "1",   # pages with several videos: take the first
        "logger": logger,
    }
    if browser:
        opts["cookiesfrombrowser"] = (browser,)
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        folder = os.path.dirname(ffmpeg)
        has_probe = any(os.path.isfile(os.path.join(folder, n)) for n in ("ffprobe", "ffprobe.exe"))
        # a folder lets yt-dlp find ffmpeg *and* ffprobe
        opts["ffmpeg_location"] = folder if has_probe else ffmpeg
    deno = find_deno()
    if deno:
        opts["js_runtimes"] = {"deno": {"path": deno}}
    for key, value in (extra or {}).items():
        if key == "http_headers":
            opts.setdefault("http_headers", {}).update(value)
        else:
            opts[key] = value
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


AUDIO_EXTS = {"m4a", "mp3", "opus", "ogg", "oga", "aac", "wav", "flac", "weba", "mka"}


def _has_video(f):
    vcodec = f.get("vcodec")
    if vcodec == "none":
        return False
    if vcodec:
        return True
    # unknown (many websites don't say): guess from size and file type
    return bool(f.get("height") or f.get("width")) or f.get("ext") not in AUDIO_EXTS


def _has_audio(f):
    acodec = f.get("acodec")
    if acodec == "none":
        return False
    return True    # known codec, or unknown (then usually it has sound)


def _codec_name(raw, table):
    raw = (raw or "").lower()
    for key, name in table:
        if raw.startswith(key):
            return name
    return raw.split(".")[0].upper() if raw and raw != "none" else "–"


def _usable(f):
    """Real media streams only (no storyboards / thumbnails)."""
    if f.get("ext") == "mhtml" or "storyboard" in (f.get("format_note") or "").lower():
        return False
    return bool(f.get("url") or f.get("fragments") or f.get("manifest_url") or f.get("format_id"))


def _is_live(info):
    return info.get("live_status") == "is_live" or bool(info.get("is_live"))


def _is_hls(f):
    return (f.get("protocol") or "").startswith("m3u8")


def _quality_name(f):
    width, height = f.get("width"), f.get("height") or 0
    label_px = min(width, height) if width and height else height   # vertical videos
    if not label_px:
        return "Video", None
    fps = f.get("fps") or 0
    name = f"{label_px}p" + ("60" if fps >= 50 else "")
    return name, QUALITY_NAMES.get(label_px)


def _best_audio(formats):
    audio_only = [f for f in formats if _usable(f) and not _has_video(f) and _has_audio(f)]
    return max(audio_only,
               key=lambda f: (f.get("language_preference") or 0, f.get("ext") == "m4a",
                              f.get("abr") or 0),
               default=None)


def _per_source(info, builder, **kw):
    """Videos found by the page scanner: list the choices of each one, and
    remember which file (and page, as referer) each choice belongs to."""
    sources = info.get("_slaxx_sources") or []
    out = []
    for n, src in enumerate(sources, 1):
        for c in builder(src["info"], **kw):
            c = dict(c)
            if len(sources) > 1:
                c["label"] = f"#{n}  {c['label']}"
            c["url"] = src["url"]
            c["referer"] = info.get("_slaxx_referer")
            out.append(c)
    return out


def build_choices(info):
    """The simple list: one entry per resolution plus MP3.

    Each choice is a dict: label, selector, kind ('video'/'audio'), ext.
    """
    if info.get("_slaxx_sources"):
        return _per_source(info, build_choices)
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

    has_any_video = any(_has_video(f) for f in formats)
    if not choices and has_any_video:
        # the site doesn't tell the resolution: offer its best
        best = formats[-1]          # yt-dlp sorts worst -> best
        choices.append({
            "label": f"Video  –  best quality  –  {human_size(_size_of(best))}",
            "selector": "bv*+ba/b",
            "kind": "video",
            "ext": (best.get("ext") or "mp4") if _has_audio(best) else "mp4",
            "height": 0,
        })

    if best_audio or formats:
        choices.append({
            "label": f"Audio only  –  MP3  –  {human_size(_size_of(best_audio))}",
            "selector": "ba/b",
            "kind": "audio",
            "ext": "mp3",
        })
    if not has_any_video and formats:
        src = best_audio or formats[-1]
        ext = src.get("ext") or "m4a"
        choices.append({
            "label": f"Audio only  –  original ({ext.upper()})  –  {human_size(_size_of(src))}",
            "selector": "ba/b",
            "kind": "stream",
            "ext": ext,
        })
    return choices


def describe_stream(f, add_sound=False):
    """One fixed-width line describing a single stream."""
    has_v, has_a = _has_video(f), _has_audio(f)
    ext = "MP4" if add_sound else (f.get("ext") or "?").upper()
    size = human_size(_size_of(f)).replace("size unknown", "")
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
        if has_a and not f.get("acodec"):
            what = "with sound"            # the website doesn't say which
        elif has_a:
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
    """Every single stream the website offers, best first."""
    if info.get("_slaxx_sources"):
        return _per_source(info, build_all_choices, add_sound=add_sound)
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
    audio = [f for f in formats if not _has_video(f) and _has_audio(f)]
    best_sound = max(audio, key=lambda f: ((f.get("language_preference") or 0),
                                           (f.get("source_preference") or 0),
                                           f.get("abr") or f.get("tbr") or 0), default=None)
    # prefer streams that already contain sound; otherwise picture and sound
    # come as two streams and are recorded together
    muxed = [f for f in video if _has_audio(f)]
    split = not muxed and bool(video) and best_sound is not None
    if not muxed:
        muxed = video

    def live_choice(f, label, mp3=False):
        c = {"label": label, "kind": "live", "fmt": f, "ext": "mp3" if mp3 else "mp4",
             "mp3": mp3, "height": f.get("height") or 0}
        if not mp3 and _has_video(f) and not _has_audio(f) and best_sound is not None:
            c["audio_fmt"] = best_sound       # record the separate sound stream as well
        return c

    choices = []
    if all_streams:
        pool = sorted(formats, key=lambda f: (0 if _has_video(f) else 1, -(f.get("height") or 0),
                                              -(f.get("tbr") or 0)))
        for f in pool:
            mp3 = not _has_video(f)
            merged = not mp3 and not _has_audio(f) and best_sound is not None
            choices.append(live_choice(f, "● LIVE  " + describe_stream(f, add_sound=merged), mp3))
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
        extra = "  (picture + separate sound)" if split else ""
        choices.append(live_choice(f, f"● Record live {name}  –  MP4{extra}"))
    sound_src = best_sound or (min(muxed, key=lambda f: f.get("tbr") or 0) if muxed else None)
    if sound_src:
        choices.append(live_choice(sound_src, "● Record live sound only  –  MP3", mp3=True))
    return choices


def live_has_separate_sound(info):
    if info.get("_slaxx_sources"):
        return any(c.get("audio_fmt") for c in build_choices(info))
    return any(c.get("audio_fmt") for c in build_live_choices(info))


def default_pick(choices):
    """Preselect 1080p (or the best below it)."""
    for i, c in enumerate(choices):
        if c.get("height") and c["height"] <= 1080:
            return i
    return 0


def friendly_error(text, browser=None):
    t = (text or "").lower()
    if browser and ("cookie" in t or "keyring" in t or "could not find" in t and "browser" in t
                    or "failed to decrypt" in t or "permission denied" in t and "cookies" in t):
        name = dict((v, k) for k, v in BROWSERS).get(browser, browser)
        return (f"Couldn't read the login from {name}.\n\nClose {name} completely and try again, "
                "or choose another browser under Settings › Use login from browser "
                "(Firefox works best).")
    if "private video" in t:
        return "This video is private."
    if "drm" in t:
        return "This video is copy-protected (DRM) and can't be downloaded."
    if "sign in to confirm your age" in t or "age-restricted" in t or "age restricted" in t:
        return ("This video is age-restricted. Log in on the website in your browser, choose that "
                "browser under Settings › Use login from browser, then try again.")
    if "members-only" in t or "join this channel" in t:
        return "This video is for channel members only."
    if "live event will begin" in t or "premieres in" in t or "is_upcoming" in t:
        return "This live stream or premiere hasn't started yet. Try again when it is live."
    if "sign in to confirm you" in t and "bot" in t:
        return "YouTube is asking for a bot check right now. Please try again later."
    if ("login" in t or "log in" in t or "logged-in" in t or "logged in" in t or "sign in" in t
            or "registered users" in t or "authentication" in t or "use --cookies" in t
            or "--cookies-from-browser" in t or "account" in t and "required" in t):
        return ("This website only shows the video to logged-in users.\n\nLog in on the website in "
                "your browser, choose that browser under Settings › Use login from browser, "
                "then try again.")
    if "geo" in t and "restrict" in t or "in your country" in t or "from your location" in t:
        return "This video is blocked in your country."
    if "unsupported url" in t or "no video formats" in t or "no media found" in t \
            or "is not a valid url" in t or "no video could be found" in t:
        return ("No video was found on this page.\n\nThe website may not be supported, or the video "
                "is only loaded after you click play. Try the link of the video page itself.")
    if "video unavailable" in t or "not available" in t:
        return "This video is not available (deleted, blocked in your country, or the link is wrong)."
    if "ffmpeg" in t:
        return "FFmpeg is missing, so video and sound can't be joined."
    if "http error 403" in t or "forbidden" in t:
        return "The website refused the download (error 403). Please click Check video again and retry."
    if "http error 404" in t or "not found" in t and "http" in t:
        return "The page or video was not found (error 404). Please check the link."
    if "getaddrinfo" in t or "name or service not known" in t or "network" in t \
            or "timed out" in t or "connection" in t:
        return "No connection to the website. Please check your internet and the link."
    first_line = (text or "Something went wrong.").strip().splitlines()[0]
    first_line = re.sub(r"^ERROR:\s*", "", first_line)
    return first_line[:300]


def normalize_url(text):
    """Accept 'https://…', 'www.site.com/…' or 'site.com/…'. Returns None if it isn't a link."""
    url = (text or "").strip().strip("<>\"'")
    if not url or " " in url:
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        if not re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/|$)", url):
            return None
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        return None
    return url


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

def parse_media_playlist(text, base_url):
    """Return dict(segments=[(seq, url, duration, key)], init=url|None,
    target=float, ended=bool, variants=[(bandwidth, url)]).
    key is None or (key_url, iv_bytes_or_None) for AES-128 encrypted pieces."""
    seq = 0
    duration = None
    key = None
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
        elif line.startswith("#EXT-X-KEY:"):
            method = (re.search(r"METHOD=([\w-]+)", line) or [None, "NONE"])[1]
            if method == "NONE":
                key = None
            elif method == "AES-128":
                uri = re.search(r'URI="([^"]+)"', line)
                iv = re.search(r"IV=0[xX]([0-9a-fA-F]+)", line)
                if not uri:
                    raise RuntimeError("This live stream is encrypted in an unknown way.")
                key = (urljoin(base_url, uri.group(1)),
                       bytes.fromhex(iv.group(1).rjust(32, "0")) if iv else None)
            else:
                raise RuntimeError("This live stream is copy-protected (DRM) and can't be recorded.")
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
                out["segments"].append((seq, urljoin(base_url, line), duration or 0.0, key))
                seq += 1
                duration = None
    return out


def aes128_decrypt(data, key, iv):
    """AES-128-CBC as used by HLS, with PKCS#7 padding removed."""
    from yt_dlp.aes import aes_cbc_decrypt_bytes
    plain = aes_cbc_decrypt_bytes(data, key, iv)
    pad = plain[-1] if plain else 0
    return plain[:-pad] if 0 < pad <= 16 else plain


def strip_id3(data):
    """Packed audio pieces (AAC/MP3) start with an ID3 tag that carries the
    timestamp. Returns (data_without_tag, timestamp_in_seconds_or_None)."""
    if len(data) < 10 or data[:3] != b"ID3":
        return data, None
    size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
    end = 10 + size + (10 if data[5] & 0x10 else 0)
    tag = data[10:10 + size]
    stamp = None
    owner = b"com.apple.streaming.transportStreamTimestamp\x00"
    pos = tag.find(owner)
    if pos >= 0 and len(tag) >= pos + len(owner) + 8:
        raw = int.from_bytes(tag[pos + len(owner):pos + len(owner) + 8], "big") & ((1 << 33) - 1)
        stamp = raw / 90000.0
    return data[end:], stamp


def record_hls(fetch, playlist_url, part_path, stop_event, report, start_segments=3,
               max_failures=8, decrypt=None, meta=None):
    """Record a live HLS stream into part_path until stop_event is set or the
    stream ends. fetch(url) -> bytes. report(seconds, bytes) is called after
    each piece. Returns 'stopped', 'ended' or 'lost'.
    meta (a dict) receives 'first_stamp' for packed audio (seconds)."""
    decrypt = decrypt or aes128_decrypt
    meta = meta if meta is not None else {}
    keys = {}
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
            for seq, url, dur, key in segments:
                if stop_event.is_set():
                    return "stopped"
                if last_seq is not None and seq <= last_seq:
                    continue
                for attempt in range(3):
                    try:
                        data = fetch(url)
                        if key:
                            if key[0] not in keys:
                                keys[key[0]] = fetch(key[0])
                            data = decrypt(data, keys[key[0]], key[1] or seq.to_bytes(16, "big"))
                        break
                    except Exception:
                        if attempt == 2:
                            data = b""
                        else:
                            time.sleep(1)
                if data and data[:3] == b"ID3":
                    data, stamp = strip_id3(data)
                    if stamp is not None and "first_stamp" not in meta:
                        meta["first_stamp"] = stamp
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


def _run_ffmpeg(args):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=flags)


def has_sound(ffmpeg, path):
    """True if the file has an audio track (asks FFmpeg, no ffprobe needed)."""
    try:
        result = _run_ffmpeg([ffmpeg, "-hide_banner", "-i", path])
        return b"Audio:" in result.stderr
    except Exception:
        return True       # can't tell: don't warn


def finalize_recording(ffmpeg, part_path, target, mp3, audio_part=None, audio_stamp=None):
    """Turn the recorded pieces into a proper MP4 (or MP3). With audio_part the
    separately recorded sound is joined in, in sync. Returns the final path."""
    if mp3:
        args = [ffmpeg, "-y", "-loglevel", "error", "-i", part_path, "-vn",
                "-c:a", "libmp3lame", "-b:a", "192k", target]
    elif audio_part:
        with open(audio_part, "rb") as fh:
            head = fh.read(12)
        # TS (0x47) and fMP4 carry real timestamps; packed AAC/MP3 only via its ID3 tag
        timed = head[:1] == b"\x47" or head[4:8] in (b"ftyp", b"styp", b"moof")
        args = [ffmpeg, "-y", "-loglevel", "error"]
        if timed or audio_stamp is not None:
            args += ["-copyts"]
        args += ["-i", part_path]
        if not timed and audio_stamp is not None:
            args += ["-itsoffset", f"{audio_stamp:.6f}"]
        args += ["-i", audio_part, "-map", "0:v:0", "-map", "1:a:0", "-c", "copy",
                 "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", target]
    else:
        args = [ffmpeg, "-y", "-loglevel", "error", "-i", part_path, "-map", "0:v?", "-map", "0:a?",
                "-c", "copy", "-movflags", "+faststart", target]
    result = _run_ffmpeg(args)
    if result.returncode != 0 or not os.path.isfile(target) or os.path.getsize(target) == 0:
        # keep the raw recording so nothing is lost
        fallback = os.path.splitext(target)[0] + ".ts"
        shutil.move(part_path, fallback)
        kept = fallback
        if audio_part and os.path.isfile(audio_part):
            sound = os.path.splitext(target)[0] + ".sound" + (".ts" if open(audio_part, "rb").read(1) == b"\x47"
                                                              else ".aac")
            shutil.move(audio_part, sound)
            kept += "\n" + sound
        raise RuntimeError("The recording could not be converted, so it was kept as:\n" + kept)
    os.remove(part_path)
    if audio_part and os.path.isfile(audio_part):
        os.remove(audio_part)
    return target


# --------------------------------------------------------------------------
# The work itself (no window code, so it can be tested on its own)
# --------------------------------------------------------------------------

class UserError(Exception):
    """An error with a message that can be shown as it is."""


# ---- different methods, tried one after another --------------------------

def impersonation_available():
    """Pretending to be a normal browser needs the curl_cffi library."""
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget  # noqa: F401
        return True
    except Exception:
        return False


def _impersonate_opts():
    from yt_dlp.networking.impersonate import ImpersonateTarget
    return {"impersonate": ImpersonateTarget.from_str("chrome")}


def is_youtube(url):
    host = (urlparse(url).netloc or "").lower()
    return bool(re.search(r"(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$", host.split(":")[0]))


YT_PLAYERS = {"extractor_args": {"youtube": {"player_client": ["tv", "web_safari", "mweb"]}}}


def check_methods(url):
    """The ways SlaxxDOWNLOAD tries to find a video, in this order."""
    methods = [{"key": "standard", "name": "the normal way", "opts": {}}]
    if impersonation_available():
        methods.append({"key": "browser", "name": "pretending to be a normal web browser",
                        "opts": _impersonate_opts()})
    if is_youtube(url):
        methods.append({"key": "yt-players", "name": "other YouTube players", "opts": YT_PLAYERS})
    else:
        methods.append({"key": "generic", "name": "looking for a video player in the page",
                        "opts": {"force_generic_extractor": True}})
        methods.append({"key": "scan", "name": "scanning the page for video files", "opts": None})
    return methods


def method_opts(key):
    if key == "browser" and impersonation_available():
        return _impersonate_opts()
    if key == "yt-players":
        return dict(YT_PLAYERS)
    if key == "generic":
        return {"force_generic_extractor": True}
    return {}


FINAL_HINTS = ("private video", "drm", "members-only", "join this channel", "live event will begin",
               "premieres in", "is_upcoming", "getaddrinfo", "name or service not known",
               "nodename nor servname", "no address associated", "cookie", "keyring")


def _is_final(raw):
    """Errors where trying another way can't help."""
    t = (raw or "").lower()
    return any(h in t for h in FINAL_HINTS)


def _best_error(messages):
    """Of several failures, show the one that explains the most."""
    def score(m):
        t = m.lower()
        for n, key in enumerate(("logged-in", "age-restricted", "blocked in your country", "drm",
                                 "private", "403", "bot check", "connection")):
            if key in t:
                return n
        return 50 if "no video was found" in t else 20
    return min(messages, key=score) if messages else "No video was found on this page."


def _first_entry(info):
    note = ""
    while info.get("_type") in ("playlist", "multi_video"):
        entries = [e for e in (info.get("entries") or []) if e]
        if not entries:
            raise UserError("No video was found on this page.")
        note = "This link has several videos – the first one is shown."
        info = entries[0]
    return info, note


# ---- the page scanner: finds video files in pages yt-dlp doesn't know -----

MEDIA_EXTS = "mp4|m4v|webm|mov|mkv|flv|m3u8|mpd|mp3|m4a|ogg|oga|opus|wav"
_MEDIA_URL = re.compile(r"(?:https?:)?//[^\s\"'<>()\\]+?\.(?:" + MEDIA_EXTS + r")(?:\?[^\s\"'<>\\]*)?(?=[\s\"'<>\\)]|$)", re.I)
_MEDIA_PATH = re.compile(r"\.(?:" + MEDIA_EXTS + r")(?:[?#]|$)", re.I)
_SKIP_HOSTS = ("doubleclick.", "googlesyndication.", "google-analytics.", "googletagmanager.",
               "facebook.com/plugins", "facebook.com/tr", "recaptcha", "platform.twitter.com/widgets",
               "disqus.com", "addthis.com", "/ads/", "adservice.")


def find_media_urls(html, page_url, limit=12):
    """Video/sound files and embedded players mentioned in a web page."""
    text = (html or "").replace("\\/", "/").replace("\\u002F", "/").replace("&amp;", "&")
    found = []

    def add(u):
        u = (u or "").strip()
        if not u or u.startswith(("data:", "blob:", "javascript:", "#", "about:")):
            return
        u = urljoin(page_url, u)
        if not u.startswith(("http://", "https://")) or any(h in u for h in _SKIP_HOSTS):
            return
        if u not in found and u.split("#")[0] != page_url.split("#")[0]:
            found.append(u)

    # 1. <video>, <audio>, <source>, <embed>
    for m in re.finditer(r"<(?:video|audio|source|embed)\b[^>]*?\s(?:data-)?src\s*=\s*[\"']([^\"']+)", text, re.I):
        add(m.group(1))
    # 2. meta tags (og:video, twitter:player:stream), both attribute orders
    for m in re.finditer(r"<meta\b[^>]*>", text, re.I):
        tag = m.group(0)
        if re.search(r"(?:property|name)\s*=\s*[\"'](?:og:video(?::url|:secure_url)?|twitter:player:stream)[\"']",
                     tag, re.I):
            c = re.search(r"content\s*=\s*[\"']([^\"']+)", tag, re.I)
            if c:
                add(c.group(1))
    # 3. JSON and data attributes that point at media files
    for m in re.finditer(r"\"(?:contentUrl|embedUrl|file|src|url|videoUrl|video_url|hls|hlsUrl|dash|mp4|stream)\"\s*:\s*\"([^\"]+)\"",
                         text):
        if _MEDIA_PATH.search(m.group(1)) or "m3u8" in m.group(1) or ".mpd" in m.group(1):
            add(m.group(1))
    for m in re.finditer(r"data-[\w-]*(?:video|src|url|file|stream)[\w-]*\s*=\s*[\"']([^\"']+)[\"']", text, re.I):
        if _MEDIA_PATH.search(m.group(1)):
            add(m.group(1))
    # 4. any other link to a media file
    for m in re.finditer(r"href\s*=\s*[\"']([^\"']+)[\"']", text, re.I):
        if _MEDIA_PATH.search(m.group(1)):
            add(m.group(1))
    for m in _MEDIA_URL.finditer(text):
        add(m.group(0))
    # 5. embedded players (YouTube, Vimeo, … inside an <iframe>)
    for m in re.finditer(r"<iframe\b[^>]*?\s(?:data-)?src\s*=\s*[\"']([^\"']+)", text, re.I):
        add(m.group(1))
    return found[:limit]


def page_title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
    if not m:
        return ""
    import html as htmlmod
    return re.sub(r"\s+", " ", htmlmod.unescape(m.group(1))).strip()[:150]


def scan_page(url, browser=None, max_sources=6):
    """Our own method: read the page, collect video files and embedded players,
    and ask yt-dlp about each of them."""
    logger = _QuietLogger()
    html = None
    errors = []
    tries = [{}] + ([_impersonate_opts()] if impersonation_available() else [])
    for extra in tries:
        try:
            with yt_dlp.YoutubeDL(base_options(logger, browser, extra)) as ydl:
                with ydl.urlopen(YtRequest(url)) as resp:
                    html = resp.read(8_000_000).decode("utf-8", "replace")
            break
        except Exception as exc:
            errors.append(str(exc))
    if html is None:
        raise UserError(friendly_error(errors[-1] if errors else "", browser))

    candidates = find_media_urls(html, url)
    sources = []
    extra = {"http_headers": {"Referer": url}}
    with yt_dlp.YoutubeDL(base_options(logger, browser, extra)) as ydl:
        for cand in candidates:
            if len(sources) >= max_sources:
                break
            try:
                info, _note = _first_entry(ydl.extract_info(cand, download=False))
            except Exception:
                continue
            if info.get("formats") or info.get("url"):
                sources.append({"url": info.get("webpage_url") or cand, "info": info})
    if not sources:
        raise UserError("No video was found on this page.")

    first = dict(sources[0]["info"])
    title = page_title(html)
    if title and (len(sources) > 1 or first.get("extractor_key") in (None, "Generic")):
        first["title"] = title
    first["_slaxx_sources"] = sources
    first["_slaxx_referer"] = url
    first["webpage_url"] = sources[0]["url"]
    return first


def fetch_info(url, browser=None, on_status=None):
    """Ask the website what it has, trying one method after another.
    Returns (info, note)."""
    methods = check_methods(url)
    errors = []
    for i, method in enumerate(methods):
        if i and on_status:
            on_status(f"That didn't work – trying another way ({i + 1}/{len(methods)}): "
                      f"{method['name']}…")
        logger = _QuietLogger()
        raw = ""
        try:
            if method["key"] == "scan":
                info, note = scan_page(url, browser), ""
                sources = info.get("_slaxx_sources") or []
                if len(sources) > 1:
                    note = f"Found {len(sources)} videos on this page – all are listed."
            else:
                with yt_dlp.YoutubeDL(base_options(logger, browser, method["opts"])) as ydl:
                    info = ydl.extract_info(url, download=False)
                info, note = _first_entry(info)
            if not (info.get("formats") or info.get("url")):
                raise UserError("No video was found on this page.")
            info["_slaxx_method"] = method["key"]
            info["_slaxx_method_name"] = method["name"]
            return info, note
        except UserError as exc:
            message = str(exc)
        except Exception as exc:
            raw = logger.last_error or str(exc)
            message = friendly_error(raw, browser)
        errors.append(message)
        if _is_final(raw):
            break
    raise UserError(_best_error(errors))


class _Failed(Exception):
    def __init__(self, raw, message):
        super().__init__(message)
        self.raw = raw


def _download_attempts(url, choice, method):
    """(label, format selector, extra yt-dlp options) to try, in order."""
    base = method_opts(method)
    if choice.get("referer"):
        base["http_headers"] = {"Referer": choice["referer"]}
    sel = choice["selector"]
    imp = _impersonate_opts() if impersonation_available() and "impersonate" not in base else None
    attempts = [("the normal way", sel, base)]
    if imp:
        attempts.append(("pretending to be a normal web browser", sel, {**base, **imp}))
    if is_youtube(url) and method != "yt-players":
        attempts.append(("other YouTube players", sel, {**base, **YT_PLAYERS}))
    simpler = "ba/b" if choice["kind"] == "audio" else "bv*+ba/b"
    if simpler != sel:
        attempts.append(("a simpler format", simpler, {**base, **(imp or {})}))
    if sel != "b" and simpler != "b":
        attempts.append(("the single best file", "b", {**base, **(imp or {})}))
    return attempts


def run_download(url, choice, target, stop_event, on_progress, browser=None, method=None):
    """Download one choice to target (its extension may change, e.g. to .mkv).
    If a way fails, others are tried. Returns the path of the finished file.
    Raises DownloadCancelled or UserError."""
    stem, _ext = os.path.splitext(target)
    attempts = _download_attempts(url, choice, method)
    errors = []
    for i, (label, selector, extra) in enumerate(attempts):
        if i:
            remove_leftovers(stem)
            on_progress(0, f"That didn't work – trying another way ({i + 1}/{len(attempts)}): {label}…")
        try:
            return _download_once(url, choice, selector, target, stop_event, on_progress, browser, extra)
        except DownloadCancelled:
            raise
        except _Failed as exc:
            errors.append(str(exc))
            if _is_final(exc.raw):
                break
    raise UserError(_best_error(errors))


def _download_once(url, choice, selector, target, stop_event, on_progress, browser, extra):
    logger = _QuietLogger()
    stem, _ext = os.path.splitext(target)
    parts = {"n": 0, "current": None, "final": None}
    merging = "+" in selector

    def progress_hook(d):
        if stop_event.is_set():
            raise DownloadCancelled()
        status = d.get("status")
        if status == "finished":
            parts["final"] = d.get("filename") or parts["final"]
        elif status == "downloading":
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
            elif done:
                bits.append(human_size(done).lstrip("~"))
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
            on_progress(pct, f"Downloading {what}…  " + "  ·  ".join(bits))

    def pp_hook(d):
        if d.get("status") == "started":
            msg = ("Converting to MP3…" if choice["kind"] == "audio"
                   else "Joining video and sound…" if merging else "Finishing…")
            on_progress(100, msg)
        elif d.get("status") == "finished":
            path = (d.get("info_dict") or {}).get("filepath")
            if path:
                parts["final"] = path

    opts = base_options(logger, browser, extra)
    opts.update({
        "format": selector,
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
        opts["merge_output_format"] = "mp4/mkv"   # MKV only if MP4 can't hold the codecs

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Exception as exc:
        if stop_event.is_set() or isinstance(exc, DownloadCancelled):
            remove_leftovers(stem)
            raise DownloadCancelled() from exc
        raw = logger.last_error or str(exc)
        raise _Failed(raw, friendly_error(raw, browser)) from exc

    final = parts["final"]
    if not final or not os.path.isfile(final):
        final = f"{stem}.{choice['ext']}"
    if not os.path.isfile(final):
        found = [p for p in glob.glob(glob.escape(stem) + ".*")
                 if not p.endswith((".part", ".ytdl"))]
        if not found:
            raise _Failed("", "The download finished, but the file could not be found.")
        final = found[0]
    return final


def record_live(choice, target, stop_event, on_status, browser=None, method=None):
    """Record a running live stream until stop_event is set or it ends.
    If picture and sound come as two streams, both are recorded at the same
    time and joined. Returns (final_path, note)."""
    logger = _QuietLogger()
    fmt = choice["fmt"]
    audio_fmt = choice.get("audio_fmt")
    stem = os.path.splitext(target)[0]
    part = stem + ".recording.part"
    audio_part = stem + ".recording-sound.part" if audio_fmt else None
    started = time.time()
    sound = {"bytes": 0, "result": None, "error": None}
    audio_meta = {}
    audio_stop = threading.Event()

    def report(seconds, written):
        total = written + sound["bytes"]
        on_status(f"● Recording{' picture + sound' if audio_fmt else ''}…  "
                  f"{human_duration(seconds) or '0:00'} recorded"
                  f"  ·  {human_size(total).lstrip('~')}"
                  f"  ·  running for {human_duration(time.time() - started) or '0:00'}")

    def cleanup(*paths):
        for p in paths:
            try:
                if p:
                    os.remove(p)
            except OSError:
                pass

    extra = method_opts(method)
    if choice.get("referer"):
        extra["http_headers"] = {"Referer": choice["referer"]}
    try:
        with yt_dlp.YoutubeDL(base_options(logger, browser, extra)) as ydl:
            def fetcher(headers):
                def fetch(url):
                    with ydl.urlopen(YtRequest(url, headers=headers)) as resp:
                        return resp.read()
                return fetch

            audio_thread = None
            if audio_fmt:
                class _Either:          # stop the sound when the user stops or the picture ends
                    def is_set(self):
                        return stop_event.is_set() or audio_stop.is_set()

                    def wait(self, timeout):
                        end = time.time() + timeout
                        while time.time() < end:
                            if self.is_set():
                                return True
                            time.sleep(0.2)
                        return self.is_set()

                def sound_worker():
                    def sound_report(_seconds, written):
                        sound["bytes"] = written
                    try:
                        sound["result"] = record_hls(
                            fetcher(dict(audio_fmt.get("http_headers") or {})), audio_fmt["url"],
                            audio_part, _Either(), sound_report, meta=audio_meta)
                    except Exception as exc:
                        sound["error"] = exc

                audio_thread = threading.Thread(target=sound_worker, daemon=True)
                audio_thread.start()
            try:
                result = record_hls(fetcher(dict(fmt.get("http_headers") or {})), fmt["url"], part,
                                    stop_event, report)
            finally:
                audio_stop.set()
                if audio_thread:
                    audio_thread.join(timeout=60)
    except Exception as exc:
        if os.path.isfile(part) and os.path.getsize(part) > 0:
            result = "lost"
        else:
            cleanup(part, audio_part)
            if isinstance(exc, RuntimeError):
                raise UserError(str(exc)) from exc
            raise UserError(friendly_error(logger.last_error or str(exc), browser)) from exc

    if not os.path.isfile(part) or os.path.getsize(part) == 0:
        cleanup(part, audio_part)
        raise DownloadCancelled("Nothing was recorded.")

    notes = []
    if audio_part and (not os.path.isfile(audio_part) or os.path.getsize(audio_part) == 0):
        cleanup(audio_part)
        audio_part = None
        notes.append("The sound stream could not be recorded, so the recording has no sound.")

    on_status("Saving the recording…")
    ffmpeg = find_ffmpeg()
    try:
        final = finalize_recording(ffmpeg, part, target, choice.get("mp3"), audio_part,
                                   audio_meta.get("first_stamp"))
    except RuntimeError as exc:
        raise UserError(str(exc)) from exc
    if not notes and not has_sound(ffmpeg, final):
        notes.append("Note: this recording has no sound – the live stream didn't send any.")
    notes.insert(0, {"ended": "The live stream has ended.",
                     "lost": "The connection to the live stream was lost."}.get(result, ""))
    return final, "\n".join(n for n in notes if n)


# --------------------------------------------------------------------------
# Settings (last folder, all-streams view, browser login)
# --------------------------------------------------------------------------

def find_asset(name):
    for base in _bundle_dirs():
        path = os.path.join(base, "assets", name)
        if os.path.isfile(path):
            return path
    return None


def load_logo(size):
    path = find_asset(f"logo-{size}.png")
    if not path:
        return None
    try:
        return tk.PhotoImage(file=path)
    except Exception:
        return None


def load_settings():
    for path in (CONFIG_PATH, OLD_CONFIG_PATH):     # keep settings of the old "YouTube Downloader"
        try:
            with open(path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            continue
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
        icon = load_logo(64)
        if icon is not None:
            self._icon = icon
            try:
                root.iconphoto(True, icon)
            except tk.TclError:
                pass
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
        settings_menu = tk.Menu(menubar, tearoff=False)
        login_menu = tk.Menu(settings_menu, tearoff=False)
        self.browser_var = tk.StringVar(value=self.settings.get("browser") or "")
        for name, key in BROWSERS:
            if key == "safari" and sys.platform != "darwin":
                continue
            login_menu.add_radiobutton(label=name, value=key or "", variable=self.browser_var,
                                       command=self._browser_changed)
        settings_menu.add_cascade(label="Use login from browser", menu=login_menu)
        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="Supported websites", command=self.show_sites)
        help_menu.add_command(label=f"About {APP_NAME}", command=self.show_about)
        menubar.add_cascade(label="File", menu=file_menu)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        menubar.add_cascade(label="Help", menu=help_menu)
        self.root.config(menu=menubar)

    def _build_widgets(self):
        pad = {"padx": 14}
        frame = ttk.Frame(self.root, padding=(0, 10, 0, 12))
        frame.pack(fill="both", expand=True)

        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(0, 10), **pad)
        self._logo = load_logo(48)
        if self._logo is not None:
            ttk.Label(header, image=self._logo).pack(side="left", padx=(0, 10))
        names = ttk.Frame(header)
        names.pack(side="left")
        ttk.Label(names, text=APP_NAME, font=("TkDefaultFont", 16, "bold")).pack(anchor="w")
        ttk.Label(names, text=f"Version {VERSION}  ·  by {AUTHOR}", foreground="#667").pack(anchor="w")

        ttk.Label(frame, text="1.  Paste a link – YouTube or any other website with a video or live stream:"
                  ).pack(anchor="w", **pad)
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
        ttk.Label(frame, textvariable=self.status_var, foreground="#555", wraplength=600,
                  justify="left").pack(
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

    def _browser_changed(self):
        browser = self.browser_var.get() or None
        self.settings["browser"] = browser
        save_settings(self.settings)
        if browser:
            name = dict((v, k) for k, v in BROWSERS)[browser]
            messagebox.showinfo(APP_NAME, f"The app now uses your login from {name}.\n\n"
                                          "This helps with websites that only show videos to "
                                          "logged-in users. Log in there first. If it can't read "
                                          f"the login, close {name} and try again.")
        self.status_var.set("Login from browser: " + (
            dict((v, k) for k, v in BROWSERS)[browser] if browser else "off"))

    def show_sites(self):
        count = ""
        try:
            from yt_dlp.extractor import gen_extractor_classes
            count = f" ({sum(1 for _ in gen_extractor_classes()) - 1:,} websites)"
        except Exception:
            pass
        messagebox.showinfo(
            "Supported websites",
            f"Besides YouTube, the app knows many video websites{count} – for example "
            "Vimeo, Dailymotion, Twitch, ARD and ZDF Mediathek, arte, X/Twitter, Reddit, "
            "SoundCloud, Bandcamp and TikTok.\n\n"
            "For other pages it looks for a video in the page itself.\n\n"
            "If something doesn't work, SlaxxDOWNLOAD tries other ways by itself: it pretends "
            "to be a normal web browser, uses other YouTube players, searches the page for a "
            "video player and finally scans the page for video files. Downloads that fail are "
            "retried the same way, if needed with a simpler format.\n\n"
            "Some websites only show videos to logged-in users: use Settings › Use login "
            "from browser.\n\nCopy-protected (DRM) videos, e.g. from Netflix or Disney+, "
            "can't be downloaded.")

    def show_about(self):
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME}\nVersion {VERSION}\nby {AUTHOR}\n\n"
            "Free software under the MIT License.\n"
            "Powered by yt-dlp, FFmpeg, Deno and curl_cffi.\n\n"
            "Please only download videos you made yourself or are allowed to "
            "download. Many websites' terms of service restrict downloading.",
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
        text = self.url_var.get().strip()
        if not text:
            self.status_var.set("Please paste a link first.")
            return
        url = normalize_url(text)
        if not url:
            messagebox.showwarning(APP_NAME, "That doesn't look like a link.\n\n"
                                             "Example: https://www.youtube.com/watch?v=…\n"
                                             "or the address of any page with a video.")
            return
        self.url_var.set(url)
        self.info = None
        self.choices = []
        self.listbox.delete(0, "end")
        self.title_var.set("")
        self.progress.config(mode="indeterminate")
        self.progress.start(12)
        self.status_var.set("Asking the website which qualities are available…")
        self.set_busy(True, "check")
        threading.Thread(target=self._worker_check, args=(url,), daemon=True).start()

    def _worker_check(self, url):
        try:
            info, note = fetch_info(url, self.settings.get("browser"),
                                    on_status=lambda msg: self.events.put(("live", msg)))
            self.events.put(("checked", (info, note)))
        except Exception as exc:
            self.events.put(("error", str(exc) if isinstance(exc, UserError)
                             else friendly_error(str(exc))))

    def _on_checked(self, info, note=""):
        self.info = info
        self.check_note = note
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
                hint = ("This is a live stream. Pick a quality, then Start recording "
                        "– Stop ends it.")
                if live_has_separate_sound(self.info):
                    hint += ("  This stream sends picture and sound separately – both are "
                             "recorded and joined automatically.")
                self.status_var.set(hint)
            else:
                n = len(self.choices)
                self.status_var.set(f"{n} streams. Pick one and click Download." if self.all_var.get()
                                    else "Pick a quality and click Download.")
            site = self.info.get("extractor_key") or ""
            extra = []
            if site and site.lower() not in ("youtube", "generic"):
                extra.append(f"Found on {self.info.get('webpage_url_domain') or site}.")
            if getattr(self, "check_note", ""):
                extra.append(self.check_note)
            if self.info.get("_slaxx_method") not in (None, "standard"):
                extra.append(f"(Found by {self.info.get('_slaxx_method_name')}.)")
            if extra:
                self.status_var.set(" ".join(extra) + "  " + self.status_var.get())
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
            threading.Thread(target=self._worker_live,
                             args=(choice, target, self.info.get("_slaxx_method")), daemon=True).start()
        else:
            self.progress.config(mode="determinate", value=0)
            self.status_var.set("Starting download…")
            self.set_busy(True, "download")
            url = choice.get("url") or self.info.get("webpage_url") or self.url_var.get().strip()
            threading.Thread(target=self._worker_download,
                             args=(url, choice, target, self.info.get("_slaxx_method")),
                             daemon=True).start()

    def _worker_download(self, url, choice, target, method=None):
        try:
            final = run_download(url, choice, target, self.stop_event,
                                 lambda pct, msg: self.events.put(("progress", pct, msg)),
                                 self.settings.get("browser"), method)
            ffmpeg = find_ffmpeg()
            if choice["kind"] == "video" and ffmpeg and not has_sound(ffmpeg, final):
                final += "\n\nNote: this video has no sound – the website didn't offer any."
            self.events.put(("done", final))
        except DownloadCancelled:
            self.events.put(("cancelled", None))
        except Exception as exc:
            self.events.put(("error", str(exc) if isinstance(exc, UserError)
                             else friendly_error(str(exc))))

    def _worker_live(self, choice, target, method=None):
        try:
            final, note = record_live(choice, target, self.stop_event,
                                      lambda msg: self.events.put(("live", msg)),
                                      self.settings.get("browser"), method)
            self.events.put(("done", final if not note else f"{final}\n\n{note}"))
        except DownloadCancelled as exc:
            msg = str(exc)
            self.events.put(("cancelled", msg if msg and "cancelled" not in msg.lower() else None))
        except Exception as exc:
            self.events.put(("error", str(exc) if isinstance(exc, UserError)
                             else friendly_error(str(exc))))

    # ---- event loop between worker threads and the window -----------------

    def _poll_events(self):
        try:
            while True:
                event = self.events.get_nowait()
                kind = event[0]
                if kind == "checked":
                    self._stop_spinner()
                    self.set_busy(False)
                    self._on_checked(*event[1])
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
