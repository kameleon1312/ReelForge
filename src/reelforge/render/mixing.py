"""Tor miksu i masteringu: korekcja, kompresja, pogłos, echo, nasycenie, limiter, pomiar głośności (LUFS)."""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from scipy import ndimage, signal

SR = 44100
Audio = np.ndarray  # (N, 2) float32


def db(x: float) -> float:
    return 10 ** (x / 20)


# --------------------------------------------------------------------------- korekcja


def _sos(kind: str, f: float, gain: float = 0.0, q: float = 0.707) -> np.ndarray:
    """Filtry RBJ (peak / low shelf / high shelf) w postaci sekcji."""
    A = 10 ** (gain / 40)
    w = 2 * math.pi * min(f, SR * 0.47) / SR
    cw, al = math.cos(w), math.sin(w) / (2 * q)
    if kind == "peak":
        b, a = [1 + al * A, -2 * cw, 1 - al * A], [1 + al / A, -2 * cw, 1 - al / A]
    else:
        s, r = (1, 2 * math.sqrt(A) * al) if kind == "low" else (-1, 2 * math.sqrt(A) * al)
        b = [A * ((A + 1) - s * (A - 1) * cw + r), s * 2 * A * ((A - 1) - s * (A + 1) * cw), A * ((A + 1) - s * (A - 1) * cw - r)]
        a = [(A + 1) + s * (A - 1) * cw + r, -s * 2 * ((A - 1) + s * (A + 1) * cw), (A + 1) + s * (A - 1) * cw - r]
    return np.array([[*(v / a[0] for v in b), *(v / a[0] for v in a)]])


def eq(x: Audio, *bands: tuple[str, float, float, float]) -> Audio:
    """Pasma: (peak|low|high, częstotliwość, wzmocnienie dB, dobroć)."""
    sos = np.vstack([_sos(*b) for b in bands if abs(b[2]) > 0.05] or [np.array([[1, 0, 0, 1, 0, 0]], float)])
    return signal.sosfilt(sos, x, axis=0).astype(np.float32)


def hipass(x: Audio, f: float, order: int = 2) -> Audio:
    return signal.sosfilt(signal.butter(order, f, "high", fs=SR, output="sos"), x, axis=0).astype(np.float32)


def lopass(x: Audio, f: float, order: int = 2) -> Audio:
    return signal.sosfilt(signal.butter(order, min(f, SR * 0.47), "low", fs=SR, output="sos"), x, axis=0).astype(np.float32)


