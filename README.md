# YTM Local — Ad-Free Player, VLC Exporter & Lyrics Studio

A clean, open-source, self-hosted local music player and library manager built from scratch with **FastAPI**, **ytmusicapi**, **yt-dlp**, **spotifyscraper**, **mutagen**, **FFmpeg**, and a **Web Audio API** DSP studio.

Stream ad-free across sources, export tracks and playlists into standard **VLC-compatible formats** (`.m4a`, `.mp3`, `.opus`, `.flac` with cover art, metadata tags, and `.lrc` sidecars), and sync lyrics live.

![YTM Local playing a Bandcamp LP with live 10-Band EQ and spectrum visualizer](docs/screenshots/bandcamp.jpeg)

## Features

- **Multi-Source Search & Artist View**:
  - **YouTube Music**: Songs, Artists (with Top Songs, Albums, Singles), Albums, Playlists, Videos. Optional browser-header auth unlocks your private playlists and Liked Songs.
  - **SoundCloud**: Direct search and track/set/artist URL import (HLS `m3u8` streams auto-remux via `ffmpeg` for smooth browser scrubbing).
  - **Spotify (Auto-Matched)**: Search Spotify tracks, artists, albums, and playlists—or paste `open.spotify.com/...` URLs—and stream/export matched audio while preserving Spotify metadata and cover art.
  - **Apple Music (Auto-Matched, Cloud Library & Export Importer)**: Search Apple Music (`Songs`, `Artists`, `Albums`, `Playlists`), browse artist bios/albums, paste any public `music.apple.com` / `itunes.apple.com` / `music://` link (`pl.u-*` shared playlists included), optionally connect `amp-api.music.apple.com` headers in Settings for your private Apple Music cloud library, or import exported Apple Music / iTunes `.xml` / `.plist` / `.txt` / `.m3u` / `.m3u8` files directly into SQLite Mixed Playlists (works even for ex-Apple Music users with no active subscription).
  - **Bandcamp**: Paste any `https://<artist>.bandcamp.com/track/...`, `/album/...`, or `/music` discography URL (or enter an artist handle). *(Note: Bandcamp's global search page is gated behind an anti-bot challenge, so Bandcamp supports direct track/album/artist URLs rather than keyword search.)*
- **VLC-Native Offline Export & Saved Mixed Playlists**:
  - Save cross-source queues (`YTM` + `Apple Music` + `Spotify` + `SoundCloud` + `Bandcamp` + `Local`) as permanent SQLite **Mixed Playlists** (`+PL` on any track), reorder them, and export an entire mixed playlist to a VLC folder with a generated `.m3u8` playlist file in one click.
  - Export individual tracks or entire albums directly as `.m4a` (AAC), `.mp3` (ID3v2.3 + `USLT` + `SYLT`), `.opus`, or `.flac`.
  - Automatically embeds cover art, tags, lyrics, and writes adjacent `.lrc` sidecar files.
  - Optional `-14 LUFS` loudness normalization (`loudnorm`) on export.
- **Synced Lyrics & Tap-to-Sync Studio**:
  - Cascade fetcher: local `.lrc` sidecar → embedded audio tags → SQLite cache → LRCLIB → YouTube Music `TimedLyrics`.
  - Click any lyric line to seek; live offset nudge (`±0.1s` / `±0.5s`) bakes shifted `[mm:ss.xx]` timestamps straight into `.lrc` + embedded tags for VLC.
  - `Space`-bar **Tap-to-Sync** mode to timestamp plain lyrics in real time.
- **Artist Info, Track Descriptions, Dataset Notes & Audio Cutter**:
  - **Artist Info** & **Track / Dataset** tabs fetch artist bios/photos (YTM, Apple Music, Spotify) and release/track descriptions (YouTube, SoundCloud, Bandcamp, Apple Music, Spotify), falling back cleanly when a source provides none.
  - Annotate local audio tracks with custom descriptions & style tags exported to `.txt` sidecars and `dataset.jsonl` (ready for audio-generation training datasets), plus an interactive **Audio Clip Slicer** (`Start`/`End` capture, `±0.5s` nudge, preview, lossless or frame-exact `ffmpeg` cut).
- **Web Audio EQ, Glue Compressor & Limiter Studio**:
  - Live 44-bar spectrum visualizer (`AnalyserNode`).
  - 10-band Graphic EQ (`32Hz–16kHz`) with **Per-Band** and **Smooth (Bell)** linked-band adjustment modes, built-in presets, plus **custom saved preset slots**.
  - **Glue Bus Compressor** (Threshold, Ratio, Knee, Attack, Release, Makeup Gain) + **Brickwall Master Limiter** (Ceiling) with a live transfer-curve and Gain Reduction (`GR`) meter canvas.
  - Preamp gain, stereo balance, playback speed (`0.5x–2.0x`), sleep timer, and macOS/browser MediaSession controls.
- **Optional Local Transcription (`whisper.cpp` / `mlx-audio` / `transformers` + HuggingFace Hub)**:
  - **0. Allocate RAM (macOS Apple Silicon)**: Set or reset wired GPU memory (`sudo sysctl iogpu.wired_limit_mb=...`) right from the Transcribe tab.
  - **1–2. Backend & Per-Backend Local Model Selector**: Switch cleanly between `whisper.cpp` (Metal GGML `.bin`), `mlx-audio` (Apple MLX-converted STT models), and `transformers` (non-converted HuggingFace PyTorch/MPS audio & ASR models such as Whisper, Wav2Vec2, Qwen2-Audio, or custom `auto_map`/`transcribe.py` repos like Higgs Audio v3 STT), with a single dropdown showing only locally downloaded models compatible with the selected backend.
  - **3. Search HF Repos & Cancelable Downloads**: Search HuggingFace Hub by keyword or `owner/repo` directly with **Size** (largest/smallest), **Date Updated**, **Date Created**, **Most Downloaded**, and **Trending** sorting, full unwrapped model names, draggable studio panel width, and an instant **Stop** button that terminates active HF/GGML downloads and prunes incomplete cache blobs automatically. *(Requires local model weights and dedicated RAM / Apple Unified Memory.)*

## Screenshots

### Local VLC Library & Embedded Lyrics
![Local VLC Library with M4A files and embedded lyrics panel](docs/screenshots/playlist_vlc.jpeg)

### Artist View & Multi-Source Search
![YouTube Music Artist View with Top Songs, Albums, Singles, and Audio FX](docs/screenshots/ytm_example.jpeg)

![Spotify Artist search with matched playback and lyrics](docs/screenshots/spotify_search_example.jpeg)

### Mixed Queue & Live Audio FX Studio
<table>
  <tr>
    <td valign="top" width="65%">
      <img src="docs/screenshots/mixed_playlist_example.jpeg" alt="Mixed multi-source queue: YTM M4A, Spotify, SoundCloud, YouTube, Bandcamp" />
      <br /><sub>Mixed playback queue combining YTM, local M4A, Spotify match, SoundCloud, YouTube, and Bandcamp tracks.</sub>
    </td>
    <td valign="top" width="35%">
      <img src="docs/screenshots/eq_fx.jpeg" alt="Web Audio 10-band EQ presets, spectrum visualizer, and Night Compressor" />
      <br /><sub>10-Band EQ presets, live spectrum, Preamp, Speed, and Night Compressor.</sub>
    </td>
  </tr>
</table>

### Export Formats, Local Folders & YTM Auth
![Settings and optional YouTube Music header auth](docs/screenshots/local_lib_settings.jpeg)

## Requirements

- **Python** 3.11+ (`uv` recommended, or standard `venv` + `pip`)
- **FFmpeg** (`brew install ffmpeg` on macOS, `apt install ffmpeg` on Debian/Ubuntu)

## Quick Start

```bash
git clone https://github.com/mstyslavity/ytm-local.git
cd ytm-local
chmod +x run.sh
./run.sh
```

`./run.sh` automatically bootstraps `.venv` on first launch and opens `http://127.0.0.1:8765`.
Override port anytime with `PORT=8777 ./run.sh`.

### Standalone macOS `.app` (Native `WKWebView`)

Build a standalone macOS `.app` bundle (`dist/YTM Local.app`) with no Xcode IDE required (requires Apple Command Line Tools `swiftc`, `sips`, `iconutil`):

```bash
./scripts/build_macos_app.sh          # full build of dist/YTM Local.app (bundles Python 3.12 + deps)
./scripts/build_macos_app.sh --sync   # fast hot-patch: rsync app/ + static/ into bundle & re-codesign
./scripts/build_macos_app.sh --install # also installs to /Applications/YTM Local.app
```

#### Hot-Patching Without Breaking `codesign`

Modifying `.py`/`.js` files directly inside `YTM Local.app/Contents/Resources/` invalidates the bundle's code signature. Use either:

1. **Fast Bundle Sync**: edit files in this repo and run `./scripts/build_macos_app.sh --sync` (copies `app/`, `static/`, `requirements.txt` into the `.app` and re-signs cleanly).
2. **Live Dev Backend Override** (instant restart, zero rebuild): point the signed `.app` at your live git checkout using the bundled Python runtime:
   ```bash
   echo "/Users/admin/ytm_player" > ~/.ytm_player/dev_backend_path
   # or launch once with: YTM_LOCAL_BACKEND_DIR=/Users/admin/ytm_player open "dist/YTM Local.app"
   ```
   Remove `~/.ytm_player/dev_backend_path` to return to the self-contained bundled copy.

## Local Storage & Privacy

Runtime data (SQLite library DB, settings, optional YTM / Apple Music headers, and HLS stream cache) lives strictly on your machine under `~/.ytm_player/`, and exported audio saves to `~/Music/YTM_Library/` by default.

## License

[MIT](LICENSE)
