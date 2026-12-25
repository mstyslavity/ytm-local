"""Subprocess runner for llama.cpp Metal GGUF (+ mmproj) audio transcription via `llama-server`."""

from __future__ import annotations

import argparse
import array
import base64
import io
import json
import math
import re
import socket
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any

import httpx


def _read_wav_16k(wav_path: Path) -> tuple[array.array, int]:
    """Load a mono 16-bit PCM WAV file into a signed int16 stdlib `array('h')`."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw = wf.readframes(wf.getnframes())
    if sampwidth != 2:
        raise ValueError(f"Expected 16-bit PCM WAV, got sample width {sampwidth * 8} bits.")
    pcm = array.array("h")
    pcm.frombytes(raw)
    if sys.byteorder != "little":
        pcm.byteswap()
    if channels > 1:
        mono = array.array("h", (sum(pcm[i : i + channels]) // channels for i in range(0, len(pcm) - channels + 1, channels)))
        return mono, sr
    return pcm, sr


def _encode_wav_bytes(chunk: array.array, sr: int) -> bytes:
    """Serialize signed int16 mono PCM chunk to WAV bytes."""
    buf = io.BytesIO()
    out_arr = chunk
    if sys.byteorder != "little":
        out_arr = array.array("h", chunk)
        out_arr.byteswap()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(out_arr.tobytes())
    return buf.getvalue()


def _chunk_rms(seg: array.array) -> float:
    n = len(seg)
    if n == 0:
        return 0.0
    # Sample step 4 for fast silence check on 16kHz audio
    step = 4 if n > 4000 else 1
    acc = 0.0
    cnt = 0
    for i in range(0, n, step):
        v = seg[i] / 32768.0
        acc += v * v
        cnt += 1
    return math.sqrt(acc / max(1, cnt))


def _chunk_audio(wav: array.array, sr: int, chunk_sec: float = 28.0) -> list[tuple[float, float, array.array]]:
    """Split waveform into sequential chunks suitable for bounded audio encoder windows."""
    chunk_samples = max(1, int(round(chunk_sec * sr)))
    total = len(wav)
    if total == 0:
        return []
    out: list[tuple[float, float, array.array]] = []
    pos = 0
    while pos < total:
        end = min(total, pos + chunk_samples)
        seg = wav[pos:end]
        if len(seg) >= int(0.25 * sr) or not out:
            if _chunk_rms(seg) >= 1e-5 or not out:
                out.append((pos / sr, end / sr, seg))
        pos = end
    return out


def _clean_text(text: str) -> str:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    if "<think>" in text:
        text = text[text.index("<think>") + len("<think>") :]
    text = re.sub(r"<\|.*?\|>", "", text)
    return " ".join(text.split()).strip()


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _find_sibling_mmproj(model_path: Path) -> Path | None:
    """Find best matching `mmproj*.gguf` alongside a local model GGUF file."""
    parent = model_path.parent
    if not parent.is_dir():
        return None
    candidates = [p for p in sorted(parent.iterdir()) if p.is_file() and p.name.lower().endswith(".gguf") and "mmproj" in p.name.lower()]
    if not candidates:
        return None

    mlow = model_path.name.lower()
    # Try matching base stem / quant hint first
    for qtok in ("bf16", "f16", "q8_0", "q6_k", "q5_k_m", "q4_k_m"):
        if qtok in mlow:
            for c in candidates:
                if qtok in c.name.lower():
                    return c
    for pref in ("q8_0", "f16", "bf16", "fp16"):
        for c in candidates:
            if pref in c.name.lower():
                return c
    return candidates[0]


def _wait_for_server(base_url: str, proc: subprocess.Popen[str], log_path: Path, timeout_s: float = 180.0) -> None:
    deadline = time.time() + timeout_s
    last_err = ""
    with httpx.Client(timeout=2.0) as client:
        while time.time() < deadline:
            rc = proc.poll()
            if rc is not None:
                log_tail = ""
                try:
                    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    log_tail = "\n".join(lines[-20:])
                except Exception:
                    pass
                low = log_tail.lower()
                if "missing tensor" in low or "unknown model architecture" in low or "failed to load model" in low:
                    raise RuntimeError(
                        "llama-server could not load this GGUF checkpoint. Note: `transcribe.cpp` / `CrispASR` "
                        "monolithic GGUFs require their own CLI, whereas `llama.cpp` expects standard GGUF + `mmproj` "
                        "(e.g. `ggml-org/cohere-transcribe-2.0-GGUF`, `ggml-org/Qwen3-ASR-1.7B-GGUF`, `ggml-org/VibeVoice-ASR-GGUF`).\n"
                        f"Details: {log_tail[-400:]}"
                    )
                raise RuntimeError(f"llama-server exited early (code {rc}): {log_tail[-500:]}")
            try:
                resp = client.get(f"{base_url}/health")
                if resp.status_code == 200:
                    data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
                    if not data or data.get("status") in {"ok", None}:
                        return
            except Exception as exc:
                last_err = str(exc)
            time.sleep(0.25)
    raise RuntimeError(f"Timed out waiting for llama-server readiness ({last_err}).")


def _transcribe_chunk_endpoint(client: httpx.Client, base_url: str, wav_bytes: bytes, language: str) -> tuple[bool, str, str]:
    """Try OpenAI `/v1/audio/transcriptions` first; return `(ok, text, error_detail)`."""
    data: dict[str, str] = {"response_format": "json"}
    if language and language.lower() != "auto":
        data["language"] = language
    try:
        resp = client.post(
            f"{base_url}/v1/audio/transcriptions",
            data=data,
            files={"file": ("audio.wav", wav_bytes, "audio/wav")},
            timeout=180.0,
        )
        if resp.status_code == 200:
            payload = resp.json()
            txt = payload.get("text", "") if isinstance(payload, dict) else str(payload)
            return True, _clean_text(str(txt or "")), ""
        return False, "", f"HTTP {resp.status_code}: {resp.text[:300]}"
    except Exception as exc:
        return False, "", str(exc)


def _transcribe_chunk_chat(client: httpx.Client, base_url: str, wav_bytes: bytes, language: str) -> str:
    """Fallback OpenAI `/v1/chat/completions` with `input_audio` for Omni / Audio-LLM GGUFs."""
    b64 = base64.b64encode(wav_bytes).decode("ascii")
    prompt = "Transcribe all speech or sung vocals in this audio verbatim. Return only the transcription text."
    if language and language.lower() != "auto":
        prompt = f"Transcribe all speech or vocals in this audio verbatim (language: {language}). Return only the transcription text."
    payload = {
        "temperature": 0.0,
        "max_tokens": 1024,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "input_audio", "input_audio": {"data": b64, "format": "wav"}},
                    {"type": "text", "text": prompt},
                ],
            }
        ],
    }
    resp = client.post(f"{base_url}/v1/chat/completions", json=payload, timeout=180.0)
    if resp.status_code != 200:
        detail = resp.text[:400]
        if "does not support audio input" in detail.lower() or "need to provide the mmproj" in detail.lower():
            raise RuntimeError(
                "Loaded GGUF has no audio projector (`mmproj`) or does not support audio input. "
                "Pair it with an `mmproj*.gguf` file or choose a `ggml-org/*-GGUF` audio+mmproj repo."
            )
        raise RuntimeError(f"llama-server /v1/chat/completions error {resp.status_code}: {detail}")
    data = resp.json()
    choices = data.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    return _clean_text(str(msg.get("content") or ""))


def transcribe_file(
    llama_bin: Path,
    model_path: Path,
    audio_wav: Path,
    language: str,
    mmproj_path: Path | None = None,
    ctx_size: int = 8192,
) -> dict[str, Any]:
    if not llama_bin.is_file():
        raise FileNotFoundError(f"llama-server binary not found: {llama_bin}")
    if not model_path.is_file():
        raise FileNotFoundError(f"GGUF model not found: {model_path}")

    resolved_mmproj = mmproj_path if (mmproj_path and mmproj_path.is_file()) else _find_sibling_mmproj(model_path)
    wav, sr = _read_wav_16k(audio_wav)
    chunks = _chunk_audio(wav, sr, chunk_sec=28.0)
    if not chunks:
        return {"segments": [], "text": "", "strategy": "empty"}

    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    log_path = audio_wav.parent / "llama_server.log"

    cmd = [
        str(llama_bin),
        "-m",
        str(model_path),
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-ngl",
        "99",
        "-fa",
        "auto",
        "-c",
        str(max(2048, ctx_size)),
        "--no-webui",
    ]
    if resolved_mmproj is not None:
        cmd.extend(["--mmproj", str(resolved_mmproj)])
    else:
        cmd.append("--no-mmproj-auto")

    log_fh = log_path.open("w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        cmd,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        _wait_for_server(base_url, proc, log_path)
        segments: list[dict[str, Any]] = []
        texts: list[str] = []
        strategy = "audio_transcriptions"
        use_chat_fallback = False

        with httpx.Client(timeout=180.0) as client:
            for start_s, end_s, chunk in chunks:
                wav_bytes = _encode_wav_bytes(chunk, sr)
                txt = ""
                if not use_chat_fallback:
                    ok, txt, err = _transcribe_chunk_endpoint(client, base_url, wav_bytes, language)
                    if not ok:
                        if "does not support audio input" in err.lower() or "need to provide the mmproj" in err.lower():
                            raise RuntimeError(
                                "This GGUF checkpoint lacks an active audio encoder (`mmproj` missing or text-only GGUF)."
                            )
                        use_chat_fallback = True
                        strategy = "chat_input_audio"
                if use_chat_fallback:
                    txt = _transcribe_chunk_chat(client, base_url, wav_bytes, language)

                if txt:
                    segments.append({"start": round(start_s, 3), "end": round(end_s, 3), "text": txt})
                    texts.append(txt)

        return {
            "segments": segments,
            "text": "\n".join(texts).strip(),
            "strategy": strategy,
            "mmproj": resolved_mmproj.name if resolved_mmproj else "",
        }
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            log_fh.close()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Transcribe audio via llama.cpp Metal llama-server (.gguf)")
    parser.add_argument("--llama-bin", required=True, help="Path to llama-server binary")
    parser.add_argument("--model", required=True, help="Local .gguf model path")
    parser.add_argument("--mmproj", default="", help="Optional paired mmproj*.gguf path")
    parser.add_argument("--audio", required=True, help="Input 16kHz mono WAV path")
    parser.add_argument("--language", default="auto", help="Language hint or auto")
    parser.add_argument("--ctx-size", type=int, default=8192, help="Server context size")
    parser.add_argument("--out-json", required=True, help="Output JSON result path")
    args = parser.parse_args()

    res = transcribe_file(
        llama_bin=Path(args.llama_bin),
        model_path=Path(args.model),
        mmproj_path=Path(args.mmproj) if args.mmproj.strip() else None,
        audio_wav=Path(args.audio),
        language=args.language.strip() or "auto",
        ctx_size=args.ctx_size,
    )
    Path(args.out_json).write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
