"""Artist/Track info fetcher, local dataset caption exporter, and lossless audio cutter."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import yt_dlp
from spotify_scraper import SpotifyClient

from . import apple_music_service, config, db, media_tags, sources_service, ytm_service

_INFO_CACHE: dict[str, dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()
_JSONL_LOCK = threading.Lock()

_MUSIC_BIO_RE = re.compile(
    r"\b(band|musician|singer|songwriter|composer|producer|rapper|dj|duo|trio|"
    r"quartet|group|album|albums|discography|recorded|industrial|metal|punk|"
    r"electronic|rock|pop|hip hop|jazz|synth|ambient|experimental|gothic|neofolk)\b",
    re.I,
)


def _clean_text(text: str | None) -> str:
    return (text or "").strip()


def _fetch_wikipedia_artist_fallback(artist: str) -> tuple[str, str]:
    """Fetch verified musician/band summary + photo from Wikipedia REST API."""
    clean = (artist or "").strip()
    if not clean or clean.lower() == "unknown artist":
        return "", ""
    # Strip trailing "- Topic" on YouTube auto channels
    clean_base = re.sub(r"\s*-\s*Topic$", "", clean, flags=re.I).strip()
    candidates = [
        f"{clean_base} (band)",
        f"{clean_base} (musician)",
        f"{clean_base} (group)",
        f"{clean_base} (duo)",
        f"{clean_base} (composer)",
        f"{clean_base} (rapper)",
        f"{clean_base} (singer)",
        clean_base,
    ]
    seen: set[str] = set()
    try:
        with httpx.Client(timeout=7.0, follow_redirects=True, headers={"User-Agent": "YTM-Local/1.0"}) as client:
            for title in candidates:
                if title in seen:
                    continue
                seen.add(title)
                try:
                    r = client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(title.replace(' ', '_'))}")
                    if r.status_code != 200:
                        continue
                    data = r.json()
                    if data.get("type") == "disambiguation":
                        continue
                    extract = _clean_text(data.get("extract"))
                    if extract and _MUSIC_BIO_RE.search(extract):
                        thumb = str((data.get("thumbnail") or {}).get("source") or "")
                        return extract, thumb
                except Exception:
                    continue

            # Search fallback for artists whose article title differs slightly
            rs = client.get(
                "https://en.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": f"{clean_base} band musician", "format": "json", "srlimit": 4},
            )
            if rs.status_code == 200:
                for item in (rs.json().get("query") or {}).get("search") or []:
                    t = str(item.get("title") or "")
                    if clean_base.lower() not in t.lower():
                        continue
                    try:
                        r = client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{quote(t.replace(' ', '_'))}")
                        if r.status_code != 200:
                            continue
                        data = r.json()
                        extract = _clean_text(data.get("extract"))
                        if extract and _MUSIC_BIO_RE.search(extract):
                            thumb = str((data.get("thumbnail") or {}).get("source") or "")
                            return extract, thumb
                    except Exception:
                        continue
    except Exception:
        pass
    return "", ""


def _enrich_artist_bio_fallback(artist: str, artist_info: dict[str, Any]) -> None:
    """Populate missing artist bio/photo across Spotify -> Wikipedia -> Apple Music."""
    clean = re.sub(r"\s*-\s*Topic$", "", (artist or "").strip(), flags=re.I).strip()
    if not clean or clean.lower() == "unknown artist":
        return

    # 1. Wikipedia (instant & comprehensive for established bands like Coil, Tragedy, etc.)
    if not artist_info.get("bio"):
        w_bio, w_photo = _fetch_wikipedia_artist_fallback(clean)
        if w_bio:
            artist_info["bio"] = w_bio
            if not artist_info.get("photo_url") and w_photo:
                artist_info["photo_url"] = w_photo
            sub = artist_info.get("subtitle") or ""
            artist_info["subtitle"] = f"{sub} • Wikipedia".strip(" •") if sub else "Wikipedia"

    # 2. Spotify Artist biography fallback (great for indie/darkwave/electronic acts not on Wikipedia)
    if not artist_info.get("bio") or not artist_info.get("photo_url"):
        sc_client = None
        try:
            sc_client = SpotifyClient()
            sr = sc_client.search(clean, types=("artist",), limit=4)
            best = None
            for cand in sr.artists or []:
                cname = (getattr(cand, "name", "") or "").strip().lower()
                if cname == clean.lower():
                    best = cand
                    break
            if best is None and sr.artists:
                best = sr.artists[0]
            if best is not None:
                a_url = getattr(best, "url", None) or (f"https://open.spotify.com/artist/{best.id}" if getattr(best, "id", "") else "")
                if a_url:
                    s_art = sc_client.get_artist(a_url)
                    s_bio = _clean_text(getattr(s_art, "biography", ""))
                    if s_bio and not artist_info.get("bio"):
                        artist_info["bio"] = s_bio
                        sub = artist_info.get("subtitle") or ""
                        artist_info["subtitle"] = f"{sub} • Spotify".strip(" •") if sub else "Spotify"
                    if not artist_info.get("photo_url"):
                        imgs = getattr(s_art, "images", None)
                        if imgs:
                            artist_info["photo_url"] = max(imgs, key=lambda x: int(getattr(x, "width", 0) or 0)).url
        except Exception:
            pass
        finally:
            if sc_client is not None:
                try:
                    sc_client.close()
                except Exception:
                    pass

    # 3. Apple Music artist notes fallback
    if not artist_info.get("bio") or not artist_info.get("photo_url"):
        try:
            art_am, _ = apple_music_service.get_apple_track_and_artist_info(artist=clean)
            if art_am.get("bio") and not artist_info.get("bio"):
                artist_info["bio"] = _clean_text(art_am["bio"])
                sub = artist_info.get("subtitle") or ""
                artist_info["subtitle"] = f"{sub} • Apple Music".strip(" •") if sub else "Apple Music"
            if art_am.get("photo_url") and not artist_info.get("photo_url"):
                artist_info["photo_url"] = art_am["photo_url"]
        except Exception:
            pass


def fetch_track_and_artist_info(
    track_id: str = "",
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    title: str = "",
    artist: str = "",
    album: str = "",
) -> dict[str, Any]:
    """Fetch artist bio/photo and track/album description across YTM, Spotify, SC, BC, YT, or Local."""
    cache_key = f"{track_id}|{video_id}|{source_url}|{source_kind}|{artist}|{title}"
    with _CACHE_LOCK:
        if source_kind != "local" and cache_key in _INFO_CACHE:
            return _INFO_CACHE[cache_key]

    artist_info: dict[str, Any] = {
        "name": artist or "Unknown Artist",
        "photo_url": "",
        "subtitle": "",
        "bio": "",
    }
    track_info: dict[str, Any] = {
        "title": title or "Untitled",
        "artist": artist or "Unknown Artist",
        "album": album or "",
        "cover_url": "",
        "release_year": "",
        "description": "",
        "tags": "",
    }

    local_row = db.get_track(track_id) if track_id else None
    local_path = local_row.get("local_path", "") if local_row else ""
    if local_path and Path(local_path).is_file():
        lp = Path(local_path)
        if media_tags.extract_cover_bytes(lp):
            track_info["cover_url"] = f"/api/local/cover/{track_id}"
        note = load_dataset_note(local_path=str(lp))
        if note.get("description"):
            track_info["description"] = note["description"]
        if note.get("tags"):
            track_info["tags"] = note["tags"]

    kind = source_kind or ("local" if local_path and not video_id and not source_url else "ytm")

    # 1. Artist info lookup
    try:
        if kind == "ytm" or (kind == "local" and artist and artist != "Unknown Artist"):
            ytm = ytm_service.get_ytm_client()
            if video_id:
                try:
                    wp = ytm.get_watch_playlist(video_id, limit=1)
                    tracks_wp = wp.get("tracks") or []
                    if tracks_wp and tracks_wp[0].get("artists"):
                        cid = tracks_wp[0]["artists"][0].get("id")
                        if cid:
                            art = ytm.get_artist(cid)
                            artist_info["name"] = art.get("name") or artist_info["name"]
                            artist_info["bio"] = _clean_text(art.get("description"))
                            artist_info["subtitle"] = art.get("subscribers") or ""
                            thumbs = art.get("thumbnails") or []
                            if thumbs:
                                artist_info["photo_url"] = max(thumbs, key=lambda x: int(x.get("width") or 0)).get("url", "")
                except Exception:
                    pass
            if not artist_info["bio"] and artist and artist != "Unknown Artist":
                found = ytm_service.search_ytm(artist, filter_type="artists", limit=5)
                if found:
                    pick = next((x for x in found if (x.get("artist") or x.get("name") or "").strip().lower() == artist.strip().lower()), found[0])
                    art = ytm.get_artist(pick["id"])
                    artist_info["name"] = art.get("name") or artist_info["name"]
                    artist_info["bio"] = _clean_text(art.get("description"))
                    artist_info["subtitle"] = artist_info["subtitle"] or art.get("subscribers") or ""
                    thumbs = art.get("thumbnails") or []
                    if thumbs and not artist_info["photo_url"]:
                        artist_info["photo_url"] = max(thumbs, key=lambda x: int(x.get("width") or 0)).get("url", "")

        elif kind == "sp":
            sc_client = SpotifyClient()
            try:
                if source_url and "/track/" in source_url:
                    st = sc_client.get_track(source_url)
                    if getattr(st, "album", None):
                        track_info["album"] = getattr(st.album, "name", "") or track_info["album"]
                    if getattr(st, "release_date", None):
                        track_info["release_year"] = str(st.release_date)[:4]
                    imgs = getattr(st, "images", None) or getattr(getattr(st, "album", None), "images", None)
                    if imgs:
                        track_info["cover_url"] = max(imgs, key=lambda x: int(getattr(x, "width", 0) or 0)).url
                    if getattr(st, "artists", None):
                        a_ref = st.artists[0]
                        a_url = getattr(a_ref, "url", None) or (f"https://open.spotify.com/artist/{a_ref.id}" if getattr(a_ref, "id", "") else "")
                        if a_url:
                            s_art = sc_client.get_artist(a_url)
                            artist_info["name"] = getattr(s_art, "name", artist_info["name"])
                            artist_info["bio"] = _clean_text(getattr(s_art, "biography", ""))
                            ml = getattr(s_art, "monthly_listeners", None)
                            if isinstance(ml, int) and ml > 0:
                                artist_info["subtitle"] = f"{ml:,} monthly listeners"
                            a_imgs = getattr(s_art, "images", None)
                            if a_imgs:
                                artist_info["photo_url"] = max(a_imgs, key=lambda x: int(getattr(x, "width", 0) or 0)).url
                if not artist_info["bio"] and artist and artist != "Unknown Artist":
                    sr = sc_client.search(artist, types=("artist",), limit=1)
                    if sr.artists:
                        a0 = sr.artists[0]
                        a0_url = getattr(a0, "url", None) or f"https://open.spotify.com/artist/{a0.id}"
                        s_art = sc_client.get_artist(a0_url)
                        artist_info["name"] = getattr(s_art, "name", artist_info["name"])
                        artist_info["bio"] = _clean_text(getattr(s_art, "biography", ""))
                        a_imgs = getattr(s_art, "images", None)
                        if a_imgs:
                            artist_info["photo_url"] = max(a_imgs, key=lambda x: int(getattr(x, "width", 0) or 0)).url
            finally:
                sc_client.close()

        elif kind == "am":
            art_am, trk_am = apple_music_service.get_apple_track_and_artist_info(
                source_url=source_url,
                artist=artist,
                title=title,
            )
            for k in ("name", "bio", "photo_url", "subtitle"):
                if art_am.get(k):
                    artist_info[k] = _clean_text(art_am[k]) if k == "bio" else art_am[k]
            for k in ("album", "cover_url", "release_year"):
                if trk_am.get(k):
                    track_info[k] = trk_am[k]

        elif kind == "bc" and source_url:
            bm = sources_service.get_bandcamp_page_meta(source_url)
            if bm.get("description") and not track_info["description"]:
                track_info["description"] = _clean_text(bm["description"])
            if bm.get("year") and not track_info["release_year"]:
                track_info["release_year"] = bm["year"]
            if bm.get("tags") and not track_info["tags"]:
                track_info["tags"] = ", ".join(bm["tags"][:12])
            if bm.get("artist_url"):
                b_art = sources_service.get_bandcamp_artist(bm["artist_url"])
                if b_art.get("description"):
                    artist_info["bio"] = _clean_text(b_art["description"])
                if b_art.get("thumbnail_url"):
                    artist_info["photo_url"] = b_art["thumbnail_url"]
                if b_art.get("subscribers"):
                    artist_info["subtitle"] = b_art["subscribers"]
    except Exception:
        pass

    # Cross-source artist bio/photo enrichment when YTM/SC/YT/Local left bio or photo empty (e.g. Coil)
    if not artist_info.get("bio") or not artist_info.get("photo_url"):
        _enrich_artist_bio_fallback(artist_info.get("name") or artist, artist_info)

    # 2. Track / Album description via yt-dlp when source_url / video_id exists
    target_url = source_url or (f"https://music.youtube.com/watch?v={video_id}" if video_id else "")
    if target_url and kind in {"ytm", "yt", "sc", "bc"}:
        try:
            with yt_dlp.YoutubeDL(ytm_service.ytdlp_opts()) as ydl:
                info = ydl.extract_info(target_url, download=False)
            if not track_info["description"]:
                track_info["description"] = _clean_text(info.get("description"))
            if not track_info["cover_url"] and info.get("thumbnail"):
                track_info["cover_url"] = info["thumbnail"]
            if not track_info["album"] and info.get("album"):
                track_info["album"] = info["album"]
            if not track_info["release_year"]:
                yr = info.get("release_year") or (str(info.get("upload_date") or "")[:4])
                track_info["release_year"] = str(yr or "")
            if info.get("tags") and not track_info["tags"]:
                track_info["tags"] = ", ".join(str(x) for x in info["tags"][:10])
            if not artist_info["photo_url"] and info.get("thumbnail"):
                artist_info["photo_url"] = info["thumbnail"]
            if kind == "sc" and not artist_info["subtitle"]:
                artist_info["subtitle"] = info.get("uploader") or "SoundCloud"
            if kind == "bc" and not artist_info["subtitle"]:
                artist_info["subtitle"] = info.get("uploader") or "Bandcamp"
        except Exception:
            pass

    payload = {
        "artist_info": artist_info,
        "track_info": track_info,
        "local_path": local_path,
    }
    if kind != "local":
        with _CACHE_LOCK:
            _INFO_CACHE[cache_key] = payload
    return payload


_ARTIST_RESOLVE_CACHE: dict[str, dict[str, str]] = {}


def resolve_artist_profile(
    artist: str = "",
    source_kind: str = "",
    source_url: str = "",
    video_id: str = "",
    artist_id: str = "",
) -> dict[str, str]:
    """Resolve any track/collection artist reference across YTM, Apple Music, Spotify, SoundCloud, or Bandcamp."""
    clean_art = (artist or "").strip()
    sk = (source_kind or "ytm").strip().lower()
    if sk in {"local", "yt", ""}:
        sk = "ytm"

    cache_k = f"{sk}|{artist_id}|{source_url}|{video_id}|{clean_art}"
    with _CACHE_LOCK:
        if cache_k in _ARTIST_RESOLVE_CACHE:
            return _ARTIST_RESOLVE_CACHE[cache_k]

    if artist_id:
        res = {"id": artist_id, "source": sk, "name": clean_art or artist_id}
        with _CACHE_LOCK:
            _ARTIST_RESOLVE_CACHE[cache_k] = res
        return res

    # 1. Bandcamp URL -> subdomain /music
    if sk == "bc" or "bandcamp.com" in (source_url or "").lower():
        if source_url and "bandcamp.com" in source_url.lower():
            import urllib.parse
            p = urllib.parse.urlparse(source_url)
            if p.netloc and "bandcamp.com" in p.netloc and not p.netloc.lower().startswith("bandcamp.com"):
                res = {"id": f"{p.scheme or 'https'}://{p.netloc}/music", "source": "bc", "name": clean_art or p.netloc.split(".")[0]}
                with _CACHE_LOCK:
                    _ARTIST_RESOLVE_CACHE[cache_k] = res
                return res
        if clean_art and clean_art.lower() != "unknown artist":
            try:
                bc_hits = sources_service.search_bandcamp(clean_art, filter_type="artists", limit=5)
                if bc_hits:
                    pick = next((x for x in bc_hits if (x.get("name") or "").strip().lower() == clean_art.lower()), bc_hits[0])
                    res = {"id": pick["id"], "source": "bc", "name": pick.get("name") or clean_art}
                    with _CACHE_LOCK:
                        _ARTIST_RESOLVE_CACHE[cache_k] = res
                    return res
            except Exception:
                pass

    # 2. SoundCloud URL -> user profile root
    if sk == "sc" or "soundcloud.com" in (source_url or "").lower():
        if source_url and "soundcloud.com" in source_url.lower():
            import urllib.parse
            p = urllib.parse.urlparse(source_url)
            segs = [s for s in (p.path or "").split("/") if s]
            reserved = {"discover", "search", "sets", "you", "stream", "feed", "charts", "upload", "pro"}
            if segs and segs[0].lower() not in reserved:
                res = {"id": f"https://soundcloud.com/{segs[0]}", "source": "sc", "name": clean_art or segs[0]}
                with _CACHE_LOCK:
                    _ARTIST_RESOLVE_CACHE[cache_k] = res
                return res
        if clean_art and clean_art.lower() != "unknown artist":
            try:
                sc_hits = sources_service.search_soundcloud(clean_art, limit=3)
                for h in sc_hits:
                    su = h.get("source_url") or ""
                    if "soundcloud.com/" in su:
                        import urllib.parse
                        segs = [s for s in urllib.parse.urlparse(su).path.split("/") if s]
                        if segs and segs[0].lower() not in {"discover", "search", "sets", "you"}:
                            res = {"id": f"https://soundcloud.com/{segs[0]}", "source": "sc", "name": clean_art}
                            with _CACHE_LOCK:
                                _ARTIST_RESOLVE_CACHE[cache_k] = res
                            return res
            except Exception:
                pass

    # 3. Spotify
    if sk == "sp" or "open.spotify.com" in (source_url or "").lower():
        sc_client = None
        try:
            sc_client = SpotifyClient()
            if source_url and "/track/" in source_url:
                st = sc_client.get_track(source_url)
                if getattr(st, "artists", None):
                    a0 = st.artists[0]
                    aurl = getattr(a0, "url", None) or (f"https://open.spotify.com/artist/{a0.id}" if getattr(a0, "id", "") else "")
                    if aurl:
                        res = {"id": aurl, "source": "sp", "name": getattr(a0, "name", "") or clean_art}
                        with _CACHE_LOCK:
                            _ARTIST_RESOLVE_CACHE[cache_k] = res
                        return res
            if clean_art and clean_art.lower() != "unknown artist":
                sr = sc_client.search(clean_art, types=("artist",), limit=5)
                cands = list(sr.artists or ())
                if cands:
                    pick = next((x for x in cands if (getattr(x, "name", "") or "").strip().lower() == clean_art.lower()), cands[0])
                    aurl = getattr(pick, "url", None) or f"https://open.spotify.com/artist/{pick.id}"
                    res = {"id": aurl, "source": "sp", "name": getattr(pick, "name", "") or clean_art}
                    with _CACHE_LOCK:
                        _ARTIST_RESOLVE_CACHE[cache_k] = res
                    return res
        except Exception:
            pass
        finally:
            if sc_client is not None:
                try:
                    sc_client.close()
                except Exception:
                    pass

    # 4. Apple Music
    if sk == "am" or "music.apple.com" in (source_url or "").lower():
        if clean_art and clean_art.lower() != "unknown artist":
            try:
                am_hits = apple_music_service.search_apple_music(clean_art, filter_type="artists", limit=5)
                if am_hits:
                    pick = next((x for x in am_hits if (x.get("name") or "").strip().lower() == clean_art.lower()), am_hits[0])
                    res = {"id": pick["id"], "source": "am", "name": pick.get("name") or clean_art}
                    with _CACHE_LOCK:
                        _ARTIST_RESOLVE_CACHE[cache_k] = res
                    return res
            except Exception:
                pass

    # 5. YTM (watch playlist artist browseId or YTM artist search — also universal fallback)
    ytm = ytm_service.get_ytm_client()
    if video_id:
        try:
            wp = ytm.get_watch_playlist(video_id, limit=1)
            tracks_wp = wp.get("tracks") or []
            if tracks_wp and tracks_wp[0].get("artists"):
                a0 = tracks_wp[0]["artists"][0]
                if a0.get("id"):
                    res = {"id": a0["id"], "source": "ytm", "name": a0.get("name") or clean_art}
                    with _CACHE_LOCK:
                        _ARTIST_RESOLVE_CACHE[cache_k] = res
                    return res
        except Exception:
            pass

    cand_names = [clean_art]
    primary_split = re.split(r"\s*(?:,|feat\.?|ft\.?|&|/|×)\s*", clean_art, maxsplit=1, flags=re.I)[0].strip()
    if primary_split and primary_split.lower() != clean_art.lower():
        cand_names.append(primary_split)

    for qname in cand_names:
        if not qname or qname.lower() == "unknown artist":
            continue
        try:
            found = ytm_service.search_ytm(qname, filter_type="artists", limit=5)
            if found:
                pick = next((x for x in found if (x.get("name") or "").strip().lower() == qname.lower()), found[0])
                res = {"id": pick["id"], "source": "ytm", "name": pick.get("name") or qname}
                with _CACHE_LOCK:
                    _ARTIST_RESOLVE_CACHE[cache_k] = res
                return res
        except Exception:
            continue

    raise ValueError(f"Could not find an artist profile for '{clean_art or source_url}'.")


def _dataset_jsonl_path(output_dir: Path) -> Path:
    return output_dir / "dataset.jsonl"


def load_dataset_note(local_path: str = "", output_dir: str = "") -> dict[str, Any]:
    """Load saved .txt or dataset.jsonl description/tags for a local audio file."""
    if not local_path:
        return {"description": "", "tags": "", "txt_path": "", "jsonl_path": ""}
    lp = Path(local_path)
    txt_file = lp.with_suffix(".txt")
    desc = txt_file.read_text(encoding="utf-8", errors="replace").strip() if txt_file.is_file() else ""
    tags = ""

    settings = config.load_settings()
    ds_dir = Path(output_dir).expanduser() if output_dir else Path(settings.get("dataset_dir") or settings["download_dir"])
    jsonl_file = _dataset_jsonl_path(ds_dir)
    if jsonl_file.is_file():
        resolved = str(lp.resolve())
        for line in jsonl_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
                if obj.get("audio_path") == resolved:
                    if not desc and obj.get("description"):
                        desc = obj["description"]
                    tags = obj.get("tags", "")
                    break
            except Exception:
                continue

    return {
        "description": desc,
        "tags": tags,
        "txt_path": str(txt_file) if txt_file.is_file() else "",
        "jsonl_path": str(jsonl_file) if jsonl_file.is_file() else "",
    }


def save_dataset_note(
    local_path: str,
    description: str,
    tags: str = "",
    mode: str = "both",
    output_dir: str = "",
    title: str = "",
    artist: str = "",
    album: str = "",
    duration_sec: float = 0.0,
) -> dict[str, Any]:
    """Save description/tags as a .txt sidecar and/or upsert a row in dataset.jsonl."""
    p = Path(local_path).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {p}")

    settings = config.load_settings()
    ds_dir = Path(output_dir).expanduser() if output_dir else Path(settings.get("dataset_dir") or settings["download_dir"])
    ds_dir.mkdir(parents=True, exist_ok=True)

    saved_txt = ""
    saved_jsonl = ""

    if mode in {"txt", "both"}:
        txt_path = p.with_suffix(".txt")
        content = description.strip()
        if tags.strip():
            content = f"{content}\nTags: {tags.strip()}" if content else tags.strip()
        txt_path.write_text(content + "\n", encoding="utf-8")
        saved_txt = str(txt_path)

    if mode in {"jsonl", "both"}:
        jsonl_path = _dataset_jsonl_path(ds_dir)
        meta = media_tags.read_local_metadata(p)
        record = {
            "audio_path": str(p),
            "file_name": p.name,
            "title": title or meta["title"],
            "artist": artist or meta["artist"],
            "album": album or meta["album"],
            "duration_sec": round(duration_sec or meta["duration_sec"], 3),
            "description": description.strip(),
            "tags": tags.strip(),
        }
        with _JSONL_LOCK:
            rows: list[dict[str, Any]] = []
            replaced = False
            if jsonl_path.is_file():
                for line in jsonl_path.read_text(encoding="utf-8", errors="replace").splitlines():
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                        if obj.get("audio_path") == str(p):
                            rows.append(record)
                            replaced = True
                        else:
                            rows.append(obj)
                    except Exception:
                        continue
            if not replaced:
                rows.append(record)
            jsonl_path.write_text(
                "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
                encoding="utf-8",
            )
        saved_jsonl = str(jsonl_path)

    return {"saved_txt": saved_txt, "saved_jsonl": saved_jsonl}


def cut_audio_clip(
    local_path: str,
    start_sec: float,
    end_sec: float,
    output_dir: str = "",
    reencode: bool = False,
    description: str = "",
    tags: str = "",
    note_mode: str = "both",
) -> dict[str, Any]:
    """Slice a local audio file between [start_sec, end_sec] and optionally save dataset notes."""
    src = Path(local_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Source file not found: {src}")
    if end_sec <= start_sec + 0.05:
        raise ValueError("End time must be at least 0.05s greater than start time.")

    settings = config.load_settings()
    dst_dir = Path(output_dir).expanduser() if output_dir else Path(settings.get("dataset_dir") or src.parent)
    dst_dir.mkdir(parents=True, exist_ok=True)

    dur = end_sec - start_sec
    clip_tag = f"{start_sec:.2f}-{end_sec:.2f}".replace(".", "_")
    safe_stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", src.stem)
    out_path = dst_dir / f"{safe_stem}_clip_{clip_tag}{src.suffix}"

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if reencode:
        pre = max(0.0, start_sec - 1.0)
        fine = start_sec - pre
        cmd.extend(["-ss", f"{pre:.6f}", "-i", str(src), "-ss", f"{fine:.6f}", "-t", f"{dur:.6f}", "-map", "0:a:0", "-vn"])
        ext = src.suffix.lower()
        if ext in {".m4a", ".mp4"}:
            cmd.extend(["-c:a", "aac", "-b:a", settings.get("audio_quality", "256k"), "-movflags", "+faststart"])
        elif ext == ".mp3":
            cmd.extend(["-c:a", "libmp3lame", "-b:a", settings.get("audio_quality", "256k"), "-id3v2_version", "3"])
        elif ext == ".opus":
            cmd.extend(["-c:a", "libopus", "-b:a", settings.get("audio_quality", "192k")])
        elif ext == ".flac":
            cmd.extend(["-c:a", "flac"])
        else:
            cmd.extend(["-c:a", "pcm_s16le"])
    else:
        cmd.extend(["-ss", f"{start_sec:.6f}", "-i", str(src), "-t", f"{dur:.6f}", "-map", "0:a:0", "-vn", "-c:a", "copy", "-avoid_negative_ts", "make_zero"])
        if src.suffix.lower() in {".m4a", ".mp4"}:
            cmd.extend(["-movflags", "+faststart"])

    cmd.append(str(out_path))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg clip cut failed: {res.stderr.strip()}")

    meta = media_tags.read_local_metadata(out_path)
    src_meta = media_tags.read_local_metadata(src)
    cov = media_tags.extract_cover_bytes(src)
    media_tags.write_tags_and_lyrics(
        audio_path=out_path,
        title=f"{src_meta['title']} [{start_sec:.1f}s-{end_sec:.1f}s]",
        artist=src_meta["artist"],
        album=src_meta["album"],
        cover_bytes=cov[0] if cov else None,
        embed_lyrics=False,
        write_lrc_sidecar=False,
    )

    tid = "local:" + hashlib.sha1(str(out_path.resolve()).encode("utf-8")).hexdigest()[:16]
    db.upsert_track(
        {
            "id": tid,
            "video_id": "",
            "source_url": "",
            "source_kind": "local",
            "title": f"{src_meta['title']} [{start_sec:.1f}s-{end_sec:.1f}s]",
            "artist": src_meta["artist"],
            "album": src_meta["album"],
            "duration_sec": meta["duration_sec"] or dur,
            "thumbnail_url": "",
            "local_path": str(out_path.resolve()),
            "lrc_path": "",
            "format": out_path.suffix.lstrip(".").lower(),
            "source": "local",
        }
    )

    note_res = {}
    if description.strip() or tags.strip():
        note_res = save_dataset_note(
            local_path=str(out_path),
            description=description,
            tags=tags,
            mode=note_mode,
            output_dir=str(dst_dir),
            title=f"{src_meta['title']} [{start_sec:.1f}s-{end_sec:.1f}s]",
            artist=src_meta["artist"],
            album=src_meta["album"],
            duration_sec=meta["duration_sec"] or dur,
        )

    return {
        "track_id": tid,
        "output_path": str(out_path),
        "duration_sec": meta["duration_sec"] or dur,
        **note_res,
    }
