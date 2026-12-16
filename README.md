# YTM Local — Ad-Free Player, VLC Exporter & Lyrics Studio

A clean, open-source, self-hosted local music player and library manager built from scratch with **FastAPI**, **ytmusicapi**, **yt-dlp**, **spotifyscraper**, **mutagen**, **FFmpeg**, and a **Web Audio API** DSP studio.

Stream ad-free across sources, export your tracks/playlists into standard **VLC-compatible formats** (`.m4a`, `.mp3`, `.opus`, `.flac` with cover art, tags, and `.lrc` sidecars), and sync lyrics live.

## Features

- **Multi-Source Search & Artist View**:
  - **YouTube Music**: Songs, Artists (with Top Songs, Albums, Singles), Albums, Playlists, Videos. Optional browser-header auth unlocks your private playlists and Liked Songs.
  - **SoundCloud**: Direct search and track/set/artist URL import (HLS `m3u8` streams auto-remux via `ffmpeg` for smooth browser scrubbing).
  - **Spotify (Auto-Matched)**: Search Spotify tracks, artists, albums, and playlists—or paste `open.spotify.com/...` URLs—and stream/export matched audio while preserving Spotify metadata and cover art.
  - **Bandcamp**: Paste any `https://<artist>.bandcamp.com/track/...`, `/album/...`, or `/music` discography URL (or artist handle).
- **VLC-Native Offline Export**:
  - Save individual tracks or entire playlists/albums directly as `.m4a` (AAC), `.mp3` (ID3v2.3 + `USLT` + `SYLT`), `.opus`, or `.flac`.
  - Automatically embeds cover art, tags, lyrics, and writes adjacent `.lrc` sidecar files.
  - Optional `-14 LUFS` loudness normalization (`loudnorm`) on export.
- **Synced Lyrics & Tap-to-Sync Studio**:
  - Cascade fetcher: local `.lrc` sidecar → embedded audio tags → SQLite cache → LRCLIB → YouTube Music `TimedLyrics`.
  - Click any lyric line to seek; live offset nudge (`±0.1s` / `±0.5s`) bakes shifted `[mm:ss.xx]` timestamps straight into `.lrc` + embedded tags for VLC.
  - `Space`-bar **Tap-to-Sync** mode to timestamp plain lyrics in real time.
- **Web Audio EQ & FX Studio**:
  - Live 44-bar spectrum visualizer (`AnalyserNode`).
  - 10-band Graphic EQ (`32Hz–16kHz`) with presets (`Flat`, `Hans Zimmer / Cinema`, `Bass Boost`, `Vocal Clarity`, `Electronic`, `Late Night`).
  - Preamp gain, Night Compressor (`DynamicsCompressorNode`), stereo balance, playback speed (`0.5x–2.0x`), sleep timer, and macOS/browser MediaSession controls.

## Requirements

- **Python** 3.11+ (`uv` recommended, or standard `venv` + `pip`)
- **FFmpeg** (`brew install ffmpeg` on macOS, `apt install ffmpeg` on Debian/Ubuntu)

## Quick Start

```bash
git clone <your-repo-url>
cd ytm_player
chmod +x run.sh
./run.sh
```

`./run.sh` automatically bootstraps `.venv` on first launch and opens `http://127.0.0.1:8765`.
Override port anytime with `PORT=8777 ./run.sh`.

## Local Storage & Privacy

Runtime data (SQLite library DB, settings, optional YTM headers, and HLS stream cache) lives strictly on your machine under `~/.ytm_player/`, and exported audio saves to `~/Music/YTM_Library/` by default.

## License

[MIT](LICENSE)
