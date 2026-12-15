"""Synteza dźwięku (numpy): filtry, pogłos, efekty dźwiękowe do przejść (sound design).

Wszystko jest generowane matematycznie na miejscu - zero próbek z zewnątrz, więc każdy dźwięk
jest w 100% wolny od licencji i praw autorskich osób trzecich.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100


# --------------------------------------------------------------------------- podstawy


def rng(seed: int | None) -> np.random.Generator:
    return np.random.default_rng(seed)


def t_axis(dur: float, sr: int = SR) -> np.ndarray:
    return np.arange(int(round(dur * sr))) / sr


def _next_pow2(n: int) -> int:
    return 1 << max(1, int(np.ceil(np.log2(max(2, n)))))


def spectral_filter(x: np.ndarray, sr: int = SR, lo: float | None = None, hi: float | None = None,
                    order: float = 2.0, tilt_db_oct: float = 0.0) -> np.ndarray:
    """Filtr w dziedzinie częstotliwości (gładkie zbocza jak w filtrze Butterwortha danego rzędu).

    lo = górnoprzepustowy (Hz), hi = dolnoprzepustowy (Hz), tilt = nachylenie widma (dB/okt, ref. 1 kHz).
    Działa dla sygnału mono (N,) i stereo (N, 2).
    """
    n = x.shape[0]
    if n == 0:
        return x
    size = _next_pow2(n)
    X = np.fft.rfft(x, n=size, axis=0)
    f = np.fft.rfftfreq(size, 1 / sr)
    g = np.ones_like(f)
    if hi:
        g *= 1 / np.sqrt(1 + (f / hi) ** (2 * order))
    if lo:
        with np.errstate(divide="ignore"):
            g *= 1 / np.sqrt(1 + (lo / np.maximum(f, 1e-6)) ** (2 * order))
    if tilt_db_oct:
        g *= 10 ** (tilt_db_oct * np.log2(np.maximum(f, 20) / 1000) / 20)
    if x.ndim == 2:
        g = g[:, None]
    return np.fft.irfft(X * g, n=size, axis=0)[:n]


def fft_convolve(x: np.ndarray, ir: np.ndarray) -> np.ndarray:
    n = x.shape[0] + ir.shape[0] - 1
    size = _next_pow2(n)
    return np.fft.irfft(np.fft.rfft(x, size, axis=0) * np.fft.rfft(ir, size, axis=0), size, axis=0)[:n]


def reverb_ir(seconds: float = 1.8, sr: int = SR, seed: int = 7, damping: float = 6000, predelay: float = 0.012) -> np.ndarray:
    """Odpowiedź impulsowa sali: zanikający, coraz ciemniejszy szum (osobny dla L i P = szeroka scena)."""
    r = rng(seed)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    env = np.exp(-6.9 * t / seconds)  # -60 dB po `seconds`
    ir = r.standard_normal((n, 2)) * env[:, None]
    # wyższe częstotliwości gasną szybciej: dwa pasma z różnym zanikiem
    dark = spectral_filter(ir, sr, hi=damping * 0.35)
    bright = spectral_filter(ir, sr, lo=damping * 0.35, hi=damping) * np.exp(-12 * t / seconds)[:, None]
    ir = dark + bright
    pre = int(predelay * sr)
    ir = np.concatenate([np.zeros((pre, 2)), ir])
    # wczesne odbicia
    for d, a in ((0.019, 0.5), (0.031, 0.38), (0.047, 0.3)):
        k = pre + int(d * sr)
        if k < ir.shape[0]:
            ir[k, 0] += a
            ir[min(ir.shape[0] - 1, k + 37), 1] += a
    return ir / (np.sqrt((ir ** 2).sum() / 2) + 1e-9)


def reverb(x: np.ndarray, wet: float = 0.25, seconds: float = 1.8, seed: int = 7, damping: float = 6000) -> np.ndarray:
    st = to_stereo(x)
    ir = reverb_ir(seconds, seed=seed, damping=damping)
    w = np.stack([fft_convolve(st[:, 0], ir[:, 0]), fft_convolve(st[:, 1], ir[:, 1])], axis=1)[: st.shape[0]]
    return st * (1 - wet * 0.5) + w * wet * 0.35


def to_stereo(x: np.ndarray) -> np.ndarray:
    return np.stack([x, x], axis=1) if x.ndim == 1 else x


def pan(x: np.ndarray, p: float | np.ndarray) -> np.ndarray:
    """Panorama z zachowaniem mocy: p = -1 (lewo) ... 1 (prawo)."""
    a = (np.asarray(p) + 1) * np.pi / 4
    return np.stack([x * np.cos(a), x * np.sin(a)], axis=1)


def soft_clip(x: np.ndarray, drive: float = 1.0) -> np.ndarray:
    return np.tanh(x * drive) / np.tanh(drive)


def adsr(n: int, sr: int, a: float, d: float, s: float, r: float, gate: float | None = None) -> np.ndarray:
    """Obwiednia ADSR długości n próbek (gate = czas trzymania klawisza)."""
    t = np.arange(n) / sr
    gate = (n / sr - r) if gate is None else gate
    env = np.where(t < a, t / max(a, 1e-4), s + (1 - s) * np.exp(-(t - a) / max(d, 1e-4) * 3))
    rel = np.clip(1 - (t - gate) / max(r, 1e-4), 0, 1)
    env = np.where(t > gate, np.minimum(env, (s + (1 - s) * np.exp(-(gate - a) / max(d, 1e-4) * 3)) * rel), env)
    return env


def normalize(x: np.ndarray, peak: float = 0.89) -> np.ndarray:
    m = float(np.max(np.abs(x))) if x.size else 0.0
    return x * (peak / m) if m > 1e-9 else x


def write_wav(path: Path, x: np.ndarray, sr: int = SR) -> Path:
    st = to_stereo(np.asarray(x, dtype=np.float64))
    pcm = (np.clip(st, -1, 1) * 32767).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def band_bank(noise: np.ndarray, centers: np.ndarray, q: float = 1.6) -> list[np.ndarray]:
    """Szum podzielony na pasma - do filtrów przestrajanych w czasie (sweep)."""
    return [spectral_filter(noise, lo=c / q, hi=c * q, order=2) for c in centers]


def sweep(noise: np.ndarray, path_hz: np.ndarray, n_bands: int = 14, lo: float = 120, hi: float = 12000) -> np.ndarray:
    """Szum przefiltrowany pasmem, którego środek podąża za path_hz (np. whoosh, riser)."""
    centers = np.geomspace(lo, hi, n_bands)
    bank = band_bank(noise, centers)
    lp = np.log2(np.maximum(path_hz, 1))
    out = np.zeros_like(noise)
    for c, b in zip(centers, bank):
        w = np.exp(-0.5 * ((lp - np.log2(c)) / 0.55) ** 2)
        out += b * w
    return out


# --------------------------------------------------------------------------- efekty dźwiękowe


SFX_LABELS = {
    "whoosh": "Świst (przelot)", "whoosh_deep": "Głęboki świst", "riser": "Narastanie", "reverse": "Odwrócony talerz", "swell": "Wezbranie (odwrócony pogłos)",
    "impact": "Uderzenie kinowe", "boom": "Niski grom", "sub_drop": "Opadający bas", "hit": "Akcent rytmiczny", "pop": "Pyknięcie", "tick": "Tyknięcie",
    "click": "Klik", "shutter": "Migawka aparatu", "typing": "Pisanie na klawiaturze", "ding": "Dzwonek", "sparkle": "Iskierki", "cash": "Kasa (sprzedaż)",
    "glitch": "Zakłócenie cyfrowe",
}
SFX_LEVEL = {"whoosh": 0.7, "whoosh_deep": 0.75, "riser": 0.6, "reverse": 0.6, "impact": 0.9, "boom": 0.9, "sub_drop": 0.85, "hit": 0.8, "tick": 0.45, "click": 0.5,
             "swell": 0.6, "glitch": 0.5, "pop": 0.6, "shutter": 0.55, "typing": 0.4, "ding": 0.5, "sparkle": 0.42, "cash": 0.55}


def sfx(kind: str, seed: int = 0, length: float | None = None) -> tuple[np.ndarray, float]:
    """Zwraca (próbki stereo, moment akcentu w sekundach) - akcent wyrównujemy do cięcia."""
    x, peak = _sfx(kind, seed, length)
    return normalize(x, SFX_LEVEL.get(kind, 0.7)), peak


def _room(x: np.ndarray, wet: float, seconds: float, damping: float = 6500) -> np.ndarray:
    """Studyjny pogłos (gęsty ogon, wczesne odbicia) - efekt brzmi w przestrzeni, nie "w pudełku"."""
    from . import mixing

    st = to_stereo(x).astype(np.float32)
    pad = np.concatenate([st, np.zeros((int(seconds * 0.8 * SR), 2), np.float32)])
    return pad + mixing.reverb(pad, seconds, damping, 0.008) * wet


def _air(n: int, path_hz: np.ndarray, r: np.random.Generator) -> np.ndarray:
    """Przestrajany szum o osobnej treści w każdym kanale (szeroki, "powietrzny")."""
    return np.stack([sweep(r.standard_normal(n), path_hz), sweep(r.standard_normal(n), path_hz * 1.06)], 1)


def _tone(t: np.ndarray, f: float, partials: tuple[tuple[float, float, float], ...]) -> np.ndarray:
    return sum(a * np.sin(2 * np.pi * f * m * t) * np.exp(-t / d) for m, a, d in partials)  # type: ignore[return-value]


def _sfx(kind: str, seed: int, length: float | None) -> tuple[np.ndarray, float]:
    r = rng(1000 + seed)
    if kind in ("whoosh", "whoosh_deep"):
        deep = kind == "whoosh_deep"
        dur = length or (1.05 if deep else 0.72) * r.uniform(0.92, 1.1)
        peak = dur * 0.52
        t = t_axis(dur)
        lo, hi = (90, 2600) if deep else (280, 8200)
        x = np.clip(t / peak, 0, 1)
        fall = np.clip((t - peak) / (dur - peak), 0, 1)
        path = np.where(t < peak, lo * (hi / lo) ** (x ** 1.5), hi * (lo * 1.7 / hi) ** (fall ** 0.8))
        env = np.where(t < peak, (t / peak) ** 2.4, np.exp(-(t - peak) / (0.16 if deep else 0.1)) * (1 - fall))
        sig = _air(t.size, path, r) * env[:, None]
        # efekt Dopplera: nisko grający ton mijającego obiektu
        f = np.where(t < peak, 95 + 60 * x, 155 - 85 * fall) * (0.6 if deep else 1.0)
        sig += to_stereo(np.sin(2 * np.pi * np.cumsum(f) / SR) * env * (0.5 if deep else 0.2)) * float(np.abs(sig).max())
        side = 1 if seed % 2 == 0 else -1
        a = (np.clip((t - peak) / (dur * 0.45), -0.85, 0.85) * side + 1) * np.pi / 4
        sig = sig * np.stack([np.cos(a), np.sin(a)], 1) * 1.414
        return _room(normalize(sig, 0.8), 0.13, 0.9), peak
    if kind == "riser":
        dur = length or 2.0
        t = t_axis(dur)
        x = t / dur
        sig = _air(t.size, 350 * (12000 / 350) ** (x ** 1.3), r) * (x ** 2.2)[:, None]
        ph = 2 * np.pi * np.cumsum(110 * 2 ** (2 * x ** 1.4)) / SR
        for k, det in ((0, 0.994), (1, 1.006)):  # szeroka, rozstrojona piła wznosząca się o dwie oktawy
            sig[:, k] += sum(np.sin(ph * det * h) / h for h in range(1, 9)) * x ** 3 * 0.3 * float(np.abs(sig).max())
        sig *= (1 - 0.35 * (0.5 + 0.5 * np.cos(2 * np.pi * np.cumsum(3 + 13 * x ** 2) / SR)) * x)[:, None]  # przyspieszające tremolo
        return normalize(sig, 0.75) * np.clip((dur - t) / 0.012, 0, 1)[:, None], dur
    if kind == "reverse":
        dur = length or 1.5
        t = t_axis(dur)
        src = np.stack([spectral_filter(r.standard_normal(t.size), lo=2600, hi=14000) for _ in (0, 1)], 1) * np.exp(-t / 0.42)[:, None]
        return normalize(_room(src, 0.25, 1.1)[:t.size][::-1] * (t / dur)[:, None] ** 0.8, 0.7), dur
    if kind == "swell":  # odwrócony pogłos - narasta do cięcia
        dur = length or 1.4
        t = t_axis(dur)
        burst = np.stack([spectral_filter(r.standard_normal(t.size), lo=250, hi=7000) for _ in (0, 1)], 1) * np.exp(-t / 0.05)[:, None]
        chord = sum(np.sin(2 * np.pi * f * t) for f in (220, 330, 440, 554.4)) * np.exp(-t / 0.4) * 0.3
        rev = _room(burst + to_stereo(chord), 0.9, 1.5)[: t.size]
        return normalize(rev[::-1] * (t / dur)[:, None] ** 1.3, 0.7), dur
    if kind in ("impact", "boom"):
        big = kind == "boom"
        dur = length or (2.2 if big else 1.3)
        t = t_axis(dur)
        sub = np.sin(2 * np.pi * np.cumsum(30 + 110 * np.exp(-t * 16) + 18 * np.exp(-t * 3)) / SR) * np.exp(-t / (0.62 if big else 0.34))
        body = spectral_filter(r.standard_normal(t.size), lo=60, hi=420) * np.exp(-t / 0.13) * 1.5
        crack = np.stack([spectral_filter(r.standard_normal(t.size), lo=900, hi=8000) for _ in (0, 1)], 1) * np.exp(-t / 0.028)[:, None] * 0.55
        metal = _tone(t, 138, ((1, 0.12, 0.8), (2.76, 0.09, 0.6), (5.4, 0.06, 0.35), (8.93, 0.04, 0.2)))
        sig = np.tanh((sub * 1.1 + body * 0.5) * 1.8)
        if big:  # ciemny akord "braam"
            for fr in (55, 82.4, 110.0):
                saw = sum(np.sin(2 * np.pi * fr * k * (1 + 0.003 * np.sin(5 * t)) * t) / k for k in range(1, 14))
                sig = sig + 0.16 * spectral_filter(saw, hi=1500) * np.exp(-t / 0.95) * np.clip(t / 0.02, 0, 1)
        return _room(normalize(to_stereo(sig + metal) + crack, 0.9), 0.3 if big else 0.22, 2.6 if big else 1.9, 4200), 0.0
    if kind == "sub_drop":
        dur = length or 1.5
        t = t_axis(dur)
        sig = np.tanh(np.sin(2 * np.pi * np.cumsum(28 + 72 * np.exp(-t * 2.6)) / SR) * 1.7) * np.exp(-t / 0.75) * np.clip(t / 0.006, 0, 1)
        return to_stereo(sig * np.clip((dur - t) / 0.1, 0, 1)), 0.0
    if kind == "hit":
        dur = length or 0.5
        t = t_axis(dur)
        kick = np.tanh(np.sin(2 * np.pi * np.cumsum(46 + 170 * np.exp(-t * 38)) / SR) * 2) * np.exp(-t / 0.15)
        clap = np.stack([spectral_filter(r.standard_normal(t.size), lo=1000, hi=8500) for _ in (0, 1)], 1)
        bursts = sum(np.where(t >= d, np.exp(-np.maximum(0, t - d) / 0.007), 0) for d in (0.0, 0.01, 0.021)) + 0.6 * np.exp(-t / 0.08)
        return _room(normalize(to_stereo(kick * 0.9) + clap * (bursts * 0.2)[:, None], 0.9), 0.16, 0.8), 0.0
    if kind == "pop":
        t = t_axis(length or 0.16)
        f = 320 + 900 * (1 - np.exp(-t / 0.018)) * r.uniform(0.9, 1.12)
        sig = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.026) * np.clip(t / 0.002, 0, 1)
        return _room(normalize(sig, 0.8), 0.06, 0.3), 0.01
    if kind in ("tick", "click"):
        t = t_axis(length or 0.1)
        f = 2300 if kind == "tick" else 1150
        sig = np.sin(2 * np.pi * f * t) * np.exp(-t / 0.009) + 0.6 * spectral_filter(r.standard_normal(t.size), lo=2500, hi=12000) * np.exp(-t / 0.003)
        return _room(normalize(sig, 0.7), 0.05, 0.25), 0.0
    if kind == "shutter":
        t = t_axis(length or 0.32)
        sig = np.zeros((t.size, 2))
        for d, a, lo in ((0.0, 1.0, 1800), (0.035, 0.45, 3000), (0.11, 0.85, 1300), (0.135, 0.4, 2600)):
            e = np.where(t >= d, np.exp(-np.maximum(0, t - d) / 0.006), 0) * a
            sig += np.stack([spectral_filter(r.standard_normal(t.size), lo=lo, hi=11000) for _ in (0, 1)], 1) * e[:, None]
        return _room(normalize(sig, 0.8), 0.07, 0.35), 0.0
    if kind == "typing":
        dur = length or 0.9
        t = t_axis(dur)
        sig = np.zeros((t.size, 2))
        pos = 0.0
        while pos < dur - 0.06:
            i = int(pos * SR)
            k = t[: min(t.size - i, int(0.06 * SR))]
            key = spectral_filter(r.standard_normal(k.size), lo=r.uniform(1200, 2200), hi=9500) * np.exp(-k / 0.005) + 0.5 * np.sin(2 * np.pi * r.uniform(180, 260) * k) * np.exp(-k / 0.012)
            sig[i: i + k.size] += pan(key, r.uniform(-0.35, 0.35)) * r.uniform(0.6, 1.0)
            pos += r.uniform(0.055, 0.12)
        return _room(normalize(sig, 0.8), 0.05, 0.3), 0.0
    if kind == "ding":
        t = t_axis(length or 1.5)
        sig = _tone(t, 1318.5, ((1, 1, 0.5), (2.0, 0.35, 0.3), (2.76, 0.3, 0.22), (5.4, 0.14, 0.1))) + 0.6 * _tone(np.maximum(0, t - 0.09), 1975.5, ((1, 1, 0.5), (2.76, 0.25, 0.2))) * (t >= 0.09)
        return _room(normalize(sig, 0.7), 0.14, 1.3), 0.0
    if kind == "sparkle":
        dur = length or 1.2
        t = t_axis(dur)
        sig = np.zeros((t.size, 2))
        scale = (1567.98, 1760, 2093, 2349.3, 2637, 3136, 3520, 4186)
        for q in range(16):
            i = int((q / 16) ** 0.85 * 0.65 * dur * SR)
            k = t[: t.size - i]
            sig[i:] += pan(_tone(k, scale[min(7, q // 2)] * (1 if q % 2 else 1.5), ((1, 1, 0.14), (2.76, 0.3, 0.05))), r.uniform(-0.8, 0.8)) * (0.5 + 0.03 * q)
        return _room(normalize(sig, 0.6), 0.25, 1.6), 0.05
    if kind == "cash":
        t = t_axis(length or 1.1)
        lever = spectral_filter(r.standard_normal(t.size), lo=700, hi=7000) * (np.exp(-t / 0.012) + 0.7 * np.where(t > 0.06, np.exp(-np.maximum(0, t - 0.06) / 0.015), 0))
        b = np.maximum(0, t - 0.12)
        bell = _tone(b, 2093, ((1, 1, 0.45), (1.5, 0.7, 0.4), (2.76, 0.3, 0.2))) * (t >= 0.12)
        coins = spectral_filter(r.standard_normal(t.size), lo=4500, hi=13000) * np.abs(np.sin(2 * np.pi * 17 * b)) ** 6 * np.exp(-b / 0.18) * (t >= 0.12)
        return _room(normalize(lever * 0.6 + bell * 0.6 + coins * 0.5, 0.8), 0.1, 0.8), 0.12
    if kind == "glitch":
        dur = length or 0.34
        t = t_axis(dur)
        sig = np.zeros((t.size, 2))
        pos = 0
        while pos < t.size:  # poszatkowane fragmenty: piła, szum, powtórzenia
            ln = int(r.integers(300, 2200))
            k = t[: max(0, min(ln, t.size - pos))]
            mode = r.random()
            f = r.uniform(120, 1800)
            seg = np.sign(np.sin(2 * np.pi * f * k)) * 0.5 if mode < 0.4 else r.standard_normal(k.size) * 0.45 if mode < 0.65 else np.sin(2 * np.pi * np.cumsum(f * np.exp(-k * 60)) / SR) * 0.9
            hold = int(r.integers(2, 14))  # obniżone próbkowanie
            seg = np.repeat(seg[::hold], hold)[: k.size]
            sig[pos: pos + k.size] = pan(seg * r.uniform(0.4, 1), r.uniform(-0.9, 0.9))
            pos += ln + int(r.integers(0, 700))
        sig *= np.exp(-t / (dur * 0.7))[:, None]
        return normalize(spectral_filter(sig, lo=120, hi=9500), 0.6), 0.02
    raise ValueError(f"Nieznany efekt dźwiękowy: {kind}")
