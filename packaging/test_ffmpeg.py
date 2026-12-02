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
    r = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode:
        print(r.stdout)
        raise SystemExit(f"FAILED ({r.returncode}): {' '.join(args)}")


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

# ---------------------------------------------------------------------------
# Optional: YouTube-like files made with a full FFmpeg (2nd argument), then
# merged / converted by the mini FFmpeg exactly the way yt-dlp does it.
# ---------------------------------------------------------------------------
if len(sys.argv) > 2:
    full = sys.argv[2]
    with tempfile.TemporaryDirectory() as tmp:
        def t(name):
            return os.path.join(tmp, name)

        src = ["-f", "lavfi", "-i", "testsrc=size=320x240:rate=25:duration=2"]
        snd = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
        run(full, "-y", "-loglevel", "error", *src, "-c:v", "libx264", "-pix_fmt", "yuv420p", t("v_h264.mp4"))
        run(full, "-y", "-loglevel", "error", *src, "-c:v", "libvpx-vp9", "-b:v", "200k", t("v_vp9.webm"))
        run(full, "-y", "-loglevel", "error", *src, "-c:v", "libaom-av1", "-cpu-used", "8", "-b:v", "100k",
            t("v_av1.mp4"))
        run(full, "-y", "-loglevel", "error", *snd, "-c:a", "aac", t("a.m4a"))
        run(full, "-y", "-loglevel", "error", *snd, "-c:a", "libopus", t("a_opus.webm"))

        for video in ("v_h264.mp4", "v_vp9.webm", "v_av1.mp4"):
            for audio in ("a.m4a", "a_opus.webm"):
                out = t(f"merged_{video}_{audio}.mp4")
                run(ffmpeg, "-y", "-loglevel", "error", "-i", "file:" + t(video), "-i", "file:" + t(audio),
                    "-c", "copy", "-map", "0:v:0", "-map", "1:a:0", "-movflags", "+faststart", "file:" + out)
                probe = subprocess.run([ffprobe, "-loglevel", "error", "-show_entries", "stream=codec_type",
                                        "-of", "csv=p=0", out], capture_output=True, text=True)
                if probe.returncode:
                    raise SystemExit(f"ffprobe failed on {out}:\n{probe.stderr}")
                kinds = sorted(probe.stdout.split())
                assert kinds == ["audio", "video"], (out, kinds)

        for audio in ("a.m4a", "a_opus.webm"):
            out = t(f"{audio}.mp3")
            run(ffmpeg, "-y", "-loglevel", "error", "-i", "file:" + t(audio), "-vn", "-acodec", "libmp3lame",
                "-b:a", "192k", "file:" + out)
            assert os.path.getsize(out) > 1000

    print("YouTube-style merge + MP3 OK (H.264/VP9/AV1 x AAC/Opus)")
