"""SQLite persistence for local library tracks, cached lyrics, and download jobs."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .config import DB_PATH, ensure_dirs

_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl_type: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_type}")


def init_db() -> None:
    """Create tables and run non-destructive column migrations if needed."""
    with _LOCK, _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tracks (
                id TEXT PRIMARY KEY,
                video_id TEXT DEFAULT '',
                source_url TEXT DEFAULT '',
                source_kind TEXT DEFAULT 'ytm',
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                album TEXT DEFAULT '',
                duration_sec REAL DEFAULT 0,
                thumbnail_url TEXT DEFAULT '',
                local_path TEXT DEFAULT '',
                lrc_path TEXT DEFAULT '',
                format TEXT DEFAULT '',
                source TEXT DEFAULT 'ytm',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS lyrics_cache (
                track_key TEXT PRIMARY KEY,
                lrc_text TEXT DEFAULT '',
                plain_text TEXT DEFAULT '',
                is_synced INTEGER DEFAULT 0,
                offset_ms INTEGER DEFAULT 0,
                source TEXT DEFAULT '',
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS download_jobs (
                job_id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL,
                source_url TEXT DEFAULT '',
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                status TEXT NOT NULL,
                progress REAL DEFAULT 0,
                message TEXT DEFAULT '',
                output_path TEXT DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlists (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id TEXT NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
                position INTEGER NOT NULL,
                track_json TEXT NOT NULL,
                added_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS favorites (
                id TEXT PRIMARY KEY,
                source_kind TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'artist',
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                subtitle TEXT DEFAULT '',
                thumbnail_url TEXT DEFAULT '',
                note TEXT DEFAULT '',
                created_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS waveform_cache (
                track_key TEXT PRIMARY KEY,
                peaks_json TEXT NOT NULL,
                duration_sec REAL DEFAULT 0,
                updated_at REAL NOT NULL
            );
            """
        )
        _ensure_column(conn, "tracks", "source_url", "TEXT DEFAULT ''")
        _ensure_column(conn, "tracks", "source_kind", "TEXT DEFAULT 'ytm'")
        _ensure_column(conn, "download_jobs", "source_url", "TEXT DEFAULT ''")


def upsert_track(track: dict[str, Any]) -> None:
    """Insert or update a track record."""
    now = time.time()
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO tracks (
                id, video_id, source_url, source_kind, title, artist, album, duration_sec,
                thumbnail_url, local_path, lrc_path, format, source, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                video_id=COALESCE(NULLIF(excluded.video_id, ''), tracks.video_id),
                source_url=COALESCE(NULLIF(excluded.source_url, ''), tracks.source_url),
                source_kind=COALESCE(NULLIF(excluded.source_kind, ''), tracks.source_kind),
                title=excluded.title,
                artist=excluded.artist,
                album=COALESCE(NULLIF(excluded.album, ''), tracks.album),
                duration_sec=CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE tracks.duration_sec END,
                thumbnail_url=COALESCE(NULLIF(excluded.thumbnail_url, ''), tracks.thumbnail_url),
                local_path=COALESCE(NULLIF(excluded.local_path, ''), tracks.local_path),
                lrc_path=excluded.lrc_path,
                format=COALESCE(NULLIF(excluded.format, ''), tracks.format),
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            (
                track["id"],
                track.get("video_id", ""),
                track.get("source_url", ""),
                track.get("source_kind", track.get("source", "ytm")),
                track["title"],
                track["artist"],
                track.get("album", ""),
                float(track.get("duration_sec") or 0),
                track.get("thumbnail_url", ""),
                track.get("local_path", ""),
                track.get("lrc_path", ""),
                track.get("format", ""),
                track.get("source", "ytm"),
                now,
                now,
            ),
        )


def list_local_tracks() -> list[dict[str, Any]]:
    """Return all tracks that have an existing local audio file."""
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM tracks WHERE local_path != '' ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_track(track_id: str) -> dict[str, Any] | None:
    """Fetch a single track by ID."""
    with _LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM tracks WHERE id = ?", (track_id,)).fetchone()
    return dict(row) if row else None


def find_local_by_video_id(video_id: str) -> dict[str, Any] | None:
    """Return track record matching video_id if downloaded locally."""
    if not video_id:
        return None
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tracks WHERE video_id = ? AND local_path != '' LIMIT 1",
            (video_id,),
        ).fetchone()
    return dict(row) if row else None


def find_local_by_source_url(source_url: str) -> dict[str, Any] | None:
    """Return track record matching source_url if downloaded locally."""
    if not source_url:
        return None
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "SELECT * FROM tracks WHERE source_url = ? AND local_path != '' LIMIT 1",
            (source_url,),
        ).fetchone()
    return dict(row) if row else None


