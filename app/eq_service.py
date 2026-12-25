"""16-Band ISO EQ engine, open-source AutoEq GitHub index client, and EqualizerAPO/Wavelet preset parser."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import httpx

from . import config

EQ_FREQS_16: list[int] = [
    20, 32, 50, 80, 125, 200, 315, 500,
    800, 1250, 2000, 3150, 5000, 8000, 12500, 16000,
]
EQ_LABELS_16: list[str] = [
    "20", "32", "50", "80", "125", "200", "315", "500",
    "800", "1.2k", "2k", "3.1k", "5k", "8k", "12.5k", "16k",
]

AUTOEQ_INDEX_URL = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/INDEX.md"
AUTOEQ_RAW_BASE = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results/"

_INDEX_LOCK = threading.Lock()
_INDEX_MEM: list[dict[str, str]] = []
_INDEX_LOADED_AT: float = 0.0

# Curated fallback list if GitHub is unreachable offline (and promoted defaults)
BUILTIN_AUTOEQ_FALLBACK: list[dict[str, str]] = [
    {"name": "Google Pixel Buds Pro 2", "source": "Rtings on Bruel & Kjaer 5128", "rel": "Rtings/Bruel%20&%20Kjaer%205128%20in-ear/Google%20Pixel%20Buds%20Pro%202", "preamp": "-5.5", "gains": "-2.0,-1.0,-1.0,-1.0,-0.5,-0.5,-1.5,1.5,3.0,0.5,0.0,2.0,-3.5,-4.0,2.5,7.0"},
    {"name": "Google Pixel Buds Pro 2 (DHRME)", "source": "DHRME", "rel": "DHRME/in-ear/Google%20Pixel%20Buds%20Pro%202", "preamp": "-3.0", "gains": "3.0,2.0,2.0,1.0,1.0,0.5,0.0,0.5,1.5,-3.5,-0.5,2.0,-1.5,0.5,-0.5,-1.0"},
    {"name": "Apple AirPods 4 (ANC on)", "source": "Rtings on Bruel & Kjaer 5128", "rel": "Rtings/Bruel%20&%20Kjaer%205128%20earbud/Apple%20AirPods%204%20(ANC%20on)", "preamp": "-6.0", "gains": "10.0,1.0,-1.5,-1.5,-2.0,-1.5,-1.5,-1.0,-0.5,-2.5,-0.5,5.0,5.5,-0.5,-1.5,-2.5"},
    {"name": "Sennheiser HD 600", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-6.3", "gains": "4.5,5.0,3.5,1.0,-1.0,-1.0,-0.5,0.5,-1.0,-0.5,0.0,1.0,0.0,1.5,-0.5,-1.0"},
    {"name": "Sennheiser HD 650 / HD 6XX", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-6.0", "gains": "5.0,4.5,3.0,0.5,-1.5,-1.0,0.0,0.5,0.0,0.5,1.5,2.0,1.0,2.5,1.0,0.5"},
    {"name": "Sony WH-1000XM4", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-5.5", "gains": "-2.0,-3.5,-5.0,-4.5,-2.5,-0.5,1.0,2.5,3.0,2.0,1.0,2.5,3.5,2.0,1.5,0.5"},
    {"name": "Sony WH-1000XM5", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-5.0", "gains": "-1.5,-3.0,-4.5,-4.0,-2.0,0.0,1.0,2.5,2.5,1.5,1.0,2.0,3.0,2.5,1.5,1.0"},
    {"name": "Apple AirPods Pro 2", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-3.5", "gains": "1.5,1.0,0.5,0.0,-1.0,-1.5,-0.5,0.5,1.0,1.5,2.0,1.0,0.5,-1.0,1.5,2.0"},
    {"name": "Beyerdynamic DT 770 Pro (80/250 Ohm)", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-5.8", "gains": "3.0,2.5,1.0,-1.0,-2.0,1.5,2.0,0.5,0.0,0.5,2.0,1.0,-2.5,-4.5,-1.0,0.0"},
    {"name": "Beyerdynamic DT 990 Pro", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-6.2", "gains": "5.0,4.5,2.5,0.0,-2.0,-1.5,0.0,1.0,1.5,1.5,0.5,-2.0,-4.0,-5.5,-2.0,-0.5"},
    {"name": "Audio-Technica ATH-M50x", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-4.8", "gains": "2.0,1.0,-1.0,-2.0,-1.5,0.5,2.0,2.0,1.0,0.5,-0.5,0.5,-1.5,-2.0,1.0,1.5"},
    {"name": "Koss Porta Pro", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-6.4", "gains": "6.0,4.5,1.5,-2.0,-3.5,-2.5,-0.5,0.5,1.5,2.0,3.0,4.0,4.5,3.5,2.5,1.5"},
    {"name": "Moondrop Blessing 2 / Dusk", "source": "crinacle (built-in)", "rel": "", "preamp": "-2.5", "gains": "2.0,2.0,1.5,0.5,-0.5,-0.5,0.0,0.5,0.0,-0.5,-1.0,-0.5,0.0,1.0,1.5,1.0"},
    {"name": "Hifiman Sundara", "source": "oratory1990 (built-in)", "rel": "", "preamp": "-6.5", "gains": "5.5,5.0,3.5,1.5,0.0,-0.5,-0.5,0.5,1.0,2.0,2.5,0.0,-1.5,-2.5,0.5,1.0"},
    {"name": "Apple EarPods / Buds Flat", "source": "AutoEq Target (built-in)", "rel": "", "preamp": "-5.0", "gains": "5.5,4.5,3.0,1.0,-0.5,-1.0,0.0,0.5,0.5,-0.5,-1.5,0.0,1.5,2.0,2.5,2.0"},
]


def _biquad_mag_db(f_hz: float, fc_hz: float, gain_db: float, q: float, ftype: str, fs: float = 48000.0) -> float:
    """Magnitude response (dB) at frequency f_hz using RBJ Audio EQ Cookbook coefficients."""
    if f_hz <= 0 or fc_hz <= 0 or abs(gain_db) < 1e-4:
        return 0.0
    fc = min(float(fc_hz), fs * 0.48)
    w = 2.0 * math.pi * f_hz / fs
    w0 = 2.0 * math.pi * fc / fs
    cos_w0 = math.cos(w0)
    sin_w0 = math.sin(w0)
    A = 10.0 ** (gain_db / 40.0)
    q_safe = max(0.2, float(q or 1.41))
    alpha = sin_w0 / (2.0 * q_safe)
    ft = ftype.upper()

    if ft in {"LSC", "LS", "LOWSHELF"}:
        two_sqrt_a_alpha = 2.0 * math.sqrt(max(A, 1e-6)) * alpha
        b0 = A * ((A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha)
        b1 = 2.0 * A * ((A - 1.0) - (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha)
        a0 = (A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        a1 = -2.0 * ((A - 1.0) + (A + 1.0) * cos_w0)
        a2 = (A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha
    elif ft in {"HSC", "HS", "HIGHSHELF"}:
        two_sqrt_a_alpha = 2.0 * math.sqrt(max(A, 1e-6)) * alpha
        b0 = A * ((A + 1.0) + (A - 1.0) * cos_w0 + two_sqrt_a_alpha)
        b1 = -2.0 * A * ((A - 1.0) + (A + 1.0) * cos_w0)
        b2 = A * ((A + 1.0) + (A - 1.0) * cos_w0 - two_sqrt_a_alpha)
        a0 = (A + 1.0) - (A - 1.0) * cos_w0 + two_sqrt_a_alpha
        a1 = 2.0 * ((A - 1.0) - (A + 1.0) * cos_w0)
        a2 = (A + 1.0) - (A - 1.0) * cos_w0 - two_sqrt_a_alpha
    else:
        # Peaking EQ
        b0 = 1.0 + alpha * A
        b1 = -2.0 * cos_w0
        b2 = 1.0 - alpha * A
        a0 = 1.0 + alpha / A
        a1 = -2.0 * cos_w0
        a2 = 1.0 - alpha / A

    if abs(a0) < 1e-12:
        return 0.0
    b0 /= a0; b1 /= a0; b2 /= a0; a1 /= a0; a2 /= a0
    cw, c2w = math.cos(w), math.cos(2.0 * w)
    sw, s2w = math.sin(w), math.sin(2.0 * w)
    nr = b0 + b1 * cw + b2 * c2w
    ni = -b1 * sw - b2 * s2w
    dr = 1.0 + a1 * cw + a2 * c2w
    di = -a1 * sw - a2 * s2w
    den = dr * dr + di * di
    if den < 1e-15:
        return 0.0
    return 10.0 * math.log10(max((nr * nr + ni * ni) / den, 1e-12))


def _solve_linear_system(mat: list[list[float]], rhs: list[float]) -> list[float]:
    """Pure-Python Gauss-Jordan solver for small dense linear systems."""
    n = len(rhs)
    aug = [row[:] + [rhs[i]] for i, row in enumerate(mat)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(aug[r][col]))
        aug[col], aug[piv] = aug[piv], aug[col]
        div = aug[col][col]
        if abs(div) < 1e-10:
            continue
        for c in range(col, n + 1):
            aug[col][c] /= div
        for r in range(n):
            if r != col and abs(aug[r][col]) > 1e-12:
                fac = aug[r][col]
                for c in range(col, n + 1):
                    aug[r][c] -= fac * aug[col][c]
    return [aug[i][n] for i in range(n)]


def fit_curve_to_16_bands(eval_freqs: list[float], target_dbs: list[float]) -> list[float]:
    """Fit arbitrary target frequency-response curve onto our 16 ISO bands in [-12, +12] dB."""
    n_bands = len(EQ_FREQS_16)
    n_pts = len(eval_freqs)
    if n_pts == 0:
        return [0.0] * n_bands

    # Normalized basis matrix A[i][j] = response of band j (+1 dB) at eval_freqs[i]
    A = []
    for f in eval_freqs:
        row = []
        for j, fc in enumerate(EQ_FREQS_16):
            ft = "LSC" if j == 0 else ("HSC" if j == n_bands - 1 else "PK")
            q = 0.707 if j in (0, n_bands - 1) else 2.1
            row.append(_biquad_mag_db(f, fc, 1.0, q, ft))
        A.append(row)

    # Regularized normal equations (A^T A + lam*I) g = A^T target
    lam = 0.08
    ata = [[0.0] * n_bands for _ in range(n_bands)]
    atb = [0.0] * n_bands
    for j in range(n_bands):
        for k in range(n_bands):
            s = sum(A[i][j] * A[i][k] for i in range(n_pts))
            ata[j][k] = s + (lam if j == k else 0.0)
        atb[j] = sum(A[i][j] * target_dbs[i] for i in range(n_pts))

    raw = _solve_linear_system(ata, atb)
    return [max(-12.0, min(12.0, round(val * 2.0) / 2.0)) for val in raw]


def _interp_curve(points: list[tuple[float, float]], f: float) -> float:
    """Log-frequency piecewise linear interpolation."""
    if not points:
        return 0.0
    if f <= points[0][0]:
        return points[0][1]
    if f >= points[-1][0]:
        return points[-1][1]
    lf = math.log10(f)
    for idx in range(len(points) - 1):
        f0, g0 = points[idx]
        f1, g1 = points[idx + 1]
        if f0 <= f <= f1:
            lf0 = math.log10(max(f0, 1.0))
            lf1 = math.log10(max(f1, 1.01))
            t = (lf - lf0) / max(lf1 - lf0, 1e-6)
            return g0 + (g1 - g0) * t
    return 0.0


def parse_preset_text(text: str, filename: str = "") -> dict[str, Any]:
    """Parse EqualizerAPO ParametricEQ/GraphicEQ, AutoEq CSV, Wavelet, or YTM JSON preset into 16 bands."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("Uploaded preset file is empty.")

    stem = Path(filename).stem.strip() if filename else "Imported Preset"
    stem = re.sub(r"[\s_-]*(ParametricEQ|FixedBandEQ|GraphicEQ)$", "", stem, flags=re.I).strip() or "Imported Preset"

    # 1. JSON format (YTM Local 10/16 band or AutoEq/Poweramp JSON)
    if raw.startswith("{") or raw.startswith("["):
        try:
            obj = json.loads(raw)
            if isinstance(obj, list) and len(obj) == 16 and all(isinstance(x, (int, float)) for x in obj):
                gains = [max(-12.0, min(12.0, round(float(x) * 2.0) / 2.0)) for x in obj]
                return {"name": stem, "preampDb": 0.0, "gains": gains, "format": "json_16"}
            if isinstance(obj, dict):
                name = str(obj.get("name") or stem).strip()
                preamp = float(obj.get("preampDb") if "preampDb" in obj else obj.get("preamp", 0.0) or 0.0)
                preamp = max(-12.0, min(12.0, round(preamp * 2.0) / 2.0))
                g = obj.get("gains")
                if isinstance(g, list) and len(g) == 16:
                    gains = [max(-12.0, min(12.0, round(float(x) * 2.0) / 2.0)) for x in g]
                    out: dict[str, Any] = {"name": name, "preampDb": preamp, "gains": gains, "format": "json_16"}
                    for k in ("compressor", "compThresh", "compRatio", "compKnee", "compMakeupDb", "limiterOn", "limiterCeiling"):
                        if k in obj:
                            out[k] = obj[k]
                    return out
                if isinstance(g, list) and len(g) == 10:
                    freqs_10 = [32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
                    pts = [(float(f), float(val)) for f, val in zip(freqs_10, g)]
                    grid = [16.0 * (10.0 ** (3.06 * i / 71.0)) for i in range(72)]
                    targets = [_interp_curve(pts, fq) for fq in grid]
                    gains = fit_curve_to_16_bands(grid, targets)
                    return {"name": name, "preampDb": preamp, "gains": gains, "format": "json_10_resampled"}
                # Parametric filters array [{"frequency":..., "gain":..., "q":..., "type":...}]
                if isinstance(obj.get("filters"), list):
                    filters = obj["filters"]
                    grid = [18.0 * (10.0 ** (3.0 * i / 71.0)) for i in range(72)]
                    targets = []
                    for fq in grid:
                        tot = 0.0
                        for fl in filters:
                            tot += _biquad_mag_db(
                                fq,
                                float(fl.get("frequency") or fl.get("fc") or 1000),
                                float(fl.get("gain") or 0),
                                float(fl.get("q") or 1.41),
                                str(fl.get("type") or "PK"),
                            )
                        targets.append(tot)
                    gains = fit_curve_to_16_bands(grid, targets)
                    return {"name": name, "preampDb": preamp, "gains": gains, "format": "json_parametric"}
        except Exception:
            pass

    # 2. EqualizerAPO Parametric / GraphicEQ format
    preamp_db: float | None = None
    m_pre = re.search(r"Preamp:\s*([-+]?\d+(?:\.\d+)?)\s*dB", raw, re.I)
    if m_pre:
        preamp_db = max(-12.0, min(12.0, round(float(m_pre.group(1)) * 2.0) / 2.0))

    # EqualizerAPO / Wavelet GraphicEQ line: "GraphicEQ: 25 -1.2; 40 -0.5; ..."
    m_gfx = re.search(r"GraphicEQ:\s*(.+)", raw, re.I)
    if m_gfx:
        pairs: list[tuple[float, float]] = []
        for tok in m_gfx.group(1).split(";"):
            nums = re.findall(r"[-+]?\d+(?:\.\d+)?", tok)
            if len(nums) >= 2:
                pairs.append((float(nums[0]), float(nums[1])))
        if pairs:
            pairs.sort(key=lambda x: x[0])
            grid = [18.0 * (10.0 ** (3.0 * i / 71.0)) for i in range(72)]
            targets = [_interp_curve(pairs, fq) for fq in grid]
            gains = fit_curve_to_16_bands(grid, targets)
            peak_pos = max(0.0, max(gains))
            p_out = preamp_db if preamp_db is not None else max(-12.0, -round(peak_pos * 2.0) / 2.0)
            return {"name": stem, "preampDb": p_out, "gains": gains, "format": "graphiceq"}

    # EqualizerAPO Filter lines: "Filter 1: ON PK Fc 105 Hz Gain 6.5 dB Q 0.70"
    filters: list[tuple[str, float, float, float]] = []
    for line in raw.splitlines():
        ln = line.strip()
        if not ln or ln.startswith("#"):
            continue
        if re.search(r"\bFilter\b", ln, re.I) and not re.search(r"\bOFF\b", ln, re.I):
            m_ft = re.search(r"\b(PK|PEAK|LSC|LS|LOWSHELF|HSC|HS|HIGHSHELF)\b", ln, re.I)
            m_fc = re.search(r"\bFc\s+([\d.]+)", ln, re.I)
            m_gn = re.search(r"\bGain\s+([-+]?\d+(?:\.\d+)?)", ln, re.I)
            m_q = re.search(r"\bQ\s+([\d.]+)", ln, re.I)
            if m_fc and m_gn:
                ft = (m_ft.group(1) if m_ft else "PK").upper()
                if ft == "PEAK":
                    ft = "PK"
                filters.append((
                    ft,
                    float(m_fc.group(1)),
                    float(m_gn.group(1)),
                    float(m_q.group(1)) if m_q else 1.41,
                ))

    if filters:
        grid = [18.0 * (10.0 ** (3.0 * i / 71.0)) for i in range(72)]
        targets = []
        for fq in grid:
            tot = 0.0
            for ft, fc, gn, q in filters:
                tot += _biquad_mag_db(fq, fc, gn, q, ft)
            targets.append(tot)
        gains = fit_curve_to_16_bands(grid, targets)
        peak_pos = max(0.0, max(gains))
        p_out = preamp_db if preamp_db is not None else max(-12.0, -round(peak_pos * 2.0) / 2.0)
        return {"name": stem, "preampDb": p_out, "gains": gains, "format": "equalizerapo"}

    # 3. CSV format (frequency, gain columns)
    try:
        reader = csv.reader(io.StringIO(raw))
        csv_pts: list[tuple[float, float]] = []
        for row in reader:
            if len(row) >= 2:
                try:
                    fq = float(row[0].strip())
                    gn = float(row[1].strip())
                    if 5.0 <= fq <= 24000.0 and -30.0 <= gn <= 30.0:
                        csv_pts.append((fq, gn))
                except ValueError:
                    continue
        if len(csv_pts) >= 4:
            csv_pts.sort(key=lambda x: x[0])
            grid = [18.0 * (10.0 ** (3.0 * i / 71.0)) for i in range(72)]
            targets = [_interp_curve(csv_pts, fq) for fq in grid]
            gains = fit_curve_to_16_bands(grid, targets)
            peak_pos = max(0.0, max(gains))
            p_out = preamp_db if preamp_db is not None else max(-12.0, -round(peak_pos * 2.0) / 2.0)
            return {"name": stem, "preampDb": p_out, "gains": gains, "format": "csv"}
    except Exception:
        pass

    raise ValueError("Unsupported preset format. Use EqualizerAPO Parametric/GraphicEQ .txt, AutoEq .csv, or JSON.")


def _autoeq_cache_path() -> Path:
    return config.DATA_DIR / "autoeq_index_v2_cache.json"


def _parse_autoeq_index_line(line: str) -> dict[str, str] | None:
    s = line.strip()
    if not s.startswith("- ["):
        return None
    m = re.match(r"^- \[(.+?)\]\(\./(.+)\)(?:\s+by\s+(.+))?$", s)
    if not m:
        # Handle cases where ') by ' sits inside a greedy match
        idx = s.find("](./")
        if idx <= 3:
            return None
        name = s[3:idx].strip()
        rest = s[idx + 4:]
        if ") by " in rest:
            rel, src = rest.rsplit(") by ", 1)
        elif rest.endswith(")"):
            rel, src = rest[:-1], ""
        else:
            return None
        return {"name": name, "rel": rel.strip(), "source": re.sub(r"^by\s+", "", src.strip(), flags=re.I) or "AutoEq"}

    # With greedy (.+), double-check if ") by " is inside group(2)
    name = m.group(1).strip()
    rel = m.group(2).strip()
    src_note = (m.group(3) or "").strip()
    if ") by " in rel:
        rel_head, extra_src = rel.rsplit(") by ", 1)
        rel = rel_head.strip()
        src_note = f"{extra_src} by {src_note}" if src_note else extra_src
    return {"name": name, "rel": rel, "source": re.sub(r"^by\s+", "", src_note.strip(), flags=re.I) or "AutoEq"}


def _load_autoeq_index() -> list[dict[str, str]]:
    global _INDEX_MEM, _INDEX_LOADED_AT
    now = time.time()
    with _INDEX_LOCK:
        if _INDEX_MEM and (now - _INDEX_LOADED_AT) < 86400:
            return _INDEX_MEM

        cache_file = _autoeq_cache_path()
        if cache_file.is_file() and (now - cache_file.stat().st_mtime) < 7 * 86400:
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, list) and len(cached) > 50:
                    _INDEX_MEM = cached
                    _INDEX_LOADED_AT = now
                    return _INDEX_MEM
            except Exception:
                pass

    entries: list[dict[str, str]] = []
    try:
        with httpx.Client(timeout=14.0, follow_redirects=True, headers={"User-Agent": "YTM-Local/1.0"}) as client:
            resp = client.get(AUTOEQ_INDEX_URL)
            if resp.status_code == 200:
                for line in resp.text.splitlines():
                    parsed = _parse_autoeq_index_line(line)
                    if parsed:
                        entries.append(parsed)
    except Exception:
        pass

    if entries:
        with _INDEX_LOCK:
            _INDEX_MEM = entries
            _INDEX_LOADED_AT = time.time()
            try:
                _autoeq_cache_path().write_text(json.dumps(entries), encoding="utf-8")
            except Exception:
                pass
        return entries

    return BUILTIN_AUTOEQ_FALLBACK


