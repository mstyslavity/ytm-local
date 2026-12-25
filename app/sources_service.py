"""Multi-source adapters for Spotify (spotifyscraper), SoundCloud, Bandcamp, YouTube, and YTM Artists."""

from __future__ import annotations

import hashlib
import html as html_mod
import json
import re
import urllib.parse
from pathlib import Path
from typing import Any

import httpx
import yt_dlp
from spotify_scraper import SpotifyClient

from . import db

_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def extract_year(raw: Any) -> str:
    m = re.search(r"\b(19\d{2}|20\d{2})\b", str(raw or ""))
    return m.group(1) if m else ""


def _backfill_release_years(artist_name: str, releases: list[dict[str, Any]]) -> None:
    """Fill missing release years in one fast iTunes batch lookup when primary source omits dates."""
    if not artist_name or not any(not r.get("year") for r in releases):
        return
    try:
        with httpx.Client(timeout=6.0) as client:
            r = client.get(
                "https://itunes.apple.com/search",
                params={"term": artist_name, "media": "music", "entity": "album", "limit": 60},
            )
            if r.status_code != 200:
                return
            rows = r.json().get("results") or []
    except Exception:
        return

    year_by_norm: dict[str, str] = {}
    for row in rows:
        col = str(row.get("collectionName") or "").strip().lower()
        yr = extract_year(row.get("releaseDate"))
        if col and yr:
            norm = re.sub(r"[^a-z0-9]+", "", col)
            if norm and norm not in year_by_norm:
                year_by_norm[norm] = yr
    for rel in releases:
        if rel.get("year"):
            continue
        t_norm = re.sub(r"[^a-z0-9]+", "", str(rel.get("title") or "").lower())
        if t_norm in year_by_norm:
            rel["year"] = year_by_norm[t_norm]
        else:
            for k, yr in year_by_norm.items():
                if len(t_norm) >= 4 and (t_norm in k or k in t_norm):
                    rel["year"] = yr
                    break


def classify_release(title: str, default_type: str = "Album") -> tuple[str, str]:
    """Return (display_type, category_bucket) across Albums, Singles & EPs, Compilations, Appears On, Live."""
    t = (title or "").strip()
    low = t.lower()
    dt = (default_type or "Album").strip()
    dt_low = dt.lower()

    if dt_low in {"appears on", "appears_on"} or re.search(
        r"\b(various\s+artists|tribute\s+to|showcase\s+vol|v/a)\b", low
    ):
        return (dt if dt_low == "appears on" else "Appears On"), "Appears On"
    if dt_low == "live" or re.search(
        r"\b(live(?:\s+(?:at|in|from|on|@|\d{4}|album|recordings|session))?|in concert|unplugged|bbc\s+sessions?)\b",
        low,
    ):
        return "Live", "Live"
    if dt_low in {"compilation", "compilations"} or re.search(
        r"\b(best\s+of|greatest\s+hits|b[- ]?sides|rarities|anthology|complete\s+recordings|discography|early\s+years|remaster(?:ed)?\s+(?:edition|collection)|compilation)\b",
        low,
    ):
        return "Compilation", "Compilations"
    if dt_low in {"single", "ep", "singles & eps", "single/ep"} or re.search(r"\b(ep|single)\b", low):
        return ("EP" if re.search(r"\bep\b", low) else (dt if dt_low in {"single", "ep"} else "Single")), "Singles & EPs"
    return (dt if dt_low not in {"albums", "album"} else "Album"), "Albums"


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
    """Fetch Spotify artist profile, top tracks, and categorized discography."""
    url = artist_id_or_url if "://" in artist_id_or_url else f"https://open.spotify.com/artist/{artist_id_or_url}"
    client = SpotifyClient()
    try:
        art = client.get_artist(url)
        thumb = _pick_image(getattr(art, "images", None))
        top_tracks = [normalize_sp_track(t, thumb_override=thumb) for t in (art.top_tracks or ())]
        seen_ids: set[str] = set()
        albums: list[dict[str, Any]] = []
        singles: list[dict[str, Any]] = []

        def _add_release(obj: Any, base_type: str, target_list: list[dict[str, Any]]) -> None:
            aid = getattr(obj, "id", "") or ""
            aurl = getattr(obj, "url", None) or (f"https://open.spotify.com/album/{aid}" if aid else "")
            if not aurl or aurl in seen_ids:
                return
            seen_ids.add(aurl)
            title = getattr(obj, "name", "Release") or "Release"
            yr = extract_year(getattr(obj, "release_date", ""))
            disp_type, cat = classify_release(title, default_type=base_type)
            target_list.append(
                {
                    "id": aurl,
                    "source_kind": "sp",
                    "title": title,
                    "year": yr,
                    "type": disp_type,
                    "category": cat,
                    "thumbnail_url": _pick_image(getattr(obj, "images", None)) or thumb,
                }
            )

        for al in art.albums or ():
            _add_release(al, "Album", albums)
        for sg in art.singles or ():
            _add_release(sg, "Single", singles)
        try:
            for d_rel in client.get_discography(url) or ():
                _add_release(d_rel, getattr(d_rel, "album_type", None) or "Album", albums)
        except Exception:
            pass

        art_name = getattr(art, "name", "Artist")
        _backfill_release_years(art_name, albums + singles)

        listeners = getattr(art, "monthly_listeners", None)
        sub_str = f"{listeners:,} monthly listeners" if isinstance(listeners, int) and listeners > 0 else "Spotify Artist"
        return {
            "id": url,
            "source_kind": "sp",
            "name": art_name,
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
        "description": info.get("description") or "",
        "tags": list(info.get("tags") or []),
        "tracks": tracks,
        "collections": collections,
    }


