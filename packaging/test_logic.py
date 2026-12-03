"""Checks the stream lists with data shaped like real yt-dlp results.

Usage: python test_logic.py
"""
import os
import sys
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

VOD = {"title": "Test", "duration": 212, "live_status": "not_live", "formats": [
    {"format_id": "sb0", "ext": "mhtml", "vcodec": "none", "acodec": "none", "format_note": "storyboard"},
    {"format_id": "139", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.5", "abr": 48, "filesize": 1_200_000},
    {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129, "filesize": 3_400_000,
     "language": "en", "format_note": "medium, original", "language_preference": 10},
    {"format_id": "140-1", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 129,
     "filesize": 3_400_000, "language": "de", "format_note": "German"},
    {"format_id": "251", "ext": "webm", "vcodec": "none", "acodec": "opus", "abr": 135, "filesize": 3_600_000},
    {"format_id": "18", "ext": "mp4", "vcodec": "avc1.42001E", "acodec": "mp4a.40.2", "height": 360,
     "width": 640, "fps": 30, "tbr": 500, "filesize": 13_000_000},
    {"format_id": "137", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none", "height": 1080,
     "width": 1920, "fps": 30, "vbr": 4400, "tbr": 4400, "filesize": 110_000_000},
    {"format_id": "248", "ext": "webm", "vcodec": "vp9", "acodec": "none", "height": 1080,
     "width": 1920, "fps": 30, "tbr": 2600, "filesize": 70_000_000},
    {"format_id": "399", "ext": "mp4", "vcodec": "av01.0.08M.08", "acodec": "none", "height": 1080,
     "width": 1920, "fps": 30, "tbr": 2000, "filesize": 50_000_000},
    {"format_id": "337", "ext": "webm", "vcodec": "vp09.02.51.10.01.09.16.09.00", "acodec": "none",
     "height": 2160, "width": 3840, "fps": 60, "tbr": 30000, "dynamic_range": "HDR10",
     "filesize_approx": 800_000_000},
]}

LIVE = {"title": "Lofi radio 2026-12-03 12:00", "live_status": "is_live", "is_live": True, "formats": [
    {"format_id": "91", "ext": "mp4", "protocol": "m3u8_native", "url": "https://x/91.m3u8",
     "vcodec": "avc1.4d400c", "acodec": "mp4a.40.5", "height": 144, "width": 256, "tbr": 290},
    {"format_id": "95", "ext": "mp4", "protocol": "m3u8_native", "url": "https://x/95.m3u8",
     "vcodec": "avc1.4d401f", "acodec": "mp4a.40.2", "height": 720, "width": 1280, "tbr": 2600},
    {"format_id": "96", "ext": "mp4", "protocol": "m3u8_native", "url": "https://x/96.m3u8",
     "vcodec": "avc1.640028", "acodec": "mp4a.40.2", "height": 1080, "width": 1920, "tbr": 4600},
    {"format_id": "234", "ext": "mp4", "protocol": "m3u8_native", "url": "https://x/234.m3u8",
     "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128},
    {"format_id": "dash1", "ext": "mp4", "protocol": "http_dash_segments", "url": "https://x/d",
     "vcodec": "avc1", "acodec": "none", "height": 1440},
]}

simple = app.build_choices(VOD)
print("\n".join(c["label"] for c in simple))
assert [c["height"] for c in simple if c["kind"] == "video"] == [2160, 1080, 360]
assert simple[-1]["kind"] == "audio" and simple[-1]["ext"] == "mp3"
assert simple[app.default_pick(simple)]["height"] == 1080

print()
full = app.build_all_choices(VOD, add_sound=True)
print("\n".join(c["label"] for c in full))
ids = [c["label"].rsplit("[", 1)[1].rstrip("]") for c in full]
assert "sb0" not in ids and len(full) == 9, ids
assert ids[0] == "337" and "HDR" in full[0]["label"] and "VP9" in full[0]["label"]
v137 = full[ids.index("137")]
assert v137["selector"].startswith("137+ba") and v137["ext"] == "mp4"
assert "+ best sound" in full[ids.index("248")]["label"] and " MP4 " in full[ids.index("248")]["label"]
assert full[ids.index("18")]["selector"] == "18"                      # already has sound
a251 = full[ids.index("251")]
assert a251["selector"] == "251" and a251["ext"] == "webm"
assert "de" in full[ids.index("140-1")]["label"]
assert "original" in full[ids.index("140")]["label"]
no_sound = app.build_all_choices(VOD, add_sound=False)
assert no_sound[ids.index("137")]["selector"] == "137" and no_sound[ids.index("248")]["ext"] == "webm"
assert "video only" in no_sound[ids.index("248")]["label"] and "WEBM" in no_sound[ids.index("248")]["label"]

print()
live = app.build_choices(LIVE)
print("\n".join(c["label"] for c in live))
assert [c["fmt"]["format_id"] for c in live] == ["96", "95", "91", "234"]
assert live[-1]["mp3"] and live[0]["ext"] == "mp4"
live_all = app.build_all_choices(LIVE)
assert all(c["kind"] == "live" for c in live_all) and len(live_all) == 4   # no DASH

# leftovers after a cancel: only yt-dlp pieces are removed
import tempfile
with tempfile.TemporaryDirectory() as tmp:
    stem = os.path.join(tmp, "My [video]")
    keep = [stem + ".final.mp4", stem + " other.mp4", os.path.join(tmp, "x.part")]
    drop = [stem + ".f137.mp4.part", stem + ".f251.webm", stem + ".mp4.part", stem + ".mp4.ytdl",
            stem + ".f140-1.m4a.part-Frag3"]
    for p in keep + drop:
        open(p, "w").close()
    app.remove_leftovers(stem)
    left = sorted(os.listdir(tmp))
    assert left == sorted(os.path.basename(p) for p in keep), left

# ---- other websites -----------------------------------------------------
N = app.normalize_url
assert N("https://vimeo.com/123") == "https://vimeo.com/123"
assert N("www.zdf.de/video") == "https://www.zdf.de/video"
assert N("youtu.be/abc") == "https://youtu.be/abc"
assert N("  <https://x.org/a>  ") == "https://x.org/a"
assert N("hello world") is None and N("ftp://x.org/f") is None and N("nolink") is None

SITE = {"title": "Clip", "extractor_key": "Generic", "formats": [      # a site that says nothing
    {"format_id": "0", "ext": "mp4", "url": "https://x/clip.mp4"}]}
c = app.build_choices(SITE)
print([x["label"] for x in c])
assert c[0]["kind"] == "video" and c[0]["selector"] == "bv*+ba/b" and c[0]["ext"] == "mp4"
assert c[1]["kind"] == "audio"
assert app.build_all_choices(SITE)[0]["selector"] == "0"
print(app.build_all_choices(SITE)[0]["label"])
assert app.build_all_choices(SITE)[0]["label"].startswith("Video        –      with sound")

TV = {"title": "News", "formats": [   # HLS of a TV station: heights, codecs unknown
    {"format_id": "hls-500", "ext": "mp4", "protocol": "m3u8_native", "url": "u", "height": 360, "tbr": 500},
    {"format_id": "hls-2000", "ext": "mp4", "protocol": "m3u8_native", "url": "u", "height": 720, "tbr": 2000}]}
c = app.build_choices(TV)
assert [x["height"] for x in c if x["kind"] == "video"] == [720, 360]

MUSIC = {"title": "Song", "formats": [
    {"format_id": "mp3-128", "ext": "mp3", "vcodec": "none", "acodec": "mp3", "abr": 128, "url": "u"},
    {"format_id": "opus", "ext": "opus", "vcodec": "none", "acodec": "opus", "abr": 64, "url": "u"}]}
c = app.build_choices(MUSIC)
print([x["label"] for x in c])
assert [x["kind"] for x in c] == ["audio", "stream"] and c[1]["ext"] == "mp3"

E = app.friendly_error
assert "logged-in" in E("ERROR: [instagram] x: This content is only available for registered users")
assert "logged-in" in E("ERROR: [vimeo] 1: Use --cookies-from-browser or --cookies for the authentication")
assert "No video was found" in E("ERROR: Unsupported URL: https://example.com/")
assert "DRM" in E("ERROR: [x] This video is DRM protected")
assert "Firefox" in E("ERROR: could not find firefox cookies database", browser="firefox")
assert "blocked in your country" in E("ERROR: The uploader has not made this video available in your country")

pl = app.parse_media_playlist("""#EXTM3U
#EXT-X-TARGETDURATION:6
#EXT-X-MEDIA-SEQUENCE:40
#EXT-X-KEY:METHOD=AES-128,URI="https://k/key",IV=0x0000000000000000000000000000000A
#EXTINF:6.0,
a.ts
#EXT-X-KEY:METHOD=NONE
#EXTINF:6.0,
b.ts
""", "https://cdn/x/live.m3u8")
assert pl["segments"][0] == (40, "https://cdn/x/a.ts", 6.0, ("https://k/key", (10).to_bytes(16, "big")))
assert pl["segments"][1] == (41, "https://cdn/x/b.ts", 6.0, None)
try:
    app.parse_media_playlist('#EXT-X-KEY:METHOD=SAMPLE-AES,URI="skd://x"\n', "https://x/")
    raise AssertionError
except RuntimeError as exc:
    assert "DRM" in str(exc)

# ---- live: picture and sound as two streams -------------------------------
SPLIT = {"title": "TV live", "live_status": "is_live", "formats": [
    {"format_id": "hls-1", "protocol": "m3u8_native", "url": "v1", "vcodec": "avc1", "acodec": "none",
     "height": 540, "tbr": 1500},
    {"format_id": "hls-2", "protocol": "m3u8_native", "url": "v2", "vcodec": "avc1", "acodec": "none",
     "height": 1080, "tbr": 5000},
    {"format_id": "audio-de", "protocol": "m3u8_native", "url": "a1", "vcodec": "none", "language": "de",
     "language_preference": 10},
    {"format_id": "audio-ad", "protocol": "m3u8_native", "url": "a2", "vcodec": "none", "language": "de",
     "format_note": "Audiodeskription", "source_preference": -2}]}
c = app.build_live_choices(SPLIT)
print([x["label"] for x in c])
assert app.live_has_separate_sound(SPLIT)
assert c[0]["audio_fmt"]["format_id"] == "audio-de" and "separate sound" in c[0]["label"]
assert c[-1]["mp3"] and c[-1]["fmt"]["format_id"] == "audio-de" and "audio_fmt" not in c[-1]
assert not app.live_has_separate_sound(LIVE)          # YouTube: sound is inside the picture stream
assert all("audio_fmt" not in x for x in app.build_live_choices(LIVE))

data, stamp = app.strip_id3(b"ID3\x04\x00\x00\x00\x00\x00\x3f" + b"PRIV\x00\x00\x00\x35\x00\x00"
                            + b"com.apple.streaming.transportStreamTimestamp\x00"
                            + (126000).to_bytes(8, "big") + b"\x00" * 0 + b"\xff\xf1AAC")
assert stamp == 1.4 and data == b"\xff\xf1AAC", (stamp, data)
assert app.strip_id3(b"\x47TSDATA") == (b"\x47TSDATA", None)

print("\nlogic OK")