def delete_track(track_id: str) -> None:
    """Remove a track row from SQLite."""
    with _LOCK, _connect() as conn:
        conn.execute("DELETE FROM tracks WHERE id = ?", (track_id,))


def get_cached_lyrics(track_key: str) -> dict[str, Any] | None:
    """Return cached lyrics entry for a track_key."""
    with _LOCK, _connect() as conn:
        row = conn.execute(
            "SELECT * FROM lyrics_cache WHERE track_key = ?", (track_key,)
        ).fetchone()
    return dict(row) if row else None


def upsert_cached_lyrics(
    track_key: str,
    lrc_text: str,
    plain_text: str,
    is_synced: bool,
    offset_ms: int,
    source: str,
) -> None:
    """Store or update cached lyrics for a track."""
    now = time.time()
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO lyrics_cache (track_key, lrc_text, plain_text, is_synced, offset_ms, source, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(track_key) DO UPDATE SET
                lrc_text=excluded.lrc_text,
                plain_text=excluded.plain_text,
                is_synced=excluded.is_synced,
                offset_ms=excluded.offset_ms,
                source=excluded.source,
                updated_at=excluded.updated_at
            """,
            (track_key, lrc_text, plain_text, 1 if is_synced else 0, int(offset_ms), source, now),
        )


def upsert_job(job: dict[str, Any]) -> None:
    """Create or update a download job entry."""
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO download_jobs (
                job_id, video_id, source_url, title, artist, status, progress, message, output_path, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(job_id) DO UPDATE SET
                status=excluded.status,
                progress=excluded.progress,
                message=excluded.message,
                output_path=COALESCE(NULLIF(excluded.output_path, ''), download_jobs.output_path)
            """,
            (
                job["job_id"],
                job.get("video_id", ""),
                job.get("source_url", ""),
                job["title"],
                job["artist"],
                job["status"],
                float(job.get("progress") or 0),
                job.get("message", ""),
                job.get("output_path", ""),
                float(job.get("created_at") or time.time()),
            ),
        )


def list_jobs(limit: int = 50) -> list[dict[str, Any]]:
    """Return recent download jobs."""
    with _LOCK, _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM download_jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def _enrich_playlist_track(conn: sqlite3.Connection, trk: dict[str, Any]) -> dict[str, Any]:
    """Refresh local_path / lrc_path / format for a saved playlist track from tracks table."""
    item = dict(trk)
    row = None
    if item.get("id"):
        row = conn.execute("SELECT local_path, lrc_path, format, duration_sec FROM tracks WHERE id = ?", (item["id"],)).fetchone()
    if row is None and item.get("video_id"):
        row = conn.execute("SELECT local_path, lrc_path, format, duration_sec FROM tracks WHERE video_id = ? AND local_path != '' LIMIT 1", (item["video_id"],)).fetchone()
    if row is None and item.get("source_url"):
        row = conn.execute("SELECT local_path, lrc_path, format, duration_sec FROM tracks WHERE source_url = ? AND local_path != '' LIMIT 1", (item["source_url"],)).fetchone()

    lp = row["local_path"] if row and row["local_path"] and Path(row["local_path"]).is_file() else ""
    if not lp and item.get("local_path") and Path(item["local_path"]).is_file():
        lp = item["local_path"]

    item["local_path"] = lp
    if lp:
        lrc_file = Path(lp).with_suffix(".lrc")
        item["lrc_path"] = str(lrc_file) if lrc_file.is_file() else (row["lrc_path"] if row else "")
        item["format"] = (row["format"] if row and row["format"] else Path(lp).suffix.lstrip(".").lower())
        if row and row["duration_sec"] and not item.get("duration_sec"):
            item["duration_sec"] = float(row["duration_sec"])
    else:
        item["lrc_path"] = ""
    return item


def list_saved_playlists() -> list[dict[str, Any]]:
    """Return summary cards for all saved mixed playlists."""
    with _LOCK, _connect() as conn:
        pls = conn.execute("SELECT * FROM playlists ORDER BY updated_at DESC").fetchall()
        out: list[dict[str, Any]] = []
        for pl in pls:
            items = conn.execute(
                "SELECT track_json FROM playlist_items WHERE playlist_id = ? ORDER BY position ASC",
                (pl["id"],),
            ).fetchall()
            sources: list[str] = []
            thumbs: list[str] = []
            for row in items:
                try:
                    t = json.loads(row["track_json"])
                except Exception:
                    continue
                sk = str(t.get("source_kind") or t.get("source") or "ytm")
                if sk not in sources:
                    sources.append(sk)
                th = t.get("thumbnail_url") or ""
                if th and len(thumbs) < 4 and th not in thumbs:
                    thumbs.append(th)
            out.append(
                {
                    "id": pl["id"],
                    "name": pl["name"],
                    "description": pl["description"],
                    "track_count": len(items),
                    "sources": sources,
                    "thumbs": thumbs,
                    "created_at": pl["created_at"],
                    "updated_at": pl["updated_at"],
                }
            )
        return out


