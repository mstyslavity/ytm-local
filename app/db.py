"""SQLite persistence for local library tracks, cached lyrics, and download jobs."""

from __future__ import annotations

import sqlite3
import threading
import time
from typing import Any

from .config import DB_PATH, ensure_dirs

_LOCK = threading.Lock()


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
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
