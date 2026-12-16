"""Local audio transcription via whisper.cpp (`whisper-cli`) or `mlx_audio` + HF Hub & macOS VRAM helpers."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import yt_dlp
from huggingface_hub import HfApi, hf_hub_url, scan_cache_dir
from huggingface_hub.constants import HF_HUB_CACHE

from . import config, db, ytm_service

_MLX_PYTHON: str | None = None
_MLX_CHECKED = False

_STT_MODEL_TYPES = {
    "whisper",
    "qwen3_asr",
    "qwen2_audio",
    "qwen3_forced_aligner",
    "parakeet",
    "moonshine",
    "sensevoice",
    "voxtral",
    "voxtral_realtime",
    "glmasr",
    "granite_speech",
    "vibevoice_asr",
    "canary",
    "cohere_asr",
    "fireredasr2",
    "fun_asr_nano",
    "lasr_ctc",
    "mega_asr",
    "mimo_v2_asr",
    "ming_v3_asr",
    "mms",
    "nemotron_asr",
    "wav2vec2",
    "hubert",
}

_STT_NAME_RE = re.compile(
    r"(whisper|[-_/]asr\b|\basr[-_/]|[-_/]stt\b|transcrib|parakeet|moonshine|sensevoice|"
    r"voxtral|granite[-_]speech|vibevoice|glmasr|cohere[-_]asr|forcedaligner|canary)",
    re.IGNORECASE,
)

_DL_LOCK = threading.Lock()
_DL_CANCEL_EVENT = threading.Event()
_DL_PROC: subprocess.Popen[str] | None = None
_DL_STATE: dict[str, Any] = {
    "status": "idle",  # idle | downloading | ready | canceled | error
    "engine": "",
    "repo_id": "",
    "filename": "",
    "model_id": "",
    "tmp_path": "",
    "existed_before": False,
    "message": "",
    "progress": 0.0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "updated_at": 0.0,
}


def _fmt_bytes(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return "?"
    gb = num_bytes / (1024**3)
    if gb >= 1.0:
        return f"{gb:.2f} GB"
    mb = num_bytes / (1024**2)
    return f"{mb:.0f} MB"


def _fmt_date(dt: Any) -> str:
    if not dt:
        return ""
    return str(dt)[:10]


def _iso_key(dt: Any) -> str:
    return str(dt) if dt else ""


def _stt_manifest_path() -> Path:
    return config.DATA_DIR / "stt_repos.json"


def _load_tracked_stt_repos() -> set[str]:
    p = _stt_manifest_path()
    if not p.is_file():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(x) for x in data if isinstance(x, str)}
    except Exception:
        pass
    return set()


def _record_tracked_stt_repo(repo_id: str) -> None:
    config.ensure_dirs()
    repos = _load_tracked_stt_repos()
    repos.add(repo_id)
    _stt_manifest_path().write_text(json.dumps(sorted(repos), indent=2), encoding="utf-8")


def _hf_cache_paths(repo_id: str) -> tuple[Path, Path]:
    hub_root = Path(HF_HUB_CACHE).resolve()
    folder_name = f"models--{repo_id.replace('/', '--')}"
    return hub_root / folder_name, hub_root / ".locks" / folder_name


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


def _read_sysctl_int(key: str) -> int:
    for sysctl_bin in ("/usr/sbin/sysctl", shutil.which("sysctl") or "sysctl"):
        try:
            res = subprocess.run([sysctl_bin, "-n", key], capture_output=True, text=True, timeout=3)
            if res.returncode == 0:
                return int(res.stdout.strip())
        except Exception:
            continue
    return 0


def get_vram_info() -> dict[str, Any]:
    """Read macOS unified memory size and current `iogpu.wired_limit_mb`."""
    if sys.platform != "darwin":
        return {
            "supported": False,
            "total_gb": 0,
            "total_mb": 0,
            "wired_limit_mb": 0,
            "wired_limit_gb": 0.0,
            "max_safe_gb": 0,
            "command_hint": "",
        }
    total_bytes = _read_sysctl_int("hw.memsize")
    total_mb = total_bytes // (1024 * 1024) if total_bytes > 0 else 0
    total_gb = round(total_bytes / (1024**3)) if total_bytes > 0 else 0
    limit_mb = _read_sysctl_int("iogpu.wired_limit_mb")
    max_safe_gb = max(0, total_gb - 1) if total_gb > 1 else 0
    return {
        "supported": True,
        "total_gb": total_gb,
        "total_mb": total_mb,
        "wired_limit_mb": limit_mb,
        "wired_limit_gb": round(limit_mb / 1024, 2) if limit_mb > 0 else 0.0,
        "max_safe_gb": max_safe_gb,
        "suggested_gb": max(4, round(total_gb * 0.72)) if total_gb >= 8 else max(0, total_gb - 2),
        "command_hint": f"sudo sysctl iogpu.wired_limit_mb={limit_mb}",
    }


def allocate_vram_gb(gb: float) -> dict[str, Any]:
    """Set macOS `iogpu.wired_limit_mb` cleanly using sudo -n or native macOS admin prompt."""
    if sys.platform != "darwin":
        raise RuntimeError("`sysctl iogpu.wired_limit_mb` is macOS Apple Silicon only.")

    info = get_vram_info()
    total_mb = info["total_mb"]
    if gb < 0:
        raise ValueError("RAM allocation cannot be negative (use 0 for OS default).")

    target_mb = int(round(gb * 1024))
    max_mb = max(0, total_mb - 1024) if total_mb else target_mb
    if target_mb > max_mb > 0:
        raise ValueError(
            f"Requested {gb:.1f} GB ({target_mb} MB) exceeds safe cap ({max_mb // 1024} GB / {info['total_gb']} GB total)."
        )

    cmd_str = f"/usr/sbin/sysctl iogpu.wired_limit_mb={target_mb}"
    res = subprocess.run(
        ["sudo", "-n", "/usr/sbin/sysctl", f"iogpu.wired_limit_mb={target_mb}"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if res.returncode != 0:
        osascript_bin = shutil.which("osascript") or "/usr/bin/osascript"
        if not Path(osascript_bin).is_file():
            raise PermissionError(f"Admin authorization required. Run in Terminal: sudo sysctl iogpu.wired_limit_mb={target_mb}")
        res2 = subprocess.run(
            [osascript_bin, "-e", f'do shell script "{cmd_str}" with administrator privileges'],
            capture_output=True,
            text=True,
            timeout=90,
        )
        if res2.returncode != 0:
            err_msg = res2.stderr.strip() or res2.stdout.strip() or "Authorization canceled."
            raise PermissionError(
                f"{err_msg} (Terminal alternative: sudo sysctl iogpu.wired_limit_mb={target_mb})"
            )

    updated = get_vram_info()
    updated["allocated_mb"] = target_mb
    updated["allocated_gb"] = round(target_mb / 1024, 2) if target_mb > 0 else 0.0
    return updated


def list_local_whisper_models() -> list[dict[str, str]]:
    """Return downloaded *.bin GGML models inside ~/.ytm_player/models."""
    config.ensure_dirs()
    out: list[dict[str, str]] = []
    for p in sorted(config.MODELS_DIR.rglob("*.bin")):
        if p.name.endswith(".part") or p.stat().st_size < 1_000_000:
            continue
        rel = p.relative_to(config.MODELS_DIR)
        out.append(
            {
                "id": str(p),
                "name": str(rel),
                "path": str(p),
                "size": _fmt_bytes(p.stat().st_size),
                "engine": "whisper_cpp",
            }
        )
    return out


def _detect_mlx_stt_arch(repo_id: str, snapshot_path: Path, tracked_repos: set[str]) -> tuple[bool, str]:
    """Determine if a cached HF repo or local folder is compatible with mlx_audio.stt."""
    arch_label = ""
    cfg_file = snapshot_path / "config.json"
    if cfg_file.is_file():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
            model_type = str(cfg.get("model_type") or "").lower()
            architectures = [str(a) for a in (cfg.get("architectures") or [])]
            arch_joined = " ".join(architectures).lower()
            if model_type in _STT_MODEL_TYPES:
                return True, model_type
            if any(k in arch_joined for k in ("whisper", "asr", "moonshine", "parakeet", "sensevoice", "voxtral", "wav2vec")):
                return True, architectures[0]
            arch_label = model_type or (architectures[0] if architectures else "")
            if repo_id not in tracked_repos and arch_label:
                return False, arch_label
        except Exception:
            pass

    if repo_id in tracked_repos:
        return True, arch_label or "stt"
    if _STT_NAME_RE.search(repo_id):
        return True, arch_label or "stt"
    return False, arch_label


def list_local_mlx_models() -> list[dict[str, str]]:
    """Return locally cached HuggingFace STT models + ~/.ytm_player/models/mlx folders."""
    out: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    tracked = _load_tracked_stt_repos()

    try:
        cache_info = scan_cache_dir()
        for repo in sorted(cache_info.repos, key=lambda r: r.repo_id.lower()):
            if repo.repo_type != "model" or not repo.revisions:
                continue
            latest_rev = max(repo.revisions, key=lambda rv: rv.last_modified)
            snap_path = Path(latest_rev.snapshot_path)
            if not snap_path.is_dir():
                continue
            is_stt, arch = _detect_mlx_stt_arch(repo.repo_id, snap_path, tracked)
            if not is_stt:
                continue
            seen_ids.add(repo.repo_id)
            out.append(
                {
                    "id": repo.repo_id,
                    "name": f"{repo.repo_id}" + (f" [{arch}]" if arch else ""),
                    "path": str(snap_path),
                    "size": _fmt_bytes(repo.size_on_disk),
                    "engine": "mlx_audio",
                }
            )
    except Exception:
        pass

    mlx_dir = config.MODELS_DIR / "mlx"
    if mlx_dir.is_dir():
        for p in sorted(mlx_dir.iterdir()):
            if not p.is_dir():
                continue
            repo_id = p.name.replace("__", "/")
            if repo_id in seen_ids:
                continue
            size_bytes = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            if size_bytes < 1_000_000:
                continue
            out.append(
                {
                    "id": str(p),
                    "name": repo_id,
                    "path": str(p),
                    "size": _fmt_bytes(size_bytes),
                    "engine": "mlx_audio",
                }
            )
    return out


def get_download_status() -> dict[str, Any]:
    with _DL_LOCK:
        return dict(_DL_STATE)


def get_transcribe_status() -> dict[str, Any]:
    """Report VRAM state, available local backends, per-backend models, and HF download state."""
    whisper_cli = _find_whisper_cli()
    mlx_py = _find_mlx_python()
    whisper_models = list_local_whisper_models()
    mlx_models = list_local_mlx_models()
    return {
        "whisper_cli": whisper_cli or "",
        "mlx_python": mlx_py or "",
        "vram": get_vram_info(),
        "whisper_models": whisper_models,
        "mlx_models": mlx_models,
        "available_models": whisper_models,
        "download_job": get_download_status(),
        "disclaimer": (
            "Local Only: Requires local model weights (GGML .bin or HF/MLX checkpoint) "
            "and dedicated RAM / Apple Unified Memory (VRAM). Runs on your hardware with zero cloud APIs."
        ),
    }


def _repo_bin_entries(api: HfApi, repo_id: str, name_filter: str = "") -> list[dict[str, Any]]:
    try:
        info = api.model_info(repo_id, files_metadata=True)
    except Exception:
        return []
    installed_names = {p["name"] for p in list_local_whisper_models()}
    items: list[dict[str, Any]] = []
    nf = name_filter.lower().strip()
    upd = _fmt_date(info.last_modified)
    cre = _fmt_date(info.created_at)
    for sib in info.siblings or []:
        rfile = sib.rfilename
        if not rfile.endswith(".bin"):
            continue
        low = rfile.lower()
        if "for-tests" in low or ("encoder" in low and not nf):
            continue
        if nf and nf not in low and nf not in repo_id.lower():
            continue
        dst_name = Path(rfile).name if repo_id == "ggerganov/whisper.cpp" else f"{repo_id.replace('/', '__')}__{Path(rfile).name}"
        sz = int(sib.size or 0)
        sub_parts = [_fmt_bytes(sz), repo_id]
        if upd:
            sub_parts.append(f"Upd {upd}")
        items.append(
            {
                "engine": "whisper_cpp",
                "repo_id": repo_id,
                "filename": rfile,
                "label": f"{Path(rfile).name}",
                "subtitle": " • ".join(sub_parts),
                "size": _fmt_bytes(sz),
                "size_bytes": sz,
                "downloads": int(info.downloads or 0),
                "trending_score": float(getattr(info, "trending_score", 0) or 0),
                "created_at": cre,
                "created_ts": _iso_key(info.created_at),
                "last_modified": upd,
                "modified_ts": _iso_key(info.last_modified),
                "installed": dst_name in installed_names or rfile in installed_names,
            }
        )
    return items


def _sort_hf_entries(entries: list[dict[str, Any]], sort_by: str) -> list[dict[str, Any]]:
    if sort_by == "size_desc":
        return sorted(entries, key=lambda x: (-int(x.get("size_bytes") or 0), -int(x.get("downloads") or 0)))
    if sort_by == "size_asc":
        return sorted(
            entries,
            key=lambda x: (
                0 if int(x.get("size_bytes") or 0) > 0 else 1,
                int(x.get("size_bytes") or 0),
                -int(x.get("downloads") or 0),
            ),
        )
    if sort_by == "last_modified":
        return sorted(entries, key=lambda x: x.get("modified_ts") or "", reverse=True)
    if sort_by == "created_at":
        return sorted(entries, key=lambda x: x.get("created_ts") or "", reverse=True)
    if sort_by == "trending":
        return sorted(entries, key=lambda x: (-float(x.get("trending_score") or 0), -int(x.get("downloads") or 0)))
    return sorted(entries, key=lambda x: (-int(x.get("downloads") or 0), -float(x.get("trending_score") or 0)))


def search_hf_models(
    query: str = "",
    engine: str = "whisper_cpp",
    sort_by: str = "downloads",
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Search HuggingFace Hub repos with exact sizes, dates, and flexible sorting per STT backend."""
    api = HfApi()
    q = query.strip()

    if engine == "whisper_cpp":
        results: list[dict[str, Any]] = []
        seen_keys: set[tuple[str, str]] = set()
        if "/" in q and " " not in q:
            for item in _repo_bin_entries(api, q):
                key = (item["repo_id"], item["filename"])
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append(item)
        else:
            for item in _repo_bin_entries(api, "ggerganov/whisper.cpp", name_filter=q):
                key = (item["repo_id"], item["filename"])
                if key not in seen_keys:
                    seen_keys.add(key)
                    results.append(item)
            if len(results) < limit and q:
                hf_sort = "lastModified" if sort_by == "last_modified" else ("createdAt" if sort_by == "created_at" else "downloads")
                try:
                    repos = list(api.list_models(search=f"{q} ggml whisper", sort=hf_sort, limit=5))
                except Exception:
                    repos = []
                for m in repos:
                    if m.id == "ggerganov/whisper.cpp":
                        continue
                    for item in _repo_bin_entries(api, m.id, name_filter=""):
                        key = (item["repo_id"], item["filename"])
                        if key not in seen_keys:
                            seen_keys.add(key)
                            results.append(item)
        return _sort_hf_entries(results, sort_by)[:limit]

    # engine == "mlx_audio"
    installed_ids = {m["id"] for m in list_local_mlx_models()}
    hf_sort_map = {
        "downloads": "downloads",
        "trending": "trendingScore",
        "last_modified": "lastModified",
        "created_at": "createdAt",
        "size_desc": "downloads",
        "size_asc": "downloads",
    }
    hf_sort = hf_sort_map.get(sort_by, "downloads")
    expand_fields = ["createdAt", "lastModified", "downloads", "pipeline_tag", "tags", "trendingScore"]

    raw_candidates: dict[str, tuple[Any, bool]] = {}
    if "/" in q and " " not in q:
        try:
            exact = api.model_info(q, files_metadata=True)
            raw_candidates[exact.id] = (exact, True)
        except Exception:
            pass

    candidate_limit = min(24, max(limit, 18))
    if not q:
        queries_to_run: list[tuple[str, str | None]] = [
            ("whisper", "mlx"),
            ("Qwen3-ASR", "mlx"),
            ("asr", "mlx"),
            ("parakeet", "mlx"),
        ]
    else:
        queries_to_run = [(q, "mlx"), (q, "automatic-speech-recognition"), (q, None)]

    for sq, flt in queries_to_run:
        try:
            for m in api.list_models(search=sq, filter=flt, sort=hf_sort, limit=candidate_limit, expand=expand_fields):
                rid = getattr(m, "id", "") or ""
                if not rid or rid in raw_candidates:
                    continue
                tags = list(getattr(m, "tags", None) or [])
                ptag = getattr(m, "pipeline_tag", "") or ""
                is_mlx = "mlx" in tags or "mlx" in rid.lower()
                is_asr = ptag == "automatic-speech-recognition" or bool(_STT_NAME_RE.search(rid))
                if not (is_mlx or is_asr):
                    continue
                raw_candidates[rid] = (m, flt is not None)
        except Exception:
            continue
        if len(raw_candidates) >= candidate_limit and q:
            break

    def _enrich_repo(pair: tuple[Any, bool]) -> dict[str, Any]:
        m, _ = pair
        rid = m.id
        tags = list(getattr(m, "tags", None) or [])
        ptag = getattr(m, "pipeline_tag", "") or ""
        is_mlx = "mlx" in tags or "mlx" in rid.lower()
        dl_count = int(getattr(m, "downloads", 0) or 0)
        trend_score = float(getattr(m, "trending_score", 0) or 0)
        created_at = getattr(m, "created_at", None)
        last_modified = getattr(m, "last_modified", None)

        sibs = getattr(m, "siblings", None) or []
        size_bytes = sum((s.size or 0) for s in sibs)
        if size_bytes <= 0:
            try:
                detail = api.model_info(rid, files_metadata=True)
                size_bytes = sum((s.size or 0) for s in (detail.siblings or []))
                if not created_at:
                    created_at = detail.created_at
                if not last_modified:
                    last_modified = detail.last_modified
                if not dl_count:
                    dl_count = int(detail.downloads or 0)
            except Exception:
                pass

        cre_s = _fmt_date(created_at)
        upd_s = _fmt_date(last_modified)
        badge = "MLX" if is_mlx else (ptag or "HF")
        sz_str = _fmt_bytes(size_bytes) if size_bytes > 0 else "? size"
        meta_parts = [sz_str, f"↓{dl_count:,}"]
        if upd_s:
            meta_parts.append(f"Upd {upd_s}")
        elif cre_s:
            meta_parts.append(f"New {cre_s}")
        meta_parts.append(badge)

        return {
            "engine": "mlx_audio",
            "repo_id": rid,
            "filename": "",
            "label": rid,
            "subtitle": " • ".join(meta_parts),
            "size": _fmt_bytes(size_bytes) if size_bytes > 0 else "",
            "size_bytes": int(size_bytes),
            "downloads": dl_count,
            "trending_score": trend_score,
            "created_at": cre_s,
            "created_ts": _iso_key(created_at),
            "last_modified": upd_s,
            "modified_ts": _iso_key(last_modified),
            "is_mlx": is_mlx,
            "installed": rid in installed_ids,
        }

    with ThreadPoolExecutor(max_workers=8) as pool:
        entries = list(pool.map(_enrich_repo, list(raw_candidates.values())[:candidate_limit]))

    # Keep exact `owner/repo` lookup pinned first when typed explicitly
    if "/" in q and " " not in q:
        exact_items = [e for e in entries if e["repo_id"].lower() == q.lower()]
        rest = _sort_hf_entries([e for e in entries if e["repo_id"].lower() != q.lower()], sort_by)
        return (exact_items + rest)[:limit]

    return _sort_hf_entries(entries, sort_by)[:limit]


