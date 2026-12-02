"""End-to-end check with the real YouTube: video+sound to MP4 and sound to MP3,
using exactly the bundled FFmpeg and Deno.

Usage: python test_download.py <ffmpeg-dir> <deno-path>
YouTube sometimes blocks data-centre IPs, so CI treats a failure as a warning.
"""
import os
import sys
import tempfile

import yt_dlp

ffmpeg_dir, deno = sys.argv[1], sys.argv[2]
URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"  # "Me at the zoo", 19 seconds

base = {"quiet": True, "no_warnings": True, "noplaylist": True,
        "ffmpeg_location": ffmpeg_dir, "js_runtimes": {"deno": {"path": deno}}}

with tempfile.TemporaryDirectory() as tmp:
    with yt_dlp.YoutubeDL(base) as ydl:
        info = ydl.extract_info(URL, download=False)
    heights = sorted({f["height"] for f in info["formats"] if f.get("height")})
    print("qualities:", heights)

    video = dict(base, format="bv*+ba/b", merge_output_format="mp4",
                 outtmpl=os.path.join(tmp, "video.%(ext)s"))
    with yt_dlp.YoutubeDL(video) as ydl:
        ydl.download([URL])

    audio = dict(base, format="ba/b", outtmpl=os.path.join(tmp, "audio.%(ext)s"),
                 postprocessors=[{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                  "preferredquality": "192"}])
    with yt_dlp.YoutubeDL(audio) as ydl:
        ydl.download([URL])

    files = {f: os.path.getsize(os.path.join(tmp, f)) for f in os.listdir(tmp)}
    print("files:", files)
    assert files.get("video.mp4", 0) > 10_000 and files.get("audio.mp3", 0) > 10_000

print("real download OK")
