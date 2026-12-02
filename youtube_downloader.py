#!/usr/bin/env python3
"""
YouTube Downloader 0.1a
by IT-Dummkopfen

A deliberately simple YouTube downloader:
  1. paste a link, 2. check the video, 3. pick a quality, 4. choose where to save.

Powered by yt-dlp (downloading) and FFmpeg (joining video + audio / MP3).
"""

import io
import json
import os
import queue
import re
import shutil
import sys
import threading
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
except ImportError:  # handled nicely in the GUI
    yt_dlp = None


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
# Helpers: turning yt-dlp data into simple choices
# --------------------------------------------------------------------------

QUALITY_NAMES = {4320: "8K", 2160: "4K", 1440: "2K", 1080: "Full HD", 720: "HD"}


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


def build_choices(info):
    """Return a list of dicts: label, selector, kind ('video'/'audio'), ext."""
    formats = info.get("formats") or []

    audio_only = [f for f in formats
                  if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    best_audio = max(audio_only, key=lambda f: (f.get("ext") == "m4a", f.get("abr") or 0),
                     default=None)

    # one representative format per height (prefer MP4, then higher bitrate)
    by_height = {}
    for f in formats:
        height = f.get("height")
        if not height or f.get("vcodec") in (None, "none"):
            continue
        current = by_height.get(height)
        key = (f.get("ext") == "mp4", f.get("tbr") or 0)
        if current is None or key > (current.get("ext") == "mp4", current.get("tbr") or 0):
            by_height[height] = f

    choices = []
    for height in sorted(by_height, reverse=True):
        f = by_height[height]
        width = f.get("width")
        # vertical videos (Shorts): name the quality by the short side
        label_px = min(width, height) if width else height
        fps = f.get("fps") or 0
        name = f"{label_px}p" + ("60" if fps >= 50 else "")
        nice = QUALITY_NAMES.get(label_px)
        if nice:
            name += f"  ({nice})"
        total = _size_of(f)
        if f.get("acodec") in (None, "none"):
            total += _size_of(best_audio)
        choices.append({
            "label": f"Video {name}  –  MP4  –  {human_size(total)}",
            "selector": (f"bv*[height={height}][ext=mp4]+ba[ext=m4a]/"
                         f"bv*[height={height}]+ba/b[height={height}]"),
            "kind": "video",
            "ext": "mp4",
        })

    if best_audio or choices:
        choices.append({
            "label": f"Audio only  –  MP3  –  {human_size(_size_of(best_audio))}",
            "selector": "ba/b",
            "kind": "audio",
            "ext": "mp3",
        })
    return choices


def friendly_error(text):
    t = (text or "").lower()
    if "private video" in t:
        return "This video is private."
    if "sign in to confirm your age" in t or "age-restricted" in t:
        return "This video is age-restricted and can't be downloaded without signing in."
    if "members-only" in t or "join this channel" in t:
        return "This video is for channel members only."
    if "video unavailable" in t or "not available" in t:
        return "This video is not available (deleted, blocked in your country, or the link is wrong)."
    if "unsupported url" in t or "is not a valid url" in t:
        return "That doesn't look like a YouTube link."
    if "live event" in t or "premieres in" in t:
        return "This live stream or premiere hasn't started yet."
    if "ffmpeg" in t:
        return "FFmpeg is missing, so video and sound can't be joined."
    if "sign in to confirm you" in t and "bot" in t:
        return "YouTube is asking for a bot check right now. Please try again later."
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


# --------------------------------------------------------------------------
# Settings (just the last folder)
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
        self.settings = load_settings()

        root.title(f"{APP_NAME} {VERSION}")
        root.minsize(560, 470)
        if sys.platform.startswith("linux"):
            try:
                ttk.Style().theme_use("clam")
            except tk.TclError:
                pass

        self._build_menu()
        self._build_widgets()
        root.after(100, self._poll_events)

        if yt_dlp is None:
            messagebox.showerror(APP_NAME, "The yt-dlp library is missing.\n\n"
                                           "Please install it with:\n  pip install \"yt-dlp[default]\"")

    # ---- layout ---------------------------------------------------------

    def _build_menu(self):
        menubar = tk.Menu(self.root)
        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Quit", command=self.root.quit)
        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label=f"About {APP_NAME}", command=self.show_about)
        menubar.add_cascade(label="File", menu=file_menu)
        menubar.add_cascade(label="Help", menu=help_menu)
        self.root.config(menu=menubar)

    def _build_widgets(self):
        pad = {"padx": 14}
        frame = ttk.Frame(self.root, padding=(0, 12, 0, 12))
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="1.  Paste the YouTube link:").pack(anchor="w", **pad)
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
        ttk.Label(frame, textvariable=self.title_var, font=("TkDefaultFont", 11, "bold"),
                  wraplength=520, justify="left").pack(anchor="w", **pad)

        ttk.Label(frame, text="3.  Choose a quality:").pack(anchor="w", pady=(8, 4), **pad)
        list_frame = ttk.Frame(frame)
        list_frame.pack(fill="both", expand=True, **pad)
        self.listbox = tk.Listbox(list_frame, height=8, activestyle="none",
                                  exportselection=False)
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.listbox.yview)
        self.listbox.configure(yscrollcommand=scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")
        self.listbox.bind("<Double-Button-1>", lambda _e: self.start_download())

        self.download_btn = ttk.Button(frame, text="4.  Download…", command=self.start_download,
                                       state="disabled")
        self.download_btn.pack(anchor="w", pady=(10, 8), **pad)

        self.progress = ttk.Progressbar(frame, mode="determinate", maximum=100)
        self.progress.pack(fill="x", **pad)
        self.status_var = tk.StringVar(value="Ready.")
        ttk.Label(frame, textvariable=self.status_var, foreground="#555").pack(
            anchor="w", pady=(4, 0), **pad)

        self.url_entry.focus_set()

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

    def set_busy(self, busy):
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.check_btn.config(state=state)
        self.paste_btn.config(state=state)
        self.url_entry.config(state=state)
        self.download_btn.config(state="disabled" if busy or not self.choices else "normal")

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
        self.set_busy(True)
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
        self.choices = build_choices(info)
        title = info.get("title") or "Untitled video"
        dur = human_duration(info.get("duration"))
        self.title_var.set(f"{title}  ({dur})" if dur else title)
        for choice in self.choices:
            self.listbox.insert("end", "  " + choice["label"])
        if self.choices:
            # preselect 1080p (or the best below it) – a sensible default
            pick = 0
            for i, c in enumerate(self.choices):
                if c["kind"] == "video" and re.match(r"Video (\d+)", c["label"]) and \
                        int(re.match(r"Video (\d+)", c["label"]).group(1)) <= 1080:
                    pick = i
                    break
            self.listbox.selection_set(pick)
            self.listbox.see(pick)
            self.status_var.set("Pick a quality and click Download.")
        else:
            self.status_var.set("No downloadable formats found for this video.")

    # ---- step 4: download ----------------------------------------------

    def start_download(self):
        if self.busy or not self.choices:
            return
        sel = self.listbox.curselection()
        if not sel:
            messagebox.showinfo(APP_NAME, "Please choose a quality first.")
            return
        choice = self.choices[sel[0]]

        if not find_ffmpeg():
            messagebox.showerror(APP_NAME, "FFmpeg was not found, so video and sound can't be "
                                           "joined (and MP3 can't be made).\n\n"
                                           "Please install FFmpeg or use the packaged app.")
            return

        ext = choice["ext"]
        initial_dir = self.settings.get("last_folder") or os.path.expanduser("~")
        if not os.path.isdir(initial_dir):
            initial_dir = os.path.expanduser("~")
        target = filedialog.asksaveasfilename(
            title="Where should the file be saved?",
            initialdir=initial_dir,
            initialfile=f"{safe_filename(self.info.get('title'))}.{ext}",
            defaultextension=f".{ext}",
            filetypes=[(ext.upper(), f"*.{ext}"), ("All files", "*.*")],
        )
        if not target:
            return
        self.settings["last_folder"] = os.path.dirname(target)
        save_settings(self.settings)

        self.progress.stop()
        self.progress.config(mode="determinate", value=0)
        self.status_var.set("Starting download…")
        self.set_busy(True)
        url = self.info.get("webpage_url") or self.url_var.get().strip()
        threading.Thread(target=self._worker_download, args=(url, choice, target),
                         daemon=True).start()

    def _worker_download(self, url, choice, target):
        logger = _QuietLogger()
        stem, _ext = os.path.splitext(target)
        parts = {"n": 0, "current": None}

        def progress_hook(d):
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
                what = "video" if choice["kind"] == "video" and parts["n"] == 1 else "sound"
                if choice["kind"] == "audio":
                    what = "sound"
                self.events.put(("progress", pct, f"Downloading {what}…  " + "  ·  ".join(bits)))

        def pp_hook(d):
            if d.get("status") == "started":
                msg = ("Converting to MP3…" if choice["kind"] == "audio"
                       else "Joining video and sound…")
                self.events.put(("progress", 100, msg))

        opts = base_options(logger)
        opts.update({
            "format": choice["selector"],
            "outtmpl": stem.replace("%", "%%") + ".%(ext)s",
            "overwrites": True,
            "progress_hooks": [progress_hook],
            "postprocessor_hooks": [pp_hook],
        })
        if choice["kind"] == "video":
            opts["merge_output_format"] = "mp4"
        else:
            opts["postprocessors"] = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }]

        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url])
            final = f"{stem}.{choice['ext']}"
            self.events.put(("done", final))
        except Exception as exc:
            self.events.put(("error", friendly_error(logger.last_error or str(exc))))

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
                elif kind == "done":
                    self.set_busy(False)
                    self.progress.config(value=100)
                    self.status_var.set("Done!  Saved as " + os.path.basename(event[1]))
                    messagebox.showinfo(APP_NAME, f"Download finished!\n\n{event[1]}")
                elif kind == "error":
                    self._stop_spinner()
                    self.set_busy(False)
                    self.progress.config(value=0)
                    self.status_var.set("Something went wrong.")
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