def _set_dl_state(**kwargs: Any) -> dict[str, Any]:
    with _DL_LOCK:
        _DL_STATE.update(kwargs)
        _DL_STATE["updated_at"] = time.time()
        return dict(_DL_STATE)


def _cleanup_canceled_download(engine: str, repo_id: str, tmp_path: str, existed_before: bool) -> None:
    if tmp_path:
        p = Path(tmp_path)
        if p.is_file():
            p.unlink(missing_ok=True)
    if engine == "mlx_audio" and repo_id:
        repo_dir, lock_dir = _hf_cache_paths(repo_id)
        if lock_dir.exists():
            shutil.rmtree(lock_dir, ignore_errors=True)
        blobs_dir = repo_dir / "blobs"
        if blobs_dir.is_dir():
            for inc in blobs_dir.glob("*.incomplete"):
                inc.unlink(missing_ok=True)
        if not existed_before and repo_dir.is_dir():
            shutil.rmtree(repo_dir, ignore_errors=True)


def _download_worker(repo_id: str, engine: str, filename: str, existed_before: bool) -> None:
    global _DL_PROC
    try:
        if engine == "whisper_cpp":
            config.ensure_dirs()
            if not filename:
                raise ValueError("Specify a .bin filename to download for whisper.cpp.")
            dst_name = Path(filename).name if repo_id == "ggerganov/whisper.cpp" else f"{repo_id.replace('/', '__')}__{Path(filename).name}"
            dst = config.MODELS_DIR / dst_name
            if dst.is_file() and dst.stat().st_size > 1_000_000:
                _set_dl_state(
                    status="ready",
                    model_id=str(dst),
                    progress=100.0,
                    message=f"Already installed: {dst.name}",
                )
                return

            url = hf_hub_url(repo_id=repo_id, filename=filename)
            tmp = dst.with_suffix(".bin.part")
            _set_dl_state(tmp_path=str(tmp))
            done = 0
            try:
                with httpx.Client(timeout=httpx.Timeout(30.0, read=600.0), follow_redirects=True) as client:
                    with client.stream("GET", url) as resp:
                        resp.raise_for_status()
                        total = int(resp.headers.get("content-length") or 0)
                        _set_dl_state(total_bytes=total, message=f"Downloading {dst_name}...")
                        with tmp.open("wb") as fh:
                            last_upd = 0.0
                            for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                                if _DL_CANCEL_EVENT.is_set():
                                    raise InterruptedError("Download canceled by user.")
                                fh.write(chunk)
                                done += len(chunk)
                                now = time.time()
                                if now - last_upd >= 0.3:
                                    pct = round((done / total) * 100, 1) if total > 0 else 0.0
                                    _set_dl_state(
                                        downloaded_bytes=done,
                                        progress=pct,
                                        message=f"Downloading {dst_name}: {pct:.0f}% ({_fmt_bytes(done)} / {_fmt_bytes(total)})"
                                        if total
                                        else f"Downloading {dst_name}: {_fmt_bytes(done)}",
                                    )
                                    last_upd = now
                if _DL_CANCEL_EVENT.is_set():
                    raise InterruptedError("Download canceled by user.")
                shutil.move(str(tmp), str(dst))
            finally:
                if tmp.is_file():
                    tmp.unlink(missing_ok=True)
            _set_dl_state(
                status="ready",
                model_id=str(dst),
                downloaded_bytes=dst.stat().st_size,
                total_bytes=dst.stat().st_size,
                progress=100.0,
                message=f"Model ready: {dst.name} ({_fmt_bytes(dst.stat().st_size)})",
            )
            return

        # engine == "mlx_audio": spawn cancelable subprocess using HuggingFace snapshot_download
        repo_dir, _ = _hf_cache_paths(repo_id)
        proc = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; from huggingface_hub import snapshot_download; print(snapshot_download(repo_id=sys.argv[1]))",
                repo_id,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        with _DL_LOCK:
            _DL_PROC = proc

        while True:
            rc = proc.poll()
            if _DL_CANCEL_EVENT.is_set():
                raise InterruptedError("Download canceled by user.")
            if rc is not None:
                break
            cached_bytes = 0
            if repo_dir.is_dir():
                cached_bytes = sum(f.stat().st_size for f in repo_dir.rglob("*") if f.is_file())
            _set_dl_state(
                downloaded_bytes=cached_bytes,
                message=f"Downloading {repo_id}: {_fmt_bytes(cached_bytes)} in HF cache...",
            )
            time.sleep(0.45)

        out_text = proc.stdout.read().strip() if proc.stdout else ""
        if _DL_CANCEL_EVENT.is_set():
            raise InterruptedError("Download canceled by user.")
        if rc != 0:
            raise RuntimeError(out_text.splitlines()[-1] if out_text else f"snapshot_download exited with {rc}")

        _record_tracked_stt_repo(repo_id)
        _set_dl_state(
            status="ready",
            model_id=repo_id,
            progress=100.0,
            message=f"MLX model cached: {repo_id}",
        )
    except InterruptedError:
        _cleanup_canceled_download(engine, repo_id, _DL_STATE.get("tmp_path", ""), existed_before)
        _set_dl_state(status="canceled", message=f"Stopped & cleaned partial cache for {filename or repo_id}.")
    except Exception as exc:
        _set_dl_state(status="error", message=f"Download failed: {exc}")
    finally:
        with _DL_LOCK:
            _DL_PROC = None


