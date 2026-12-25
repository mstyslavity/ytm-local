"""Multi-source Genius-first annotated lyrics + DuckDuckGo/Bandcamp fallback + synced LRC cascade."""

from __future__ import annotations

import html as html_mod
import re
import threading
import urllib.parse
from pathlib import Path
from typing import Any

import httpx

from . import db, media_tags, sources_service

_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_GENIUS_CACHE: dict[str, dict[str, Any]] = {}
_GENIUS_LOCK = threading.Lock()

_LINE_RE = re.compile(r"^((?:\[\d{1,3}:\d{2}(?:\.\d{1,3})?\])+)\s*(.*)$")
_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")
_OFFSET_RE = re.compile(r"^\[offset:\s*([+-]?\d+)\s*\]$", re.IGNORECASE)


def format_lrc_time(ms: int) -> str:
    """Format milliseconds as [mm:ss.xx]."""
    clamped = max(0, round(ms / 10))
    mm = clamped // 6000
    ss = (clamped % 6000) // 100
    cs = clamped % 100
    return f"[{mm:02d}:{ss:02d}.{cs:02d}]"


def parse_lrc(lrc_text: str) -> tuple[list[dict[str, Any]], int]:
    """Parse LRC text into sorted [{'time_ms': int, 'text': str}, ...] and header offset_ms."""
    header_offset = 0
    lines: list[dict[str, Any]] = []
    for raw in lrc_text.splitlines():
        s = raw.strip()
        if not s:
            continue
        om = _OFFSET_RE.match(s)
        if om:
            header_offset = int(om.group(1))
            continue
        lm = _LINE_RE.match(s)
        if not lm:
            continue
        tags, text = lm.group(1), lm.group(2).strip()
        for tm in _TS_RE.finditer(tags):
            mm, ss, frac = int(tm.group(1)), int(tm.group(2)), tm.group(3) or "0"
            frac_ms = round(float(f"0.{frac}") * 1000)
            t_ms = max(0, (mm * 60 + ss) * 1000 + frac_ms + header_offset)
            lines.append({"time_ms": t_ms, "text": text})
    lines.sort(key=lambda x: x["time_ms"])
    return lines, header_offset


def build_lrc_from_lines(lines: list[dict[str, Any]], delta_ms: int = 0) -> str:
    """Serialize timed lines into standard VLC-compatible LRC text with delta_ms baked in."""
    out: list[str] = []
    for item in sorted(lines, key=lambda x: int(x["time_ms"])):
        t_ms = max(0, int(item["time_ms"]) + delta_ms)
        text = str(item.get("text", "")).strip()
        out.append(f"{format_lrc_time(t_ms)} {text}".rstrip())
    return "\n".join(out)


def shift_lrc_timestamps(lrc_text: str, delta_ms: int) -> str:
    """Shift every timestamp in LRC text by delta_ms and strip [offset:] header."""
    lines, _ = parse_lrc(lrc_text)
    if not lines:
        return lrc_text
    return build_lrc_from_lines(lines, delta_ms=delta_ms)