def sweep_filter(x: Audio, t0: float, t1: float, f0: float, f1: float, kind: str = "low") -> None:
    """Automatyzacja filtra w miejscu: częstotliwość płynie od f0 do f1 (narastania, otwarcia)."""
    a, b = max(0, int(t0 * SR)), min(len(x), int(t1 * SR))
    if b - a < 2000:
        return
    n = max(4, min(48, (b - a) // 3000))
    win, edges = 1500, np.linspace(a, b, n + 1).astype(int)
    src = x[a:b].copy()
    out = np.zeros_like(src)
    for i in range(n):
        f = f0 * (f1 / f0) ** ((i + 0.5) / n)
        s, e = edges[i] - a, edges[i + 1] - a
        s0, e0 = max(0, s - 6000), min(len(src), e + win)
        seg = (lopass if kind == "low" else hipass)(src[s0:e0], f)
        w = np.ones(e0 - s0, np.float32)
        w[:s - s0] = 0
        if s > 0:
            ln = min(win, e - s)
            w[s - s0:s - s0 + ln] = np.linspace(0, 1, ln)
        if e < len(src):
            w[e - s0:] = np.linspace(1, 0, e0 - e)
        out[s0:e0] += seg * w[:, None]
    x[a:b] = out


# --------------------------------------------------------------------------- dynamika


def _follow(level_db: np.ndarray, attack: float, release: float, block: int) -> np.ndarray:
    ca, cr = math.exp(-block / SR / attack), math.exp(-block / SR / release)
    out = np.empty_like(level_db)
    y = 0.0
    for i, v in enumerate(level_db.tolist()):
        c = ca if v < y else cr
        y = c * y + (1 - c) * v
        out[i] = y
    return out


def compress(x: Audio, thr: float, ratio: float, attack: float = 0.01, release: float = 0.15, makeup: float = 0.0, mix: float = 1.0, knee: float = 6.0) -> Audio:
    """Kompresor stereo (wspólna redukcja obu kanałów); mix < 1 = kompresja równoległa."""
    block = 64
    n = len(x) // block + 1
    pad = np.zeros(n * block, np.float32)
    pad[:len(x)] = np.square(x).mean(1)
    lev = 10 * np.log10(pad.reshape(n, block).mean(1) + 1e-10)
    over = lev - thr
    g = np.where(over <= -knee / 2, 0.0, np.where(over >= knee / 2, over, (over + knee / 2) ** 2 / (2 * knee))) * (1 / ratio - 1)
    g = _follow(g, attack, release, block) + makeup
    gain = 10 ** (np.interp(np.arange(len(x)), (np.arange(n) + 0.5) * block, g) / 20)
    wet = x * gain[:, None].astype(np.float32)
    return wet if mix >= 1 else x * (1 - mix) + wet * mix


def saturate(x: Audio, drive: float = 1.5, mix: float = 1.0) -> Audio:
    """Nasycenie jak na taśmie: asymetryczny tanh dodaje parzyste harmoniczne."""
    k = math.tanh(drive)
    wet = (np.tanh(x * drive + 0.08 * drive * np.square(x)) / k).astype(np.float32)
    return wet if mix >= 1 else x * (1 - mix) + wet * mix


def limit(x: Audio, ceiling: float = 0.89, look: float = 0.004, release: float = 0.08) -> Audio:
    """Limiter z wyprzedzeniem - szczyty nigdy nie przekraczają progu, a transjenty zostają."""
    peak = np.abs(x).max(1)
    need = np.minimum(1.0, ceiling / np.maximum(peak, 1e-9))
    if need.min() >= 1:
        return x
    w = int(look * SR) | 1
    g = ndimage.minimum_filter1d(need, 2 * w + 1)
    # powrót wykładniczy w dziedzinie dB, liczony na blokach
    block = 32
    n = len(g) // block + 1
    pad = np.ones(n * block)
    pad[:len(g)] = g
    lev = 20 * np.log10(pad.reshape(n, block).min(1))
    rel = _follow(lev, 1e-4, release, block)
    env = np.minimum(g, 10 ** (np.interp(np.arange(len(g)), (np.arange(n) + 0.5) * block, rel) / 20))
    env = ndimage.uniform_filter1d(ndimage.minimum_filter1d(env, w), w)
    out = x * env[:, None].astype(np.float32)
    return np.clip(out, -ceiling, ceiling)


def duck_curve(n: int, hits: list[float], depth: float, release: float) -> np.ndarray:
    """Krzywa "pompowania" od stopy."""
    g = np.ones(n, np.float32)
    ln = int(release * 4 * SR)
    t = np.arange(ln) / SR
    shape = 1 - depth * np.exp(-((t / release) ** 1.5)) * np.clip(t / 0.004, 0, 1)
    for h in hits:
        a = int(h * SR)
        if 0 <= a < n:
            b = min(n, a + ln)
            g[a:b] = np.minimum(g[a:b], shape[:b - a])
    return g


# --------------------------------------------------------------------------- przestrzeń


@lru_cache(maxsize=8)
def _ir(seconds: float, damping: float, predelay: float, seed: int) -> np.ndarray:
    """Odpowiedź impulsowa: wczesne odbicia + gęsty ogon, w którym góra gaśnie szybciej niż dół."""
    r = np.random.default_rng(seed)
    n = int((seconds * 1.25 + predelay) * SR)
    t = np.arange(n) / SR
    out = np.zeros((n, 2), np.float32)
    p = int(predelay * SR)
    for lo, hi, scale in ((120, 700, 1.15), (700, 2800, 1.0), (2800, damping, 0.62), (damping, 15000, 0.3)):
        if hi <= lo * 1.1:
            continue
        ns = r.normal(0, 1, (n, 2))
        band = signal.sosfilt(signal.butter(2, (lo, min(hi, SR * 0.46)), "band", fs=SR, output="sos"), ns, axis=0)
        env = 10 ** (-3 * np.maximum(0, t - predelay) / (seconds * scale))
        out += (band * env[:, None]).astype(np.float32)
    build = np.clip((t - predelay) / 0.03, 0, 1) ** 0.7
    out *= build[:, None].astype(np.float32)
    for _ in range(14):  # wczesne odbicia - poczucie pomieszczenia
        i = p + int(r.uniform(0.003, 0.07) * SR)
        out[i] += r.uniform(-1, 1, 2) * 3.5 * math.exp(-(i - p) / SR * 22)
    out[:p] = 0
    return out / np.sqrt(np.square(out).sum(0).mean())


def reverb(x: Audio, seconds: float = 1.8, damping: float = 6000, predelay: float = 0.018, seed: int = 5) -> Audio:
    ir = _ir(round(seconds, 2), damping, predelay, seed)
    y = np.stack([signal.oaconvolve(x[:, c], ir[:, c])[:len(x)] for c in (0, 1)], 1)
    return hipass(y.astype(np.float32), 180)


def delay(x: Audio, time: float, feedback: float = 0.38, taps: int = 5, tone: float = 4200) -> Audio:
    """Echo ping-pong w rytmie utworu."""
    out = np.zeros_like(x)
    mono = x.mean(1)
    d = int(time * SR)
    src = lopass(hipass(mono[:, None], 250), tone)[:, 0]
    for k in range(1, taps + 1):
        if k * d >= len(x):
            break
        g = feedback ** (k - 1)
        l, r = (0.95, 0.25) if k % 2 else (0.25, 0.95)
        out[k * d:, 0] += src[:len(x) - k * d] * g * l
        out[k * d:, 1] += src[:len(x) - k * d] * g * r
    return out


def widen(x: Audio, amount: float) -> Audio:
    """Szerokość stereo (tylko powyżej 250 Hz - dół zostaje w środku)."""
    mid, side = x.mean(1), (x[:, 0] - x[:, 1]) / 2
    side = hipass(side[:, None], 250)[:, 0] * amount
    return np.stack([mid + side, mid - side], 1).astype(np.float32)


def mono_bass(x: Audio, f: float = 120) -> Audio:
    side = hipass(((x[:, 0] - x[:, 1]) / 2)[:, None], f)[:, 0]
    mid = x.mean(1)
    return np.stack([mid + side, mid - side], 1).astype(np.float32)


# --------------------------------------------------------------------------- głośność


def lufs(x: Audio) -> float:
    """Głośność zintegrowana wg ITU-R BS.1770 (bramkowanie -70 / -10)."""
    y = signal.sosfilt(np.vstack([_sos("high", 1500, 4.0, 0.707), signal.butter(2, 38, "high", fs=SR, output="sos")]), x, axis=0)
    w, h = int(0.4 * SR), int(0.1 * SR)
    if len(y) < w:
        return -70.0
    c = np.concatenate([[0.0], np.cumsum(np.square(y).sum(1))])
    s = np.arange(0, len(y) - w + 1, h)
    p = (c[s + w] - c[s]) / w
    lo = -0.691 + 10 * np.log10(p + 1e-12)
    p = p[lo > -70]
    if not len(p):
        return -70.0
    rel = -0.691 + 10 * math.log10(p.mean()) - 10
    q = p[-0.691 + 10 * np.log10(p) > rel]
    return float(-0.691 + 10 * math.log10(q.mean()))


def master(x: Audio, target: float = -12.5, tilt: float = 0.0) -> Audio:
    """Sklejenie miksu: dół w mono, delikatna kompresja sumy, nasycenie, głośność, limiter."""
    x = mono_bass(hipass(x, 28))
    x = x * db(-18 - max(-60.0, lufs(x)))
    x = compress(x, -19, 1.8, 0.03, 0.2, 1.0)
    # dopasowanie barwy do krzywej wydanych utworów: ciemny miks dostaje obecności i powietrza, ostry - łagodnieje
    spec = np.abs(np.fft.rfft(x.mean(1))) ** 2
    f = np.fft.rfftfreq(len(x), 1 / SR)
    tot = spec.sum() + 1e-12
    pres, air = (10 * math.log10(spec[(f >= a) & (f < b)].sum() / tot + 1e-9) for a, b in ((2000, 8000), (8000, 18000)))
    up = max(-2.5, min(5.0, (-12.5 + tilt - pres) * 0.6))
    top = max(-2.0, min(4.0, (-19.5 + tilt - air - up) * 0.4))
    x = eq(x, ("low", 85, 0.6 - tilt, 0.7), ("peak", 310, -1.6, 0.9), ("high", 2300, up, 0.6), ("high", 9500, top, 0.7))
    gain = target - lufs(x)
    y = x
    for _ in range(4):  # limiter lekko zmienia głośność - kilka kroków do celu
        y = limit(saturate(x * db(gain), 1.05, 0.5))
        err = target - lufs(y)
        if abs(err) < 0.3:
            break
        gain += max(-3.0, min(3.0, err * 1.15))
    return y
