"""Apple Music catalog, personal library (`amp-api`), and iTunes/Apple Music XML/TXT export adapter."""

from __future__ import annotations

import hashlib
import html
import json
import plistlib
import re
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from . import config, db, sources_service

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_SSR_RE = re.compile(r'<script[^>]+id="serialized-server-data"[^>]*>(.*?)</script>', re.DOTALL)


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    txt = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    txt = re.sub(r"</p>\s*<p[^>]*>", "\n\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", "", txt)
    return html.unescape(txt).strip()


def _am_artwork_url(raw_url: str | None, size: int = 600) -> str:
    if not raw_url:
        return ""
    url = str(raw_url).strip()
    if "{w}" in url or "{h}" in url:
        url = (
            url.replace("{w}", str(size))
            .replace("{h}", str(size))
            .replace("{c}", "bb")
            .replace("{f}", "jpg")
        )
    elif "100x100bb" in url:
        url = url.replace("100x100bb", f"{size}x{size}bb")
    return url


def _extract_artwork(obj: Any, size: int = 600) -> str:
    if not isinstance(obj, dict):
        return ""
    for key in ("artwork", "circleArtwork", "wideArtwork"):
        art = obj.get(key)
        if isinstance(art, dict):
            d = art.get("dictionary")
            if isinstance(d, dict) and d.get("url"):
                return _am_artwork_url(d["url"], size=size)
            if art.get("url"):
                return _am_artwork_url(art["url"], size=size)
    if obj.get("artworkUrl100"):
        return _am_artwork_url(obj["artworkUrl100"], size=size)
    if obj.get("url") and "{w}" in str(obj.get("url")):
        return _am_artwork_url(obj["url"], size=size)
    return ""


def _track_id_for_key(prefix: str, key: str) -> str:
    return f"{prefix}:{hashlib.sha1(key.encode('utf-8')).hexdigest()[:14]}"


def normalize_am_track(
    *,
    title: str,
    artist: str = "",
    album: str = "",
    duration_sec: float = 0.0,
    thumbnail_url: str = "",
    source_url: str = "",
    adam_id: str = "",
) -> dict[str, Any]:
    """Build a unified player track dict with `source_kind='am'` (auto-matched on playback/export)."""
    clean_title = (title or "Unknown Track").strip()
    clean_artist = (artist or "Unknown Artist").strip()
    clean_album = (album or "").strip()
    tid = f"am:{adam_id}" if adam_id else _track_id_for_key("am", source_url or f"{clean_artist}|{clean_title}|{clean_album}")
    return sources_service._enrich_local(
        {
            "id": tid,
            "source_kind": "am",
            "video_id": "",
            "source_url": source_url or f"https://music.apple.com/us/search?term={urllib.parse.quote(clean_artist + ' ' + clean_title)}",
            "match_query": f"{clean_artist} - {clean_title}".strip(" -"),
            "title": clean_title,
            "artist": clean_artist,
            "album": clean_album,
            "duration_sec": float(duration_sec or 0),
            "thumbnail_url": thumbnail_url,
            "source": "apple_music",
        }
    )


def _itunes_track_to_dict(item: dict[str, Any], album_override: str = "", thumb_override: str = "") -> dict[str, Any]:
    tid = str(item.get("trackId") or "")
    dur = float(item.get("trackTimeMillis") or 0) / 1000.0
    return normalize_am_track(
        title=item.get("trackName") or item.get("collectionName") or "Unknown Track",
        artist=item.get("artistName") or "Unknown Artist",
        album=item.get("collectionName") or album_override,
        duration_sec=dur,
        thumbnail_url=_am_artwork_url(item.get("artworkUrl100")) or thumb_override,
        source_url=item.get("trackViewUrl") or item.get("collectionViewUrl") or "",
        adam_id=tid,
    )


def _fetch_apple_ssr(url: str) -> list[dict[str, Any]]:
    """Fetch `serialized-server-data` sections from a public `music.apple.com` page."""
    with httpx.Client(headers={"User-Agent": _UA, "Accept-Language": "en-US,en;q=0.9"}, follow_redirects=True, timeout=15.0) as client:
        resp = client.get(url)
        resp.raise_for_status()
    m = _SSR_RE.search(resp.text)
    if not m:
        raise RuntimeError("Apple Music page did not include serialized metadata.")
    payload = json.loads(m.group(1))
    top_data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(top_data, list) or not top_data:
        return []
    inner = top_data[0].get("data") if isinstance(top_data[0], dict) else {}
    return inner.get("sections") or [] if isinstance(inner, dict) else []


