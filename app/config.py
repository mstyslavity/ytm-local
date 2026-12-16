"""Configuration and persistent user settings."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATA_DIR = Path.home() / ".ytm_player"
DB_PATH = DATA_DIR / "library.db"
SETTINGS_PATH = DATA_DIR / "settings.json"
AUTH_HEADERS_PATH = DATA_DIR / "headers_auth.json"
APPLE_AUTH_PATH = DATA_DIR / "apple_auth.json"
STREAM_CACHE_DIR = DATA_DIR / "stream_cache"
MODELS_DIR = DATA_DIR / "models"
DEFAULT_DOWNLOAD_DIR = Path.home() / "Music" / "YTM_Library"

SUPPORTED_FORMATS = ("m4a", "mp3", "opus", "flac")
SUPPORTED_QUALITIES = ("128k", "192k", "256k", "320k")
LOCAL_AUDIO_EXTS = {".m4a", ".mp3", ".opus", ".ogg", ".flac", ".wav", ".aac"}

DEFAULT_SETTINGS: dict[str, Any] = {
    "download_dir": str(DEFAULT_DOWNLOAD_DIR),
    "dataset_dir": str(DEFAULT_DOWNLOAD_DIR),
    "extra_local_dirs": [],
    "audio_format": "m4a",
    "audio_quality": "256k",
    "write_lrc_sidecar": True,
    "embed_lyrics": True,
    "loudnorm_export": False,
}


def ensure_dirs() -> None:
    """Create application data, stream cache, model, and default download directories if missing."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STREAM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict[str, Any]:
    """Load persisted settings merged with defaults."""
    ensure_dirs()
    if not SETTINGS_PATH.is_file():
        save_settings(DEFAULT_SETTINGS)
        return dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in raw.items() if k in DEFAULT_SETTINGS})
        return merged
    except Exception:
        return dict(DEFAULT_SETTINGS)


def save_settings(updates: dict[str, Any]) -> dict[str, Any]:
    """Validate and save user settings."""
    ensure_dirs()
    current = dict(DEFAULT_SETTINGS)
    if SETTINGS_PATH.is_file():
        try:
            current.update(json.loads(SETTINGS_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    for k, v in updates.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "audio_format" and v not in SUPPORTED_FORMATS:
            raise ValueError(f"Unsupported format: {v}")
        if k == "audio_quality" and v not in SUPPORTED_QUALITIES:
            raise ValueError(f"Unsupported quality: {v}")
        if k == "download_dir":
            v = str(Path(str(v)).expanduser())
        if k == "dataset_dir":
            v = str(Path(str(v)).expanduser())
        if k == "extra_local_dirs":
            v = [str(Path(str(p)).expanduser()) for p in (v or []) if str(p).strip()]
        current[k] = v

    Path(current["download_dir"]).mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current
