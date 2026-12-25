# YTM Local — Ad-Free Player, VLC Exporter & Lyrics Studio

A clean, open-source, self-hosted local music player and library manager built from scratch with **FastAPI**, **ytmusicapi**, **yt-dlp**, **spotifyscraper**, **mutagen**, **FFmpeg**, and a **Web Audio API** DSP studio.

Stream ad-free across sources, export tracks and playlists into standard **VLC-compatible formats** (`.m4a`, `.mp3`, `.opus`, `.flac` with cover art, metadata tags, and `.lrc` sidecars), and sync lyrics live.

![YTM Local playing a Bandcamp track with live cyan waveform and Discover tags](docs/screenshots/bandcamp.jpeg)

## Features

- **Browser-Style History, Clickable Artists Everywhere & Multi-Platform Favorites (`← / →` + Follow)**:
  - Topbar Back/Forward (`←` / `→`) navigation history across Search, Artist/Label Profiles, Albums/Playlists, Mixed Playlists, and Favorites.
  - **Clickable Artist Navigation Across All 5 Platforms**: Click any artist name in the Bottom Now Playing bar, Studio header, Search results, Album/Playlist tracklists, Up Next Queue, Mixed Playlists, or Local Library to resolve (`/api/artist/resolve`) and jump straight to that artist's full profile (Top Songs + Categorized Releases) across YouTube Music, Spotify, Apple Music, SoundCloud, and Bandcamp.
  - Multi-platform **Favorites / Subscriptions** sidebar tab with **`+ Follow`** buttons across all 5 sources (`YouTube Music`, `Apple Music`, `Spotify`, `SoundCloud`, `Bandcamp`) — ideal for saving record labels, podcasts, and channels alongside artists.
- **Multi-Source Search, Aggregated Search & Categorized Artist Discographies**:
  - **All Sources (Aggregated Search)**: Cross-platform interleaved search across YouTube Music, Apple Music, Spotify, Bandcamp, and SoundCloud in one pass.
  - **YouTube Music**: Songs, Artists, Albums, Playlists, Videos. Optional browser-header auth unlocks your private playlists and Liked Songs.
  - **SoundCloud**: Direct search and track/set/artist/label URL profiles (HLS `m3u8` streams auto-remux via `ffmpeg` for smooth browser scrubbing).
  - **Spotify (Auto-Matched)**: Search Spotify tracks, artists, albums, and playlists—or paste `open.spotify.com/...` URLs—and stream/export matched audio while preserving Spotify metadata and cover art.
  - **Apple Music (Auto-Matched, Cloud Library & Export Importer)**: Search Apple Music (`Songs`, `Artists`, `Albums`, `Playlists`), browse artist bios/albums, paste any public `music.apple.com` / `itunes.apple.com` / `music://` link (`pl.u-*` shared playlists included), optionally connect `amp-api.music.apple.com` headers in Settings for your private Apple Music cloud library, or import exported Apple Music / iTunes `.xml` / `.plist` / `.txt` / `.m3u` / `.m3u8` files directly into SQLite Mixed Playlists (works even for ex-Apple Music users with no active subscription).
  - **Bandcamp**: Keyword search for bands, labels, albums, and tracks via Bandcamp's public autocomplete API (with DuckDuckGo `site:bandcamp.com` fallback), full artist/label profile views with bio, location, tags, and track/album lyrics extraction.
  - **Artist Discography Controls**: Release year display (with automatic date backfill), bidirectional **Latest ↓ / Oldest ↑** sorting, and release category tabs (**Albums**, **Singles & EPs**, **Compilations**, **Appears On**, **Live**).
- **Share Actions & Discover Hub, Discogs Disambiguation, Tags & Multi-Scale Radio**:
  - **One-Tap Share**: Share buttons on tracks, active Now Playing bar, artists/labels, albums/releases, and mixed playlists — opens Android's native system Sharesheet (`ACTION_SEND`) on mobile or Web Share / clipboard copy on desktop.
  - **Discover Studio Tab**: Unified discovery dashboard combining **Discogs** artist/release disambiguation (`[BAND] (1)/(2)/(n)` via official Personal Access Token or DuckDuckGo fallback), **Song DNA** (BPM/gain/rank + local `ffprobe` / LUFS audio telemetry), **Similar Artists**, **More Releases**, **Similar Songs**, **Public/Suggested Playlists**, and **Upcoming Shows & Venues**. *(For Bandcamp sources, spurious tag-derived Similar Artists/Tracks sections are automatically suppressed.)*
  - **Color-Coded Frequency Tag Cloud**: Ranked cross-platform tags/keywords distinguished by source color (**Last.fm** Red, **SoundCloud** Orange, **Bandcamp** Blue, **Discogs** Purple, **Apple Music** Pink, **YouTube Music** Teal).
  - **Web Explore Mini-Search**: Instant DuckDuckGo quick presets (`More about release`, `Tabs & scores`, `Shop vinyl / tapes / merch`, `Upcoming shows & venues`) plus custom queries.
  - **Multi-Scale Auto-Queue / Radio**: Switchable playback continuation modes (**Off**, **Artist More**, **Similar 1:9** weighting ~10% seed artist + ~90% similar artists across platforms, **Watch / Release**).