def _clean_search_title(title: str) -> str:
    """Strip common YouTube noise like (Official Video) or [Audio] for better LRCLIB matching."""
    cleaned = re.sub(
        r"\s*[\(\[]\s*(?:official\s*(?:music\s*)?(?:video|audio|lyric\s*video)|"
        r"lyrics?|audio|hd|4k|visualizer|remastered(?:\s*\d{4})?)\s*[\)\]]",
        "",
        title,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def _fetch_from_lrclib(
    title: str, artist: str, album: str, duration_sec: float
) -> tuple[str, str, bool, str] | None:
    """Query LRCLIB /api/get then /api/search, preferring synced LRC."""
    clean_title = _clean_search_title(title)
    headers = {"User-Agent": "YTM-Local-Player/0.1 (local-vlc-sync)"}

    try:
        with httpx.Client(timeout=10.0, headers=headers) as client:
            # 1. Exact get
            if artist and artist.lower() != "unknown artist":
                params: dict[str, Any] = {"track_name": clean_title, "artist_name": artist}
                if album:
                    params["album_name"] = album
                if duration_sec > 0:
                    params["duration"] = round(duration_sec)
                r = client.get("https://lrclib.net/api/get", params=params)
                if r.status_code == 200:
                    d = r.json()
                    if d.get("syncedLyrics"):
                        return d["syncedLyrics"], d.get("plainLyrics") or "", True, "lrclib"
                    if d.get("plainLyrics"):
                        return "", d["plainLyrics"], False, "lrclib"

            # 2. Search fallback
            q = f"{artist} {clean_title}".strip() if artist.lower() != "unknown artist" else clean_title
            sr = client.get("https://lrclib.net/api/search", params={"q": q})
            if sr.status_code == 200:
                candidates = sr.json()
                if isinstance(candidates, list) and candidates:
                    def score(item: dict[str, Any]) -> tuple[int, float]:
                        has_sync = 1 if item.get("syncedLyrics") else 0
                        dur = float(item.get("duration") or 0)
                        dur_pen = abs(dur - duration_sec) if (duration_sec > 0 and dur > 0) else 0.0
                        return (has_sync, -dur_pen)

                    best = max(candidates, key=score)
                    if best.get("syncedLyrics"):
                        return best["syncedLyrics"], best.get("plainLyrics") or "", True, "lrclib"
                    if best.get("plainLyrics"):
                        return "", best["plainLyrics"], False, "lrclib"
    except Exception:
        return None
    return None


def _fetch_from_ytm(ytm_client: Any, video_id: str) -> tuple[str, str, bool, str] | None:
    """Fetch timed or plain lyrics directly from YouTube Music."""
    if not video_id or ytm_client is None:
        return None
    try:
        wp = ytm_client.get_watch_playlist(video_id, limit=1)
        lyrics_id = wp.get("lyrics")
        if not lyrics_id:
            return None
        res = ytm_client.get_lyrics(lyrics_id, timestamps=True)
        if not res:
            return None
        if res.get("hasTimestamps") and isinstance(res.get("lyrics"), list):
            timed_lines = [
                {"time_ms": int(line.start_time), "text": str(line.text).strip()}
                for line in res["lyrics"]
                if str(line.text).strip()
            ]
            if timed_lines:
                lrc = build_lrc_from_lines(timed_lines)
                plain = "\n".join(x["text"] for x in timed_lines)
                return lrc, plain, True, "ytm_timed"
        raw_text = str(res.get("lyrics") or "").strip()
        if raw_text:
            return "", raw_text, False, "ytm_plain"
    except Exception:
        return None
    return None


def make_track_key(track_id: str | None, video_id: str | None, artist: str, title: str) -> str:
    """Stable cache key for lyrics entries."""
    if video_id:
        return f"ytm:{video_id}"
    if track_id:
        return track_id
    return f"meta:{artist.lower().strip()}|{title.lower().strip()}"


def _norm_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(t) >= 2}


