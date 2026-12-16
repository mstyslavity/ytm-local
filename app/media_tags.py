"""Audio metadata tagging, cover art extraction, and VLC-compatible lyrics embedding."""

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import APIC, ID3, ID3NoHeaderError, SYLT, TALB, TDRC, TIT2, TPE1, TRCK, USLT, Encoding
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

_LRC_LINE_RE = re.compile(r"((?:\[\d{1,3}:\d{2}(?:\.\d{1,3})?\])+)(.*)")
_LRC_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:\.(\d{1,3}))?\]")


def lrc_to_plain(lrc_text: str) -> str:
    """Strip LRC timestamp tags into readable plain lyrics."""
    out: list[str] = []
    for raw in lrc_text.splitlines():
        line = raw.strip()
        if not line:
            out.append("")
            continue
        if re.match(r"^\[(ti|ar|al|au|by|offset|re|ve|length):", line, re.IGNORECASE):
            continue
        cleaned = _LRC_TS_RE.sub("", line).strip()
        if cleaned:
            out.append(cleaned)
    return "\n".join(out).strip()


def _lrc_to_sylt_tuples(lrc_text: str) -> list[tuple[str, int]]:
    """Convert LRC text into [(line_text, time_ms), ...] for ID3 SYLT frames."""
    items: list[tuple[str, int]] = []
    for raw in lrc_text.splitlines():
        m = _LRC_LINE_RE.match(raw.strip())
        if not m:
            continue
        tags, text = m.group(1), m.group(2).strip()
        for tm in _LRC_TS_RE.finditer(tags):
            mm, ss, frac = int(tm.group(1)), int(tm.group(2)), tm.group(3) or "0"
            ms = round(float(f"0.{frac}") * 1000)
            items.append((text + "\n", (mm * 60 + ss) * 1000 + ms))
    items.sort(key=lambda x: x[1])
    return items


def _sylt_to_lrc(sylt_frame: SYLT) -> str:
    """Convert an ID3 SYLT frame back to standard LRC text."""
    lines: list[str] = []
    for text, ms in sorted(sylt_frame.text, key=lambda x: x[1]):
        total_cs = max(0, round(ms / 10))
        mm = total_cs // 6000
        ss = (total_cs % 6000) // 100
        cs = total_cs % 100
        lines.append(f"[{mm:02d}:{ss:02d}.{cs:02d}] {text.strip()}")
    return "\n".join(lines)


def _guess_image_mime(image_bytes: bytes) -> str:
    if image_bytes.startswith(b"\x89PNG"):
        return "image/png"
    return "image/jpeg"


def write_lrc_sidecar_file(audio_path: Path, lrc_text: str) -> Path:
    """Write a UTF-8 .lrc sidecar file adjacent to the audio track for VLC."""
    lrc_path = audio_path.with_suffix(".lrc")
    lrc_path.write_text(lrc_text.strip() + "\n", encoding="utf-8")
    return lrc_path


def write_tags_and_lyrics(
    audio_path: Path,
    title: str | None = None,
    artist: str | None = None,
    album: str | None = None,
    track_num: int | None = None,
    total_tracks: int | None = None,
    year: str | None = None,
    cover_bytes: bytes | None = None,
    lrc_text: str = "",
    plain_text: str = "",
    embed_lyrics: bool = True,
    write_lrc_sidecar: bool = True,
) -> Path | None:
    """Write audio container tags, cover art, embedded lyrics, and optional .lrc sidecar."""
    ext = audio_path.suffix.lower()
    effective_plain = plain_text or (lrc_to_plain(lrc_text) if lrc_text else "")
    effective_embed = lrc_text or effective_plain

    if ext in {".m4a", ".mp4"}:
        audio = MP4(str(audio_path))
        if audio.tags is None:
            audio.add_tags()
        if title:
            audio.tags["\xa9nam"] = [title]
        if artist:
            audio.tags["\xa9ART"] = [artist]
        if album:
            audio.tags["\xa9alb"] = [album]
        if year:
            audio.tags["\xa9day"] = [year]
        if track_num is not None:
            audio.tags["trkn"] = [(track_num, total_tracks or 0)]
        if cover_bytes:
            fmt = MP4Cover.FORMAT_PNG if cover_bytes.startswith(b"\x89PNG") else MP4Cover.FORMAT_JPEG
            audio.tags["covr"] = [MP4Cover(cover_bytes, imageformat=fmt)]
        if embed_lyrics and effective_embed:
            audio.tags["\xa9lyr"] = [effective_embed]
        audio.save()

    elif ext == ".mp3":
        try:
            tags = ID3(str(audio_path))
        except ID3NoHeaderError:
            tags = ID3()
        if title:
            tags.setall("TIT2", [TIT2(encoding=Encoding.UTF8, text=title)])
        if artist:
            tags.setall("TPE1", [TPE1(encoding=Encoding.UTF8, text=artist)])
        if album:
            tags.setall("TALB", [TALB(encoding=Encoding.UTF8, text=album)])
        if year:
            tags.setall("TDRC", [TDRC(encoding=Encoding.UTF8, text=year)])
        if track_num is not None:
            tr = f"{track_num}/{total_tracks}" if total_tracks else str(track_num)
            tags.setall("TRCK", [TRCK(encoding=Encoding.UTF8, text=tr)])
        if cover_bytes:
            tags.setall(
                "APIC",
                [
                    APIC(
                        encoding=Encoding.UTF8,
                        mime=_guess_image_mime(cover_bytes),
                        type=3,
                        desc="Cover",
                        data=cover_bytes,
                    )
                ],
            )
        if embed_lyrics and effective_plain:
            tags.setall(
                "USLT",
                [USLT(encoding=Encoding.UTF8, lang="eng", desc="", text=effective_plain)],
            )
        if embed_lyrics and lrc_text:
            sylt_items = _lrc_to_sylt_tuples(lrc_text)
            if sylt_items:
                tags.setall(
                    "SYLT",
                    [SYLT(encoding=Encoding.UTF8, lang="eng", format=2, type=1, desc="", text=sylt_items)],
                )
        tags.save(str(audio_path), v2_version=3)

    elif ext in {".opus", ".ogg", ".flac"}:
        if ext == ".flac":
            audio_ogg: Any = FLAC(str(audio_path))
        elif ext == ".opus":
            audio_ogg = OggOpus(str(audio_path))
        else:
            audio_ogg = OggVorbis(str(audio_path))

        if title:
            audio_ogg["title"] = [title]
        if artist:
            audio_ogg["artist"] = [artist]
        if album:
            audio_ogg["album"] = [album]
        if year:
            audio_ogg["date"] = [year]
        if track_num is not None:
            audio_ogg["tracknumber"] = [str(track_num)]
        if embed_lyrics and effective_embed:
            audio_ogg["lyrics"] = [effective_embed]
        if cover_bytes:
            pic = Picture()
            pic.type = 3
            pic.mime = _guess_image_mime(cover_bytes)
            pic.data = cover_bytes
            if ext == ".flac":
                audio_ogg.clear_pictures()
                audio_ogg.add_picture(pic)
            else:
                audio_ogg["metadata_block_picture"] = [
                    base64.b64encode(pic.write()).decode("ascii")
                ]
        audio_ogg.save()

    if write_lrc_sidecar and lrc_text.strip():
        return write_lrc_sidecar_file(audio_path, lrc_text)
    existing_lrc = audio_path.with_suffix(".lrc")
    return existing_lrc if existing_lrc.is_file() else None


