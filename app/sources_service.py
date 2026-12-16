"""Multi-source adapters for Spotify (spotifyscraper), SoundCloud, Bandcamp, YouTube, and YTM Artists."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import yt_dlp
from spotify_scraper import SpotifyClient

from . import db


def _pick_image(images: Any) -> str:
    if not images:
        return ""
    best = max(images, key=lambda im: int(getattr(im, "width", 0) or 0))
    return getattr(best, "url", "") or ""


def _track_id_for_url(prefix: str, url: str) -> str:
    return f"{prefix}:{hashlib.sha1(url.encode('utf-8')).hexdigest()[:14]}"


def _enrich_local(item: dict[str, Any]) -> dict[str, Any]:
    vid = item.get("video_id") or ""
    surl = item.get("source_url") or ""
    local = db.find_local_by_video_id(vid) if vid else None
    if local is None and surl:
        local = db.find_local_by_source_url(surl)
    lp = local["local_path"] if local and Path(local["local_path"]).is_file() else ""
    lrc = ""
    if lp and Path(lp).with_suffix(".lrc").is_file():
        lrc = str(Path(lp).with_suffix(".lrc"))
    item["local_path"] = lp
    item["lrc_path"] = lrc
    if local and local.get("format"):
        item["format"] = local["format"]
    return item


def normalize_sp_track(t: Any, album_override: str = "", thumb_override: str = "") -> dict[str, Any]:
    """Convert a spotify_scraper Track model into the unified player track dict."""
    artists = ", ".join(getattr(a, "name", "") for a in (getattr(t, "artists", None) or ()) if getattr(a, "name", ""))
    alb_obj = getattr(t, "album", None)
    album_name = getattr(alb_obj, "name", "") if alb_obj else album_override
    thumb = _pick_image(getattr(t, "images", None)) or _pick_image(getattr(alb_obj, "images", None)) or thumb_override
    sp_id = getattr(t, "id", "") or ""
    sp_url = getattr(t, "url", "") or (f"https://open.spotify.com/track/{sp_id}" if sp_id else "")
    dur = float(getattr(t, "duration_ms", 0) or 0) / 1000.0
    title = getattr(t, "name", None) or "Unknown Track"
    return _enrich_local(
        {
            "id": f"sp:{sp_id}" if sp_id else _track_id_for_url("sp", sp_url or title),
            "source_kind": "sp",
            "video_id": "",
            "source_url": sp_url,
            "match_query": f"{artists} - {title}".strip(" -"),
            "title": title,
            "artist": artists or "Unknown Artist",
            "album": album_name or album_override,
            "duration_sec": dur,
            "thumbnail_url": thumb,
            "source": "spotify",
        }
    )


def search_spotify(query: str, filter_type: str = "songs", limit: int = 20) -> list[dict[str, Any]]:
    """Search Spotify public catalog via spotifyscraper."""
    type_map = {
        "songs": "track",
        "videos": "track",
        "albums": "album",
        "playlists": "playlist",
        "artists": "artist",
    }
    sp_type = type_map.get(filter_type, "track")
    client = SpotifyClient()
    try:
        res = client.search(query, types=(sp_type,), limit=limit)
        if sp_type == "track":
            return [normalize_sp_track(t) for t in (res.tracks or ())]
        if sp_type == "artist":
            out = []
            for a in res.artists or ():
                aid = getattr(a, "id", "") or ""
                url = getattr(a, "url", None) or f"https://open.spotify.com/artist/{aid}"
                out.append(
                    {
                        "id": url,
                        "source_kind": "sp",
                        "name": getattr(a, "name", "Artist"),
                        "subtitle": "Spotify Artist",
                        "thumbnail_url": _pick_image(getattr(a, "images", None)),
                        "type": "artist",
                    }
                )
            return out
        if sp_type == "album":
            out = []
            for al in res.albums or ():
                aid = getattr(al, "id", "") or ""
                url = getattr(al, "url", None) or f"https://open.spotify.com/album/{aid}"
                artists = ", ".join(getattr(x, "name", "") for x in (getattr(al, "artists", None) or ()))
                out.append(
                    {
                        "id": url,
                        "source_kind": "sp",
                        "title": getattr(al, "name", "Album"),
                        "author": artists or "Spotify Album",
                        "count": "",
                        "type": "album",
                        "thumbnail_url": _pick_image(getattr(al, "images", None)),
                    }
                )
            return out
        out = []
        for pl in res.playlists or ():
            pid = getattr(pl, "id", "") or ""
            url = getattr(pl, "url", None) or f"https://open.spotify.com/playlist/{pid}"
            owner = getattr(getattr(pl, "owner", None), "name", "") or "Spotify"
            out.append(
                {
                    "id": url,
                    "source_kind": "sp",
                    "title": getattr(pl, "name", "Playlist"),
                    "author": owner,
                    "count": getattr(pl, "total_tracks", "") or "",
                    "type": "playlist",
                    "thumbnail_url": _pick_image(getattr(pl, "images", None)),
                }
            )
        return out
    finally:
        client.close()


def get_spotify_artist(artist_id_or_url: str) -> dict[str, Any]:
    """Fetch Spotify artist profile, top tracks, and albums."""
    url = artist_id_or_url if "://" in artist_id_or_url else f"https://open.spotify.com/artist/{artist_id_or_url}"
    client = SpotifyClient()
    try:
        art = client.get_artist(url)
        thumb = _pick_image(getattr(art, "images", None))
        top_tracks = [normalize_sp_track(t, thumb_override=thumb) for t in (art.top_tracks or ())]
        albums = []
        for al in art.albums or ():
            aid = getattr(al, "id", "") or ""
            aurl = getattr(al, "url", None) or f"https://open.spotify.com/album/{aid}"
            albums.append(
                {
                    "id": aurl,
                    "source_kind": "sp",
                    "title": getattr(al, "name", "Album"),
                    "year": str(getattr(al, "release_date", "") or "")[:4],
                    "type": "Album",
                    "thumbnail_url": _pick_image(getattr(al, "images", None)) or thumb,
                }
            )
        singles = []
        for sg in art.singles or ():
            sid = getattr(sg, "id", "") or ""
            surl = getattr(sg, "url", None) or f"https://open.spotify.com/album/{sid}"
            singles.append(
                {
                    "id": surl,
                    "source_kind": "sp",
                    "title": getattr(sg, "name", "Single"),
                    "year": str(getattr(sg, "release_date", "") or "")[:4],
                    "type": "Single",
                    "thumbnail_url": _pick_image(getattr(sg, "images", None)) or thumb,
                }
            )
        listeners = getattr(art, "monthly_listeners", None)
        sub_str = f"{listeners:,} monthly listeners" if isinstance(listeners, int) and listeners > 0 else "Spotify Artist"
        return {
            "id": url,
            "source_kind": "sp",
            "name": getattr(art, "name", "Artist"),
            "subscribers": sub_str,
            "description": getattr(art, "biography", "") or "",
            "thumbnail_url": thumb,
            "top_songs": top_tracks,
            "albums": albums,
            "singles": singles,
        }
    finally:
        client.close()


def load_spotify_url(url_or_uri: str, max_tracks: int = 150) -> dict[str, Any]:
    """Load Spotify track, album, or playlist URL/URI into unified track list."""
    norm = url_or_uri.strip()
    if norm.startswith("spotify:"):
        parts = norm.split(":")
        if len(parts) >= 3:
            norm = f"https://open.spotify.com/{parts[1]}/{parts[2]}"
    norm = re.sub(r"/intl-[a-zA-Z-]+/", "/", norm)

    client = SpotifyClient()
    try:
        if "/track/" in norm:
            t = client.get_track(norm)
            trk = normalize_sp_track(t)
            return {"title": trk["title"], "id": norm, "source_kind": "sp", "tracks": [trk], "collections": []}
        if "/album/" in norm:
            alb = client.get_album(norm)
            thumb = _pick_image(getattr(alb, "images", None))
            alb_name = getattr(alb, "name", "Album")
            tracks = [normalize_sp_track(t, album_override=alb_name, thumb_override=thumb) for t in (alb.tracks or ())]
            return {"title": alb_name, "id": norm, "source_kind": "sp", "thumbnail_url": thumb, "tracks": tracks, "collections": []}
        if "/playlist/" in norm:
            pl = client.get_playlist(norm, max_tracks=max_tracks)
            thumb = _pick_image(getattr(pl, "images", None))
            tracks = []
            for pt in pl.tracks or ():
                inner = getattr(pt, "track", pt)
                if inner is not None and getattr(inner, "name", None):
                    tracks.append(normalize_sp_track(inner, thumb_override=thumb))
            return {"title": getattr(pl, "name", "Playlist"), "id": norm, "source_kind": "sp", "thumbnail_url": thumb, "tracks": tracks, "collections": []}
        raise ValueError("Unsupported Spotify URL (expected track, album, playlist, or artist URL).")
    finally:
        client.close()


def _normalize_ytdlp_entry(entry: dict[str, Any], kind: str, fallback_album: str = "") -> dict[str, Any] | None:
    surl = entry.get("webpage_url") or entry.get("url") or ""
    if not surl:
        return None
    title = entry.get("track") or entry.get("title") or "Untitled"
    artist = entry.get("artist") or entry.get("uploader") or entry.get("channel") or "Unknown Artist"
    thumb = entry.get("thumbnail") or ""
    if not thumb and entry.get("thumbnails"):
        thumb = max(entry["thumbnails"], key=lambda t: int(t.get("width") or 0)).get("url", "")
    vid = entry.get("id") if kind == "yt" else ""
    tid = f"yt:{vid}" if vid else _track_id_for_url(kind, surl)
    return _enrich_local(
        {
            "id": tid,
            "source_kind": kind,
            "video_id": vid or "",
            "source_url": surl,
            "match_query": f"{artist} - {title}",
            "title": title,
            "artist": artist,
            "album": entry.get("album") or fallback_album,
            "duration_sec": float(entry.get("duration") or 0),
            "thumbnail_url": thumb,
            "source": kind,
        }
    )


def search_ytdlp(query: str, source: str, limit: int = 20) -> list[dict[str, Any]]:
    """Search SoundCloud (`scsearch:`) or general YouTube (`ytsearch:`) via yt-dlp."""
    if source == "soundcloud":
        spec = f"scsearch{limit}:{query}"
        kind = "sc"
    elif source == "youtube":
        spec = f"ytsearch{limit}:{query}"
        kind = "yt"
    else:
        raise ValueError(f"Unsupported yt-dlp search source: {source}")

    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True}) as ydl:
        res = ydl.extract_info(spec, download=False)
    out = [_normalize_ytdlp_entry(e, kind) for e in (res.get("entries") or [])]
    return [x for x in out if x is not None]


def load_ytdlp_url(url: str, kind: str) -> dict[str, Any]:
    """Load any SoundCloud or Bandcamp track, album, playlist, or artist URL via yt-dlp."""
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True}) as ydl:
        info = ydl.extract_info(url, download=False)

    entries = info.get("entries")
    title = info.get("title") or info.get("uploader") or url
    thumb = info.get("thumbnail") or ""

    if not entries:
        trk = _normalize_ytdlp_entry(info, kind)
        return {"title": title, "id": url, "source_kind": kind, "thumbnail_url": thumb, "tracks": [trk] if trk else [], "collections": []}

    tracks: list[dict[str, Any]] = []
    collections: list[dict[str, Any]] = []
    for e in entries:
        eurl = e.get("webpage_url") or e.get("url") or ""
        if kind == "bc" and ("/album/" in eurl or e.get("_type") == "url") and "/track/" not in eurl:
            collections.append(
                {
                    "id": eurl,
                    "source_kind": "bc",
                    "title": e.get("title") or eurl.rsplit("/", 1)[-1],
                    "author": info.get("uploader") or "Bandcamp",
                    "count": "",
                    "type": "album",
                    "thumbnail_url": e.get("thumbnail") or thumb,
                }
            )
        else:
            nt = _normalize_ytdlp_entry(e, kind, fallback_album=title)
            if nt:
                tracks.append(nt)

    return {
        "title": title,
        "id": url,
        "source_kind": kind,
        "thumbnail_url": thumb,
        "tracks": tracks,
        "collections": collections,
    }
