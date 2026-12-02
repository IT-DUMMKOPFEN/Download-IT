#!/usr/bin/env bash
# Builds a tiny, static FFmpeg + FFprobe that can only do what the
# YouTube Downloader needs:
#   - join video + sound into MP4 (copy only, no re-encoding)
#   - turn the sound into MP3 (LAME)
#   - the small fix-ups yt-dlp does on MP4/M4A/WebM/TS files
#
# Usage: build_ffmpeg.sh <output-dir>
# Optional env: EXTRA_CFLAGS, EXTRA_LDFLAGS, EXE (".exe" on Windows)
set -euo pipefail

FFMPEG_VERSION=7.1.1
OUT="$(mkdir -p "$1" && cd "$1" && pwd)"
EXE="${EXE:-}"
WORK="$(pwd)/ffmpeg-build"
mkdir -p "$WORK" && cd "$WORK"

curl -fsSL -o ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz"
tar xf ffmpeg.tar.xz
cd "ffmpeg-${FFMPEG_VERSION}"

./configure \
  --disable-everything --disable-autodetect \
  --disable-doc --disable-debug --disable-ffplay --disable-network \
  --disable-avdevice --disable-x86asm \
  --enable-static --disable-shared --enable-small \
  --enable-libmp3lame \
  --enable-protocol=file,pipe \
  --enable-demuxer=mov,matroska,mp3,aac,ogg,mpegts,wav,flac \
  --enable-muxer=mp4,ipod,mov,mp3,matroska,webm,adts,ogg,opus \
  --enable-decoder=aac,aac_latm,opus,vorbis,mp3,mp3float,flac,pcm_s16le \
  --enable-encoder=libmp3lame \
  --enable-parsers --enable-bsfs \
  --enable-filter=abuffer,abuffersink,buffer,buffersink,aresample,aformat,anull,null,format,atrim,trim \
  --extra-cflags="${EXTRA_CFLAGS:-}" \
  --extra-ldflags="${EXTRA_LDFLAGS:-}"

make -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu)"

cp "ffmpeg${EXE}" "ffprobe${EXE}" "$OUT/"
strip "$OUT/ffmpeg${EXE}" "$OUT/ffprobe${EXE}" 2>/dev/null || true
ls -la "$OUT"
"$OUT/ffmpeg${EXE}" -hide_banner -version | head -1