def start_model_download(repo_id: str, engine: str = "whisper_cpp", filename: str = "") -> dict[str, Any]:
    """Start downloading an HF STT model (`.bin` for whisper_cpp or repo snapshot for mlx_audio) in the background."""
    repo_id = repo_id.strip()
    if not repo_id:
        raise ValueError("repo_id is required.")

    existed_before = False
    if engine == "mlx_audio":
        repo_dir, _ = _hf_cache_paths(repo_id)
        existed_before = (repo_dir / "snapshots").is_dir() and any((repo_dir / "snapshots").iterdir())

    with _DL_LOCK:
        if _DL_STATE.get("status") == "downloading":
            raise RuntimeError(f"Already downloading {_DL_STATE.get('repo_id') or _DL_STATE.get('filename')}. Click Stop first.")
        _DL_CANCEL_EVENT.clear()
        _DL_STATE.update(
            {
                "status": "downloading",
                "engine": engine,
                "repo_id": repo_id,
                "filename": filename,
                "model_id": "",
                "tmp_path": "",
                "existed_before": existed_before,
                "message": f"Starting download: {filename or repo_id}...",
                "progress": 0.0,
                "downloaded_bytes": 0,
                "total_bytes": 0,
                "updated_at": time.time(),
            }
        )
        snapshot_state = dict(_DL_STATE)
    th = threading.Thread(target=_download_worker, args=(repo_id, engine, filename, existed_before), daemon=True)
    th.start()
    return snapshot_state