def read_embedded_lyrics(audio_path: Path) -> tuple[str, bool]:
    """Read embedded synced/unsynced lyrics from a local audio file."""
    if not audio_path.is_file():
        return "", False
    ext = audio_path.suffix.lower()
    try:
        if ext in {".m4a", ".mp4"}:
            mp4 = MP4(str(audio_path))
            lyr = (mp4.tags or {}).get("\xa9lyr", [""])[0]
            return str(lyr), bool(_LRC_TS_RE.search(str(lyr)))
        if ext == ".mp3":
            id3 = ID3(str(audio_path))
            sylt_frames = id3.getall("SYLT")
            if sylt_frames:
                return _sylt_to_lrc(sylt_frames[0]), True
            uslt_frames = id3.getall("USLT")
            if uslt_frames:
                txt = str(uslt_frames[0].text)
                return txt, bool(_LRC_TS_RE.search(txt))
        if ext in {".flac", ".opus", ".ogg"}:
            f = mutagen.File(str(audio_path))
            if f and f.tags and "lyrics" in f.tags:
                txt = str(f.tags["lyrics"][0])
                return txt, bool(_LRC_TS_RE.search(txt))
    except Exception:
        pass
    return "", False


def read_local_metadata(audio_path: Path) -> dict[str, Any]:
    """Extract track metadata and duration from a local audio file."""
    info: dict[str, Any] = {
        "title": audio_path.stem,
        "artist": "Unknown Artist",
        "album": "",
        "duration_sec": 0.0,
        "format": audio_path.suffix.lstrip(".").lower(),
    }
    try:
        m = mutagen.File(str(audio_path), easy=True)
        if m is not None:
            if m.info and getattr(m.info, "length", None):
                info["duration_sec"] = float(m.info.length)
            if m.tags:
                info["title"] = str(m.tags.get("title", [info["title"]])[0])
                info["artist"] = str(m.tags.get("artist", [info["artist"]])[0])
                info["album"] = str(m.tags.get("album", [""])[0])
    except Exception:
        pass
    return info


def extract_cover_bytes(audio_path: Path) -> tuple[bytes, str] | None:
    """Extract embedded cover art bytes and MIME type from an audio file."""
    if not audio_path.is_file():
        return None
    ext = audio_path.suffix.lower()
    try:
        if ext in {".m4a", ".mp4"}:
            mp4 = MP4(str(audio_path))
            covr = (mp4.tags or {}).get("covr")
            if covr:
                raw = bytes(covr[0])
                return raw, _guess_image_mime(raw)
        elif ext == ".mp3":
            mp3 = MP3(str(audio_path))
            if mp3.tags:
                apics = mp3.tags.getall("APIC")
                if apics:
                    return apics[0].data, apics[0].mime or "image/jpeg"
        elif ext == ".flac":
            fl = FLAC(str(audio_path))
            if fl.pictures:
                return fl.pictures[0].data, fl.pictures[0].mime or "image/jpeg"
        elif ext in {".opus", ".ogg"}:
            f = mutagen.File(str(audio_path))
            if f and f.tags and "metadata_block_picture" in f.tags:
                pic = Picture(base64.b64decode(f.tags["metadata_block_picture"][0]))
                return pic.data, pic.mime or "image/jpeg"
    except Exception:
        return None
    return None