- **Genius Annotated Lyrics & Synced Karaoke Studio**:
  - **Genius Annotated Mode (Default)** + Bandcamp direct lyrics & DuckDuckGo Web fallback: Displays full lyrics with clickable inline **Genius** community annotations, strict token-recall + verified-lyrics overlap filtering against mismatched hits, and fallback summary when unavailable.
  - **Synced Karaoke Mode (Toggle)**: Cascade fetcher (local `.lrc` sidecar → embedded audio tags → SQLite cache → LRCLIB → YouTube Music `TimedLyrics`), click any line to seek, live offset nudge (`±0.1s` / `±0.5s`) baked straight into `.lrc` + embedded tags, and `Space`-bar **Tap-to-Sync** mode.
- **Player-Agnostic Offline Export (AIMP / VLC), Playback Quality, Waveform & Splitter**:
  - **Playback Quality & Format Selection (Synced to Downloads)**: Choose **Auto (Best)**, **High (256–320k)**, **Medium (~128k)**, or **Data Saver (≤64k)** and stream container (**Auto**, **M4A**, **Opus**, **MP3**) for bitrate-adaptive platforms like YTM and SoundCloud (Bandcamp streams single native bitrate). Optionally sync selected quality/format 1:1 to offline downloads in Settings.
  - Save cross-source queues (`YTM` + `Apple Music` + `Spotify` + `SoundCloud` + `Bandcamp` + `Local`) as permanent SQLite **Mixed Playlists** (`+PL`), reorder them, and export an entire mixed playlist with a portable `.m3u8` file in one click.
  - Export tracks or albums as `.m4a` (AAC), `.mp3` (ID3v2.3 + `USLT` + `SYLT`), `.opus`, or `.flac` with cover art, metadata tags, `.lrc` sidecars, and optional `-14 LUFS` normalization.
  - **SoundCloud-Style Waveform & Stop Control**: Interactive seekable amplitude envelope rendered above transport controls alongside a full **Stop (`■`)** button.
  - **Timing Detection & Split Album Downloader**: Automatically detects tracklists/chapters (`00:00`, `[05:59]`, `Side A/B`, multi-artist splits) from YouTube/SoundCloud descriptions or metadata, lets you navigate long full-album uploads interactively, and on desktop splits them via `app/split_engine.py` + `ffmpeg` directly into `<download_dir>/<Artist>/<Release>/<NN>. ...` individual tagged files.
- **Artist Info, Track Descriptions, Dataset Notes & Audio Cutter**:
  - **Artist Info** & **Track / Dataset** tabs fetch artist bios/photos (with automatic Wikipedia, Spotify, and Apple Music fallback when YTM or SoundCloud returns empty bios) and release descriptions, annotate local tracks into `.txt` sidecars + `dataset.jsonl`, and slice audio clips via an interactive **Audio Clip Slicer**.
- **16-Band Studio & Headphone EQ, AutoEq, Glue Compressor & Limiter (Desktop + Android)**:
  - Live 44-bar spectrum visualizer (`AnalyserNode` on Desktop, native FFT via `DspAudioProcessor` on Android) plus real-time composite EQ frequency-response curve.
  - **16-Band ISO Graphic/Peaking EQ (`20Hz–16kHz`)** with **Per-Band** and **Smooth (Bell)** linked-band adjustment modes, **21 built-in listening & headphone target presets** (including **`Google Pixel Buds Pro 2`**, **`Apple AirPods 4 (ANC on)`**, Harman Over-Ear 2018, Harman IEM, Crinacle Neutral, V-Shape, Cinema, Post-Punk/Shoegaze, Electronic/Industrial), plus **custom saved slots**.
  - **Preset Upload, Export & AutoEq Cloud Search**: Import EqualizerAPO `ParametricEQ.txt` / `GraphicEQ`, Wavelet `.txt`, AutoEq `.csv`, or JSON presets (solved mathematically onto 16 bands), export EqualizerAPO `.txt` files, or search & one-tap apply open-source headphone profiles from **AutoEq (`jaakkopasanen/AutoEq`)**.
  - **Glue Bus Compressor** (Threshold, Ratio, Knee, Attack, Release, Makeup Gain) + **Brickwall Master Limiter** (Ceiling) with a live transfer-curve and Gain Reduction (`GR`) meter canvas.
  - `-12..+12 dB` Preamp gain, stereo balance, playback speed (`0.5x–2.0x`), sleep timer, and native MediaSession controls.
