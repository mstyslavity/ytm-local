"""Subprocess runner for non-converted HuggingFace Transformers audio/ASR models (MPS / CPU)."""

from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import os
import re
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np


def _read_wav_16k(wav_path: Path) -> tuple[np.ndarray, int]:
    """Load a mono 16-bit PCM WAV file into a float32 numpy array in [-1, 1]."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sample width {sampwidth * 8} bits.")
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, sr


def _load_config_dict(model_dir: Path) -> dict[str, Any]:
    cfg_path = model_dir / "config.json"
    if not cfg_path.is_file():
        return {}
    try:
        return json.loads(cfg_path.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}


def _validate_checkpoint(model_dir: Path, cfg: dict[str, Any]) -> None:
    """Fail fast with actionable hints when a repo is not a PyTorch/Transformers checkpoint."""
    files = [p.name for p in model_dir.iterdir() if p.is_file()]
    has_torch_weights = any(
        name.endswith((".safetensors", ".bin", ".pt", ".pth"))
        and "adapter_model" not in name
        for name in files
    ) or (model_dir / "model.safetensors.index.json").is_file() or (model_dir / "pytorch_model.bin.index.json").is_file()
    has_nemo = any(name.endswith(".nemo") for name in files)
    has_onnx = any(name.endswith(".onnx") for name in files)
    has_npz = any(name.endswith(".npz") for name in files)
    has_oasr = any(name.endswith(".oasr") for name in files)

    quant = cfg.get("quantization") or cfg.get("quantization_config") or {}
    is_mlx_quant = (
        isinstance(quant, dict)
        and "bits" in quant
        and "group_size" in quant
        and "quant_method" not in quant
    )
    if is_mlx_quant or (has_npz and not has_torch_weights):
        raise RuntimeError(
            "This looks like an MLX-converted checkpoint rather than a PyTorch/Transformers repo. "
            "Switch Backend to `mlx-audio (Apple MLX)`."
        )
    if not has_torch_weights:
        if has_oasr:
            raise RuntimeError(
                "This repo distributes `.oasr` weights for OpenASR (`openasr`), not HuggingFace Transformers PyTorch "
                "(`.safetensors` + `config.json`). For Cohere Transcribe on Transformers, download "
                "`CohereLabs/cohere-transcribe-2.0` (open access) or `CohereLabs/cohere-transcribe-03-2026`."
            )
        if has_nemo:
            raise RuntimeError(
                "This repo distributes a NeMo (`.nemo`) archive without PyTorch/Transformers safetensors weights; "
                "use a Transformers-format checkpoint (or an MLX-converted variant under `mlx-audio`)."
            )
        if has_onnx:
            raise RuntimeError(
                "This repo only contains ONNX weights without PyTorch/Transformers weights."
            )
        if not (model_dir / "config.json").is_file():
            raise RuntimeError(
                f"No `config.json` or PyTorch weights found in {model_dir}."
            )


def _dtype_arg_kw(fn: Any, dtype_val: Any) -> dict[str, Any]:
    """Return `{dtype: ...}` or `{torch_dtype: ...}` matching the installed transformers version."""
    try:
        params = inspect.signature(fn).parameters
        if "dtype" in params:
            return {"dtype": dtype_val}
        if "torch_dtype" in params:
            return {"torch_dtype": dtype_val}
    except Exception:
        pass
    return {"dtype": dtype_val}


def _choose_device_and_dtype(cfg: dict[str, Any], force_cpu: bool = False) -> tuple[str, Any]:
    import torch

    if not force_cpu and getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        raw_dt = str(cfg.get("dtype") or cfg.get("torch_dtype") or "").lower()
        if raw_dt == "bfloat16":
            return "mps", torch.bfloat16
        return "mps", torch.float16
    return "cpu", torch.float32


def _import_local_module(py_path: Path, mod_name: str):
    spec = importlib.util.spec_from_file_location(mod_name, str(py_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not load {py_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _chunk_audio(wav: np.ndarray, sr: int, chunk_sec: float = 28.0) -> list[tuple[float, float, np.ndarray]]:
    """Split waveform into sequential chunks for models without built-in long-form timestamps."""
    chunk_samples = max(1, int(round(chunk_sec * sr)))
    total = len(wav)
    if total == 0:
        return []
    out: list[tuple[float, float, np.ndarray]] = []
    pos = 0
    while pos < total:
        end = min(total, pos + chunk_samples)
        seg = wav[pos:end]
        # Skip trailing near-silent sliver < 0.25s
        if len(seg) >= int(0.25 * sr) or not out:
            rms = float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0
            if rms >= 1e-5 or not out:
                out.append((pos / sr, end / sr, seg))
        pos = end
    return out


def _clean_text(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    if "<think>" in text:
        text = text[text.index("<think>") + len("<think>") :]
    text = re.sub(r"<\|.*?\|>", "", text)
    return " ".join(text.split()).strip()


def _load_auto_model_with_local_fallback(model_dir: Path, cfg: dict[str, Any], dtype_val: Any):
    """Load AutoConfig/AutoModel with trust_remote_code=True, falling back to local *.py classes."""
    from transformers import AutoConfig, AutoModel

    model_kwargs = _dtype_arg_kw(AutoModel.from_pretrained, dtype_val)
    auto_map = cfg.get("auto_map") or {}
    if isinstance(auto_map, dict) and auto_map.get("AutoModel"):
        config = AutoConfig.from_pretrained(str(model_dir), trust_remote_code=True)
        model = AutoModel.from_pretrained(
            str(model_dir),
            config=config,
            trust_remote_code=True,
            attn_implementation="eager",
            **model_kwargs,
        )
        return model, config

    # Some checkpoints (e.g. higgs-audio-v3-stt-v2) omit `auto_map` even though they ship modeling_*.py
    arch_names = [str(a) for a in (cfg.get("architectures") or [])]
    cfg_py = next(iter(sorted(model_dir.glob("configuration_*.py"))), None)
    mod_py = next(iter(sorted(model_dir.glob("modeling_*.py"))), None)
    if cfg_py and mod_py and arch_names:
        sys.path.insert(0, str(model_dir))
        try:
            cfg_mod = _import_local_module(cfg_py, "_hf_local_cfg")
            config_cls = next(
                (
                    getattr(cfg_mod, name)
                    for name in dir(cfg_mod)
                    if name.endswith("Config") and callable(getattr(cfg_mod, name))
                ),
                None,
            )
            config = config_cls.from_pretrained(str(model_dir)) if config_cls else AutoConfig.from_pretrained(
                str(model_dir), trust_remote_code=True
            )
            mdl_mod = _import_local_module(mod_py, "_hf_local_mdl")
            model_cls = next(
                (getattr(mdl_mod, a) for a in arch_names if hasattr(mdl_mod, a)),
                None,
            )
            if model_cls is not None:
                model = model_cls.from_pretrained(
                    str(model_dir),
                    config=config,
                    attn_implementation="eager",
                    **model_kwargs,
                )
                return model, config
        finally:
            if sys.path and sys.path[0] == str(model_dir):
                sys.path.pop(0)

    config = AutoConfig.from_pretrained(str(model_dir), trust_remote_code=True)
    model = AutoModel.from_pretrained(
        str(model_dir),
        config=config,
        trust_remote_code=True,
        attn_implementation="eager",
        **model_kwargs,
    )
    return model, config


def _run_custom_transcribe_script(
    model_dir: Path,
    cfg: dict[str, Any],
    wav: np.ndarray,
    sr: int,
    language: str,
    device: str,
    dtype_val: Any,
) -> dict[str, Any]:
    """Run checkpoints that bundle their own `transcribe.py` helper (e.g. Boson Higgs Audio v3 STT)."""
    from transformers import AutoTokenizer

    sys.path.insert(0, str(model_dir))
    try:
        model, _ = _load_auto_model_with_local_fallback(model_dir, cfg, dtype_val)
        model = model.to(device)
        model.eval()
        tokenizer = AutoTokenizer.from_pretrained(str(model_dir), trust_remote_code=True)
        transcribe_mod = _import_local_module(model_dir / "transcribe.py", "_hf_local_transcribe")
        transcribe_fn = getattr(transcribe_mod, "transcribe", None)
        if not callable(transcribe_fn):
            raise RuntimeError("Bundled `transcribe.py` does not expose a callable `transcribe(...)`.")

        sig = inspect.signature(transcribe_fn)
        extra_kw: dict[str, Any] = {}
        if "user_prompt" in sig.parameters and language and language != "auto":
            base_prompt = getattr(transcribe_mod, "DEFAULT_PROMPT", "Transcribe the speech.")
            extra_kw["user_prompt"] = f"{base_prompt} Language: {language}."

        segments: list[dict[str, Any]] = []
        texts: list[str] = []
        for start_s, end_s, chunk in _chunk_audio(wav, sr, chunk_sec=28.0):
            txt = transcribe_fn(model, tokenizer, chunk, sample_rate=sr, **extra_kw)
            cleaned = _clean_text(str(txt or ""))
            if cleaned:
                segments.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": cleaned})
                texts.append(cleaned)
        return {
            "segments": segments,
            "text": "\n".join(texts).strip(),
            "device": device,
            "strategy": "custom_transcribe_py",
        }
    finally:
        if sys.path and sys.path[0] == str(model_dir):
            sys.path.pop(0)


def _is_device_or_dtype_error(exc: Exception) -> bool:
    """Detect MPS / half / bfloat16 runtime failures without false-matching words like `timestamps`."""
    msg = str(exc).lower()
    if re.search(r"\bmps\b", msg):
        return True
    return any(
        tok in msg
        for tok in (
            "bfloat16",
            "float16",
            "half precision",
            "placeholder storage",
            "not implemented for",
            "metal",
        )
    )


def _run_asr_pipeline(
    model_dir: Path,
    cfg: dict[str, Any],
    wav: np.ndarray,
    sr: int,
    language: str,
    device: str,
    dtype_val: Any,
) -> dict[str, Any]:
    """Run standard HuggingFace `pipeline('automatic-speech-recognition')`."""
    from transformers import pipeline

    pipe_kw = _dtype_arg_kw(pipeline, dtype_val)
    pipe_kw["trust_remote_code"] = True
    asr = pipeline(
        "automatic-speech-recognition",
        model=str(model_dir),
        device=device,
        **pipe_kw,
    )

    model_type = str(cfg.get("model_type") or "").lower()
    base_call_kw: dict[str, Any] = {"chunk_length_s": 30, "ignore_warning": True}
    if language and language != "auto" and model_type in {"whisper", "seamless_m4t", "seamless_m4t_v2"}:
        gen_kw = {"language": language}
        if model_type == "whisper":
            gen_kw["task"] = "transcribe"
        base_call_kw["generate_kwargs"] = gen_kw

    audio_input = {"array": wav, "sampling_rate": sr}
    result: Any = None
    attempts = [
        {**base_call_kw, "return_timestamps": True},
        {**base_call_kw, "return_timestamps": "word"},
        {**base_call_kw},
        {"ignore_warning": True, "return_timestamps": True},
        {"ignore_warning": True, "return_timestamps": "word"},
        {"ignore_warning": True},
        {},
    ]
    last_exc: Exception | None = None
    for kw in attempts:
        try:
            result = asr(audio_input, **kw)
            break
        except Exception as exc:
            last_exc = exc
            # If the exception is a device/dtype failure, propagate so outer handler can retry on CPU
            if _is_device_or_dtype_error(exc):
                raise
            continue

    if result is None:
        # Manual chunk fallback if whole-audio pipeline call failed (e.g. model lacks internal chunking)
        segments: list[dict[str, Any]] = []
        texts: list[str] = []
        for start_s, end_s, chunk in _chunk_audio(wav, sr, chunk_sec=28.0):
            try:
                out = asr({"array": chunk, "sampling_rate": sr})
            except Exception:
                if last_exc:
                    raise last_exc
                raise
            txt = _clean_text(str(out.get("text") if isinstance(out, dict) else out))
            if txt:
                segments.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": txt})
                texts.append(txt)
        return {
            "segments": segments,
            "text": "\n".join(texts).strip(),
            "device": device,
            "strategy": "pipeline_chunked",
        }

    segments_out: list[dict[str, Any]] = []
    if isinstance(result, dict):
        chunks = result.get("chunks") or []
        for ch in chunks:
            ts = ch.get("timestamp")
            txt = _clean_text(str(ch.get("text") or ""))
            if not txt:
                continue
            if isinstance(ts, (list, tuple)) and len(ts) == 2 and ts[0] is not None:
                start_s = float(ts[0])
                end_s = float(ts[1]) if ts[1] is not None else start_s
                segments_out.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": txt})
        full_text = _clean_text(str(result.get("text") or ""))
        if not full_text and segments_out:
            full_text = "\n".join(s["text"] for s in segments_out)
    else:
        full_text = _clean_text(str(result))

    return {
        "segments": segments_out,
        "text": full_text,
        "device": device,
        "strategy": "pipeline_asr",
    }


def _load_multimodal_audio_model(model_dir: Path, dtype_val: Any):
    import transformers

    candidates = [
        "AutoModelForSpeechSeq2Seq",
        "AutoModelForMultimodalLM",
        "AutoModelForImageTextToText",
        "AutoModelForCausalLM",
        "AutoModel",
    ]
    last_err: Exception | None = None
    for cls_name in candidates:
        cls = getattr(transformers, cls_name, None)
        if cls is None:
            continue
        kw = _dtype_arg_kw(cls.from_pretrained, dtype_val)
        try:
            return cls.from_pretrained(
                str(model_dir),
                trust_remote_code=True,
                attn_implementation="eager",
                **kw,
            )
        except Exception as exc:
            last_err = exc
            continue
    if last_err:
        raise last_err
    raise RuntimeError("No compatible AutoModel class could load this checkpoint.")


def _run_multimodal_fallback(
    model_dir: Path,
    wav: np.ndarray,
    sr: int,
    language: str,
    device: str,
    dtype_val: Any,
) -> dict[str, Any]:
    """Fallback for Audio-LLM / multimodal models using AutoProcessor + model.generate()."""
    import torch
    from transformers import AutoProcessor

    processor = AutoProcessor.from_pretrained(str(model_dir), trust_remote_code=True)
    model = _load_multimodal_audio_model(model_dir, dtype_val).to(device)
    model.eval()

    prompt_txt = "Transcribe the audio accurately."
    if language and language != "auto":
        prompt_txt = f"Transcribe the audio accurately in language '{language}'."

    segments: list[dict[str, Any]] = []
    texts: list[str] = []

    for start_s, end_s, chunk in _chunk_audio(wav, sr, chunk_sec=28.0):
        inputs = None
        if hasattr(processor, "apply_chat_template"):
            try:
                messages = [
                    {
                        "role": "user",
                        "content": [
                            {"type": "audio", "audio": chunk},
                            {"type": "text", "text": prompt_txt},
                        ],
                    }
                ]
                try:
                    inputs = processor.apply_chat_template(
                        messages,
                        add_generation_prompt=True,
                        tokenize=True,
                        return_dict=True,
                        return_tensors="pt",
                    )
                except Exception:
                    rendered = processor.apply_chat_template(
                        messages,
                        add_generation_prompt=True,
                        tokenize=False,
                    )
                    inputs = processor(
                        text=rendered,
                        audio=chunk,
                        sampling_rate=sr,
                        return_tensors="pt",
                        padding=True,
                    )
            except Exception:
                inputs = None

        if inputs is None:
            try:
                inputs = processor(audio=chunk, sampling_rate=sr, return_tensors="pt")
            except Exception:
                inputs = processor(chunk, sampling_rate=sr, return_tensors="pt")

        inputs = {
            k: (v.to(device=device, dtype=dtype_val) if isinstance(v, torch.Tensor) and v.is_floating_point() else (v.to(device) if isinstance(v, torch.Tensor) else v))
            for k, v in inputs.items()
        }
        in_len = inputs["input_ids"].shape[1] if "input_ids" in inputs and hasattr(inputs["input_ids"], "shape") else 0

        with torch.inference_mode():
            gen_ids = model.generate(**inputs, max_new_tokens=1024, do_sample=False)

        if in_len and hasattr(gen_ids, "shape") and gen_ids.shape[1] > in_len:
            gen_ids = gen_ids[:, in_len:]
        decoded = processor.batch_decode(gen_ids, skip_special_tokens=True)
        cleaned = _clean_text(decoded[0] if decoded else "")
        if cleaned:
            segments.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": cleaned})
            texts.append(cleaned)

    return {
        "segments": segments,
        "text": "\n".join(texts).strip(),
        "device": device,
        "strategy": "multimodal_generate",
    }


def transcribe_file(model_dir: Path, audio_wav: Path, language: str) -> dict[str, Any]:
    """Run transcription via the appropriate HuggingFace Transformers path with CPU fallback."""
    cfg = _load_config_dict(model_dir)
    _validate_checkpoint(model_dir, cfg)
    wav, sr = _read_wav_16k(audio_wav)

    has_transcribe_py = (model_dir / "transcribe.py").is_file()

    for force_cpu in (False, True):
        device, dtype_val = _choose_device_and_dtype(cfg, force_cpu=force_cpu)
        try:
            if has_transcribe_py:
                return _run_custom_transcribe_script(model_dir, cfg, wav, sr, language, device, dtype_val)
            try:
                return _run_asr_pipeline(model_dir, cfg, wav, sr, language, device, dtype_val)
            except Exception as pipe_exc:
                # Fall back to multimodal AutoProcessor + generate if pipeline rejects custom/multimodal arch
                if _is_device_or_dtype_error(pipe_exc):
                    raise
                return _run_multimodal_fallback(model_dir, wav, sr, language, device, dtype_val)
        except Exception as exc:
            if not force_cpu and device == "mps":
                # Retry cleanly on CPU fp32 if MPS hits an unsupported op or dtype error
                continue
            raise exc

    raise RuntimeError("Transformers transcription failed on both MPS and CPU.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Transcribe audio using HuggingFace Transformers")
    parser.add_argument("--model-dir", required=True, help="Local HF model snapshot directory")
    parser.add_argument("--audio", required=True, help="Input 16kHz mono WAV path")
    parser.add_argument("--language", default="auto", help="Language hint or auto")
    parser.add_argument("--out-json", required=True, help="Output JSON result path")
    args = parser.parse_args()

    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    res = transcribe_file(Path(args.model_dir), Path(args.audio), args.language.strip() or "auto")
    Path(args.out_json).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
