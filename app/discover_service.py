"""Discovery hub: Discogs integration, multi-source color tags, Song DNA, DDG web search, and 1:9 Radio."""

from __future__ import annotations

import concurrent.futures
import html as html_mod
import json
import random
import re
import subprocess
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
try:
    import primp
except ImportError:
    primp = None  # type: ignore[assignment]
import yt_dlp
from spotify_scraper import SpotifyClient

from . import apple_music_service, config, sources_service, ytm_service

_DISCOVER_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_LOCK = threading.Lock()
_DDG_LOCK = threading.Lock()
_CACHE_TTL_SEC = 1800.0
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_DISCOGS_UA = "YTMLocalPlayer/0.3 (https://github.com/mstyslavity/ytm-local)"
_MB_LOCK = threading.Lock()
_MB_LAST_TS = 0.0
_DISCOGS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

TAG_COLORS = {
    "lastfm": ("#d51007", "#ffffff"),
    "soundcloud": ("#f55000", "#ffffff"),
    "bandcamp": ("#1da0c3", "#ffffff"),
    "discogs": ("#5b5fc7", "#ffffff"),
    "apple": ("#fa243c", "#ffffff"),
    "ytm": ("#0d9488", "#ffffff"),
}


def _clean_artist_name(artist: str) -> str:
    s = (artist or "").strip()
    if "," in s:
        s = s.split(",", 1)[0].strip()
    s = re.sub(r"\s+(?:feat\.?|ft\.?|featuring)\s+.*$", "", s, flags=re.IGNORECASE).strip()
    return s


_DDG_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_DDG_LAST_TS = 0.0
_DDG_COOLDOWN_UNTIL = 0.0


def _ddg_search(query: str, max_results: int = 8) -> list[dict[str, str]]:
    """Run resilient, cached DuckDuckGo/DDGS search with fast timeout & cooldown circuit-breaker."""
    global _DDG_LAST_TS, _DDG_COOLDOWN_UNTIL
    q = (query or "").strip()
    if not q:
        return []
    now = time.time()
    ck = f"{q}|{max_results}"
    with _CACHE_LOCK:
        hit = _DDG_CACHE.get(ck)
        if hit and now - hit[0] < _CACHE_TTL_SEC and hit[1]:
            return list(hit[1])

    try:
        from ddgs import DDGS
    except ImportError:
        return []

    out: list[dict[str, str]] = []
    with _DDG_LOCK:
        now = time.time()
        if now < _DDG_COOLDOWN_UNTIL:
            return []
        wait = 0.55 - (now - _DDG_LAST_TS)
        if wait > 0:
            time.sleep(wait)
        try:
            _DDG_LAST_TS = time.time()
            raw = list(DDGS(timeout=3.5).text(q, max_results=max_results, backend="auto"))
            for r in raw:
                href = str(r.get("href") or "").strip()
                if not href or href.startswith("/"):
                    continue
                out.append(
                    {
                        "title": str(r.get("title") or href).strip(),
                        "url": href,
                        "snippet": str(r.get("body") or "").strip(),
                    }
                )
        except Exception as exc:
            err_l = str(exc).lower()
            if "timed out" in err_l or "connection" in err_l or "reset" in err_l or "timeout" in err_l:
                _DDG_COOLDOWN_UNTIL = time.time() + 45.0
            return []

    if out:
        with _CACHE_LOCK:
            _DDG_CACHE[ck] = (time.time(), out)
    return out


# ---------------------------------------------------------------------------
# 1. Discogs Integration (Official Token API + DDG/Wiki Disambiguation Fallback)
# ---------------------------------------------------------------------------