def _parse_ssr_track(
    item: dict[str, Any],
    artist_override: str = "",
    album_override: str = "",
    thumb_override: str = "",
) -> dict[str, Any] | None:
    title = item.get("title") or ""
    if not title:
        return None
    sub_titles = [str(x.get("title") or "") for x in (item.get("subtitleLinks") or []) if isinstance(x, dict) and x.get("title")]
    tert_titles = [str(x.get("title") or "") for x in (item.get("tertiaryLinks") or []) if isinstance(x, dict) and x.get("title")]

    artist = item.get("artistName") or ""
    album = album_override
    if not artist:
        if artist_override:
            artist = artist_override
            if not album and sub_titles:
                album = sub_titles[0].split("·")[0].strip()
        elif sub_titles:
            artist = ", ".join(sub_titles)
    if not album and tert_titles:
        album = tert_titles[0]

    cd = item.get("contentDescriptor") or {}
    idents = cd.get("identifiers") or {}
    adam_id = str(idents.get("storeAdamID") or item.get("id") or "")
    if adam_id.startswith("track-lockup"):
        adam_id = adam_id.rsplit(" - ", 1)[-1]
    surl = cd.get("url") or ""
    dur = float(item.get("duration") or 0) / 1000.0
    thumb = _extract_artwork(item) or thumb_override
    return normalize_am_track(
        title=title,
        artist=artist,
        album=album,
        duration_sec=dur,
        thumbnail_url=thumb,
        source_url=surl,
        adam_id=adam_id,
    )


def _extract_storefront_and_id(url: str) -> tuple[str, str]:
    parsed = urllib.parse.urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    storefront = parts[0] if parts and len(parts[0]) == 2 else "us"
    tail_id = parts[-1] if parts else ""
    return storefront, tail_id


