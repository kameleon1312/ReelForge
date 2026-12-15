"""Sampler SoundFont 2 (numpy): nagrane instrumenty - fortepian, gitary, smyczki, dęte, perkusje.

Czyta plik .sf2 bezpośrednio: warstwy wg wysokości i siły uderzenia, pętle, obwiednie, filtr, strojenie, panorama.
Dźwięk każdej nuty liczymy raz i trzymamy w pamięci podręcznej.
"""

from __future__ import annotations

import math
import struct
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy import signal

SR = 44100
FILE = "GeneralUser-GS.sf2"

PIANO, EPIANO, EPIANO2, GLOCK, MUSICBOX, VIBES, MARIMBA, XYLO = 0, 4, 5, 9, 10, 11, 12, 13
NYLON, STEEL, JAZZGTR, CLEAN, MUTED, OVERDRIVE, DISTORTION = 24, 25, 26, 27, 28, 29, 30
UPRIGHT, FINGER, PICKBASS, FRETLESS, SLAP, SYNBASS, SYNBASS2 = 32, 33, 34, 35, 36, 38, 39
VIOLIN, VIOLA, CELLO, CONTRABASS, TREMOLO, PIZZ, HARP, TIMPANI = 40, 41, 42, 43, 44, 45, 46, 47
STRINGS, STRINGS2, CHOIR, VOICE_OOH, ORCHHIT = 48, 49, 52, 53, 55
TRUMPET, TROMBONE, TUBA, MUTETRUMPET, HORN, BRASS, SYNBRASS = 56, 57, 58, 59, 60, 61, 62
SOPSAX, ALTOSAX, TENORSAX, CLARINET, FLUTE, PANFLUTE, WHISTLE = 64, 65, 66, 71, 73, 75, 78
ACCORDION, ORGAN, ROCKORGAN, STEELDRUM, TAIKO, KALIMBA = 21, 16, 18, 114, 116, 108


def find_file() -> Path | None:
    """Plik brzmień: katalog aplikacji, potem repozytorium (packaging/vendor)."""
    dirs: list[Path] = []
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve().parent
        dirs += [Path(getattr(sys, "_MEIPASS", exe)) / "soundfont", exe / "soundfont"]
    dirs.append(Path(__file__).resolve().parents[3] / "packaging" / "vendor" / "soundfont")
    return next((d / FILE for d in dirs if (d / FILE).is_file()), None)


def available() -> bool:
    return find_file() is not None


# domyślne wartości generatorów (specyfikacja SF2 2.04)
_DEF = {5: 0, 6: 0, 7: 0, 8: 13500, 9: 0, 11: 0, 17: 0, 21: -12000, 22: 0, 23: -12000, 24: 0, 25: -12000, 26: -12000, 27: -12000, 28: -12000, 29: 0, 30: -12000,
        33: -12000, 34: -12000, 35: -12000, 36: -12000, 37: 0, 38: -12000, 48: 0, 51: 0, 52: 0, 54: 0, 56: 100, 58: -1}
_ADDR = {0, 1, 2, 3, 4, 12, 45, 50}


@dataclass
class Zone:
    key: tuple[int, int]
    vel: tuple[int, int]
    gens: dict[int, int]


@dataclass
class Sample:
    start: int
    end: int
    loop0: int
    loop1: int
    rate: int
    key: int
    cents: int


def _tc(v: float) -> float:
    return 2 ** (v / 1200)