def _normalize_autoeq_tokens(query: str) -> list[str]:
    q = (query or "").strip().lower()
    q = re.sub(r"\bnoise\s+cancell?(?:ing|ation)\b", "anc", q)
    q = re.sub(r"\b(\d+)(?:st|nd|rd|th)\s*gen(?:eration)?\b", r"\1", q)
    q = re.sub(r"\bgen(?:eration)?\s*(\d+)\b", r"\1", q)
    stops = {"gen", "generation", "headphones", "earbuds", "earphones", "wireless", "bluetooth", "tws", "with"}
    raw = [t for t in re.split(r"[^a-z0-9.+-]+", q) if t and t not in stops]
    return raw


def search_autoeq_profiles(query: str, limit: int = 30) -> dict[str, Any]:
    """Search open-source AutoEq headphone profiles by model/source name."""
    q = (query or "").strip()
    entries = _load_autoeq_index()
    if not q:
        return {"query": q, "total_indexed": len(entries), "items": BUILTIN_AUTOEQ_FALLBACK[:limit]}

    tokens = _normalize_autoeq_tokens(q)
    if not tokens:
        return {"query": q, "total_indexed": len(entries), "items": BUILTIN_AUTOEQ_FALLBACK[:limit]}

    hits: list[tuple[int, dict[str, str]]] = []
    partial_hits: list[tuple[int, dict[str, str]]] = []
    q_low = q.lower()

    for item in entries:
        name = item.get("name", "")
        src = item.get("source", "")
        hay = f"{name} {src}".lower()
        name_low = name.lower()
        matched = sum(1 for tok in tokens if tok in hay)
        if matched == len(tokens):
            score = 1000
            if name_low == q_low:
                score += 200
            elif q_low in name_low:
                score += 90
            if "rtings" in src.lower():
                score += 20
            if "oratory1990" in src.lower():
                score += 25
            elif "crinacle" in src.lower():
                score += 15
            hits.append((score, item))
        elif len(tokens) >= 2 and matched >= max(2, len(tokens) - 1):
            partial_hits.append((matched * 100 + (20 if "rtings" in src.lower() or "oratory1990" in src.lower() else 0), item))

    chosen = hits if hits else partial_hits
    chosen.sort(key=lambda x: (-x[0], len(x[1].get("name", "")), x[1].get("name", "")))
    if not chosen:
        for b in BUILTIN_AUTOEQ_FALLBACK:
            hay = f"{b['name']} {b['source']}".lower()
            if any(tok in hay for tok in tokens):
                chosen.append((1, b))
    return {"query": q, "total_indexed": len(entries), "items": [h[1] for h in chosen[:limit]]}