- **Optional Local Transcription (`llama.cpp` `.gguf` Metal / `mlx-audio` / `transformers` / `whisper.cpp` + HuggingFace Hub)**:
  - **0. Allocate RAM (macOS Apple Silicon)**: Set or reset wired GPU memory (`sudo sysctl iogpu.wired_limit_mb=...`) right from the Transcribe tab.
  - **1–2. Backend & Local Model Selector**: Switch cleanly between **`llama.cpp` (`.gguf` Metal + paired `mmproj`, auto-detecting `~/.lmstudio/extensions/backends/llama.cpp-mac-arm64-apple-metal-*` / bundled `llama_metal` + LM Studio models under `~/.lmstudio/models/`)**, `mlx-audio` (Apple MLX STT), `transformers` (non-converted HuggingFace PyTorch/MPS audio/ASR models), and legacy `whisper.cpp` (small `.bin` GGML, flagged with a low-accuracy warning).
  - **3. Search HF Repos, Per-Quant GGUF Downloads & Guardrails OFF Default**: Search HuggingFace Hub by **Relevance (HF Default)**, **Parameters (Most / Least)**, **Size (Biggest / Smallest)**, **Most Downloaded**, **Most Liked**, **Date Updated**, **Date Created**, or **Trending** with multi-pass candidate discovery (`Show` 25–400 + **Load More** pagination + expandable list height + optional `Max GB` cap). **Guardrails default to `OFF`** so custom/non-standard/large models remain visible and selectable; **`.gguf`** repos offer inline per-quant dropdowns (`Q8_0`, `Q6_K`, `Q4_K_M`, `BF16`, etc.) that download only your chosen quantization plus its paired `mmproj*.gguf`, with an instant **Stop** button cleaning partial caches. *(Requires local model weights and dedicated RAM / Apple Unified Memory.)*

## Screenshots

### Local VLC Library & Embedded Lyrics
![Local VLC Library with M4A files and embedded lyrics panel](docs/screenshots/playlist_vlc.jpeg)

### Artist Profile, Categorized Releases & Clickable Wikipedia Bio
![YouTube Music Artist View for Coil with categorized Releases and Wikipedia bio fallback](docs/screenshots/ytm_example.jpeg)

### Aggregated Multi-Source Search & Genius Annotated Lyrics
![Aggregated search across YTM, Apple, Spotify, Bandcamp, SoundCloud with clickable Genius annotations](docs/screenshots/spotify_search_example.jpeg)

### Mixed Queue & 16-Band Studio / AutoEq FX
<table>
  <tr>
    <td valign="top" width="65%">
      <img src="docs/screenshots/mixed_playlist_example.jpeg" alt="Mixed multi-source queue combining YTM, Apple Music, Spotify, SoundCloud, and Bandcamp tracks" />
      <br /><sub>Mixed playback queue combining YTM, Apple Music, Spotify, SoundCloud, and Bandcamp tracks with .m3u8 export.</sub>
    </td>
    <td valign="top" width="35%">
      <img src="docs/screenshots/eq_fx.jpeg" alt="16-Band Studio EQ, live spectrum, Google Pixel Buds Pro 2 target, and AutoEq model search" />
      <br /><sub>16-Band Studio EQ (`20Hz–16kHz`), live 44-bar spectrum, Google Pixel Buds Pro 2 target, AutoEq 8,850-model search, Preamp, and Glue Compressor.</sub>
    </td>
  </tr>
</table>

### Settings, Playback Quality & Platform Auth
![Settings with Playback Quality/Format synced to offline downloads, YTM/Apple auth, and Discogs/Last.fm keys](docs/screenshots/local_lib_settings.jpeg)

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

### Android `.apk` (`arm64-v8a` / Google Pixel, Media3 ExoPlayer)

Build a standalone `arm64-v8a` APK (`dist/YTM_Player_NASTIUSHKA-v0.2-arm64.apk`) bundling Python 3.12 (Chaquopy), FastAPI/Uvicorn, and a native Android **Media3 `ExoPlayer` + `MediaSessionService`** audio engine:

