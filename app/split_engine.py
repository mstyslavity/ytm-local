#!/usr/bin/env python3
"""Multipurpose audio/video album splitter using tracklists, chapters, or silence detection.

Requires `ffmpeg` and `ffprobe` on PATH; uses Python standard library only.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import dataclasses
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Sequence


@dataclasses.dataclass
class AudioInfo:
    """Metadata and stream parameters probed from the source media file."""

    duration: float
    codec_name: str
    sample_rate: int
    channels: int
    bit_rate: int | None
    tags: dict[str, str]
    chapters: list[dict]


@dataclasses.dataclass
class TrackCue:
    """Represents a parsed or detected track segment."""

    num: int
    title: str
    start: float
    end: float | None = None
    artist: str | None = None
    raw_cue: float | None = None
    snapped_gap: tuple[float, float] | None = None


CODEC_TO_EXT = {
    "aac": "m4a",
    "alac": "m4a",
    "mp3": "mp3",
    "mp2": "mp2",
    "flac": "flac",
    "opus": "opus",
    "vorbis": "ogg",
    "pcm_s16le": "wav",
    "pcm_s24le": "wav",
    "pcm_s32le": "wav",
    "pcm_f32le": "wav",
    "wmav2": "wma",
}

DIRECT_AUDIO_EXTS = {"m4a", "mp3", "flac", "opus", "ogg", "wav", "aac", "mka", "wma", "mp2"}

FORMAT_ENCODERS = {
    "m4a": ("aac", "256k"),
    "mp3": ("libmp3lame", "256k"),
    "flac": ("flac", None),
    "opus": ("libopus", "192k"),
    "ogg": ("libvorbis", "192k"),
    "wav": ("pcm_s16le", None),
}

NATIVE_COPY_CODECS = {
    "m4a": {"aac", "alac"},
    "mp3": {"mp3"},
    "flac": {"flac"},
    "opus": {"opus"},
    "ogg": {"vorbis", "opus"},
    "wav": {"pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le"},
    "aac": {"aac"},
    "mka": set(CODEC_TO_EXT.keys()),
}

AUTO_NOISE_THRESHOLDS = (-75.0, -60.0, -50.0, -40.0)


def _find_tool(name: str) -> str:
    for cand in (shutil.which(name), f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"):
        if cand and Path(cand).is_file():
            return cand
    return name


def check_dependencies() -> None:
    """Verify ffmpeg and ffprobe are installed."""
    for tool in ("ffmpeg", "ffprobe"):
        if not Path(_find_tool(tool)).is_file() and shutil.which(tool) is None:
            raise RuntimeError(f"Required tool `{tool}` was not found in PATH.")


def format_ts(seconds: float) -> str:
    """Format seconds as H:MM:SS.cc (or MM:SS.cc)."""
    seconds = max(0.0, seconds)
    total_ms = round(seconds * 100)
    cs = total_ms % 100
    total_s = total_ms // 100
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"
    return f"{m:02d}:{s:02d}.{cs:02d}"


def sanitize_filename(name: str) -> str:
    """Replace filesystem-unsafe characters while preserving readable Unicode."""
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " - ", name)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    return cleaned or "Track"


def probe_audio(input_path: Path) -> AudioInfo:
    """Probe duration, audio stream codec, format tags, and embedded chapters."""
    cmd = [
        _find_tool("ffprobe"),
        "-v",
        "error",
        "-show_format",
        "-show_streams",
        "-show_chapters",
        "-of",
        "json",
        str(input_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {input_path}: {res.stderr.strip()}")
    data = json.loads(res.stdout)
    streams = [s for s in data.get("streams", []) if s.get("codec_type") == "audio"]
    if not streams:
        raise RuntimeError(f"No audio stream found in {input_path}")
    audio = streams[0]
    fmt = data.get("format", {})
    dur_raw = audio.get("duration") or fmt.get("duration")
    if dur_raw is None:
        raise RuntimeError(f"Could not determine duration for {input_path}")
    br_raw = audio.get("bit_rate") or fmt.get("bit_rate")
    return AudioInfo(
        duration=float(dur_raw),
        codec_name=audio.get("codec_name", ""),
        sample_rate=int(audio.get("sample_rate") or 44100),
        channels=int(audio.get("channels") or 2),
        bit_rate=int(br_raw) if br_raw and str(br_raw).isdigit() else None,
        tags={k.lower(): v for k, v in (fmt.get("tags") or {}).items()},
        chapters=data.get("chapters", []),
    )


def parse_timestamp(ts: str) -> float:
    """Parse HH:MM:SS(.frac) or MM:SS(.frac) into float seconds."""
    parts = ts.strip().split(":")
    if len(parts) == 2:
        m, s = int(parts[0]), float(parts[1])
        if m < 0 or s < 0 or s >= 60:
            raise ValueError(f"Invalid timestamp: {ts!r}")
        return m * 60.0 + s
    if len(parts) == 3:
        h, m, s = int(parts[0]), int(parts[1]), float(parts[2])
        if h < 0 or m < 0 or m >= 60 or s < 0 or s >= 60:
            raise ValueError(f"Invalid timestamp: {ts!r}")
        return h * 3600.0 + m * 60.0 + s
    raise ValueError(f"Unsupported timestamp format: {ts!r}")


def parse_cue_sheet(text: str) -> tuple[list[TrackCue], dict[str, str]]:
    """Parse a standard .cue sheet into TrackCue entries and album metadata."""
    meta: dict[str, str] = {}
    tracks: list[TrackCue] = []
    cur_track: dict | None = None

    def unquote(val: str) -> str:
        val = val.strip()
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            return val[1:-1]
        return val

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith("TRACK "):
            if cur_track is not None and "start" in cur_track:
                tracks.append(
                    TrackCue(
                        num=cur_track["num"],
                        title=cur_track.get("title") or f"Track {cur_track['num']:02d}",
                        start=cur_track["start"],
                        artist=cur_track.get("artist"),
                        raw_cue=cur_track["start"],
                    )
                )
            m = re.match(r"TRACK\s+(\d+)", line, re.IGNORECASE)
            cur_track = {"num": int(m.group(1)) if m else len(tracks) + 1}
        elif upper.startswith("TITLE "):
            val = unquote(line[6:])
            if cur_track is None:
                meta["album"] = val
            else:
                cur_track["title"] = val
        elif upper.startswith("PERFORMER "):
            val = unquote(line[10:])
            if cur_track is None:
                meta["artist"] = val
            else:
                cur_track["artist"] = val
        elif upper.startswith("REM DATE "):
            meta["year"] = unquote(line[9:])
        elif upper.startswith("REM GENRE "):
            meta["genre"] = unquote(line[10:])
        elif upper.startswith("INDEX 01 ") and cur_track is not None:
            m = re.match(r"INDEX\s+01\s+(\d+):(\d{2}):(\d{2})", line, re.IGNORECASE)
            if m:
                mm, ss, ff = int(m.group(1)), int(m.group(2)), int(m.group(3))
                cur_track["start"] = mm * 60.0 + ss + ff / 75.0

    if cur_track is not None and "start" in cur_track:
        tracks.append(
            TrackCue(
                num=cur_track["num"],
                title=cur_track.get("title") or f"Track {cur_track['num']:02d}",
                start=cur_track["start"],
                artist=cur_track.get("artist"),
                raw_cue=cur_track["start"],
            )
        )
    return tracks, meta


_TS_PAT = r"\d{1,3}:\d{2}(?::\d{2})?(?:\.\d+)?"
_BRACKET_RANGE_RE = re.compile(
    rf"^\s*[\[\(]({_TS_PAT})\s*[-–—]\s*({_TS_PAT})[\]\)]\s*(.*)$"
)
_BARE_RANGE_RE = re.compile(
    rf"^\s*({_TS_PAT})\s*[-–—]\s*({_TS_PAT})(?:\s+|$)(.*)$"
)
_BRACKET_TS_RE = re.compile(rf"[\[\(]({_TS_PAT})[\]\)]")
_LEADING_TS_RE = re.compile(
    rf"^\s*(?:(\d{{1,3}})[\.\)]\s+)?({_TS_PAT})\s*(?:[-–—|]\s*)?(.*)$"
)
_TRAILING_TS_RE = re.compile(
    rf"^(.*?)(?:\s*[-–—|@]\s*|\s+)({_TS_PAT})\s*$"
)
_TRACK_NUM_RE = re.compile(r"^\s*(\d{1,3})\s*(?:[\.\)\]]+\s*|-\s+)(.+)$")


def _extract_track_number_and_title(text: str, default_num: int) -> tuple[int, str]:
    """Strip an optional leading track number such as '12. ' or '03 - '."""
    cleaned = text.strip()
    cleaned = re.sub(r"^[-–—|\s]+", "", cleaned).strip()
    m = _TRACK_NUM_RE.match(cleaned)
    if m:
        return int(m.group(1)), m.group(2).strip()
    return default_num, cleaned


def _split_title_artist(title: str, order: str | None) -> tuple[str, str | None]:
    """Optionally split 'Title - Artist' or 'Artist - Title' strings."""
    if not order or " - " not in title:
        return title, None
    if order == "title-artist":
        t, a = title.rsplit(" - ", 1)
        return t.strip(), a.strip()
    a, t = title.split(" - ", 1)
    return t.strip(), a.strip()


def parse_title_list(text: str, split_artist: str | None = None) -> list[tuple[int, str, str | None]]:
    """Parse a timestamp-free list of track titles for naming silence-detected segments."""
    items: list[tuple[int, str, str | None]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        num, raw_title = _extract_track_number_and_title(line, len(items) + 1)
        title, artist = _split_title_artist(raw_title or f"Track {num:02d}", split_artist)
        items.append((num, title, artist))
    return items


def parse_tracklist(
    text: str, split_artist: str | None = None
) -> tuple[list[TrackCue], dict[str, str]]:
    """Parse CUE sheets or freeform text tracklists into sorted TrackCue entries."""
    if re.search(r"^\s*TRACK\s+\d+\s+AUDIO", text, re.IGNORECASE | re.MULTILINE) and re.search(
        r"^\s*INDEX\s+01\s+", text, re.IGNORECASE | re.MULTILINE
    ):
        cues, meta = parse_cue_sheet(text)
        if not cues:
            raise ValueError("CUE sheet detected, but no TRACK / INDEX 01 entries were parsed.")
        return cues, meta

    cues: list[TrackCue] = []
    for lineno, raw_line in enumerate(text.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        start_s: str | None = None
        end_s: str | None = None
        rest = ""
        pre_num: int | None = None

        m_br_range = _BRACKET_RANGE_RE.match(line)
        m_bare_range = _BARE_RANGE_RE.match(line) if not m_br_range else None
        if m_br_range:
            start_s, end_s, rest = m_br_range.group(1), m_br_range.group(2), m_br_range.group(3)
        elif m_bare_range and parse_timestamp(m_bare_range.group(2)) > parse_timestamp(m_bare_range.group(1)):
            start_s, end_s, rest = m_bare_range.group(1), m_bare_range.group(2), m_bare_range.group(3)
        else:
            m_br = _BRACKET_TS_RE.search(line)
            if m_br:
                start_s = m_br.group(1)
                rest = (line[: m_br.start()] + " " + line[m_br.end() :]).strip()
            else:
                m_lead = _LEADING_TS_RE.match(line)
                if m_lead:
                    if m_lead.group(1):
                        pre_num = int(m_lead.group(1))
                    start_s = m_lead.group(2)
                    rest = m_lead.group(3)
                else:
                    m_trail = _TRAILING_TS_RE.match(line)
                    if m_trail:
                        rest, start_s = m_trail.group(1), m_trail.group(2)

        if start_s is None:
            raise ValueError(f"Line {lineno}: could not find a timestamp in {raw_line!r}")

        start_sec = parse_timestamp(start_s)
        end_sec = parse_timestamp(end_s) if end_s is not None else None
        if end_sec is not None and end_sec <= start_sec:
            raise ValueError(f"Line {lineno}: end timestamp {end_s!r} <= start {start_s!r}")

        default_num = pre_num if pre_num is not None else len(cues) + 1
        num, raw_title = _extract_track_number_and_title(rest, default_num)
        if not raw_title:
            raw_title = f"Track {num:02d}"
        title, artist = _split_title_artist(raw_title, split_artist)
        cues.append(
            TrackCue(
                num=num,
                title=title,
                start=start_sec,
                end=end_sec,
                artist=artist,
                raw_cue=start_sec,
            )
        )

    if not cues:
        raise ValueError("Tracklist contained no parseable track entries.")

    for i in range(1, len(cues)):
        if cues[i].start <= cues[i - 1].start:
            raise ValueError(
                f"Tracklist timestamps are not strictly increasing at track {cues[i].num} "
                f"({format_ts(cues[i].start)} <= {format_ts(cues[i - 1].start)})."
            )
    return cues, {}


def cues_from_chapters(chapters: Sequence[dict]) -> list[TrackCue]:
    """Convert ffprobe chapter entries to TrackCue objects."""
    cues: list[TrackCue] = []
    for idx, ch in enumerate(chapters, 1):
        start = float(ch["start_time"])
        end = float(ch["end_time"]) if ch.get("end_time") is not None else None
        tags = {k.lower(): v for k, v in (ch.get("tags") or {}).items()}
        title = tags.get("title") or f"Track {idx:02d}"
        cues.append(TrackCue(num=idx, title=title, start=start, end=end, raw_cue=start))
    return cues


def _analyze_local_window(
    input_path: Path, cue: float, window: float, duration: float
) -> tuple[float, list[float]]:
    """Decode [cue - window, cue + window] at 16kHz mono and compute 20ms peak dBFS."""
    win_start = max(0.0, cue - window)
    win_end = min(duration, cue + window)
    win_dur = max(0.1, win_end - win_start)

    pre_seek = max(0.0, win_start - 1.0)
    fine_seek = win_start - pre_seek
    cmd = [
        _find_tool("ffmpeg"),
        "-v",
        "error",
        "-ss",
        f"{pre_seek:.6f}",
        "-i",
        str(input_path),
        "-ss",
        f"{fine_seek:.6f}",
        "-t",
        f"{win_dur:.6f}",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "f32le",
        "-",
    ]
    raw = subprocess.check_output(cmd)
    step = 320  # 20ms at 16 kHz
    n_frames = len(raw) // (4 * step)
    if n_frames == 0:
        return win_start, []
    samples = struct.unpack(f"<{n_frames * step}f", raw[: n_frames * step * 4])
    dbs: list[float] = []
    for i in range(n_frames):
        chunk = samples[i * step : (i + 1) * step]
        peak = max(abs(x) for x in chunk)
        dbs.append(20.0 * math.log10(max(peak, 1e-9)))
    return win_start, dbs


def _find_silence_valley_near_cue(
    input_path: Path,
    cue: float,
    snap_window: float,
    duration: float,
    explicit_noise_db: float | None,
    min_silence: float,
) -> tuple[float, float] | None:
    """Locate the silence valley near a boundary cue using adaptive local peak analysis."""
    frame_sec = 0.02
    min_run_frames = max(3, int(round(min(min_silence, 0.35) / frame_sec)))
    window = snap_window

    for attempt in range(2):
        win_start, dbs = _analyze_local_window(input_path, cue, window, duration)
        if not dbs:
            return None
        floor_db = min(dbs)
        sorted_dbs = sorted(dbs)
        loud_db = sorted_dbs[min(len(sorted_dbs) - 1, int(0.85 * len(sorted_dbs)))]

        if explicit_noise_db is not None:
            thresh = explicit_noise_db
        else:
            if loud_db <= -60.0 and attempt == 0 and window < 12.0:
                window = 12.0
                continue
            has_dip = (floor_db <= -65.0) or (floor_db <= -42.0 and (loud_db - floor_db) >= 18.0)
            if not has_dip:
                return None
            if loud_db <= -55.0:
                thresh = -72.0
            else:
                thresh = min(loud_db - 15.0, max(floor_db + 12.0, -75.0))

        runs: list[tuple[float, float]] = []
        run_start: int | None = None
        for idx, db in enumerate(dbs):
            if db <= thresh:
                if run_start is None:
                    run_start = idx
            elif run_start is not None:
                if idx - run_start >= min_run_frames:
                    runs.append((win_start + run_start * frame_sec, win_start + idx * frame_sec))
                run_start = None
        if run_start is not None and (len(dbs) - run_start) >= min_run_frames:
            runs.append((win_start + run_start * frame_sec, win_start + len(dbs) * frame_sec))

        if not runs:
            return None

        best = min(
            runs,
            key=lambda r: (
                0.0 if r[0] <= cue <= r[1] else min(abs(cue - r[0]), abs(cue - r[1])),
                -(r[1] - r[0]),
            ),
        )
        # If valley touches window edge on an adaptive pass, widen once to capture full bounds.
        if (
            attempt == 0
            and window < 12.0
            and (best[0] <= win_start + 0.05 or best[1] >= min(duration, cue + window) - 0.05)
        ):
            window = 12.0
            continue
        return best
    return None


def _apply_gap_cut(
    s_start: float,
    s_end: float,
    gap_mode: str,
    tail_pad: float,
    lead_pad: float,
) -> tuple[float, float]:
    """Compute (prev_track_end, next_track_start) inside a silence interval."""
    if gap_mode == "mid":
        mid = (s_start + s_end) / 2.0
        return mid, mid
    if gap_mode == "keep":
        return s_end, s_end
    # "trim": preserve short fade tail on outgoing track and clean lead-in on incoming track.
    prev_end = min(s_end, s_start + tail_pad)
    next_start = max(s_start, s_end - lead_pad)
    if next_start < prev_end:
        mid = (s_start + s_end) / 2.0
        return mid, mid
    return prev_end, next_start


def resolve_tracklist_segments(
    input_path: Path,
    cues: list[TrackCue],
    duration: float,
    snap: bool,
    snap_window: float,
    explicit_noise_db: float | None,
    min_silence: float,
    gap_mode: str,
    tail_pad: float,
    lead_pad: float,
) -> list[TrackCue]:
    """Finalize track start/end times, optionally snapping interior boundaries to silence."""
    resolved = [dataclasses.replace(c) for c in cues]
    for i, trk in enumerate(resolved):
        if trk.start >= duration:
            raise ValueError(
                f"Track {trk.num} ({trk.title!r}) start {format_ts(trk.start)} "
                f"exceeds file duration {format_ts(duration)}."
            )
        if trk.end is None:
            trk.end = resolved[i + 1].start if i + 1 < len(resolved) else duration
        trk.end = min(trk.end, duration)

    if not snap:
        return resolved

    for i in range(1, len(resolved)):
        # Only snap contiguous boundaries (don't alter explicit custom non-contiguous ranges).
        if abs((resolved[i - 1].end or 0.0) - resolved[i].start) > 0.05:
            continue
        cue_time = resolved[i].start
        valley = _find_silence_valley_near_cue(
            input_path=input_path,
            cue=cue_time,
            snap_window=snap_window,
            duration=duration,
            explicit_noise_db=explicit_noise_db,
            min_silence=min_silence,
        )
        if valley is None:
            continue
        s_start, s_end = valley
        resolved[i].snapped_gap = valley
        if gap_mode == "keep":
            # Snapping with keep puts the contiguous split cleanly inside the silence.
            prev_end = max(s_start, min(s_end, cue_time))
            if not (s_start <= cue_time <= s_end):
                prev_end = (s_start + s_end) / 2.0
            next_start = prev_end
        else:
            prev_end, next_start = _apply_gap_cut(s_start, s_end, gap_mode, tail_pad, lead_pad)

        if prev_end > resolved[i - 1].start + 0.2 and (resolved[i].end or duration) > next_start + 0.2:
            resolved[i - 1].end = prev_end
            resolved[i].start = next_start

    return resolved


def _merge_silences(intervals: list[tuple[float, float]], merge_gap: float) -> list[tuple[float, float]]:
    """Merge silence intervals separated by less than merge_gap seconds."""
    if not intervals:
        return []
    merged = [intervals[0]]
    for s, e in intervals[1:]:
        prev_s, prev_e = merged[-1]
        if s - prev_e <= merge_gap:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return merged


def detect_silences_multipass(
    input_path: Path,
    duration: float,
    thresholds_db: Sequence[float],
    min_silence: float,
    merge_gap: float,
) -> dict[float, list[tuple[float, float]]]:
    """Run full-bandwidth ffmpeg silencedetect across one or more thresholds in a single decode."""
    if len(thresholds_db) == 1:
        db = thresholds_db[0]
        tag = "t0"
        cmd = [
            _find_tool("ffmpeg"),
            "-hide_banner",
            "-nostats",
            "-i",
            str(input_path),
            "-vn",
            "-af",
            f"silencedetect@{tag}=noise={db:.1f}dB:d={min_silence:.3f}",
            "-f",
            "null",
            "-",
        ]
        tag_map = {tag: db}
    else:
        n = len(thresholds_db)
        split_labels = "".join(f"[s{i}]" for i in range(n))
        branches = []
        maps = []
        tag_map = {}
        for i, db in enumerate(thresholds_db):
            tag = f"t{i}"
            tag_map[tag] = db
            branches.append(f"[s{i}]silencedetect@{tag}=noise={db:.1f}dB:d={min_silence:.3f}[o{i}]")
            maps.extend(["-map", f"[o{i}]", "-f", "null", "-"])
        filter_complex = f"asplit={n}{split_labels};" + ";".join(branches)
        cmd = [
            _find_tool("ffmpeg"),
            "-hide_banner",
            "-nostats",
            "-i",
            str(input_path),
            "-vn",
            "-filter_complex",
            filter_complex,
            *maps,
        ]

    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg silencedetect failed: {res.stderr.strip()}")

    raw_starts: dict[str, float | None] = {t: None for t in tag_map}
    events: dict[float, list[tuple[float, float]]] = {db: [] for db in thresholds_db}
    line_re = re.compile(
        r"\[silencedetect@(\w+)\s+@[^\]]+\]\s+(silence_start|silence_end):\s*([0-9.eE+-]+)"
    )

    for line in res.stderr.splitlines():
        m = line_re.search(line)
        if not m:
            continue
        tag, kind, val_str = m.group(1), m.group(2), m.group(3)
        if tag not in tag_map:
            continue
        val = float(val_str)
        db = tag_map[tag]
        if kind == "silence_start":
            raw_starts[tag] = val
        elif kind == "silence_end":
            st = raw_starts[tag]
            if st is None:
                st = 0.0
            events[db].append((max(0.0, st), min(duration, val)))
            raw_starts[tag] = None

    for tag, st in raw_starts.items():
        if st is not None and duration - st >= min_silence:
            events[tag_map[tag]].append((max(0.0, st), duration))

    return {db: _merge_silences(iv, merge_gap) for db, iv in events.items()}


def _build_tracks_from_silences(
    silences: list[tuple[float, float]],
    duration: float,
    min_track: float,
    gap_mode: str,
    tail_pad: float,
    lead_pad: float,
) -> list[TrackCue]:
    """Convert merged silence intervals into track segments while enforcing min_track."""
    lead_sil: tuple[float, float] | None = None
    trail_sil: tuple[float, float] | None = None
    interior: list[tuple[float, float]] = []

    for s, e in silences:
        if s <= 0.25:
            lead_sil = (s, e)
        elif e >= duration - 0.25:
            trail_sil = (s, e)
        else:
            interior.append((s, e))

    global_start = 0.0
    if lead_sil is not None and gap_mode == "trim":
        global_start = max(0.0, lead_sil[1] - lead_pad)

    global_end = duration
    if trail_sil is not None and gap_mode == "trim":
        global_end = min(duration, trail_sil[0] + tail_pad)

    # Greedily keep interior gaps that do not violate min_track; prefer longer silences on conflicts.
    kept: list[tuple[float, float]] = []
    for gap in interior:
        prev_edge = kept[-1][1] if kept else global_start
        if gap[0] - prev_edge < min_track:
            if kept and (gap[1] - gap[0]) > (kept[-1][1] - kept[-1][0]):
                # Replace weaker previous split if still >= min_track from the one before it.
                older_edge = kept[-2][1] if len(kept) >= 2 else global_start
                if gap[0] - older_edge >= min_track:
                    kept[-1] = gap
            continue
        if global_end - gap[1] < min_track:
            continue
        kept.append(gap)

    cues: list[TrackCue] = []
    cur_start = global_start
    for idx, (s_start, s_end) in enumerate(kept, 1):
        prev_end, next_start = _apply_gap_cut(
            s_start, s_end, "mid" if gap_mode == "keep" else gap_mode, tail_pad, lead_pad
        )
        cues.append(
            TrackCue(
                num=idx,
                title=f"Track {idx:02d}",
                start=cur_start,
                end=prev_end,
                snapped_gap=(s_start, s_end),
            )
        )
        cur_start = next_start

    last_num = len(cues) + 1
    cues.append(TrackCue(num=last_num, title=f"Track {last_num:02d}", start=cur_start, end=global_end))
    return cues


def detect_segments_by_silence(
    input_path: Path,
    duration: float,
    explicit_noise_db: float | None,
    min_silence: float,
    merge_gap: float,
    min_track: float,
    gap_mode: str,
    tail_pad: float,
    lead_pad: float,
) -> tuple[list[TrackCue], float]:
    """Detect track boundaries purely from audio silences."""
    thresholds = [explicit_noise_db] if explicit_noise_db is not None else list(AUTO_NOISE_THRESHOLDS)
    silence_map = detect_silences_multipass(
        input_path=input_path,
        duration=duration,
        thresholds_db=thresholds,
        min_silence=min_silence,
        merge_gap=merge_gap,
    )

    chosen_db = thresholds[-1]
    chosen_tracks: list[TrackCue] = []
    for db in thresholds:
        tracks = _build_tracks_from_silences(
            silences=silence_map[db],
            duration=duration,
            min_track=min_track,
            gap_mode=gap_mode,
            tail_pad=tail_pad,
            lead_pad=lead_pad,
        )
        chosen_db = db
        chosen_tracks = tracks
        if len(tracks) >= 2:
            break

    return chosen_tracks, chosen_db


def resolve_output_spec(
    input_path: Path, info: AudioInfo, fmt: str, bitrate: str | None, reencode: bool
) -> tuple[str, list[str], bool]:
    """Determine (output_extension, ffmpeg_codec_args, is_copy)."""
    in_ext = input_path.suffix.lstrip(".").lower()
    if fmt == "copy":
        if in_ext in DIRECT_AUDIO_EXTS:
            out_ext = in_ext
        else:
            out_ext = CODEC_TO_EXT.get(info.codec_name, "mka")
        return out_ext, ["-c:a", "copy"], True

    out_ext = fmt.lower()
    if not reencode and info.codec_name in NATIVE_COPY_CODECS.get(out_ext, set()):
        return out_ext, ["-c:a", "copy"], True

    encoder, default_br = FORMAT_ENCODERS[out_ext]
    args = ["-c:a", encoder]
    use_br = bitrate or default_br
    if use_br and out_ext not in {"flac", "wav"}:
        args.extend(["-b:a", use_br])
    return out_ext, args, False


def build_output_path(
    output_dir: Path,
    template: str,
    track: TrackCue,
    total_tracks: int,
    ext: str,
    seen_paths: set[Path],
) -> Path:
    """Render a sanitized unique output file path from the filename template."""
    rendered = template.format(
        num=track.num,
        total=total_tracks,
        title=sanitize_filename(track.title),
        artist=sanitize_filename(track.artist or ""),
    )
    stem = sanitize_filename(rendered)
    candidate = output_dir / f"{stem}.{ext}"
    counter = 2
    while candidate in seen_paths:
        candidate = output_dir / f"{stem} ({counter}).{ext}"
        counter += 1
    seen_paths.add(candidate)
    return candidate


def export_track(
    input_path: Path,
    output_path: Path,
    track: TrackCue,
    total_tracks: int,
    codec_args: list[str],
    is_copy: bool,
    out_ext: str,
    album: str | None,
    artist: str | None,
    album_artist: str | None,
    year: str | None,
    genre: str | None,
    cover_path: Path | None,
) -> Path:
    """Cut and tag a single track with ffmpeg."""
    assert track.end is not None
    dur = max(0.01, track.end - track.start)

    cmd = [_find_tool("ffmpeg"), "-y", "-v", "error"]
    if is_copy:
        cmd.extend(["-ss", f"{track.start:.6f}", "-i", str(input_path), "-t", f"{dur:.6f}"])
    else:
        # Frame-accurate dual seek for re-encoding.
        pre = max(0.0, track.start - 1.0)
        fine = track.start - pre
        cmd.extend(
            ["-ss", f"{pre:.6f}", "-i", str(input_path), "-ss", f"{fine:.6f}", "-t", f"{dur:.6f}"]
        )

    attach_cover = cover_path is not None and out_ext in {"m4a", "mp3", "flac"}
    if attach_cover:
        cmd.extend(["-i", str(cover_path), "-map", "0:a:0", "-map", "1:v:0", "-c:v", "copy"])
        cmd.extend(["-disposition:v:0", "attached_pic"])
    else:
        cmd.extend(["-map", "0:a:0", "-vn"])

    cmd.extend(codec_args)
    if is_copy:
        cmd.extend(["-avoid_negative_ts", "make_zero"])
    if out_ext in {"m4a", "mp4"}:
        cmd.extend(["-movflags", "+faststart"])
    elif out_ext == "mp3":
        cmd.extend(["-id3v2_version", "3"])

    effective_artist = track.artist or artist
    effective_album_artist = album_artist or (artist if track.artist and artist else None)
    tags = [
        ("title", track.title),
        ("track", f"{track.num}/{total_tracks}"),
        ("artist", effective_artist),
        ("album_artist", effective_album_artist),
        ("album", album),
        ("date", year),
        ("genre", genre),
    ]
    for k, v in tags:
        if v:
            cmd.extend(["-metadata", f"{k}={v}"])

    cmd.append(str(output_path))
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"ffmpeg failed on {output_path.name}: {res.stderr.strip()}")
    return output_path


def parse_noise_arg(raw: str) -> float | None:
    """Parse '--noise' such as 'auto', '-55', or '-55dB'."""
    val = raw.strip().lower()
    if val == "auto":
        return None
    val = val.removesuffix("db").strip()
    num = float(val)
    if num > 0:
        num = -num
    return num


def load_tracklist_text(spec: str) -> str:
    """Read tracklist from stdin ('-'), a file path, or inline multiline text."""
    if spec == "-":
        return sys.stdin.read()
    path = Path(spec).expanduser()
    if "\n" not in spec and path.is_file():
        return path.read_text(encoding="utf-8")
    if "\n" in spec or re.search(_TS_PAT, spec):
        return spec
    raise FileNotFoundError(f"Tracklist file not found: {spec}")


def print_plan(tracks: Sequence[TrackCue], outputs: Sequence[Path]) -> None:
    """Print a clean human-readable split plan table."""
    print(f"\n{'#':>3}  {'Start':>10}  {'End':>10}  {'Dur':>8}  {'Gap/Snap':>17}  Output")
    print("-" * 92)
    for t, out in zip(tracks, outputs):
        assert t.end is not None
        dur = t.end - t.start
        if t.snapped_gap:
            gap_str = f"{format_ts(t.snapped_gap[0])}..{format_ts(t.snapped_gap[1])}"
        elif t.raw_cue is not None and t.num > 1:
            gap_str = "exact cue"
        else:
            gap_str = "-"
        print(
            f"{t.num:3d}  {format_ts(t.start):>10}  {format_ts(t.end):>10}  "
            f"{format_ts(dur):>8}  {gap_str:>17}  {out.name}"
        )
    print()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Split single-file albums/OSTs/mixes by tracklist, embedded chapters, or silence."
    )
    p.add_argument("input", type=Path, help="Input audio or video file.")
    p.add_argument("-o", "--output", type=Path, help="Output directory (default: <input>_tracks).")
    p.add_argument(
        "-t",
        "--tracklist",
        help="Tracklist file (.txt/.cue), '-' for stdin, or inline tracklist text.",
    )
    p.add_argument(
        "--mode",
        choices=("auto", "tracklist", "chapters", "silence"),
        default="auto",
        help="Splitting strategy (default: auto).",
    )
    p.add_argument(
        "--noise",
        default="auto",
        help="Silence threshold in dB (e.g. -60dB) or 'auto' (default: auto).",
    )
    p.add_argument(
        "--min-silence",
        type=float,
        default=0.6,
        help="Minimum silence duration in seconds (default: 0.6).",
    )
    p.add_argument(
        "--merge-gap",
        type=float,
        default=0.5,
        help="Merge silence runs separated by <= this many seconds (default: 0.5).",
    )
    p.add_argument(
        "--min-track",
        type=float,
        default=15.0,
        help="Minimum track duration in silence mode in seconds (default: 15.0).",
    )
    p.add_argument(
        "--snap",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Snap tracklist/chapter cues to nearby silence valleys (default: on).",
    )
    p.add_argument(
        "--snap-window",
        type=float,
        default=5.0,
        help="Search radius (+/- seconds) around each cue when snapping (default: 5.0).",
    )
    p.add_argument(
        "--gap-mode",
        choices=("trim", "mid", "keep"),
        default="trim",
        help="How to cut inside silence gaps: trim dead silence, split at midpoint, or keep raw cues.",
    )
    p.add_argument(
        "--exact",
        action="store_true",
        help="Shorthand for --no-snap --gap-mode keep (use exact raw timestamps).",
    )
    p.add_argument(
        "--tail-pad",
        type=float,
        default=0.30,
        help="Trailing silence pad kept at track end in trim mode (default: 0.30s).",
    )
    p.add_argument(
        "--lead-pad",
        type=float,
        default=0.20,
        help="Leading silence pad kept at track start in trim mode (default: 0.20s).",
    )
    p.add_argument(
        "--format",
        choices=("copy", "m4a", "mp3", "flac", "opus", "ogg", "wav"),
        default="copy",
        help="Output audio format (default: copy stream losslessly).",
    )
    p.add_argument("--bitrate", help="Bitrate when transcoding lossy formats (e.g. 256k, 320k).")
    p.add_argument("--reencode", action="store_true", help="Force re-encoding even if codec matches.")
    p.add_argument("--album", help="Album tag for all output tracks.")
    p.add_argument("--artist", help="Default artist tag (also used as album_artist with per-track artists).")
    p.add_argument("--album-artist", help="Explicit album_artist tag.")
    p.add_argument("--year", help="Release year/date tag.")
    p.add_argument("--genre", help="Genre tag.")
    p.add_argument("--cover", type=Path, help="Optional cover image (.jpg/.png) to embed.")
    p.add_argument(
        "--split-artist",
        choices=("title-artist", "artist-title"),
        help="Parse 'Title - Artist' or 'Artist - Title' from tracklist titles.",
    )
    p.add_argument(
        "--template",
        default="{num:02d} - {title}",
        help="Filename template using {num}, {total}, {title}, {artist} (default: '{num:02d} - {title}').",
    )
    p.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=min(4, os.cpu_count() or 2),
        help="Parallel ffmpeg export workers (default: min(4, cpu_count)).",
    )
    p.add_argument("--dry-run", action="store_true", help="Print the split plan without writing files.")
    return p


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    check_dependencies()
    input_path = args.input.expanduser().resolve()
    if not input_path.is_file():
        parser.error(f"Input file not found: {input_path}")

    cover_path = args.cover.expanduser().resolve() if args.cover else None
    if cover_path is not None and not cover_path.is_file():
        parser.error(f"Cover file not found: {cover_path}")

    snap = False if args.exact else args.snap
    gap_mode = "keep" if args.exact else args.gap_mode
    explicit_noise_db = parse_noise_arg(args.noise)

    info = probe_audio(input_path)
    print(
        f"Source: {input_path.name} | {format_ts(info.duration)} | "
        f"{info.codec_name} {info.sample_rate}Hz {info.channels}ch"
    )

    mode = args.mode
    title_only_items: list[tuple[int, str, str | None]] | None = None
    tracklist_text: str | None = None
    if args.tracklist is not None:
        tracklist_text = load_tracklist_text(args.tracklist)

    if mode == "auto":
        if tracklist_text is not None:
            has_timestamps = bool(re.search(_TS_PAT, tracklist_text)) or (
                "INDEX 01" in tracklist_text.upper()
            )
            if has_timestamps:
                mode = "tracklist"
            else:
                title_only_items = parse_title_list(tracklist_text, split_artist=args.split_artist)
                mode = "silence"
        elif len(info.chapters) >= 2:
            mode = "chapters"
        else:
            mode = "silence"

    cue_meta: dict[str, str] = {}
    if mode == "tracklist":
        if tracklist_text is None:
            parser.error("--mode tracklist requires -t/--tracklist.")
        cues, cue_meta = parse_tracklist(tracklist_text, split_artist=args.split_artist)
        tracks = resolve_tracklist_segments(
            input_path=input_path,
            cues=cues,
            duration=info.duration,
            snap=snap,
            snap_window=args.snap_window,
            explicit_noise_db=explicit_noise_db,
            min_silence=args.min_silence,
            gap_mode=gap_mode,
            tail_pad=args.tail_pad,
            lead_pad=args.lead_pad,
        )
        print(f"Mode: tracklist ({len(tracks)} tracks, snap={'on' if snap else 'off'}, gap={gap_mode})")
    elif mode == "chapters":
        if not info.chapters:
            raise RuntimeError("No embedded chapters found in source file.")
        cues = cues_from_chapters(info.chapters)
        tracks = resolve_tracklist_segments(
            input_path=input_path,
            cues=cues,
            duration=info.duration,
            snap=snap,
            snap_window=args.snap_window,
            explicit_noise_db=explicit_noise_db,
            min_silence=args.min_silence,
            gap_mode=gap_mode,
            tail_pad=args.tail_pad,
            lead_pad=args.lead_pad,
        )
        print(f"Mode: embedded chapters ({len(tracks)} tracks, snap={'on' if snap else 'off'}, gap={gap_mode})")
    else:
        if title_only_items is None and tracklist_text is not None:
            title_only_items = parse_title_list(tracklist_text, split_artist=args.split_artist)
        tracks, used_db = detect_segments_by_silence(
            input_path=input_path,
            duration=info.duration,
            explicit_noise_db=explicit_noise_db,
            min_silence=args.min_silence,
            merge_gap=args.merge_gap,
            min_track=args.min_track,
            gap_mode=gap_mode,
            tail_pad=args.tail_pad,
            lead_pad=args.lead_pad,
        )
        if title_only_items:
            if len(title_only_items) != len(tracks):
                print(
                    f"Warning: {len(title_only_items)} title lines vs {len(tracks)} detected silence tracks; "
                    f"applying names to overlapping count.",
                    file=sys.stderr,
                )
            for trk, (t_num, t_title, t_artist) in zip(tracks, title_only_items):
                trk.num = t_num
                trk.title = t_title
                trk.artist = t_artist
        print(
            f"Mode: silence detection ({len(tracks)} tracks, threshold={used_db:.1f}dB, "
            f"min_silence={args.min_silence}s, min_track={args.min_track}s, gap={gap_mode})"
        )

    out_dir = (
        args.output.expanduser().resolve()
        if args.output
        else input_path.parent / f"{input_path.stem}_tracks"
    )
    out_ext, codec_args, is_copy = resolve_output_spec(
        input_path, info, args.format, args.bitrate, args.reencode
    )

    seen_paths: set[Path] = set()
    outputs = [
        build_output_path(out_dir, args.template, trk, len(tracks), out_ext, seen_paths)
        for trk in tracks
    ]
    print_plan(tracks, outputs)

    if args.dry_run:
        print("Dry run complete; no files written.")
        return 0

    out_dir.mkdir(parents=True, exist_ok=True)
    album = args.album or cue_meta.get("album") or info.tags.get("album")
    artist = args.artist or cue_meta.get("artist") or info.tags.get("artist")
    album_artist = args.album_artist or info.tags.get("album_artist")
    year = args.year or cue_meta.get("year") or info.tags.get("date")
    genre = args.genre or cue_meta.get("genre") or info.tags.get("genre")

    print(f"Exporting {len(tracks)} .{out_ext} files ({'stream copy' if is_copy else 'transcode'}) -> {out_dir}")
    workers = max(1, min(args.jobs, len(tracks)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                export_track,
                input_path,
                out_path,
                trk,
                len(tracks),
                codec_args,
                is_copy,
                out_ext,
                album,
                artist,
                album_artist,
                year,
                genre,
                cover_path,
            )
            for trk, out_path in zip(tracks, outputs)
        ]
        for fut in concurrent.futures.as_completed(futures):
            fut.result()

    print(f"Done: wrote {len(outputs)} tracks to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