def fetch_autoeq_preset(name: str, rel: str = "") -> dict[str, Any]:
    """Download ParametricEQ / FixedBandEQ / GraphicEQ from AutoEq GitHub or resolve built-in fallback."""
    if not rel:
        for b in BUILTIN_AUTOEQ_FALLBACK:
            if b["name"].lower() == name.strip().lower():
                gains = [float(x) for x in b["gains"].split(",")]
                return {
                    "name": f"AutoEq: {b['name']}",
                    "preampDb": float(b["preamp"]),
                    "gains": gains,
                    "source": b["source"],
                    "format": "autoeq_builtin",
                }
        raise ValueError("Missing AutoEq profile path.")

    candidates = [
        f"{AUTOEQ_RAW_BASE}{rel}/{quote(name + ' ParametricEQ.txt')}",
        f"{AUTOEQ_RAW_BASE}{rel}/{quote(name + ' FixedBandEQ.txt')}",
        f"{AUTOEQ_RAW_BASE}{rel}/{quote(name + ' GraphicEQ.txt')}",
    ]
    # Also try unquoted segment name variants if parentheses appear
    plain_name = unquote(rel.rstrip("/").split("/")[-1])
    if plain_name and plain_name != name:
        candidates.append(f"{AUTOEQ_RAW_BASE}{rel}/{quote(plain_name + ' ParametricEQ.txt')}")

    raw_text = ""
    with httpx.Client(timeout=12.0, follow_redirects=True, headers={"User-Agent": "YTM-Local/1.0"}) as client:
        for url in candidates:
            try:
                r = client.get(url)
                if r.status_code == 200 and r.text.strip():
                    raw_text = r.text
                    break
            except Exception:
                continue

    if not raw_text:
        raise ValueError(f"Could not download EqualizerAPO profile for '{name}' from AutoEq.")

    parsed = parse_preset_text(raw_text, filename=f"{name}.txt")
    parsed["name"] = f"AutoEq: {name}"
    parsed["source"] = "github.com/jaakkopasanen/AutoEq"
    return parsed
