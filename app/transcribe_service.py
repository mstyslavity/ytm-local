"""Optional local audio transcription via whisper.cpp (`whisper-cli`) or `mlx_audio`."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import httpx
import yt_dlp

from . import config, db, ytm_service

WHISPER_CPP_MODELS = {
    "tiny.en": ("ggml-tiny.en.bin", "~75 MB"),
    "base": ("ggml-base.bin", "~142 MB"),
    "small": ("ggml-small.bin", "~466 MB"),
    "large-v3-turbo": ("ggml-large-v3-turbo.bin", "~1.6 GB"),
}

_MLX_PYTHON: str | None = None
_MLX_CHECKED = False


def _find_whisper_cli() -> str | None:
    return shutil.which("whisper-cli") or (
        "/opt/homebrew/bin/whisper-cli" if Path("/opt/homebrew/bin/whisper-cli").is_file() else None
    )


def _find_mlx_python() -> str | None:
    global _MLX_PYTHON, _MLX_CHECKED
    if _MLX_CHECKED:
        return _MLX_PYTHON
    _MLX_CHECKED = True
    candidates = [
        shutil.which("python3"),
        "/Library/Frameworks/Python.framework/Versions/3.14/bin/python3",
        "/opt/homebrew/bin/python3",
    ]
    seen: set[str] = set()
    for py in candidates:
        if not py or py in seen or not Path(py).is_file():
            continue
        seen.add(py)
        try:
            res = subprocess.run(
                [py, "-c", "import mlx_audio.stt"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if res.returncode == 0:
                _MLX_PYTHON = py
                return py
        except Exception:
            continue
    return None


def list_local_whisper_models() -> list[dict[str, str]]:
    """Return downloaded ggml-*.bin models in ~/.ytm_player/models."""
    config.ensure_dirs()
    out: list[dict[str, str]] = []
    for p in sorted(config.MODELS_DIR.glob("ggml-*.bin")):
        size_mb = p.stat().st_size / (1024 * 1024)
        out.append({"name": p.name, "path": str(p), "size": f"{size_mb:.0f} MB"})
    return out


def get_transcribe_status() -> dict[str, Any]:
    """Report available local STT engines and downloaded models."""
    whisper_cli = _find_whisper_cli()
    mlx_py = _find_mlx_python()
    return {
        "whisper_cli": whisper_cli or "",
        "mlx_python": mlx_py or "",
        "available_models": list_local_whisper_models(),
        "downloadable_models": [
            {
                "key": k,
                "filename": fname,
                "size": sz,
                "installed": (config.MODELS_DIR / fname).is_file(),
            }
            for k, (fname, sz) in WHISPER_CPP_MODELS.items()
        ],
        "disclaimer": (
            "Local transcription only: requires a local model download (~75 MB - 1.6 GB) "
            "and dedicated RAM / Apple Unified Memory (Metal GPU)."
        ),
    }


def download_whisper_model(model_key: str) -> dict[str, Any]:
    """Download a ggml Whisper model from HuggingFace ggerganov/whisper.cpp."""
    if model_key not in WHISPER_CPP_MODELS:
        raise ValueError(f"Unknown model key {model_key!r}; choose from {list(WHISPER_CPP_MODELS)}")
    config.ensure_dirs()
    fname, sz = WHISPER_CPP_MODELS[model_key]
    dst = config.MODELS_DIR / fname
    if dst.is_file() and dst.stat().st_size > 1_000_000:
        return {"name": fname, "path": str(dst), "size": sz, "already_installed": True}

    url = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{fname}"
    tmp = dst.with_suffix(".bin.part")
    try:
        with httpx.Client(timeout=httpx.Timeout(30.0, read=300.0), follow_redirects=True) as client:
            with client.stream("GET", url) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as fh:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                        fh.write(chunk)
        shutil.move(str(tmp), str(dst))
    except Exception:
        if tmp.is_file():
            tmp.unlink(missing_ok=True)
        raise
    return {"name": fname, "path": str(dst), "size": sz, "already_installed": False}


def _srt_to_lrc(srt_text: str) -> tuple[str, str]:
    """Convert SRT subtitles into (lrc_text, plain_text)."""
    blocks = re.split(r"\r?\n\r?\n+", srt_text.strip())
    lrc_lines: list[str] = []
    plain_lines: list[str] = []
    ts_re = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->")
    for b in blocks:
        lines = [ln.strip() for ln in b.splitlines() if ln.strip()]
        if len(lines) < 2:
            continue
        m = ts_re.search(lines[0]) or ts_re.search(lines[1])
        if not m:
            continue
        ts_idx = 0 if ts_re.search(lines[0]) else 1
        text = " ".join(lines[ts_idx + 1 :]).strip()
        if not text:
            continue
        hh, mm, ss, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        total_mm = hh * 60 + mm
        cs = round(ms / 10)
        lrc_lines.append(f"[{total_mm:02d}:{ss:02d}.{cs:02d}] {text}")
        plain_lines.append(text)
    return "\n".join(lrc_lines), "\n".join(plain_lines)


def transcribe_audio(
    track_id: str = "",
    video_id: str = "",
    source_url: str = "",
    source_kind: str = "",
    match_query: str = "",
    duration_sec: float = 0.0,
    engine: str = "whisper_cpp",
    model_path_or_id: str = "",
    language: str = "auto",
) -> dict[str, Any]:
    """Transcribe a local or remote audio track using whisper-cli or mlx_audio."""
    local_row = db.get_track(track_id) if track_id else None
    local_path = local_row.get("local_path", "") if local_row else ""
    if not local_path and video_id:
        loc = db.find_local_by_video_id(video_id)
        if loc:
            local_path = loc["local_path"]

    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        if local_path and Path(local_path).is_file():
            audio_src = Path(local_path)
        else:
            dl_vid = video_id
            dl_url = f"https://music.youtube.com/watch?v={video_id}" if video_id else source_url
            if source_kind == "sp" and not video_id and match_query:
                matched = ytm_service.resolve_spotify_match(match_query, duration_sec)
                dl_vid = matched["video_id"]
                dl_url = f"https://music.youtube.com/watch?v={dl_vid}" if dl_vid else matched["source_url"]
            if not dl_url:
                raise ValueError("No local audio file or stream URL provided for transcription.")
            with yt_dlp.YoutubeDL(
                {
                    "quiet": True,
                    "no_warnings": True,
                    "format": "bestaudio/best",
                    "outtmpl": str(td_path / "src.%(ext)s"),
                }
            ) as ydl:
                ydl.extract_info(dl_url, download=True)
            files = [p for p in td_path.glob("src.*") if p.is_file()]
            if not files:
                raise RuntimeError("Could not download audio stream for transcription.")
            audio_src = files[0]

        if engine == "mlx_audio":
            mlx_py = _find_mlx_python()
            if not mlx_py:
                raise RuntimeError("mlx_audio.stt is not available on system python3.")
            mlx_model = model_path_or_id.strip() or "mlx-community/whisper-large-v3-turbo"
            out_prefix = td_path / "mlx_out"
            cmd = [
                mlx_py, "-m", "mlx_audio.stt.generate",
                "--model", mlx_model,
                "--audio", str(audio_src),
                "--output-path", str(out_prefix),
                "--format", "srt",
            ]
            if language and language != "auto":
                cmd.extend(["--language", language])
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"mlx_audio transcription failed: {res.stderr.strip() or res.stdout.strip()}")
            srt_file = Path(f"{out_prefix}.srt")
            if not srt_file.is_file():
                candidates = list(td_path.glob("*.srt"))
                if not candidates:
                    raise RuntimeError("mlx_audio finished without producing .srt output.")
                srt_file = candidates[0]
            lrc_text, plain_text = _srt_to_lrc(srt_file.read_text(encoding="utf-8", errors="replace"))
            return {"engine": "mlx_audio", "model": mlx_model, "lrc_text": lrc_text, "plain_text": plain_text}

        # Default: whisper.cpp (`whisper-cli`)
        whisper_cli = _find_whisper_cli()
        if not whisper_cli:
            raise RuntimeError("whisper-cli not found on PATH.")
        model_file = Path(model_path_or_id).expanduser() if model_path_or_id.strip() else None
        if model_file is None or not model_file.is_file():
            installed = list_local_whisper_models()
            if not installed:
                raise FileNotFoundError(
                    "No ggml Whisper model found in ~/.ytm_player/models. "
                    "Click 'Download Model' first or provide a local ggml-*.bin path."
                )
            model_file = Path(installed[0]["path"])

        wav_16k = td_path / "audio_16k.wav"
        ff = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(audio_src), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_16k)],
            capture_output=True,
            text=True,
        )
        if ff.returncode != 0:
            raise RuntimeError(f"ffmpeg WAV conversion failed: {ff.stderr.strip()}")

        out_prefix = td_path / "whisper_out"
        wcmd = [
            whisper_cli,
            "-m", str(model_file),
            "-l", language or "auto",
            "-olrc", "-otxt", "-np",
            "-of", str(out_prefix),
            "-f", str(wav_16k),
        ]
        wres = subprocess.run(wcmd, capture_output=True, text=True)
        if wres.returncode != 0:
            raise RuntimeError(f"whisper-cli failed: {wres.stderr.strip() or wres.stdout.strip()}")

        lrc_file = Path(f"{out_prefix}.lrc")
        txt_file = Path(f"{out_prefix}.txt")
        raw_lrc = lrc_file.read_text(encoding="utf-8", errors="replace") if lrc_file.is_file() else ""
        # Keep timed lines from whisper-cli .lrc cleanly
        clean_lrc = "\n".join(
            ln for ln in raw_lrc.splitlines() if re.match(r"^\[\d{2}:\d{2}\.\d{2}\]", ln.strip())
        )
        plain_text = txt_file.read_text(encoding="utf-8", errors="replace").strip() if txt_file.is_file() else ""
        return {
            "engine": "whisper_cpp",
            "model": model_file.name,
            "lrc_text": clean_lrc,
            "plain_text": plain_text,
        }