def _parse_bandcamp_tralbum(page_html: str) -> dict[str, Any]:
    m = re.search(r'data-tralbum="([^"]+)"', page_html)
    if not m:
        return {}
    try:
        return json.loads(html_mod.unescape(m.group(1)))
    except Exception:
        return {}


def get_bandcamp_page_meta(url: str) -> dict[str, Any]:
    """Extract Bandcamp tags, year, description, artist/label profile URL, and lyrics if present."""
    out: dict[str, Any] = {
        "tags": [],
        "year": "",
        "description": "",
        "artist_url": "",
        "lyrics": "",
    }
    try:
        with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=10.0, follow_redirects=True) as client:
            r = client.get(url)
            if r.status_code != 200:
                return out
            raw_html = r.text
    except Exception:
        return out

    tags = [
        html_mod.unescape(re.sub(r"<[^>]+>", "", t)).strip()
        for t in re.findall(r'<a[^>]+class="tag"[^>]*>(.*?)</a>', raw_html, re.S)
    ]
    out["tags"] = list(dict.fromkeys([t for t in tags if t]))

    tr = _parse_bandcamp_tralbum(raw_html)
    cur = tr.get("current") or {}
    out["year"] = extract_year(cur.get("release_date") or cur.get("publish_date") or tr.get("album_release_date"))
    if cur.get("about"):
        out["description"] = html_mod.unescape(str(cur["about"])).strip()
    if tr.get("url"):
        p = urllib.parse.urlparse(str(tr["url"]))
        out["artist_url"] = f"{p.scheme}://{p.netloc}" if p.netloc else ""
    elif tr.get("current") and url:
        p = urllib.parse.urlparse(url)
        out["artist_url"] = f"{p.scheme}://{p.netloc}"

    # Extract lyrics from tralbum or lyricsText HTML element
    lyr_chunks: list[str] = []
    if tr.get("current") and isinstance(tr["current"].get("lyrics"), str):
        lyr_chunks.append(tr["current"]["lyrics"].strip())
    for ti in tr.get("trackinfo") or []:
        if isinstance(ti, dict) and isinstance(ti.get("lyrics"), str) and ti["lyrics"].strip():
            lyr_chunks.append(ti["lyrics"].strip())
    if not lyr_chunks:
        for blk in re.findall(r'<div[^>]+class="[^"]*lyricsText[^"]*"[^>]*>(.*?)</div>', raw_html, re.S):
            cleaned = re.sub(r"<br\s*/?>", "\n", blk, flags=re.IGNORECASE)
            cleaned = html_mod.unescape(re.sub(r"<[^>]+>", "", cleaned)).strip()
            if cleaned:
                lyr_chunks.append(cleaned)
    out["lyrics"] = "\n\n".join(dict.fromkeys([c for c in lyr_chunks if c]))
    return out


