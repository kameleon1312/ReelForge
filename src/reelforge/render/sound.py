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


SFX_LEVEL = {"whoosh": 0.7, "riser": 0.6, "impact": 0.9, "boom": 0.9, "hit": 0.8, "tick": 0.45, "swell": 0.6, "glitch": 0.5}


def sfx(kind: str, seed: int = 0, length: float | None = None) -> tuple[np.ndarray, float]:
    """Zwraca (próbki stereo, moment akcentu w sekundach) - akcent wyrównujemy do cięcia."""
    x, peak = _sfx(kind, seed, length)
    return normalize(x, SFX_LEVEL.get(kind, 0.7)), peak


def _sfx(kind: str, seed: int, length: float | None) -> tuple[np.ndarray, float]:
    r = rng(1000 + seed)
    if kind == "whoosh":
        dur = length or 0.75
        peak = dur * 0.55
        t = t_axis(dur)
        noise = r.standard_normal(t.size)
        # pasmo rośnie do akcentu i opada - złudzenie przelatującego obiektu
        x = np.clip(t / peak, 0, None)
        path = np.where(t < peak, 300 * (9000 / 300) ** (x ** 1.6), 9000 * (500 / 9000) ** np.clip((t - peak) / (dur - peak), 0, 1))
        sig = sweep(noise, path)
        env = np.where(t < peak, (t / peak) ** 2.2, np.exp(-(t - peak) / 0.09))
        sig = sig * env
        out = pan(normalize(sig, 0.8), np.clip((t - peak) / (dur * 0.5), -0.7, 0.7))
        return reverb(out, wet=0.18, seconds=0.9, seed=seed), peak
    if kind == "riser":
        dur = length or 2.0
        t = t_axis(dur)
        noise = r.standard_normal(t.size)
        x = t / dur
        sig = sweep(noise, 400 * (11000 / 400) ** (x ** 1.4)) * x ** 2.4
        f = 110 * 2 ** (2 * x ** 1.5)  # ton wznoszący się o 2 oktawy
        ph = 2 * np.pi * np.cumsum(f) / SR
        tone = (np.sin(ph) + 0.4 * np.sin(2 * ph) + 0.25 * np.sin(3.01 * ph)) * x ** 3 * 0.35
        out = to_stereo(normalize(sig + tone, 0.75))
        out[:, 1] = np.roll(out[:, 1], 90)
        return reverb(out, wet=0.3, seconds=1.4, seed=seed), dur
    if kind in ("impact", "boom"):
        dur = length or (2.2 if kind == "boom" else 1.4)
        t = t_axis(dur)
        f = 32 + 90 * np.exp(-t * 18)
        sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / (0.55 if kind == "boom" else 0.32))
        crack = spectral_filter(r.standard_normal(t.size), lo=200, hi=5000) * np.exp(-t / 0.05) * 0.5
        sig = sub + crack
        if kind == "boom":  # ciemny akord "braam"
            for fr in (55, 82.4, 110.0):
                saw = sum(np.sin(2 * np.pi * fr * k * t) / k for k in range(1, 12))
                sig += 0.08 * saw * np.exp(-t / 0.9) * np.clip(t / 0.03, 0, 1)
            sig = spectral_filter(sig, hi=1400)
        out = to_stereo(normalize(soft_clip(sig, 1.6), 0.9))
        return reverb(out, wet=0.35, seconds=2.4, seed=seed, damping=3500), 0.0
    if kind == "hit":
        dur = length or 0.6
        t = t_axis(dur)
        kick = np.sin(2 * np.pi * np.cumsum(45 + 140 * np.exp(-t * 35)) / SR) * np.exp(-t / 0.16)
        clap = spectral_filter(r.standard_normal(t.size), lo=900, hi=7000) * np.exp(-t / 0.07)
        out = to_stereo(normalize(kick * 0.9 + clap * 0.5, 0.9))
        return reverb(out, wet=0.25, seconds=1.0, seed=seed), 0.0
    if kind == "tick":
        dur = length or 0.12
        t = t_axis(dur)
        sig = np.sin(2 * np.pi * 2400 * t) * np.exp(-t / 0.012) + 0.4 * spectral_filter(r.standard_normal(t.size), lo=3000) * np.exp(-t / 0.006)
        return to_stereo(normalize(sig, 0.5)), 0.0
    if kind == "swell":  # odwrócony pogłos - narasta do cięcia
        dur = length or 1.4
        t = t_axis(dur)
        burst = spectral_filter(r.standard_normal(t.size), lo=300, hi=9000) * np.exp(-t / 0.35)
        rev = reverb(to_stereo(burst), wet=0.8, seconds=1.3, seed=seed)[: t.size]
        out = normalize(rev[::-1] * (t / dur)[:, None] ** 1.5, 0.7)
        return out, dur
    if kind == "glitch":
        dur = length or 0.35
        t = t_axis(dur)
        sig = np.zeros(t.size)
        pos = 0
        while pos < t.size:
            ln = int(r.integers(400, 2600))
            seg = np.sign(np.sin(2 * np.pi * r.uniform(200, 2400) * t[: ln])) * r.uniform(0.2, 0.7)
            if r.random() < 0.4:
                seg = r.standard_normal(ln) * 0.5
            sig[pos: pos + ln] = seg[: max(0, min(ln, t.size - pos))]
            pos += ln + int(r.integers(0, 900))
        sig = np.round(sig * 6) / 6  # "bitcrusher"
        sig *= np.exp(-t / (dur * 0.6))
        return pan(normalize(spectral_filter(sig, hi=9000), 0.6), np.sin(t * 40) * 0.6), 0.02
    raise ValueError(f"Nieznany efekt dźwiękowy: {kind}")


SFX_LABELS = {
    "whoosh": "Przelot (whoosh)",
    "riser": "Narastanie (riser)",
    "impact": "Uderzenie",
    "hit": "Akcent rytmiczny",
    "tick": "Klik / pojawienie tekstu",
    "swell": "Odwrócony pogłos",
    "boom": "Kinowy boom",
    "glitch": "Zakłócenie cyfrowe",
}
