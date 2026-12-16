"""YouTube Music API, multi-source yt-dlp resolver, VLC exporter, and local scanner."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx
import yt_dlp
import ytmusicapi
from ytmusicapi import YTMusic

from . import apple_music_service, config, db, lyrics_service, media_tags, sources_service

_YTM_LOCK = threading.Lock()
_YTM_CLIENT: YTMusic | None = None
_YTM_AUTH_MTIME: float | None = None

_STREAM_CACHE: dict[str, dict[str, Any]] = {}
_MATCH_CACHE: dict[str, dict[str, str]] = {}
_STREAM_LOCK = threading.Lock()
_STREAM_TTL_SEC = 7200.0


def _sanitize_fs(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " - ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Untitled"


def get_ytm_client() -> YTMusic:
    """Return a cached YTMusic client (authenticated if auth_headers.json exists)."""
    global _YTM_CLIENT, _YTM_AUTH_MTIME
    with _YTM_LOCK:
        auth_file = config.AUTH_HEADERS_PATH
        mtime = auth_file.stat().st_mtime if auth_file.is_file() else None
        if _YTM_CLIENT is None or mtime != _YTM_AUTH_MTIME:
            if auth_file.is_file():
                _YTM_CLIENT = YTMusic(str(auth_file))
            else:
                _YTM_CLIENT = YTMusic()
            _YTM_AUTH_MTIME = mtime
        return _YTM_CLIENT


def is_authenticated() -> bool:
    """Return True if YTM browser headers are configured."""
    return config.AUTH_HEADERS_PATH.is_file()


def save_auth_headers(headers_raw: str) -> dict[str, Any]:
    """Validate and save raw YouTube Music request headers for library access."""
    global _YTM_CLIENT, _YTM_AUTH_MTIME
    config.ensure_dirs()
    tmp_path = config.DATA_DIR / "headers_auth.tmp.json"
    ytmusicapi.setup(filepath=str(tmp_path), headers_raw=headers_raw)
    test_client = YTMusic(str(tmp_path))
    playlists = test_client.get_library_playlists(limit=3)
    shutil.move(str(tmp_path), str(config.AUTH_HEADERS_PATH))
    with _YTM_LOCK:
        _YTM_CLIENT = test_client
        _YTM_AUTH_MTIME = config.AUTH_HEADERS_PATH.stat().st_mtime
    return {"authenticated": True, "sample_playlists": len(playlists)}


def clear_auth() -> None:
    """Remove saved YouTube Music headers and revert to unauthenticated client."""
    global _YTM_CLIENT, _YTM_AUTH_MTIME
    if config.AUTH_HEADERS_PATH.is_file():
        config.AUTH_HEADERS_PATH.unlink()
    with _YTM_LOCK:
        _YTM_CLIENT = None
        _YTM_AUTH_MTIME = None


def _best_thumb(thumbnails: list[dict[str, Any]] | None) -> str:
    if not thumbnails:
        return ""
    return max(thumbnails, key=lambda t: int(t.get("width") or 0)).get("url", "")


def _parse_duration_str(dur: str | None) -> float:
    if not dur:
        return 0.0
    parts = [int(p) for p in dur.split(":") if p.isdigit()]
    if len(parts) == 2:
        return float(parts[0] * 60 + parts[1])
    if len(parts) == 3:
        return float(parts[0] * 3600 + parts[1] * 60 + parts[2])
    return 0.0


def _normalize_ytm_track(item: dict[str, Any], album_override: str = "") -> dict[str, Any] | None:
    vid = item.get("videoId")
    if not vid:
        return None
    artists = ", ".join(a.get("name", "") for a in (item.get("artists") or []) if a.get("name"))
    album_obj = item.get("album")
    album = album_obj.get("name", "") if isinstance(album_obj, dict) else (album_obj or album_override)
    dur = float(item.get("duration_seconds") or _parse_duration_str(item.get("duration")))
    local = db.find_local_by_video_id(vid)
    local_path = local["local_path"] if local and Path(local["local_path"]).is_file() else ""
    lrc_path = ""
    if local_path:
        lp = Path(local_path).with_suffix(".lrc")
        lrc_path = str(lp) if lp.is_file() else ""
    title = item.get("title") or "Unknown Title"
    return {
        "id": f"ytm:{vid}",
        "source_kind": "ytm",
        "video_id": vid,
        "source_url": f"https://music.youtube.com/watch?v={vid}",
        "match_query": f"{artists} - {title}".strip(" -"),
        "title": title,
        "artist": artists or "Unknown Artist",
        "album": album,
        "duration_sec": dur,
        "thumbnail_url": _best_thumb(item.get("thumbnails")),
        "local_path": local_path,
        "lrc_path": lrc_path,
        "format": local.get("format", "") if local else "",
        "source": "ytm",
    }


def search_ytm(query: str, filter_type: str = "songs", limit: int = 25) -> list[dict[str, Any]]:
    """Search YouTube Music songs, videos, albums, playlists, or artists."""
    ytm = get_ytm_client()
    raw = ytm.search(query, filter=filter_type, limit=limit)  # type: ignore[arg-type]
    if filter_type in {"songs", "videos"}:
        out = [_normalize_ytm_track(x) for x in raw]
        return [x for x in out if x is not None]
    if filter_type == "artists":
        results: list[dict[str, Any]] = []
        for item in raw:
            bid = item.get("browseId") or ""
            if not bid:
                continue
            results.append(
                {
                    "id": bid,
                    "source_kind": "ytm",
                    "name": item.get("artist") or item.get("title") or "Artist",
                    "subtitle": item.get("subscribers") or "YouTube Music Artist",
                    "thumbnail_url": _best_thumb(item.get("thumbnails")),
                    "type": "artist",
                }
            )
        return results
    if filter_type in {"playlists", "albums"}:
        results = []
        for item in raw:
            pid = item.get("browseId") or item.get("playlistId") or ""
            results.append(
                {
                    "id": pid,
                    "source_kind": "ytm",
                    "title": item.get("title") or "Playlist",
                    "author": item.get("author")
                    or ", ".join(a.get("name", "") for a in (item.get("artists") or [])),
                    "count": item.get("itemCount") or "",
                    "type": filter_type,
                    "thumbnail_url": _best_thumb(item.get("thumbnails")),
                }
            )
        return results
    return raw


def get_ytm_artist(channel_id: str) -> dict[str, Any]:
    """Fetch YouTube Music artist details, top songs, albums, and singles."""
    ytm = get_ytm_client()
    art = ytm.get_artist(channel_id)
    thumb = _best_thumb(art.get("thumbnails"))
    songs_raw = (art.get("songs") or {}).get("results") or []
    top_songs = [_normalize_ytm_track(s) for s in songs_raw]
    albums = [
        {
            "id": a.get("browseId") or "",
            "source_kind": "ytm",
            "title": a.get("title") or "Album",
            "year": str(a.get("year") or ""),
            "type": "Album",
            "thumbnail_url": _best_thumb(a.get("thumbnails")) or thumb,
        }
        for a in ((art.get("albums") or {}).get("results") or [])
        if a.get("browseId")
    ]
    singles = [
        {
            "id": s.get("browseId") or "",
            "source_kind": "ytm",
            "title": s.get("title") or "Single",
            "year": str(s.get("year") or ""),
            "type": s.get("type") or "Single",
            "thumbnail_url": _best_thumb(s.get("thumbnails")) or thumb,
        }
        for s in ((art.get("singles") or {}).get("results") or [])
        if s.get("browseId")
    ]
    return {
        "id": channel_id,
        "source_kind": "ytm",
        "name": art.get("name") or "Artist",
        "subscribers": art.get("subscribers") or "",
        "songs_browse_id": (art.get("songs") or {}).get("browseId") or "",
        "description": art.get("description") or "",
        "thumbnail_url": thumb,
        "top_songs": [t for t in top_songs if t is not None],
        "albums": albums,
        "singles": singles,
    }


def search_multi(query: str, source: str = "ytm", filter_type: str = "songs", limit: int = 25) -> dict[str, Any]:
    """Unified multi-source search across YTM, SoundCloud, Spotify, Apple Music, YouTube, and Bandcamp URLs."""
    q = query.strip()
    q_low = q.lower()
    # Direct URL pasted into Search box routes cleanly to URL/collection loader
    if (
        "://" in q
        or "bandcamp.com" in q_low
        or "soundcloud.com" in q_low
        or "open.spotify.com" in q_low
        or q_low.startswith("spotify:")
        or "music.apple.com" in q_low
        or "itunes.apple.com" in q_low
        or q_low.startswith(("music:", "itmss:"))
    ):
        loaded = load_any_url_or_id(q)
        return {"mode": "url_result", "loaded": loaded}

    if source == "ytm":
        return {"mode": "list", "items": search_ytm(q, filter_type=filter_type, limit=limit), "filter": filter_type, "source": "ytm"}
    if source == "spotify":
        return {"mode": "list", "items": sources_service.search_spotify(q, filter_type=filter_type, limit=min(limit, 20)), "filter": filter_type, "source": "spotify"}
    if source == "apple_music":
        return {"mode": "list", "items": apple_music_service.search_apple_music(q, filter_type=filter_type, limit=min(limit, 25)), "filter": filter_type, "source": "apple_music"}
    if source == "soundcloud":
        return {"mode": "list", "items": sources_service.search_ytdlp(q, "soundcloud", limit=min(limit, 20)), "filter": "songs", "source": "soundcloud"}
    if source == "youtube":
        return {"mode": "list", "items": sources_service.search_ytdlp(q, "youtube", limit=min(limit, 20)), "filter": "songs", "source": "youtube"}
    if source == "bandcamp":
        if re.match(r"^[a-zA-Z0-9-]+$", q):
            loaded = sources_service.load_ytdlp_url(f"https://{q}.bandcamp.com/music", "bc")
            return {"mode": "url_result", "loaded": loaded}
        raise ValueError(
            "Bandcamp global search is protected by an anti-bot challenge. "
            "Paste any Bandcamp artist/album/track URL (e.g. https://c418.bandcamp.com/album/minecraft-volume-alpha) "
            "or a single artist handle like 'c418'."
        )
    raise ValueError(f"Unsupported search source: {source}")


def extract_playlist_id(url_or_id: str) -> tuple[str, str]:
    """Parse a YouTube / YTM URL or ID into (kind, id)."""
    s = url_or_id.strip()
    if "://" in s or "youtube.com" in s or "youtu.be" in s:
        parsed = urllib.parse.urlparse(s)
        qs = urllib.parse.parse_qs(parsed.query)
        if "list" in qs and qs["list"]:
            return "playlist", qs["list"][0]
        if "v" in qs and qs["v"]:
            return "video", qs["v"][0]
        if parsed.netloc.endswith("youtu.be") and parsed.path.strip("/"):
            return "video", parsed.path.strip("/")
    if s.startswith("MPRE"):
        return "album", s
    if len(s) == 11 and re.match(r"^[A-Za-z0-9_-]{11}$", s):
        return "video", s
    return "playlist", s


def load_any_url_or_id(url_or_id: str, limit: int = 200) -> dict[str, Any]:
    """Load tracks/albums from Spotify, Apple Music, Bandcamp, SoundCloud, YouTube, or YTM IDs."""
    s = url_or_id.strip()
    low = s.lower()
    if "open.spotify.com/" in low or low.startswith("spotify:"):
        return sources_service.load_spotify_url(s, max_tracks=min(limit, 150))
    if low.startswith("am_lib:"):
        return apple_music_service.load_apple_library_playlist(s, max_tracks=min(limit, 300))
    if "music.apple.com/" in low or "itunes.apple.com/" in low or low.startswith(("music:", "itmss:")):
        return apple_music_service.load_apple_music_url(s, max_tracks=min(limit, 200))
    if "bandcamp.com" in low:
        return sources_service.load_ytdlp_url(s, "bc")
    if "soundcloud.com" in low:
        return sources_service.load_ytdlp_url(s, "sc")
    return get_playlist_or_url(s, limit=limit)


def get_playlist_or_url(url_or_id: str, limit: int = 200) -> dict[str, Any]:
    """Load tracks from a YTM playlist ID, album browseId, or YouTube/YTM URL."""
    kind, ident = extract_playlist_id(url_or_id)
    ytm = get_ytm_client()

    if kind == "video":
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
            info = ydl.extract_info(f"https://music.youtube.com/watch?v={ident}", download=False)
        title = info.get("track") or info.get("title") or ident
        artist = info.get("artist") or info.get("uploader") or "Unknown Artist"
        trk = {
            "id": f"ytm:{ident}",
            "source_kind": "ytm",
            "video_id": ident,
            "source_url": f"https://music.youtube.com/watch?v={ident}",
            "match_query": f"{artist} - {title}",
            "title": title,
            "artist": artist,
            "album": info.get("album") or "",
            "duration_sec": float(info.get("duration") or 0),
            "thumbnail_url": info.get("thumbnail") or "",
            "local_path": "",
            "lrc_path": "",
            "source": "ytm",
        }
        local = db.find_local_by_video_id(ident)
        if local and Path(local["local_path"]).is_file():
            trk["local_path"] = local["local_path"]
        return {"title": trk["title"], "id": ident, "source_kind": "ytm", "tracks": [trk], "collections": []}

    if kind == "album":
        alb = ytm.get_album(ident)
        album_name = alb.get("title") or "Album"
        thumb = _best_thumb(alb.get("thumbnails"))
        tracks = []
        for t in alb.get("tracks", []):
            nt = _normalize_ytm_track(t, album_override=album_name)
            if nt:
                if not nt["thumbnail_url"]:
                    nt["thumbnail_url"] = thumb
                tracks.append(nt)
        return {"title": album_name, "id": ident, "source_kind": "ytm", "thumbnail_url": thumb, "tracks": tracks, "collections": []}

    try:
        pid = ident[2:] if ident.startswith("VL") and len(ident) > 15 else ident
        pl = ytm.get_playlist(pid, limit=limit)
        tracks = [_normalize_ytm_track(t) for t in pl.get("tracks", [])]
        clean_tracks = [t for t in tracks if t is not None]
        if clean_tracks:
            return {
                "title": pl.get("title") or "Playlist",
                "id": pid,
                "source_kind": "ytm",
                "thumbnail_url": _best_thumb(pl.get("thumbnails")),
                "tracks": clean_tracks,
                "collections": [],
            }
    except Exception:
        pass

    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True}) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/playlist?list={ident}", download=False)
    tracks = []
    for entry in info.get("entries") or []:
        vid = entry.get("id")
        if not vid:
            continue
        local = db.find_local_by_video_id(vid)
        lp = local["local_path"] if local and Path(local["local_path"]).is_file() else ""
        title = entry.get("title") or vid
        artist = entry.get("uploader") or entry.get("channel") or "Unknown Artist"
        tracks.append(
            {
                "id": f"ytm:{vid}",
                "source_kind": "ytm",
                "video_id": vid,
                "source_url": f"https://www.youtube.com/watch?v={vid}",
                "match_query": f"{artist} - {title}",
                "title": title,
                "artist": artist,
                "album": "",
                "duration_sec": float(entry.get("duration") or 0),
                "thumbnail_url": _best_thumb(entry.get("thumbnails")) or entry.get("thumbnail") or "",
                "local_path": lp,
                "lrc_path": str(Path(lp).with_suffix(".lrc")) if lp and Path(lp).with_suffix(".lrc").is_file() else "",
                "source": "ytm",
            }
        )
    return {"title": info.get("title") or "Playlist", "id": ident, "source_kind": "ytm", "tracks": tracks, "collections": []}


def get_ytm_library() -> dict[str, Any]:
    """Fetch user's YouTube Music library playlists and liked songs."""
    if not is_authenticated():
        return {"authenticated": False, "playlists": [], "liked": []}
    ytm = get_ytm_client()
    playlists = ytm.get_library_playlists(limit=50)
    liked_raw = ytm.get_liked_songs(limit=100)
    liked = [_normalize_ytm_track(t) for t in liked_raw.get("tracks", [])]
    return {
        "authenticated": True,
        "playlists": [
            {
                "id": p.get("playlistId") or "",
                "source_kind": "ytm",
                "title": p.get("title") or "Playlist",
                "count": p.get("count") or "",
                "thumbnail_url": _best_thumb(p.get("thumbnails")),
            }
            for p in playlists
        ],
        "liked": [t for t in liked if t is not None],
    }


