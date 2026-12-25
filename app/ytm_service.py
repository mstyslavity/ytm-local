"""YouTube Music API, multi-source yt-dlp resolver, VLC exporter, and local scanner."""

from __future__ import annotations

import concurrent.futures
import hashlib
import os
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
_DEAD_HOSTS: dict[str, float] = {}
_STREAM_LOCK = threading.Lock()
_STREAM_TTL_SEC = 7200.0
_DEAD_HOST_TTL_SEC = 180.0


def _detect_js_runtimes() -> dict[str, dict[str, str]]:
    """Locate local JS runtimes (deno/node) even under minimal GUI app PATH."""
    runtimes: dict[str, dict[str, str]] = {}
    candidates = {
        "deno": [
            shutil.which("deno"),
            "/opt/homebrew/bin/deno",
            "/usr/local/bin/deno",
            str(Path.home() / ".deno" / "bin" / "deno"),
        ],
        "node": [
            shutil.which("node"),
            "/opt/homebrew/bin/node",
            "/usr/local/bin/node",
        ],
    }
    for name, paths in candidates.items():
        for p in paths:
            if p and Path(p).is_file():
                runtimes[name] = {"path": p}
                break
    return runtimes


def _detect_ffmpeg() -> str | None:
    """Locate ffmpeg binary for both shell and macOS .app environments."""
    for p in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if p and Path(p).is_file():
            return p
    return None