class SoundFont:
    def __init__(self, path: Path):
        data = np.memmap(path, np.uint8, "r")
        pd: dict[str, bytes] = {}
        pos = 12
        self.pcm = np.zeros(0, np.int16)
        while pos + 8 <= len(data):
            cid = bytes(data[pos:pos + 4])
            size = struct.unpack("<I", bytes(data[pos + 4:pos + 8]))[0]
            if cid == b"LIST":
                kind = bytes(data[pos + 8:pos + 12])
                q, stop = pos + 12, pos + 8 + size
                while q + 8 <= stop and kind != b"INFO":
                    sub = bytes(data[q:q + 4]).decode("ascii", "replace")
                    n = struct.unpack("<I", bytes(data[q + 4:q + 8]))[0]
                    if sub == "smpl":
                        self.pcm = np.frombuffer(data, np.int16, n // 2, q + 8)
                    elif kind == b"pdta":
                        pd[sub] = bytes(data[q + 8:q + 8 + n])
                    q += 8 + n + (n & 1)
            pos += 8 + size + (size & 1)
        self.samples = []
        for i in range(len(pd["shdr"]) // 46 - 1):
            _n, a, b, la, lb, rate, key, corr, _l, _t = struct.unpack_from("<20s5IBbHH", pd["shdr"], i * 46)
            self.samples.append(Sample(a, b, la, lb, rate, key if key <= 127 else 60, corr))
        inst = [struct.unpack_from("<20sH", pd["inst"], i * 22)[1] for i in range(len(pd["inst"]) // 22)]
        self.inst = [self._zones(pd["ibag"], pd["igen"], inst[i], inst[i + 1], 53) for i in range(len(inst) - 1)]
        self.presets: dict[tuple[int, int], list[Zone]] = {}
        ph = [struct.unpack_from("<20sHHHIII", pd["phdr"], i * 38) for i in range(len(pd["phdr"]) // 38)]
        self.names = {(p[2], p[1]): p[0].split(b"\0")[0].decode("latin1") for p in ph[:-1]}
        for a, b in zip(ph, ph[1:]):
            self.presets[(a[2], a[1])] = self._zones(pd["pbag"], pd["pgen"], a[3], b[3], 41)

    @staticmethod
    def _zones(bag: bytes, gen: bytes, b0: int, b1: int, terminal: int) -> list[Zone]:
        out: list[Zone] = []
        base: dict[int, int] = {}
        brange: dict[int, tuple[int, int]] = {}
        for i in range(b0, b1):
            g0, g1 = struct.unpack_from("<H", bag, i * 4)[0], struct.unpack_from("<H", bag, i * 4 + 4)[0]
            gens, rng = dict(base), dict(brange)
            for g in range(g0, g1):
                op, amt = struct.unpack_from("<Hh", gen, g * 4)
                if op in (43, 44):
                    rng[op] = (amt & 0xFF, (amt >> 8) & 0xFF)
                else:
                    gens[op] = amt & 0xFFFF if op in (41, 53) else amt
            if terminal in gens:
                out.append(Zone(rng.get(43, (0, 127)), rng.get(44, (0, 127)), gens))
            elif i == b0:
                base, brange = gens, rng
        return out

    def layers(self, bank: int, program: int, key: int, vel: int) -> list[dict[int, int]]:
        zones = self.presets.get((bank, program)) or self.presets.get((bank, 0)) or self.presets[(0, 0)]
        out = []
        for pz in zones:
            if not (pz.key[0] <= key <= pz.key[1] and pz.vel[0] <= vel <= pz.vel[1]):
                continue
            for iz in self.inst[pz.gens[41]]:
                if iz.key[0] <= key <= iz.key[1] and iz.vel[0] <= vel <= iz.vel[1]:
                    g = {**_DEF, **iz.gens}
                    for op, v in pz.gens.items():
                        if op != 41 and op not in _ADDR and op in g:
                            g[op] = g[op] + v
                    out.append(g)
        return out


@lru_cache(maxsize=1)
def font() -> SoundFont:
    p = find_file()
    if p is None:
        raise FileNotFoundError("Brak pliku brzmień instrumentów (GeneralUser-GS.sf2)")
    return SoundFont(p)


def _read(pcm: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """Interpolacja sześcienna (Catmull-Rom) - czysta góra pasma bez metalicznych zniekształceń."""
    i = np.floor(pos).astype(np.int64)
    f = (pos - i).astype(np.float32)
    n = len(pcm) - 1
    y0, y1, y2, y3 = (pcm[np.clip(i + d, 0, n)].astype(np.float32) for d in (-1, 0, 1, 2))
    return y1 + 0.5 * f * (y2 - y0 + f * (2 * y0 - 5 * y1 + 4 * y2 - y3 + f * (3 * (y1 - y2) + y3 - y0)))


def _envelope(n: int, gate: float, delay: float, attack: float, hold: float, decay: float, sustain_db: float, release: float) -> np.ndarray:
    """Obwiednia głośności DAHDSR (zanikanie liniowe w dB, jak w prawdziwych syntezatorach SF2)."""
    t = np.arange(n, dtype=np.float32) / SR

    def level(x: np.ndarray) -> np.ndarray:
        a = np.clip((x - delay) / max(attack, 1e-4), 0, 1)
        db = -np.clip((x - delay - attack - hold) / max(decay, 1e-3) * 96, 0, sustain_db)
        return a * 10 ** (db / 20)

    out = level(np.minimum(t, gate))
    rel = t > gate
    out[rel] *= 10 ** (-(t[rel] - gate) / max(release, 0.004) * 96 / 20)
    return out


@lru_cache(maxsize=3000)
def note(bank: int, program: int, key: int, vel: int, dur: float, bend: float = 0.0, release_scale: float = 1.0) -> np.ndarray:
    """Jedna nuta stereo (N, 2) float32. vel 1-127, dur = czas trzymania klawisza (s)."""
    sf = font()
    parts: list[np.ndarray] = []
    drum = bank == 128
    for g in sf.layers(bank, program, key, vel):
        s = sf.samples[g[53]]
        a = s.start + g.get(0, 0) + g.get(4, 0) * 32768
        b = s.end + g.get(1, 0) + g.get(12, 0) * 32768
        l0 = s.loop0 + g.get(2, 0) + g.get(45, 0) * 32768
        l1 = s.loop1 + g.get(3, 0) + g.get(50, 0) * 32768
        root = g[58] if g[58] >= 0 else s.key
        cents = (key - root) * g[56] + g[51] * 100 + g[52] + s.cents + bend * 100
        ratio = s.rate / SR * 2 ** (cents / 1200)
        release = min(_tc(g[38]), 6.0) * release_scale
        looped = g[54] in (1, 3) and l1 - l0 > 8
        natural = (b - a) / ratio / SR
        gate = natural if drum and not looped else dur
        length = gate + min(release * 0.75, 3.0)
        if not looped:
            length = min(length, natural)
        n = int(length * SR)
        if n < 32:
            continue
        step = np.full(n, ratio, np.float64)
        vib, mlfo = g[6], g[5]
        if (vib or mlfo) and dur > 0.35:  # wibrato narasta po chwili, jak u żywego muzyka
            t = np.arange(n) / SR
            for depth, dl, fr in ((vib, g[23], g[24]), (mlfo, g[21], g[22])):
                if depth:
                    d0 = max(0.0, _tc(dl))
                    step *= 2 ** (depth / 1200 * np.sin(2 * np.pi * 8.176 * _tc(fr) * np.maximum(0, t - d0)) * np.clip((t - d0) / 0.25, 0, 1))
        pos = a + np.concatenate([[0.0], np.cumsum(step)[:-1]])
        if looped:
            over = pos >= l1
            pos[over] = l0 + np.mod(pos[over] - l0, l1 - l0)
        else:
            pos = np.minimum(pos, b - 1)
        x = _read(sf.pcm, pos) / 32768
        # filtr: jasność zależna od siły uderzenia + obwiednia filtra przybliżona przejściem między dwoma barwami
        fc = g[8] - 1300 * (1 - vel / 127) * (0.0 if drum else 1.0)
        hi = min(fc + max(0, g[11]), 13500)
        lo = fc + min(0, g[11]) if g[11] < 0 else fc + g[11] * max(0.0, 1 - g[29] / 1000)
        q = min(4.0, 10 ** (max(0, g[9]) / 10 / 20))
        x1 = _lowpass(x, hi, q)
        if abs(g[11]) > 300:
            dec = min(4.0, _tc(g[28])) + _tc(g[26])
            m = np.exp(-np.arange(n, dtype=np.float32) / SR / max(0.03, dec * 0.35))
            x1 = x1 * m + _lowpass(x, min(lo, 13500), q) * (1 - m)
        env = _envelope(n, gate, _tc(g[33]), _tc(g[34]), _tc(g[35]), _tc(g[36]) * 1.0, min(96.0, max(0, g[37]) / 10), release)
        amp = 10 ** (-max(0, g[48]) * 0.4 / 200) * (vel / 127) ** 1.7
        x1 = x1 * env * amp
        tail = min(n, 256)
        x1[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
        p = (max(-500, min(500, g[17])) / 1000 + 0.5) * math.pi / 2
        parts.append(np.stack([x1 * math.cos(p), x1 * math.sin(p)], 1) * 1.414)
    if not parts:
        return np.zeros((64, 2), np.float32)
    out = np.zeros((max(len(p) for p in parts), 2), np.float32)
    for p in parts:
        out[:len(p)] += p
    out.setflags(write=False)
    return out


def _lowpass(x: np.ndarray, cents: float, q: float) -> np.ndarray:
    fc = 8.176 * 2 ** (cents / 1200)
    if fc > 16000:
        return x
    w = 2 * math.pi * max(60.0, fc) / SR
    al = math.sin(w) / (2 * max(0.5, q * 0.75))
    cw = math.cos(w)
    b = np.array([(1 - cw) / 2, 1 - cw, (1 - cw) / 2])
    a = np.array([1 + al, -2 * cw, 1 - al])
    return signal.lfilter(b / a[0], a / a[0], x).astype(np.float32)