def get_saved_playlist(playlist_id: str) -> dict[str, Any] | None:
    """Fetch a single saved mixed playlist with its ordered enriched tracks."""
    with _LOCK, _connect() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return None
        rows = conn.execute(
            "SELECT track_json FROM playlist_items WHERE playlist_id = ? ORDER BY position ASC",
            (playlist_id,),
        ).fetchall()
        tracks: list[dict[str, Any]] = []
        for r in rows:
            try:
                tracks.append(_enrich_playlist_track(conn, json.loads(r["track_json"])))
            except Exception:
                continue
        return {
            "id": pl["id"],
            "name": pl["name"],
            "description": pl["description"],
            "tracks": tracks,
            "created_at": pl["created_at"],
            "updated_at": pl["updated_at"],
        }


def create_saved_playlist(name: str, tracks: list[dict[str, Any]], description: str = "") -> dict[str, Any]:
    """Create a new saved mixed playlist and return it."""
    pid = "mix_" + uuid.uuid4().hex[:10]
    now = time.time()
    clean_name = name.strip() or "Mixed Playlist"
    with _LOCK, _connect() as conn:
        conn.execute(
            "INSERT INTO playlists (id, name, description, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (pid, clean_name, description.strip(), now, now),
        )
        for pos, trk in enumerate(tracks):
            conn.execute(
                "INSERT INTO playlist_items (playlist_id, position, track_json, added_at) VALUES (?, ?, ?, ?)",
                (pid, pos, json.dumps(trk, ensure_ascii=False), now),
            )
    return get_saved_playlist(pid) or {"id": pid, "name": clean_name, "tracks": tracks}