def _strip_html_block(raw: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", raw, flags=re.IGNORECASE)
    s = re.sub(r"</(?:p|div|li|h[1-6])>", "\n", s, flags=re.IGNORECASE)
    s = re.sub(r"<[^>]+>", "", s)
    s = html_mod.unescape(s)
    lines = [ln.rstrip() for ln in s.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _extract_genius_lyrics_containers(page_html: str) -> str:
    """Extract clean multiline lyrics from Genius `data-lyrics-container="true"` blocks."""
    idx = 0
    chunks: list[str] = []
    marker = 'data-lyrics-container="true"'
    while True:
        pos = page_html.find(marker, idx)
        if pos == -1:
            break
        gt = page_html.find(">", pos)
        if gt == -1:
            break
        # Walk balanced <div> depth to capture inner HTML cleanly
        depth = 1
        cur = gt + 1
        end = len(page_html)
        for m in re.finditer(r"<(/?)div\b", page_html[cur:], re.IGNORECASE):
            if m.group(1) == "/":
                depth -= 1
                if depth == 0:
                    end = cur + m.start()
                    break
            else:
                depth += 1
        inner = page_html[cur:end]
        # Remove Genius "Contributors / Embed / Read More" header blocks if embedded inside
        inner = re.sub(r'<div[^>]+class="[^"]*LyricsHeader[^"]*"[^>]*>.*?</div>', "", inner, flags=re.S)
        cleaned = _strip_html_block(inner)
        if cleaned:
            chunks.append(cleaned)
        idx = end + 6
    return "\n\n".join(chunks).strip()


def _fetch_from_genius(title: str, artist: str) -> dict[str, Any] | None:
    """Query Genius search API, fetch full lyrics page + community referent annotations."""
    clean_title = _clean_search_title(title)
    clean_artist = "" if artist.lower().strip() in {"", "unknown artist"} else artist.strip()
    q = f"{clean_artist} {clean_title}".strip()
    if not q:
        return None

    t_toks = _norm_tokens(clean_title)
    a_toks = _norm_tokens(clean_artist)
    t_compact = re.sub(r"[^a-z0-9]+", "", clean_title.lower())
    a_compact = re.sub(r"[^a-z0-9]+", "", clean_artist.lower())
    _BAD_VARIANTS = {"remix", "karaoke", "instrumental", "nightcore", "sped", "slowed", "cover", "parody", "translation"}

    try:
        with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=10.0, follow_redirects=True) as client:
            r = client.get("https://genius.com/api/search/multi", params={"q": q, "per_page": 5})
            if r.status_code != 200:
                return None
            sections = (r.json().get("response") or {}).get("sections") or []
            candidates: list[tuple[float, dict[str, Any]]] = []
            for sec in sections:
                if sec.get("type") not in {"top_hit", "song"}:
                    continue
                for h in sec.get("hits") or []:
                    if h.get("type") != "song":
                        continue
                    res = h.get("result") or {}
                    raw_rt = str(res.get("title") or "")
                    raw_ra = str(res.get("artist_names") or ((res.get("primary_artist") or {}).get("name") or ""))
                    surl_low = str(res.get("url") or "").lower()
                    if any(sp in raw_ra.lower() for sp in ("genius translations", "genius english", "genius romanizations", "spotify")):
                        continue
                    if any(f"-{tag}" in surl_low for tag in ("tracklist", "album-art", "annotated")) and "tracklist" not in clean_title.lower():
                        continue
                    r_title = _norm_tokens(raw_rt)
                    r_art = _norm_tokens(raw_ra)
                    rt_compact = re.sub(r"[^a-z0-9]+", "", raw_rt.lower())
                    ra_compact = re.sub(r"[^a-z0-9]+", "", raw_ra.lower())

                    title_overlap = len(t_toks & r_title)
                    art_overlap = len(a_toks & r_art) if a_toks else 1
                    t_recall = (title_overlap / len(t_toks)) if t_toks else (1.0 if t_compact and t_compact == rt_compact else 0.0)
                    a_recall = (art_overlap / len(a_toks)) if a_toks else 1.0

                    if t_toks and t_recall < 0.6 and t_compact != rt_compact:
                        continue
                    if len(t_toks) <= 1 and t_compact and t_compact not in rt_compact:
                        continue
                    if a_toks and a_recall < 0.6 and a_compact not in ra_compact and ra_compact not in a_compact:
                        continue

                    extra_bad = sum(1 for bw in _BAD_VARIANTS if bw in r_title and bw not in t_toks)
                    extra_title_noise = max(0, len(r_title - t_toks))
                    score = (
                        t_recall * 6.0
                        + a_recall * 5.0
                        + (3.0 if t_compact == rt_compact else 0.0)
                        + (2.0 if a_compact and a_compact == ra_compact else 0.0)
                        - extra_bad * 4.0
                        - extra_title_noise * 0.4
                    )
                    if score < 5.0:
                        continue
                    candidates.append((score, res))

            if not candidates:
                return None
            candidates.sort(key=lambda x: x[0], reverse=True)
            best = candidates[0][1]
            song_id = best.get("id")
            song_url = best.get("url") or ""
            if not song_url:
                return None

            rp = client.get(song_url)
            if rp.status_code != 200:
                return None
            lyrics_txt = _extract_genius_lyrics_containers(rp.text)
            if not lyrics_txt:
                return None

            annotations: list[dict[str, Any]] = []
            if song_id:
                rr = client.get(
                    "https://genius.com/api/referents",
                    params={"song_id": song_id, "per_page": 20, "text_format": "plain"},
                )
                if rr.status_code == 200:
                    for ref in (rr.json().get("response") or {}).get("referents") or []:
                        frag = (ref.get("fragment") or "").strip()
                        anns = ref.get("annotations") or []
                        body = (((anns[0].get("body") or {}).get("plain")) or "").strip() if anns else ""
                        if frag and body:
                            annotations.append(
                                {
                                    "fragment": frag,
                                    "body": body,
                                    "votes": int(anns[0].get("votes_total") or 0),
                                    "url": ref.get("url") or song_url,
                                }
                            )
            return {
                "text": lyrics_txt,
                "source": "genius",
                "url": song_url,
                "annotations": annotations,
            }
    except Exception:
        return None


def _fetch_from_ddg_lyrics(title: str, artist: str) -> dict[str, Any] | None:
    """Second-liner DuckDuckGo web search for lyrics pages when Genius has no match."""
    clean_title = _clean_search_title(title)
    clean_artist = "" if artist.lower().strip() in {"", "unknown artist"} else artist.strip()
    q = f"{clean_artist} {clean_title} lyrics".strip()
    if not q:
        return None
    try:
        from .discover_service import _ddg_search
        hits = _ddg_search(q, max_results=8)
    except Exception:
        return None
    if not hits:
        return None

    t_toks = _norm_tokens(clean_title)
    with httpx.Client(headers={"User-Agent": _BROWSER_UA}, timeout=8.0, follow_redirects=True) as client:
        for h in hits:
            href = str(h.get("url") or h.get("href") or "").strip()
            if not href or any(skip in href.lower() for skip in ("youtube.com", "spotify.com", "music.apple.com")):
                continue
            htitle = str(h.get("title") or "")
            if t_toks and len(t_toks & _norm_tokens(htitle)) == 0:
                continue
            if "bandcamp.com" in href.lower():
                bc_txt = sources_service.get_bandcamp_lyrics(href, title=clean_title)
                if bc_txt:
                    return {"text": bc_txt, "source": "bandcamp", "url": href, "annotations": []}
            if "genius.com" in href.lower():
                try:
                    rp = client.get(href)
                    if rp.status_code == 200:
                        g_txt = _extract_genius_lyrics_containers(rp.text)
                        if g_txt:
                            return {"text": g_txt, "source": "genius", "url": href, "annotations": []}
                except Exception:
                    pass
            # Extract common lyrics containers from web lyrics pages (AZLyrics, LyricsTranslate, etc.)
            try:
                rp = client.get(href)
                if rp.status_code != 200:
                    continue
                raw = rp.text
                # AZLyrics pattern: <!-- Usage of azlyrics.com content ... --><div>...</div>
                m_az = re.search(r"<!--\s*Usage of azlyrics\.com[^>]*-->\s*(.*?)</div>", raw, re.S | re.I)
                if m_az:
                    txt = _strip_html_block(m_az.group(1))
                    if len(txt) > 40:
                        return {"text": txt, "source": "ddg_web", "url": href, "annotations": []}
                # LyricsTranslate / generic lyrics divs
                for pat in (
                    r'<div[^>]+class="[^"]*(?:ltf|lyrics|paroles|song-lyrics)[^"]*"[^>]*>(.*?)</div>',
                    r'<div[^>]+class="[^"]*lyricsText[^"]*"[^>]*>(.*?)</div>',
                ):
                    m_div = re.search(pat, raw, re.S | re.I)
                    if m_div:
                        txt = _strip_html_block(m_div.group(1))
                        if len(txt) > 40 and txt.count("\n") >= 3:
                            return {"text": txt, "source": "ddg_web", "url": href, "annotations": []}
            except Exception:
                continue
    return None


def fetch_lyrics_cascade(
    track_id: str | None,
    title: str,
    artist: str,
    album: str = "",
    duration_sec: float = 0.0,
    video_id: str | None = None,
    local_path: str | None = None,
    ytm_client: Any = None,
    force_refresh: bool = False,
    source_url: str = "",
    source_kind: str = "",
) -> dict[str, Any]:
    """Resolve Genius/Bandcamp/DDG annotated lyrics (new default) alongside synced LRC fallback."""
    tkey = make_track_key(track_id, video_id, artist, title)
    checked_sources: list[str] = []

    # Step 1: Resolve primary web/annotated lyrics (Genius -> Bandcamp -> DDG Web)
    with _GENIUS_LOCK:
        g_cached = None if force_refresh else _GENIUS_CACHE.get(tkey)

    if g_cached is not None:
        g_res = g_cached
    else:
        g_res = None
        if source_kind == "bc" or "bandcamp.com" in (source_url or "").lower():
            checked_sources.append("Bandcamp")
            bc_txt = sources_service.get_bandcamp_lyrics(source_url, title=title)
            if bc_txt:
                g_res = {"text": bc_txt, "source": "bandcamp", "url": source_url, "annotations": []}

        if g_res is None:
            checked_sources.append("Genius")
            g_res = _fetch_from_genius(title, artist)

        if g_res is None:
            checked_sources.append("DuckDuckGo Web")
            g_res = _fetch_from_ddg_lyrics(title, artist)

        if g_res is not None:
            with _GENIUS_LOCK:
                _GENIUS_CACHE[tkey] = g_res

    def _lyrics_words(text: str) -> set[str]:
        cleaned = re.sub(r"\[[^\]]*\]", " ", text or "")
        return {w for w in re.findall(r"[a-z0-9']+", cleaned.lower()) if len(w) >= 3}

    def _with_genius(base: dict[str, Any]) -> dict[str, Any]:
        verified_plain = (base.get("plain_text") or "").strip()
        cand = g_res
        if cand and cand.get("source") == "genius" and verified_plain and base.get("source") in {"local_lrc", "embedded", "lrclib", "ytm_timed", "ytm_plain"}:
            bw = _lyrics_words(verified_plain)
            gw = _lyrics_words(cand.get("text") or "")
            if len(bw) >= 12 and len(gw) >= 12:
                overlap = len(bw & gw) / max(1, min(len(bw), len(gw)))
                if overlap < 0.18:
                    cand = None
        g_txt = (cand or {}).get("text") or verified_plain
        g_src = (cand or {}).get("source") or (base.get("source") if verified_plain else "none")
        g_url = (cand or {}).get("url") or ""
        anns = (cand or {}).get("annotations") or []
        return {
            **base,
            "genius_text": g_txt,
            "genius_source": g_src,
            "genius_url": g_url,
            "annotations": anns,
            "checked_sources": checked_sources,
        }

    if not force_refresh:
        # 1. Local .lrc sidecar
        if local_path:
            p = Path(local_path)
            lrc_sidecar = p.with_suffix(".lrc")
            if lrc_sidecar.is_file():
                lrc_txt = lrc_sidecar.read_text(encoding="utf-8", errors="replace")
                lines, off = parse_lrc(lrc_txt)
                if lines or lrc_txt.strip():
                    plain = media_tags.lrc_to_plain(lrc_txt) or lrc_txt.strip()
                    return _with_genius(
                        {
                            "track_key": tkey,
                            "lrc_text": lrc_txt,
                            "plain_text": plain,
                            "lines": lines,
                            "is_synced": bool(lines),
                            "offset_ms": off,
                            "source": "local_lrc",
                        }
                    )

            # 2. Embedded lyrics inside audio file
            emb_txt, emb_synced = media_tags.read_embedded_lyrics(p)
            if emb_txt.strip():
                lines, off = parse_lrc(emb_txt) if emb_synced else ([], 0)
                plain = media_tags.lrc_to_plain(emb_txt) if emb_synced else emb_txt.strip()
                return _with_genius(
                    {
                        "track_key": tkey,
                        "lrc_text": emb_txt if emb_synced else "",
                        "plain_text": plain,
                        "lines": lines,
                        "is_synced": bool(lines),
                        "offset_ms": off,
                        "source": "embedded",
                    }
                )

        # 3. SQLite cache
        cached = db.get_cached_lyrics(tkey)
        if cached and (cached["lrc_text"] or cached["plain_text"]):
            lines, _ = parse_lrc(cached["lrc_text"]) if cached["lrc_text"] else ([], 0)
            return _with_genius(
                {
                    "track_key": tkey,
                    "lrc_text": cached["lrc_text"],
                    "plain_text": cached["plain_text"],
                    "lines": lines,
                    "is_synced": bool(lines),
                    "offset_ms": int(cached["offset_ms"] or 0),
                    "source": cached["source"] or "cache",
                }
            )

    # 4 & 5. Remote LRCLIB + YTM fallback (prefer synced lyrics!)
    checked_sources.extend(["LRCLIB", "YTM"])
    best_plain: tuple[str, str, bool, str] | None = None
    lrc_res = _fetch_from_lrclib(title, artist, album, duration_sec)
    if lrc_res:
        if lrc_res[2]:  # synced
            lrc_txt, plain_txt, is_sync, src = lrc_res
            lines, _ = parse_lrc(lrc_txt)
            plain_out = plain_txt or media_tags.lrc_to_plain(lrc_txt)
            db.upsert_cached_lyrics(tkey, lrc_txt, plain_out, True, 0, src)
            return _with_genius(
                {
                    "track_key": tkey,
                    "lrc_text": lrc_txt,
                    "plain_text": plain_out,
                    "lines": lines,
                    "is_synced": True,
                    "offset_ms": 0,
                    "source": src,
                }
            )
        best_plain = lrc_res

    ytm_res = _fetch_from_ytm(ytm_client, video_id or "")
    if ytm_res:
        if ytm_res[2] or best_plain is None:
            lrc_txt, plain_txt, is_sync, src = ytm_res
            lines, _ = parse_lrc(lrc_txt) if is_sync else ([], 0)
            db.upsert_cached_lyrics(tkey, lrc_txt, plain_txt, is_sync, 0, src)
            return _with_genius(
                {
                    "track_key": tkey,
                    "lrc_text": lrc_txt,
                    "plain_text": plain_txt,
                    "lines": lines,
                    "is_synced": is_sync,
                    "offset_ms": 0,
                    "source": src,
                }
            )

    if best_plain:
        lrc_txt, plain_txt, _, src = best_plain
        db.upsert_cached_lyrics(tkey, lrc_txt, plain_txt, False, 0, src)
        return _with_genius(
            {
                "track_key": tkey,
                "lrc_text": lrc_txt,
                "plain_text": plain_txt,
                "lines": [],
                "is_synced": False,
                "offset_ms": 0,
                "source": src,
            }
        )

    if g_res and g_res.get("text"):
        db.upsert_cached_lyrics(tkey, "", g_res["text"], False, 0, g_res["source"])
        return _with_genius(
            {
                "track_key": tkey,
                "lrc_text": "",
                "plain_text": g_res["text"],
                "lines": [],
                "is_synced": False,
                "offset_ms": 0,
                "source": g_res["source"],
            }
        )

    return _with_genius(
        {
            "track_key": tkey,
            "lrc_text": "",
            "plain_text": "",
            "lines": [],
            "is_synced": False,
            "offset_ms": 0,
            "source": "none",
        }
    )
