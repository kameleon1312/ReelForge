"""Kompozytor muzyki pod montaż - oryginalne utwory pisane i miksowane na miejscu.

Zamiast dopasowywać montaż do przypadkowego utworu, odwracamy proces: reżyser planuje cięcia
na siatce rytmicznej, a kompozytor pisze muzykę dokładnie pod ten plan:
- sekcje (intro, budowanie, kulminacja, wyciszenie) zgrane z dramaturgią filmu,
- "drop" (wejście pełnego bitu) dokładnie na kulminacyjnym ujęciu,
- przed dropem: narastanie, werbel przyspieszający, otwierający się filtr i beat ciszy,
- temat muzyczny (hook) wraca z wariacją, warstwy dochodzą w trakcie, są przejścia perkusyjne,
- zakończenie "na guzik": akord-uderzenie na planszy CTA i wybrzmienie do końca filmu.

Instrumenty: próbki z SoundFontu (`sampler`) i syntezatory (`instruments`); brzmienie całości: `mixing`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import ffmpeg
from . import instruments as ins
from . import mixing as mx
from .arrangements import ARPS, BASS, CELLS, CHORDS, STYLES, Part, Style
from .sound import SR, sfx, write_wav

__all__ = ["STYLES", "SR", "Composition", "MusicPlan", "Section", "compose", "describe", "render", "simple_plan", "write"]

SCALES = {"major": (0, 2, 4, 5, 7, 9, 11), "minor": (0, 2, 3, 5, 7, 8, 10), "dorian": (0, 2, 3, 5, 7, 9, 10),
          "phrygian": (0, 1, 3, 5, 7, 8, 10), "mixo": (0, 2, 4, 5, 7, 9, 10)}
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


# --------------------------------------------------------------------------- kompozycja


@dataclass
class Event:
    time: float
    dur: float
    part: int
    midi: float
    vel: float
    bright: float = 0.6


@dataclass
class Composition:
    key_name: str
    root: int
    events: list[Event] = field(default_factory=list)
    drums: list[tuple[float, str, float]] = field(default_factory=list)  # (czas, głos, siła)
    kicks: list[float] = field(default_factory=list)
    chords: list[str] = field(default_factory=list)


PENTA = {"major": (0, 1, 2, 4, 5), "mixo": (0, 1, 2, 4, 5), "minor": (0, 2, 3, 4, 6), "dorian": (0, 2, 3, 4, 6), "phrygian": (0, 1, 2, 4, 6)}

Theme = list[list[tuple[int, int, int]]]  # takt -> (krok, długość, stopień skali)


def write_theme(r: np.random.Generator, degrees: list[int], mode: str, feel: str, bars: int = 8) -> Theme:
    """Temat w formie A A' B A'' - powtarzalny motyw, który zostaje w głowie, dopasowany do akordów.

    Mocne części taktu trafiają w składniki akordu, reszta porusza się krokami skali pentatonicznej.
    """
    cells = CELLS[feel]
    a, b = (int(x) for x in r.choice(len(cells), 2, replace=False)) if len(cells) > 1 else (0, 0)
    order = [a, b, a, a, b, b, a, a]
    penta = PENTA[mode]
    moves = {}  # ten sam kontur przy każdym powrocie motywu
    for c in {a, b}:
        m = []
        direction = 1 if r.random() < 0.6 else -1
        for k in range(len(cells[c])):
            if r.random() < 0.3:
                direction = -direction
            m.append(int(direction * r.choice([1, 1, 2, 0], p=[0.5, 0.2, 0.18, 0.12])))
        m[0] = int(r.integers(0, 3))
        moves[c] = m
    center = 2 + int(r.integers(0, 2))

    def to_scale(p: int) -> int:
        return penta[p % 5] + 7 * (p // 5)

    out: Theme = []
    for i in range(bars):
        deg = degrees[i % len(degrees)]
        tones = {(deg + k) % 7 for k in (0, 2, 4)}
        cell = cells[order[i % 8]]
        pos = center + moves[order[i % 8]][0] + (1 if i % 8 in (4, 5) else 0)
        line = []
        last_bar = i % 4 == 3
        seq = cell[:max(1, len(cell) - 2)] if last_bar and len(cell) > 2 else cell  # kadencja: oddech na końcu frazy
        for k, (st, ln) in enumerate(seq):
            if k:
                pos += moves[order[i % 8]][k]
            if pos > center + 5:
                pos -= 3
            if pos < center - 4:
                pos += 3
            s = to_scale(pos)
            if st % 8 == 0 or ln >= 4 or (last_bar and k == len(seq) - 1):  # nuta oparcia w akordzie
                for d in (0, -1, 1, -2, 2):
                    if (to_scale(pos + d)) % 7 in tones:
                        s = to_scale(pos + d)
                        break
                else:
                    s = min((x for x in range(s - 3, s + 4) if x % 7 in tones), key=lambda x: abs(x - s))
            if last_bar and k == len(seq) - 1:
                ln = 16 - st
            line.append((st, ln, s))
        out.append(line)
    return out


def arrange(chord: list[int], prev: list[int] | None, voicing: str, root_pc: int) -> list[int]:
    """Układ głosów akordu dla danej partii."""
    close = voice(chord, prev, 62)
    if voicing == "low":
        return [n - 12 for n in close[:3]]
    if voicing == "high":
        return [n + 12 for n in close[:3]]
    if voicing == "open":  # drop-2: drugi głos od góry oktawę niżej - szeroko i czysto
        v = sorted(close)
        return sorted([*v[:-2], v[-2] - 12, v[-1]]) if len(v) >= 3 else v
    base = 40 + (root_pc - 40) % 12
    if voicing == "power":
        return [base, base + 7, base + 12]
    if voicing == "guitar":
        pcs = {n % 12 for n in chord[:4]}
        notes, n = [base], base + 5
        while len(notes) < 6 and n < base + 34:
            if n % 12 in pcs and n - notes[-1] >= 3:
                notes.append(n)
            n += 1
        return notes
    return close


FILLS = {
    "toms": (("snare", "....6.66"), ("tom", "7.7....."), ("tom2", "...7.7.."), ("tom3", "......77")),
    "snare": (("snare", "5.5.5566"), ("snare2", "...4.4.6")),
    "hats": (("hat", "77777777"), ("snare", "......66")),
    "taiko": (("floor", "7..7..77"), ("tom2", ".5.5.5.6"), ("tom3", "..6..6.7")),
}


def compose(plan: MusicPlan) -> Composition:
    st: Style = STYLES[plan.style]
    r = np.random.default_rng(plan.seed)
    root = plan.root or int(r.choice(st.roots))
    prog = st.progressions[int(r.integers(len(st.progressions)))]
    beat, bar = plan.beat, plan.bar
    step = beat / 4
    comp = Composition(key_name=f"{NOTE_NAMES[root % 12]} {'dur' if st.mode in ('major', 'mixo') else 'moll'}", root=root)
    themes = {"theme": write_theme(r, list(prog), st.mode, st.feel)}
    for p in st.parts:
        if p.role == "counter" and p.pat not in themes:
            themes[p.pat] = write_theme(r, list(prog), st.mode, p.pat)
    end_hit = plan.end_hit
    total_bars = max(s.start_bar + s.bars for s in plan.sections)
    drops = {s.start_bar for s in plan.sections if s.kind == "drop"}
    section_of = {b: s for s in plan.sections for b in range(s.start_bar, s.start_bar + s.bars)}
    hr = np.random.default_rng(plan.seed + 99)

    def at(b: int, stp: float, loose: float = 1.0) -> float:
        t = b * bar + stp * step
        if st.swing and int(stp) % 2 == 1:
            t += step * st.swing * 0.66
        if st.swing8 and int(stp) % 4 == 2:
            t += step * st.swing8 * 1.33
        j = float(hr.normal(0, st.human / 1000)) * loose if st.human and stp % 4 else 0.0
        return max(0.0, t + max(-0.02, min(0.02, j)))

    def active(t: float) -> bool:
        return (end_hit is None or t < end_hit - 0.03) and t < plan.duration - 0.02

    prev: dict[int, list[int]] = {}
    for b in range(total_bars):
        sec = section_of.get(b)
        if sec is None:
            continue
        e = sec.energy
        build = sec.kind == "build"
        local = b - sec.start_bar
        deg, nxt = prog[b % len(prog)], prog[(b + 1) % len(prog)]
        chord = chord_notes(root, st.mode, deg, st.color >= 1, ninths=st.color >= 2)
        bass_root = 36 + (chord[0] - 36) % 12
        comp.chords.append(NOTE_NAMES[chord[0] % 12])
        gap = (b + 1) in drops and plan.stop_before_drop  # ostatni beat przed dropem = cisza
        stop = 12 if gap else 16
        lift = 0.08 * min(1.0, local / max(1, sec.bars)) if build or sec.kind == "intro" else 0.0

        for pi, p in enumerate(st.parts):
            lo, hi = p.e
            if not lo <= e <= hi or (p.late and local < (4 if sec.bars >= 8 else 2) and sec.bars > 2):
                continue
            if build and p.role in ("lead", "counter"):
                continue
            bright = min(1.0, p.bright + lift + (0.08 if e == 3 else 0))

            def add(stp: float, ln: float, midi: float, vel: float, off: float = 0.0, pi: int = pi, b: int = b, bright: float = bright, stop: int = stop) -> None:
                t = at(b, stp) + off
                if stp < stop and active(t):
                    d = min(ln, stop - stp) * step if stop < 16 else ln * step
                    if end_hit is not None:
                        d = min(d, max(0.08, end_hit - t))
                    comp.events.append(Event(t, d, pi, midi, max(0.05, min(1.0, vel * (1 + float(hr.normal(0, 0.05))))), bright))

            if p.role in ("chords", "pad"):
                v = arrange(chord, prev.get(pi), p.voicing, chord[0] % 12)
                prev[pi] = v if p.voicing == "close" else prev.get(pi, v)
                guitar = p.voicing == "guitar"
                for q, (s0, ln, vel) in enumerate(CHORDS[p.pat]):
                    notes = v if not guitar else (v if s0 == 0 else v[2:])
                    for k, m in enumerate(notes if not guitar or q % 2 == 0 else notes[::-1]):
                        add(s0, ln * (0.96 if p.role == "pad" else 0.88), m + 12 * p.octave, vel * (0.92 ** k if not guitar else 0.9), k * (0.011 if guitar else 0.0))
            elif p.role == "arp":
                v = arrange(chord, prev.get(pi), "close", chord[0] % 12)[:3]
                prev[pi] = v
                ln, order = ARPS[p.pat]
                for q in range(16 // ln):
                    i = order[q % len(order)]
                    acc = 1.0 if q * ln % 4 == 0 else 0.74 if q * ln % 2 == 0 else 0.62
                    add(q * ln, ln * (1.9 if ln >= 2 else 1.1), v[i % 10] + (12 if i >= 10 else 0) + 12 * p.octave, 0.82 * acc)
            elif p.role == "bass":
                sc_next = 36 + (_scale_note(root, st.mode, nxt) - 36) % 12
                for s0, ln, what, vel in BASS[p.pat]:
                    third = _scale_note(root, st.mode, deg + 2)
                    m = {0: bass_root, 1: bass_root + 12, 2: bass_root + 7, 3: 36 + (third - 36) % 12, 9: sc_next + (-1 if sc_next > bass_root else 2 if sc_next < bass_root else 7)}[what]
                    if what == 3 and m < bass_root:
                        m += 12
                    add(s0, ln * 0.94, m + 12 * p.octave, vel)
            else:
                th = themes["theme" if p.role == "lead" else p.pat]
                bars_th = th[(b - (sec.start_bar if sec.kind == "drop" else 0)) % len(th)]
                for s0, ln, deg_n in bars_th:
                    m = _scale_note(60 + (root % 12) - (12 if root % 12 > 7 else 0), st.mode, deg_n) + 12 * p.octave
                    add(s0, ln * 0.95, m, 0.92 if s0 % 8 == 0 else 0.78)

        # ---- perkusja
        level = min(3, e)
        grid = st.grids.get(level, {}) if not (build and level >= 2) else st.grids.get(1, {})
        fill = (st.fills in FILLS and e >= 2 and sec.bars >= 4 and (local + 1 == sec.bars or (local + 1) % 8 == 0) and not build and (b + 1) * bar < plan.duration - 0.5)
        for name, line in grid.items():
            half = line[(b % 2) * 16:(b % 2) * 16 + 16] if len(line) == 32 else line
            for s0, ch in enumerate(half):
                if ch == "." or s0 >= stop or (fill and s0 >= 8 and name in ("snare", "clap", "hat", "ohat")):
                    continue
                if name in ("crash", "ride") and line.count(".") == 15 and local % 4:
                    continue  # talerz akcentuje tylko początek czterotaktu
                t = at(b, s0, 0.6)
                if active(t):
                    comp.drums.append((t, name, int(ch) / 9 * (1 + float(hr.normal(0, 0.04)))))
                    if name == "kick":
                        comp.kicks.append(t)
        if fill:
            for name, line in FILLS[st.fills]:
                for s0, ch in enumerate(line):
                    t = at(b, 8 + s0, 0.6)
                    if ch != "." and active(t):
                        comp.drums.append((t, name, int(ch) / 9))
        if local == 0 and sec.kind == "drop" and active(b * bar) and any(st.grids[3]):
            comp.drums.append((b * bar, "crash", 0.85))
        if build and st.grids[3] and plan.sfx_drop:  # werbel przyspiesza do dropu
            for s0 in range(0, stop):
                every = 4 if s0 < 4 else 2 if s0 < 8 else 1
                if s0 % every == 0:
                    comp.drums.append((b * bar + s0 * step, "snare" if st.fills != "taiko" else "tom3", 0.22 + 0.5 * s0 / 16))

    if end_hit is not None:  # akord finałowy: pełny skład, toniką
        chord = chord_notes(root, st.mode, 0 if st.mode != "major" or prog[0] != 5 else 0, st.color >= 1, ninths=st.color >= 2)
        ring = max(1.2, min(plan.duration - end_hit, 4.0))
        for pi, p in enumerate(st.parts):
            if p.role in ("chords", "pad", "arp") and not p.late:
                for k, m in enumerate(arrange(chord, prev.get(pi), p.voicing, chord[0] % 12)[:5]):
                    comp.events.append(Event(end_hit + k * 0.008, ring, pi, m + 12 * p.octave, 0.82, p.bright))
            elif p.role == "bass":
                comp.events.append(Event(end_hit, ring * 0.7, pi, 36 + (chord[0] - 36) % 12 + 12 * p.octave, 0.95, p.bright))
        if any(st.grids[3].values()):
            comp.drums += [(end_hit, "crash", 0.9), (end_hit, "kick" if "kick" in st.grids[3] else "floor", 1.0)]
            comp.kicks.append(end_hit)
    return comp


# --------------------------------------------------------------------------- miks


def _place(buf: np.ndarray, x: np.ndarray, t: float, gain: float) -> None:
    i = int(t * SR)
    if i >= len(buf):
        return
    m = min(len(x), len(buf) - i)
    buf[i:i + m] += x[:m] * gain


DRUM_PAN = {"hat": 0.22, "phat": 0.22, "ohat": -0.18, "shaker": 0.4, "rim": -0.28, "tom": 0.35, "tom2": 0.0, "tom3": -0.3, "floor": -0.1, "ride": 0.35, "crash": -0.2,
            "tamb": -0.4, "conga": -0.35, "conga2": -0.2, "perc": 0.35, "timbale": 0.3, "cowbell": 0.3}
DRUM_VOL = {"kick": 0.0, "snare": -3.0, "clap": -4.5, "hat": -13.0, "phat": -12.0, "ohat": -13.0, "shaker": -15.0, "ride": -13.0, "crash": -10.0, "rim": -9.0, "tamb": -14.0, "perc": -14.0,
            "conga": -9.0, "conga2": -9.0, "timbale": -11.0, "snap": -7.0, "floor": -2.0, "tom": -5.0, "tom2": -5.0, "tom3": -4.0, "snare2": -6.0}


def _pan2(x: np.ndarray, p: float) -> np.ndarray:
    if abs(p) < 0.02:
        return x
    a = (max(-1.0, min(1.0, p)) + 1) * math.pi / 4
    mono = x.mean(1)
    keep = 1 - abs(p)
    return np.stack([x[:, 0] * keep + mono * abs(p) * math.cos(a) * 1.414, x[:, 1] * keep + mono * abs(p) * math.sin(a) * 1.414], 1).astype(np.float32)


def render(plan: MusicPlan) -> tuple[np.ndarray, Composition]:
    """Zwraca gotowy, zmasterowany utwór stereo i jego zapis."""
    st = STYLES[plan.style]
    comp = compose(plan)
    n = int(round(plan.duration * SR))
    music = np.zeros((n, 2), np.float32)
    bass = np.zeros((n, 2), np.float32)
    send_rev = np.zeros((n, 2), np.float32)
    send_dly = np.zeros((n, 2), np.float32)
    duck = mx.duck_curve(n, comp.kicks, st.pump, st.pump_rel) if st.pump > 0 and comp.kicks else None

    by_part: dict[int, list[Event]] = {}
    for ev in comp.events:
        by_part.setdefault(ev.part, []).append(ev)
    for pi, evs in by_part.items():
        p: Part = st.parts[pi]
        buf = np.zeros((n, 2), np.float32)
        lead = p.role in ("lead", "counter")
        for ev in evs:
            _place(buf, ins.play(p.inst, ev.midi, ev.dur * (1.04 if lead else 1.0), ev.vel, ev.bright, plan.seed % 5), ev.time, 1.0)
        if p.sat:
            buf = mx.saturate(buf * 1.6, 0.7 + p.sat) / 1.6
        hp = p.hp or {"bass": 0.0, "pad": 130.0, "chords": 110.0, "arp": 120.0}.get(p.role, 160.0)
        if hp:
            buf = mx.hipass(buf, hp)
        if p.lp:
            buf = mx.lopass(buf, p.lp)
        if lead:  # partia prowadząca: równa dynamika i obecność w średnicy
            buf = mx.eq(mx.compress(buf, -22, 2.5, 0.01, 0.12, 2.0), ("peak", 2600, 1.8, 0.9))
        elif p.role == "bass":
            buf = mx.compress(buf, -18, 3.0, 0.012, 0.1, 1.5)
        if p.width != 1.0:
            buf = mx.widen(buf, p.width)
        buf = _pan2(buf, p.pan) * mx.db(p.vol)
        if duck is not None and p.duck:
            buf = buf * (1 - (1 - duck) * p.duck)[:, None]
        (bass if p.role == "bass" else music)[:] += buf
        if p.rev:
            send_rev += buf * p.rev
        if p.dly:
            send_dly += buf * p.dly

    drums = np.zeros((n, 2), np.float32)
    drev = np.zeros((n, 2), np.float32)
    for k, (t, name, vel) in enumerate(comp.drums):
        kit = st.layer.get(name, st.kit)
        x = ins.drum(kit, name, seed=k % 2 if name in ("hat", "shaker") else 0)
        g = mx.db(DRUM_VOL.get(name, -8.0)) * vel ** 1.5
        x = _pan2(x, DRUM_PAN.get(name, 0.0))
        _place(drums, x, t, g)
        if name not in ("kick", "hat", "shaker"):
            _place(drev, x, t, g * (st.drum_rev * (1.0 if name != "crash" else 0.4)))

    # narastania i uderzenia na wejściach
    fx = np.zeros((n, 2), np.float32)
    bar = plan.bar
    for s in plan.sections:
        t0 = s.start_bar * bar
        if s.kind != "drop" or t0 <= 0.2 or not plan.sfx_drop or not st.grids[3]:
            continue
        gap = plan.beat if plan.stop_before_drop else 0.0
        ln = min(t0 - gap, bar * 1.5)
        if ln > 0.8:
            rise, _ = sfx("riser", seed=plan.seed, length=ln)
            _place(fx, _st(rise), t0 - gap - ln, 0.3)
        hit, pk = sfx("impact", seed=plan.seed)
        _place(fx, _st(hit), max(0.0, t0 - pk), 0.42)
        a = max(0.0, t0 - gap - bar)
        for bus in (music, bass):  # filtr zamyka dół w narastaniu i puszcza wszystko na dropie
            mx.sweep_filter(bus, a, t0 - gap, 60, 420 if bus is music else 160, "high")
    first = plan.sections[0]
    if first.kind == "intro" and first.bars >= 2:
        mx.sweep_filter(music, 0, first.bars * bar, 900, 12000, "low")

    send_rev += drev
    wet = mx.reverb(send_rev, st.room, 6500)
    music += wet * 0.5
    if send_dly.any():
        echo = mx.delay(send_dly, plan.beat * 0.75, 0.42)
        music += echo + mx.reverb(echo, st.room, 5000) * 0.1
    if st.vinyl:
        music += _vinyl(n, plan.seed) * st.vinyl

    # szyny: bębny sklejone kompresją równoległą, bas ustępuje stopie
    if comp.drums:
        drums = mx.eq(drums, ("low", 70, 1.2, 0.7), ("high", 8500, 1.5, 0.7))
        drums = drums + mx.compress(drums, -26, 6, 0.002, 0.09, 8.0) * 0.28
        drums = mx.saturate(drums * 0.9, 1.0, 0.5) * mx.db(st.drum_vol)
    if comp.kicks and not st.pump:
        bass = bass * mx.duck_curve(n, comp.kicks, 0.38, 0.06)[:, None]
    # proporcje szyn ustalane na słuch miernika w najgłośniejszej części - niezależnie od instrumentów danego stylu
    top = max(plan.sections, key=lambda q: (q.energy, q.bars))
    a, z = int(top.start_bar * bar * SR), min(n, int((top.start_bar + top.bars) * bar * SR))
    if z - a < SR:
        a, z = 0, n

    def level(x: np.ndarray, target: float) -> np.ndarray:
        now = mx.lufs(x[a:z])
        return x if now < -55 else x * mx.db(max(-14.0, min(14.0, target - now)))

    beatless = not st.grids[3]
    music = level(mx.widen(mx.compress(music, -20, 1.6, 0.02, 0.18, 1.0), 1.5), -17.0)
    bass = level(bass, -23.5 if beatless else -21.0)
    drums = level(drums, -18.0 + st.drum_vol)
    mix = music + bass + drums + fx
    out = mx.master(mix, -12.5, st.tilt)
    a, z = int(0.003 * SR), min(n, int(0.35 * SR))
    out[:a] *= np.linspace(0, 1, a, dtype=np.float32)[:, None]
    out[-z:] *= (np.linspace(1, 0, z, dtype=np.float32) ** 1.5)[:, None]
    return out, comp


def _st(x: np.ndarray) -> np.ndarray:
    return x if x.ndim == 2 else np.stack([x, x], 1)


def _vinyl(n: int, seed: int) -> np.ndarray:
    """Trzaski i szum płyty."""
    r = np.random.default_rng(seed + 5)
    out = r.normal(0, 0.0016, (n, 2)).astype(np.float32)
    for _ in range(int(n / SR * 7)):
        i = int(r.integers(0, max(1, n - 60)))
        out[i:i + 40] += (r.uniform(-1, 1, 2) * r.uniform(0.004, 0.03) * np.exp(-np.arange(40) / r.uniform(3, 12))[:, None]).astype(np.float32)
    return mx.lopass(mx.hipass(out, 300), 7000)


def write(plan: MusicPlan, dest: Path) -> tuple[Path, Composition]:
    """Renderuje utwór i zapisuje go (głośność i szczyty ustala mastering)."""
    audio, comp = render(plan)
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = dest.with_suffix(".raw.wav")
    write_wav(raw, audio)
    try:
        if dest.suffix.lower() == ".wav":
            ffmpeg.run(["-i", str(raw), "-ar", "44100", str(dest)])
        else:
            ffmpeg.run(["-i", str(raw), "-ar", "44100", "-c:a", "aac", "-b:a", "256k", str(dest)])
    finally:
        raw.unlink(missing_ok=True)
    return dest, comp


def describe(plan: MusicPlan, comp: Composition) -> str:
    st = STYLES[plan.style]
    return f"Muzyka ReelForge · {st.label} · {plan.bpm:.0f} BPM · {comp.key_name} · utwór oryginalny"