def update_saved_playlist(
    playlist_id: str,
    name: str | None = None,
    description: str | None = None,
    tracks: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Update playlist metadata and/or replace ordered track items."""
    now = time.time()
    with _LOCK, _connect() as conn:
        pl = conn.execute("SELECT * FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return None
        new_name = name.strip() if name is not None and name.strip() else pl["name"]
        new_desc = description.strip() if description is not None else pl["description"]
        conn.execute(
            "UPDATE playlists SET name = ?, description = ?, updated_at = ? WHERE id = ?",
            (new_name, new_desc, now, playlist_id),
        )
        if tracks is not None:
            conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
            for pos, trk in enumerate(tracks):
                conn.execute(
                    "INSERT INTO playlist_items (playlist_id, position, track_json, added_at) VALUES (?, ?, ?, ?)",
                    (playlist_id, pos, json.dumps(trk, ensure_ascii=False), now),
                )
    return get_saved_playlist(playlist_id)


def append_to_saved_playlist(playlist_id: str, tracks: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Append tracks to an existing saved mixed playlist."""
    now = time.time()
    with _LOCK, _connect() as conn:
        pl = conn.execute("SELECT id FROM playlists WHERE id = ?", (playlist_id,)).fetchone()
        if not pl:
            return None
        row = conn.execute(
            "SELECT COALESCE(MAX(position), -1) AS max_pos FROM playlist_items WHERE playlist_id = ?",
            (playlist_id,),
        ).fetchone()
        start_pos = int(row["max_pos"]) + 1
        for idx, trk in enumerate(tracks):
            conn.execute(
                "INSERT INTO playlist_items (playlist_id, position, track_json, added_at) VALUES (?, ?, ?, ?)",
                (playlist_id, start_pos + idx, json.dumps(trk, ensure_ascii=False), now),
            )
        conn.execute("UPDATE playlists SET updated_at = ? WHERE id = ?", (now, playlist_id))
    return get_saved_playlist(playlist_id)


def remove_from_saved_playlist(playlist_id: str, position: int) -> dict[str, Any] | None:
    """Remove track at `position` and compact remaining positions."""
    pl = get_saved_playlist(playlist_id)
    if not pl:
        return None
    tracks = pl["tracks"]
    if 0 <= position < len(tracks):
        tracks.pop(position)
    return update_saved_playlist(playlist_id, tracks=tracks)


def delete_saved_playlist(playlist_id: str) -> bool:
    """Delete a saved mixed playlist."""
    with _LOCK, _connect() as conn:
        cur = conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
    return cur.rowcount > 0


def make_favorite_id(source_kind: str, url_or_id: str) -> str:
    """Compute a stable canonical favorite key from platform + canonical profile ID/URL."""
    key = f"{(source_kind or 'ytm').strip().lower()}|{(url_or_id or '').strip()}"
    return "fav_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


def list_favorites(source_kind: str = "") -> list[dict[str, Any]]:
    """List followed artists, labels, channels, and profiles across all platforms."""
    with _LOCK, _connect() as conn:
        if source_kind and source_kind != "all":
            rows = conn.execute(
                "SELECT * FROM favorites WHERE source_kind = ? ORDER BY created_at DESC",
                (source_kind,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM favorites ORDER BY created_at DESC").fetchall()
    return [dict(r) for r in rows]


def is_favorite(source_kind: str = "", url_or_id: str = "", fav_id: str = "") -> dict[str, Any] | None:
    """Check whether a profile/artist/label is currently favorited."""
    fid = fav_id or make_favorite_id(source_kind, url_or_id)
    with _LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM favorites WHERE id = ?", (fid,)).fetchone()
        if row is None and url_or_id:
            row = conn.execute("SELECT * FROM favorites WHERE url = ?", (url_or_id.strip(),)).fetchone()
    return dict(row) if row else None


def upsert_favorite(item: dict[str, Any]) -> dict[str, Any]:
    """Follow / save a multi-platform artist, label, channel, or profile."""
    sk = str(item.get("source_kind") or "ytm").strip().lower()
    url = str(item.get("url") or item.get("id") or "").strip()
    if not url:
        raise ValueError("Favorite profile requires url or id.")
    fid = str(item.get("id") or "").strip()
    if not fid.startswith("fav_"):
        fid = make_favorite_id(sk, url)
    now = time.time()
    rec = {
        "id": fid,
        "source_kind": sk,
        "kind": str(item.get("kind") or "artist").strip(),
        "name": str(item.get("name") or url).strip(),
        "url": url,
        "subtitle": str(item.get("subtitle") or "").strip(),
        "thumbnail_url": str(item.get("thumbnail_url") or "").strip(),
        "note": str(item.get("note") or "").strip(),
        "created_at": now,
    }
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO favorites (id, source_kind, kind, name, url, subtitle, thumbnail_url, note, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                kind=excluded.kind,
                name=excluded.name,
                url=excluded.url,
                subtitle=COALESCE(NULLIF(excluded.subtitle, ''), favorites.subtitle),
                thumbnail_url=COALESCE(NULLIF(excluded.thumbnail_url, ''), favorites.thumbnail_url),
                note=CASE WHEN excluded.note != '' THEN excluded.note ELSE favorites.note END
            """,
            (
                rec["id"],
                rec["source_kind"],
                rec["kind"],
                rec["name"],
                rec["url"],
                rec["subtitle"],
                rec["thumbnail_url"],
                rec["note"],
                now,
            ),
        )
    return is_favorite(fav_id=fid) or rec


def delete_favorite(fav_id: str = "", source_kind: str = "", url_or_id: str = "") -> bool:
    """Unfollow / remove a favorite profile."""
    fid = fav_id if fav_id.startswith("fav_") else make_favorite_id(source_kind, url_or_id or fav_id)
    with _LOCK, _connect() as conn:
        cur = conn.execute("DELETE FROM favorites WHERE id = ?", (fid,))
        if cur.rowcount == 0 and url_or_id:
            cur = conn.execute("DELETE FROM favorites WHERE url = ?", (url_or_id.strip(),))
    return cur.rowcount > 0


def get_cached_waveform(track_key: str) -> dict[str, Any] | None:
    """Fetch cached waveform amplitude peaks for a track."""
    if not track_key:
        return None
    with _LOCK, _connect() as conn:
        row = conn.execute("SELECT * FROM waveform_cache WHERE track_key = ?", (track_key,)).fetchone()
    if not row:
        return None
    try:
        peaks = json.loads(row["peaks_json"])
    except Exception:
        return None
    return {"track_key": track_key, "peaks": peaks, "duration_sec": float(row["duration_sec"] or 0)}


def upsert_waveform(track_key: str, peaks: list[float], duration_sec: float = 0.0) -> None:
    """Persist computed waveform bars for fast subsequent renders."""
    if not track_key or not peaks:
        return
    with _LOCK, _connect() as conn:
        conn.execute(
            """
            INSERT INTO waveform_cache (track_key, peaks_json, duration_sec, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(track_key) DO UPDATE SET
                peaks_json=excluded.peaks_json,
                duration_sec=excluded.duration_sec,
                updated_at=excluded.updated_at
            """,
            (track_key, json.dumps(peaks), float(duration_sec or 0), time.time()),
        )
