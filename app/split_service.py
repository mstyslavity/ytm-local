"""Chapter/tracklist timing detection, SoundCloud-style waveform envelopes, and album splitter wrapper."""

from __future__ import annotations

import concurrent.futures
import hashlib
import os
import re
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import yt_dlp

from . import config, db, lyrics_service, media_tags, split_engine, ytm_service

_TS_SEARCH_RE = re.compile(r"\d{1,3}:\d{2}(?::\d{2})?(?:\.\d+)?")
_SIDE_HDR_RE = re.compile(r"^\s*(?:side\s+[a-z0-9]+|disc\s+\d+|lp\s*\d+)\b[:\-]?\s*$", re.IGNORECASE)


def _format_cue_ts(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _extract_cues_from_description(description: str, duration_sec: float = 0.0) -> list[dict[str, Any]]:
    """Tolerantly extract tracklist timestamps (`00:00`, `[05:59]`, `Side A ...`) from descriptions."""
    if not description or not description.strip():
        return []

    cand_lines: list[str] = []
    cur_side = ""
    for raw in description.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if _SIDE_HDR_RE.match(ln):
            cur_side = ln.rstrip(":- ").strip()
            continue
        if _TS_SEARCH_RE.search(ln):
            # Clean bullet / dash decorators while keeping timestamps and artist-title text
            clean_ln = re.sub(r"^[•*●▪◦➤→\-]+\s*", "", ln).strip()
            if cur_side and not clean_ln.lower().startswith("side "):
                # Attach Side prefix only if title isn't explicit
                pass
            cand_lines.append(clean_ln)

    if len(cand_lines) < 2:
        return []

    # Filter contiguous strictly increasing timestamp blocks if description has stray timestamps elsewhere
    parsed_entries: list[split_engine.TrackCue] = []
    for cl in cand_lines:
        try:
            cues, _ = split_engine.parse_tracklist(cl)
        except Exception:
            continue
        c = cues[0]
        if parsed_entries and c.start <= parsed_entries[-1].start:
            # Restart if a better longer sequence starts cleanly at 00:00
            if c.start <= 5.0 and len(parsed_entries) < 2:
                parsed_entries = [c]
            continue
        if duration_sec > 0 and c.start >= duration_sec:
            continue
        c.num = len(parsed_entries) + 1
        parsed_entries.append(c)

    if len(parsed_entries) < 2:
        return []

    out: list[dict[str, Any]] = []
    for i, c in enumerate(parsed_entries):
        end_val = c.end
        if end_val is None:
            end_val = parsed_entries[i + 1].start if i + 1 < len(parsed_entries) else (duration_sec if duration_sec > c.start else None)
        artist = c.artist or ""
        title = c.title
        if not artist and " - " in title:
            a_part, t_part = title.split(" - ", 1)
            artist, title = a_part.strip(), t_part.strip()
        out.append(
            {
                "num": i + 1,
                "title": title,
                "artist": artist,
                "start": round(c.start, 2),
                "end": round(end_val, 2) if end_val is not None else None,
                "start_str": _format_cue_ts(c.start),
                "end_str": _format_cue_ts(end_val) if end_val is not None else "",
                "raw_line": f"{_format_cue_ts(c.start)} {f'{artist} - ' if artist else ''}{title}",
            }
        )
    return out


def _cues_to_dicts(cues: list[split_engine.TrackCue], duration_sec: float = 0.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, c in enumerate(cues):
        end_val = c.end if c.end is not None else (cues[i + 1].start if i + 1 < len(cues) else (duration_sec or None))
        artist = c.artist or ""
        title = c.title
        if not artist and " - " in title:
            a_part, t_part = title.split(" - ", 1)
            artist, title = a_part.strip(), t_part.strip()
        out.append(
            {
                "num": i + 1,
                "title": title,
                "artist": artist,
                "start": round(c.start, 2),
                "end": round(end_val, 2) if end_val is not None else None,
                "start_str": _format_cue_ts(c.start),
                "end_str": _format_cue_ts(end_val) if end_val is not None else "",
                "raw_line": f"{_format_cue_ts(c.start)} {f'{artist} - ' if artist else ''}{title}",
            }
        )
    return out


def extract_timings(
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    local_path: str = "",
    description: str = "",
    duration_sec: float = 0.0,
) -> dict[str, Any]:
    """Detect tracklist / chapter timings from local chapters, YT/SC chapters, or description."""
    dur = float(duration_sec or 0.0)
    if local_path and Path(local_path).is_file():
        lp = Path(local_path)
        try:
            ainfo = split_engine.probe_audio(lp)
            dur = dur or ainfo.duration
            if len(ainfo.chapters) >= 2:
                cues = split_engine.cues_from_chapters(ainfo.chapters)
                items = _cues_to_dicts(cues, duration_sec=dur)
                return {
                    "source": "embedded_chapters",
                    "duration_sec": dur,
                    "timings": items,
                    "tracklist_text": "\n".join(x["raw_line"] for x in items),
                }
        except Exception:
            pass
        txt_sidecar = lp.with_suffix(".txt")
        if txt_sidecar.is_file() and not description:
            description = txt_sidecar.read_text(encoding="utf-8", errors="replace")

    if description:
        items = _extract_cues_from_description(description, duration_sec=dur)
        if items:
            return {
                "source": "description",
                "duration_sec": dur,
                "timings": items,
                "tracklist_text": "\n".join(x["raw_line"] for x in items),
            }

    target_url = source_url or (f"https://music.youtube.com/watch?v={video_id}" if video_id else "")
    if target_url and (source_kind in {"", "ytm", "yt", "sc", "bc"} or "youtube.com" in target_url or "soundcloud.com" in target_url):
        try:
            with yt_dlp.YoutubeDL(ytm_service.ytdlp_opts()) as ydl:
                info = ydl.extract_info(target_url, download=False)
            dur = dur or float(info.get("duration") or 0)
            chapters = info.get("chapters") or []
            if len(chapters) >= 2:
                cues = split_engine.cues_from_chapters(chapters)
                items = _cues_to_dicts(cues, duration_sec=dur)
                return {
                    "source": "remote_chapters",
                    "duration_sec": dur,
                    "timings": items,
                    "tracklist_text": "\n".join(x["raw_line"] for x in items),
                }
            desc = str(info.get("description") or "")
            items = _extract_cues_from_description(desc, duration_sec=dur)
            if items:
                return {
                    "source": "remote_description",
                    "duration_sec": dur,
                    "timings": items,
                    "tracklist_text": "\n".join(x["raw_line"] for x in items),
                }
        except Exception:
            pass

    return {"source": "none", "duration_sec": dur, "timings": [], "tracklist_text": ""}


# ---------------------------------------------------------------------------
# SoundCloud-Style Waveform Envelope Generator
# ---------------------------------------------------------------------------

def compute_waveform(
    track_id: str = "",
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    bars: int = 160,
) -> dict[str, Any]:
    """Compute normalized RMS/peak amplitude bars for waveform rendering and cache in SQLite."""
    tkey = lyrics_service.make_track_key(track_id, video_id, "", source_url or match_query)
    cached = db.get_cached_waveform(tkey)
    if cached and len(cached.get("peaks") or []) >= 32:
        return cached

    local = db.find_local_by_video_id(video_id) if video_id else None
    if local is None and track_id:
        local = db.get_track(track_id)
    if local is None and source_url:
        local = db.find_local_by_source_url(source_url)

    media_input = ""
    if local and local.get("local_path") and Path(local["local_path"]).is_file():
        media_input = local["local_path"]
    elif source_url and Path(source_url).is_file():
        media_input = source_url
    else:
        try:
            st = ytm_service.resolve_stream_target(
                video_id=video_id,
                source_url=source_url,
                source_kind=source_kind,
                match_query=match_query,
                duration_sec=duration_sec,
            )
            media_input = st.get("path") or st.get("url") or ""
        except Exception:
            media_input = ""

    if not media_input:
        return {"track_key": tkey, "peaks": [], "duration_sec": float(duration_sec or 0)}

    ffmpeg_bin = ytm_service._detect_ffmpeg() or "ffmpeg"
    # Sample at 1 kHz mono s16le (cap read to 45 min max if streaming) so decoding is sub-second
    cmd = [ffmpeg_bin, "-v", "error"]
    if not media_input.startswith("/"):
        cmd.extend(["-t", "900"])
    cmd.extend(["-i", media_input, "-vn", "-ac", "1", "-ar", "1000", "-f", "s16le", "-"])

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=18)
        raw = res.stdout
    except Exception:
        raw = b""

    n_samples = len(raw) // 2
    if n_samples < bars:
        return {"track_key": tkey, "peaks": [], "duration_sec": float(duration_sec or 0)}

    samples = struct.unpack(f"<{n_samples}h", raw[: n_samples * 2])
    step = max(1, n_samples // bars)
    raw_bars: list[float] = []
    for i in range(bars):
        lo = i * step
        hi = n_samples if i == bars - 1 else min(n_samples, lo + step)
        if lo >= hi:
            raw_bars.append(0.1)
            continue
        # Peak-weighted RMS gives punchy SoundCloud-style transient visibility
        seg = samples[lo:hi]
        peak = max(abs(x) for x in seg) / 32768.0
        raw_bars.append(peak)

    mx = max(raw_bars) or 1.0
    norm = [round(max(0.08, min(1.0, (v / mx) ** 0.85)), 3) for v in raw_bars]
    dur_est = float(duration_sec or (n_samples / 1000.0))
    db.upsert_waveform(tkey, norm, duration_sec=dur_est)
    return {"track_key": tkey, "peaks": norm, "duration_sec": dur_est}


# ---------------------------------------------------------------------------
# Split Album / Long Mix Exporter (wraps split_engine.py)
# ---------------------------------------------------------------------------

def split_download_job(
    job_id: str,
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "ytm",
    match_query: str = "",
    title: str = "Album",
    artist: str = "Unknown Artist",
    album: str = "",
    thumbnail_url: str = "",
    tracklist_text: str = "",
    snap: bool = True,
    split_artist: str = "",
    track_id: str = "",
) -> dict[str, Any]:
    """Download/locate single long audio file and split & tag all tracks into `<download_dir>/<Artist>/<Release>/`."""
    settings = config.load_settings()
    fmt = settings["audio_format"]
    quality = settings["audio_quality"]
    base_dir = Path(settings["download_dir"])

    rel_name = ytm_service._sanitize_fs(album or title or "Split Release")
    art_name = ytm_service._sanitize_fs(artist or "Unknown Artist")
    out_dir = base_dir / art_name / rel_name
    out_dir.mkdir(parents=True, exist_ok=True)

    db.upsert_job(
        {
            "job_id": job_id,
            "video_id": video_id,
            "source_url": source_url,
            "title": f"Split: {rel_name}",
            "artist": artist,
            "status": "downloading",
            "progress": 10.0,
            "message": "Fetching source audio for track splitting...",
        }
    )

    try:
        local = db.get_track(track_id) if track_id else None
        if local is None and video_id:
            local = db.find_local_by_video_id(video_id)
        if local is None and source_url:
            local = db.find_local_by_source_url(source_url)

        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            info_meta: dict[str, Any] = {}
            if local and local.get("local_path") and Path(local["local_path"]).is_file():
                src_file = Path(local["local_path"])
            elif source_url and Path(source_url).is_file():
                src_file = Path(source_url)
            else:
                dl_url = f"https://music.youtube.com/watch?v={video_id}" if video_id else source_url
                if source_kind in {"sp", "am"} and not video_id:
                    matched = ytm_service.resolve_spotify_match(match_query or f"{artist} - {title}")
                    dl_url = f"https://music.youtube.com/watch?v={matched['video_id']}" if matched["video_id"] else matched["source_url"]
                if not dl_url:
                    raise RuntimeError("No audio source URL or local file to split.")
                src_file, info_meta = ytm_service.download_audio_source(
                    dl_url,
                    td_path,
                    stem="full_source",
                    fmt_selector="bestaudio[protocol^=http][ext=m4a]/bestaudio[protocol^=http]/bestaudio/best",
                )
                if not thumbnail_url:
                    thumbnail_url = info_meta.get("thumbnail") or ""

            db.upsert_job(
                {
                    "job_id": job_id,
                    "video_id": video_id,
                    "source_url": source_url,
                    "title": f"Split: {rel_name}",
                    "artist": artist,
                    "status": "tagging",
                    "progress": 50.0,
                    "message": "Analyzing track timings & snapping silence gaps...",
                }
            )

            ainfo = split_engine.probe_audio(src_file)
            cue_meta: dict[str, str] = {}
            sa_mode = split_artist or None
            if tracklist_text.strip():
                cues, cue_meta = split_engine.parse_tracklist(tracklist_text, split_artist=sa_mode)
            elif len(ainfo.chapters) >= 2:
                cues = split_engine.cues_from_chapters(ainfo.chapters)
            elif info_meta.get("chapters") and len(info_meta["chapters"]) >= 2:
                cues = split_engine.cues_from_chapters(info_meta["chapters"])
            else:
                desc = str(info_meta.get("description") or "")
                extracted = _extract_cues_from_description(desc, duration_sec=ainfo.duration)
                if not extracted:
                    raise RuntimeError("No tracklist timings or embedded chapters found to split.")
                raw_txt = "\n".join(x["raw_line"] for x in extracted)
                cues, cue_meta = split_engine.parse_tracklist(raw_txt, split_artist=sa_mode)

            # Infer per-track artist if lines look like "Artist - Title"
            for c in cues:
                if not c.artist and " - " in c.title:
                    a_p, t_p = c.title.split(" - ", 1)
                    c.artist = a_p.strip()
                    c.title = t_p.strip()

            tracks = split_engine.resolve_tracklist_segments(
                input_path=src_file,
                cues=cues,
                duration=ainfo.duration,
                snap=snap,
                snap_window=5.0,
                explicit_noise_db=None,
                min_silence=0.6,
                gap_mode="trim",
                tail_pad=0.30,
                lead_pad=0.20,
            )

            cover_path: Path | None = None
            cover_bytes = ytm_service._fetch_bytes(thumbnail_url)
            if cover_bytes is None and local and local.get("local_path"):
                cov = media_tags.extract_cover_bytes(Path(local["local_path"]))
                cover_bytes = cov[0] if cov else None
            if cover_bytes:
                cover_path = td_path / "cover.jpg"
                cover_path.write_bytes(cover_bytes)

            out_ext, codec_args, is_copy = split_engine.resolve_output_spec(
                src_file, ainfo, fmt, quality, reencode=False
            )
            has_per_track_artists = any(t.artist and t.artist.lower() != artist.lower() for t in tracks)
            template = "{num:02d}. {artist} - {title}" if has_per_track_artists else "{num:02d}. {title}"

            seen_paths: set[Path] = set()
            outputs = [
                split_engine.build_output_path(out_dir, template, t, len(tracks), out_ext, seen_paths)
                for t in tracks
            ]

            workers = max(1, min(4, os.cpu_count() or 2, len(tracks)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                futs = [
                    pool.submit(
                        split_engine.export_track,
                        src_file,
                        out_p,
                        trk,
                        len(tracks),
                        codec_args,
                        is_copy,
                        out_ext,
                        album or cue_meta.get("album") or rel_name,
                        artist or cue_meta.get("artist"),
                        artist or cue_meta.get("artist"),
                        cue_meta.get("year"),
                        cue_meta.get("genre"),
                        cover_path,
                    )
                    for trk, out_p in zip(tracks, outputs)
                ]
                for fut in concurrent.futures.as_completed(futs):
                    fut.result()

            for trk, out_p in zip(tracks, outputs):
                tid = "local:" + hashlib.sha1(str(out_p.resolve()).encode("utf-8")).hexdigest()[:16]
                db.upsert_track(
                    {
                        "id": tid,
                        "video_id": "",
                        "source_url": "",
                        "source_kind": "local",
                        "title": trk.title,
                        "artist": trk.artist or artist or "Unknown Artist",
                        "album": album or rel_name,
                        "duration_sec": max(0.0, float((trk.end or 0.0) - trk.start)),
                        "thumbnail_url": thumbnail_url,
                        "local_path": str(out_p.resolve()),
                        "lrc_path": "",
                        "format": out_ext,
                        "source": "local",
                    }
                )

        db.upsert_job(
            {
                "job_id": job_id,
                "video_id": video_id,
                "source_url": source_url,
                "title": f"Split: {rel_name}",
                "artist": artist,
                "status": "done",
                "progress": 100.0,
                "message": f"Split {len(outputs)} tracks into {out_dir}",
                "output_path": str(out_dir),
            }
        )
        return {"output_dir": str(out_dir), "tracks_written": len(outputs)}
    except Exception as exc:
        db.upsert_job(
            {
                "job_id": job_id,
                "video_id": video_id,
                "source_url": source_url,
                "title": f"Split: {rel_name}",
                "artist": artist,
                "status": "error",
                "progress": 0.0,
                "message": str(exc),
            }
        )
        raise