def fetch_discogs_info(artist: str, album: str = "", title: str = "") -> dict[str, Any]:
    """Fetch Discogs artist disambiguation ([BAND] (1)/(2)/(n)), bio, members, and release details."""
    clean_art = _clean_artist_name(artist)
    if not clean_art or clean_art.lower() == "unknown artist":
        return {"connected": False, "artists": [], "selected_artist": None, "release": None, "web_links": []}

    token = str(config.load_settings().get("discogs_token") or "").strip()
    dck = f"{clean_art}|{album}|{title}|{'auth' if token else 'anon'}"
    now = time.time()
    with _CACHE_LOCK:
        dc_hit = _DISCOGS_CACHE.get(dck)
        if dc_hit and (now - dc_hit[0]) < _CACHE_TTL_SEC:
            return dc_hit[1]
    out: dict[str, Any] = {
        "connected": bool(token),
        "artists": [],
        "selected_artist": None,
        "release": None,
        "web_links": [],
        "genres": [],
        "styles": [],
    }

    if token:
        headers = {"User-Agent": _DISCOGS_UA, "Authorization": f"Discogs token={token}"}
        try:
            with httpx.Client(headers=headers, timeout=10.0) as client:
                ra = client.get(
                    "https://api.discogs.com/database/search",
                    params={"q": clean_art, "type": "artist", "per_page": 6},
                )
                if ra.status_code == 200:
                    hits = ra.json().get("results") or []
                    for h in hits:
                        out["artists"].append(
                            {
                                "id": h.get("id"),
                                "title": h.get("title") or clean_art,
                                "url": f"https://www.discogs.com{h.get('uri', '')}" if h.get("uri") else "",
                                "thumb": h.get("thumb") or "",
                            }
                        )
                    if hits:
                        aid = hits[0].get("id")
                        if aid:
                            da = client.get(f"https://api.discogs.com/artists/{aid}")
                            if da.status_code == 200:
                                ad = da.json()
                                out["selected_artist"] = {
                                    "id": ad.get("id"),
                                    "name": ad.get("name") or clean_art,
                                    "realname": ad.get("realname") or "",
                                    "profile": re.sub(r"\[/?[a-z0-9=]+\]", "", str(ad.get("profile") or "")).strip(),
                                    "members": [m.get("name") for m in (ad.get("members") or []) if m.get("name")][:12],
                                    "urls": [u for u in (ad.get("urls") or []) if u][:6],
                                    "url": ad.get("uri") or out["artists"][0]["url"],
                                }

                rel_q = album or title
                if rel_q:
                    rr = client.get(
                        "https://api.discogs.com/database/search",
                        params={"artist": clean_art, "release_title": rel_q, "per_page": 4},
                    )
                    if rr.status_code == 200 and (rr.json().get("results")):
                        rh = rr.json()["results"][0]
                        out["genres"] = list(dict.fromkeys(rh.get("genre") or []))
                        out["styles"] = list(dict.fromkeys(rh.get("style") or []))
                        res_url = rh.get("resource_url")
                        rel_detail: dict[str, Any] = {
                            "title": rh.get("title") or rel_q,
                            "year": str(rh.get("year") or ""),
                            "country": rh.get("country") or "",
                            "labels": list(dict.fromkeys(rh.get("label") or []))[:5],
                            "formats": list(dict.fromkeys(rh.get("format") or []))[:5],
                            "catno": rh.get("catno") or "",
                            "url": f"https://www.discogs.com{rh.get('uri', '')}" if rh.get("uri") else "",
                            "genres": out["genres"],
                            "styles": out["styles"],
                            "tracklist": [],
                        }
                        if res_url:
                            dr = client.get(res_url)
                            if dr.status_code == 200:
                                rd = dr.json()
                                rel_detail["tracklist"] = [
                                    f"{t.get('position', '')} {t.get('title', '')}".strip()
                                    for t in (rd.get("tracklist") or [])[:25]
                                    if t.get("title")
                                ]
                                rel_detail["notes"] = str(rd.get("notes") or "")[:400]
                        out["release"] = rel_detail
            if out["artists"] or out["release"]:
                return out
        except Exception:
            pass

    # Unauthenticated zero-key fallback: single fast DDG Discogs search + MusicBrainz disambiguation
    dc_q = f"{clean_art} {album or title} discogs".strip() if (album or title) else f"{clean_art} discogs artist"
    dc_hits = [x for x in _ddg_search(dc_q, max_results=8) if "discogs.com" in x["url"]]
    art_links = [x for x in dc_hits if "/artist/" in x["url"]]
    rel_links = [x for x in dc_hits if ("/release/" in x["url"] or "/master/" in x["url"])]
    for item in (art_links or dc_hits[:3]):
        u = item["url"]
        out["artists"].append({"id": u, "title": item["title"].replace("Discography", "").strip(" :|-"), "url": u, "snippet": item["snippet"]})
    out["web_links"] = (art_links[:3] + rel_links[:3]) or dc_hits[:5]

    # MusicBrainz disambiguation backup (never anti-bot gated, resolves homonym bands & genres)
    if len(out["artists"]) < 2 or not out["selected_artist"]:
        global _MB_LAST_TS
        mb_arts: list[dict[str, Any]] = []
        try:
            with _MB_LOCK:
                wait = 1.15 - (time.time() - _MB_LAST_TS)
                if wait > 0:
                    time.sleep(wait)
                with httpx.Client(headers={"User-Agent": _DISCOGS_UA}, timeout=7.0) as client:
                    for attempt in range(2):
                        _MB_LAST_TS = time.time()
                        rmb = client.get(
                            "https://musicbrainz.org/ws/2/artist",
                            params={"query": clean_art, "limit": 6, "fmt": "json"},
                        )
                        if rmb.status_code == 200:
                            mb_arts = rmb.json().get("artists") or []
                            break
                        if rmb.status_code == 503 and attempt == 0:
                            time.sleep(1.25)
                            continue
                        break
            existing_urls = {a["url"] for a in out["artists"]}
            for ma in mb_arts[:5]:
                mname = ma.get("name") or clean_art
                disamb = ma.get("disambiguation") or ""
                ctry = ma.get("country") or ""
                label = f"{mname} ({disamb})" if disamb else mname
                if ctry:
                    label = f"{label} [{ctry}]"
                m_url = f"https://musicbrainz.org/artist/{ma['id']}" if ma.get("id") else ""
                if m_url and m_url not in existing_urls:
                    out["artists"].append(
                        {
                            "id": m_url,
                            "title": label,
                            "url": m_url,
                            "snippet": disamb or str(ma.get("type") or "Artist"),
                        }
                    )
            if mb_arts and not out["selected_artist"]:
                top_mb = mb_arts[0]
                dc_search_url = f"https://www.discogs.com/search/?q={urllib.parse.quote(clean_art)}&type=artist"
                out["selected_artist"] = {
                    "id": top_mb.get("id") or dc_search_url,
                    "name": top_mb.get("name") or clean_art,
                    "realname": top_mb.get("sort-name") or "",
                    "profile": top_mb.get("disambiguation") or f"MusicBrainz / Discogs disambiguation matches for {clean_art}.",
                    "members": [],
                    "urls": [dc_search_url],
                    "url": dc_search_url,
                }
                if not out["web_links"]:
                    out["web_links"].append(
                        {
                            "title": f"{clean_art} — Discogs Artist Search",
                            "url": dc_search_url,
                            "snippet": "Browse matching artists and pressings directly on Discogs.",
                        }
                    )
        except Exception:
            pass

    if not out["artists"] and clean_art:
        dc_fallback_url = f"https://www.discogs.com/search/?q={urllib.parse.quote(clean_art)}&type=artist"
        out["artists"].append(
            {
                "id": dc_fallback_url,
                "title": f"{clean_art} (Discogs Search)",
                "url": dc_fallback_url,
                "snippet": "Open Discogs disambiguation search for this artist.",
            }
        )
        if not out["web_links"]:
            out["web_links"].append(
                {
                    "title": f"{clean_art} — Discogs Artist Search",
                    "url": dc_fallback_url,
                    "snippet": "Browse matching artists and pressings directly on Discogs.",
                }
            )

    # Parse genres/styles hints from Discogs search snippets
    combined_snips = " ".join(x.get("snippet", "") + " " + x.get("title", "") for x in rel_links)
    m_style = re.search(r"Style:\s*([A-Za-z0-9 ,&-]+)", combined_snips)
    if m_style:
        out["styles"] = [s.strip() for s in m_style.group(1).split(",") if s.strip()][:6]
    m_gen = re.search(r"Genre:\s*([A-Za-z0-9 ,&-]+)", combined_snips)
    if m_gen:
        out["genres"] = [g.strip() for g in m_gen.group(1).split(",") if g.strip()][:4]

    if rel_links:
        first = rel_links[0]
        out["release"] = {
            "title": first["title"],
            "year": sources_service.extract_year(first["title"] + " " + first["snippet"]),
            "labels": [],
            "formats": [],
            "url": first["url"],
            "genres": out["genres"],
            "styles": out["styles"],
            "notes": first["snippet"],
            "tracklist": [],
        }
    with _CACHE_LOCK:
        _DISCOGS_CACHE[dck] = (time.time(), out)
    return out