def search_apple_music(
    query: str,
    filter_type: str = "songs",
    limit: int = 20,
    storefront: str = "us",
) -> list[dict[str, Any]]:
    """Search Apple Music catalog across songs, artists, albums, and playlists."""
    q = query.strip()
    if not q:
        return []

    if filter_type in {"songs", "videos"}:
        with httpx.Client(timeout=12.0) as client:
            r = client.get(
                "https://itunes.apple.com/search",
                params={"term": q, "country": storefront, "media": "music", "entity": "song", "limit": limit},
            )
            r.raise_for_status()
            rows = r.json().get("results") or []
        if rows:
            return [_itunes_track_to_dict(it) for it in rows if it.get("trackName")][:limit]

    if filter_type == "albums":
        with httpx.Client(timeout=12.0) as client:
            r = client.get(
                "https://itunes.apple.com/search",
                params={"term": q, "country": storefront, "media": "music", "entity": "album", "limit": limit},
            )
            r.raise_for_status()
            rows = r.json().get("results") or []
        out = []
        for al in rows:
            url = al.get("collectionViewUrl") or ""
            if not url:
                continue
            out.append(
                {
                    "id": url,
                    "source_kind": "am",
                    "title": al.get("collectionName") or "Album",
                    "author": al.get("artistName") or "Apple Music",
                    "count": al.get("trackCount") or "",
                    "type": "album",
                    "thumbnail_url": _am_artwork_url(al.get("artworkUrl100")),
                }
            )
        return out[:limit]

    # Artists & Playlists: music.apple.com SSR search returns thumbnails & playlists directly
    search_url = f"https://music.apple.com/{storefront}/search?term={urllib.parse.quote(q)}"
    sections = _fetch_apple_ssr(search_url)

    if filter_type == "artists":
        out: list[dict[str, Any]] = []
        for sec in sections:
            if sec.get("itemKind") == "bubbleLockup" or "artist" in str(sec.get("id") or ""):
                for it in sec.get("items") or []:
                    cd = it.get("contentDescriptor") or {}
                    aurl = cd.get("url") or ""
                    titles = it.get("titleLinks") or []
                    name = (titles[0].get("title") if titles else None) or it.get("title") or ""
                    if not name or not aurl:
                        continue
                    out.append(
                        {
                            "id": aurl,
                            "source_kind": "am",
                            "name": name,
                            "subtitle": "Apple Music Artist",
                            "thumbnail_url": _extract_artwork(it),
                            "type": "artist",
                        }
                    )
                if out:
                    return out[:limit]
        # Fallback to iTunes artist search
        with httpx.Client(timeout=10.0) as client:
            r = client.get("https://itunes.apple.com/search", params={"term": q, "country": storefront, "entity": "musicArtist", "limit": limit})
            r.raise_for_status()
            for a in r.json().get("results") or []:
                if a.get("artistLinkUrl"):
                    out.append(
                        {
                            "id": a["artistLinkUrl"],
                            "source_kind": "am",
                            "name": a.get("artistName") or "Artist",
                            "subtitle": a.get("primaryGenreName") or "Apple Music Artist",
                            "thumbnail_url": "",
                            "type": "artist",
                        }
                    )
        return out[:limit]

    if filter_type == "playlists":
        out = []
        for sec in sections:
            if "playlist" in str(sec.get("id") or "").lower():
                for it in sec.get("items") or []:
                    cd = it.get("contentDescriptor") or {}
                    purl = cd.get("url") or ""
                    titles = it.get("titleLinks") or []
                    subs = it.get("subtitleLinks") or []
                    title = (titles[0].get("title") if titles else None) or it.get("title") or "Playlist"
                    author = (subs[0].get("title") if subs else None) or "Apple Music"
                    if not purl:
                        continue
                    out.append(
                        {
                            "id": purl,
                            "source_kind": "am",
                            "title": title,
                            "author": author,
                            "count": it.get("trackCount") or "",
                            "type": "playlist",
                            "thumbnail_url": _extract_artwork(it),
                        }
                    )
                if out:
                    return out[:limit]
        return out[:limit]

    # Fallback songs from SSR
    out_tracks: list[dict[str, Any]] = []
    for sec in sections:
        if sec.get("itemKind") == "trackLockup":
            for it in sec.get("items") or []:
                trk = _parse_ssr_track(it)
                if trk:
                    out_tracks.append(trk)
    return out_tracks[:limit]


def get_apple_music_artist(artist_id_or_url: str, storefront: str = "us") -> dict[str, Any]:
    """Fetch Apple Music artist profile, bio, top songs, albums, and singles."""
    if "://" in artist_id_or_url:
        url = artist_id_or_url
    else:
        url = f"https://music.apple.com/{storefront}/artist/artist/{artist_id_or_url.strip()}"

    sections = _fetch_apple_ssr(url)
    name = "Artist"
    bio = ""
    thumb = ""
    top_songs: list[dict[str, Any]] = []
    albums: list[dict[str, Any]] = []
    singles: list[dict[str, Any]] = []

    for sec in sections:
        kind = sec.get("itemKind") or ""
        sid = str(sec.get("id") or "")
        items = sec.get("items") or []
        if kind == "artistDetailHeader" and items:
            hdr = items[0]
            name = hdr.get("title") or name
            bio = _strip_html(hdr.get("bio"))
            thumb = _extract_artwork(hdr, size=800)
        elif kind == "artistFeaturedContentAndTracks" and items:
            for trk_raw in items[0].get("tracks") or []:
                trk = _parse_ssr_track(trk_raw, artist_override=name, thumb_override=thumb)
                if trk:
                    top_songs.append(trk)
        elif kind == "squareLockup":
            is_album_sec = "Albums-SquareLockupSection" in sid or "LiveAlbums" in sid or "CompilationAlbums" in sid
            is_single_sec = "ArtistSingles" in sid
            if not (is_album_sec or is_single_sec):
                continue
            for it in items:
                cd = it.get("contentDescriptor") or {}
                aurl = cd.get("url") or ""
                if not aurl:
                    continue
                tlinks = it.get("titleLinks") or []
                slinks = it.get("subtitleLinks") or []
                title = (tlinks[0].get("title") if tlinks else None) or it.get("title") or "Release"
                raw_year = (slinks[0].get("title") if slinks else "") or ""
                base_type = "Single" if is_single_sec else ("Live" if "LiveAlbums" in sid else ("Compilation" if "CompilationAlbums" in sid else "Album"))
                disp_type, cat = sources_service.classify_release(title, base_type)
                entry = {
                    "id": aurl,
                    "source_kind": "am",
                    "title": title,
                    "year": sources_service.extract_year(raw_year) or sources_service.extract_year(title),
                    "type": disp_type,
                    "category": cat,
                    "thumbnail_url": _extract_artwork(it) or thumb,
                }
                if is_single_sec:
                    singles.append(entry)
                else:
                    albums.append(entry)

    return {
        "id": url,
        "source_kind": "am",
        "name": name,
        "subscribers": "Apple Music Artist",
        "description": bio,
        "thumbnail_url": thumb,
        "top_songs": top_songs,
        "albums": albums,
        "singles": singles,
    }