def get_bandcamp_lyrics(source_url: str, title: str = "") -> str:
    """Fetch lyrics directly from a Bandcamp track page or resolve track link from an album page."""
    if not source_url or "bandcamp.com" not in source_url.lower():
        return ""
    meta = get_bandcamp_page_meta(source_url)
    if meta.get("lyrics") and ("/track/" in source_url.lower() or not title):
        return meta["lyrics"]

    # If URL is an album page, locate matching track title_link inside data-tralbum
    try:
        with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=10.0, follow_redirects=True) as client:
            r = client.get(source_url)
            if r.status_code != 200:
                return meta.get("lyrics") or ""
            tr = _parse_bandcamp_tralbum(r.text)
            p = urllib.parse.urlparse(source_url)
            base = f"{p.scheme}://{p.netloc}"
            t_low = (title or "").strip().lower()
            for ti in tr.get("trackinfo") or []:
                if not isinstance(ti, dict):
                    continue
                ti_title = str(ti.get("title") or "").strip().lower()
                if t_low and (t_low in ti_title or ti_title in t_low):
                    if isinstance(ti.get("lyrics"), str) and ti["lyrics"].strip():
                        return ti["lyrics"].strip()
                    tlink = ti.get("title_link")
                    if tlink:
                        trk_url = tlink if "://" in tlink else base + str(tlink)
                        sub_meta = get_bandcamp_page_meta(trk_url)
                        if sub_meta.get("lyrics"):
                            return sub_meta["lyrics"]
    except Exception:
        pass
    return meta.get("lyrics") or ""


def search_bandcamp(query: str, filter_type: str = "songs", limit: int = 20) -> list[dict[str, Any]]:
    """Search Bandcamp bands/labels, albums, and tracks via public autocomplete API + DDG fallback."""
    q = query.strip()
    if not q:
        return []
    want_type = {"songs": "t", "videos": "t", "albums": "a", "playlists": "a", "artists": "b"}.get(filter_type, "")
    raw_items: list[dict[str, Any]] = []
    try:
        with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=10.0) as client:
            r = client.post(
                "https://bandcamp.com/api/bcsearch_public_api/1/autocomplete_elastic",
                json={"search_text": q, "search_filter": want_type, "full_page": False, "fan_id": None},
            )
            if r.status_code == 200:
                raw_items = (r.json().get("auto") or {}).get("results") or []
    except Exception:
        raw_items = []

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for it in raw_items:
        itype = it.get("type")
        if want_type and itype != want_type:
            continue
        root = it.get("item_url_root") or ""
        path = it.get("item_url_path") or ""
        url = path if "://" in str(path) else (f"{root.rstrip('/')}{path}" if path else root)
        if not url or url in seen:
            continue
        seen.add(url)
        img = it.get("img") or ""
        if not img and it.get("art_id"):
            img = f"https://f4.bcbits.com/img/a{int(it['art_id']):010d}_16.jpg"
        tags = it.get("tag_names") or []
        if itype == "b":
            music_url = root.rstrip("/") + "/music"
            is_label = bool(it.get("is_label"))
            loc = it.get("location") or ""
            sub_parts = ["Bandcamp Label" if is_label else "Bandcamp Artist"]
            if loc:
                sub_parts.append(loc)
            if it.get("genre_name"):
                sub_parts.append(it["genre_name"])
            out.append(
                {
                    "id": music_url,
                    "source_kind": "bc",
                    "name": it.get("name") or "Bandcamp Profile",
                    "subtitle": " • ".join(sub_parts),
                    "thumbnail_url": img,
                    "type": "label" if is_label else "artist",
                    "tags": tags,
                }
            )
        elif itype == "a":
            title = it.get("name") or "Album"
            _, cat = classify_release(title, "Album")
            out.append(
                {
                    "id": url,
                    "source_kind": "bc",
                    "title": title,
                    "author": it.get("band_name") or "Bandcamp",
                    "count": "",
                    "type": "Album",
                    "category": cat,
                    "thumbnail_url": img,
                }
            )
        elif itype == "t":
            title = it.get("name") or "Track"
            artist = it.get("band_name") or "Bandcamp Artist"
            out.append(
                _enrich_local(
                    {
                        "id": _track_id_for_url("bc", url),
                        "source_kind": "bc",
                        "video_id": "",
                        "source_url": url,
                        "match_query": f"{artist} - {title}",
                        "title": title,
                        "artist": artist,
                        "album": it.get("album_name") or "",
                        "duration_sec": 0.0,
                        "thumbnail_url": img,
                        "source": "bandcamp",
                    }
                )
            )
        if len(out) >= limit:
            break

    if out:
        return out[:limit]

    # DuckDuckGo fallback (`[query] site:bandcamp.com`)
    try:
        from ddgs import DDGS
        suffix = "/album/" if filter_type in {"albums", "playlists"} else ("/track/" if filter_type == "songs" else "")
        hits = list(DDGS().text(f"{q} site:bandcamp.com", max_results=min(15, limit * 2)))
        for h in hits:
            href = str(h.get("href") or "").strip()
            if "bandcamp.com" not in href or (suffix and suffix not in href and filter_type in {"albums", "songs"}):
                continue
            if href in seen:
                continue
            seen.add(href)
            raw_title = str(h.get("title") or href)
            if filter_type == "artists":
                p = urllib.parse.urlparse(href)
                murl = f"{p.scheme}://{p.netloc}/music"
                out.append(
                    {
                        "id": murl,
                        "source_kind": "bc",
                        "name": raw_title.split("|")[-1].strip() or p.netloc.split(".")[0],
                        "subtitle": "Bandcamp Profile (DDG)",
                        "thumbnail_url": "",
                        "type": "artist",
                    }
                )
            elif filter_type in {"albums", "playlists"}:
                parts = [x.strip() for x in raw_title.split("|")]
                out.append(
                    {
                        "id": href,
                        "source_kind": "bc",
                        "title": parts[0] or raw_title,
                        "author": parts[1] if len(parts) > 1 else "Bandcamp",
                        "count": "",
                        "type": "Album",
                        "category": "Albums",
                        "thumbnail_url": "",
                    }
                )
            else:
                parts = [x.strip() for x in raw_title.split("|")]
                title = parts[0] or raw_title
                artist = parts[1] if len(parts) > 1 else "Bandcamp Artist"
                out.append(
                    _enrich_local(
                        {
                            "id": _track_id_for_url("bc", href),
                            "source_kind": "bc",
                            "video_id": "",
                            "source_url": href,
                            "match_query": f"{artist} - {title}",
                            "title": title,
                            "artist": artist,
                            "album": "",
                            "duration_sec": 0.0,
                            "thumbnail_url": "",
                            "source": "bandcamp",
                        }
                    )
                )
            if len(out) >= limit:
                break
    except Exception:
        pass
    return out[:limit]