def cancel_model_download() -> dict[str, Any]:
    """Stop active HF model download immediately and clean up incomplete cache/partial files."""
    with _DL_LOCK:
        proc = _DL_PROC
        eng = _DL_STATE.get("engine", "")
        repo_id = _DL_STATE.get("repo_id", "")
        tmp_path = _DL_STATE.get("tmp_path", "")
        existed_before = bool(_DL_STATE.get("existed_before", False))
        was_downloading = _DL_STATE.get("status") == "downloading"
        _DL_CANCEL_EVENT.set()

    if proc is not None and proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=1.5)
        except Exception:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    if was_downloading or tmp_path:
        _cleanup_canceled_download(eng, repo_id, tmp_path, existed_before)

    return _set_dl_state(
        status="canceled",
        message=f"Download stopped & partial files cleaned ({repo_id or 'idle'})." if was_downloading else "No active download.",
    )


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


def _resolve_mlx_model_arg(model_id_or_path: str) -> tuple[str, str]:
    """Resolve a local MLX model selector value to `(display_label, cli_model_path)`."""
    installed = list_local_mlx_models()
    if not model_id_or_path.strip():
        if not installed:
            raise FileNotFoundError(
                "No local MLX STT model found in HuggingFace cache. Search & download a model first."
            )
        return installed[0]["id"], installed[0]["path"]

    for item in installed:
        if model_id_or_path in (item["id"], item["path"]):
            return item["id"], item["path"]

    p = Path(model_id_or_path).expanduser()
    if p.exists():
        return p.name, str(p)
    raise FileNotFoundError(
        f"MLX model {model_id_or_path!r} is not downloaded locally. Download it from Search HF Repos first."
    )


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
            display_name, cli_model = _resolve_mlx_model_arg(model_path_or_id)
            out_prefix = td_path / "mlx_out"
            base_cmd = [
                mlx_py,
                "-m",
                "mlx_audio.stt.generate",
                "--model",
                cli_model,
                "--audio",
                str(audio_src),
                "--output-path",
                str(out_prefix),
            ]
            if language and language != "auto":
                base_cmd.extend(["--language", language])

            res = subprocess.run([*base_cmd, "--format", "srt"], capture_output=True, text=True)
            if res.returncode != 0:
                err_txt = res.stderr.strip() or res.stdout.strip()
                if "timestamps" in err_txt.lower() or "subtitle export" in err_txt.lower():
                    res2 = subprocess.run([*base_cmd, "--format", "txt"], capture_output=True, text=True)
                    if res2.returncode != 0:
                        raise RuntimeError(f"mlx_audio transcription failed: {res2.stderr.strip() or res2.stdout.strip()}")
                    txt_file = Path(f"{out_prefix}.txt")
                    if not txt_file.is_file():
                        candidates = list(td_path.glob("*.txt"))
                        txt_file = candidates[0] if candidates else txt_file
                    plain_text = txt_file.read_text(encoding="utf-8", errors="replace").strip() if txt_file.is_file() else ""
                    return {"engine": "mlx_audio", "model": display_name, "lrc_text": "", "plain_text": plain_text}
                raise RuntimeError(f"mlx_audio transcription failed: {err_txt}")

            srt_file = Path(f"{out_prefix}.srt")
            if not srt_file.is_file():
                candidates = list(td_path.glob("*.srt"))
                if not candidates:
                    raise RuntimeError("mlx_audio finished without producing .srt output.")
                srt_file = candidates[0]
            lrc_text, plain_text = _srt_to_lrc(srt_file.read_text(encoding="utf-8", errors="replace"))
            return {"engine": "mlx_audio", "model": display_name, "lrc_text": lrc_text, "plain_text": plain_text}

        # Default: whisper.cpp (`whisper-cli`)
        whisper_cli = _find_whisper_cli()
        if not whisper_cli:
            raise RuntimeError("whisper-cli not found on PATH.")
        model_file = Path(model_path_or_id).expanduser() if model_path_or_id.strip() else None
        if model_file is None or not model_file.is_file():
            installed = list_local_whisper_models()
            if not installed:
                raise FileNotFoundError(
                    "No GGML .bin model found in ~/.ytm_player/models. Download one from Search HF Repos first."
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
            "-m",
            str(model_file),
            "-l",
            language or "auto",
            "-olrc",
            "-otxt",
            "-np",
            "-of",
            str(out_prefix),
            "-f",
            str(wav_16k),
        ]
        wres = subprocess.run(wcmd, capture_output=True, text=True)
        if wres.returncode != 0:
            raise RuntimeError(f"whisper-cli failed: {wres.stderr.strip() or wres.stdout.strip()}")

        lrc_file = Path(f"{out_prefix}.lrc")
        txt_file = Path(f"{out_prefix}.txt")
        raw_lrc = lrc_file.read_text(encoding="utf-8", errors="replace") if lrc_file.is_file() else ""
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