def _normalize_apple_url(url_or_id: str) -> str:
    s = url_or_id.strip()
    if s.startswith(("itmss://", "music://")):
        s = "https://" + s.split("://", 1)[1]
    return s


def load_apple_music_url(url_or_id: str, max_tracks: int = 200) -> dict[str, Any]:
    """Load an Apple Music song, album, playlist (including shared pl.u-* links), or artist URL."""
    s = _normalize_apple_url(url_or_id)
    if s.startswith("am_lib:"):
        return load_apple_library_playlist(s[len("am_lib:") :], max_tracks=max_tracks)

    parsed = urllib.parse.urlparse(s)
    qs = urllib.parse.parse_qs(parsed.query)
    storefront, tail_id = _extract_storefront_and_id(s)

    # 1. Single track (?i=<trackId> or /song/<name>/<id>)
    song_id = (qs.get("i") or [""])[0]
    if not song_id and "/song/" in parsed.path and tail_id.isdigit():
        song_id = tail_id
    if song_id and song_id.isdigit():
        with httpx.Client(timeout=12.0) as client:
            r = client.get("https://itunes.apple.com/lookup", params={"id": song_id, "country": storefront})
            r.raise_for_status()
            rows = r.json().get("results") or []
        if rows:
            trk = _itunes_track_to_dict(rows[0])
            return {"title": trk["title"], "id": s, "source_kind": "am", "thumbnail_url": trk["thumbnail_url"], "tracks": [trk], "collections": []}

    # 2. Album (/album/<name>/<id>)
    if "/album/" in parsed.path and tail_id.isdigit():
        with httpx.Client(timeout=12.0) as client:
            r = client.get("https://itunes.apple.com/lookup", params={"id": tail_id, "country": storefront, "entity": "song", "limit": max_tracks})
            r.raise_for_status()
            rows = r.json().get("results") or []
        col = next((x for x in rows if x.get("wrapperType") == "collection"), {})
        alb_name = col.get("collectionName") or "Album"
        thumb = _am_artwork_url(col.get("artworkUrl100"))
        tracks = [
            _itunes_track_to_dict(x, album_override=alb_name, thumb_override=thumb)
            for x in rows
            if x.get("wrapperType") == "track"
        ]
        if tracks:
            return {"title": alb_name, "id": s, "source_kind": "am", "thumbnail_url": thumb, "tracks": tracks, "collections": []}

    # 3. Artist (/artist/<name>/<id>)
    if "/artist/" in parsed.path:
        art = get_apple_music_artist(s, storefront=storefront)
        collections = [
            {
                "id": al["id"],
                "source_kind": "am",
                "title": al["title"],
                "author": art["name"],
                "count": al.get("year") or "",
                "type": al.get("type") or "album",
                "thumbnail_url": al.get("thumbnail_url") or "",
            }
            for al in (art.get("albums") or []) + (art.get("singles") or [])
        ]
        return {
            "title": art["name"],
            "id": s,
            "source_kind": "am",
            "thumbnail_url": art.get("thumbnail_url") or "",
            "tracks": art.get("top_songs") or [],
            "collections": collections,
        }

    # 4. Playlist (public / shared pl.u-* / pl.* / editorial) or SSR fallback
    if "/playlist/" in parsed.path and tail_id.startswith("pl.") and is_apple_authenticated():
        # If private personal playlist or >100 tracks and user has Apple Music headers connected, try amp-api first
        try:
            if tail_id.startswith("pl.u-") or tail_id.startswith("pl.p-"):
                return load_apple_library_playlist(tail_id, max_tracks=max_tracks)
        except Exception:
            pass

    sections = _fetch_apple_ssr(s)
    title = "Apple Music"
    thumb = ""
    tracks: list[dict[str, Any]] = []
    for sec in sections:
        kind = sec.get("itemKind") or ""
        items = sec.get("items") or []
        if kind == "containerDetailHeaderLockup" and items:
            hdr = items[0]
            title = hdr.get("title") or title
            thumb = _extract_artwork(hdr)
        elif kind == "trackLockup":
            for it in items:
                trk = _parse_ssr_track(it, thumb_override=thumb)
                if trk:
                    tracks.append(trk)
                if len(tracks) >= max_tracks:
                    break
    if not tracks:
        if "/playlist/" in parsed.path and is_apple_authenticated() and tail_id:
            return load_apple_library_playlist(tail_id, max_tracks=max_tracks)
        raise ValueError(
            "Could not extract tracks from that Apple Music URL. "
            "If it is a private personal playlist, share it publicly or connect Apple Music headers in Settings."
        )
    return {"title": title, "id": s, "source_kind": "am", "thumbnail_url": thumb, "tracks": tracks, "collections": []}