def ytdlp_opts(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build baseline yt-dlp options with EJS solver, resilient player clients, and binary paths."""
    runtimes = _detect_js_runtimes()
    clients = (
        ["visionos", "web_safari", "tv_simply", "tv", "web"]
        if runtimes
        else ["visionos", "android_vr", "android", "web_safari", "tv_simply", "tv", "web"]
    )
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "remote_components": ["ejs:github"],
        # Prefer clients (`visionos`, `tv_simply`, and `android_vr`/`android` when no JS runtime exists).
        "extractor_args": {
            "youtube": {
                "player_client": clients,
            }
        },
    }
    if runtimes:
        opts["js_runtimes"] = runtimes
    ff = _detect_ffmpeg()
    if ff:
        opts["ffmpeg_location"] = ff
    if extra:
        opts.update(extra)
    return opts


def mark_stream_host_dead(url: str) -> None:
    """Temporarily blacklist a broken/blackholed Googlevideo CDN host and evict stale cache."""
    host = urllib.parse.urlparse(url).netloc
    if "googlevideo.com" not in host or host == "manifest.googlevideo.com":
        return
    with _STREAM_LOCK:
        _DEAD_HOSTS[host] = time.time() + _DEAD_HOST_TTL_SEC
        stale = [k for k, v in _STREAM_CACHE.items() if urllib.parse.urlparse(v.get("url", "")).netloc == host]
        for k in stale:
            _STREAM_CACHE.pop(k, None)


def _is_host_dead(host: str) -> bool:
    now = time.time()
    with _STREAM_LOCK:
        exp = _DEAD_HOSTS.get(host, 0.0)
        if exp <= now:
            _DEAD_HOSTS.pop(host, None)
            return False
        return True


def _googlevideo_candidate_urls(url: str) -> list[str]:
    """Return ordered URLs starting with primary and falling back across YouTube `mn` CDN nodes."""
    p = urllib.parse.urlparse(url)
    if "googlevideo.com" not in p.netloc or p.netloc == "manifest.googlevideo.com":
        return [url]

    qs = urllib.parse.parse_qs(p.query)
    mn_raw = (qs.get("mn") or [""])[0]
    nodes = [n.strip() for n in mn_raw.split(",") if n.strip()]
    mvi = (qs.get("mvi") or ["1"])[0].strip() or "1"
    cur_prefix = p.netloc.split("---", 1)[0] if "---" in p.netloc else f"rr{mvi}"
    fallback_host = (qs.get("fallback_host") or [""])[0].strip()

    raw_cands: list[str] = [url]
    for idx, node in enumerate(nodes):
        prefixes = [cur_prefix] if idx == 0 else [f"rr{mvi}", cur_prefix, "rr1", "rr2", "rr3"]
        for pref in prefixes:
            host = f"{pref}---{node}.googlevideo.com"
            cand = urllib.parse.urlunparse(p._replace(netloc=host))
            if cand not in raw_cands:
                raw_cands.append(cand)
    if fallback_host:
        cand = urllib.parse.urlunparse(p._replace(netloc=fallback_host))
        if cand not in raw_cands:
            raw_cands.append(cand)

    live_cands = [u for u in raw_cands if not _is_host_dead(urllib.parse.urlparse(u).netloc)]
    return live_cands or raw_cands


def pick_reachable_url(url: str, headers: dict[str, str] | None = None, connect_timeout: float = 3.5) -> str:
    """Verify Googlevideo CDN reachability cleanly and fail over to `mn` backup nodes on timeout/403."""
    p = urllib.parse.urlparse(url)
    if "googlevideo.com" not in p.netloc or p.netloc == "manifest.googlevideo.com":
        return url

    cands = _googlevideo_candidate_urls(url)
    probe_hdrs = {**(headers or {}), "Range": "bytes=0-1023"}
    last_err: Exception | None = None
    with httpx.Client(timeout=httpx.Timeout(connect_timeout, read=6.0), follow_redirects=True) as client:
        for cand in cands:
            host = urllib.parse.urlparse(cand).netloc
            try:
                r = client.get(cand, headers=probe_hdrs)
                if r.status_code in (200, 206):
                    return cand
                if r.status_code >= 500:
                    mark_stream_host_dead(cand)
                last_err = RuntimeError(f"HTTP {r.status_code} from {host}")
            except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
                mark_stream_host_dead(cand)
                last_err = exc
            except Exception as exc:
                last_err = exc
    raise RuntimeError(f"No reachable YouTube CDN node for stream ({type(last_err).__name__}: {last_err})")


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
    albums = []
    for a in (art.get("albums") or {}).get("results") or []:
        if not a.get("browseId"):
            continue
        t_str = a.get("title") or "Album"
        yr = sources_service.extract_year(a.get("year") or t_str)
        disp_type, cat = sources_service.classify_release(t_str, "Album")
        albums.append(
            {
                "id": a.get("browseId") or "",
                "source_kind": "ytm",
                "title": t_str,
                "year": yr,
                "type": disp_type,
                "category": cat,
                "thumbnail_url": _best_thumb(a.get("thumbnails")) or thumb,
            }
        )
    singles = []
    for s in (art.get("singles") or {}).get("results") or []:
        if not s.get("browseId"):
            continue
        t_str = s.get("title") or "Single"
        yr = sources_service.extract_year(s.get("year") or t_str)
        disp_type, cat = sources_service.classify_release(t_str, s.get("type") or "Single")
        singles.append(
            {
                "id": s.get("browseId") or "",
                "source_kind": "ytm",
                "title": t_str,
                "year": yr,
                "type": disp_type,
                "category": cat,
                "thumbnail_url": _best_thumb(s.get("thumbnails")) or thumb,
            }
        )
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

    if source == "all":
        per_src = max(4, min(limit, 10))
        tasks: dict[str, Any] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
            tasks["ytm"] = pool.submit(search_ytm, q, filter_type, per_src)
            tasks["apple_music"] = pool.submit(apple_music_service.search_apple_music, q, filter_type, per_src)
            tasks["spotify"] = pool.submit(sources_service.search_spotify, q, filter_type, per_src)
            tasks["bandcamp"] = pool.submit(sources_service.search_bandcamp, q, filter_type, per_src)
            if filter_type in {"songs", "videos"}:
                tasks["soundcloud"] = pool.submit(sources_service.search_ytdlp, q, "soundcloud", per_src)

        merged: list[dict[str, Any]] = []
        buckets: list[list[dict[str, Any]]] = []
        for fn in tasks.values():
            try:
                rows = fn.result(timeout=12) or []
                if rows:
                    buckets.append(rows)
            except Exception:
                continue
        # Interleave across platforms so every source surfaces visibly near top
        max_len = max((len(b) for b in buckets), default=0)
        q_tokens = {w for w in re.findall(r"[a-z0-9]+", q.lower()) if len(w) >= 2}
        for idx in range(max_len):
            for b in buckets:
                if idx < len(b):
                    merged.append(b[idx])
        if filter_type == "albums" and q_tokens:
            def _alb_rank(item: dict[str, Any]) -> tuple[int, int]:
                hay = f"{item.get('author', '')} {item.get('title', '')}".lower()
                exact_author = 1 if q.lower() in str(item.get("author") or "").lower() else 0
                hits = sum(1 for tok in q_tokens if tok in hay)
                return (exact_author, hits)
            merged.sort(key=_alb_rank, reverse=True)
        return {"mode": "list", "items": merged[: max(limit, 30)], "filter": filter_type, "source": "all"}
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
        items = sources_service.search_bandcamp(q, filter_type=filter_type, limit=min(limit, 20))
        return {"mode": "list", "items": items, "filter": filter_type, "source": "bandcamp"}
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


def resolve_spotify_match(match_query: str, duration_sec: float = 0.0, skip_ytm: bool = False) -> dict[str, str]:
    """Resolve a Spotify/Apple track query to the closest playable YTM/SoundCloud target."""
    cache_key = f"{match_query}|{round(duration_sec)}|{'sc' if skip_ytm else 'all'}"
    with _STREAM_LOCK:
        if cache_key in _MATCH_CACHE:
            return _MATCH_CACHE[cache_key]

    if not skip_ytm:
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
    cmd = [_detect_ffmpeg() or "ffmpeg", "-y", "-v", "error"]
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


def _quality_to_bitrate(quality: str) -> str:
    q = (quality or "").strip().lower()
    return {
        "low": "64k",
        "medium": "128k",
        "high": "256k",
        "auto": "256k",
    }.get(q, q if q.endswith("k") else "256k")


def _quality_score(abr: float, quality: str) -> float:
    q = (quality or "auto").strip().lower()
    if q == "low":
        if abr <= 0:
            return 50.0
        return (1000.0 - abr) if abr <= 96.0 else -abr
    if q in {"medium", "128k"}:
        if abr <= 0:
            return 50.0
        return 1000.0 - abs(abr - 128.0) - (120.0 if abr > 180.0 else 0.0)
    if q == "192k":
        if abr <= 0:
            return 50.0
        return 1000.0 - abs(abr - 192.0)
    return abr


def _format_matches(f: dict[str, Any], pref_format: str) -> int:
    pf = (pref_format or "auto").strip().lower()
    ext = (f.get("ext") or "").lower()
    acodec = (f.get("acodec") or "").lower()
    if pf == "auto":
        return 1 if ext in {"m4a", "mp4"} else 0
    if pf == "m4a":
        return 2 if (ext == "m4a" or "mp4a" in acodec or "aac" in acodec) else 0
    if pf == "opus":
        return 2 if ("opus" in ext or "opus" in acodec or ext == "webm") else 0
    if pf == "mp3":
        return 2 if (ext == "mp3" or "mp3" in acodec) else 0
    return 0


def _sorted_audio_formats(
    info: dict[str, Any],
    prefer_m4a: bool = True,
    quality: str = "auto",
    pref_format: str = "auto",
) -> list[dict[str, Any]]:
    """Rank extracted non-HLS HTTP audio formats by audio-only, format preference, bitrate tier, and client."""
    eff_fmt = pref_format if (pref_format and pref_format != "auto") else ("m4a" if prefer_m4a else "auto")
    candidates: list[dict[str, Any]] = []
    for f in info.get("formats") or []:
        url = f.get("url") or ""
        proto = (f.get("protocol") or "").lower()
        acodec = (f.get("acodec") or "").lower()
        if not url or not proto.startswith("http") or "m3u8" in proto:
            continue
        if acodec in {"", "none"}:
            continue
        candidates.append(f)

    def _score(f: dict[str, Any]) -> tuple[int, int, float, int]:
        is_audio_only = 1 if (f.get("vcodec") in {None, "none"}) else 0
        fmt_hit = _format_matches(f, eff_fmt)
        abr = float(f.get("abr") or f.get("tbr") or 0.0)
        q_score = _quality_score(abr, quality)
        has_vision = 1 if "c=VISIONOS" in (f.get("url") or "") else 0
        return (is_audio_only, fmt_hit, q_score, has_vision)

    candidates.sort(key=_score, reverse=True)
    return candidates


def _sorted_hls_formats(
    info: dict[str, Any],
    quality: str = "auto",
    pref_format: str = "auto",
) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for f in info.get("formats") or []:
        url = f.get("url") or ""
        proto = (f.get("protocol") or "").lower()
        acodec = (f.get("acodec") or "").lower()
        if not url or "m3u8" not in proto:
            continue
        if acodec in {"", "none"}:
            continue
        candidates.append(f)

    def _score(f: dict[str, Any]) -> tuple[int, int, float]:
        is_audio_only = 1 if (f.get("vcodec") in {None, "none"}) else 0
        fmt_hit = _format_matches(f, pref_format)
        abr = float(f.get("abr") or f.get("tbr") or 0.0)
        return (is_audio_only, fmt_hit, _quality_score(abr, quality))

    candidates.sort(key=_score, reverse=True)
    return candidates


def _select_reachable_format(
    info: dict[str, Any],
    prefer_m4a: bool = True,
    quality: str = "auto",
    pref_format: str = "auto",
) -> tuple[str, dict[str, Any], dict[str, str]] | None:
    """Try ranked audio formats in quality/format order until one yields a reachable 200/206 stream."""
    base_headers = info.get("http_headers") or {}
    tried_urls: set[str] = set()
    for f in _sorted_audio_formats(info, prefer_m4a=prefer_m4a, quality=quality, pref_format=pref_format)[:8]:
        u = f["url"]
        if u in tried_urls:
            continue
        tried_urls.add(u)
        hdrs = f.get("http_headers") or base_headers
        try:
            reachable = pick_reachable_url(u, headers=hdrs)
            return reachable, f, hdrs
        except Exception:
            continue
    return None


def _summarize_format_capabilities(info: dict[str, Any], source_url: str = "") -> tuple[list[dict[str, Any]], str]:
    fmts = [f for f in (info.get("formats") or []) if (f.get("acodec") not in {None, "none"})]
    seen: set[tuple[str, int]] = set()
    summary: list[dict[str, Any]] = []
    for f in fmts:
        ext = (f.get("ext") or "").lower()
        abr = int(round(float(f.get("abr") or f.get("tbr") or 0)))
        if (ext, abr) in seen:
            continue
        seen.add((ext, abr))
        summary.append({"ext": ext, "abr": abr})
    note = ""
    if "bandcamp.com" in (source_url or "").lower() or len(summary) <= 1:
        note = "Single quality stream provided by source."
    return summary, note


def _extract_and_pick_stream(
    target_url: str,
    force_refresh: bool = False,
    quality: str = "auto",
    pref_format: str = "auto",
) -> dict[str, Any]:
    """Extract media formats via yt-dlp (with EJS) and select a reachable CDN URL respecting quality/format."""
    now = time.time()
    q_key = (quality or "auto").strip().lower()
    f_key = (pref_format or "auto").strip().lower()
    cache_key = f"{target_url}|{q_key}|{f_key}"
    with _STREAM_LOCK:
        cached = _STREAM_CACHE.get(cache_key)
        if cached and not force_refresh and (now - cached["ts"]) < _STREAM_TTL_SEC:
            return cached

    with yt_dlp.YoutubeDL(ytdlp_opts()) as ydl:
        info = ydl.extract_info(target_url, download=False)

    mime_map = {
        "m4a": "audio/mp4",
        "mp4": "audio/mp4",
        "webm": "audio/webm",
        "opus": "audio/opus",
        "ogg": "audio/ogg",
        "mp3": "audio/mpeg",
    }
    avail_fmts, cap_note = _summarize_format_capabilities(info, target_url)

    picked = _select_reachable_format(info, prefer_m4a=True, quality=q_key, pref_format=f_key)
    if picked is not None:
        reachable_url, fmt_obj, headers = picked
        ext = (fmt_obj.get("ext") or "m4a").lower()
        abr = float(fmt_obj.get("abr") or fmt_obj.get("tbr") or 0.0)
        entry: dict[str, Any] = {
            "kind": "proxy",
            "url": reachable_url,
            "http_headers": headers,
            "mime_type": mime_map.get(ext, "audio/mp4"),
            "ext": ext,
            "abr": round(abr),
            "available_formats": avail_fmts,
            "capabilities_note": cap_note,
            "ts": now,
        }
    else:
        hls_ranked = _sorted_hls_formats(info, quality=q_key, pref_format=f_key)
        chosen = hls_ranked[0] if hls_ranked else None
        if chosen is None:
            fmt_sel = "bestaudio[protocol^=http]/bestaudio/best"
            with yt_dlp.YoutubeDL(ytdlp_opts({"format": fmt_sel})) as ydl:
                chosen = ydl.extract_info(target_url, download=False)
        proto = (chosen.get("protocol") or "https").lower()
        ext = (chosen.get("ext") or "m4a").lower()
        abr = float(chosen.get("abr") or chosen.get("tbr") or 0.0)
        acodec = (chosen.get("acodec") or "").lower()
        headers = chosen.get("http_headers") or info.get("http_headers") or {}
        chosen_url = chosen["url"]
        if "m3u8" in proto:
            if _detect_ffmpeg() is not None and not os.environ.get("YTM_ANDROID"):
                cache_path = _remux_hls_to_cache(f"{target_url}|{q_key}|{f_key}", chosen_url, headers, acodec)
                entry = {
                    "kind": "file",
                    "path": str(cache_path),
                    "mime_type": "audio/mp4" if cache_path.suffix == ".m4a" else "audio/mpeg",
                    "ext": cache_path.suffix.lstrip("."),
                    "abr": round(abr),
                    "available_formats": avail_fmts,
                    "capabilities_note": cap_note,
                    "ts": now,
                }
            else:
                entry = {
                    "kind": "hls",
                    "url": chosen_url,
                    "http_headers": headers,
                    "mime_type": "application/x-mpegURL",
                    "ext": ext,
                    "abr": round(abr),
                    "available_formats": avail_fmts,
                    "capabilities_note": cap_note,
                    "ts": now,
                }
        else:
            reachable_url = pick_reachable_url(chosen_url, headers=headers)
            entry = {
                "kind": "proxy",
                "url": reachable_url,
                "http_headers": headers,
                "mime_type": mime_map.get(ext, "audio/mp4"),
                "ext": ext,
                "abr": round(abr),
                "available_formats": avail_fmts,
                "capabilities_note": cap_note,
                "ts": now,
            }

    with _STREAM_LOCK:
        _STREAM_CACHE[cache_key] = entry
    return entry


def resolve_stream_target(
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    force_refresh: bool = False,
    quality: str = "",
    pref_format: str = "",
) -> dict[str, Any]:
    """Resolve any playable track into an HTTP stream descriptor, native HLS descriptor, or cached file."""
    settings = config.load_settings()
    eff_q = (quality or settings.get("playback_quality") or "auto").strip().lower()
    eff_fmt = (pref_format or settings.get("playback_format") or "auto").strip().lower()

    orig_video_id = video_id
    if source_kind in {"sp", "am"} and not video_id and match_query:
        matched = resolve_spotify_match(match_query, duration_sec)
        video_id = matched["video_id"]
        source_url = matched["source_url"]

    target_url = f"https://music.youtube.com/watch?v={video_id}" if video_id else source_url
    if not target_url:
        raise ValueError("Missing video_id or source_url for playback.")

    try:
        return _extract_and_pick_stream(target_url, force_refresh=force_refresh, quality=eff_q, pref_format=eff_fmt)
    except Exception:
        if source_kind in {"sp", "am"} and not orig_video_id and match_query and "music.youtube.com" in target_url:
            sc_match = resolve_spotify_match(match_query, duration_sec, skip_ytm=True)
            if sc_match.get("source_url"):
                return _extract_and_pick_stream(sc_match["source_url"], force_refresh=True, quality=eff_q, pref_format=eff_fmt)
        raise


def get_play_descriptor(
    track_id: str = "",
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    quality: str = "",
    pref_format: str = "",
    base_url: str = "http://127.0.0.1:8765",
) -> dict[str, Any]:
    """Return an ExoPlayer/browser-ready playback descriptor including HLS & quality telemetry."""
    local = db.get_track(track_id) if track_id else None
    if local is None and video_id:
        local = db.find_local_by_video_id(video_id)
    if local is None and source_url:
        local = db.find_local_by_source_url(source_url)
    if local and local.get("local_path") and Path(local["local_path"]).is_file():
        lp = Path(local["local_path"])
        return {
            "mode": "local",
            "url": f"{base_url.rstrip('/')}/api/local/audio/{urllib.parse.quote(local['id'])}",
            "file_path": str(lp),
            "http_headers": {},
            "mime_type": "audio/mp4" if lp.suffix.lower() == ".m4a" else "audio/*",
            "ext": lp.suffix.lstrip(".").lower(),
            "abr": 0,
            "available_formats": [],
            "capabilities_note": "Playing offline local file.",
        }

    st = resolve_stream_target(
        video_id=video_id,
        source_url=source_url,
        source_kind=source_kind,
        match_query=match_query,
        duration_sec=duration_sec,
        quality=quality,
        pref_format=pref_format,
    )
    qs = urllib.parse.urlencode(
        {
            "video_id": video_id,
            "source_url": source_url,
            "source_kind": source_kind,
            "match_query": match_query,
            "duration_sec": str(duration_sec or 0),
            "quality": quality or "",
            "fmt": pref_format or "",
        }
    )
    proxy_url = f"{base_url.rstrip('/')}/api/stream_track?{qs}"
    if st.get("kind") == "hls":
        return {
            "mode": "hls",
            "url": st["url"],
            "proxy_url": proxy_url,
            "http_headers": st.get("http_headers") or {},
            "mime_type": "application/x-mpegURL",
            "ext": st.get("ext") or "m4a",
            "abr": st.get("abr") or 0,
            "available_formats": st.get("available_formats") or [],
            "capabilities_note": st.get("capabilities_note") or "",
        }
    if st.get("kind") == "file":
        return {
            "mode": "proxy",
            "url": proxy_url,
            "http_headers": {},
            "mime_type": st.get("mime_type") or "audio/mp4",
            "ext": st.get("ext") or "m4a",
            "abr": st.get("abr") or 0,
            "available_formats": st.get("available_formats") or [],
            "capabilities_note": st.get("capabilities_note") or "",
        }
    return {
        "mode": "proxy",
        "url": proxy_url,
        "direct_url": st["url"],
        "http_headers": st.get("http_headers") or {},
        "mime_type": st.get("mime_type") or "audio/mp4",
        "ext": st.get("ext") or "m4a",
        "abr": st.get("abr") or 0,
        "available_formats": st.get("available_formats") or [],
        "capabilities_note": st.get("capabilities_note") or "",
    }


def resolve_stream(video_id: str, force_refresh: bool = False) -> dict[str, Any]:
    """Backwards-compatible wrapper for video_id streaming."""
    return resolve_stream_target(video_id=video_id, force_refresh=force_refresh)


def _transcode_or_remux(
    src_file: Path, dst_file: Path, fmt: str, quality: str, loudnorm: bool = False
) -> Path:
    """Convert downloaded source audio to target format with ffmpeg, or move directly when ffmpeg absent (Android)."""
    dst_file.parent.mkdir(parents=True, exist_ok=True)
    src_ext = src_file.suffix.lstrip(".").lower()
    ffmpeg_bin = _detect_ffmpeg()
    if ffmpeg_bin is None:
        actual_dst = dst_file.with_suffix(src_file.suffix or f".{fmt}")
        shutil.move(str(src_file), str(actual_dst))
        return actual_dst

    bitrate = _quality_to_bitrate(quality)
    af_args = ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11"] if loudnorm else []

    if fmt in {"auto", "m4a"}:
        if src_ext == "m4a" and not loudnorm and quality in {"auto", "high", "256k"}:
            shutil.move(str(src_file), str(dst_file))
            return dst_file
        cmd = [
            ffmpeg_bin, "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "aac", "-b:a", bitrate, "-movflags", "+faststart", str(dst_file),
        ]
    elif fmt == "mp3":
        if src_ext == "mp3" and not loudnorm and quality in {"auto", "high", "256k"}:
            shutil.move(str(src_file), str(dst_file))
            return dst_file
        cmd = [
            ffmpeg_bin, "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "libmp3lame", "-b:a", bitrate, "-id3v2_version", "3", str(dst_file),
        ]
    elif fmt == "opus":
        if src_ext == "opus" and not loudnorm and quality in {"auto", "high", "256k"}:
            shutil.move(str(src_file), str(dst_file))
            return dst_file
        cmd = [
            ffmpeg_bin, "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "libopus", "-b:a", bitrate, str(dst_file),
        ]
    elif fmt == "flac":
        cmd = [
            ffmpeg_bin, "-y", "-v", "error", "-i", str(src_file),
            "-vn", *af_args, "-c:a", "flac", str(dst_file),
        ]
    else:
        raise ValueError(f"Unsupported export format: {fmt}")

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg conversion failed: {res.stderr.strip()}")
    return dst_file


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


def _download_with_range_chunks(
    url: str,
    headers: dict[str, str],
    out_path: Path,
    chunk_size: int = 1024 * 1024,
) -> None:
    """Download direct HTTP audio in 1 MB Range chunks to avoid YouTube un-ranged throttling and >1 MB 403s."""
    offset = 0
    total_size: int | None = None
    with httpx.Client(timeout=httpx.Timeout(4.5, read=20.0), follow_redirects=True) as client:
        with out_path.open("wb") as fh:
            while True:
                end = offset + chunk_size - 1
                if total_size is not None:
                    if offset >= total_size:
                        break
                    end = min(end, total_size - 1)
                requested_len = end - offset + 1
                hdrs = {**headers, "Range": f"bytes={offset}-{end}"}
                r = client.get(url, headers=hdrs)
                if r.status_code == 416 and offset > 0:
                    break
                r.raise_for_status()
                if r.status_code == 200:
                    fh.write(r.content)
                    break
                data = r.content
                if not data:
                    break
                fh.write(data)
                cr = r.headers.get("content-range", "")
                if "/" in cr:
                    tail = cr.rsplit("/", 1)[-1].strip()
                    if tail.isdigit():
                        total_size = int(tail)
                offset += len(data)
                if total_size is None and len(data) < requested_len:
                    break


def _try_download_direct_formats(
    info: dict[str, Any],
    out_dir: Path,
    stem: str,
    prefer_m4a: bool,
    quality: str = "auto",
    pref_format: str = "auto",
) -> tuple[Path | None, Exception | None]:
    base_headers = info.get("http_headers") or {}
    last_err: Exception | None = None
    for fmt_obj in _sorted_audio_formats(info, prefer_m4a=prefer_m4a, quality=quality, pref_format=pref_format)[:6]:
        ext = (fmt_obj.get("ext") or "m4a").lower()
        hdrs = fmt_obj.get("http_headers") or base_headers
        out_path = out_dir / f"{stem}.{ext}"
        for cand_url in _googlevideo_candidate_urls(fmt_obj["url"]):
            try:
                _download_with_range_chunks(cand_url, hdrs, out_path)
                if out_path.is_file() and out_path.stat().st_size > 0:
                    return out_path, None
            except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
                mark_stream_host_dead(cand_url)
                last_err = exc
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code >= 500:
                    mark_stream_host_dead(cand_url)
                last_err = exc
            except Exception as exc:
                last_err = exc
            out_path.unlink(missing_ok=True)
    return None, last_err


def download_audio_source(
    dl_url: str,
    out_dir: Path,
    stem: str = "audio",
    fmt_selector: str = "bestaudio[protocol^=http][ext=m4a]/bestaudio[protocol^=http]/bestaudio/best",
    quality: str = "auto",
    pref_format: str = "auto",
) -> tuple[Path, dict[str, Any]]:
    """Extract & download audio with EJS solving, quality/format tiering, and CDN failover."""
    with yt_dlp.YoutubeDL(ytdlp_opts()) as ydl:
        info = ydl.extract_info(dl_url, download=False)

    prefer_m4a = ("ext=m4a" in fmt_selector) if pref_format == "auto" else (pref_format == "m4a")
    direct_fmts = _sorted_audio_formats(info, prefer_m4a=prefer_m4a, quality=quality, pref_format=pref_format)
    if direct_fmts:
        dl_file, last_err = _try_download_direct_formats(
            info, out_dir, stem, prefer_m4a, quality=quality, pref_format=pref_format
        )
        if dl_file is not None:
            return dl_file, info
        if "youtube.com" in dl_url or "youtu.be" in dl_url:
            alt_opts = ytdlp_opts(
                {"extractor_args": {"youtube": {"player_client": ["tv_simply", "visionos", "web_safari"]}}}
            )
            with yt_dlp.YoutubeDL(alt_opts) as ydl:
                alt_info = ydl.extract_info(dl_url, download=False)
            if _sorted_audio_formats(alt_info, prefer_m4a=prefer_m4a, quality=quality, pref_format=pref_format):
                dl_file, alt_err = _try_download_direct_formats(
                    alt_info, out_dir, stem, prefer_m4a, quality=quality, pref_format=pref_format
                )
                if dl_file is not None:
                    return dl_file, alt_info
                last_err = alt_err or last_err
        raise RuntimeError(f"Direct CDN download failed across fallback nodes ({type(last_err).__name__}: {last_err})")

    # For HLS-only sources (e.g. SoundCloud), select bitrate-matched HLS format id cleanly without requiring ffmpeg
    hls_ranked = _sorted_hls_formats(info, quality=quality, pref_format=pref_format)
    chosen_fmt = str(hls_ranked[0]["format_id"]) if hls_ranked and hls_ranked[0].get("format_id") else fmt_selector
    with yt_dlp.YoutubeDL(
        ytdlp_opts({"format": chosen_fmt, "outtmpl": str(out_dir / f"{stem}.%(ext)s")})
    ) as ydl:
        info = ydl.extract_info(dl_url, download=True)
    files = [p for p in out_dir.glob(f"{stem}.*") if p.is_file()]
    if not files:
        raise RuntimeError("yt-dlp finished without producing an audio file.")
    return files[0], info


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
    """Download, convert (when ffmpeg present), tag, fetch synced lyrics, and save any track offline."""
    settings = config.load_settings()
    sync_pb = bool(settings.get("sync_download_quality", True))
    pb_fmt = str(settings.get("playback_format") or "auto").strip().lower()
    pb_q = str(settings.get("playback_quality") or "auto").strip().lower()

    fmt = str(settings.get("audio_format") or "m4a").strip().lower()
    if sync_pb and pb_fmt in {"m4a", "opus", "mp3"}:
        fmt = pb_fmt
    if fmt == "auto":
        fmt = "m4a"

    quality = str(settings.get("audio_quality") or "256k").strip().lower()
    if sync_pb and pb_q in {"low", "medium", "high", "128k", "192k", "256k", "320k"}:
        quality = pb_q

    loudnorm = bool(settings.get("loudnorm_export", False)) or (
        bool(os.environ.get("YTM_ANDROID")) and bool(settings.get("normalize_playback", False))
    )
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
            ydl_fmt = (
                "bestaudio[protocol^=http][ext=m4a]/bestaudio[protocol^=http]/bestaudio/best"
                if fmt == "m4a"
                else "bestaudio[protocol^=http]/bestaudio/best"
            )
            try:
                src_file, info = download_audio_source(
                    dl_url,
                    td_path,
                    stem=dl_video_id or "track",
                    fmt_selector=ydl_fmt,
                    quality=quality,
                    pref_format=fmt,
                )
            except Exception:
                if source_kind in {"sp", "am"} and not video_id:
                    q = match_query or f"{artist} - {title}"
                    sc_matched = resolve_spotify_match(q, duration_sec, skip_ytm=True)
                    src_file, info = download_audio_source(
                        sc_matched["source_url"],
                        td_path,
                        stem="sc_track",
                        fmt_selector=ydl_fmt,
                        quality=quality,
                        pref_format=fmt,
                    )
                else:
                    raise
            actual_dur = float(duration_sec or info.get("duration") or 0)
            if not thumbnail_url:
                thumbnail_url = info.get("thumbnail") or ""
            if not album:
                album = info.get("album") or playlist_name

            db.upsert_job(
                {
                    "job_id": job_id,
                    "video_id": dl_video_id,
                    "source_url": source_url or dl_url,
                    "title": title,
                    "artist": artist,
                    "status": "tagging",
                    "progress": 70.0,
                    "message": "Tagging & fetching synced lyrics...",
                }
            )

            out_path = _transcode_or_remux(src_file, out_path, fmt, quality, loudnorm=loudnorm)
            actual_fmt = out_path.suffix.lstrip(".").lower() or fmt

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
            "format": actual_fmt,
            "source": source_kind or "ytm",
        }
        _publish_android_public_file(out_path, playlist_name or artist)
        if lrc_path and Path(lrc_path).is_file():
            _publish_android_public_file(Path(lrc_path), playlist_name or artist)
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


def _publish_android_public_file(local_path: Path, subfolder: str = "") -> None:
    """When running inside Android APK, publish exported audio/lrc/m3u8 into public Music/YTM_Library for AIMP."""
    if not os.environ.get("YTM_ANDROID"):
        return
    try:
        from com.local.ytmplayer import MediaExportHelper
        sub = _sanitize_fs(subfolder) if subfolder else ""
        MediaExportHelper.publishToPublicMusic(str(local_path), sub)
    except Exception:
        pass


def write_playlist_m3u8(playlist_name: str, tracks: list[dict[str, Any]]) -> Path:
    """Write a UTF-8 .m3u8 playlist file for any external player (AIMP, VLC, Poweramp, etc.)."""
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
    _publish_android_public_file(m3u_path, playlist_name)
    return m3u_path


def create_job_id() -> str:
    return uuid.uuid4().hex[:12]