def get_bandcamp_artist(artist_url_or_handle: str) -> dict[str, Any]:
    """Load a Bandcamp artist or label profile with releases, bio, tags, and years."""
    raw = artist_url_or_handle.strip()
    if "://" not in raw:
        url = f"https://{raw}.bandcamp.com/music"
    else:
        p = urllib.parse.urlparse(raw)
        url = f"{p.scheme}://{p.netloc}/music" if p.netloc and p.path in {"", "/"} else raw

    loaded = load_ytdlp_url(url, "bc")
    thumb = loaded.get("thumbnail_url") or ""
    bio = ""
    tags: list[str] = []
    loc = ""
    html_releases: list[dict[str, Any]] = []

    try:
        with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=12.0, follow_redirects=True) as client:
            r = client.get(url)
            if r.status_code == 200:
                raw_html = r.text
                m_desc = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', raw_html)
                if m_desc:
                    bio = html_mod.unescape(m_desc.group(1)).strip()
                m_loc = re.search(r'<span[^>]+class="location[^"]*"[^>]*>(.*?)</span>', raw_html, re.S)
                if m_loc:
                    loc = html_mod.unescape(re.sub(r"<[^>]+>", "", m_loc.group(1))).strip()
                m_bio = re.search(r'<p[^>]+class="signed-out-artists-bio-text[^"]*"[^>]*>(.*?)</p>', raw_html, re.S)
                if m_bio:
                    bio = html_mod.unescape(re.sub(r"<[^>]+>", "", m_bio.group(1))).strip()
                m_pic = re.search(r'<img[^>]+class="band-photo"[^>]+src="([^"]+)"', raw_html)
                if m_pic:
                    thumb = m_pic.group(1)
                tags = list(
                    dict.fromkeys(
                        html_mod.unescape(re.sub(r"<[^>]+>", "", t)).strip()
                        for t in re.findall(r'<a[^>]+class="tag"[^>]*>(.*?)</a>', raw_html, re.S)
                        if t.strip()
                    )
                )
                p = urllib.parse.urlparse(str(r.url))
                base = f"{p.scheme}://{p.netloc}"
                for li in re.findall(r'<li[^>]+class="[^"]*music-grid-item[^"]*"[^>]*>(.*?)</li>', raw_html, re.S):
                    hm = re.search(r'<a[^>]+href="([^"]+)"', li)
                    if not hm:
                        continue
                    rel_url = urllib.parse.urljoin(base, hm.group(1))
                    tm = re.search(r'<p[^>]+class="title"[^>]*>(.*?)</p>', li, re.S)
                    title_raw = html_mod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tm.group(1)))).strip() if tm else rel_url
                    im = re.search(r'data-original="([^"]+)"|<img[^>]+src="([^"]+)"', li)
                    img_u = (im.group(1) or im.group(2)) if im else ""
                    if img_u and img_u.startswith("/"):
                        img_u = base + img_u
                    disp_type, cat = classify_release(title_raw, "Single" if "/track/" in rel_url else "Album")
                    html_releases.append(
                        {
                            "id": rel_url,
                            "source_kind": "bc",
                            "title": title_raw,
                            "year": extract_year(title_raw),
                            "type": disp_type,
                            "category": cat,
                            "thumbnail_url": img_u or thumb,
                        }
                    )
    except Exception:
        pass

    albums = html_releases or [
        {
            **c,
            "year": extract_year(c.get("title")),
            "type": classify_release(c.get("title", ""), "Album")[0],
            "category": classify_release(c.get("title", ""), "Album")[1],
        }
        for c in (loaded.get("collections") or [])
    ]
    singles: list[dict[str, Any]] = []
    # Keep track releases under singles if grid empty
    top_songs = loaded.get("tracks") or []
    name = loaded.get("title") or url
    _backfill_release_years(name, albums)
    return {
        "id": url,
        "source_kind": "bc",
        "name": name,
        "subscribers": f"Bandcamp Profile{f' • {loc}' if loc else ''}",
        "description": bio,
        "thumbnail_url": thumb,
        "tags": tags,
        "top_songs": top_songs[:30],
        "albums": albums,
        "singles": singles,
    }