# ---------------------------------------------------------------------------
# Personal Apple Music Library (`amp-api.music.apple.com`)
# ---------------------------------------------------------------------------

def _parse_apple_headers(raw_input: str) -> dict[str, str]:
    """Parse pasted DevTools request headers or `Copy as cURL` text from `music.apple.com`."""
    raw = raw_input.strip()
    headers: dict[str, str] = {}
    if raw.lower().startswith("curl "):
        for m in re.finditer(r"(?:-H|--header)\s+(['\"])(.*?)\1", raw, flags=re.DOTALL):
            line = m.group(2)
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip()] = v.strip()
    else:
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith(":"):
                continue
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip()] = v.strip()

    norm: dict[str, str] = {}
    for k, v in headers.items():
        lk = k.lower()
        if lk == "authorization":
            norm["Authorization"] = v if v.lower().startswith("bearer ") else f"Bearer {v}"
        elif lk in {"media-user-token", "music-user-token"}:
            norm["Media-User-Token"] = v
        elif lk == "cookie":
            norm["Cookie"] = v
        elif lk == "origin":
            norm["Origin"] = v
        elif lk == "referer":
            norm["Referer"] = v

    if "Authorization" not in norm or "Media-User-Token" not in norm:
        raise ValueError(
            "Headers must include `Authorization: Bearer ...` and `Media-User-Token` (or `Music-User-Token`) "
            "from an `amp-api.music.apple.com` request in DevTools."
        )
    norm.setdefault("Origin", "https://music.apple.com")
    norm.setdefault("Referer", "https://music.apple.com/")
    norm.setdefault("User-Agent", _UA)
    return norm


def is_apple_authenticated() -> bool:
    if not config.APPLE_AUTH_PATH.is_file():
        return False
    try:
        data = json.loads(config.APPLE_AUTH_PATH.read_text(encoding="utf-8"))
        return bool(data.get("Authorization") and data.get("Media-User-Token"))
    except Exception:
        return False


def _load_apple_headers() -> dict[str, str]:
    if not config.APPLE_AUTH_PATH.is_file():
        raise RuntimeError("Apple Music headers not configured in Settings.")
    return json.loads(config.APPLE_AUTH_PATH.read_text(encoding="utf-8"))


def save_apple_auth_headers(headers_raw: str) -> dict[str, Any]:
    """Validate and save Apple Music request headers (`amp-api.music.apple.com`)."""
    config.ensure_dirs()
    parsed = _parse_apple_headers(headers_raw)
    with httpx.Client(headers=parsed, timeout=12.0) as client:
        r = client.get("https://amp-api.music.apple.com/v1/me/library/playlists", params={"limit": 10})
        if r.status_code in (401, 403):
            raise ValueError(f"Apple Music rejected credentials ({r.status_code}). Re-copy headers from a fresh request.")
        r.raise_for_status()
        data = r.json().get("data") or []
    config.APPLE_AUTH_PATH.write_text(json.dumps(parsed, indent=2), encoding="utf-8")
    return {"authenticated": True, "sample_playlists": len(data)}


