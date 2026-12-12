"""Kompozytor muzyki pod montaż - oryginalne utwory generowane na miejscu, w 100% bez licencji.

Zamiast dopasowywać montaż do przypadkowego utworu, odwracamy proces: reżyser planuje cięcia
na siatce rytmicznej, a kompozytor pisze muzykę dokładnie pod ten plan:
- sekcje (intro, budowanie, kulminacja, wyciszenie) zgrane z dramaturgią filmu,
- "drop" (wejście pełnego bitu) dokładnie na kulminacyjnym ujęciu,
- przed dropem: narastanie (riser), werbel przyspieszający i takt ciszy, który budzi napięcie,
- zakończenie "na guzik": akord-uderzenie na planszy CTA i wybrzmienie do końca filmu.

Każdy dźwięk (perkusja, bas, akordy, melodia) powstaje z syntezy addytywnej - brak próbek z zewnątrz.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import ffmpeg
from .sound import (
    SR,
    normalize,
    pan,
    reverb,
    sfx,
    soft_clip,
    spectral_filter,
    to_stereo,
    write_wav,
)

# --------------------------------------------------------------------------- style


@dataclass(frozen=True)
class Style:
    key: str
    label: str
    description: str
    bpm: tuple[int, int]
    mode: str  # major | minor | dorian
    progressions: tuple[tuple[int, ...], ...]  # stopnie skali (0 = tonika)
    sevenths: bool
    swing: float  # 0 = proste ósemki, 0.6 = mocny swing
    drums: str
    chords: str
    bass: str
    lead: str
    pump: float  # głębokość "pompowania" (sidechain) 0-1
    space: float  # pogłos 0-1
    roots: tuple[int, ...]  # możliwe toniki (MIDI)


STYLES: dict[str, Style] = {
    s.key: s
    for s in (
        Style("energy", "Energia", "Taneczny house/pop - sport, moda, eventy, promocje z pazurem.", (122, 126), "minor",
              ((0, 5, 2, 6), (0, 3, 5, 4), (5, 3, 0, 6)), False, 0.0, "house", "stab", "offbeat", "saw", 0.55, 0.35,
              (57, 55, 53, 52)),
        Style("trap", "Street / trap", "Ciężki bas 808, szybkie hi-haty - streetwear, motoryzacja, fitness, energia miasta.", (136, 146),
              "minor", ((0, 5, 6, 4), (0, 3, 5, 6), (0, 0, 5, 4)), False, 0.0, "trap", "darkpad", "808", "bell", 0.0, 0.3,
              (53, 52, 55, 50)),
        Style("chill", "Chill / lo-fi", "Ciepłe akordy jazzowe, swing, trzaski winylu - kawiarnie, rękodzieło, lifestyle.", (80, 90),
              "major", ((1, 4, 0, 5), (3, 2, 1, 0), (0, 5, 1, 4)), True, 0.58, "chill", "keys", "round", "keys", 0.12, 0.45,
              (53, 55, 57, 50)),
        Style("cinematic", "Kinowy / epicki", "Smyczkowe ostinato, bębny taiko, potężne uderzenia - premium, zapowiedzi, przemiany.", (88, 96),
              "minor", ((0, 5, 2, 6), (0, 5, 3, 4), (0, 2, 5, 6)), False, 0.0, "taiko", "strings", "drone", "ostinato", 0.0, 0.7,
              (50, 52, 53, 48)),
        Style("luxury", "Luksus / deep", "Głęboki, elegancki groove - biżuteria, kosmetyki, nieruchomości, hotele.", (114, 120),
              "minor", ((0, 3, 6, 5), (0, 6, 5, 6), (3, 0, 5, 4)), True, 0.12, "deep", "warmpad", "sub", "piano", 0.35, 0.55,
              (55, 53, 57, 52)),
        Style("upbeat", "Pozytywny pop", "Radosny, lekki, słoneczny - jedzenie, dzieci, podróże, usługi lokalne.", (108, 118),
              "major", ((0, 4, 5, 3), (5, 3, 0, 4), (0, 5, 3, 4)), False, 0.08, "pop", "marimba", "pluckbass", "bellpop", 0.2, 0.35,
              (60, 62, 57, 55)),
        Style("emotional", "Emocje / inspiracja", "Fortepian i smyczki narastające do kulminacji - historie, metamorfozy, podziękowania.", (72, 82),
              "major", ((5, 3, 0, 4), (0, 4, 5, 3), (3, 4, 5, 5)), False, 0.0, "soft", "pianoarp", "drone", "piano", 0.0, 0.75,
              (57, 60, 55, 53)),
        Style("retro", "Retro synthwave", "Neonowe arpeggia i bramkowany werbel lat 80 - gaming, technologie, noc, auta.", (98, 110),
              "minor", ((0, 5, 2, 6), (0, 6, 5, 6), (5, 6, 0, 0)), False, 0.0, "retro", "synthpad", "octave", "arp", 0.25, 0.6,
              (52, 57, 55, 50)),
    )
}

SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10), "dorian": (0, 2, 3, 5, 7, 9, 10)}
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "H"]


def hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


# --------------------------------------------------------------------------- plan utworu


@dataclass
class Section:
    start_bar: int
    bars: int
    energy: int  # 0 = tło, 1 = lekki rytm, 2 = pełny groove, 3 = kulminacja
    kind: str = "main"  # intro | main | build | drop | break | outro


@dataclass
class MusicPlan:
    style: str
    bpm: float
    duration: float
    sections: list[Section]
    seed: int = 1
    root: int | None = None
    end_hit: float | None = None  # sekunda akordu kończącego (plansza CTA)
    sfx_drop: bool = True  # riser + uderzenie na drop
    stop_before_drop: bool = True  # takt (beat) ciszy przed dropem

    @property
    def beat(self) -> float:
        return 60.0 / self.bpm

    @property
    def bar(self) -> float:
        return 4 * self.beat

    def drop_times(self) -> list[float]:
        return [s.start_bar * self.bar for s in self.sections if s.kind == "drop"]


def simple_plan(style: str, duration: float, seed: int = 1, bpm: float | None = None, energy: float = 0.6,
                drop_at: float | None = None, end_hit: bool = True) -> MusicPlan:
    """Plan dla samodzielnego utworu (generator w bibliotece) - intro, budowanie, kulminacja, zakończenie."""
    st = STYLES[style]
    r = np.random.default_rng(seed)
    bpm = bpm or float(r.integers(st.bpm[0], st.bpm[1] + 1))
    bar = 240.0 / bpm
    n_bars = max(2, int(math.ceil(duration / bar)))
    drop_bar = int(round(drop_at / bar)) if drop_at else max(1, min(n_bars - 1, int(round(n_bars * 0.3))))
    drop_bar = max(1, min(drop_bar, n_bars - 1))
    sections: list[Section] = []
    hi = 3 if energy > 0.45 else 2
    if drop_bar >= 2:
        sections.append(Section(0, drop_bar - 1, 1 if energy > 0.3 else 0, "intro"))
        sections.append(Section(drop_bar - 1, 1, 1, "build"))
    else:
        sections.append(Section(0, drop_bar, 1, "build"))
    rest = n_bars - drop_bar
    if rest > 10:
        a = rest // 2
        sections.append(Section(drop_bar, a - 2, hi, "drop"))
        sections.append(Section(drop_bar + a - 2, 2, max(0, hi - 2), "break"))
        sections.append(Section(drop_bar + a, 1, 1, "build"))
        sections.append(Section(drop_bar + a + 1, rest - a - 1, hi, "drop"))
    else:
        sections.append(Section(drop_bar, rest, hi, "drop"))
    hit = None
    if end_hit and duration > 6:
        hit = max(bar, (n_bars - 1) * bar if (n_bars - 1) * bar < duration - 0.8 else duration - 1.2)
    return MusicPlan(style=style, bpm=bpm, duration=duration, sections=sections, seed=seed, end_hit=hit)


# --------------------------------------------------------------------------- harmonia


def _scale_note(root: int, mode: str, degree: int) -> int:
    sc = SCALES[mode]
    return root + sc[degree % 7] + 12 * (degree // 7)


def chord_notes(root: int, mode: str, degree: int, sevenths: bool, ninths: bool = False) -> list[int]:
    n = 4 if sevenths else 3
    notes = [_scale_note(root, mode, degree + 2 * k) for k in range(n)]
    if ninths:
        notes.append(_scale_note(root, mode, degree + 8))
    return notes


def voice(chord: list[int], prev: list[int] | None, center: int = 62) -> list[int]:
    """Prowadzenie głosów: dobór przewrotu najbliższego poprzedniemu akordowi."""
    pcs = [n % 12 for n in chord]
    best, best_cost = None, 1e9
    for inv in range(len(pcs)):
        rot = pcs[inv:] + pcs[:inv]
        base = center - 7 + ((rot[0] - (center - 7)) % 12)
        notes = [base]
        for pc in rot[1:]:
            nxt = notes[-1] + ((pc - notes[-1]) % 12 or 12)
            notes.append(nxt)
        if prev:
            cost = sum(min(abs(a - b) for b in prev) for a in notes)
        else:
            cost = abs(sum(notes) / len(notes) - center) * 2
        if cost < best_cost:
            best, best_cost = notes, cost
    return best or chord


# --------------------------------------------------------------------------- instrumenty (synteza addytywna)


def _partials(freq: float, n: int, t: np.ndarray, partials: list[tuple[float, float, float]], phase_seed: int = 0) -> np.ndarray:
    """Suma sinusoid: (stosunek częstotliwości, amplituda, tempo zaniku 1/s)."""
    out = np.zeros(n)
    rph = np.random.default_rng(abs(int(phase_seed)))
    for ratio, amp, decay in partials:
        f = freq * ratio
        if f >= SR * 0.45 or amp <= 0:
            continue
        env = np.exp(-decay * t) if decay > 0 else 1.0
        out += amp * env * np.sin(2 * np.pi * f * t + rph.uniform(0, 2 * np.pi))
    return out


def _env(n: int, a: float, r: float, hold: float) -> np.ndarray:
    t = np.arange(n) / SR
    att = np.clip(t / max(a, 1e-3), 0, 1)
    rel = np.clip(1 - (t - hold) / max(r, 1e-3), 0, 1)
    return att * np.where(t > hold, rel, 1.0)


def saw_partials(freq: float, bright: float, k_max: int = 40, decay_k: float = 0.0) -> list[tuple[float, float, float]]:
    cutoff = 300 + 9000 * bright ** 2
    out = []
    for k in range(1, k_max + 1):
        if freq * k > 16000:
            break
        a = (1 / k) / math.sqrt(1 + (freq * k / cutoff) ** 4)
        out.append((k, a, decay_k * k))
    return out


@lru_cache(maxsize=4096)
def _note(inst: str, midi: float, dur: float, bright: float, seed: int) -> np.ndarray:
    """Jedna nuta instrumentu (mono). Wynik keszowany - powtarzające się nuty liczymy raz."""
    f = hz(midi)
    tail = {"pad": 1.2, "darkpad": 1.4, "warmpad": 1.2, "strings": 1.0, "synthpad": 1.0, "keys": 0.8, "piano": 1.6,
            "pianoarp": 1.4, "bell": 1.4, "bellpop": 1.0, "marimba": 0.6, "stab": 0.25, "pluck": 0.5, "saw": 0.25,
            "arp": 0.25, "ostinato": 0.3, "sub": 0.08, "round": 0.1, "808": 0.4, "offbeat": 0.05, "octave": 0.05,
            "pluckbass": 0.15, "drone": 0.8}.get(inst, 0.4)
    n = int((dur + tail) * SR)
    t = np.arange(n) / SR
    hold = dur
    if inst in ("pad", "warmpad", "synthpad"):
        out = np.zeros(n)
        for det, pan_ in ((-0.09, 0), (0.0, 0), (0.08, 0)):
            out += _partials(f * 2 ** (det / 12), n, t, saw_partials(f, bright * 0.8, 24), seed + int(det * 100))
        att = 0.35 if inst != "synthpad" else 0.12
        return out * _env(n, att, tail, hold) * 0.22
    if inst == "darkpad":
        out = sum(_partials(f * 2 ** (d / 12), n, t, saw_partials(f, 0.25, 12), seed) for d in (-0.07, 0.07))
        return out * _env(n, 0.5, tail, hold) * 0.25
    if inst == "strings":
        vib = 1 + 0.004 * np.sin(2 * np.pi * 5.2 * t) * np.clip((t - 0.25) / 0.4, 0, 1)
        ph_t = np.cumsum(vib) / SR
        out = np.zeros(n)
        for d in (-0.06, 0.0, 0.07):
            out += _partials(f * 2 ** (d / 12), n, ph_t, saw_partials(f, bright * 0.7, 20), seed + 3)
        return out * _env(n, 0.45, tail, hold) * 0.2
    if inst == "keys":  # piano elektryczne (Rhodes): sinus + "dzwonek" w ataku + tremolo
        p = [(1, 1.0, 1.6), (2, 0.35, 3.0), (3, 0.12, 5.0), (7.1, 0.25 * bright, 18.0), (1.003, 0.4, 1.8)]
        trem = 1 + 0.12 * np.sin(2 * np.pi * 4.5 * t)
        return _partials(f, n, t, p, seed) * _env(n, 0.004, 0.25, hold) * trem * 0.35
    if inst in ("piano", "pianoarp"):
        B = 0.0004
        p = [(k * math.sqrt(1 + B * k * k), (1 / k ** 1.1) * (0.55 + 0.45 * bright), 0.9 + 0.55 * k) for k in range(1, 14)]
        hammer = spectral_filter(np.random.default_rng(seed).standard_normal(n), lo=800, hi=5000) * np.exp(-t * 90) * 0.06
        return (_partials(f, n, t, p, seed) + hammer) * _env(n, 0.003, 0.35, hold + 0.1) * 0.32
    if inst in ("bell", "bellpop"):
        p = [(1, 1.0, 2.2), (2.0, 0.5, 3.5), (2.76, 0.35, 4.0), (5.4, 0.2, 7.0), (8.93, 0.1, 10)]
        if inst == "bellpop":
            p = [(1, 1.0, 3.0), (2.0, 0.45, 5.0), (3.0, 0.25, 7.0), (4.0, 0.1, 9.0)]
        return _partials(f, n, t, p, seed) * _env(n, 0.002, 0.3, hold) * 0.3
    if inst == "marimba":
        p = [(1, 1.0, 6.0), (4.0, 0.35, 14.0), (9.9, 0.08, 30.0)]
        return _partials(f, n, t, p, seed) * _env(n, 0.002, 0.15, hold) * 0.45
    if inst in ("stab", "pluck", "arp", "ostinato"):
        decay = {"stab": 0.35, "pluck": 0.9, "arp": 0.6, "ostinato": 0.4}[inst]
        p = [(k, a, d + decay * k * 0.9) for k, a, d in saw_partials(f, bright, 30)]
        dets = (-0.08, 0.08) if inst in ("stab", "arp") else (0.0,)
        out = sum(_partials(f * 2 ** (d / 12), n, t, p, seed) for d in dets) / len(dets)
        return out * _env(n, 0.003, 0.12, hold) * (0.28 if inst != "ostinato" else 0.33)
    if inst == "saw":  # lead: piła z filtrem otwierającym się w ataku i vibrato
        vib = 1 + 0.006 * np.sin(2 * np.pi * 5.5 * t) * np.clip((t - 0.18) / 0.3, 0, 1)
        ph_t = np.cumsum(vib) / SR
        out = _partials(f, n, ph_t, saw_partials(f, bright, 30), seed) + 0.6 * _partials(f * 1.006, n, ph_t, saw_partials(f, bright, 30), seed + 1)
        return out * _env(n, 0.01, 0.15, hold) * 0.16
    # basy
    if inst == "808":
        glide = 1 + 0.5 * np.exp(-t * 30)
        ph = 2 * np.pi * np.cumsum(f * glide) / SR
        body = np.sin(ph) + 0.25 * np.sin(2 * ph)
        return soft_clip(body * 1.8, 1.5) * np.exp(-t * 0.9) * _env(n, 0.002, 0.25, hold) * 0.55
    if inst in ("sub", "round", "offbeat", "octave", "pluckbass", "drone"):
        if inst == "drone":
            p = saw_partials(f, 0.35, 10)
            return _partials(f, n, t, [(1, 1.2, 0)] + p, seed) * _env(n, 0.3, 0.6, hold) * 0.22
        if inst == "pluckbass":
            p = [(1, 1.0, 3.0), (2, 0.5, 8.0), (3, 0.25, 12.0)]
            return _partials(f, n, t, p, seed) * _env(n, 0.003, 0.08, hold) * 0.5
        harm = {"sub": [(1, 1.0, 0), (2, 0.15, 0)], "round": [(1, 1.0, 0.8), (2, 0.3, 1.5), (3, 0.08, 3)],
                "offbeat": [(1, 1.0, 0), (2, 0.4, 2.0), (3, 0.25, 4.0), (4, 0.12, 6.0)],
                "octave": [(1, 1.0, 0), (2, 0.5, 3.0), (3, 0.3, 5.0), (5, 0.1, 8.0)]}[inst]
        body = _partials(f, n, t, harm, seed)
        return soft_clip(body * 1.3, 1.2) * _env(n, 0.004, 0.06, hold) * 0.45
    raise ValueError(inst)


# --------------------------------------------------------------------------- perkusja


@lru_cache(maxsize=64)
def _drum(kind: str, seed: int = 0, tune: float = 0.0) -> np.ndarray:
    """Jeden dźwięk perkusji; tune = częstotliwość strojenia bębnów tonalnych (taiko, tom) do tonacji."""
    r = np.random.default_rng(seed + 11)
    if kind in ("kick", "kick_soft", "kick_deep"):
        dur = 0.5 if kind == "kick" else 0.6
        t = np.arange(int(dur * SR)) / SR
        f0, f1, sweep = {"kick": (160, 48, 34), "kick_soft": (120, 46, 28), "kick_deep": (110, 42, 22)}[kind]
        f = f1 + (f0 - f1) * np.exp(-t * sweep)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * (7 if kind == "kick" else 5.5))
        click = spectral_filter(r.standard_normal(t.size), lo=1500, hi=8000) * np.exp(-t * 400) * (0.35 if kind == "kick" else 0.12)
        return soft_clip((body + click) * 1.4, 1.3) * 0.95
    if kind in ("snare", "clap", "rim", "gated"):
        dur = {"snare": 0.35, "clap": 0.4, "rim": 0.12, "gated": 0.5}[kind]
        t = np.arange(int(dur * SR)) / SR
        noise = r.standard_normal(t.size)
        if kind == "rim":
            return (np.sin(2 * np.pi * 820 * t) * 0.6 + spectral_filter(noise, lo=2000, hi=9000) * 0.3) * np.exp(-t * 70) * 0.6
        if kind == "clap":
            env = np.zeros(t.size)
            for d in (0.0, 0.011, 0.022):
                env += np.where(t >= d, np.exp(-(t - d) * 160), 0)
            env += np.where(t >= 0.03, np.exp(-(t - 0.03) * 14), 0) * 0.8
            return spectral_filter(noise, lo=900, hi=8000) * env * 0.55
        tone = (np.sin(2 * np.pi * 185 * t) + 0.5 * np.sin(2 * np.pi * 330 * t)) * np.exp(-t * 22)
        sn = spectral_filter(noise, lo=1200, hi=10000) * np.exp(-t * (16 if kind == "snare" else 6))
        x = tone * 0.5 + sn * 0.6
        if kind == "gated":  # werbel lat 80: duży pogłos ucięty bramką
            x = reverb(x, wet=0.9, seconds=0.9, seed=seed)[: t.size, 0] * np.where(t < 0.32, 1.0, np.exp(-(t - 0.32) * 60))
        return x * 0.7
    if kind in ("hat", "ohat", "shaker"):
        dur = {"hat": 0.06, "ohat": 0.35, "shaker": 0.09}[kind]
        t = np.arange(int(dur * SR)) / SR
        metal = sum(np.sign(np.sin(2 * np.pi * fr * t)) for fr in (3150, 4580, 5940, 7270, 8320, 10450)) / 6
        noise = r.standard_normal(t.size)
        x = spectral_filter(metal * 0.6 + noise * 0.5, lo=7000 if kind != "shaker" else 4500, hi=16000)
        decay = {"hat": 70, "ohat": 9, "shaker": 40}[kind]
        env = np.exp(-t * decay)
        if kind == "shaker":
            env *= np.clip(t / 0.012, 0, 1)
        return x * env * (0.35 if kind == "hat" else 0.3)
    if kind in ("taiko", "tom"):
        dur = 0.9 if kind == "taiko" else 0.5
        t = np.arange(int(dur * SR)) / SR
        base = tune if tune else 68.0
        f = (base if kind == "taiko" else base * 1.5 * (2 if base < 70 else 1)) * (1 + 0.6 * np.exp(-t * 18))
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * (5 if kind == "taiko" else 9))
        skin = spectral_filter(r.standard_normal(t.size), lo=150, hi=1800) * np.exp(-t * 30) * 0.4
        return soft_clip((body + skin) * 1.5, 1.4) * 0.9
    if kind == "crash":
        t = np.arange(int(2.4 * SR)) / SR
        metal = sum(np.sin(2 * np.pi * fr * t + r.uniform(0, 6)) for fr in (420, 567, 813, 1170, 1523, 2210, 3490, 5120)) / 8
        x = spectral_filter(r.standard_normal(t.size) * 0.7 + metal * 0.5, lo=3500, hi=15000) * np.exp(-t * 2.2)
        return x * 0.45
    raise ValueError(kind)


# siatki 16 kroków na takt: (instrument, kroki, głośność) dla poziomów energii 1..3
PATTERNS: dict[str, dict[int, list[tuple[str, tuple[int, ...], float]]]] = {
    "house": {
        1: [("kick", (0, 4, 8, 12), 0.75), ("hat", tuple(range(2, 16, 4)), 0.5)],
        2: [("kick", (0, 4, 8, 12), 0.95), ("clap", (4, 12), 0.7), ("ohat", (2, 6, 10, 14), 0.45), ("hat", tuple(range(16)), 0.22)],
        3: [("kick", (0, 4, 8, 12), 1.0), ("clap", (4, 12), 0.8), ("ohat", (2, 6, 10, 14), 0.55), ("hat", tuple(range(16)), 0.3),
            ("shaker", tuple(range(1, 16, 2)), 0.25)],
    },
    "trap": {
        1: [("hat", tuple(range(0, 16, 2)), 0.45)],
        2: [("kick", (0, 7, 10), 0.9), ("clap", (8,), 0.8), ("hat", tuple(range(0, 16, 2)), 0.5)],
        3: [("kick", (0, 3, 7, 10), 1.0), ("clap", (8,), 0.9), ("snare", (8,), 0.5), ("hat", tuple(range(0, 16, 2)), 0.55),
            ("ohat", (6,), 0.35)],
    },
    "chill": {
        1: [("hat", tuple(range(0, 16, 2)), 0.35), ("rim", (12,), 0.35)],
        2: [("kick_soft", (0, 7, 10), 0.85), ("snare", (4, 12), 0.5), ("hat", tuple(range(0, 16, 2)), 0.38)],
        3: [("kick_soft", (0, 7, 10), 0.9), ("snare", (4, 12), 0.55), ("hat", tuple(range(0, 16, 2)), 0.42), ("shaker", (3, 11), 0.3)],
    },
    "taiko": {
        1: [("taiko", (0, 8), 0.6)],
        2: [("taiko", (0, 3, 6, 8, 11, 14), 0.8), ("tom", (12, 13), 0.4)],
        3: [("taiko", (0, 3, 6, 8, 10, 11, 14), 0.95), ("tom", (4, 12, 13, 15), 0.5), ("snare", (4, 12), 0.35)],
    },
    "deep": {
        1: [("kick_deep", (0, 8), 0.7), ("shaker", tuple(range(2, 16, 4)), 0.3)],
        2: [("kick_deep", (0, 4, 8, 12), 0.85), ("rim", (4, 12, 14), 0.4), ("hat", (2, 6, 10, 14), 0.35), ("shaker", tuple(range(16)), 0.15)],
        3: [("kick_deep", (0, 4, 8, 12), 0.9), ("clap", (4, 12), 0.45), ("rim", (7, 14), 0.35), ("ohat", (2, 6, 10, 14), 0.35),
            ("shaker", tuple(range(16)), 0.2)],
    },
    "pop": {
        1: [("shaker", tuple(range(0, 16, 2)), 0.35), ("kick_soft", (0, 8), 0.6)],
        2: [("kick", (0, 8, 10), 0.85), ("clap", (4, 12), 0.75), ("shaker", tuple(range(0, 16, 2)), 0.35)],
        3: [("kick", (0, 6, 8, 10), 0.95), ("clap", (4, 12), 0.85), ("hat", tuple(range(16)), 0.22), ("shaker", tuple(range(1, 16, 2)), 0.3)],
    },
    "soft": {
        1: [],
        2: [("kick_soft", (0, 8), 0.55), ("rim", (4, 12), 0.25)],
        3: [("kick_soft", (0, 8, 10), 0.75), ("snare", (4, 12), 0.4), ("shaker", tuple(range(0, 16, 2)), 0.22)],
    },
    "retro": {
        1: [("hat", tuple(range(0, 16, 2)), 0.35)],
        2: [("kick", (0, 8), 0.9), ("gated", (4, 12), 0.75), ("hat", tuple(range(0, 16, 2)), 0.4)],
        3: [("kick", (0, 6, 8), 1.0), ("gated", (4, 12), 0.85), ("hat", tuple(range(16)), 0.3), ("tom", (14, 15), 0.35)],
    },
}

# rytmy akordów (krok startu, długość w krokach)
CHORD_RHYTHM = {
    "stab": [(2, 1), (6, 1), (10, 1), (14, 1)],
    "keys": [(0, 5), (6, 2), (10, 6)],
    "marimba": [(0, 2), (3, 2), (6, 2), (8, 2), (11, 2), (14, 2)],
    "pianoarp": None,  # arpeggio
    "warmpad": [(0, 16)],
    "darkpad": [(0, 16)],
    "strings": [(0, 16)],
    "synthpad": [(0, 16)],
}
BASS_RHYTHM = {
    "offbeat": [(2, 2), (6, 2), (10, 2), (14, 2)],
    "808": [(0, 7), (10, 6)],
    "round": [(0, 4), (7, 3), (10, 4)],
    "drone": [(0, 16)],
    "sub": [(0, 3), (3, 2), (7, 3), (10, 3), (14, 2)],
    "pluckbass": [(0, 2), (3, 1), (6, 2), (8, 2), (11, 1), (14, 2)],
    "octave": [(i, 1) for i in range(0, 16, 2)],
}


# --------------------------------------------------------------------------- kompozycja


@dataclass
class Event:
    time: float
    dur: float
    inst: str
    midi: float
    vel: float
    bright: float = 0.6
    stem: str = "chords"


@dataclass
class Composition:
    events: list[Event] = field(default_factory=list)
    drums: list[tuple[float, str, float]] = field(default_factory=list)  # (czas, rodzaj, głośność)
    fx: list[tuple[float, str, float]] = field(default_factory=list)  # (moment akcentu, rodzaj sfx, głośność)
    kicks: list[float] = field(default_factory=list)
    key_name: str = ""
    root: int = 0
    chords: list[str] = field(default_factory=list)


def _motif(r: np.random.Generator, steps: int = 16) -> list[tuple[int, int, int]]:
    """Motyw melodyczny: (krok, długość, stopień względem akordu: 0..4 = dźwięki akordu, 5 = przejściowy)."""
    rhythms = [
        [(0, 3), (3, 3), (6, 2), (10, 2), (12, 4)],
        [(0, 2), (2, 2), (4, 4), (10, 2), (12, 2), (14, 2)],
        [(2, 2), (4, 2), (6, 4), (12, 4)],
        [(0, 4), (6, 2), (8, 2), (10, 6)],
        [(0, 1), (2, 1), (4, 2), (7, 3), (10, 2), (12, 4)],
    ]
    rh = rhythms[int(r.integers(len(rhythms)))]
    contour = r.choice([0, 1, 2, 3], size=len(rh), p=[0.25, 0.3, 0.3, 0.15])
    out = []
    for (st, ln), c in zip(rh, contour):
        strong = st % 4 == 0
        out.append((st, ln, int(c) if strong else int(r.choice([int(c), 5]))))
    return out


def compose(plan: MusicPlan) -> Composition:
    st = STYLES[plan.style]
    r = np.random.default_rng(plan.seed)
    root = plan.root or int(r.choice(st.roots))
    prog = st.progressions[int(r.integers(len(st.progressions)))]
    beat, bar = plan.beat, plan.bar
    step = beat / 4
    comp = Composition(key_name=f"{NOTE_NAMES[root % 12]} {'dur' if st.mode == 'major' else 'moll'}", root=root)
    motif = _motif(r)
    motif_b = _motif(r)
    swing = st.swing
    end_hit = plan.end_hit
    total_bars = max(s.start_bar + s.bars for s in plan.sections)
    prev_voicing: list[int] | None = None
    drops = set(s.start_bar for s in plan.sections if s.kind == "drop")

    def at(bar_i: int, stp: float) -> float:
        t = bar_i * bar + stp * step
        if swing and int(stp) % 2 == 1:  # swing: opóźnione nieparzyste szesnastki
            t += step * swing * 0.5
        return t

    def active(t: float) -> bool:
        return (end_hit is None or t < end_hit - 0.02) and t < plan.duration + 0.05

    section_of = {}
    for s in plan.sections:
        for b in range(s.start_bar, s.start_bar + s.bars):
            section_of[b] = s

    for b in range(total_bars):
        sec = section_of.get(b)
        if sec is None:
            continue
        e = sec.energy
        deg = prog[b % len(prog)]
        chord = chord_notes(root, st.mode, deg, st.sevenths, ninths=st.sevenths and e >= 2)
        comp.chords.append(NOTE_NAMES[chord[0] % 12])
        voiced = voice(chord, prev_voicing, center=62 if st.chords not in ("strings", "darkpad") else 58)
        prev_voicing = voiced
        bar_t = b * bar
        is_build = sec.kind == "build"
        last_bar_before_drop = (b + 1) in drops
        gap_bar = last_bar_before_drop and plan.stop_before_drop  # ostatni beat przed dropem = cisza
        bright = {0: 0.25, 1: 0.45, 2: 0.7, 3: 0.9}[e]
        if is_build:
            bright = 0.5

        # ---- akordy
        rhythm = CHORD_RHYTHM.get(st.chords)
        if st.chords == "pianoarp":
            order = voiced + [voiced[0] + 12, voiced[1] + 12]
            pattern = [0, 1, 2, 3, 2, 1, 3, 4] if len(order) > 4 else [0, 1, 2, 1, 0, 1, 2, 3]
            sub = 2  # ósemki
            for k in range(8):
                tt = at(b, k * sub)
                if active(tt) and not (gap_bar and k * sub >= 12):
                    comp.events.append(Event(tt, step * sub * 1.6, "pianoarp", order[pattern[k] % len(order)] - 12 + (12 if k % 4 == 3 else 0),
                                             0.5 + 0.15 * (k % 2 == 0), bright))
            if e >= 1:
                comp.events.append(Event(bar_t, bar * (0.75 if gap_bar else 1), "strings", voiced[0] - 12, 0.25 + 0.15 * e, 0.4, "pads"))
        else:
            if st.chords == "stab" and e <= 1:
                rhythm = [(0, 16)]
                inst = "pad"
            else:
                inst = st.chords
            for stp, ln in rhythm or [(0, 16)]:
                tt = at(b, stp)
                if not active(tt) or (gap_bar and stp >= 12):
                    continue
                ln_eff = min(ln, 12 - stp) if gap_bar else ln
                vel = 0.34 + 0.2 * e
                for nn in voiced:
                    comp.events.append(Event(tt, step * ln_eff * 0.95, inst, nn, vel / len(voiced) * 2.2, bright, "chords"))
            if st.chords == "stab" and e >= 2:  # podkład padu pod stabami
                for nn in voiced:
                    comp.events.append(Event(bar_t, bar * (0.75 if gap_bar else 1), "pad", nn, 0.22, 0.35, "pads"))

        # ---- bas
        if e >= 1 or st.bass in ("drone",):
            broot = chord[0]
            while broot > 45:
                broot -= 12
            while broot < 33:
                broot += 12
            brh = BASS_RHYTHM[st.bass]
            if e == 1 and st.bass in ("offbeat", "octave", "sub", "pluckbass"):
                brh = [(0, 8), (8, 8)] if st.bass != "offbeat" else [(2, 2), (10, 2)]
            for k, (stp, ln) in enumerate(brh):
                tt = at(b, stp)
                if not active(tt) or (last_bar_before_drop and plan.stop_before_drop and stp >= 12):
                    continue
                m = broot + (12 if st.bass == "octave" and k % 2 == 1 else 0)
                if st.bass == "808" and k == 1 and r.random() < 0.5:
                    m = broot + int(r.choice([7, 10, 12])) - (12 if broot + 12 > 52 else 0)
                comp.events.append(Event(tt, step * ln * 0.95, st.bass, m, 0.5 + 0.12 * e, 0.5, "bass"))

        # ---- melodia (kulminacja, czasem druga połowa sekcji głównej)
        if e >= 3 or (e == 2 and st.lead in ("piano", "keys", "bell") and b % 4 >= 2):
            mot = motif if (b // 2) % 2 == 0 else motif_b
            tones = sorted(chord)
            lead_oct = 12 if st.lead not in ("ostinato", "arp") else 0
            if st.lead in ("arp", "ostinato"):
                seq = voiced + [voiced[0] + 12]
                for k in range(16 if st.lead == "arp" else 8):
                    stp = k * (1 if st.lead == "arp" else 2)
                    tt = at(b, stp)
                    if active(tt) and not (gap_bar and stp >= 12):
                        comp.events.append(Event(tt, step * (1 if st.lead == "arp" else 2) * 0.9, st.lead,
                                                 seq[k % len(seq)] + (12 if st.lead == "arp" else 0), 0.42, bright, "lead"))
            else:
                for stp, ln, deg_i in mot:
                    tt = at(b, stp)
                    if not active(tt):
                        continue
                    if deg_i == 5:
                        base = tones[1]
                        m = _scale_note(root, st.mode, (SCALES[st.mode].index((base - root) % 12) + 1) if (base - root) % 12 in SCALES[st.mode] else 0) + 12 * ((base - root) // 12)
                    else:
                        m = tones[deg_i % len(tones)] + 12 * (deg_i // len(tones))
                    while m < 64:
                        m += 12
                    comp.events.append(Event(tt, step * ln * 0.9, st.lead, m + lead_oct - 12, 0.55, bright, "lead"))

        # ---- perkusja
        pat = PATTERNS[st.drums].get(min(3, e), []) if e >= 1 else []
        for kind, steps_, vel in pat:
            for stp in steps_:
                tt = at(b, stp)
                if not active(tt):
                    continue
                if last_bar_before_drop and plan.stop_before_drop and stp >= 12:
                    continue  # cisza przed dropem
                v = vel * (1.0 if stp % 4 == 0 else 0.85) * (0.9 + 0.2 * r.random())
                comp.drums.append((tt, kind, v))
                if kind.startswith("kick"):
                    comp.kicks.append(tt)
        # hi-hat rolls (trap) na końcu taktu
        if st.drums == "trap" and e >= 2 and r.random() < 0.6:
            for k in range(6):
                tt = bar_t + (12 + k * 2 / 3) * step
                if active(tt) and not last_bar_before_drop:
                    comp.drums.append((tt, "hat", 0.3 + 0.04 * k))
        # przejście perkusyjne na końcu frazy (co 4 takty)
        if e >= 2 and b % 4 == 3 and not last_bar_before_drop and st.drums != "soft":
            for k, stp in enumerate((12, 13, 14, 15)):
                tt = at(b, stp)
                if active(tt):
                    comp.drums.append((tt, "tom" if st.drums in ("taiko", "retro") else "snare", 0.35 + 0.1 * k))
        # budowanie: werbel przyspieszający
        if is_build:
            for k in range(16):
                frac = k / 16
                if frac < 0.5 and k % 2:
                    continue
                tt = at(b, k)
                if last_bar_before_drop and plan.stop_before_drop and k >= 12:
                    continue
                if active(tt):
                    comp.drums.append((tt, "snare", 0.2 + 0.5 * frac))
        # talerz na początku sekcji
        if b == sec.start_bar and e >= 2 and active(bar_t):
            comp.drums.append((bar_t, "crash", 0.55 if sec.kind == "drop" else 0.35))

    # ---- efekty: riser przed dropem, uderzenie na dropie
    if plan.sfx_drop:
        for s in plan.sections:
            if s.kind == "drop" and s.start_bar > 0:
                tt = s.start_bar * bar
                if tt < plan.duration - 0.5:
                    comp.fx.append((tt, "riser", 1.0))
                    comp.fx.append((tt, "impact" if st.drums not in ("taiko",) else "boom", 0.55))

    # ---- zakończenie: akord-uderzenie i wybrzmienie
    if end_hit is not None and end_hit < plan.duration:
        last_deg = 0
        chord = chord_notes(root, st.mode, last_deg, st.sevenths)
        voiced = voice(chord, prev_voicing)
        ring = max(0.6, plan.duration - end_hit)
        end_inst = {"keys": "keys", "pianoarp": "piano", "marimba": "bellpop"}.get(st.chords, "pad")
        for nn in voiced:
            comp.events.append(Event(end_hit, ring, end_inst, nn, 0.5, 0.75, "chords"))
            comp.events.append(Event(end_hit, ring, "pad", nn, 0.2, 0.5, "pads"))
        bm = chord[0]
        while bm > 45:
            bm -= 12
        comp.events.append(Event(end_hit, min(ring, 2.5), "808" if st.bass == "808" else "sub", bm, 0.9, 0.5, "bass"))
        comp.drums.append((end_hit, "crash", 0.6))
        comp.drums.append((end_hit, "kick" if st.drums not in ("taiko",) else "taiko", 1.0))
        comp.fx.append((end_hit, "impact", 0.4))
    return comp


# --------------------------------------------------------------------------- miks i mastering


def _place(buf: np.ndarray, x: np.ndarray, t: float, gain: float) -> None:
    i = int(round(t * SR))
    if i >= buf.shape[0] or i + x.shape[0] <= 0:
        return
    j = min(buf.shape[0], i + x.shape[0])
    src = x[max(0, -i): j - i]
    buf[max(0, i): j] += src * gain


def _filtered_segment(x: np.ndarray, a: int, b: int, cutoff: float, fade: int) -> None:
    """Filtr dolnoprzepustowy na fragmencie [a, b) z płynnym przejściem na brzegach (w miejscu)."""
    a0, b0 = max(0, a - fade), min(x.shape[0], b + fade)
    if b0 - a0 < 16:
        return
    seg = spectral_filter(x[a0:b0], hi=cutoff, order=2)
    w = np.ones(b0 - a0)
    ra = a - a0
    rb = b0 - b
    if ra > 0:
        w[:ra] = np.linspace(0, 1, ra)
    if rb > 0:
        w[-rb:] = np.linspace(1, 0, rb)
    x[a0:b0] = x[a0:b0] * (1 - w[:, None]) + seg * w[:, None]


def _section_filters(music: np.ndarray, plan: MusicPlan) -> np.ndarray:
    """Dramaturgia brzmienia: stłumione intro/wyciszenie i filtr otwierający się w budowaniu (jak w klubie)."""
    out = music.copy()
    fade = int(0.04 * SR)
    for s in plan.sections:
        a, b = int(s.start_bar * plan.bar * SR), int((s.start_bar + s.bars) * plan.bar * SR)
        if s.kind in ("intro", "break") and s.energy <= 1:
            _filtered_segment(out, a, b, 1400 if s.energy == 1 else 900, fade)
        elif s.kind == "build":
            steps = 6
            for k in range(steps):
                ca = a + (b - a) * k // steps
                cb = a + (b - a) * (k + 1) // steps
                _filtered_segment(out, ca, cb, 1400 * (2 ** (k * 0.75)), fade // 2)
    return out


def render(plan: MusicPlan) -> tuple[np.ndarray, Composition]:
    st = STYLES[plan.style]
    comp = compose(plan)
    n = int((plan.duration + 0.05) * SR)
    stems = {k: np.zeros(n) for k in ("chords", "pads", "bass", "lead")}
    for ev in comp.events:
        x = _note(ev.inst, round(ev.midi, 2), round(ev.dur, 3), round(ev.bright, 2), plan.seed % 7)
        _place(stems[ev.stem], x, ev.time, ev.vel)
    drums = np.zeros((n, 2))
    tune = hz(comp.root - 12) if comp.root else 0.0
    while tune > 80:
        tune /= 2
    while tune and tune < 50:
        tune *= 2
    for k, (tt, kind, v) in enumerate(comp.drums):
        x = _drum(kind, plan.seed % 3, round(tune, 2) if kind in ("taiko", "tom") else 0.0)
        p = {"hat": 0.25, "ohat": -0.2, "shaker": 0.35, "rim": -0.25, "tom": 0.3 * (1 if k % 2 else -1), "crash": -0.15}.get(kind, 0.0)
        _place(drums, pan(x, p), tt, v)

    # sidechain ("pompowanie") od stopy
    if st.pump > 0 and comp.kicks:
        g = np.ones(n)
        t = np.arange(n) / SR
        rel = 0.16 if plan.bpm > 115 else 0.22
        for kt in comp.kicks:
            i0 = int(kt * SR)
            i1 = min(n, i0 + int(rel * 2.5 * SR))
            if i0 < n:
                seg = t[i0:i1] - kt
                g[i0:i1] = np.minimum(g[i0:i1], 1 - st.pump * np.exp(-seg / rel))
        for k in ("chords", "pads", "bass", "lead"):
            stems[k] *= g if k != "bass" else (1 - (1 - g) * 0.6)

    # stereo: akordy szerokie (przesunięcie Haasa), pady i melodia z pogłosem
    chords = to_stereo(stems["chords"])
    chords[:, 1] = np.roll(chords[:, 1], int(0.011 * SR))
    pads = to_stereo(stems["pads"])
    pads[:, 0] = np.roll(pads[:, 0], int(0.017 * SR))
    lead = to_stereo(stems["lead"])
    bass = spectral_filter(to_stereo(stems["bass"]), hi=900 if st.bass != "808" else 2500, order=2)
    music = chords + pads * 0.9 + lead * 0.85
    music = spectral_filter(music, lo=110, order=1)  # porządek w dole - miejsce na bas i stopę
    music = _section_filters(music, plan)
    music = reverb(music, wet=0.25 + 0.45 * st.space, seconds=1.4 + 1.8 * st.space, seed=plan.seed)
    # delay ósemkowy na melodii (głębia)
    if np.abs(stems["lead"]).max() > 0:
        d = int(plan.beat * 0.75 * SR)
        echo = np.zeros_like(lead)
        echo[d:] += lead[:-d] * 0.32
        echo[2 * d:] += lead[: -2 * d] * 0.14
        echo[:, 0] = np.roll(echo[:, 0], int(0.02 * SR))
        music += spectral_filter(echo, lo=400, hi=5000)
    drums = reverb(drums, wet=0.12 + 0.2 * st.space, seconds=0.9, seed=plan.seed + 5)
    mix = music * 0.8 + bass[: n] * 0.9 + drums[: n] * 0.95

    # cisza przed dropem: cały zespół milknie na ostatni beat (zostaje tylko narastający riser)
    if plan.stop_before_drop:
        g = np.ones(n)
        for dt in plan.drop_times():
            a, b = int((dt - plan.beat) * SR), int(dt * SR)
            if a <= 0 or b >= n:
                continue
            f_ = int(0.03 * SR)
            g[a:b] = 0.06
            g[a - f_:a] = np.minimum(g[a - f_:a], np.linspace(1, 0.06, f_))
        mix *= g[:, None]

    # efekty (riser przed dropem, uderzenia)
    for k, (tt, kind, v) in enumerate(comp.fx):
        x, peak = sfx(kind, seed=plan.seed + k)
        _place(mix, x, tt - peak, v)

    # lo-fi: trzaski winylu i przyciemnienie
    if plan.style == "chill":
        rr = np.random.default_rng(plan.seed)
        crackle = np.zeros(n)
        idx = rr.integers(0, n, size=int(plan.duration * 18))
        crackle[idx] = rr.uniform(-0.25, 0.25, idx.size)
        crackle = spectral_filter(crackle, lo=1500, hi=9000)
        mix = spectral_filter(mix, hi=9000, order=1) + to_stereo(crackle) * 0.5 + to_stereo(spectral_filter(rr.standard_normal(n), lo=2000, hi=6000)) * 0.004

    # wejście i zakończenie
    fade_in = int(0.012 * SR)
    mix[:fade_in] *= np.linspace(0, 1, fade_in)[:, None]
    end_fade = 0.35 if plan.end_hit is not None else 1.6
    k = int(min(end_fade, plan.duration * 0.3) * SR)
    mix[n - k:] *= np.linspace(1, 0, k)[:, None] ** 1.5
    mix = soft_clip(normalize(mix, 0.95) * 1.25, 1.25)
    return normalize(mix, 0.93), comp


def write(plan: MusicPlan, dest: Path) -> tuple[Path, Composition]:
    """Renderuje utwór i zapisuje go z normalizacją głośności do -14 LUFS (standard platform)."""
    audio, comp = render(plan)
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = dest.with_suffix(".raw.wav")
    write_wav(raw, audio)
    try:
        if dest.suffix.lower() == ".wav":
            ffmpeg.run(["-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.2:LRA=11", "-ar", "44100", str(dest)])
        else:
            ffmpeg.run(["-i", str(raw), "-af", "loudnorm=I=-14:TP=-1.2:LRA=11", "-ar", "44100", "-c:a", "aac", "-b:a", "192k", str(dest)])
    finally:
        raw.unlink(missing_ok=True)
    return dest, comp


def describe(plan: MusicPlan, comp: Composition) -> str:
    st = STYLES[plan.style]
    return f"Muzyka ReelForge · {st.label} · {plan.bpm:.0f} BPM · {comp.key_name} · utwór oryginalny, bez licencji"