- **Native ExoPlayer & No-FFmpeg HLS**: Direct `ExoPlayer` playback (`PlaybackService.kt`) with native `HlsMediaSource` for SoundCloud `.m3u8` streams (no `ffmpeg` required on-device), YTM CDN `mn`-host failover, background playback notification, and lock-screen media controls.
- **Mobile-First Responsive UI**: Bottom navigation (`Search`, `Library` drawer, `Local`, `FX / Out`, `Settings`), sticky Mini-Player, expandable Player + Studio sheet, Android 15 Edge-to-Edge safe-area insets, and automatic hiding of desktop-only heavy modules (`Transcribe`, `Dataset / Cutter`), while running the full **16-Band EQ + Preamp + Glue Compressor + Brickwall Limiter + AutoEq + Live Spectrum** natively on Android PCM via Media3 `BaseAudioProcessor` (`DspAudioProcessor.kt`).
- **Hardware Output Switching, Normalize & Crossfade**: Real-time `AudioManager` output device switcher (`Bluetooth A2DP / BLE`, `Wired Headset`, `USB Audio`, `Phone Speaker`, plus `BT Settings` shortcut), **Normalize Loudness** (`LoudnessEnhancer`), **Crossfade** (`0s–10s` dual-deck `ExoPlayer`), and synced **Playback Quality / Format** controls (`Data Saver <=64k` / `Medium` / `High` / `Auto`).
- **AIMP / Player-Agnostic Offline Export**: Saved tracks, `.lrc` sidecars, and `.m3u8` playlists are mirrored via `MediaStore` into public `Music/YTM_Library/` and `Download/YTM_Library/` (`MediaExportHelper.kt`) so **AIMP**, system players, or file managers pick them up immediately.

```bash
./android/build_apk.sh       # builds dist/YTM_Player_NASTIUSHKA-v0.2-arm64.apk (excludes transcribe_service.py)
./android/run_emulator.sh    # boots Pixel_YTM arm64-v8a AVD & installs/launches the APK
```

## Known Caveats & Source Limitations

- **Bandcamp Search & Discover Constraints**: Bandcamp does not provide an open song search API and enforces strict anti-bot rules. Search now pairs Bandcamp's public autocomplete endpoint with DuckDuckGo (`site:bandcamp.com`) fallback — substantially improving artist, album, label, and track discovery over direct scraping — though coverage still depends on indexed pages. Bandcamp's tag-derived `Similar Artists` and `Similar Tracks` recommendations were deliberately suppressed because sparse Bandcamp tags frequently yielded unrelated random artists. Bandcamp also streams at a single fixed bitrate/format (typically ~128k MP3) and ignores lower Data Saver bitrate switches.
- **Genius Annotated Lyrics Mismatches**: Genius Annotated mode runs first by default and applies token-recall filtering plus word-overlap verification against matched synced lyrics; nevertheless, obscure releases or sparse track titles can occasionally return a mismatched static Genius lyric page. Toggle **`Synced (LRC)`**, click **`Refetch`**, or paste/tap-sync in the editor tab when that occurs.
- **Artist Info Fallback Disambiguation**: When YouTube Music, SoundCloud, or local metadata provides an empty bio, the backend cascades across Wikipedia (prioritizing `(band)` / `(musician)` music pages), Spotify, and Apple Music. Niche projects without public Wikipedia/streaming entries may still show no biography.
- **Desktop vs. Android Feature Scope**: Heavy local ML transcription (`llama.cpp` GGUF Metal / `mlx-audio` / `transformers` / `whisper.cpp`), dataset clip cutting, and `ffmpeg` single-file album splitting are Desktop-only. Android runs natively via Media3 `ExoPlayer` (`HlsMediaSource` for SoundCloud `.m3u8` without `ffmpeg`) and `DspAudioProcessor` for 16-band EQ + Glue Compressor + Brickwall Limiter.
- **GGUF Format Note**: `llama.cpp` Metal uses paired `model.gguf` + `mmproj*.gguf` repos (e.g. `ggml-org/*-GGUF`, `unslothai/Qwen3-ASR-1.7B-GGUF`). Monolithic single-file `.gguf` builds tagged `transcribe.cpp` or `crispasr` require their respective standalone runtimes, and `.oasr` repos belong to OpenASR rather than PyTorch `transformers` (clearly flagged in search badges when Guardrails are OFF).
- **Local App Signing**: `YTM Local.app` (`YTM-Local-v0.2.0-arm64.dmg`) is ad-hoc signed; on first open on another Mac, right-click → **Open** (or remove macOS quarantine attributes). `YTM_Player_NASTIUSHKA-v0.2-arm64.apk` is built for `arm64-v8a` Android devices.

## Prebuilt Releases (macOS `.dmg` & Android `.apk`)

Download prebuilt binaries from [GitHub Releases](https://github.com/mstyslavity/ytm-local/releases):

- **macOS (`arm64`)**: `YTM-Local-v0.2.0-arm64.dmg` (standalone `YTM Local.app` with bundled Python 3.12 runtime)
- **Android (`arm64-v8a`, Pixel / API 26+)**: `YTM_Player_NASTIUSHKA-v0.2-arm64.apk` (Media3 `ExoPlayer` + 16-band native PCM DSP)

## Local Storage & Privacy

Runtime data (SQLite library DB, settings, optional YTM / Apple Music headers, and HLS stream cache) lives strictly on your machine under `~/.ytm_player/`, and exported audio saves to `~/Music/YTM_Library/` by default.

## License

[MIT](LICENSE)