# ---------------------------------------------------------------------------
# 2. Multi-Source Color-Coded Tags + Last.fm Similar Artists
# ---------------------------------------------------------------------------

def _fetch_lastfm_tags_and_similar(artist: str, title: str = "") -> tuple[list[tuple[str, float]], list[dict[str, Any]]]:
    """Fetch artist/track tags and similar artists from Last.fm (API key if set, else primp HTML)."""
    clean_art = _clean_artist_name(artist)
    if not clean_art or clean_art.lower() == "unknown artist":
        return [], []

    api_key = str(config.load_settings().get("lastfm_api_key") or "").strip()
    tags_weighted: list[tuple[str, float]] = []
    similar: list[dict[str, Any]] = []

    if api_key:
        try:
            with httpx.Client(timeout=8.0) as client:
                rt = client.get(
                    "https://ws.audioscrobbler.com/2.0/",
                    params={"method": "artist.getTopTags", "artist": clean_art, "api_key": api_key, "format": "json"},
                )
                if rt.status_code == 200:
                    for tg in (rt.json().get("toptags") or {}).get("tag") or []:
                        if tg.get("name"):
                            tags_weighted.append((str(tg["name"]).strip(), float(tg.get("count") or 50)))
                rs = client.get(
                    "https://ws.audioscrobbler.com/2.0/",
                    params={"method": "artist.getSimilar", "artist": clean_art, "limit": 15, "api_key": api_key, "format": "json"},
                )
                if rs.status_code == 200:
                    for a in (rs.json().get("similarartists") or {}).get("artist") or []:
                        if a.get("name"):
                            imgs = a.get("image") or []
                            thumb = imgs[-1].get("#text", "") if imgs else ""
                            similar.append({"name": a["name"], "source": "lastfm", "match": a.get("match", ""), "thumbnail_url": thumb})
            if tags_weighted or similar:
                return tags_weighted[:18], similar
        except Exception:
            pass

    # Zero-key primp TLS-impersonated fetch (verified working past Last.fm Client Challenge; pure httpx fallback if primp absent)
    try:
        pc = (
            primp.Client(impersonate="chrome_145", timeout=8.0)
            if primp is not None
            else httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=8.0, follow_redirects=True)
        )
        art_slug = urllib.parse.quote(clean_art.replace(" ", "+"), safe="+")

        # Artist +tags page
        rt = pc.get(f"https://www.last.fm/music/{art_slug}/+tags")
        if rt.status_code == 200:
            raw_names = re.findall(
                r'<h3[^>]+class="[^"]*big-tags-item-name[^"]*"[^>]*>.*?<a[^>]*>(.*?)</a>',
                rt.text,
                re.S,
            )
            if not raw_names:
                raw_names = re.findall(r'<a[^>]+href="/tag/[^"]+"[^>]*>([^<]+)</a>', rt.text)
            seen_t: set[str] = set()
            for rank, raw_t in enumerate(raw_names):
                nm = html_mod.unescape(re.sub(r"\s+", " ", raw_t)).strip()
                if not nm or nm.lower() in seen_t:
                    continue
                seen_t.add(nm.lower())
                # Last.fm lists +tags strictly descending in community frequency
                tags_weighted.append((nm, max(10.0, 100.0 - rank * 4.5)))

        # Track +tags page if title provided
        if title:
            trk_slug = urllib.parse.quote(title.strip().replace(" ", "+"), safe="+")
            rtt = pc.get(f"https://www.last.fm/music/{art_slug}/_/{trk_slug}/+tags")
            if rtt.status_code == 200:
                t_raw = re.findall(r'<a[^>]+href="/tag/[^"]+"[^>]*>([^<]+)</a>', rtt.text)
                existing = {x[0].lower() for x in tags_weighted}
                for rank, raw_t in enumerate(t_raw[:10]):
                    nm = html_mod.unescape(re.sub(r"\s+", " ", raw_t)).strip()
                    if nm and nm.lower() not in existing:
                        existing.add(nm.lower())
                        tags_weighted.append((nm, max(8.0, 70.0 - rank * 4.0)))

        # Artist +similar page
        rs = pc.get(f"https://www.last.fm/music/{art_slug}/+similar")
        if rs.status_code == 200:
            blocks = re.findall(
                r'<h3[^>]+class="[^"]*similar-artists-item-name[^"]*"[^>]*>.*?<a[^>]*>(.*?)</a>(.*?)</li>',
                rs.text,
                re.S,
            )
            if not blocks:
                names_only = re.findall(
                    r'<h3[^>]+class="[^"]*similar-artists-item-name[^"]*"[^>]*>.*?<a[^>]*>(.*?)</a>',
                    rs.text,
                    re.S,
                )
                blocks = [(n, "") for n in names_only]
            seen_s: set[str] = set()
            for raw_n, tail in blocks[:16]:
                nm = html_mod.unescape(re.sub(r"\s+", " ", raw_n)).strip()
                if not nm or nm.lower() in seen_s:
                    continue
                seen_s.add(nm.lower())
                ml = re.search(r"([\d,]+\s+listeners)", tail)
                im = re.search(r'<img[^>]+src="(https://lastfm\.freetls\.fastly\.net/[^"]+)"', tail)
                similar.append(
                    {
                        "name": nm,
                        "source": "lastfm",
                        "subtitle": ml.group(1) if ml else "Last.fm Similar",
                        "thumbnail_url": im.group(1) if im else "",
                    }
                )
    except Exception:
        pass
    return tags_weighted[:20], similar


