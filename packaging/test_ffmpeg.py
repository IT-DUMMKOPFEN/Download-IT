"""Checks that the mini FFmpeg can do the jobs the app needs.

Usage: python test_ffmpeg.py <dir-with-ffmpeg-and-ffprobe>
"""
import math
import os
import struct
import subprocess
import sys
import tempfile
import wave

bindir = sys.argv[1]
exe = ".exe" if os.name == "nt" else ""
ffmpeg = os.path.join(bindir, "ffmpeg" + exe)
ffprobe = os.path.join(bindir, "ffprobe" + exe)


def run(*args):
    print("+", " ".join(args))
    subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


with tempfile.TemporaryDirectory() as tmp:
    wav = os.path.join(tmp, "tone.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(44100)
        frames = b"".join(
            struct.pack("<hh", v, v)
            for v in (int(8000 * math.sin(2 * math.pi * 440 * i / 44100)) for i in range(44100))
        )
        w.writeframes(frames)

    mp3 = os.path.join(tmp, "tone.mp3")
    run(ffmpeg, "-y", "-loglevel", "error", "-i", wav, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", mp3)
    run(ffmpeg, "-y", "-loglevel", "error", "-i", mp3, "-ac", "1", "-ar", "22050", "-c:a", "libmp3lame",
        os.path.join(tmp, "resampled.mp3"))
    run(ffmpeg, "-y", "-loglevel", "error", "-i", mp3, "-c", "copy", os.path.join(tmp, "copy.mkv"))
    run(ffmpeg, "-y", "-loglevel", "error", "-i", mp3, "-c", "copy", "-f", "mp4", os.path.join(tmp, "copy.mp4"))
    run(ffprobe, "-loglevel", "error", "-show_streams", os.path.join(tmp, "copy.mp4"))

    for path in (mp3, os.path.join(tmp, "copy.mp4")):
        assert os.path.getsize(path) > 1000, path

print("mini FFmpeg OK")
