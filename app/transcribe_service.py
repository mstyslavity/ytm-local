"""Local audio transcription via whisper.cpp (`whisper-cli`), `mlx_audio`, or HF `transformers` + VRAM helpers."""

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
try:
    from huggingface_hub import HfApi, hf_hub_url, scan_cache_dir
    from huggingface_hub.constants import HF_HUB_CACHE
except ImportError:  # Optional on mobile/Android builds
    HfApi = None  # type: ignore[assignment]
    hf_hub_url = None  # type: ignore[assignment]
    scan_cache_dir = None  # type: ignore[assignment]
    HF_HUB_CACHE = ""

from . import config, db, ytm_service

_PYTHON_BIN_CACHE: dict[str, str | None] = {}
_HF_ENGINES = frozenset({"mlx_audio", "transformers", "llama_cpp"})
_SNAPSHOT_ENGINES = frozenset({"mlx_audio", "transformers"})
_RUNNER_PATH = Path(__file__).resolve().with_name("hf_transcribe_runner.py")
_LLAMA_RUNNER_PATH = Path(__file__).resolve().with_name("llama_transcribe_runner.py")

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
    "cohere_asr_v2",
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

_TRANSFORMERS_AUDIO_MODEL_TYPES = _STT_MODEL_TYPES | {
    "higgs_audio_3",
    "higgs_audio_v2",
    "granite_speech5_ctc",
    "granite_speech_plus",
    "kyutai_speech_to_text",
    "moonshine_streaming",
    "parakeet_ctc",
    "parakeet_tdt",
    "qwen2_5_omni",
    "qwen3_omni_moe",
    "seamless_m4t",
    "seamless_m4t_v2",
    "speech_encoder_decoder",
    "speech_to_text",
    "speecht5",
    "unispeech",
    "unispeech_sat",
    "wav2vec2_bert",
    "wav2vec2_conformer",
    "wavlm",
}