def fetch_aggregated_tags(
    artist: str,
    title: str = "",
    source_url: str = "",
    source_kind: str = "",
    discogs_data: dict[str, Any] | None = None,
    lfm_tags: list[tuple[str, float]] | None = None,
) -> list[dict[str, Any]]:
    """Aggregate frequency-ranked color-coded tags from Last.fm, SoundCloud, Bandcamp, Discogs, and Apple."""
    clean_art = _clean_artist_name(artist)
    tag_scores: dict[tuple[str, str], dict[str, Any]] = {}
    global_freq: Counter[str] = Counter()

    def _add(tag_name: str, src: str, weight: float) -> None:
        t = (tag_name or "").strip().lstrip("#")
        if not t or len(t) > 42 or t.lower() in {"music", "all", "unknown"}:
            return
        bg, fg = TAG_COLORS.get(src, ("#475569", "#ffffff"))
        key = (t.lower(), src)
        global_freq[t.lower()] += 1
        cur = tag_scores.get(key)
        if cur is None or weight > cur["weight"]:
            tag_scores[key] = {
                "tag": t,
                "source": src,
                "weight": weight,
                "bg": bg,
                "fg": fg,
            }

    # 1. Last.fm (RED)
    if lfm_tags is None:
        lfm_tags, _ = _fetch_lastfm_tags_and_similar(clean_art, title)
    for t, w in lfm_tags:
        _add(t, "lastfm", w)

    # 2. SoundCloud (ORANGE)
    try:
        sc_urls: list[str] = []
        if source_kind == "sc" and source_url:
            sc_urls.append(source_url)
        else:
            hits = sources_service.search_ytdlp(f"{clean_art} {title}".strip(), "soundcloud", limit=2)
            for h in hits:
                if h.get("source_url"):
                    sc_urls.append(h["source_url"])
        if sc_urls:
            with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True}) as ydl:
                sc_info = ydl.extract_info(sc_urls[0], download=False)
            if sc_info.get("genre"):
                _add(str(sc_info["genre"]), "soundcloud", 85.0)
            for idx, tg in enumerate(sc_info.get("tags") or []):
                _add(str(tg), "soundcloud", max(15.0, 75.0 - idx * 4.0))
    except Exception:
        pass

    # 3. Bandcamp (BLUE)
    try:
        if source_kind == "bc" and source_url:
            bm = sources_service.get_bandcamp_page_meta(source_url)
            for idx, tg in enumerate(bm.get("tags") or []):
                _add(tg, "bandcamp", max(20.0, 82.0 - idx * 4.0))
        else:
            bc_arts = sources_service.search_bandcamp(clean_art, filter_type="artists", limit=2)
            for ba in bc_arts:
                for idx, tg in enumerate(ba.get("tags") or []):
                    _add(tg, "bandcamp", max(20.0, 78.0 - idx * 4.0))
    except Exception:
        pass

    # 4. Discogs (PURPLE)
    if discogs_data:
        for idx, g in enumerate(discogs_data.get("genres") or []):
            _add(g, "discogs", 65.0 - idx * 3.0)
        for idx, st in enumerate(discogs_data.get("styles") or []):
            _add(st, "discogs", 60.0 - idx * 3.0)

    # 5. Apple Music iTunes genre (PINK)
    try:
        with httpx.Client(timeout=6.0) as client:
            ri = client.get(
                "https://itunes.apple.com/search",
                params={"term": f"{clean_art} {title}".strip(), "media": "music", "entity": "song", "limit": 2},
            )
            if ri.status_code == 200:
                for row in ri.json().get("results") or []:
                    if row.get("primaryGenreName"):
                        _add(str(row["primaryGenreName"]), "apple", 55.0)
    except Exception:
        pass

    # Rank strictly by cross-source frequency + source weight
    ranked = sorted(
        tag_scores.values(),
        key=lambda x: (global_freq[x["tag"].lower()], x["weight"]),
        reverse=True,
    )
    return ranked[:40]


# ---------------------------------------------------------------------------
# 3. Song DNA / Audio Profile + Upcoming Shows
# ---------------------------------------------------------------------------

