"""Multi-source synced lyrics fetcher (local .lrc, embedded tags, LRCLIB, YTM) and LRC processor."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import httpx

from . import db, media_tags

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
) -> dict[str, Any]:
    """Resolve lyrics across local .lrc, embedded tags, cache, LRCLIB, and YouTube Music."""
    tkey = make_track_key(track_id, video_id, artist, title)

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
                    return {
                        "track_key": tkey,
                        "lrc_text": lrc_txt,
                        "plain_text": plain,
                        "lines": lines,
                        "is_synced": bool(lines),
                        "offset_ms": off,
                        "source": "local_lrc",
                    }

            # 2. Embedded lyrics inside audio file
            emb_txt, emb_synced = media_tags.read_embedded_lyrics(p)
            if emb_txt.strip():
                lines, off = parse_lrc(emb_txt) if emb_synced else ([], 0)
                plain = media_tags.lrc_to_plain(emb_txt) if emb_synced else emb_txt.strip()
                return {
                    "track_key": tkey,
                    "lrc_text": emb_txt if emb_synced else "",
                    "plain_text": plain,
                    "lines": lines,
                    "is_synced": bool(lines),
                    "offset_ms": off,
                    "source": "embedded",
                }

        # 3. SQLite cache
        cached = db.get_cached_lyrics(tkey)
        if cached and (cached["lrc_text"] or cached["plain_text"]):
            lines, _ = parse_lrc(cached["lrc_text"]) if cached["lrc_text"] else ([], 0)
            return {
                "track_key": tkey,
                "lrc_text": cached["lrc_text"],
                "plain_text": cached["plain_text"],
                "lines": lines,
                "is_synced": bool(lines),
                "offset_ms": int(cached["offset_ms"] or 0),
                "source": cached["source"] or "cache",
            }

    # 4 & 5. Remote LRCLIB + YTM fallback (prefer synced lyrics!)
    best_plain: tuple[str, str, bool, str] | None = None
    lrc_res = _fetch_from_lrclib(title, artist, album, duration_sec)
    if lrc_res:
        if lrc_res[2]:  # synced
            lrc_txt, plain_txt, is_sync, src = lrc_res
            lines, _ = parse_lrc(lrc_txt)
            plain_out = plain_txt or media_tags.lrc_to_plain(lrc_txt)
            db.upsert_cached_lyrics(tkey, lrc_txt, plain_out, True, 0, src)
            return {
                "track_key": tkey,
                "lrc_text": lrc_txt,
                "plain_text": plain_out,
                "lines": lines,
                "is_synced": True,
                "offset_ms": 0,
                "source": src,
            }
        best_plain = lrc_res

    ytm_res = _fetch_from_ytm(ytm_client, video_id or "")
    if ytm_res:
        if ytm_res[2] or best_plain is None:
            lrc_txt, plain_txt, is_sync, src = ytm_res
            lines, _ = parse_lrc(lrc_txt) if is_sync else ([], 0)
            db.upsert_cached_lyrics(tkey, lrc_txt, plain_txt, is_sync, 0, src)
            return {
                "track_key": tkey,
                "lrc_text": lrc_txt,
                "plain_text": plain_txt,
                "lines": lines,
                "is_synced": is_sync,
                "offset_ms": 0,
                "source": src,
            }

    if best_plain:
        lrc_txt, plain_txt, _, src = best_plain
        db.upsert_cached_lyrics(tkey, lrc_txt, plain_txt, False, 0, src)
        return {
            "track_key": tkey,
            "lrc_text": lrc_txt,
            "plain_text": plain_txt,
            "lines": [],
            "is_synced": False,
            "offset_ms": 0,
            "source": src,
        }

    return {
        "track_key": tkey,
        "lrc_text": "",
        "plain_text": "",
        "lines": [],
        "is_synced": False,
        "offset_ms": 0,
        "source": "none",
    }
