"""Korekcja koloru: looki liczone jak w programie do gradingu i zapisywane jako LUT 3D.

Każdy look to funkcja na obrazie RGB 0-1 (krzywe, rozdzielone tonowanie cieni i świateł, selektywne
nasycenie z ochroną skóry). Z tej samej funkcji powstaje plik .cube dla klipów wideo
i bezpośrednie przeliczenie zdjęć oraz podglądu - wszędzie ten sam kolor.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

import cv2
import numpy as np
from PIL import Image

LOOK_LABELS: dict[str, str] = {
    "none": "Bez filtra",
    "vivid": "Żywe kolory",
    "warm": "Ciepły",
    "cool": "Chłodny",
    "cinematic": "Filmowy (teal & orange)",
    "blockbuster": "Blockbuster",
    "bw": "Czarno-biały",
    "noir": "Noir (mocny kontrast)",
    "vintage": "Vintage",
    "matte": "Matowy",
    "bright": "Jasny i świeży",
    "moody": "Nastrojowy",
    "portra": "Klisza portretowa",
    "fuji": "Klisza - chłodna zieleń",
    "golden": "Złota godzina",
    "luxe": "Luksus (czerń i złoto)",
    "commercial": "Czysta reklama",
    "food": "Jedzenie",
    "neon": "Neonowa noc",
    "pastel": "Pastele",
    "summer": "Lato",
    "arctic": "Arktyczny",
    "forest": "Leśny",
    "bleach": "Bleach bypass",
    "sepia": "Sepia",
    "y2k": "Y2K (cross process)",
}

Grade = Callable[[np.ndarray], np.ndarray]
_W = np.array([0.2126, 0.7152, 0.0722], np.float32)


def _lum(x: np.ndarray) -> np.ndarray:
    return (x @ _W)[..., None]


def _sat(x: np.ndarray, s: float) -> np.ndarray:
    y = _lum(x)
    return y + (x - y) * s


def _vibrance(x: np.ndarray, v: float) -> np.ndarray:
    """Nasyca głównie blade kolory, a skórę (odcienie pomarańczu) oszczędza."""
    mx, mn = x.max(-1, keepdims=True), x.min(-1, keepdims=True)
    cur = (mx - mn) / np.maximum(mx, 1e-4)
    skin = np.clip(1 - np.abs((x[..., :1] - x[..., 1:2]) - (x[..., 1:2] - x[..., 2:3])) * 4, 0, 1) * (x[..., :1] > x[..., 2:3])
    return _sat(x, 1 + v * (1 - cur) * (1 - 0.6 * skin))


def _curve(x: np.ndarray, c: float, pivot: float = 0.42) -> np.ndarray:
    """Krzywa S o sile c (0 = bez zmian) - miękkie ramiona, bez obcinania świateł."""
    if c == 0:
        return x
    k = 1 + abs(c) * 4
    f = lambda v: 1 / (1 + np.exp(-k * (v - pivot)))  # noqa: E731
    lo, hi = f(0.0), f(1.0)
    s = (f(np.clip(x, 0, 1)) - lo) / (hi - lo)
    w = min(1.0, abs(c) * 2.2)
    return x * (1 - w) + s * w if c > 0 else x + (x - s) * w * 0.8


def _tone(x: np.ndarray, shadows: tuple[float, float, float], lights: tuple[float, float, float], mids: tuple[float, float, float] = (0, 0, 0)) -> np.ndarray:
    """Rozdzielone tonowanie: osobny odcień cieni, półcieni i świateł."""
    y = np.clip(_lum(x), 0, 1)
    sh, hi = (1 - y) ** 2 * np.minimum(1, y * 8 + 0.25), y ** 1.6
    return x + np.asarray(shadows, np.float32) * sh + np.asarray(lights, np.float32) * hi + np.asarray(mids, np.float32) * 4 * y * (1 - y)


def _fade(x: np.ndarray, black: float, white: float = 1.0) -> np.ndarray:
    return black + x * (white - black)


def _gamma(x: np.ndarray, g: float) -> np.ndarray:
    return np.clip(x, 0, None) ** (1 / g)


def _hue(x: np.ndarray, weights: np.ndarray, shift: tuple[float, float, float], sat: float = 1.0) -> np.ndarray:
    y = _sat(x, sat) + np.asarray(shift, np.float32)
    return x * (1 - weights) + y * weights


def _greens(x: np.ndarray) -> np.ndarray:
    return np.clip((x[..., 1:2] - np.maximum(x[..., :1], x[..., 2:3])) * 5, 0, 1)


def _blues(x: np.ndarray) -> np.ndarray:
    return np.clip((x[..., 2:3] - np.maximum(x[..., :1], x[..., 1:2] * 0.95)) * 5, 0, 1)


def _warms(x: np.ndarray) -> np.ndarray:
    return np.clip((x[..., :1] - x[..., 2:3]) * 2.5, 0, 1)


def _bw(x: np.ndarray, mix: tuple[float, float, float]) -> np.ndarray:
    return np.repeat((x @ np.asarray(mix, np.float32))[..., None], 3, -1)


GRADES: dict[str, Grade] = {
    "none": lambda x: x,
    "vivid": lambda x: _vibrance(_curve(x, 0.14), 0.55),
    "warm": lambda x: _vibrance(_tone(_curve(x, 0.08), (0.015, 0.0, -0.02), (0.05, 0.018, -0.06), (0.02, 0.005, -0.02)), 0.18),
    "cool": lambda x: _tone(_curve(x, 0.1), (-0.02, 0.0, 0.04), (-0.025, 0.005, 0.035)),
    "cinematic": lambda x: _tone(_sat(_curve(_hue(x, _greens(x), (0.0, -0.01, 0.01), 0.7), 0.17), 0.94), (-0.04, 0.008, 0.045), (0.05, 0.012, -0.05), (0.012, 0, -0.008)),
    "blockbuster": lambda x: _tone(_sat(_curve(_hue(x, _blues(x), (-0.06, 0.04, 0.0), 1.1), 0.26, 0.4), 1.02), (-0.07, 0.015, 0.06), (0.075, 0.015, -0.075), (0.02, 0, -0.015)),
    "bw": lambda x: _curve(_bw(x, (0.34, 0.5, 0.16)), 0.16),
    "noir": lambda x: _curve(_bw(x, (0.5, 0.42, 0.08)), 0.42, 0.45),
    "vintage": lambda x: _fade(_tone(_sat(_curve(x, 0.08), 0.8), (0.03, 0.005, 0.02), (0.05, 0.02, -0.075), (0.015, 0.01, -0.02)), 0.055, 0.965),
    "matte": lambda x: _fade(_sat(_curve(x, 0.06), 0.86), 0.075, 0.95),
    "bright": lambda x: _vibrance(_tone(_curve(_gamma(x, 1.16), 0.06, 0.5), (0, 0, 0.01), (0.005, 0.005, 0.01)), 0.28),
    "moody": lambda x: _tone(_sat(_curve(_gamma(x, 0.9), 0.2, 0.38), 0.76), (-0.015, 0.005, 0.025), (0.02, 0.005, -0.02)),
    "portra": lambda x: _fade(_tone(_vibrance(_curve(_gamma(x, 1.06), 0.1, 0.48), 0.1), (0.0, 0.01, 0.016), (0.035, 0.014, -0.02), (0.022, 0.006, -0.008)), 0.022, 0.985),
    "fuji": lambda x: _fade(_tone(_hue(_curve(x, 0.14), _greens(x), (-0.015, 0.0, 0.03), 0.86), (-0.015, 0.018, 0.02), (0.012, 0.015, -0.01)), 0.025, 0.985),
    "golden": lambda x: _vibrance(_tone(_curve(_gamma(x, 1.05), 0.1), (0.035, 0.0, -0.03), (0.09, 0.035, -0.1), (0.05, 0.012, -0.05)), 0.22),
    "luxe": lambda x: _tone(_sat(_curve(_gamma(x, 0.92), 0.28, 0.4), 0.72), (0.0, -0.002, -0.005), (0.07, 0.03, -0.065), (0.02, 0.006, -0.02)),
    "commercial": lambda x: _vibrance(_curve(_gamma(x, 1.07), 0.15, 0.46), 0.24),
    "food": lambda x: _hue(_vibrance(_tone(_curve(_gamma(x, 1.06), 0.14), (0.012, 0.0, -0.012), (0.03, 0.014, -0.03)), 0.35), _warms(x), (0.015, 0.0, -0.01), 1.14),
    "neon": lambda x: _tone(_sat(_curve(_gamma(x, 0.96), 0.24, 0.36), 1.28), (0.025, -0.035, 0.09), (0.05, -0.03, 0.05), (0.03, -0.035, 0.05)),
    "pastel": lambda x: _fade(_tone(_sat(_gamma(x, 1.2), 0.74), (0.02, 0.012, 0.03), (0.02, 0.006, 0.01)), 0.09, 0.99),
    "summer": lambda x: _hue(_vibrance(_tone(_curve(_gamma(x, 1.08), 0.1), (0, 0.01, 0.015), (0.04, 0.02, -0.035)), 0.35), _blues(x), (-0.05, 0.04, 0.02), 1.15),
    "arctic": lambda x: _tone(_sat(_curve(_gamma(x, 1.06), 0.14), 0.7), (-0.03, 0.005, 0.05), (-0.015, 0.008, 0.03), (-0.015, 0, 0.02)),
    "forest": lambda x: _tone(_hue(_curve(x, 0.16), _greens(x), (-0.02, -0.02, -0.01), 0.78), (-0.015, 0.018, 0.0), (0.035, 0.022, -0.03)),
    "bleach": lambda x: _curve(_sat(x, 0.38), 0.34, 0.42),
    "sepia": lambda x: _fade(_tone(_bw(_curve(x, 0.12), (0.4, 0.45, 0.15)), (0.05, 0.02, -0.025), (0.06, 0.02, -0.07), (0.05, 0.015, -0.045)), 0.03, 0.98),
    "y2k": lambda x: np.stack([_curve(x[..., 0], 0.3, 0.42), _curve(x[..., 1], 0.16, 0.42), x[..., 2] * 0.72 + 0.14], -1),
}


@dataclass(frozen=True)
class Balance:
    """Wyrównanie ujęcia przed lookiem: ekspozycja i balans bieli - klipy z różnych miejsc zaczynają do siebie pasować."""

    black: float = 0.0
    white: float = 1.0
    gamma: float = 1.0
    wb: tuple[float, float, float] = (1.0, 1.0, 1.0)

    @property
    def identity(self) -> bool:
        return self == Balance()

    def apply(self, x: np.ndarray) -> np.ndarray:
        y = (x - self.black) / max(0.2, self.white - self.black) * np.asarray(self.wb, np.float32)
        # miękkie ramię świateł zamiast obcinania
        y = np.where(y > 0.9, 0.9 + 0.1 * np.tanh((y - 0.9) / 0.1), y)
        return _gamma(y, self.gamma)


def measure(frames: list[np.ndarray], strength: float = 0.7) -> Balance:
    """Dobiera łagodną korektę na podstawie kilku klatek (uint8 RGB)."""
    if not frames or strength <= 0:
        return Balance()
    px = np.concatenate([cv2.resize(f, (96, 96), interpolation=cv2.INTER_AREA).reshape(-1, 3) for f in frames]).astype(np.float32) / 255
    y = px @ _W
    lo, mid, hi = (float(v) for v in np.percentile(y, (1, 50, 99)))
    if hi - lo < 0.12:  # plansza, mgła, gradient - nie ruszamy
        return Balance()
    black = min(0.1, max(0.0, lo - 0.015)) * strength
    white = 1 - min(0.3, max(0.0, 0.965 - hi)) * strength
    m = min(0.98, max(0.02, (mid - black) / (white - black)))
    target = 0.42 if m < 0.42 else min(m, 0.56)  # ciemne rozjaśniamy, prześwietlone lekko przygaszamy
    g = float(np.clip(np.log(m) / np.log(target), 0.8, 1.45))
    g = 1 + (g - 1) * strength * 0.75
    # balans bieli liczony tylko na pikselach prawie neutralnych (kolorowy produkt nie zmienia bieli)
    sat = px.max(1) - px.min(1)
    neutral = px[(sat < 0.16) & (y > 0.15) & (y < 0.92)]
    wb = np.ones(3)
    if len(neutral) > len(px) * 0.06:
        avg = neutral.mean(0)
        wb = 1 + (np.clip(avg.mean() / np.maximum(avg, 1e-3), 0.9, 1.1) - 1) * strength * 0.7
    return Balance(round(black, 4), round(white, 4), round(g, 4), tuple(round(float(v), 4) for v in wb))  # type: ignore[arg-type]


def grade(x: np.ndarray, look: str | None, strength: float = 1.0, balance: Balance | None = None) -> np.ndarray:
    """Grading obrazu float32 RGB 0-1."""
    if balance is not None and not balance.identity:
        x = balance.apply(x)
    fn = GRADES.get(look or "none")
    if fn is not None and look not in (None, "none"):
        y = fn(x.astype(np.float32))
        x = y if strength >= 0.999 else x + (y - x) * strength
    return np.clip(x, 0, 1).astype(np.float32)


def is_neutral(look: str | None, balance: Balance | None = None) -> bool:
    return look in (None, "none") and (balance is None or balance.identity)


def apply(img: np.ndarray, look: str | None, strength: float = 1.0, balance: Balance | None = None) -> np.ndarray:
    """Grading klatki uint8 RGB (zdjęcia, podgląd) - interpolacja w tej samej siatce LUT co klipy."""
    if is_neutral(look, balance):
        return img
    n = 33
    lut = _table(look or "none", round(strength, 3), balance or Balance())
    out = np.empty_like(img)
    f = (n - 1) / 255
    idx0 = np.minimum((np.arange(256) * f).astype(np.int32), n - 2)
    fr = (np.arange(256) * f - idx0).astype(np.float32)
    for y0 in range(0, img.shape[0], 256):  # pasami - bez skoków pamięci na dużych zdjęciach
        p = img[y0:y0 + 256]
        r, g, b = (p[..., c] for c in range(3))
        base = idx0[r] * n * n + idx0[g] * n + idx0[b]
        wr, wg, wb = fr[r][..., None], fr[g][..., None], fr[b][..., None]
        c00 = lut[base] * (1 - wb) + lut[base + 1] * wb
        c01 = lut[base + n] * (1 - wb) + lut[base + n + 1] * wb
        c10 = lut[base + n * n] * (1 - wb) + lut[base + n * n + 1] * wb
        c11 = lut[base + n * n + n] * (1 - wb) + lut[base + n * n + n + 1] * wb
        out[y0:y0 + 256] = ((c00 * (1 - wg) + c01 * wg) * (1 - wr) + (c10 * (1 - wg) + c11 * wg) * wr + 0.5).astype(np.uint8)
    return out


@lru_cache(maxsize=64)
def _table(look: str, strength: float, balance: Balance, n: int = 33) -> np.ndarray:
    ax = np.linspace(0, 1, n, dtype=np.float32)
    r, g, b = np.meshgrid(ax, ax, ax, indexing="ij")
    return grade(np.stack([r, g, b], -1).reshape(-1, 3), look, strength, balance) * 255


def write_cube(dest: Path, look: str | None, strength: float = 1.0, balance: Balance | None = None) -> Path:
    """LUT 3D w formacie .cube (czerwony zmienia się najszybciej) - do filtra lut3d."""
    n = 33
    t = _table(look or "none", round(strength, 3), balance or Balance()).reshape(n, n, n, 3).transpose(2, 1, 0, 3).reshape(-1, 3) / 255
    rows = "\n".join(f"{a:.5f} {b:.5f} {c:.5f}" for a, b, c in t)
    dest.write_text(f"LUT_3D_SIZE {n}\n{rows}\n", encoding="ascii")
    return dest


def apply_preview(img: Image.Image, look: str | None) -> Image.Image:
    """Look na obrazie Pillow (miniatury, grafiki)."""
    return Image.fromarray(apply(np.asarray(img.convert("RGB")), look))