def get_soundcloud_artist(profile_url: str) -> dict[str, Any]:
    """Load a SoundCloud user, label, or podcast profile with tracks, sets, and tags."""
    url = profile_url.strip().rstrip("/")
    tracks_url = url if url.endswith(("/tracks", "/sets")) else f"{url}/tracks"
    sets_url = f"{url}/sets" if not url.endswith("/sets") else url
    top_songs: list[dict[str, Any]] = []
    albums: list[dict[str, Any]] = []
    name = url.rsplit("/", 1)[-1] or "SoundCloud Profile"
    thumb = ""
    bio = ""
    tags: list[str] = []

    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": 30}) as ydl:
            info = ydl.extract_info(tracks_url, download=False)
        name = info.get("uploader") or info.get("title") or name
        thumb = info.get("thumbnail") or ""
        bio = info.get("description") or ""
        for e in info.get("entries") or []:
            nt = _normalize_ytdlp_entry(e, "sc")
            if nt:
                top_songs.append(nt)
            for tg in e.get("tags") or []:
                if tg and tg not in tags:
                    tags.append(tg)
    except Exception:
        pass

    try:
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "extract_flat": True, "playlistend": 25}) as ydl:
            s_info = ydl.extract_info(sets_url, download=False)
        for e in s_info.get("entries") or []:
            surl = e.get("webpage_url") or e.get("url") or ""
            if not surl:
                continue
            title = e.get("title") or "Release"
            disp_type, cat = classify_release(title, "Playlist")
            albums.append(
                {
                    "id": surl,
                    "source_kind": "sc",
                    "title": title,
                    "year": extract_year(e.get("upload_date") or e.get("release_date") or title),
                    "type": disp_type,
                    "category": cat,
                    "thumbnail_url": e.get("thumbnail") or thumb,
                }
            )
    except Exception:
        pass

    return {
        "id": url,
        "source_kind": "sc",
        "name": name,
        "subscribers": "SoundCloud Profile",
        "description": bio,
        "thumbnail_url": thumb,
        "tags": tags,
        "top_songs": top_songs,
        "albums": albums,
        "singles": [],
    }