def fetch_song_dna(artist: str, title: str, local_path: str = "") -> dict[str, Any]:
    """Build Song DNA telemetry (BPM, release date, rank, codec, sample rate, integrated LUFS)."""
    dna: dict[str, Any] = {}
    clean_art = _clean_artist_name(artist)
    q = f"{clean_art} {title}".strip()

    if q:
        try:
            with httpx.Client(timeout=7.0) as client:
                rd = client.get("https://api.deezer.com/search", params={"q": q, "limit": 3})
                if rd.status_code == 200:
                    hits = rd.json().get("data") or []
                    if hits:
                        dt = client.get(f"https://api.deezer.com/track/{hits[0]['id']}").json()
                        if dt.get("bpm") and float(dt["bpm"]) > 0:
                            dna["bpm"] = round(float(dt["bpm"]), 1)
                        if dt.get("gain") is not None:
                            dna["gain_db"] = dt.get("gain")
                        if dt.get("rank"):
                            dna["popularity_rank"] = int(dt["rank"])
                        if dt.get("release_date"):
                            dna["release_date"] = dt["release_date"]
        except Exception:
            pass

    if local_path and Path(local_path).is_file():
        ffprobe_bin = "ffprobe"
        for c in ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"):
            if Path(c).is_file():
                ffprobe_bin = c
                break
        try:
            pr = subprocess.run(
                [ffprobe_bin, "-v", "error", "-show_streams", "-select_streams", "a:0", "-of", "json", local_path],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if pr.returncode == 0:
                st = (json.loads(pr.stdout).get("streams") or [{}])[0]
                if st.get("codec_name"):
                    dna["codec"] = str(st["codec_name"]).upper()
                if st.get("sample_rate"):
                    dna["sample_rate"] = f"{int(st['sample_rate']) // 1000} kHz"
                if st.get("channels"):
                    dna["channels"] = "Stereo" if int(st["channels"]) == 2 else f"{st['channels']}ch"
                if st.get("bit_rate") and str(st["bit_rate"]).isdigit():
                    dna["bitrate"] = f"{round(int(st['bit_rate']) / 1000)} kbps"
        except Exception:
            pass

        ffmpeg_bin = ytm_service._detect_ffmpeg() or "ffmpeg"
        try:
            er = subprocess.run(
                [ffmpeg_bin, "-hide_banner", "-nostats", "-t", "90", "-i", local_path, "-af", "ebur128", "-f", "null", "-"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            m_i = re.findall(r"\bI:\s*(-?[0-9.]+)\s+LUFS", er.stderr)
            m_lra = re.findall(r"\bLRA:\s*(-?[0-9.]+)\s+LU", er.stderr)
            if m_i:
                dna["integrated_lufs"] = f"{m_i[-1]} LUFS"
            if m_lra:
                dna["dynamic_range"] = f"{m_lra[-1]} LU"
        except Exception:
            pass

    return dna


def _find_spotify_artist_url(artist: str, sp_client: SpotifyClient) -> str:
    clean_art = _clean_artist_name(artist)
    if not clean_art:
        return ""
    want_norm = re.sub(r"[^a-z0-9]+", "", clean_art.lower())
    res = sp_client.search(clean_art, types=("artist",), limit=5)
    for a in res.artists or ():
        aname = re.sub(r"[^a-z0-9]+", "", str(getattr(a, "name", "") or "").lower())
        if aname == want_norm:
            aid = getattr(a, "id", "") or ""
            return getattr(a, "url", None) or (f"https://open.spotify.com/artist/{aid}" if aid else "")
    return ""


# ---------------------------------------------------------------------------
# 4. Unified Discover Hub & DDG Mini-Search
# ---------------------------------------------------------------------------

def fetch_discover_hub(
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    artist: str = "",
    title: str = "",
    album: str = "",
    local_path: str = "",
) -> dict[str, Any]:
    """Assemble Discogs, multi-source color tags, Song DNA, similar artists/songs, releases, playlists & shows."""
    ck = f"{video_id}|{source_url}|{source_kind}|{artist}|{title}|{album}"
    now = time.time()
    with _CACHE_LOCK:
        hit = _DISCOVER_CACHE.get(ck)
        if hit and (now - hit[0]) < _CACHE_TTL_SEC:
            return hit[1]

    clean_art = _clean_artist_name(artist)
    result: dict[str, Any] = {
        "artist": clean_art or artist,
        "title": title,
        "album": album,
        "discogs": {},
        "tags": [],
        "dna": {},
        "similar_artists": [],
        "more_releases": [],
        "similar_tracks": [],
        "playlists": [],
        "upcoming_shows": [],
        "quick_queries": [
            {"id": "release_info", "label": "More about release", "query": f'"{clean_art}" "{album or title}" review OR interview'},
            {"id": "tabs_scores", "label": "Tabs & scores", "query": f'"{clean_art}" "{title}" guitar tabs OR chords'},
            {"id": "shop", "label": "Shop merch / vinyl / tapes", "query": f'"{clean_art}" "{album or title}" vinyl OR tape OR merch discogs OR bandcamp'},
            {"id": "venues", "label": "Upcoming shows & venues", "query": f'"{clean_art}" concerts OR tour dates bandsintown OR songkick'},
        ],
    }

    def _ytm_related_task() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        vid = video_id
        sim_artists: list[dict[str, Any]] = []
        sim_tracks: list[dict[str, Any]] = []
        releases: list[dict[str, Any]] = []
        pls: list[dict[str, Any]] = []
        ytm = ytm_service.get_ytm_client()
        if not vid and (clean_art or title):
            found = ytm_service.search_ytm(f"{clean_art} {title}".strip(), filter_type="songs", limit=2)
            if found:
                vid = found[0].get("video_id") or ""
        if vid:
            wp = ytm.get_watch_playlist(vid, limit=25)
            for wt in wp.get("tracks") or []:
                if wt.get("videoId") and wt.get("videoId") != vid:
                    nt = ytm_service._normalize_ytm_track(wt)
                    if nt:
                        sim_tracks.append(nt)
            rel_id = wp.get("related")
            if rel_id:
                for sec in ytm.get_song_related(rel_id) or []:
                    stitle = str(sec.get("title") or "").lower()
                    contents = sec.get("contents") or []
                    if "similar artist" in stitle or "fans might also like" in stitle:
                        for c in contents:
                            bid = c.get("browseId") or ""
                            if bid and c.get("title"):
                                sim_artists.append(
                                    {
                                        "id": bid,
                                        "source_kind": "ytm",
                                        "name": c["title"],
                                        "subtitle": c.get("subscribers") or "YTM Similar Artist",
                                        "thumbnail_url": ytm_service._best_thumb(c.get("thumbnails")),
                                    }
                                )
                    elif "playlist" in stitle:
                        for c in contents:
                            pid = c.get("browseId") or c.get("playlistId") or ""
                            if pid:
                                pls.append(
                                    {
                                        "id": pid,
                                        "source_kind": "ytm",
                                        "title": c.get("title") or "Playlist",
                                        "author": "YouTube Music",
                                        "thumbnail_url": ytm_service._best_thumb(c.get("thumbnails")),
                                    }
                                )
                    elif "you might also like" in stitle:
                        for c in contents:
                            if c.get("videoId"):
                                nt = ytm_service._normalize_ytm_track(c)
                                if nt and all(x["video_id"] != nt["video_id"] for x in sim_tracks):
                                    sim_tracks.insert(0, nt)
                    elif clean_art.lower() in stitle or "more from" in stitle or "album" in stitle:
                        for c in contents:
                            bid = c.get("browseId") or ""
                            if bid and c.get("title"):
                                releases.append(
                                    {
                                        "id": bid,
                                        "source_kind": "ytm",
                                        "title": c["title"],
                                        "year": sources_service.extract_year(c.get("year") or c["title"]),
                                        "type": c.get("type") or "Release",
                                        "thumbnail_url": ytm_service._best_thumb(c.get("thumbnails")),
                                    }
                                )
        return sim_artists, sim_tracks, releases, pls

    def _spotify_discover_task() -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        sp_sim: list[dict[str, Any]] = []
        sp_rel: list[dict[str, Any]] = []
        sp_ev: list[dict[str, Any]] = []
        sp_pl: list[dict[str, Any]] = []
        if not clean_art or clean_art.lower() == "unknown artist":
            return sp_sim, sp_rel, sp_ev, sp_pl
        sc = SpotifyClient()
        try:
            aurl = _find_spotify_artist_url(clean_art, sc)
            if aurl:
                for ra in (sc.get_related_artists(aurl) or ())[:12]:
                    raid = getattr(ra, "id", "") or ""
                    rurl = getattr(ra, "url", None) or (f"https://open.spotify.com/artist/{raid}" if raid else "")
                    if rurl:
                        sp_sim.append(
                            {
                                "id": rurl,
                                "source_kind": "sp",
                                "name": getattr(ra, "name", "Artist"),
                                "subtitle": "Spotify Related",
                                "thumbnail_url": sources_service._pick_image(getattr(ra, "images", None)),
                            }
                        )
                for ev in (sc.get_artist_events(aurl) or ())[:10]:
                    sp_ev.append(
                        {
                            "title": getattr(ev, "title", clean_art),
                            "date": str(getattr(ev, "start_date", "") or "")[:10],
                            "city": getattr(ev, "city", "") or "",
                            "url": f"https://open.spotify.com/concert/{getattr(ev, 'id', '')}" if getattr(ev, "id", "") else "",
                            "source": "Spotify Concerts",
                        }
                    )
                for dr in (sc.get_discography(aurl) or ())[:12]:
                    did = getattr(dr, "id", "") or ""
                    durl = getattr(dr, "url", None) or (f"https://open.spotify.com/album/{did}" if did else "")
                    if durl:
                        sp_rel.append(
                            {
                                "id": durl,
                                "source_kind": "sp",
                                "title": getattr(dr, "name", "Release"),
                                "year": sources_service.extract_year(getattr(dr, "release_date", "")),
                                "type": "Album",
                                "thumbnail_url": sources_service._pick_image(getattr(dr, "images", None)),
                            }
                        )
            sp_pl = sources_service.search_spotify(clean_art, filter_type="playlists", limit=4)
        except Exception:
            pass
        finally:
            sc.close()
        return sp_sim, sp_rel, sp_ev, sp_pl

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        f_discogs = pool.submit(fetch_discogs_info, artist, album, title)
        f_lfm = pool.submit(_fetch_lastfm_tags_and_similar, artist, title)
        f_dna = pool.submit(fetch_song_dna, artist, title, local_path)
        f_ytm = pool.submit(_ytm_related_task)
        f_sp = pool.submit(_spotify_discover_task)
        f_am_pl = pool.submit(apple_music_service.search_apple_music, clean_art, "playlists", 4) if clean_art else None

        try:
            result["discogs"] = f_discogs.result(timeout=12)
        except Exception:
            if clean_art:
                dc_fb = f"https://www.discogs.com/search/?q={urllib.parse.quote(clean_art)}&type=artist"
                result["discogs"] = {
                    "connected": False,
                    "artists": [{"id": dc_fb, "title": f"{clean_art} (Discogs Search)", "url": dc_fb, "snippet": "Open Discogs disambiguation search."}],
                    "selected_artist": None,
                    "release": None,
                    "web_links": [{"title": f"{clean_art} — Discogs Artist Search", "url": dc_fb, "snippet": "Browse matching artists on Discogs."}],
                    "genres": [],
                    "styles": [],
                }
        lfm_tags: list[tuple[str, float]] = []
        lfm_sim: list[dict[str, Any]] = []
        try:
            lfm_tags, lfm_sim = f_lfm.result(timeout=12)
        except Exception:
            pass
        try:
            result["tags"] = fetch_aggregated_tags(
                artist=artist,
                title=title,
                source_url=source_url,
                source_kind=source_kind,
                discogs_data=result["discogs"],
                lfm_tags=lfm_tags,
            )
        except Exception:
            pass
        try:
            result["dna"] = f_dna.result(timeout=12)
        except Exception:
            pass
        try:
            y_sim, y_trks, y_rel, y_pl = f_ytm.result(timeout=15)
            result["similar_artists"].extend(y_sim)
            result["similar_tracks"].extend(y_trks[:15])
            result["more_releases"].extend(y_rel)
            result["playlists"].extend(y_pl)
        except Exception:
            pass

        # Merge Last.fm similar artists right after YTM (before Spotify) so authentic peers lead
        seen_names = {a["name"].lower() for a in result["similar_artists"] if a.get("name")}
        for ls in lfm_sim:
            if ls["name"].lower() not in seen_names:
                seen_names.add(ls["name"].lower())
                result["similar_artists"].append(
                    {
                        "id": ls["name"],
                        "source_kind": "lfm",
                        "name": ls["name"],
                        "subtitle": ls.get("subtitle") or "Last.fm Similar",
                        "thumbnail_url": ls.get("thumbnail_url") or "",
                    }
                )

        try:
            s_sim, s_rel, s_ev, s_pl = f_sp.result(timeout=15)
            for sa in s_sim:
                if sa.get("name") and sa["name"].lower() not in seen_names:
                    seen_names.add(sa["name"].lower())
                    result["similar_artists"].append(sa)
            result["more_releases"].extend(s_rel)
            result["upcoming_shows"].extend(s_ev)
            result["playlists"].extend(s_pl)
        except Exception:
            pass
        if f_am_pl is not None:
            try:
                result["playlists"].extend(f_am_pl.result(timeout=10))
            except Exception:
                pass

    # User rule: Bandcamp tracks/releases often trigger spurious tag-based recommendations,
    # so suppress "Similar Artists" and "Similar Tracks" sections exclusively for Bandcamp.
    is_bandcamp = (source_kind or "").strip().lower() == "bc" or "bandcamp.com" in (source_url or "").lower()
    if is_bandcamp:
        result["similar_artists"] = []
        result["similar_tracks"] = []

    with _CACHE_LOCK:
        _DISCOVER_CACHE[ck] = (now, result)
    return result


def web_search_explore(
    query: str = "",
    artist: str = "",
    title: str = "",
    album: str = "",
    preset: str = "custom",
) -> dict[str, Any]:
    """Run DDG web search from Discover mini-bar (+ Spotify upcoming concerts for `venues`)."""
    clean_art = _clean_artist_name(artist)
    q = query.strip()
    if preset == "release_info" and not q:
        q = f"{clean_art} {album or title} album review".strip()
    elif preset == "tabs_scores" and not q:
        q = f"{clean_art} {title} tabs".strip()
    elif preset == "shop" and not q:
        q = f"{clean_art} {album or title} vinyl discogs bandcamp".strip()
    elif preset == "venues" and not q:
        q = f"{clean_art} tour dates concerts".strip()

    if not q:
        raise ValueError("Enter a search query or pick a preset.")

    extra: list[dict[str, str]] = []
    tail_links: list[dict[str, str]] = []
    if preset == "tabs_scores":
        pat_q = urllib.parse.quote(f"{clean_art} {title}".strip())
        if pat_q:
            tail_links.append(
                {
                    "title": f"Search {clean_art} — {title or album} on Ultimate Guitar",
                    "url": f"https://www.ultimate-guitar.com/search.php?search_type=title&value={pat_q}",
                    "snippet": "Community guitar tabs, chords, bass & pro scores on Ultimate Guitar.",
                }
            )
    elif preset == "release_info" and clean_art:
        try:
            with httpx.Client(headers={"User-Agent": _DISCOGS_UA}, timeout=6.0) as client:
                wiki_queries = [f"{clean_art} {album or title}".strip(), f"{clean_art} band"]
                seen_w: set[str] = set()
                for wq in wiki_queries:
                    if not wq:
                        continue
                    rw = client.get(
                        "https://en.wikipedia.org/w/api.php",
                        params={"action": "query", "list": "search", "srsearch": wq, "srlimit": 4, "format": "json"},
                    )
                    if rw.status_code == 200:
                        for hit in ((rw.json().get("query") or {}).get("search") or []):
                            wt = hit.get("title") or ""
                            if not wt or wt in seen_w:
                                continue
                            seen_w.add(wt)
                            snip = html_mod.unescape(re.sub(r"<[^>]+>", "", str(hit.get("snippet") or ""))).strip()
                            extra.append(
                                {
                                    "title": f"{wt} — Wikipedia",
                                    "url": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(wt.replace(' ', '_'))}",
                                    "snippet": snip,
                                }
                            )
                    if len(extra) >= 3:
                        break
        except Exception:
            pass
        lfm_slug = urllib.parse.quote(clean_art.replace(" ", "+"), safe="+")
        tail_links.append(
            {
                "title": f"{clean_art} Biography & Wiki — Last.fm",
                "url": f"https://www.last.fm/music/{lfm_slug}/+wiki",
                "snippet": "Community artist biography, discography notes, and related history on Last.fm.",
            }
        )
    elif preset == "shop":
        try:
            for b in sources_service.search_bandcamp(f"{clean_art} {album or title}".strip(), filter_type="albums", limit=4):
                u = b.get("id") or ""
                if u:
                    extra.append(
                        {
                            "title": f"{b.get('author', clean_art)} — {b.get('title', album or title)} (Bandcamp)",
                            "url": u,
                            "snippet": "Official Bandcamp release page (digital, vinyl, cassettes & merch).",
                        }
                    )
        except Exception:
            pass
        if clean_art:
            dc_rel_q = urllib.parse.quote(f"{clean_art} {album or title}".strip())
            tail_links.append(
                {
                    "title": f"Shop {clean_art} — {album or title or 'Releases'} on Discogs Marketplace",
                    "url": f"https://www.discogs.com/sell/list?q={dc_rel_q}",
                    "snippet": "Browse vinyl pressings, CDs, tapes, and sellers on Discogs.",
                }
            )
    elif preset == "venues" and clean_art:
        sc = SpotifyClient()
        try:
            aurl = _find_spotify_artist_url(clean_art, sc)
            if aurl:
                for ev in (sc.get_artist_events(aurl) or ())[:8]:
                    extra.append(
                        {
                            "title": f"{getattr(ev, 'title', clean_art)} — {getattr(ev, 'city', '')}".strip(" —"),
                            "url": f"https://open.spotify.com/concert/{getattr(ev, 'id', '')}" if getattr(ev, "id", "") else "",
                            "snippet": f"Event Date: {str(getattr(ev, 'start_date', '') or '')[:10]}",
                        }
                    )
        except Exception:
            pass
        finally:
            sc.close()
        tail_links.append(
            {
                "title": f"{clean_art} Live Concerts & Tour Dates — Songkick / Bandsintown",
                "url": f"https://www.songkick.com/search?query={urllib.parse.quote(clean_art)}",
                "snippet": "Check upcoming shows, festival slots, and venue listings.",
            }
        )

    results = _ddg_search(q, max_results=10)
    if not results:
        relaxed = re.sub(r'\bOR\b|["()]', " ", q)
        relaxed = re.sub(r"\s+", " ", relaxed).strip()
        if relaxed and relaxed != q:
            results = _ddg_search(relaxed, max_results=10)

    seen_urls: set[str] = set()
    merged: list[dict[str, str]] = []
    for item in extra + results + tail_links:
        u = item.get("url") or item.get("title") or ""
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        merged.append(item)

    return {"query": q, "preset": preset, "results": merged}


# ---------------------------------------------------------------------------
# 5. Multi-Scale Auto-Queue / Radio Engine (More from Artist / 1:9 Similar / Release)
# ---------------------------------------------------------------------------

def _pick_playable_for_artist(artist_name: str, exclude_titles: set[str], exclude_ids: set[str]) -> dict[str, Any] | None:
    """Resolve one playable track by `artist_name` across YTM, SoundCloud, and Bandcamp."""
    for fetcher in (
        lambda: ytm_service.search_ytm(artist_name, filter_type="songs", limit=6),
        lambda: sources_service.search_ytdlp(artist_name, "soundcloud", limit=4),
        lambda: sources_service.search_bandcamp(artist_name, filter_type="songs", limit=4),
    ):
        try:
            items = fetcher()
        except Exception:
            items = []
        random.shuffle(items)
        fallback: dict[str, Any] | None = None
        want_low = artist_name.lower()
        for trk in items:
            tid = str(trk.get("id") or "")
            vid = str(trk.get("video_id") or "")
            tkey = str(trk.get("title") or "").strip().lower()
            if tid in exclude_ids or (vid and vid in exclude_ids) or tkey in exclude_titles:
                continue
            art_low = str(trk.get("artist") or "").lower()
            if want_low in art_low:
                return trk
            if fallback is None and want_low in f"{art_low} {tkey}":
                fallback = trk
        if fallback is not None:
            return fallback
    return None


def generate_radio_tracks(
    mode: str,
    seed_track: dict[str, Any],
    exclude_ids: list[str] | None = None,
    count: int = 10,
) -> list[dict[str, Any]]:
    """Generate radio tracks for `artist_more`, `similar_1_9` (1:9 seed:similar), or `release_radio`."""
    title = str(seed_track.get("title") or "")
    artist = _clean_artist_name(str(seed_track.get("artist") or ""))
    vid = str(seed_track.get("video_id") or "")
    ex_ids = set(exclude_ids or [])
    if seed_track.get("id"):
        ex_ids.add(str(seed_track["id"]))
    if vid:
        ex_ids.add(vid)
    ex_titles = {title.strip().lower()} if title else set()

    out: list[dict[str, Any]] = []

    def _keep(trk: dict[str, Any]) -> bool:
        tid = str(trk.get("id") or "")
        tvid = str(trk.get("video_id") or "")
        tlow = str(trk.get("title") or "").strip().lower()
        if tid in ex_ids or (tvid and tvid in ex_ids) or (tlow and tlow in ex_titles):
            return False
        ex_ids.add(tid)
        if tvid:
            ex_ids.add(tvid)
        if tlow:
            ex_titles.add(tlow)
        return True

    if mode == "artist_more":
        # Non-release-bound artist catalog across YTM + Spotify + Bandcamp + SoundCloud
        pool_tracks: list[dict[str, Any]] = []
        if artist:
            for fetcher in (
                lambda: ytm_service.search_ytm(artist, filter_type="songs", limit=20),
                lambda: apple_music_service.search_apple_music(artist, filter_type="songs", limit=12),
                lambda: sources_service.search_ytdlp(artist, "soundcloud", limit=8),
                lambda: sources_service.search_bandcamp(artist, filter_type="songs", limit=8),
            ):
                try:
                    pool_tracks.extend(fetcher())
                except Exception:
                    pass
        random.shuffle(pool_tracks)
        seen_alb: set[str] = set()
        # First pass prioritizes distinct albums so it isn't trapped in one release
        for trk in pool_tracks:
            if artist and artist.lower() not in f"{trk.get('artist','')} {trk.get('title','')}".lower():
                continue
            alb = str(trk.get("album") or "").strip().lower()
            if alb and alb in seen_alb and len(seen_alb) < 6:
                continue
            if _keep(trk):
                if alb:
                    seen_alb.add(alb)
                out.append(trk)
                if len(out) >= count:
                    return out
        for trk in pool_tracks:
            if artist and artist.lower() not in f"{trk.get('artist','')} {trk.get('title','')}".lower():
                continue
            if _keep(trk):
                out.append(trk)
                if len(out) >= count:
                    return out
        return out

    # Release Radio or 1:9 Similar Artists Radio
    hub = fetch_discover_hub(
        video_id=vid,
        source_url=str(seed_track.get("source_url") or ""),
        source_kind=str(seed_track.get("source_kind") or ""),
        artist=artist,
        title=title,
        album=str(seed_track.get("album") or ""),
    )

    if mode == "release_radio":
        for trk in hub.get("similar_tracks") or []:
            if _keep(trk):
                out.append(trk)
                if len(out) >= count:
                    return out

    # 1:9 Similar Artists Radio (or top-up when release radio needs more tracks):
    # Priority 1: Native YTM similar tracks & related artists, Spotify related, Last.fm +similar, Community playlists, Tags
    similar_artist_names = [
        str(a.get("name") or "").strip()
        for a in (hub.get("similar_artists") or [])
        if a.get("name") and str(a["name"]).lower() != artist.lower()
    ]
    random.shuffle(similar_artist_names)

    similar_pool: list[dict[str, Any]] = [
        t for t in (hub.get("similar_tracks") or [])
        if artist.lower() not in str(t.get("artist") or "").lower()
    ]

    # Resolve top similar artists (e.g. From Ashes Rise, His Hero Is Gone, Warcry) across YTM/SC/BC
    for sim_name in similar_artist_names[:8]:
        if len(similar_pool) >= count * 2:
            break
        hit = _pick_playable_for_artist(sim_name, ex_titles, ex_ids)
        if hit:
            similar_pool.append(hit)

    # Community playlists fallback (e.g. Tragedy -> Warcry / From Ashes Rise appearing together in user playlists)
    if len(similar_pool) < count:
        for pl in (hub.get("playlists") or [])[:3]:
            try:
                loaded = ytm_service.load_any_url_or_id(pl["id"], limit=25)
                pl_trks = [
                    t for t in (loaded.get("tracks") or [])
                    if artist.lower() not in str(t.get("artist") or "").lower()
                ]
                random.shuffle(pl_trks)
                similar_pool.extend(pl_trks[:4])
            except Exception:
                continue

    # Tags fallback if still sparse
    if len(similar_pool) < count and hub.get("tags"):
        top_tags = " ".join(tg["tag"] for tg in (hub.get("tags") or [])[:2])
        if top_tags:
            try:
                tag_hits = ytm_service.search_ytm(top_tags, filter_type="songs", limit=10)
                similar_pool.extend(tag_hits)
            except Exception:
                pass

    seed_pool = generate_radio_tracks("artist_more", seed_track, exclude_ids=list(ex_ids), count=max(2, count // 5)) if artist else []

    # Strictly assemble ~1:9 (1 seed artist track + 9 other similar artist tracks per block)
    s_idx = 0
    o_idx = 0
    random.shuffle(similar_pool)
    while len(out) < count and (o_idx < len(similar_pool) or s_idx < len(seed_pool)):
        pos_in_cycle = len(out) % 10
        if pos_in_cycle == 4 and s_idx < len(seed_pool):
            cand = seed_pool[s_idx]
            s_idx += 1
            if _keep(cand):
                out.append(cand)
        elif o_idx < len(similar_pool):
            cand = similar_pool[o_idx]
            o_idx += 1
            if _keep(cand):
                out.append(cand)
        elif s_idx < len(seed_pool):
            cand = seed_pool[s_idx]
            s_idx += 1
            if _keep(cand):
                out.append(cand)
        else:
            break

    return out[:count]
