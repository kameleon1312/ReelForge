"""Instrumenty: syntezatory (wavetable bez aliasingu), 808, perkusja elektroniczna i nagrane brzmienia z SoundFontu.

Nazwy: `sf:48` = program General MIDI z próbek, `sf:48+49` = dwie warstwy, `syn:saw` = syntezator.
Każda nuta to tablica stereo (N, 2) float32 o zbliżonej głośności, więc proporcje miksu ustala aranżacja.
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np
from scipy import signal

from . import mixing as mx
from . import sampler

SR = 44100
Audio = np.ndarray
_N = 2048


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


# --------------------------------------------------------------------------- oscylatory


@lru_cache(maxsize=512)
def _table(shape: str, harmonics: int, roll: float) -> np.ndarray:
    """Jeden okres fali złożony tylko z harmonicznych mieszczących się w paśmie."""
    k = np.arange(1, harmonics + 1)
    if shape == "saw":
        a = 1.0 / k
    elif shape == "square":
        a = np.where(k % 2 == 1, 1.0 / k, 0)
    elif shape == "pulse":
        a = np.sin(math.pi * k * 0.22) / k
    elif shape == "organ":
        a = np.zeros(harmonics)
        for h, v in ((1, 1), (2, 0.8), (3, 0.55), (4, 0.35), (6, 0.25), (8, 0.18)):
            if h <= harmonics:
                a[h - 1] = v
    elif shape == "vox":  # samogłoska "a": dwa formanty
        a = 1.0 / k
    else:
        a = np.where(k == 1, 1.0, 0)
    a = a * np.exp(-(k - 1) / max(0.5, roll))
    ph = np.arange(_N + 1) / _N * 2 * math.pi
    out = (a[:, None] * np.sin(k[:, None] * ph[None])).sum(0)
    return (out / np.abs(out).max()).astype(np.float32)


def osc(shape: str, freq: np.ndarray | float, n: int, bright: float = 1.0, phase: float = 0.0) -> np.ndarray:
    """bright 0-1: ile harmonicznych słychać (odpowiednik filtra dolnoprzepustowego)."""
    f = np.full(n, float(freq)) if np.isscalar(freq) else np.asarray(freq, np.float64)
    f0 = float(f.max())
    top = max(1, int(min(SR * 0.45, 17000) / f0))
    roll = max(0.6, (180 + 14000 * bright ** 2.2) / f0)
    tab = _table(shape, min(top, 300), round(roll, 1))
    p = (np.cumsum(f) / SR + phase) % 1.0 * _N
    i = p.astype(np.int64)
    fr = (p - i).astype(np.float32)
    return tab[i] * (1 - fr) + tab[np.minimum(i + 1, _N)] * fr


def env(n: int, a: float, d: float, s: float, r: float, gate: float) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / SR
    e = np.minimum(t / max(a, 1e-4), 1) * (s + (1 - s) * np.exp(-np.maximum(0, t - a) / max(d, 1e-3)))
    g = int(gate * SR)
    if g < n:
        e[g:] *= np.exp(-np.arange(n - g, dtype=np.float32) / SR / max(r / 4, 1e-3))
    tail = min(n, 400)
    e[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
    return e


def _pan(x: np.ndarray, p: float) -> Audio:
    a = (p + 1) * math.pi / 4
    return np.stack([x * math.cos(a), x * math.sin(a)], 1) * 1.414


def _plucky(shape: str, freq: np.ndarray | float, n: int, bright: float, decay: float, phase: float, floor: float = 0.3) -> np.ndarray:
    """Obwiednia filtra: jasny atak, ciemne wybrzmienie (przenikanie dwóch barw)."""
    m = np.exp(-np.arange(n, dtype=np.float32) / SR / decay)
    return osc(shape, freq, n, bright, phase) * m + osc(shape, freq, n, bright * floor, phase) * (1 - m)


def _unison(shape: str, f: float, n: int, voices: int, cents: float, bright: float, spread: float, r: np.random.Generator,
            decay: float | None = None, vib: np.ndarray | None = None) -> Audio:
    out = np.zeros((n, 2), np.float32)
    for i in range(voices):
        u = (i / (voices - 1) * 2 - 1) if voices > 1 else 0.0
        ff: np.ndarray | float = f * 2 ** (cents * math.copysign(abs(u) ** 1.3, u) / 1200)
        if vib is not None:
            ff = ff * vib
        x = osc(shape, ff, n, bright, r.random()) if decay is None else _plucky(shape, ff, n, bright, decay, r.random())
        out += _pan(x, spread * u * (1 if i % 2 else -1)) * (1.0 if abs(u) < 0.01 else 0.72)
    return out / math.sqrt(voices)


# --------------------------------------------------------------------------- syntezatory


def _synth(name: str, midi: float, dur: float, bright: float, seed: int) -> Audio:
    f = hz(midi)
    r = np.random.default_rng(seed * 131 + int(midi))
    tail = {"saw": 0.25, "super": 0.4, "pad": 1.1, "pluck": 0.5, "bell": 1.6, "sub": 0.09, "reese": 0.12, "808": 0.25, "house": 0.06, "acid": 0.06,
            "arp": 0.25, "cowbell": 0.2, "lead": 0.25, "chop": 0.2, "organ": 0.12, "stab": 0.22, "square": 0.12, "wobble": 0.1}.get(name, 0.3)
    n = int((dur + tail) * SR)
    t = np.arange(n, dtype=np.float32) / SR
    if name == "super":
        return _unison("saw", f, n, 7, 24, bright, 0.95, r) * env(n, 0.012, 0.6, 0.8, tail, dur)[:, None]
    if name == "stab":
        return _unison("saw", f, n, 7, 20, bright, 0.9, r, decay=0.12) * env(n, 0.003, 0.22, 0.35, tail, dur)[:, None]
    if name == "pad":
        lfo = 1 + 0.0016 * np.sin(2 * np.pi * 0.31 * t + r.random() * 6)
        x = _unison("saw", f, n, 5, 16, bright * 0.62, 1.0, r, vib=lfo)
        x += _pan(osc("sine", f / 2, n), 0) * 0.22
        return x * env(n, min(0.45, dur * 0.35), 1.5, 0.85, tail, dur)[:, None]
    if name == "pluck":
        return _unison("saw", f, n, 3, 11, bright, 0.6, r, decay=0.075) * env(n, 0.002, 0.3, 0.12, tail, dur)[:, None]
    if name == "arp":
        x = _plucky("pulse", f, n, bright, 0.09, r.random()) + 0.5 * _plucky("saw", f * 1.004, n, bright, 0.09, r.random())
        return _pan(x * env(n, 0.002, 0.2, 0.3, tail, dur), 0) * 0.7
    if name in ("lead", "saw", "square"):
        vib = 1 + 0.005 * np.sin(2 * np.pi * 5.3 * t) * np.clip((t - 0.22) / 0.3, 0, 1)
        glide = 2 ** (-0.7 * np.exp(-t / 0.018) / 12)
        shp = "square" if name == "square" else "saw"
        x = _unison(shp, f, n, 3, 8, bright, 0.35, r, vib=vib * glide)
        return x * env(n, 0.006, 0.5, 0.75, tail, dur)[:, None]
    if name == "bell":
        mod = np.sin(2 * np.pi * f * 3.51 * t) * np.exp(-t / 0.35) * 2.4 * bright
        x = np.sin(2 * np.pi * f * t + mod) * np.exp(-t / 0.9) + 0.28 * np.sin(2 * np.pi * f * 2.003 * t) * np.exp(-t / 0.4)
        return _pan(x.astype(np.float32) * env(n, 0.001, 4, 1, tail, dur + 1.0), 0)
    if name == "cowbell":
        x = osc("square", f, n, 0.9) + 0.8 * osc("square", f * 1.483, n, 0.9, 0.3)
        x = signal.sosfilt(signal.butter(2, (f * 0.9, min(15000, f * 7)), "band", fs=SR, output="sos"), x)
        return _pan((np.tanh(x * 1.7) * (0.65 * np.exp(-t / 0.05) + 0.35 * np.exp(-t / 0.28))).astype(np.float32) * env(n, 0.001, 5, 1, tail, dur), 0)
    if name == "sub":
        x = np.sin(2 * np.pi * f * t) + 0.22 * np.sin(4 * np.pi * f * t) + 0.08 * np.sin(6 * np.pi * f * t)
        return _pan(np.tanh(x * 1.3).astype(np.float32) * env(n, 0.008, 1, 0.9, tail, dur), 0)
    if name == "808":
        glide = 1 + 1.5 * np.exp(-t / 0.011) + 0.25 * np.exp(-t / 0.05)
        ph = 2 * np.pi * np.cumsum(f * glide) / SR
        x = np.sin(ph)
        x = np.tanh(x * 2.3) * 0.75 + 0.25 * np.sin(ph) + 0.05 * np.tanh(6 * np.sin(2 * ph))
        return _pan(x.astype(np.float32) * np.exp(-t / max(0.5, dur * 0.95)) * env(n, 0.002, 9, 1, tail, dur), 0)
    if name == "reese":
        x = osc("saw", f, n, bright * 0.5, r.random()) + osc("saw", f * 1.011, n, bright * 0.5, r.random()) + osc("saw", f * 0.988, n, bright * 0.5, r.random())
        return _pan(np.tanh((x * 0.5 + np.sin(2 * np.pi * f * t) * 0.8) * 1.1).astype(np.float32) * env(n, 0.006, 1, 0.9, tail, dur), 0)
    if name == "wobble":
        rate = 4.0
        m = (0.5 - 0.5 * np.cos(2 * np.pi * rate * t)).astype(np.float32)
        x = osc("saw", f, n, 0.75) * m + osc("saw", f, n, 0.16) * (1 - m) + np.sin(2 * np.pi * f * t) * 0.6
        return _pan(np.tanh(x * 1.2).astype(np.float32) * env(n, 0.004, 1, 0.95, tail, dur), 0)
    if name == "house":
        x = _plucky("saw", f, n, 0.42 + 0.3 * bright, 0.06, 0.0, 0.35) * 0.7 + np.sin(2 * np.pi * f * t) * 0.75
        return _pan(np.tanh(x * 1.2).astype(np.float32) * env(n, 0.003, 0.5, 0.7, tail, dur), 0)
    if name == "acid":
        x = _plucky("saw", f, n, 0.35 + 0.45 * bright, 0.07, 0.0, 0.3)
        c = min(9000.0, f * (6 + 14 * bright))
        x = x + 0.6 * signal.sosfilt(signal.butter(2, (c * 0.8, c * 1.2), "band", fs=SR, output="sos"), x)
        return _pan(np.tanh(x * 1.6).astype(np.float32) * env(n, 0.002, 0.25, 0.5, tail, dur), 0)
    if name == "organ":
        return _pan(osc("organ", f, n, 0.8) * env(n, 0.004, 0.3, 0.75, tail, dur), 0)
    if name == "chop":  # wokalna próbka "a/o": piła przez formanty
        x = osc("saw", f * (1 + 0.012 * np.exp(-t / 0.03)), n, 0.9)
        y = sum(g * signal.sosfilt(signal.butter(1, (c * 0.86, c * 1.16), "band", fs=SR, output="sos"), x) for c, g in ((760, 1.0), (1180, 0.75), (2700, 0.35)))
        return _pan(np.asarray(y, np.float32) * env(n, 0.014, 0.35, 0.6, tail, dur), 0)
    return _pan(osc("sine", f, n) * env(n, 0.005, 0.5, 0.6, tail, dur), 0)


def _fallback(program: int, midi: float, dur: float, bright: float, seed: int) -> Audio:
    """Bez pliku próbek: najbliższy syntezator (program dalej działa)."""
    if program in (32, 33, 34, 35, 36, 38, 39):
        return _synth("house", midi, dur, bright, seed)
    if 40 <= program <= 44 or 48 <= program <= 54 or 56 <= program <= 79 or program in (16, 18, 21):
        return _synth("pad", midi, dur, bright, seed)
    if 8 <= program <= 15 or program in (108, 114):
        return _synth("bell", midi, dur, bright, seed)
    return _synth("pluck", midi, dur, bright, seed)


@lru_cache(maxsize=4000)
def _raw(inst: str, midi: float, dur: float, vel: int, bright: float, seed: int) -> Audio:
    if inst.startswith("sf:"):
        out = None
        for part in inst[3:].split("+"):
            prog, _, octv = part.partition("^")
            key = int(round(midi)) + 12 * int(octv or 0)
            x = sampler.note(0, int(prog), max(0, min(127, key)), vel, dur) if sampler.available() else _fallback(int(prog), key, dur, bright, seed) * (vel / 127)
            if out is None:
                out = x
            else:
                a, b = (out, x) if len(out) >= len(x) else (x, out)
                a = a.copy()
                a[:len(b)] += b
                out = a
        assert out is not None
        return out
    return _synth(inst[4:], midi, dur, bright, seed) * (vel / 127) ** 1.2


@lru_cache(maxsize=256)
def _norm(inst: str, zone: int) -> float:
    """Wyrównanie głośności instrumentów (fragment wybrzmienia w danym rejestrze)."""
    x = _raw(inst, zone, 0.6, 100, 0.6, 1)[:int(0.5 * SR)]
    rms = math.sqrt(float(np.square(x).mean()) + 1e-12)
    return min(12.0, 0.11 / max(rms, 1e-3))


def play(inst: str, midi: float, dur: float, vel: float, bright: float = 0.6, seed: int = 1) -> Audio:
    """vel 0-1. Długości i siły są zaokrąglane, żeby powtarzalne nuty liczyć raz."""
    v = max(12, min(127, int(round(vel * 127 / 6)) * 6))
    d = round(dur * 50) / 50 if dur < 1 else round(dur * 10) / 10
    return _raw(inst, midi, max(0.04, d), v, round(bright, 1), seed) * _norm(inst, int(round(midi / 12)) * 12)


# --------------------------------------------------------------------------- perkusja


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).normal(0, 1, n).astype(np.float32)


def _bp(x: np.ndarray, lo: float, hi: float, order: int = 2) -> np.ndarray:
    return signal.sosfilt(signal.butter(order, (lo, min(hi, SR * 0.47)), "band", fs=SR, output="sos"), x).astype(np.float32)


def _metal(n: int, base: float) -> np.ndarray:
    """Sześć rozstrojonych fal kwadratowych - metaliczny rdzeń talerzy jak w klasycznych automatach."""
    return np.sum([osc("square", base * k, n, 1.0, p) for k, p in ((2, 0), (3, 0.2), (4.16, 0.5), (5.43, 0.7), (6.79, 0.1), (8.21, 0.4))], 0) / 6


@lru_cache(maxsize=256)
def drum(kit: str, voice: str, tune: float = 0.0, seed: int = 0) -> Audio:
    """Uderzenie perkusji. kit: house, techno, trap, phonk, retro, lofi, modern, dnb albo numer zestawu z SoundFontu (np. "0", "32")."""
    if kit.isdigit():
        if sampler.available():
            key = GM.get(voice, 38)
            return sampler.note(128, int(kit), key, 112, 0.3) * 1.15
        kit = "modern"

    def t(d: float) -> np.ndarray:
        return np.arange(int(d * SR), dtype=np.float32) / SR

    if voice == "kick":
        cfg = {"house": (50, 190, 0.026, 0.3, 1.6, 0.5), "techno": (47, 210, 0.03, 0.34, 2.6, 0.45), "trap": (46, 230, 0.02, 0.22, 2.0, 0.7), "phonk": (46, 240, 0.024, 0.3, 4.0, 0.6),
               "retro": (52, 150, 0.03, 0.26, 1.5, 0.45), "lofi": (52, 120, 0.03, 0.2, 1.6, 0.2), "dnb": (56, 260, 0.018, 0.17, 2.2, 0.8)}.get(kit, (51, 200, 0.023, 0.25, 1.8, 0.6))
        base, top, sweep, dec, drive, click = cfg
        x = t(dec * 2.6)
        body = np.sin(2 * np.pi * np.cumsum(base + top * np.exp(-x / sweep) + 60 * np.exp(-x / 0.09)) / SR)
        body = np.tanh(body * drive) / math.tanh(drive) * np.exp(-((x / dec) ** 1.25))
        c = _bp(_noise(len(x), 3), 1800, 9000) * np.exp(-x / 0.0035) * click * 1.6
        out = body + c
        if kit == "lofi":
            out = mx.lopass(out[:, None], 3800)[:, 0]
        return _pan(out * np.clip((x[-1] - x) / 0.01, 0, 1), 0) * 0.95
    if voice in ("snare", "clap"):
        x = t(0.5 if kit == "retro" else 0.34)
        n = len(x)
        bursts = sum(np.where(x >= d, np.exp(-(np.maximum(0, x - d)) / 0.0065), 0) * a for d, a in ((0, 0.7), (0.011, 0.8), (0.023, 1.0)))
        tail = np.exp(-np.maximum(0, x - 0.023) / (0.17 if kit == "retro" else 0.085)) * (x >= 0.023)
        L, R = _bp(_noise(n, 11 + seed), 850, 7800), _bp(_noise(n, 21 + seed), 850, 7800)
        clap = np.stack([L, R], 1) * 0.55 + ((L + R) / 2)[:, None] * 0.6
        clap = clap * (bursts * 0.9 + tail * 0.75)[:, None]
        if voice == "clap":
            return (clap * 0.85).astype(np.float32)
        f = {"trap": 205, "dnb": 215, "lofi": 185, "retro": 178}.get(kit, 192)
        body = (np.sin(2 * np.pi * np.cumsum(f + 150 * np.exp(-x / 0.012)) / SR) + 0.5 * np.sin(2 * np.pi * f * 1.62 * x)) * np.exp(-x / 0.085)
        wires = _bp(_noise(n, 31 + seed), 2200, 11500) * np.exp(-x / (0.16 if kit == "retro" else 0.095))
        out = _pan(body.astype(np.float32) * 0.75 + wires * 0.62, 0) + clap * (0.4 if kit in ("trap", "house", "modern", "retro") else 0.12)
        if kit == "retro":  # bramkowany pogłos lat 80
            out = out + mx.reverb(out.astype(np.float32), 0.9, 7000, 0.004) * 0.5 * (x < 0.24)[:, None]
        if kit == "lofi":
            out = mx.lopass(out, 5200)
        return np.tanh(out * 1.2).astype(np.float32) * 0.85
    if voice in ("hat", "phat", "ohat"):
        d = {"hat": 0.028, "phat": 0.045, "ohat": 0.17}[voice] * (1.2 if kit == "retro" else 1)
        x = t(d * 5 + 0.02)
        core = _metal(len(x), 320 + 25 * seed) * 0.8 + _noise(len(x), 41 + seed) * 0.5
        out = mx.hipass(core[:, None], 7200 if kit != "lofi" else 5200, 4)[:, 0] * np.exp(-x / d)
        if kit == "lofi":
            out = mx.lopass(out[:, None], 8500)[:, 0]
        return _pan(out, 0) * 0.75
    if voice in ("ride", "crash", "crash2"):
        d = 0.55 if voice == "ride" else 1.35
        x = t(d * 3)
        a, b = _noise(len(x), 51 + seed), _noise(len(x), 61 + seed)
        m = _metal(len(x), 410)
        st = np.stack([a * 0.6 + m, b * 0.6 + m], 1)
        e = np.exp(-x / d) * 0.6 + np.exp(-x / 0.05) * 0.6
        return (mx.hipass(st, 3800 if voice == "ride" else 2600, 2) * e[:, None] * 0.5).astype(np.float32)
    if voice in ("shaker", "shaker2"):
        x = t(0.11)
        e = np.clip(x / 0.028, 0, 1) * np.exp(-np.maximum(0, x - 0.028) / 0.024)
        return _pan(mx.hipass(_noise(len(x), 71 + seed)[:, None], 5500, 2)[:, 0] * e, 0) * 0.5
    if voice in ("tom", "tom2", "tom3", "floor"):
        f = {"tom": 190, "tom2": 150, "tom3": 118, "floor": 84}[voice]
        x = t(0.55)
        b = np.sin(2 * np.pi * np.cumsum(f * (1 + 0.55 * np.exp(-x / 0.03))) / SR) * np.exp(-x / 0.17)
        return _pan(np.tanh(b * 1.6) + _bp(_noise(len(x), 5), 400, 5000) * np.exp(-x / 0.02) * 0.4, 0).astype(np.float32) * 0.8
    if voice == "rim":
        x = t(0.07)
        return _pan((np.sin(2 * np.pi * 1720 * x) + 0.6 * np.sin(2 * np.pi * 890 * x)) * np.exp(-x / 0.009) + _bp(_noise(len(x), 8), 2000, 9000) * np.exp(-x / 0.004), 0).astype(np.float32) * 0.6
    if voice in ("cowbell", "perc"):
        return _raw("syn:cowbell", 76, 0.12, 120, 0.8, 1) * 0.5
    if voice == "snap":
        x = t(0.16)
        e = np.exp(-x / 0.012) + 0.5 * np.where(x > 0.012, np.exp(-(np.maximum(0, x - 0.012)) / 0.03), 0)
        return _pan(_bp(_noise(len(x), 91), 1500, 6000) * e, 0).astype(np.float32) * 0.9
    if sampler.available():  # reszta instrumentów perkusyjnych z próbek
        return sampler.note(128, 0, GM.get(voice, 54), 112, 0.2)
    return drum(kit, "rim", tune, seed)


GM = {"kick": 36, "kick2": 35, "snare": 38, "snare2": 40, "rim": 37, "clap": 39, "hat": 42, "phat": 44, "ohat": 46, "ride": 51, "bell": 53, "crash": 49, "crash2": 57,
      "tom": 48, "tom2": 45, "tom3": 43, "floor": 41, "tamb": 54, "cowbell": 56, "bongo": 60, "bongo2": 61, "mconga": 62, "conga": 63, "conga2": 64, "timbale": 65,
      "agogo": 67, "cabasa": 69, "shaker": 70, "clave": 75, "block": 76, "triangle": 81, "perc": 63, "snap": 39}