def resolve_spotify_match(match_query: str, duration_sec: float = 0.0) -> dict[str, str]:
    """Resolve a Spotify track query to the closest playable YTM/SoundCloud target."""
    cache_key = f"{match_query}|{round(duration_sec)}"
    with _STREAM_LOCK:
        if cache_key in _MATCH_CACHE:
            return _MATCH_CACHE[cache_key]

    try:
        candidates = search_ytm(match_query, filter_type="songs", limit=5)
        if not candidates:
            candidates = search_ytm(match_query, filter_type="videos", limit=5)
        if candidates:
            if duration_sec > 0:
                best = min(
                    candidates,
                    key=lambda c: abs((c.get("duration_sec") or duration_sec) - duration_sec),
                )
            else:
                best = candidates[0]
            resolved = {"video_id": best["video_id"], "source_url": best["source_url"]}
            with _STREAM_LOCK:
                _MATCH_CACHE[cache_key] = resolved
            return resolved
    except Exception:
        pass

    sc_items = sources_service.search_ytdlp(match_query, "soundcloud", limit=3)
    if sc_items:
        resolved = {"video_id": "", "source_url": sc_items[0]["source_url"]}
        with _STREAM_LOCK:
            _MATCH_CACHE[cache_key] = resolved
        return resolved

    raise RuntimeError(f"Could not find a playable stream match for {match_query!r}.")