def clear_apple_auth() -> None:
    if config.APPLE_AUTH_PATH.is_file():
        config.APPLE_AUTH_PATH.unlink()


def _amp_api_track_to_dict(item: dict[str, Any]) -> dict[str, Any]:
    attr = item.get("attributes") or {}
    art = attr.get("artwork") or {}
    thumb = _am_artwork_url(art.get("url"))
    dur = float(attr.get("durationInMillis") or 0) / 1000.0
    play_params = attr.get("playParams") or {}
    catalog_id = str(play_params.get("catalogId") or item.get("id") or "")
    surl = attr.get("url") or (f"https://music.apple.com/us/song/{catalog_id}" if catalog_id.isdigit() else "")
    return normalize_am_track(
        title=attr.get("name") or "Unknown Track",
        artist=attr.get("artistName") or "Unknown Artist",
        album=attr.get("albumName") or "",
        duration_sec=dur,
        thumbnail_url=thumb,
        source_url=surl,
        adam_id=catalog_id,
    )


def get_apple_library() -> dict[str, Any]:
    """Fetch user's personal Apple Music cloud playlists & library songs."""
    if not is_apple_authenticated():
        return {"authenticated": False, "playlists": [], "liked": []}
    hdrs = _load_apple_headers()
    playlists: list[dict[str, Any]] = []
    songs: list[dict[str, Any]] = []
    with httpx.Client(headers=hdrs, timeout=15.0) as client:
        next_url: str | None = "https://amp-api.music.apple.com/v1/me/library/playlists?limit=100"
        while next_url and len(playlists) < 250:
            r = client.get(next_url)
            r.raise_for_status()
            body = r.json()
            for pl in body.get("data") or []:
                attr = pl.get("attributes") or {}
                pid = pl.get("id") or ""
                if not pid:
                    continue
                playlists.append(
                    {
                        "id": f"am_lib:{pid}",
                        "source_kind": "am",
                        "title": attr.get("name") or "Playlist",
                        "author": "Apple Music Cloud",
                        "count": attr.get("trackCount") or "",
                        "thumbnail_url": _am_artwork_url((attr.get("artwork") or {}).get("url")),
                    }
                )
            nxt = body.get("next")
            next_url = f"https://amp-api.music.apple.com{nxt}" if nxt and nxt.startswith("/") else nxt

        r_songs = client.get("https://amp-api.music.apple.com/v1/me/library/songs", params={"limit": 100})
        if r_songs.status_code == 200:
            for it in r_songs.json().get("data") or []:
                songs.append(_amp_api_track_to_dict(it))

    return {"authenticated": True, "playlists": playlists, "liked": songs}


def load_apple_library_playlist(playlist_id: str, max_tracks: int = 300) -> dict[str, Any]:
    """Load tracks from a personal Apple Music cloud playlist via `amp-api`."""
    hdrs = _load_apple_headers()
    pid = playlist_id.strip()
    if pid.startswith("am_lib:"):
        pid = pid[len("am_lib:") :]

    with httpx.Client(headers=hdrs, timeout=15.0) as client:
        r = client.get(f"https://amp-api.music.apple.com/v1/me/library/playlists/{pid}", params={"include": "tracks"})
        if r.status_code == 404 and pid.startswith("pl."):
            r = client.get(f"https://amp-api.music.apple.com/v1/catalog/us/playlists/{pid}", params={"include": "tracks"})
        r.raise_for_status()
        body = r.json()
        pl_obj = (body.get("data") or [{}])[0]
        attr = pl_obj.get("attributes") or {}
        title = attr.get("name") or "Apple Music Playlist"
        thumb = _am_artwork_url((attr.get("artwork") or {}).get("url"))

        tracks_rel = (pl_obj.get("relationships") or {}).get("tracks") or {}
        raw_tracks = list(tracks_rel.get("data") or [])
        nxt = tracks_rel.get("next")
        while nxt and len(raw_tracks) < max_tracks:
            nxt_url = f"https://amp-api.music.apple.com{nxt}" if nxt.startswith("/") else nxt
            rp = client.get(nxt_url)
            if rp.status_code != 200:
                break
            pb = rp.json()
            raw_tracks.extend(pb.get("data") or [])
            nxt = pb.get("next")

    tracks = [_amp_api_track_to_dict(it) for it in raw_tracks[:max_tracks]]
    return {
        "title": title,
        "id": f"am_lib:{pid}",
        "source_kind": "am",
        "thumbnail_url": thumb,
        "tracks": tracks,
        "collections": [],
    }