_STT_NAME_RE = re.compile(
    r"(whisper|[-_/]asr\b|\basr[-_/]|[-_/]stt\b|transcrib|parakeet|moonshine|sensevoice|"
    r"voxtral|granite[-_]speech|vibevoice|glmasr|cohere[-_]asr|forcedaligner|canary|"
    r"higgs[-_]audio|qwen\d*[-_]audio|seamless[-_]m4t|wav2vec)",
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


DEFAULT_GUARDRAILS = False


def _fmt_bytes(num_bytes: int | float | None) -> str:
    if not num_bytes or num_bytes <= 0:
        return "?"
    gb = num_bytes / (1024**3)
    if gb >= 1.0:
        return f"{gb:.2f} GB"
    mb = num_bytes / (1024**2)
    return f"{mb:.0f} MB"


def _fmt_params(num_params: int | float | None) -> str:
    if not num_params or num_params <= 0:
        return ""
    n = float(num_params)
    if n >= 1e9:
        return f"{n / 1e9:.2f}B params"
    if n >= 1e6:
        return f"{n / 1e6:.0f}M params"
    return f"{int(n):,} params"


_DTYPE_BYTES = {
    "F64": 8.0,
    "I64": 8.0,
    "F32": 4.0,
    "I32": 4.0,
    "BF16": 2.0,
    "F16": 2.0,
    "I16": 2.0,
    "F8_E4M3": 1.0,
    "F8_E5M2": 1.0,
    "U8": 1.0,
    "I8": 1.0,
    "Q8_0": 1.0,
    "Q4_0": 0.5,
    "Q4_1": 0.5,
    "NF4": 0.5,
}


def _estimate_safetensors_meta(model_obj: Any) -> tuple[int, int]:
    """Return `(total_params, estimated_bytes)` from HF `expand=['safetensors']` info."""
    st = getattr(model_obj, "safetensors", None)
    if not st:
        return 0, 0
    total_params = int(getattr(st, "total", 0) or 0)
    params_map = getattr(st, "parameters", None) or {}
    est_bytes = 0
    if isinstance(params_map, dict) and params_map:
        if total_params <= 0:
            total_params = sum(int(v or 0) for v in params_map.values())
        est_bytes = int(sum(int(cnt or 0) * _DTYPE_BYTES.get(str(dt).upper(), 2.0) for dt, cnt in params_map.items()))
    elif total_params > 0:
        est_bytes = total_params * 2
    return total_params, est_bytes


def _fmt_date(dt: Any) -> str:
    if not dt:
        return ""
    return str(dt)[:10]


def _iso_key(dt: Any) -> str:
    return str(dt) if dt else ""


def _stt_manifest_path() -> Path:
    return config.DATA_DIR / "stt_repos.json"


def _load_tracked_stt_manifest() -> dict[str, set[str]]:
    """Load engine-scoped tracked HF repos, migrating legacy list manifests cleanly."""
    out: dict[str, set[str]] = {"mlx_audio": set(), "transformers": set(), "llama_cpp": set(), "_legacy": set()}
    p = _stt_manifest_path()
    if not p.is_file():
        return out
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            out["_legacy"] = {str(x) for x in data if isinstance(x, str)}
        elif isinstance(data, dict):
            for key in ("mlx_audio", "transformers", "llama_cpp"):
                vals = data.get(key)
                if isinstance(vals, list):
                    out[key] = {str(x) for x in vals if isinstance(x, str)}
    except Exception:
        pass
    return out


def _load_tracked_stt_repos(engine: str | None = None) -> set[str]:
    manifest = _load_tracked_stt_manifest()
    if engine in ("mlx_audio", "transformers", "llama_cpp"):
        return manifest[engine] | manifest["_legacy"]
    return manifest["mlx_audio"] | manifest["transformers"] | manifest["llama_cpp"] | manifest["_legacy"]


def _record_tracked_stt_repo(repo_id: str, engine: str = "mlx_audio") -> None:
    config.ensure_dirs()
    manifest = _load_tracked_stt_manifest()
    bucket = engine if engine in ("mlx_audio", "transformers", "llama_cpp") else "mlx_audio"
    for legacy_id in manifest["_legacy"]:
        if "gguf" in legacy_id.lower():
            target = "llama_cpp"
        elif "mlx" in legacy_id.lower():
            target = "mlx_audio"
        else:
            target = "transformers"
        manifest[target].add(legacy_id)
    manifest[bucket].add(repo_id)
    payload = {
        "mlx_audio": sorted(manifest["mlx_audio"]),
        "transformers": sorted(manifest["transformers"]),
        "llama_cpp": sorted(manifest["llama_cpp"]),
    }
    _stt_manifest_path().write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _hf_cache_paths(repo_id: str) -> tuple[Path, Path]:
    hub_root = Path(HF_HUB_CACHE).resolve()
    folder_name = f"models--{repo_id.replace('/', '--')}"
    return hub_root / folder_name, hub_root / ".locks" / folder_name


def _find_whisper_cli() -> str | None:
    return shutil.which("whisper-cli") or (
        "/opt/homebrew/bin/whisper-cli" if Path("/opt/homebrew/bin/whisper-cli").is_file() else None
    )


def _find_llama_server() -> str | None:
    """Locate a Metal-enabled `llama-server` binary (app bundle -> ~/.ytm_player -> LM Studio -> Homebrew)."""
    candidates: list[Path] = []
    # 1. Bundled inside macOS .app Resources/llama_metal
    try:
        app_root_parent = Path(__file__).resolve().parents[2]  # Resources when Resources/backend/app/...
        candidates.append(app_root_parent / "llama_metal" / "llama-server")
    except Exception:
        pass
    try:
        exe_parent = Path(sys.executable).resolve().parents[1]  # e.g. Resources/python/bin/python3 -> Resources
        candidates.append(exe_parent / "llama_metal" / "llama-server")
        candidates.append(exe_parent.parent / "llama_metal" / "llama-server")
    except Exception:
        pass

    # 2. Local app-managed copy copied from LM Studio Metal backend
    candidates.append(config.DATA_DIR / "bin" / "llama_metal" / "llama-server")

    # 3. Direct LM Studio Metal backend folders (newest version first)
    lms_backends = Path.home() / ".lmstudio" / "extensions" / "backends"
    if lms_backends.is_dir():
        def _ver_key(p: Path) -> tuple[int, ...]:
            nums = re.findall(r"\d+", p.name)
            return tuple(int(x) for x in nums) if nums else (0,)
        lms_dirs = sorted(
            [d for d in lms_backends.glob("llama.cpp-mac-arm64-apple-metal-*") if d.is_dir()],
            key=_ver_key,
            reverse=True,
        )
        for d in lms_dirs:
            candidates.append(d / "llama-server")

    # 4. System PATH / Homebrew fallback
    which_srv = shutil.which("llama-server")
    if which_srv:
        candidates.append(Path(which_srv))
    candidates.append(Path("/opt/homebrew/bin/llama-server"))

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
        except Exception:
            continue
    return None


def _find_python_with_import(import_stmt: str) -> str | None:
    """Locate a Python interpreter capable of importing the given module(s)."""
    if import_stmt in _PYTHON_BIN_CACHE:
        return _PYTHON_BIN_CACHE[import_stmt]
    candidates = [
        sys.executable,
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
                [py, "-c", import_stmt],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if res.returncode == 0:
                _PYTHON_BIN_CACHE[import_stmt] = py
                return py
        except Exception:
            continue
    _PYTHON_BIN_CACHE[import_stmt] = None
    return None


def _find_mlx_python() -> str | None:
    return _find_python_with_import("import mlx_audio.stt")


def _find_transformers_python() -> str | None:
    return _find_python_with_import("import transformers, torch")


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


def _read_snapshot_meta(snap_path: Path) -> tuple[dict[str, Any], dict[str, bool]]:
    """Inspect a local HuggingFace snapshot directory for config and weight layout."""
    cfg: dict[str, Any] = {}
    cfg_file = snap_path / "config.json"
    if cfg_file.is_file():
        try:
            cfg = json.loads(cfg_file.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            cfg = {}

    files = [p.name for p in snap_path.iterdir() if p.is_file()]
    has_torch = any(
        name.endswith((".safetensors", ".bin", ".pt", ".pth"))
        for name in files
    ) or "model.safetensors.index.json" in files or "pytorch_model.bin.index.json" in files
    flags = {
        "has_cfg": cfg_file.is_file(),
        "has_torch_weights": has_torch,
        "has_safetensors": any(name.endswith(".safetensors") for name in files) or "model.safetensors.index.json" in files,
        "has_npz": any(name.endswith(".npz") for name in files),
        "has_nemo": any(name.endswith(".nemo") for name in files),
        "has_onnx": any(name.endswith(".onnx") for name in files),
        "has_oasr": any(name.endswith(".oasr") for name in files),
        "has_gguf": any(name.endswith(".gguf") for name in files),
        "has_custom_py": any(name.startswith("modeling_") and name.endswith(".py") for name in files) or "transcribe.py" in files,
    }
    return cfg, flags


def _is_mlx_quant_config(cfg: dict[str, Any]) -> bool:
    quant = cfg.get("quantization") or cfg.get("quantization_config") or {}
    return isinstance(quant, dict) and "bits" in quant and "group_size" in quant and "quant_method" not in quant


def _detect_mlx_stt_arch(
    repo_id: str,
    snapshot_path: Path,
    tracked_repos: set[str],
    cfg: dict[str, Any] | None = None,
    flags: dict[str, bool] | None = None,
    guardrails: bool = DEFAULT_GUARDRAILS,
) -> tuple[bool, str]:
    """Determine if a cached HF repo or local folder matches `mlx_audio.stt` (or allow tracked repos when guardrails=False)."""
    if cfg is None or flags is None:
        cfg, flags = _read_snapshot_meta(snapshot_path)

    model_type = str(cfg.get("model_type") or "").lower()
    architectures = [str(a) for a in (cfg.get("architectures") or [])]
    arch_joined = " ".join(architectures).lower()
    arch_label = model_type or (architectures[0] if architectures else "")

    is_mlx_named = "mlx" in repo_id.lower()
    is_mlx_quant = _is_mlx_quant_config(cfg) or flags["has_npz"]
    has_custom_pt = bool(cfg.get("auto_map")) or flags["has_custom_py"]

    if not (flags["has_safetensors"] or flags["has_npz"]):
        if not guardrails and repo_id in tracked_repos:
            if flags.get("has_oasr"):
                return True, ".oasr (openasr fmt; incompatible with mlx_audio)"
            if flags.get("has_torch_weights"):
                return True, arch_label or "pytorch (needs Transformers)"
            if flags.get("has_gguf"):
                return True, "gguf (needs whisper.cpp/llama)"
            return True, arch_label or "cached (unverified)"
        return False, ""
    if flags["has_nemo"] and not flags["has_safetensors"]:
        if not guardrails and repo_id in tracked_repos:
            return True, "nemo archive"
        return False, ""

    # Custom PyTorch checkpoints (e.g. bosonai/higgs-audio-v3-8b-stt) without MLX conversion
    # belong in the native `transformers` backend rather than `mlx_audio`.
    if has_custom_pt and not (is_mlx_named or is_mlx_quant):
        if not guardrails and repo_id in tracked_repos:
            return True, f"{arch_label or 'custom pt'} (unconverted; try Transformers)"
        return False, arch_label

    if is_mlx_named or is_mlx_quant:
        if model_type in _STT_MODEL_TYPES or any(
            k in arch_joined for k in ("whisper", "asr", "moonshine", "parakeet", "sensevoice", "voxtral", "wav2vec", "higgs", "cohere")
        ) or _STT_NAME_RE.search(repo_id) or repo_id in tracked_repos:
            return True, arch_label or "mlx"
        return False, arch_label

    if model_type in _STT_MODEL_TYPES:
        return True, model_type
    if any(k in arch_joined for k in ("whisper", "asr", "moonshine", "parakeet", "sensevoice", "voxtral", "wav2vec", "cohere")):
        return True, architectures[0]
    if not guardrails and repo_id in tracked_repos:
        return True, arch_label or "cached (mlx unverified)"
    return False, arch_label


def _detect_transformers_audio_arch(
    repo_id: str,
    snapshot_path: Path,
    tracked_repos: set[str],
    cfg: dict[str, Any] | None = None,
    flags: dict[str, bool] | None = None,
    guardrails: bool = DEFAULT_GUARDRAILS,
) -> tuple[bool, str]:
    """Determine if a cached HF repo is a PyTorch/Transformers audio/STT model (or allow tracked/unusual repos when guardrails=False)."""
    if cfg is None or flags is None:
        cfg, flags = _read_snapshot_meta(snapshot_path)

    model_type = str(cfg.get("model_type") or "").lower()
    architectures = [str(a) for a in (cfg.get("architectures") or [])]
    arch_joined = " ".join(architectures).lower()
    arch_label = model_type or (architectures[0] if architectures else "")

    if not (flags["has_cfg"] and flags["has_torch_weights"]):
        if not guardrails:
            if flags.get("has_oasr") and (repo_id in tracked_repos or _STT_NAME_RE.search(repo_id)):
                return True, ".oasr (openasr fmt; use CohereLabs/* for transformers)"
            if repo_id in tracked_repos:
                if flags.get("has_nemo") and not flags["has_torch_weights"]:
                    return True, "nemo archive (not PyTorch)"
                if flags.get("has_onnx") and not flags["has_torch_weights"]:
                    return True, "onnx (not PyTorch)"
                if flags.get("has_gguf") and not flags["has_torch_weights"]:
                    return True, "gguf (not PyTorch)"
                if flags.get("has_npz") and not flags["has_torch_weights"]:
                    return True, "mlx weights (use mlx-audio)"
                if flags["has_torch_weights"] and not flags["has_cfg"]:
                    return True, "pytorch (missing config.json)"
                return True, arch_label or "cached (incomplete / non-PyTorch)"
        return False, ""

    is_mlx_only = "mlx" in repo_id.lower() or _is_mlx_quant_config(cfg) or (flags["has_npz"] and not flags["has_safetensors"])
    if is_mlx_only:
        if not guardrails and repo_id in tracked_repos:
            return True, f"{arch_label or 'mlx'} (use mlx-audio)"
        return False, ""

    if model_type in _TRANSFORMERS_AUDIO_MODEL_TYPES:
        return True, model_type
    if any(
        k in arch_joined
        for k in (
            "speechseq2seq",
            "forctc",
            "fortdt",
            "whisper",
            "asr",
            "audio",
            "speech",
            "wav2vec",
            "hubert",
            "moonshine",
            "parakeet",
            "voxtral",
            "higgsaudio",
            "cohereasr",
        )
    ):
        return True, arch_label or "transformers"
    if repo_id in tracked_repos or _STT_NAME_RE.search(repo_id):
        return True, arch_label or "transformers"
    if not guardrails and (flags.get("has_custom_py") or any(k in arch_joined for k in ("multimodal", "conditionalgeneration"))):
        return True, arch_label or "custom"
    return False, arch_label


def _list_local_hf_models(engine: str, guardrails: bool = DEFAULT_GUARDRAILS) -> list[dict[str, Any]]:
    """Scan HF cache and ~/.ytm_player/models/<subdir> for a HuggingFace-backed engine."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    tracked = _load_tracked_stt_repos(engine)
    detector = _detect_mlx_stt_arch if engine == "mlx_audio" else _detect_transformers_audio_arch
    local_subdir = "mlx" if engine == "mlx_audio" else "transformers"

    try:
        cache_info = scan_cache_dir()
        for repo in sorted(cache_info.repos, key=lambda r: r.repo_id.lower()):
            if repo.repo_type != "model" or not repo.revisions:
                continue
            latest_rev = max(repo.revisions, key=lambda rv: rv.last_modified)
            snap_path = Path(latest_rev.snapshot_path)
            if not snap_path.is_dir():
                continue
            cfg, flags = _read_snapshot_meta(snap_path)
            ok, arch = detector(repo.repo_id, snap_path, tracked, cfg=cfg, flags=flags, guardrails=guardrails)
            if not ok:
                continue
            seen_ids.add(repo.repo_id)
            strict_ok, _ = detector(repo.repo_id, snap_path, tracked, cfg=cfg, flags=flags, guardrails=True)
            out.append(
                {
                    "id": repo.repo_id,
                    "name": f"{repo.repo_id}" + (f" [{arch}]" if arch else ""),
                    "path": str(snap_path),
                    "size": _fmt_bytes(repo.size_on_disk),
                    "size_bytes": int(repo.size_on_disk),
                    "compatible": strict_ok,
                    "engine": engine,
                }
            )
    except Exception:
        pass

    local_dir = config.MODELS_DIR / local_subdir
    if local_dir.is_dir():
        for p in sorted(local_dir.iterdir()):
            if not p.is_dir():
                continue
            repo_id = p.name.replace("__", "/")
            if repo_id in seen_ids:
                continue
            size_bytes = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
            if guardrails and size_bytes < 1_000_000:
                continue
            if size_bytes <= 0:
                continue
            out.append(
                {
                    "id": str(p),
                    "name": repo_id,
                    "path": str(p),
                    "size": _fmt_bytes(size_bytes),
                    "size_bytes": int(size_bytes),
                    "compatible": True,
                    "engine": engine,
                }
            )
    return out


def list_local_mlx_models(guardrails: bool = DEFAULT_GUARDRAILS) -> list[dict[str, Any]]:
    """Return locally cached HuggingFace MLX STT models + ~/.ytm_player/models/mlx folders."""
    return _list_local_hf_models("mlx_audio", guardrails=guardrails)


def list_local_transformers_models(guardrails: bool = DEFAULT_GUARDRAILS) -> list[dict[str, Any]]:
    """Return locally cached non-converted HuggingFace Transformers audio/STT models."""
    return _list_local_hf_models("transformers", guardrails=guardrails)


_GGUF_SHARD_RE = re.compile(r"^(?P<stem>.+)-(?P<part>\d{5})-of-(?P<total>\d{5})\.gguf$", re.IGNORECASE)
_QUANT_RE = re.compile(
    r"(BF16|FP16|F16|F32|Q8_0|Q8_K|Q6_K(?:_L)?|Q5_K_[MSL]|Q5_0|Q5_1|Q4_K_[MSL]|Q4_0|Q4_1|Q3_K_[MSL]|Q2_K|IQ4_XS|IQ4_NL|IQ3_XXS|IQ3_XS|IQ2_XXS)",
    re.IGNORECASE,
)


def _extract_quant_tag(filename: str) -> str:
    m = _QUANT_RE.search(Path(filename).stem)
    return m.group(1).upper() if m else Path(filename).stem


def _pick_matching_mmproj(main_name: str, mmproj_list: list[tuple[str, int]]) -> tuple[str, int]:
    """Pick the best paired `mmproj*.gguf` `(name, size_bytes)` for a given main `.gguf` file."""
    if not mmproj_list:
        return "", 0
    m_low = Path(main_name).name.lower()
    # 1. Exact quant match inside mmproj name
    qtag = _extract_quant_tag(main_name).lower()
    if qtag:
        for fn, sz in mmproj_list:
            if qtag in Path(fn).name.lower():
                return fn, sz
    # 2. If main is F16/BF16 prefer high precision mmproj, else prefer Q8_0 > F16 > BF16
    prefs = ("bf16", "f16", "fp16", "q8_0") if ("bf16" in m_low or "f16" in m_low) else ("q8_0", "f16", "fp16", "bf16")
    for ptok in prefs:
        for fn, sz in mmproj_list:
            if ptok in Path(fn).name.lower():
                return fn, sz
    return mmproj_list[0]


def _analyze_gguf_repo(siblings: list[Any] | None, repo_id: str = "") -> tuple[list[dict[str, Any]], int, bool]:
    """Inspect HF `.gguf` repo siblings; collapse shards & pair each quant with best `mmproj*.gguf`."""
    all_gguf: list[tuple[str, int]] = []
    for s in siblings or []:
        rf = str(getattr(s, "rfilename", "") or "")
        low = rf.lower()
        if not low.endswith(".gguf"):
            continue
        if "for-tests" in low or "vocab" in low:
            continue
        all_gguf.append((rf, int(getattr(s, "size", 0) or 0)))

    mmproj_files = [(rf, sz) for rf, sz in all_gguf if "mmproj" in Path(rf).name.lower()]
    raw_models = [(rf, sz) for rf, sz in all_gguf if "mmproj" not in Path(rf).name.lower()]
    if not raw_models and mmproj_files:
        raw_models = mmproj_files

    grouped: dict[str, list[tuple[int, str, int]]] = {}
    for rf, sz in raw_models:
        m = _GGUF_SHARD_RE.match(rf)
        if m:
            key = m.group("stem")
            part = int(m.group("part"))
            grouped.setdefault(key, []).append((part, rf, sz))
        else:
            grouped.setdefault(rf, []).append((1, rf, sz))

    variants: list[dict[str, Any]] = []
    for _key, parts in grouped.items():
        parts.sort(key=lambda t: t[0])
        primary_fn = parts[0][1]
        shard_files = [p[1] for p in parts]
        main_sz = sum(p[2] for p in parts)
        mm_fn, mm_sz = _pick_matching_mmproj(primary_fn, mmproj_files)
        extra_files = [fn for fn in shard_files if fn != primary_fn]
        if mm_fn and mm_fn not in extra_files and mm_fn != primary_fn:
            extra_files.append(mm_fn)
        total_sz = main_sz + (mm_sz if mm_fn and mm_fn != primary_fn else 0)
        qtag = _extract_quant_tag(primary_fn)
        if len(shard_files) > 1:
            qtag = f"{qtag} ({len(shard_files)} parts)"
        sz_desc = _fmt_bytes(main_sz) if main_sz > 0 else "?"
        if mm_fn and mm_fn != primary_fn:
            mm_q = _extract_quant_tag(mm_fn)
            label = f"{qtag} • {_fmt_bytes(total_sz)} (w/ mmproj {mm_q})"
        else:
            label = f"{qtag} • {sz_desc}"
        variants.append(
            {
                "filename": primary_fn,
                "mmproj": mm_fn,
                "extra_files": extra_files,
                "quant": _extract_quant_tag(primary_fn),
                "size_bytes": total_sz,
                "main_bytes": main_sz,
                "mmproj_bytes": mm_sz,
                "label": label,
            }
        )

    q_rank = {"Q8_0": 0, "Q6_K": 1, "Q5_K_M": 2, "Q4_K_M": 3, "Q5_K_S": 4, "Q4_K_S": 5, "BF16": 6, "F16": 7}
    variants.sort(key=lambda v: (q_rank.get(v["quant"], 20), -(v.get("size_bytes") or 0), v["filename"].lower()))
    best_bytes = variants[0]["size_bytes"] if variants else sum(sz for _, sz in all_gguf)
    return variants, best_bytes, bool(mmproj_files)


def _find_local_mmproj_for_gguf(gguf_path: Path) -> Path | None:
    parent = gguf_path.parent
    if not parent.is_dir():
        return None
    mms = [(str(p), p.stat().st_size) for p in sorted(parent.iterdir()) if p.is_file() and p.name.lower().endswith(".gguf") and "mmproj" in p.name.lower()]
    if not mms:
        return None
    chosen, _ = _pick_matching_mmproj(gguf_path.name, mms)
    return Path(chosen) if chosen else None


def list_local_llama_models(guardrails: bool = DEFAULT_GUARDRAILS) -> list[dict[str, Any]]:
    """Return local GGUF models from ~/.ytm_player/models/llama_cpp, LM Studio dirs, and HF Hub cache."""
    config.ensure_dirs()
    out: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    tracked = _load_tracked_stt_repos("llama_cpp")

    def _add_gguf(p: Path, repo_id: str, source_tag: str, force_include: bool = False) -> None:
        rp = str(p.resolve())
        if rp in seen_paths or not p.is_file():
            return
        low = p.name.lower()
        if low.endswith(".part") or "mmproj" in low or "for-tests" in low or "vocab" in low:
            return
        m_shard = _GGUF_SHARD_RE.match(p.name)
        if m_shard and int(m_shard.group("part")) != 1:
            return
        mmproj_p = _find_local_mmproj_for_gguf(p)
        has_mm = mmproj_p is not None
        is_audio = has_mm or repo_id in tracked or bool(_STT_NAME_RE.search(repo_id or p.stem))
        if guardrails and not (force_include or is_audio):
            return
        seen_paths.add(rp)
        # Sum shard sizes + mmproj if in same dir
        total_sz = p.stat().st_size
        if m_shard:
            stem = m_shard.group("stem").lower()
            for sib in p.parent.iterdir():
                if sib.is_file() and sib != p and sib.name.lower().startswith(stem) and sib.name.lower().endswith(".gguf"):
                    total_sz += sib.stat().st_size
        if mmproj_p and mmproj_p.is_file():
            total_sz += mmproj_p.stat().st_size
        qtag = _extract_quant_tag(p.name)
        compat_tag = f"{source_tag} + mmproj" if has_mm else source_tag
        disp_repo = repo_id or p.stem
        out.append(
            {
                "id": str(p),
                "name": f"{disp_repo} ({p.name}) [{compat_tag}]",
                "path": str(p),
                "mmproj_path": str(mmproj_p) if mmproj_p else "",
                "repo_id": repo_id,
                "filename": p.name,
                "quant": qtag,
                "size": _fmt_bytes(total_sz),
                "size_bytes": total_sz,
                "compatible": has_mm or is_audio,
                "engine": "llama_cpp",
            }
        )

    # 1. App-managed ~/.ytm_player/models/llama_cpp
    llama_dir = config.MODELS_DIR / "llama_cpp"
    if llama_dir.is_dir():
        for repo_sub in sorted(llama_dir.iterdir()):
            if repo_sub.is_dir():
                rid = repo_sub.name.replace("__", "/")
                for gf in sorted(repo_sub.rglob("*.gguf")):
                    _add_gguf(gf, rid, "Metal", force_include=True)
            elif repo_sub.is_file() and repo_sub.name.lower().endswith(".gguf"):
                _add_gguf(repo_sub, "", "Metal", force_include=True)

    # 2. LM Studio models directories
    for lms_root in (Path.home() / ".lmstudio" / "models", Path.home() / ".cache" / "lm-studio" / "models"):
        if lms_root.is_dir():
            for gf in sorted(lms_root.rglob("*.gguf")):
                rel_parts = gf.relative_to(lms_root).parts
                rid = "/".join(rel_parts[:2]) if len(rel_parts) >= 3 else (rel_parts[0] if len(rel_parts) >= 2 else "")
                _add_gguf(gf, rid, "LM Studio", force_include=False)

    # 3. HF Hub cache
    try:
        cache_info = scan_cache_dir()
        for repo in sorted(cache_info.repos, key=lambda r: r.repo_id.lower()):
            if repo.repo_type != "model" or not repo.revisions:
                continue
            latest_rev = max(repo.revisions, key=lambda rv: rv.last_modified)
            snap_path = Path(latest_rev.snapshot_path)
            if not snap_path.is_dir():
                continue
            for gf in sorted(snap_path.glob("*.gguf")):
                _add_gguf(gf, repo.repo_id, "HF Cache", force_include=(repo.repo_id in tracked))
    except Exception:
        pass

    return out


def get_download_status() -> dict[str, Any]:
    with _DL_LOCK:
        return dict(_DL_STATE)


def get_transcribe_status(guardrails: bool = DEFAULT_GUARDRAILS) -> dict[str, Any]:
    """Report VRAM state, available local backends, per-backend models, and HF download state."""
    whisper_cli = _find_whisper_cli()
    llama_srv = _find_llama_server()
    mlx_py = _find_mlx_python()
    tf_py = _find_transformers_python()
    whisper_models = list_local_whisper_models()
    llama_models = list_local_llama_models(guardrails=guardrails)
    mlx_models = list_local_mlx_models(guardrails=guardrails)
    transformers_models = list_local_transformers_models(guardrails=guardrails)
    return {
        "whisper_cli": whisper_cli or "",
        "llama_server": llama_srv or "",
        "mlx_python": mlx_py or "",
        "transformers_python": tf_py or "",
        "guardrails": bool(guardrails),
        "vram": get_vram_info(),
        "whisper_models": whisper_models,
        "llama_models": llama_models,
        "mlx_models": mlx_models,
        "transformers_models": transformers_models,
        "available_models": whisper_models,
        "download_job": get_download_status(),
        "disclaimer": (
            "Local Only: Requires local weights (GGUF Metal via llama.cpp, MLX, HF PyTorch, or legacy GGML) "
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
    def _eff_bytes(x: dict[str, Any]) -> int:
        return int(x.get("size_bytes") or x.get("est_size_bytes") or 0)

    if sort_by == "relevance":
        return sorted(
            entries,
            key=lambda x: (int(x.get("_hf_pass", 99)), int(x.get("_hf_rank", 999999))),
        )
    if sort_by == "size_desc":
        return sorted(
            entries,
            key=lambda x: (-_eff_bytes(x), -int(x.get("params_count") or 0), -int(x.get("downloads") or 0)),
        )
    if sort_by == "size_asc":
        return sorted(
            entries,
            key=lambda x: (
                0 if _eff_bytes(x) > 0 else 1,
                _eff_bytes(x),
                0 if int(x.get("params_count") or 0) > 0 else 1,
                int(x.get("params_count") or 0),
                -int(x.get("downloads") or 0),
            ),
        )
    if sort_by == "params_desc":
        return sorted(
            entries,
            key=lambda x: (-int(x.get("params_count") or 0), -_eff_bytes(x), -int(x.get("downloads") or 0)),
        )
    if sort_by == "params_asc":
        return sorted(
            entries,
            key=lambda x: (
                0 if int(x.get("params_count") or 0) > 0 else 1,
                int(x.get("params_count") or 0),
                0 if _eff_bytes(x) > 0 else 1,
                _eff_bytes(x),
                -int(x.get("downloads") or 0),
            ),
        )
    if sort_by == "last_modified":
        return sorted(entries, key=lambda x: x.get("modified_ts") or "", reverse=True)
    if sort_by == "created_at":
        return sorted(entries, key=lambda x: x.get("created_ts") or "", reverse=True)
    if sort_by == "likes":
        return sorted(entries, key=lambda x: (-int(x.get("likes") or 0), -int(x.get("downloads") or 0)))
    if sort_by == "trending":
        return sorted(entries, key=lambda x: (-float(x.get("trending_score") or 0), -int(x.get("downloads") or 0)))
    return sorted(entries, key=lambda x: (-int(x.get("downloads") or 0), -float(x.get("trending_score") or 0)))


def _classify_hf_repo(
    rid: str,
    ptag: str,
    tags: list[str],
    lib_name: str,
    engine: str,
    gated: Any = False,
    has_mmproj: bool = False,
) -> tuple[bool, str]:
    """Return `(compatible_with_engine, human_badge)` without hiding unless guardrails=True."""
    low_rid = rid.lower()
    low_tags = {str(t).lower() for t in tags}
    low_lib = (lib_name or "").lower()

    is_mlx = "mlx" in low_tags or "mlx" in low_rid or low_lib == "mlx-audio"
    is_gguf = "gguf" in low_tags or "gguf" in low_rid or low_lib == "gguf"
    is_ggml = is_gguf or "ggml" in low_tags or "ggml" in low_rid
    is_openasr = low_lib == "openasr" or "openasr" in low_tags or low_rid.startswith("openasr/")
    is_onnx = "onnx" in low_tags or "onnx" in low_rid or low_lib == "onnx"
    is_coreml = low_lib == "whisperkit" or "coreml" in low_tags or "whisperkit" in low_rid
    is_ct2 = low_lib == "ctranslate2" or "faster-whisper" in low_rid
    is_vllm = low_lib == "vllm"
    is_transcribe_cpp = low_lib == "transcribe.cpp" or "transcribe.cpp" in low_tags
    is_crispasr = "crispasr" in low_tags or low_lib == "crispasr"
    is_audio_cpp = low_lib == "audio.cpp" or "audio.cpp" in low_tags
    is_asr = (
        ptag in {"automatic-speech-recognition", "audio-text-to-text", "any-to-any"}
        or (not ptag and bool(_STT_NAME_RE.search(rid)) and "tokenizer" not in low_rid)
    )
    gated_suffix = " • Gated" if gated else ""

    if engine == "llama_cpp":
        if is_openasr:
            return False, f"OpenASR (.oasr){gated_suffix}"
        if is_mlx:
            return False, f"MLX (try mlx-audio){gated_suffix}"
        if is_onnx:
            return False, f"ONNX (not GGUF){gated_suffix}"
        if is_coreml:
            return False, f"CoreML/WhisperKit{gated_suffix}"
        if is_ct2:
            return False, f"CTranslate2{gated_suffix}"
        if is_transcribe_cpp:
            return False, f"transcribe.cpp (.gguf — not llama.cpp){gated_suffix}"
        if is_crispasr:
            return False, f"CrispASR (.gguf — not llama.cpp){gated_suffix}"
        if is_audio_cpp:
            return False, f"audio.cpp (.gguf){gated_suffix}"
        if is_gguf or is_ggml:
            if has_mmproj:
                return True, f"llama.cpp Metal (mmproj) ✓{gated_suffix}"
            if is_asr:
                return True, f"llama.cpp Metal (.gguf) ✓{gated_suffix}"
            return False, f"llama.cpp (.gguf LLM){gated_suffix}"
        return False, f"{ptag or lib_name or 'HF Repo'}{gated_suffix}"

    if engine == "mlx_audio":
        compat = is_mlx and (is_asr or not ptag)
        if is_mlx:
            return compat, f"MLX ✓{gated_suffix}"
        if is_openasr:
            return False, f"OpenASR (.oasr){gated_suffix}"
        if is_ggml:
            return False, f"GGUF/GGML (try llama.cpp/whisper){gated_suffix}"
        if is_onnx:
            return False, f"ONNX{gated_suffix}"
        return False, f"Non-MLX (try Transformers){gated_suffix}"

    # engine == "transformers"
    if is_openasr:
        return False, f"OpenASR (.oasr — not PyTorch){gated_suffix}"
    if is_onnx:
        return False, f"ONNX (not PyTorch){gated_suffix}"
    if is_mlx:
        return False, f"MLX (try mlx-audio){gated_suffix}"
    if is_ggml:
        return False, f"GGUF/GGML (try llama.cpp){gated_suffix}"
    if is_coreml:
        return False, f"CoreML/WhisperKit{gated_suffix}"
    if is_ct2:
        return False, f"CTranslate2{gated_suffix}"
    if is_vllm:
        return False, f"vLLM{gated_suffix}"

    if low_lib == "transformers":
        return True, f"Transformers ✓{gated_suffix}"
    if is_asr:
        return True, f"{ptag or 'Transformers'}{gated_suffix}"
    return False, f"{ptag or lib_name or 'HF Repo'}{gated_suffix}"


def search_hf_models_paged(
    query: str = "",
    engine: str = "whisper_cpp",
    sort_by: str = "downloads",
    limit: int = 50,
    offset: int = 0,
    guardrails: bool = DEFAULT_GUARDRAILS,
    max_size_gb: float = 0.0,
) -> dict[str, Any]:
    """Search HuggingFace Hub repos with multi-pass global sorting, optional guardrails/size caps, and pagination."""
    api = HfApi()
    q = query.strip()
    limit = max(1, min(int(limit), 500))
    offset = max(0, int(offset))
    max_bytes = int(float(max_size_gb) * (1024**3)) if float(max_size_gb or 0.0) > 0 else 0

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
            if len(results) < (offset + limit) or not guardrails:
                hf_sort_w = {
                    "relevance": None,
                    "last_modified": "lastModified",
                    "created_at": "createdAt",
                    "likes": "likes",
                    "trending": "trendingScore",
                }.get(sort_by, "downloads")
                search_terms = [f"{q} ggml whisper" if q else "ggml whisper"]
                if not guardrails and q:
                    search_terms.append(f"{q} ggml")
                for sterm in search_terms:
                    try:
                        repos = list(api.list_models(search=sterm, sort=hf_sort_w, limit=min(100, max(50, offset + limit + 25))))
                    except Exception:
                        repos = []
                    for m in repos:
                        if m.id == "ggerganov/whisper.cpp":
                            continue
                        for idx_i, item in enumerate(_repo_bin_entries(api, m.id, name_filter="")):
                            item["_hf_pass"] = 1
                            item["_hf_rank"] = len(results) + idx_i
                            key = (item["repo_id"], item["filename"])
                            if key not in seen_keys:
                                seen_keys.add(key)
                                results.append(item)
        if max_bytes > 0:
            results = [r for r in results if int(r.get("size_bytes") or 0) <= max_bytes]
        sorted_all = _sort_hf_entries(results, sort_by)
        page_items = sorted_all[offset : offset + limit]
        return {
            "items": page_items,
            "total": len(sorted_all),
            "offset": offset,
            "limit": limit,
            "has_more": (offset + len(page_items)) < len(sorted_all),
            "guardrails": bool(guardrails),
            "max_size_gb": float(max_size_gb or 0.0),
        }

    # engine in {"mlx_audio", "transformers", "llama_cpp"}
    if engine not in _HF_ENGINES:
        raise ValueError(f"Unsupported transcription engine: {engine!r}")

    if engine == "llama_cpp":
        local_llama = list_local_llama_models(guardrails=guardrails)
        installed_ids = {m["repo_id"] for m in local_llama if m.get("repo_id")}
        installed_files_by_repo: dict[str, set[str]] = {}
        for lm in local_llama:
            rid_k = lm.get("repo_id") or ""
            fn_k = lm.get("filename") or ""
            if rid_k and fn_k:
                installed_files_by_repo.setdefault(rid_k, set()).add(fn_k)
    else:
        installed_ids = {m["id"] for m in _list_local_hf_models(engine, guardrails=guardrails)}
        installed_files_by_repo = {}
    hf_sort_map: dict[str, str | None] = {
        "relevance": None,
        "downloads": "downloads",
        "likes": "likes",
        "trending": "trendingScore",
        "last_modified": "lastModified",
        "created_at": "createdAt",
    }
    expand_fields = [
        "author",
        "createdAt",
        "lastModified",
        "downloads",
        "likes",
        "pipeline_tag",
        "tags",
        "trendingScore",
        "safetensors",
        "library_name",
        "gated",
    ]

    raw_candidates: dict[str, dict[str, Any]] = {}
    is_exact = "/" in q and " " not in q
    if is_exact:
        try:
            exact = api.model_info(q, files_metadata=True)
            raw_candidates[exact.id] = {
                "m": exact,
                "exact": True,
                "_hf_pass": 0,
                "_hf_rank": 0,
                "detail": exact,
            }
        except Exception:
            pass

    need = offset + limit
    # Scale HF Hub candidate pool well beyond the displayed slice so sorting & filtering
    # actually draw fresh global HF results instead of reordering a fixed tiny batch.
    per_pass_limit = min(400, max(120, need + 80))
    if max_bytes > 0 or guardrails:
        per_pass_limit = min(500, max(180, need * 2 + 80))

    # Build (pass_priority, search_str, filter_str, hf_sort, num_parameters, limit_n) tuples
    hf_tasks: list[tuple[int, str | None, str | None, str | None, str | None, int]] = []
    if sort_by in {"size_desc", "size_asc", "params_desc", "params_asc"}:
        param_passes: list[tuple[str | None, str | None]] = []
        if sort_by in {"size_desc", "params_desc"}:
            param_passes = [("min:5B", "downloads"), ("min:2B", "downloads")]
        else:
            param_passes = [("max:500M", "downloads")]

        if engine == "llama_cpp":
            if q:
                base_queries: list[tuple[Any, Any]] = [(q, "gguf")]
            else:
                base_queries = [
                    (None, ["gguf", "automatic-speech-recognition"]),
                    (None, ["gguf", "audio-text-to-text"]),
                    ("cohere-transcribe", "gguf"),
                    ("VibeVoice-ASR", "gguf"),
                    ("Qwen3-ASR", "gguf"),
                    ("Voxtral", "gguf"),
                ]
        elif engine == "mlx_audio":
            if q:
                base_queries = [(q, "mlx")]
                if not guardrails:
                    base_queries.append((q, None))
            else:
                base_queries = [("whisper", "mlx"), ("asr", "mlx"), ("mlx", "automatic-speech-recognition")]
        else:
            if q:
                base_queries = [(q, None)] if not guardrails else [(q, "automatic-speech-recognition"), (q, "audio-text-to-text")]
            else:
                base_queries = [(None, "automatic-speech-recognition"), ("asr", "audio-text-to-text")]

        prio = 1
        for sq, flt in base_queries:
            for np_rng, np_sort in param_passes:
                hf_tasks.append((prio, sq, flt, np_sort, np_rng, min(per_pass_limit, 120)))
                prio += 1
            for s_mode in (None, "downloads", "likes", "createdAt"):
                hf_tasks.append((prio, sq, flt, s_mode, None, min(per_pass_limit, 140)))
                prio += 1
    else:
        hf_sort = hf_sort_map.get(sort_by, None)
        if engine == "llama_cpp":
            if not q:
                q_specs: list[tuple[Any, Any]] = [
                    ("cohere-transcribe", "gguf"),
                    ("Qwen3-ASR", "gguf"),
                    ("VibeVoice-ASR", "gguf"),
                    ("Voxtral", "gguf"),
                    (None, ["gguf", "automatic-speech-recognition"]),
                    (None, ["gguf", "audio-text-to-text"]),
                ]
            else:
                q_specs = [(q, "gguf")]
        elif engine == "mlx_audio":
            if not q:
                q_specs = [("whisper", "mlx"), ("Qwen3-ASR", "mlx"), ("asr", "mlx"), ("parakeet", "mlx"), ("cohere", "mlx")]
            elif guardrails:
                q_specs = [(q, "mlx")]
            else:
                q_specs = [(q, "mlx"), (q, None)]
        else:
            if not q:
                q_specs = [
                    (None, "automatic-speech-recognition"),
                    ("cohere-transcribe", None),
                    ("higgs-audio", None),
                    ("asr", "audio-text-to-text"),
                ]
            elif guardrails:
                q_specs = [(q, "automatic-speech-recognition"), (q, "audio-text-to-text"), (q, None)]
            else:
                q_specs = [(q, None)]
        for idx_p, (sq, flt) in enumerate(q_specs, start=1):
            hf_tasks.append((idx_p, sq, flt, hf_sort, None, per_pass_limit))

    def _run_hf_list(task: tuple[int, Any, Any, str | None, str | None, int]):
        prio, sq, flt, s_mode, np_rng, lim = task
        kw: dict[str, Any] = {
            "search": sq,
            "filter": flt,
            "sort": s_mode,
            "limit": lim,
            "expand": expand_fields,
        }
        if np_rng:
            kw["num_parameters"] = np_rng
        try:
            return prio, list(api.list_models(**kw))
        except Exception:
            return prio, []

    with ThreadPoolExecutor(max_workers=min(8, max(1, len(hf_tasks)))) as pool:
        pass_results = list(pool.map(_run_hf_list, hf_tasks))

    for prio, models_list in sorted(pass_results, key=lambda pair: pair[0]):
        for rank_idx, m in enumerate(models_list):
            rid = getattr(m, "id", "") or ""
            if not rid or rid in raw_candidates:
                continue
            tags = [str(t) for t in (getattr(m, "tags", None) or [])]
            ptag = getattr(m, "pipeline_tag", "") or ""
            lib_name = getattr(m, "library_name", "") or ""
            gated = getattr(m, "gated", False)
            compat, _badge = _classify_hf_repo(rid, ptag, tags, lib_name, engine, gated=gated)
            if guardrails and not compat:
                continue
            raw_candidates[rid] = {
                "m": m,
                "exact": False,
                "_hf_pass": prio,
                "_hf_rank": rank_idx,
                "detail": None,
            }

    # Build zero-extra-HTTP initial entries using safetensors parameter + dtype byte estimation
    preliminary: list[dict[str, Any]] = []
    for rid, slot in raw_candidates.items():
        m = slot["m"]
        detail = slot.get("detail")
        tags = [str(t) for t in (getattr(m, "tags", None) or [])]
        ptag = getattr(m, "pipeline_tag", "") or ""
        lib_name = getattr(m, "library_name", "") or ""
        gated = getattr(m, "gated", False)
        params_count, est_bytes = _estimate_safetensors_meta(m)

        exact_bytes = 0
        variants: list[dict[str, Any]] = []
        has_mmproj = False
        if detail is not None:
            sibs = getattr(detail, "siblings", None) or []
            if engine == "llama_cpp":
                variants, exact_bytes, has_mmproj = _analyze_gguf_repo(sibs, rid)
            else:
                exact_bytes = sum((s.size or 0) for s in sibs)

        compat, badge = _classify_hf_repo(rid, ptag, tags, lib_name, engine, gated=gated, has_mmproj=has_mmproj)
        default_fn = variants[0]["filename"] if variants else ""

        preliminary.append(
            {
                "_m": m,
                "_hf_pass": slot["_hf_pass"],
                "_hf_rank": slot["_hf_rank"],
                "engine": engine,
                "repo_id": rid,
                "filename": default_fn,
                "variants": variants,
                "has_mmproj": has_mmproj,
                "installed_filenames": sorted(installed_files_by_repo.get(rid, set())),
                "label": rid,
                "badge": badge,
                "compatible": compat,
                "gated": bool(gated),
                "library_name": lib_name,
                "pipeline_tag": ptag,
                "params_count": params_count,
                "est_size_bytes": est_bytes,
                "size_bytes": exact_bytes,
                "size": _fmt_bytes(exact_bytes) if exact_bytes > 0 else (f"~{_fmt_bytes(est_bytes)}" if est_bytes > 0 else ""),
                "downloads": int(getattr(m, "downloads", 0) or 0),
                "likes": int(getattr(m, "likes", 0) or 0),
                "trending_score": float(getattr(m, "trending_score", 0) or 0),
                "created_at": _fmt_date(getattr(m, "created_at", None)),
                "created_ts": _iso_key(getattr(m, "created_at", None)),
                "last_modified": _fmt_date(getattr(m, "last_modified", None)),
                "modified_ts": _iso_key(getattr(m, "last_modified", None)),
                "is_mlx": ("mlx" in {t.lower() for t in tags} or "mlx" in rid.lower()),
                "installed": rid in installed_ids,
                "_tags": tags,
            }
        )

    pre_sorted = _sort_hf_entries(preliminary, sort_by)

    # Fetch exact `files_metadata=True` concurrently for:
    # 1. Candidates in and around the requested page (plus quant/mmproj variant analysis for llama_cpp),
    # 2. Plus top downloaded/liked zero-size repos when sorting by file size so `.oasr`/`.bin`/`.gguf` sizes appear accurately!
    to_fetch_ids: set[str] = set()
    if sort_by in {"size_desc", "size_asc", "params_desc", "params_asc"} or max_bytes > 0:
        head_slice = pre_sorted[: min(len(pre_sorted), max(80, need + 25))]
        for item in head_slice:
            if item["size_bytes"] <= 0 or (engine == "llama_cpp" and not item["variants"]):
                to_fetch_ids.add(item["repo_id"])
        zero_est = [it for it in pre_sorted if it["size_bytes"] <= 0 and it["est_size_bytes"] <= 0 and it["repo_id"] not in to_fetch_ids]
        zero_est.sort(key=lambda x: (-int(x.get("downloads") or 0), -int(x.get("likes") or 0)))
        for item in zero_est[:45]:
            to_fetch_ids.add(item["repo_id"])
    else:
        for item in pre_sorted[offset : min(len(pre_sorted), offset + limit)]:
            if item["size_bytes"] <= 0 or (engine == "llama_cpp" and not item["variants"]):
                to_fetch_ids.add(item["repo_id"])

    if to_fetch_ids:
        def _fetch_detail(repo_name: str):
            try:
                detail = api.model_info(repo_name, files_metadata=True)
                sibs = getattr(detail, "siblings", None) or []
                if engine == "llama_cpp":
                    v_list, best_b, has_mm = _analyze_gguf_repo(sibs, repo_name)
                    return repo_name, best_b, v_list, has_mm
                b = sum((s.size or 0) for s in sibs)
                return repo_name, b, [], False
            except Exception:
                return repo_name, 0, [], False

        detail_map: dict[str, tuple[int, list[dict[str, Any]], bool]] = {}
        with ThreadPoolExecutor(max_workers=16) as pool:
            for r_id, byte_sz, v_list, has_mm in pool.map(_fetch_detail, list(to_fetch_ids)):
                detail_map[r_id] = (byte_sz, v_list, has_mm)

        for item in preliminary:
            rid = item["repo_id"]
            if rid in detail_map:
                byte_sz, v_list, has_mm = detail_map[rid]
                if byte_sz > 0:
                    item["size_bytes"] = int(byte_sz)
                if engine == "llama_cpp" and v_list:
                    item["variants"] = v_list
                    item["filename"] = v_list[0]["filename"]
                    item["has_mmproj"] = has_mm
                    compat2, badge2 = _classify_hf_repo(
                        rid,
                        item["pipeline_tag"],
                        item.get("_tags") or [],
                        item["library_name"],
                        engine,
                        gated=item["gated"],
                        has_mmproj=has_mm,
                    )
                    item["compatible"] = compat2
                    item["badge"] = badge2

    # Apply max_size_gb filter ONLY when user explicitly set a >0 GB cap (`0` = unlimited)
    if max_bytes > 0:
        filtered: list[dict[str, Any]] = []
        for item in preliminary:
            eff_b = int(item.get("size_bytes") or item.get("est_size_bytes") or 0)
            if eff_b > max_bytes:
                continue
            if eff_b == 0 and guardrails:
                continue
            filtered.append(item)
    else:
        filtered = preliminary

    # Re-sort with enriched exact sizes
    if is_exact:
        exact_items = [e for e in filtered if e["repo_id"].lower() == q.lower()]
        rest = _sort_hf_entries([e for e in filtered if e["repo_id"].lower() != q.lower()], sort_by)
        sorted_all = exact_items + rest
    else:
        sorted_all = _sort_hf_entries(filtered, sort_by)

    total_count = len(sorted_all)
    page_raw = sorted_all[offset : offset + limit]

    clean_items: list[dict[str, Any]] = []
    for item in page_raw:
        disp_bytes = int(item.get("size_bytes") or 0)
        est_bytes = int(item.get("est_size_bytes") or 0)
        if disp_bytes > 0:
            sz_str = _fmt_bytes(disp_bytes)
        elif est_bytes > 0:
            sz_str = f"~{_fmt_bytes(est_bytes)}"
        else:
            sz_str = "? size"

        meta_parts = [sz_str]
        if item.get("variants") and len(item["variants"]) > 1:
            meta_parts.append(f"{len(item['variants'])} quants")
        p_str = _fmt_params(item.get("params_count"))
        if p_str:
            meta_parts.append(p_str)
        meta_parts.append(f"↓{int(item.get('downloads') or 0):,}")
        if item.get("likes"):
            meta_parts.append(f"♥{int(item['likes']):,}")
        if item.get("last_modified"):
            meta_parts.append(f"Upd {item['last_modified']}")
        elif item.get("created_at"):
            meta_parts.append(f"New {item['created_at']}")
        meta_parts.append(item["badge"])

        item_out = {k: v for k, v in item.items() if not k.startswith("_")}
        item_out["size_bytes"] = disp_bytes if disp_bytes > 0 else est_bytes
        item_out["size"] = sz_str if disp_bytes > 0 or est_bytes > 0 else ""
        item_out["subtitle"] = " • ".join(meta_parts)
        clean_items.append(item_out)

    return {
        "items": clean_items,
        "total": total_count,
        "offset": offset,
        "limit": limit,
        "has_more": (offset + len(clean_items)) < total_count,
        "guardrails": bool(guardrails),
        "max_size_gb": float(max_size_gb or 0.0),
    }


def search_hf_models(
    query: str = "",
    engine: str = "whisper_cpp",
    sort_by: str = "downloads",
    limit: int = 50,
    offset: int = 0,
    guardrails: bool = DEFAULT_GUARDRAILS,
    max_size_gb: float = 0.0,
) -> list[dict[str, Any]]:
    """Return list of HuggingFace repo search results (backward-compatible wrapper around `search_hf_models_paged`)."""
    return search_hf_models_paged(
        query=query,
        engine=engine,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
        guardrails=guardrails,
        max_size_gb=max_size_gb,
    )["items"]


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
    if engine == "llama_cpp" and repo_id:
        dst_dir = config.MODELS_DIR / "llama_cpp" / repo_id.replace("/", "__")
        if dst_dir.is_dir():
            for inc in dst_dir.rglob("*.part"):
                inc.unlink(missing_ok=True)
            if not existed_before and not any(f for f in dst_dir.rglob("*.gguf") if not f.name.endswith(".part")):
                shutil.rmtree(dst_dir, ignore_errors=True)
        return
    if engine in _SNAPSHOT_ENGINES and repo_id:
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

        if engine == "llama_cpp":
            config.ensure_dirs()
            api = HfApi()
            info = api.model_info(repo_id, files_metadata=True)
            variants, _, _ = _analyze_gguf_repo(info.siblings or [], repo_id)
            if not variants:
                # Fallback if repo contains non-standard filename or user typed exact file
                if filename:
                    files_to_get = [filename]
                else:
                    raise ValueError(f"No .gguf model files found in HuggingFace repo {repo_id!r}.")
            else:
                chosen = None
                if filename:
                    for v in variants:
                        if v["filename"] == filename or Path(v["filename"]).name == Path(filename).name:
                            chosen = v
                            break
                if chosen is None:
                    chosen = variants[0]
                files_to_get = [chosen["filename"], *chosen.get("extra_files", [])]
                # Deduplicate preserving order
                seen_f: set[str] = set()
                files_to_get = [f for f in files_to_get if f and not (f in seen_f or seen_f.add(f))]

            size_lookup = {s.rfilename: int(getattr(s, "size", 0) or 0) for s in (info.siblings or [])}
            total_all = sum(size_lookup.get(fn, 0) for fn in files_to_get)
            dst_dir = config.MODELS_DIR / "llama_cpp" / repo_id.replace("/", "__")
            dst_dir.mkdir(parents=True, exist_ok=True)
            _set_dl_state(total_bytes=total_all, message=f"Preparing {len(files_to_get)} GGUF file(s) from {repo_id}...")

            cumulative_done = 0
            primary_local_path = dst_dir / files_to_get[0]
            with httpx.Client(timeout=httpx.Timeout(30.0, read=600.0), follow_redirects=True) as client:
                for idx_f, rf in enumerate(files_to_get, start=1):
                    if _DL_CANCEL_EVENT.is_set():
                        raise InterruptedError("Download canceled by user.")
                    dst_file = dst_dir / rf
                    dst_file.parent.mkdir(parents=True, exist_ok=True)
                    expected_f = size_lookup.get(rf, 0)
                    if dst_file.is_file() and (expected_f <= 0 or dst_file.stat().st_size == expected_f):
                        cumulative_done += dst_file.stat().st_size
                        pct = round((cumulative_done / total_all) * 100, 1) if total_all > 0 else 0.0
                        _set_dl_state(
                            downloaded_bytes=cumulative_done,
                            progress=pct,
                            message=f"[{idx_f}/{len(files_to_get)}] Already have {Path(rf).name}",
                        )
                        continue

                    url = hf_hub_url(repo_id=repo_id, filename=rf)
                    tmp = dst_file.with_name(f".{dst_file.name}.part")
                    _set_dl_state(tmp_path=str(tmp))
                    file_done = 0
                    try:
                        with client.stream("GET", url) as resp:
                            resp.raise_for_status()
                            f_total = int(resp.headers.get("content-length") or expected_f or 0)
                            with tmp.open("wb") as fh:
                                last_upd = 0.0
                                for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                                    if _DL_CANCEL_EVENT.is_set():
                                        raise InterruptedError("Download canceled by user.")
                                    fh.write(chunk)
                                    file_done += len(chunk)
                                    now = time.time()
                                    if now - last_upd >= 0.3:
                                        tot_now = cumulative_done + file_done
                                        denom = total_all if total_all > 0 else f_total
                                        pct = round((tot_now / denom) * 100, 1) if denom > 0 else 0.0
                                        _set_dl_state(
                                            downloaded_bytes=tot_now,
                                            progress=min(99.9, pct),
                                            message=f"[{idx_f}/{len(files_to_get)}] {Path(rf).name}: {pct:.0f}% ({_fmt_bytes(tot_now)} / {_fmt_bytes(denom)})"
                                            if denom
                                            else f"[{idx_f}/{len(files_to_get)}] {Path(rf).name}: {_fmt_bytes(tot_now)}",
                                        )
                                        last_upd = now
                        if _DL_CANCEL_EVENT.is_set():
                            raise InterruptedError("Download canceled by user.")
                        shutil.move(str(tmp), str(dst_file))
                        cumulative_done += dst_file.stat().st_size
                    finally:
                        if tmp.is_file():
                            tmp.unlink(missing_ok=True)
                        _set_dl_state(tmp_path="")

            _record_tracked_stt_repo(repo_id, engine="llama_cpp")
            _set_dl_state(
                status="ready",
                model_id=str(primary_local_path),
                downloaded_bytes=cumulative_done,
                total_bytes=total_all or cumulative_done,
                progress=100.0,
                message=f"GGUF ready: {primary_local_path.name} ({_fmt_bytes(cumulative_done)})",
            )
            return

        # engine in {"mlx_audio", "transformers"}: cancelable HF snapshot_download subprocess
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

        _record_tracked_stt_repo(repo_id, engine=engine)
        label = "MLX" if engine == "mlx_audio" else "Transformers"
        _set_dl_state(
            status="ready",
            model_id=repo_id,
            progress=100.0,
            message=f"{label} model cached: {repo_id}",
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
    """Start downloading an HF STT model (`.bin` for whisper_cpp or repo snapshot for MLX/Transformers)."""
    repo_id = repo_id.strip()
    if not repo_id:
        raise ValueError("repo_id is required.")

    existed_before = False
    if engine in _SNAPSHOT_ENGINES:
        repo_dir, _ = _hf_cache_paths(repo_id)
        existed_before = (repo_dir / "snapshots").is_dir() and any((repo_dir / "snapshots").iterdir())
    elif engine == "llama_cpp":
        dst_dir = config.MODELS_DIR / "llama_cpp" / repo_id.replace("/", "__")
        existed_before = dst_dir.is_dir() and any(dst_dir.rglob("*.gguf"))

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


def _segments_to_lrc(segments: list[dict[str, Any]]) -> str:
    """Convert timed segment dicts `{start, end, text}` into `[mm:ss.xx]` LRC lines."""
    lines: list[str] = []
    for seg in segments:
        txt = str(seg.get("text") or "").strip()
        start = seg.get("start")
        if not txt or start is None:
            continue
        total_cs = max(0, int(round(float(start) * 100)))
        total_secs, cs = divmod(total_cs, 100)
        mm, ss = divmod(total_secs, 60)
        lines.append(f"[{mm:02d}:{ss:02d}.{cs:02d}] {txt}")
    return "\n".join(lines)


def _resolve_hf_model_arg(model_id_or_path: str, engine: str) -> tuple[str, str]:
    """Resolve a local HF model selector value to `(display_label, local_snapshot_path)`."""
    installed = _list_local_hf_models(engine, guardrails=False)
    label = "MLX STT" if engine == "mlx_audio" else "Transformers audio"
    if not model_id_or_path.strip():
        if not installed:
            raise FileNotFoundError(
                f"No local {label} model found in HuggingFace cache. Search & download a model first."
            )
        return installed[0]["id"], installed[0]["path"]

    for item in installed:
        if model_id_or_path in (item["id"], item["path"]):
            return item["id"], item["path"]

    p = Path(model_id_or_path).expanduser()
    if p.exists():
        return p.name, str(p)
    raise FileNotFoundError(
        f"{label} model {model_id_or_path!r} is not downloaded locally. Download it from Search HF Repos first."
    )


def _convert_to_wav_16k(audio_src: Path, wav_16k: Path) -> None:
    ff = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(audio_src), "-vn", "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav_16k)],
        capture_output=True,
        text=True,
    )
    if ff.returncode != 0:
        raise RuntimeError(f"ffmpeg WAV conversion failed: {ff.stderr.strip()}")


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
    """Transcribe a local or remote audio track using whisper-cli, mlx_audio, or HF transformers."""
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
            if source_kind in {"sp", "am"} and not video_id and match_query:
                matched = ytm_service.resolve_spotify_match(match_query, duration_sec)
                dl_vid = matched["video_id"]
                dl_url = f"https://music.youtube.com/watch?v={dl_vid}" if dl_vid else matched["source_url"]
            if not dl_url:
                raise ValueError("No local audio file or stream URL provided for transcription.")
            try:
                audio_src, _ = ytm_service.download_audio_source(
                    dl_url,
                    td_path,
                    stem="src",
                    fmt_selector="bestaudio[protocol^=http]/bestaudio/best",
                )
            except Exception:
                if source_kind in {"sp", "am"} and not video_id and match_query:
                    sc_matched = ytm_service.resolve_spotify_match(match_query, duration_sec, skip_ytm=True)
                    audio_src, _ = ytm_service.download_audio_source(
                        sc_matched["source_url"],
                        td_path,
                        stem="src",
                        fmt_selector="bestaudio/best",
                    )
                else:
                    raise

        if engine == "mlx_audio":
            mlx_py = _find_mlx_python()
            if not mlx_py:
                raise RuntimeError("mlx_audio.stt is not available on system python3.")
            display_name, cli_model = _resolve_hf_model_arg(model_path_or_id, engine="mlx_audio")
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

        if engine == "transformers":
            tf_py = _find_transformers_python()
            if not tf_py:
                raise RuntimeError("`transformers` + `torch` are not available on system python3.")
            display_name, model_dir = _resolve_hf_model_arg(model_path_or_id, engine="transformers")
            wav_16k = td_path / "audio_16k.wav"
            _convert_to_wav_16k(audio_src, wav_16k)
            out_json = td_path / "tf_out.json"
            cmd = [
                tf_py,
                str(_RUNNER_PATH),
                "--model-dir",
                model_dir,
                "--audio",
                str(wav_16k),
                "--language",
                language or "auto",
                "--out-json",
                str(out_json),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0 or not out_json.is_file():
                err_txt = (res.stderr or "").strip() or (res.stdout or "").strip() or "unknown error"
                raise RuntimeError(f"transformers transcription failed: {err_txt.splitlines()[-1] if len(err_txt) > 600 else err_txt}")
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            lrc_text = _segments_to_lrc(payload.get("segments") or [])
            plain_text = str(payload.get("text") or "").strip()
            return {"engine": "transformers", "model": display_name, "lrc_text": lrc_text, "plain_text": plain_text}

        if engine == "llama_cpp":
            llama_bin = _find_llama_server()
            if not llama_bin:
                raise RuntimeError(
                    "Metal llama-server binary not found (~/.ytm_player/bin/llama_metal, LM Studio Metal backend, or PATH)."
                )
            installed_llama = list_local_llama_models(guardrails=False)
            selected_item = None
            if model_path_or_id.strip():
                for lm in installed_llama:
                    if model_path_or_id in (lm["id"], lm["path"], lm["name"]):
                        selected_item = lm
                        break
                if selected_item is None:
                    raw_p = Path(model_path_or_id).expanduser()
                    if raw_p.is_file():
                        mm_p = _find_local_mmproj_for_gguf(raw_p)
                        selected_item = {
                            "id": str(raw_p),
                            "name": raw_p.name,
                            "path": str(raw_p),
                            "mmproj_path": str(mm_p) if mm_p else "",
                        }
                    else:
                        raise FileNotFoundError(f"Local GGUF model not found: {model_path_or_id!r}")
            else:
                if not installed_llama:
                    raise FileNotFoundError(
                        "No local .gguf model found. Download an audio GGUF (+ mmproj) from Search HF Repos or LM Studio first."
                    )
                selected_item = installed_llama[0]

            wav_16k = td_path / "audio_16k.wav"
            _convert_to_wav_16k(audio_src, wav_16k)
            out_json = td_path / "llama_out.json"
            cmd = [
                sys.executable,
                str(_LLAMA_RUNNER_PATH),
                "--llama-bin",
                llama_bin,
                "--model",
                selected_item["path"],
                "--audio",
                str(wav_16k),
                "--language",
                language or "auto",
                "--out-json",
                str(out_json),
            ]
            if selected_item.get("mmproj_path"):
                cmd.extend(["--mmproj", selected_item["mmproj_path"]])
            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0 or not out_json.is_file():
                err_txt = (res.stderr or "").strip() or (res.stdout or "").strip() or "unknown error"
                raise RuntimeError(f"llama.cpp Metal transcription failed: {err_txt.splitlines()[-1] if len(err_txt) > 600 else err_txt}")
            payload = json.loads(out_json.read_text(encoding="utf-8"))
            lrc_text = _segments_to_lrc(payload.get("segments") or [])
            plain_text = str(payload.get("text") or "").strip()
            return {"engine": "llama_cpp", "model": selected_item["name"], "lrc_text": lrc_text, "plain_text": plain_text}

        if engine != "whisper_cpp":
            raise ValueError(f"Unsupported transcription engine: {engine!r}")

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
        _convert_to_wav_16k(audio_src, wav_16k)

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