def _remux_hls_to_cache(cache_key: str, stream_url: str, headers: dict[str, str], acodec: str) -> Path:
    """Remux or transcode an HLS (m3u8) stream into a local seekable file for HTML5 <audio>."""
    config.ensure_dirs()
    is_aac = acodec.startswith("mp4a") or acodec == "aac"
    ext = "m4a" if is_aac else "mp3"
    dst = config.STREAM_CACHE_DIR / f"{hashlib.sha1(cache_key.encode()).hexdigest()[:16]}.{ext}"
    if dst.is_file() and dst.stat().st_size > 10000:
        return dst

    tmp = dst.with_suffix(f".tmp.{ext}")
    cmd = ["ffmpeg", "-y", "-v", "error"]
    if headers.get("User-Agent"):
        cmd.extend(["-user_agent", headers["User-Agent"]])
    cmd.extend(["-i", stream_url, "-vn"])
    if is_aac:
        cmd.extend(["-c:a", "copy", "-movflags", "+faststart"])
    else:
        cmd.extend(["-c:a", "libmp3lame", "-b:a", "192k"])
    cmd.append(str(tmp))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        if tmp.is_file():
            tmp.unlink(missing_ok=True)
        raise RuntimeError(f"HLS remux failed: {res.stderr.strip()}")
    shutil.move(str(tmp), str(dst))
    return dst