# ---------------------------------------------------------------------------
# Apple Music / iTunes Exported Library Importer (.xml, .txt, .m3u/.m3u8)
# ---------------------------------------------------------------------------

def _decode_text_auto(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "latin-1"):
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def import_apple_export(filename: str, raw_bytes: bytes, save_to_mixed: bool = True) -> dict[str, Any]:
    """Parse Apple Music / iTunes `.xml`, `.txt`, or `.m3u/.m3u8` exports into tracks & Mixed Playlists."""
    ext = Path(filename or "playlist.xml").suffix.lower()
    stem = Path(filename or "Apple Music Import").stem
    imported_playlists: list[dict[str, Any]] = []

    if ext in {".xml", ".plist"}:
        plist = plistlib.loads(raw_bytes)
        tracks_map: dict[str, dict[str, Any]] = plist.get("Tracks") or {}
        raw_playlists = plist.get("Playlists") or []
        skip_names = {"library", "music", "downloaded", "movies", "tv shows", "podcasts", "audiobooks"}

        def _convert_plist_track(td: dict[str, Any]) -> dict[str, Any] | None:
            name = str(td.get("Name") or "").strip()
            if not name:
                return None
            artist = str(td.get("Artist") or td.get("Album Artist") or "Unknown Artist").strip()
            album = str(td.get("Album") or "").strip()
            dur = float(td.get("Total Time") or 0) / 1000.0
            pid = str(td.get("Persistent ID") or td.get("Track ID") or "")
            return normalize_am_track(
                title=name,
                artist=artist,
                album=album,
                duration_sec=dur,
                adam_id=pid,
            )

        for pl in raw_playlists:
            pname = str(pl.get("Name") or "").strip()
            if not pname or pl.get("Master") or pl.get("Distinguished Kind") is not None:
                continue
            if pname.lower() in skip_names and len(raw_playlists) > 1:
                continue
            items = pl.get("Playlist Items") or []
            trks: list[dict[str, Any]] = []
            for entry in items:
                tid = str(entry.get("Track ID") or "")
                td = tracks_map.get(tid)
                if not td:
                    continue
                nt = _convert_plist_track(td)
                if nt:
                    trks.append(nt)
            if trks:
                imported_playlists.append({"name": pname, "tracks": trks})

        # If only root Library was present without named sub-playlists, import all music tracks as one playlist
        if not imported_playlists and tracks_map:
            all_trks = [
                nt
                for td in tracks_map.values()
                if (nt := _convert_plist_track(td)) is not None
            ]
            if all_trks:
                imported_playlists.append({"name": stem or "Apple Music Library", "tracks": all_trks})

    elif ext == ".txt":
        text = _decode_text_auto(raw_bytes)
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines:
            raise ValueError("Empty Apple Music .txt export.")
        headers = [h.strip().lower() for h in lines[0].split("\t")]
        idx_name = headers.index("name") if "name" in headers else 0
        idx_artist = headers.index("artist") if "artist" in headers else (1 if len(headers) > 1 else -1)
        idx_album = headers.index("album") if "album" in headers else -1
        idx_time = headers.index("time") if "time" in headers else -1
        start_row = 1 if ("name" in headers or "artist" in headers) else 0
        trks = []
        for ln in lines[start_row:]:
            cols = ln.split("\t")
            title = cols[idx_name].strip() if 0 <= idx_name < len(cols) else ""
            if not title:
                continue
            artist = cols[idx_artist].strip() if 0 <= idx_artist < len(cols) else ""
            album = cols[idx_album].strip() if 0 <= idx_album < len(cols) else ""
            dur = 0.0
            if 0 <= idx_time < len(cols) and cols[idx_time].strip().isdigit():
                dur = float(cols[idx_time].strip())
            trks.append(normalize_am_track(title=title, artist=artist, album=album, duration_sec=dur))
        if trks:
            imported_playlists.append({"name": stem or "Apple Music Export", "tracks": trks})

    elif ext in {".m3u", ".m3u8"}:
        text = _decode_text_auto(raw_bytes)
        trks = []
        pending_title = ""
        pending_dur = 0.0
        for ln in text.splitlines():
            s = ln.strip()
            if not s:
                continue
            if s.startswith("#EXTINF:"):
                meta = s[8:]
                dur_s, _, rest = meta.partition(",")
                try:
                    pending_dur = max(0.0, float(dur_s.strip()))
                except Exception:
                    pending_dur = 0.0
                pending_title = rest.strip()
            elif not s.startswith("#"):
                raw_label = pending_title or Path(s).stem
                if " - " in raw_label:
                    artist, title = raw_label.split(" - ", 1)
                else:
                    artist, title = "", raw_label
                trks.append(normalize_am_track(title=title.strip(), artist=artist.strip(), duration_sec=pending_dur))
                pending_title = ""
                pending_dur = 0.0
        if trks:
            imported_playlists.append({"name": stem or "Imported Playlist", "tracks": trks})
    else:
        raise ValueError(f"Unsupported Apple Music export format {ext!r}. Use .xml, .txt, .m3u, or .m3u8.")

    if not imported_playlists:
        raise ValueError("No playlists or tracks found in the uploaded file.")

    saved_ids: list[str] = []
    if save_to_mixed:
        for pl in imported_playlists:
            created = db.create_saved_playlist(
                pl["name"],
                pl["tracks"],
                description="Imported from Apple Music export",
            )
            if created and created.get("id"):
                saved_ids.append(created["id"])

    return {
        "imported_count": len(imported_playlists),
        "total_tracks": sum(len(pl["tracks"]) for pl in imported_playlists),
        "saved_ids": saved_ids,
        "playlists": [
            {
                "id": saved_ids[i] if i < len(saved_ids) else f"import:{i}",
                "name": pl["name"],
                "track_count": len(pl["tracks"]),
                "tracks": pl["tracks"],
            }
            for i, pl in enumerate(imported_playlists)
        ],
    }


def get_apple_track_and_artist_info(source_url: str = "", artist: str = "", title: str = "") -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch Apple Music artist bio/photo and track cover/album/year for Studio Info tab."""
    art_out: dict[str, Any] = {}
    trk_out: dict[str, Any] = {}
    try:
        if source_url and "music.apple.com" in source_url:
            parsed = urllib.parse.urlparse(source_url)
            qs = urllib.parse.parse_qs(parsed.query)
            sf, tail_id = _extract_storefront_and_id(source_url)
            song_id = (qs.get("i") or [""])[0] or (tail_id if "/song/" in parsed.path else "")
            if song_id and song_id.isdigit():
                with httpx.Client(timeout=10.0) as client:
                    r = client.get("https://itunes.apple.com/lookup", params={"id": song_id, "country": sf})
                    rows = r.json().get("results") or []
                if rows:
                    row = rows[0]
                    trk_out["album"] = row.get("collectionName") or ""
                    trk_out["cover_url"] = _am_artwork_url(row.get("artworkUrl100"))
                    trk_out["release_year"] = str(row.get("releaseDate") or "")[:4]
                    if row.get("artistViewUrl"):
                        art = get_apple_music_artist(row["artistViewUrl"], storefront=sf)
                        art_out = {
                            "name": art.get("name") or "",
                            "bio": art.get("description") or "",
                            "photo_url": art.get("thumbnail_url") or "",
                            "subtitle": art.get("subscribers") or "Apple Music Artist",
                        }
        if not art_out.get("bio") and artist and artist != "Unknown Artist":
            hits = search_apple_music(artist, filter_type="artists", limit=1)
            if hits:
                art = get_apple_music_artist(hits[0]["id"])
                art_out = {
                    "name": art.get("name") or artist,
                    "bio": art.get("description") or "",
                    "photo_url": art.get("thumbnail_url") or "",
                    "subtitle": art.get("subscribers") or "Apple Music Artist",
                }
    except Exception:
        pass
    return art_out, trk_out