def resolve_stream_target(
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Resolve any playable track into an HTTP stream descriptor or cached local seekable file."""
    if source_kind in {"sp", "am"} and not video_id and match_query:
        matched = resolve_spotify_match(match_query, duration_sec)
        video_id = matched["video_id"]
        source_url = matched["source_url"]

    target_url = f"https://music.youtube.com/watch?v={video_id}" if video_id else source_url
    if not target_url:
        raise ValueError("Missing video_id or source_url for playback.")

    now = time.time()
    with _STREAM_LOCK:
        cached = _STREAM_CACHE.get(target_url)
        if cached and not force_refresh and (now - cached["ts"]) < _STREAM_TTL_SEC:
            return cached

    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestaudio[protocol^=http][ext=m4a]/bestaudio[protocol^=http]/bestaudio/best",
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(target_url, download=False)

    proto = (info.get("protocol") or "https").lower()
    ext = info.get("ext", "m4a")
    acodec = (info.get("acodec") or "").lower()
    headers = info.get("http_headers") or {}

    if "m3u8" in proto:
        cache_path = _remux_hls_to_cache(target_url, info["url"], headers, acodec)
        entry = {
            "kind": "file",
            "path": str(cache_path),
            "mime_type": "audio/mp4" if cache_path.suffix == ".m4a" else "audio/mpeg",
            "ts": now,
        }
    else:
        mime_map = {
            "m4a": "audio/mp4",
            "mp4": "audio/mp4",
            "webm": "audio/webm",
            "opus": "audio/opus",
            "ogg": "audio/ogg",
            "mp3": "audio/mpeg",
        }
        entry = {
            "kind": "proxy",
            "url": info["url"],
            "http_headers": headers,
            "mime_type": mime_map.get(ext, "audio/mp4"),
            "ts": now,
        }

    with _STREAM_LOCK:
        _STREAM_CACHE[target_url] = entry
    return entry


def resolve_stream(video_id: str, force_refresh: bool = False) -> dict[str, Any]:
    """Backwards-compatible wrapper for video_id streaming."""
    return resolve_stream_target(video_id=video_id, force_refresh=force_refresh)


def _transcode_or_remux(
    src_file: Path, dst_file: Path, fmt: str, quality: str, loudnorm: bool = False
) -> None:
    """Convert downloaded source audio to target VLC-compatible format with ffmpeg."""
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    src_ext = src_file.suffix.lstrip(".").lower()
    af_args = ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if loudnorm else []

    if fmt == "m4a":
        if src_ext == "m4a" and not loudnorm:
            shutil.move(str(src_file), str(dst_file))
            return
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "aac", "-b:a", quality, "-movflags", "+faststart", str(dst_file),
        ]
    elif fmt == "mp3":
        if src_ext == "mp3" and not loudnorm:
            shutil.move(str(src_file), str(dst_file))
            return
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "libmp3lame", "-b:a", quality, "-id3v2_version", "3", str(dst_file),
        ]
    elif fmt == "opus":
        if src_ext == "opus" and not loudnorm:
            shutil.move(str(src_file), str(dst_file))
            return
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "libopus", "-b:a", quality, str(dst_file),
        ]
    elif fmt == "flac":
        cmd = [
            "ffmpeg", "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "flac", str(dst_file),
        ]
    else:
        raise ValueError(f"Unsupported export format: {fmt}")

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed: {res.stderr.strip()}")


def _fetch_bytes(url: str) -> bytes | None:
    if not url:
        return None
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            r = client.get(url)
            if r.status_code == 200 and r.content:
                return r.content
    except Exception:
        return None
    return None


def download_track_job(
    job_id: str,
    video_id: str,
    title: str,
    artist: str,
    album: str = "",
    duration_sec: float = 0.0,
    thumbnail_url: str = "",
    playlist_name: str = "",
    track_num: int | None = None,
    total_tracks: int | None = None,
    source_url: str = "",
    source_kind: str = "ytm",
    match_query: str = "",
    track_id: str = "",
) -> dict[str, Any]:
    """Download, convert, tag, fetch synced lyrics, and save any track for VLC."""
    settings = config.load_settings()
    fmt = settings["audio_format"]
    quality = settings["audio_quality"]
    loudnorm = bool(settings.get("loudnorm_export", False))
    base_dir = Path(settings["download_dir"])

    if playlist_name:
        target_dir = base_dir / _sanitize_fs(playlist_name)
        prefix = f"{track_num:02d} - " if track_num is not None else ""
        filename = f"{prefix}{_sanitize_fs(title)}.{fmt}"
    else:
        target_dir = base_dir / _sanitize_fs(artist)
        filename = f"{_sanitize_fs(title)}.{fmt}"
    out_path = target_dir / filename

    db.upsert_job(
        {
            "job_id": job_id,
            "video_id": video_id,
            "source_url": source_url,
            "title": title,
            "artist": artist,
            "status": "downloading",
            "progress": 15.0,
            "message": f"Downloading {fmt.upper()} audio...",
        }
    )

    try:
        dl_video_id = video_id
        dl_url = f"https://music.youtube.com/watch?v={video_id}" if video_id else source_url

        if source_kind in {"sp", "am"} and not video_id:
            q = match_query or f"{artist} - {title}"
            matched = resolve_spotify_match(q, duration_sec)
            dl_video_id = matched["video_id"]
            dl_url = f"https://music.youtube.com/watch?v={dl_video_id}" if dl_video_id else matched["source_url"]

        if not dl_url:
            raise RuntimeError("No downloadable audio URL or match found.")

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            ydl_fmt = "bestaudio[ext=m4a]/bestaudio/best" if fmt == "m4a" else "bestaudio/best"
            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "format": ydl_fmt,
                "outtmpl": str(td_path / "%(id)s.%(ext)s"),
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(dl_url, download=True)
                actual_dur = float(duration_sec or info.get("duration") or 0)
                if not thumbnail_url:
                    thumbnail_url = info.get("thumbnail") or ""
                if not album:
                    album = info.get("album") or playlist_name

            downloaded_files = [p for p in td_path.iterdir() if p.is_file()]
            if not downloaded_files:
                raise RuntimeError("yt-dlp finished without producing an audio file.")
            src_file = downloaded_files[0]

            db.upsert_job(
                {
                    "job_id": job_id,
                    "video_id": dl_video_id,
                    "source_url": source_url or dl_url,
                    "title": title,
                    "artist": artist,
                    "status": "tagging",
                    "progress": 70.0,
                    "message": "Converting & fetching synced lyrics...",
                }
            )

            _transcode_or_remux(src_file, out_path, fmt, quality, loudnorm=loudnorm)

        cover_bytes = _fetch_bytes(thumbnail_url)
        effective_tid = track_id or (f"ytm:{dl_video_id}" if dl_video_id else f"{source_kind}:{hashlib.sha1(dl_url.encode()).hexdigest()[:14]}")
        lyr = lyrics_service.fetch_lyrics_cascade(
            track_id=effective_tid,
            title=title,
            artist=artist,
            album=album,
            duration_sec=actual_dur,
            video_id=dl_video_id or None,
            ytm_client=get_ytm_client(),
        )
        lrc_path = media_tags.write_tags_and_lyrics(
            audio_path=out_path,
            title=title,
            artist=artist,
            album=album,
            track_num=track_num,
            total_tracks=total_tracks,
            cover_bytes=cover_bytes,
            lrc_text=lyr.get("lrc_text", ""),
            plain_text=lyr.get("plain_text", ""),
            embed_lyrics=bool(settings["embed_lyrics"]),
            write_lrc_sidecar=bool(settings["write_lrc_sidecar"]),
        )

        track_rec = {
            "id": effective_tid,
            "video_id": dl_video_id,
            "source_url": source_url or dl_url,
            "source_kind": source_kind,
            "title": title,
            "artist": artist,
            "album": album,
            "duration_sec": actual_dur,
            "thumbnail_url": thumbnail_url,
            "local_path": str(out_path),
            "lrc_path": str(lrc_path) if lrc_path else "",
            "format": fmt,
            "source": source_kind or "ytm",
        }
        db.upsert_track(track_rec)
        db.upsert_job(
            {
                "job_id": job_id,
                "video_id": dl_video_id,
                "source_url": source_url or dl_url,
                "title": title,
                "artist": artist,
                "status": "done",
                "progress": 100.0,
                "message": f"Saved {out_path.name}" + (" + .lrc" if lrc_path else ""),
                "output_path": str(out_path),
            }
        )
        return track_rec
    except Exception as exc:
        db.upsert_job(
            {
                "job_id": job_id,
                "video_id": video_id,
                "source_url": source_url,
                "title": title,
                "artist": artist,
                "status": "error",
                "progress": 0.0,
                "message": str(exc),
            }
        )
        raise


def scan_local_library() -> list[dict[str, Any]]:
    """Scan download_dir and extra_local_dirs for playable audio files & .lrc sidecars."""
    settings = config.load_settings()
    roots = [Path(settings["download_dir"])] + [Path(p) for p in settings.get("extra_local_dirs", [])]

    existing = db.list_local_tracks()
    path_to_row: dict[str, dict[str, Any]] = {}
    for row in existing:
        p = Path(row["local_path"])
        if not p.is_file():
            if row["source"] == "local":
                db.delete_track(row["id"])
        else:
            path_to_row[str(p.resolve())] = row

    for root in roots:
        if not root.is_dir():
            continue
        for file_path in root.rglob("*"):
            if not file_path.is_file() or file_path.suffix.lower() not in config.LOCAL_AUDIO_EXTS:
                continue
            resolved = str(file_path.resolve())
            lrc_file = file_path.with_suffix(".lrc")
            lrc_str = str(lrc_file) if lrc_file.is_file() else ""
            if resolved in path_to_row:
                row = path_to_row[resolved]
                if row.get("lrc_path") != lrc_str:
                    row["lrc_path"] = lrc_str
                    db.upsert_track(row)
                continue

            meta = media_tags.read_local_metadata(file_path)
            tid = "local:" + hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:16]
            db.upsert_track(
                {
                    "id": tid,
                    "video_id": "",
                    "source_url": "",
                    "source_kind": "local",
                    "title": meta["title"],
                    "artist": meta["artist"],
                    "album": meta["album"],
                    "duration_sec": meta["duration_sec"],
                    "thumbnail_url": "",
                    "local_path": resolved,
                    "lrc_path": lrc_str,
                    "format": meta["format"],
                    "source": "local",
                }
            )

    return db.list_local_tracks()


def write_playlist_m3u8(playlist_name: str, tracks: list[dict[str, Any]]) -> Path:
    """Write a UTF-8 .m3u8 playlist file for VLC referencing exported or existing local tracks."""
    settings = config.load_settings()
    base_dir = Path(settings["download_dir"])
    safe_name = _sanitize_fs(playlist_name)
    target_dir = base_dir / safe_name
    target_dir.mkdir(parents=True, exist_ok=True)
    m3u_path = target_dir / f"{safe_name}.m3u8"

    lines = ["#EXTM3U", f"#PLAYLIST:{playlist_name}"]
    for trk in tracks:
        lp = trk.get("local_path") or ""
        if not lp or not Path(lp).is_file():
            continue
        p = Path(lp).resolve()
        try:
            ref = str(p.relative_to(target_dir.resolve()))
        except ValueError:
            ref = str(p)
        dur = round(float(trk.get("duration_sec") or 0))
        artist = trk.get("artist") or "Unknown Artist"
        title = trk.get("title") or p.stem
        lines.append(f"#EXTINF:{dur},{artist} - {title}")
        lines.append(ref)

    m3u_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return m3u_path


def create_job_id() -> str:
    return uuid.uuid4().hex[:12]
