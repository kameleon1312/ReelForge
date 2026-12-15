"""Efekty scen: ruch kamery (składany w jedną transformację) i efekty obrazu nakładane przed tekstami.

Efekty kamery zwracają odchylenie pozy (zoom, obrót, przesunięcie, pochylenie 3D) - dzięki temu kilka efektów
naraz kosztuje jedno przepróbkowanie i obraz nie traci ostrości. Efekty obrazu dostają gotową klatkę.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

import cv2
import numpy as np

from . import easing as ez
from . import transitions as T

Frame = np.ndarray


@dataclass
class Pose:
    """Poza wirtualnej kamery. Przesunięcia w ułamkach szerokości kadru, kąty w stopniach."""

    zoom: float = 1.0
    rot: float = 0.0
    dx: float = 0.0
    dy: float = 0.0
    tilt: float = 0.0  # obrót wokół osi pionowej (3D)
    pitch: float = 0.0  # obrót wokół osi poziomej (3D)

    def __mul__(self, o: "Pose") -> "Pose":
        return Pose(self.zoom * o.zoom, self.rot + o.rot, self.dx + o.dx, self.dy + o.dy, self.tilt + o.tilt, self.pitch + o.pitch)


@dataclass
class FxCtx:
    W: int
    H: int
    dur: float
    fps: float
    seed: int
    strength: float = 1.0
    beats: list[float] = field(default_factory=list)  # w czasie sceny
    c1: tuple[int, int, int] = (108, 92, 231)
    c2: tuple[int, int, int] = (255, 214, 10)

    @property
    def k(self) -> float:
        return min(self.W, self.H) / 1080

    def since_beat(self, t: float) -> float:
        """Czas od ostatniego uderzenia (bez muzyki: puls 120 BPM)."""
        if self.beats:
            last = max((b for b in self.beats if b <= t + 1e-3), default=None)
            return 9.0 if last is None else t - last
        return t % 0.5


CamFn = Callable[[float, FxCtx], Pose]
PixFn = Callable[[Frame, float, FxCtx], Frame]


@dataclass(frozen=True)
class Effect:
    label: str
    group: str
    cam: CamFn | None = None
    pix: PixFn | None = None
    sfx: tuple[str, float] | None = None


GROUPS = {"in": "Na wejście", "move": "Ruch kamery", "beat": "W rytm muzyki", "light": "Światło", "film": "Film i retro", "digital": "Cyfrowe",
          "optics": "Optyka i kolor", "particles": "Cząsteczki"}
REGISTRY: dict[str, Effect] = {}


def cam(name: str, label: str, group: str, sfx: tuple[str, float] | None = None) -> Callable[[CamFn], CamFn]:
    def wrap(fn: CamFn) -> CamFn:
        REGISTRY[name] = Effect(label, group, cam=fn, sfx=sfx)
        return fn
    return wrap


def pix(name: str, label: str, group: str, sfx: tuple[str, float] | None = None) -> Callable[[PixFn], PixFn]:
    def wrap(fn: PixFn) -> PixFn:
        REGISTRY[name] = Effect(label, group, pix=fn, sfx=sfx)
        return fn
    return wrap


def wobble(t: float, seed: int, freq: float) -> float:
    """Gładki, nieokresowy ruch -1..1 (drżenie ręki, nie sinus)."""
    r = random.Random(seed)
    v = 0.0
    for m, a in ((1.0, 1.0), (1.73, 0.6), (2.9, 0.34)):
        v += a * math.sin(2 * math.pi * freq * m * t + r.uniform(0, 6.28))
    return v / 1.6


# --------------------------------------------------------------------------- kamera


@cam("punch_in", "Uderzenie zoomu", "in", ("hit", 0.45))
def _punch_in(t: float, c: FxCtx) -> Pose:
    return Pose(zoom=1 + 0.26 * c.strength * (1 - ez.out_expo(t / 0.45)))


@cam("zoom_blur_in", "Wjazd z rozmyciem", "in", ("whoosh", 0.5))
def _zoom_blur_in(t: float, c: FxCtx) -> Pose:
    return Pose(zoom=1 + 1.3 * c.strength * (1 - ez.out_expo(t / 0.5)))


@cam("spin_in", "Wejście z obrotem", "in", ("whoosh", 0.5))
def _spin_in(t: float, c: FxCtx) -> Pose:
    e = 1 - ez.out_expo(t / 0.6)
    return Pose(zoom=1 + 0.5 * e * c.strength, rot=-24 * e * c.strength)


@cam("drop_in", "Opadnięcie ze sprężyną", "in", ("impact", 0.5))
def _drop_in(t: float, c: FxCtx) -> Pose:
    e = 1 - ez.spring(t / 0.7, 5.5, 13)
    return Pose(zoom=1 + 0.1 * abs(e), dy=-0.16 * e * c.strength, rot=1.6 * e)


@cam("shake", "Wstrząs", "in", ("impact", 0.6))
def _shake(t: float, c: FxCtx) -> Pose:
    a = math.exp(-t * 5.2) * c.strength
    r = random.Random(c.seed)
    p1, p2 = r.uniform(0, 6), r.uniform(0, 6)
    return Pose(zoom=1 + 0.09 * min(1, a * 1.4), dx=0.034 * a * math.sin(t * 63 + p1), dy=0.04 * a * math.cos(t * 49 + p2), rot=1.9 * a * math.sin(t * 41 + p2))


@cam("zoom_drift", "Powolny najazd", "move")
def _zoom_drift(t: float, c: FxCtx) -> Pose:
    return Pose(zoom=1 + 0.09 * c.strength * t / max(c.dur, 0.1))


@cam("zoom_back", "Powolny odjazd", "move")
def _zoom_back(t: float, c: FxCtx) -> Pose:
    return Pose(zoom=1 + 0.1 * c.strength * (1 - t / max(c.dur, 0.1)))


@cam("handheld", "Kamera z ręki", "move")
def _handheld(t: float, c: FxCtx) -> Pose:
    s = c.strength
    return Pose(zoom=1 + 0.035 * s, dx=0.011 * s * wobble(t, c.seed, 0.55), dy=0.011 * s * wobble(t, c.seed + 1, 0.62), rot=0.55 * s * wobble(t, c.seed + 2, 0.4))


@cam("orbit", "Orbita 3D", "move")
def _orbit(t: float, c: FxCtx) -> Pose:
    u = t / max(c.dur, 0.1)
    return Pose(zoom=1 + 0.16 * c.strength, tilt=9 * c.strength * math.sin((u - 0.5) * math.pi), pitch=2.5 * c.strength * math.cos(u * math.pi))


@cam("dutch", "Przechył (dutch angle)", "move")
def _dutch(t: float, c: FxCtx) -> Pose:
    u = t / max(c.dur, 0.1)
    return Pose(zoom=1 + 0.17 * c.strength, rot=c.strength * (-5.5 + 8 * ez.smooth(u)))


@cam("float", "Unoszenie", "move")
def _float(t: float, c: FxCtx) -> Pose:
    s = c.strength
    return Pose(zoom=1 + 0.05 * s, dy=0.016 * s * math.sin(t * 1.7), dx=0.008 * s * math.sin(t * 1.1 + 1), rot=0.7 * s * math.sin(t * 0.9))


@cam("beat_zoom", "Zoom w rytm", "beat")
def _beat_zoom(t: float, c: FxCtx) -> Pose:
    return Pose(zoom=1 + 0.1 * c.strength * math.exp(-c.since_beat(t) * 8.5))


@cam("beat_shake", "Wstrząs w rytm", "beat")
def _beat_shake(t: float, c: FxCtx) -> Pose:
    s = c.since_beat(t)
    a = math.exp(-s * 9) * c.strength
    return Pose(zoom=1 + 0.05 * c.strength, dx=0.02 * a * math.sin(t * 71), dy=0.024 * a * math.cos(t * 57), rot=0.9 * a * math.sin(t * 43))


# --------------------------------------------------------------------------- wejścia


@pix("flash_in", "Błysk na wejściu", "in", ("hit", 0.35))
def _flash_in(f: Frame, t: float, c: FxCtx) -> Frame:
    a = (1 - ez.out_cubic(t / 0.4)) * min(1.4, c.strength)
    if a < 0.01:
        return f
    ctx = _tctx(c)
    return T.add_light(T.gain(f, 1 + a, 30 * a), T.gain(T.soft(f, 26, ctx), 1.3 * a, 190 * a))


@pix("blur_in", "Wyostrzenie na wejściu", "in")
def _blur_in(f: Frame, t: float, c: FxCtx) -> Frame:
    a = 1 - ez.out_cubic(t / 0.5)
    return T.soft(f, 34 * a * c.strength, _tctx(c)) if a > 0.02 else f


@pix("glitch_in", "Glitch na wejściu", "in", ("glitch", 0.45))
def _glitch_in(f: Frame, t: float, c: FxCtx) -> Frame:
    if t > 0.32:
        return f
    return _glitch_frame(f, (1 - t / 0.32) ** 0.6 * c.strength, c.seed * 7 + int(t * 24), c.k)


@pix("color_in", "Z czerni i bieli do koloru", "in")
def _color_in(f: Frame, t: float, c: FxCtx) -> Frame:
    a = 1 - ez.smooth((t - 0.15) / 0.9)
    return f if a < 0.01 else T.mix(f, _gray(f), a)


@pix("pixel_in", "Piksele na wejściu", "in", ("glitch", 0.3))
def _pixel_in(f: Frame, t: float, c: FxCtx) -> Frame:
    a = 1 - t / 0.4
    if a <= 0:
        return f
    cell = max(1, int(2 ** (a * 6) * c.k))
    s = cv2.resize(f, (max(2, c.W // cell), max(2, c.H // cell)), interpolation=cv2.INTER_AREA)
    return cv2.resize(s, (c.W, c.H), interpolation=cv2.INTER_NEAREST)


@pix("negative_in", "Negatyw na wejściu", "in", ("hit", 0.4))
def _negative_in(f: Frame, t: float, c: FxCtx) -> Frame:
    q = int(t * 20)
    return cv2.bitwise_not(f) if q in (0, 2) else f


# --------------------------------------------------------------------------- rytm


@pix("beat_flash", "Błysk w rytm", "beat")
def _beat_flash(f: Frame, t: float, c: FxCtx) -> Frame:
    a = math.exp(-c.since_beat(t) * 12) * 0.75 * c.strength
    return f if a < 0.02 else T.add_light(T.gain(f, 1 + 0.5 * a), T.gain(T.soft(f, 22, _tctx(c)), 0.9 * a, 60 * a))


@pix("beat_rgb", "Rozjazd kolorów w rytm", "beat")
def _beat_rgb(f: Frame, t: float, c: FxCtx) -> Frame:
    a = math.exp(-c.since_beat(t) * 9) * c.strength
    return T.split_rgb(f, 30 * c.k * a, 6 * c.k * a)


@pix("strobe", "Stroboskop", "beat")
def _strobe(f: Frame, t: float, c: FxCtx) -> Frame:
    return T.gain(f, 0.12) if int(t * 12) % 2 else T.gain(f, 1.12)


# --------------------------------------------------------------------------- światło


@pix("light_leak", "Wyciek światła", "light")
def _light_leak(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H, 10)
    asp = c.H / c.W
    r = random.Random(c.seed)
    out = np.zeros((*x.shape, 3), np.float32)
    for i, (col, rad, w) in enumerate((((255, 110, 30), 0.5, 0.95), ((255, 45, 80), 0.42, 0.7), ((255, 200, 110), 0.3, 0.8))):
        side = 0 if r.random() < 0.5 else 1
        cx = side + (0.14 if side == 0 else -0.14) * math.sin(t * (0.7 + 0.25 * i) + r.uniform(0, 6))
        cy = r.uniform(0.1, 0.9) + 0.16 * math.sin(t * 0.5 + i * 2)
        d = ((x - cx) / rad) ** 2 + ((y - cy) * asp / (rad * 2)) ** 2
        out += np.exp(-d * 1.7)[..., None] * np.asarray(col, np.float32) * w * (0.75 + 0.25 * math.sin(t * 1.9 + i))
    return T.add_light(f, np.clip(out * 0.72 * c.strength, 0, 255).astype(np.uint8))


@pix("film_burn", "Przepalona klisza", "light")
def _film_burn(f: Frame, t: float, c: FxCtx) -> Frame:
    h, w = max(8, c.H // 12), max(8, c.W // 12)
    n1, n2 = T.noise(w, h, c.seed % 5 + 60, 3, 3), T.noise(w, h, c.seed % 5 + 70, 2, 3)
    q = np.clip((np.roll(n1, int(t * h * 0.35), 0) * 0.6 + np.roll(n2, -int(t * w * 0.5), 1) * 0.6 - 0.62) * 3.2, 0, 1)
    env = 0.5 + 0.5 * math.sin(t * 2.3 + c.seed)
    q = cv2.GaussianBlur(q, (0, 0), 3) * (0.45 + 0.55 * env) * c.strength
    return T.add_light(f, np.clip(np.stack([q * 290, q ** 1.5 * 170, q ** 3 * 90], -1), 0, 255).astype(np.uint8))


@pix("glow", "Miękka poświata", "light")
def _glow(f: Frame, t: float, c: FxCtx) -> Frame:
    b = T.soft(f, 24, _tctx(c))
    return T.add_light(f, cv2.convertScaleAbs(cv2.subtract(b, np.full(3, 96.0)), alpha=0.95 * c.strength))


@pix("halation", "Halacja kliszy", "light")
def _halation(f: Frame, t: float, c: FxCtx) -> Frame:
    """Czerwonawa poświata wokół mocnych świateł - znak rozpoznawczy prawdziwej kliszy."""
    s = cv2.resize(f, (c.W // 4, c.H // 4), interpolation=cv2.INTER_AREA)
    hot = np.clip(cv2.cvtColor(s, cv2.COLOR_RGB2GRAY).astype(np.float32) - 178, 0, 77) / 77
    g = cv2.GaussianBlur(hot, (0, 0), 11 * max(0.3, c.k))
    return T.add_light(f, np.clip(np.stack([g * 235, g * 78, g * 34], -1) * c.strength, 0, 255).astype(np.uint8))


@pix("sun_rays", "Promienie słońca", "light")
def _sun_rays(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H, 8)
    a = np.arctan2((y + 0.12) * c.H / c.W, x - 0.12)
    v = sum(np.sin(a * q + t * s + p) for q, s, p in ((19, 0.35, 0), (31, -0.27, 1.7), (47, 0.5, 4.0))) / 3
    d = np.hypot(x - 0.12, (y + 0.12) * c.H / c.W)
    q = np.clip(v * 0.8 + 0.2, 0, 1) * np.exp(-d * 0.9) * 0.62 * c.strength
    return T.add_light(f, np.clip(q[..., None] * np.array([255, 226, 170], np.float32), 0, 255).astype(np.uint8))


@pix("lens_flare", "Flara obiektywu", "light")
def _lens_flare(f: Frame, t: float, c: FxCtx) -> Frame:
    u = t / max(c.dur, 0.1)
    x, y = T.uv(c.W, c.H, 6)
    asp = c.H / c.W
    sx, sy = 0.16 + 0.62 * ez.smooth(u), 0.2 + 0.04 * math.sin(t)
    L = np.zeros((*x.shape, 3), np.float32)

    def spot(px: float, py: float, r: float, col: tuple[float, float, float], w: float, ring: bool = False) -> None:
        d = np.hypot(x - px, (y - py) * asp) / r
        v = np.exp(-((d - 1) / 0.12) ** 2) if ring else np.exp(-d * d * 1.8)
        L[:] += (v * w)[..., None] * np.asarray(col, np.float32)

    spot(sx, sy, 0.13, (255, 240, 215), 1.1)
    spot(sx, sy, 0.42, (255, 170, 90), 0.4)
    L += (np.exp(-np.abs(y - sy) * asp / 0.008) * np.exp(-np.abs(x - sx) / 0.5) * 0.85)[..., None] * np.array([120, 175, 255], np.float32)
    for k, r, col, w, ring in ((0.5, 0.05, (90, 200, 160), 0.4, False), (0.85, 0.11, (150, 110, 255), 0.26, True), (1.3, 0.075, (255, 150, 90), 0.34, False), (1.7, 0.17, (90, 150, 255), 0.18, True)):
        spot(sx + (0.5 - sx) * 2 * k * 0.62, sy + (0.5 - sy) * 2 * k * 0.62, r, col, w, ring)
    return T.add_light(f, np.clip(L * 0.85 * c.strength, 0, 255).astype(np.uint8))


@pix("spotlight", "Reflektor", "light")
def _spotlight(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H, 8)
    cx, cy = 0.5 + 0.16 * math.sin(t * 0.8), 0.46 + 0.05 * math.sin(t * 1.1 + 1)
    d = np.hypot(x - cx, (y - cy) * c.H / c.W)
    m = np.clip(1.14 - ez_smooth(d, 0.25, 0.78) * 0.95 * min(1.0, c.strength), 0, 1.2)
    return _mul(f, m)


# --------------------------------------------------------------------------- film i retro


@pix("vhs", "Kaseta VHS", "film")
def _vhs(f: Frame, t: float, c: FxCtx) -> Frame:
    s = c.strength
    q = int(t * c.fps / 2)
    r = random.Random(c.seed * 977 + q)
    # miękki obraz z rozlanym kolorem (ograniczone pasmo chrominancji)
    yuv = cv2.cvtColor(f, cv2.COLOR_RGB2YCrCb)
    chroma = cv2.resize(cv2.resize(yuv[..., 1:], (max(2, c.W // 14), c.H // 3), interpolation=cv2.INTER_AREA), (c.W, c.H), interpolation=cv2.INTER_LINEAR)
    luma = cv2.blur(yuv[..., 0], (max(1, int(5 * c.k)) | 1, 1))
    d = int(9 * c.k * s)
    out = cv2.cvtColor(np.dstack([luma, np.roll(chroma, d, 1)]), cv2.COLOR_YCrCb2RGB)
    sh = (np.sin(np.arange(c.H) * 0.021 / max(0.2, c.k) + t * 5) * 2.4 + np.sin(np.arange(c.H) * 0.13 / max(0.2, c.k) + t * 31) * 1.1) * c.k * s
    gx, gy = T._grid(c.W, c.H)
    band = (1 - (t * 0.22 + c.seed * 0.13) % 1.25) * c.H  # pas zakłóceń sunący przez ekran
    sh = sh + np.exp(-((np.arange(c.H) - band) / (34 * c.k)) ** 2) * 60 * c.k * s
    out = cv2.remap(out, gx + sh[:, None].astype(np.float32), gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    foot = int(26 * c.k)  # rwany dół kadru - przełączanie głowic
    if foot > 1:
        for y in range(c.H - foot, c.H, max(1, foot // 5)):
            out[y:y + max(1, foot // 5)] = np.roll(out[y:y + max(1, foot // 5)], int(r.uniform(20, 150) * c.k), 1)
    g = _grain(c, q, 20 * s, 3)
    out = cv2.add(out, g, dtype=cv2.CV_8U)
    return _mul(out, _scan(c.H, c.W, max(2, round(4 * c.k)), 0.14))


@pix("old_film", "Stary film", "film")
def _old_film(f: Frame, t: float, c: FxCtx) -> Frame:
    q = int(t * 12)
    r = random.Random(c.seed * 331 + q)
    s = min(1.3, c.strength)
    g = _gray(f)
    sep = cv2.convertScaleAbs(cv2.transform(g, np.array([[1.0, 0, 0], [0, 0.9, 0], [0, 0, 0.7]], np.float32)), alpha=1.06, beta=8)
    out = T.mix(f, sep, min(1.0, s * 0.95))
    out = T.warp(out, T.matrix(c.W, c.H, 1.025, 0, r.uniform(-3, 3) * c.k * s, r.uniform(-5, 5) * c.k * s))
    out = T.gain(out, 1 + r.uniform(-0.09, 0.07) * s)
    out = cv2.add(out, _grain(c, q, 17 * s, 2), dtype=cv2.CV_8U)
    for _ in range(r.randrange(0, 4)):
        x = r.randrange(0, c.W)
        cv2.line(out, (x, 0), (x + r.randrange(-6, 7), c.H), (205, 195, 170) if r.random() < 0.6 else (30, 25, 20), 1, cv2.LINE_AA)
    for _ in range(r.randrange(1, 7)):
        cv2.circle(out, (r.randrange(0, c.W), r.randrange(0, c.H)), max(1, int(r.uniform(1, 6) * c.k)), (25, 22, 18) if r.random() < 0.6 else (225, 215, 190), -1, cv2.LINE_AA)
    return _mul(out, _vignette(c.W, c.H, 0.62))


@pix("dust", "Kurz i rysy", "film")
def _dust(f: Frame, t: float, c: FxCtx) -> Frame:
    q = int(t * 12)
    r = random.Random(c.seed * 517 + q)
    L = np.zeros((c.H // 2, c.W // 2), np.uint8)
    for _ in range(int(14 * c.strength)):
        x, y = r.randrange(0, L.shape[1]), r.randrange(0, L.shape[0])
        if r.random() < 0.75:
            cv2.circle(L, (x, y), max(1, int(r.uniform(0.6, 2.6) * c.k)), r.randrange(90, 230), -1, cv2.LINE_AA)
        else:
            pts = np.cumsum(np.array([[x, y]] + [[r.randrange(-14, 15) * c.k, r.randrange(-14, 15) * c.k] for _ in range(4)]), 0).astype(np.int32)
            cv2.polylines(L, [pts], False, r.randrange(80, 190), 1, cv2.LINE_AA)
    return T.add_light(f, cv2.cvtColor(L, cv2.COLOR_GRAY2RGB))


@pix("film_grain", "Ziarno filmu 35 mm", "film")
def _film_grain(f: Frame, t: float, c: FxCtx) -> Frame:
    return cv2.add(f, _grain(c, int(t * 24), 13 * c.strength, 1.5), dtype=cv2.CV_8U)


@pix("vignette", "Winieta", "film")
def _vig(f: Frame, t: float, c: FxCtx) -> Frame:
    return _mul(f, _vignette(c.W, c.H, min(0.9, 0.55 * c.strength)))


@pix("scanlines", "Ekran CRT", "film")
def _scanlines(f: Frame, t: float, c: FxCtx) -> Frame:
    b = _fisheye(f, 0.0, FxCtx(c.W, c.H, c.dur, c.fps, c.seed, 0.35))
    b = T.add_light(T.split_rgb(b, 3 * c.k), T.gain(T.soft(b, 10, _tctx(c)), 0.25))
    roll = np.arange(c.H, dtype=np.float32) / c.H
    bar = 1 + 0.08 * np.sin((roll - t * 0.45) * 2 * math.pi * 1.5)
    m = _scan(c.H, c.W, max(2, round(5 * c.k)), 0.3 * c.strength) * cv2.resize(bar[:, None].astype(np.float32), (max(8, c.W), c.H))
    return _mul(_mul(b, m), _vignette(c.W, c.H, 0.6))


# --------------------------------------------------------------------------- cyfrowe


def _glitch_frame(f: Frame, a: float, seed: int, k: float) -> Frame:
    r = random.Random(seed)
    H, W = f.shape[:2]
    out = f.copy()
    for _ in range(int(3 + 9 * a)):
        y, h = r.randrange(0, H), max(1, int(r.uniform(8, 120) * k))
        out[y:y + h] = np.roll(out[y:y + h], int(r.uniform(-0.2, 0.2) * W * a), 1)
    return T.split_rgb(out, r.uniform(8, 34) * k * a, r.uniform(-6, 6) * k * a)


@pix("glitch", "Glitch przez całą scenę", "digital", ("glitch", 0.35))
def _glitch(f: Frame, t: float, c: FxCtx) -> Frame:
    q = int(t * 15)
    burst = random.Random(c.seed * 91 + int(t * 2.2)).random()
    a = c.strength * (0.85 if burst > 0.5 and (t * 2.2) % 1 < 0.35 else 0.0)
    return _glitch_frame(f, a, c.seed * 91 + q, c.k) if a else T.split_rgb(f, 3 * c.k * c.strength)


@pix("rgb_split", "Rozszczepienie RGB", "digital")
def _rgb_split(f: Frame, t: float, c: FxCtx) -> Frame:
    a = c.strength * c.k
    return T.split_rgb(f, (9 + 6 * math.sin(t * 2.4)) * a, 4 * math.sin(t * 1.7) * a)


@pix("neon_edges", "Neonowe krawędzie", "digital")
def _neon_edges(f: Frame, t: float, c: FxCtx) -> Frame:
    g = cv2.GaussianBlur(cv2.cvtColor(cv2.resize(f, (c.W // 2, c.H // 2), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY), (0, 0), 1.2)
    m = np.clip(cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)) / 110 - 0.12, 0, 1)
    m = np.maximum(m, cv2.GaussianBlur(m, (0, 0), 5 * max(0.4, c.k)) * 1.5)
    u = 0.5 + 0.5 * np.sin(T.uv(c.W, c.H, 2)[1] * 5 + t * 2)
    u = cv2.resize(u, (m.shape[1], m.shape[0]))
    col = np.asarray(c.c1, np.float32) * (1 - u[..., None]) + np.asarray(c.c2, np.float32) * u[..., None]
    return T.add_light(T.gain(f, 1 - 0.62 * min(1, c.strength)), np.clip(m[..., None] * col * 1.5 * c.strength, 0, 255).astype(np.uint8))


@pix("halftone", "Komiksowy raster", "digital")
def _halftone(f: Frame, t: float, c: FxCtx) -> Frame:
    n = max(4, int(13 * c.k))
    g = cv2.cvtColor(cv2.resize(cv2.resize(f, (c.W // n, c.H // n), interpolation=cv2.INTER_AREA), (c.W, c.H), interpolation=cv2.INTER_LINEAR), cv2.COLOR_RGB2GRAY)
    gx, gy = T._grid(c.W, c.H)
    u, v = (gx + gy) * 0.7071 / n, (gx - gy) * 0.7071 / n
    dots = (np.cos(u * 2 * math.pi) + np.cos(v * 2 * math.pi)) / 4 + 0.5
    ink = np.clip((g.astype(np.float32) / 255 * 1.05 - dots) * 5 + 0.5, 0, 1)
    img = cv2.convertScaleAbs(cv2.LUT(f, (np.round(np.arange(256) / 51) * 51).astype(np.uint8)), alpha=1.1, beta=18)
    return T.mix(f, _mul(img, 0.28 + 0.72 * ink), min(1.0, c.strength))


# --------------------------------------------------------------------------- optyka i kolor


@pix("kaleido", "Kalejdoskop", "optics")
def _kaleido(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H, 2)
    dx, dy = (x - 0.5) * c.W, (y - 0.5) * c.H
    r, an = np.hypot(dx, dy), np.arctan2(dy, dx)
    seg = math.pi / 6
    an2 = np.abs((an + t * 0.35) % (2 * seg) - seg) + t * 0.2
    return T.remap(f, r * np.cos(an2) * 0.75 - dx, r * np.sin(an2) * 0.75 - dy)


@pix("mirror", "Lustro", "optics")
def _mirror(f: Frame, t: float, c: FxCtx) -> Frame:
    h = c.W // 2
    out = f.copy()
    out[:, c.W - h:] = f[:, :h][:, ::-1]
    return out


@pix("mirror_v", "Odbicie w wodzie", "optics")
def _mirror_v(f: Frame, t: float, c: FxCtx) -> Frame:
    h = c.H // 2
    out = f.copy()
    low = f[:h][::-1]
    yy = np.arange(h, dtype=np.float32)
    sh = np.sin(yy / (16 * c.k) + t * 4) * 7 * c.k * (yy / h) * c.strength
    gx, gy = T._grid(c.W, h)
    out[c.H - h:] = T.gain(cv2.remap(np.ascontiguousarray(low), gx + sh[:, None], gy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101), 0.82)
    return out


@pix("fisheye", "Rybie oko", "optics")
def _fisheye(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H)
    dx, dy = (x - 0.5) * 2, (y - 0.5) * 2 * c.H / c.W
    r2 = dx * dx + dy * dy
    k = 0.26 * c.strength
    s = (1 + k * r2) / (1 + k * max(1.0, (c.H / c.W) ** 2) * 1.02)
    return T.remap(f, dx * (s - 1) * c.W / 2, dy * (s - 1) * c.W / 2)


@pix("radial_blur", "Rozmycie od środka", "optics")
def _radial_blur(f: Frame, t: float, c: FxCtx) -> Frame:
    w, h = c.W // 2, c.H // 2
    src = cv2.resize(f, (w, h), interpolation=cv2.INTER_AREA)
    acc = np.zeros((h, w, 3), np.float32)
    n = 10
    for i in range(n):
        cv2.accumulate(T.warp(src, T.matrix(w, h, 1 + 0.17 * c.strength * i / n)), acc)
    b = cv2.resize(cv2.convertScaleAbs(acc, alpha=1 / n), (c.W, c.H), interpolation=cv2.INTER_LINEAR)
    x, y = T.uv(c.W, c.H, 8)
    return T.mask_mix(f, b, ez_smooth(np.hypot(x - 0.5, (y - 0.48) * c.H / c.W), 0.16, 0.5))


@pix("tilt_shift", "Miniatura (tilt-shift)", "optics")
def _tilt_shift(f: Frame, t: float, c: FxCtx) -> Frame:
    _, y = T.uv(c.W, c.H, 8)
    m = ez_smooth(np.abs(y - 0.5), 0.12, 0.34)
    return T.mask_mix(f, T.soft(f, 15 * c.strength, _tctx(c)), m)


@pix("prism", "Pryzmat", "optics")
def _prism(f: Frame, t: float, c: FxCtx) -> Frame:
    out = f
    for ang, a in ((0, 0.3), (2.1, 0.24), (4.2, 0.2)):
        d = 0.11 * c.W * c.strength
        g = T.warp(f, T.matrix(c.W, c.H, 1.06, 0, d * math.cos(ang + t * 0.5), d * math.sin(ang + t * 0.5)))
        tint = np.array([1.1, 0.85, 1.0]) if ang == 0 else np.array([0.85, 1.1, 1.05]) if ang < 3 else np.array([1.0, 0.95, 1.2])
        g = cv2.transform(g, np.diag(tint).astype(np.float32))
        x, y = T.uv(c.W, c.H, 8)
        m = ez_smooth(np.hypot(x - 0.5, (y - 0.48) * c.H / c.W), 0.2, 0.55) * a * 2
        out = T.mask_mix(out, g, np.clip(m, 0, 1))
    return out


@pix("duotone", "Dwa kolory marki", "optics")
def _duotone(f: Frame, t: float, c: FxCtx) -> Frame:
    g = cv2.cvtColor(f, cv2.COLOR_RGB2GRAY)
    lo, hi = np.asarray(c.c1, np.float32) * 0.35, np.asarray(c.c2, np.float32) * 0.35 + 255 * 0.65
    u = (np.arange(256, dtype=np.float32) / 255)[:, None]
    mid = np.asarray(c.c1, np.float32)
    ramp = np.where(u < 0.5, lo + (mid - lo) * u * 2, mid + (hi - mid) * (u * 2 - 1))
    lut = np.clip(ramp, 0, 255).astype(np.uint8)
    return T.mix(f, cv2.LUT(cv2.cvtColor(g, cv2.COLOR_GRAY2RGB), lut[None].transpose(1, 0, 2)), min(1.0, 0.95 * c.strength))


@pix("dream", "Senny (Orton)", "optics")
def _dream(f: Frame, t: float, c: FxCtx) -> Frame:
    b = T.soft(f, 18, _tctx(c))
    return T.mix(f, T.add_light(T.gain(f, 0.82), T.gain(b, 0.62)), min(1.0, 0.85 * c.strength))


@pix("color_pulse", "Pulsujące światło marki", "optics")
def _color_pulse(f: Frame, t: float, c: FxCtx) -> Frame:
    x, y = T.uv(c.W, c.H, 12)
    u = 0.5 + 0.5 * np.sin(t * 2.2 + x * 2.5 + y * 1.5)
    L = np.asarray(c.c1, np.float32) * u[..., None] + np.asarray(c.c2, np.float32) * (1 - u[..., None])
    edge = ez_smooth(np.hypot(x - 0.5, (y - 0.5) * 1.1), 0.22, 0.7)
    return T.add_light(f, np.clip(L * edge[..., None] * 0.72 * c.strength, 0, 255).astype(np.uint8))


# --------------------------------------------------------------------------- cząsteczki


def _particles(c: FxCtx, n: int, salt: int) -> list[tuple[float, float, float, float, float]]:
    r = random.Random(c.seed * 13 + salt)
    return [(r.random(), r.random(), r.random(), r.random(), r.random()) for _ in range(n)]


@lru_cache(maxsize=128)
def _disc(rad: int, kind: str) -> np.ndarray:
    """Miękkie stemple światła (float 0-1)."""
    n = max(2, rad) * 2 + 5
    ax = np.arange(n, dtype=np.float32) - (n - 1) / 2
    d = np.hypot(*np.meshgrid(ax, ax)) / max(1, rad)
    if kind == "bokeh":
        return np.clip((1.02 - d) * rad * 0.5, 0, 1) * (0.5 + 0.5 * np.clip(d, 0, 1) ** 4)
    if kind == "star":
        u, v = np.abs(np.meshgrid(ax, ax)) / max(1, rad)
        return np.clip(np.exp(-d * 5) * 1.2 + np.exp(-u * 26) * np.exp(-v * 3.4) + np.exp(-v * 26) * np.exp(-u * 3.4), 0, 1) * np.clip(1.25 - d, 0, 1)
    return np.exp(-d * d * 3.2)


def _stamp(L: np.ndarray, st: np.ndarray, x: float, y: float, col: tuple[float, float, float] | np.ndarray, a: float) -> None:
    n = st.shape[0]
    x0, y0 = int(round(x - n / 2)), int(round(y - n / 2))
    xa, ya, xb, yb = max(0, x0), max(0, y0), min(L.shape[1], x0 + n), min(L.shape[0], y0 + n)
    if xb > xa and yb > ya and a > 0.01:
        L[ya:yb, xa:xb] += st[ya - y0:yb - y0, xa - x0:xb - x0, None] * (np.asarray(col, np.float32) * a)


def _light(f: Frame, L: np.ndarray) -> Frame:
    return T.add_light(f, np.clip(L, 0, 255).astype(np.uint8))


@pix("bokeh", "Bokeh", "particles")
def _bokeh(f: Frame, t: float, c: FxCtx) -> Frame:
    w, h = c.W // 3, c.H // 3
    L = np.zeros((h, w, 3), np.float32)
    pal = [(255, 205, 130), (255, 160, 90), (255, 235, 205), c.c2]
    for a, b, q, s, v in _particles(c, int(26 * c.strength), 1):
        x = (a + math.sin(t * 0.4 + q * 6) * 0.03) * w
        y = ((b - t * (0.015 + 0.04 * s)) % 1.15 - 0.07) * h
        _stamp(L, _disc(max(2, int((14 + 62 * q * q) * c.k / 3 * 1.4)), "bokeh"), x, y, pal[int(v * 4) % 4], 0.5 * (0.5 + 0.5 * math.sin(t * (0.8 + s) + v * 9)))
    return _light(f, L)


@pix("sparkles", "Iskierki", "particles")
def _sparkles(f: Frame, t: float, c: FxCtx) -> Frame:
    w, h = c.W // 2, c.H // 2
    L = np.zeros((h, w, 3), np.float32)
    for a, b, q, s, v in _particles(c, int(34 * c.strength), 2):
        ph = (t * (0.55 + 0.6 * s) + v) % 1
        r = random.Random(int(a * 1e6) + int(t * (0.55 + 0.6 * s) + v))
        tw = math.sin(math.pi * ph) ** 3
        _stamp(L, _disc(max(3, int((16 + 40 * q) * c.k / 2 * 1.5)), "star"), r.random() * w, r.random() * h, (255, 244, 220), tw * 1.1)
    return _light(f, L)


@pix("snow", "Śnieg", "particles")
def _snow(f: Frame, t: float, c: FxCtx) -> Frame:
    w, h = c.W // 2, c.H // 2
    L = np.zeros((h, w, 3), np.float32)
    for a, b, q, s, v in _particles(c, int(120 * c.strength), 3):
        d = 0.35 + 0.65 * q  # głębia: bliższe płatki większe, szybsze, rozmyte
        y = (b + t * (0.1 + 0.24 * d)) % 1.1 - 0.05
        x = (a + math.sin(t * (0.6 + s) + v * 7) * 0.035 + t * 0.02) % 1.04 - 0.02
        _stamp(L, _disc(max(1, int((3 + 13 * d ** 3) * c.k / 2 * 1.6)), "soft"), x * w, y * h, (235, 242, 255), 0.95 - 0.45 * d)
    return _light(f, L)


@pix("rain", "Deszcz", "particles")
def _rain(f: Frame, t: float, c: FxCtx) -> Frame:
    L = np.zeros((c.H // 2, c.W // 2), np.uint8)
    h, w = L.shape
    for a, b, q, s, v in _particles(c, int(130 * c.strength), 4):
        y = (b + t * (1.6 + 1.2 * q)) % 1.2 - 0.1
        x = (a - y * 0.08) % 1.0
        ln = (40 + 90 * q) * c.k / 2
        cv2.line(L, (int(x * w), int(y * h)), (int(x * w - ln * 0.13), int(y * h + ln)), int(55 + 80 * q), 1, cv2.LINE_AA)
    return T.add_light(T.gain(f, 0.9), cv2.cvtColor(cv2.blur(L, (1, 5)), cv2.COLOR_GRAY2RGB))


@pix("fireflies", "Świetliki", "particles")
def _fireflies(f: Frame, t: float, c: FxCtx) -> Frame:
    w, h = c.W // 3, c.H // 3
    L = np.zeros((h, w, 3), np.float32)
    for a, b, q, s, v in _particles(c, int(30 * c.strength), 5):
        x = a + 0.07 * math.sin(t * (0.5 + s) + q * 9) + 0.03 * math.sin(t * 1.7 + v * 9)
        y = (b - t * 0.03 * (0.4 + s)) % 1.0 + 0.04 * math.cos(t * (0.6 + q) + a * 9)
        tw = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * (1.5 + 2 * q) + v * 8)) ** 2
        _stamp(L, _disc(max(2, int((11 + 14 * q) * c.k / 3 * 2)), "soft"), x * w, y * h, (255, 196, 88), tw)
        _stamp(L, _disc(max(1, int(4 * c.k / 3 * 2)), "soft"), x * w, y * h, (255, 245, 210), tw)
    return _light(f, L)


@pix("embers", "Iskry ognia", "particles")
def _embers(f: Frame, t: float, c: FxCtx) -> Frame:
    L = np.zeros((c.H // 2, c.W // 2, 3), np.uint8)
    h, w = L.shape[:2]
    for a, b, q, s, v in _particles(c, int(60 * c.strength), 6):
        life = (t * (0.35 + 0.4 * s) + v) % 1
        y = 1.04 - life * (0.7 + 0.5 * q)
        x = a + 0.09 * math.sin(life * 7 + q * 9) + 0.04 * life
        col = (255, int(170 * (1 - life) + 60), int(60 * (1 - life)))
        al = (1 - life) * min(1, life * 8)
        ln = 5 * c.k * (0.5 + q)
        cv2.line(L, (int(x * w), int(y * h)), (int(x * w + ln * math.sin(life * 7)), int(y * h + ln)), tuple(int(v2 * al) for v2 in col), max(1, int(2.2 * c.k * (0.5 + q))), cv2.LINE_AA)
    glow = cv2.GaussianBlur(L, (0, 0), 4 * max(0.4, c.k))
    return T.add_light(f, cv2.add(L, cv2.convertScaleAbs(glow, alpha=2.0)))


@pix("confetti", "Konfetti", "particles", ("hit", 0.3))
def _confetti(f: Frame, t: float, c: FxCtx) -> Frame:
    out = f.copy()
    pal = [c.c1, c.c2, (255, 255, 255), (255, 92, 122), (64, 214, 180)]
    for i, (a, b, q, s, v) in enumerate(_particles(c, int(95 * c.strength), 7)):
        side = -1 if i % 2 else 1  # dwa wystrzały z dołu, potem opadanie
        tt = t - v * 0.16
        if tt < 0:
            continue
        drag = 1 - math.exp(-tt * 2.4)
        x = (0.5 - side * 0.56) + side * (0.25 + 0.75 * a) * drag * 0.95 + 0.03 * math.sin(tt * (2 + 3 * s) + q * 6)
        y = 0.92 - (0.5 + 0.62 * b) * drag + 0.085 * tt * tt * (0.7 + 0.6 * q) + 0.05 * tt
        if y > 1.06:
            continue
        sz = (11 + 13 * q) * c.k
        th, fl = tt * (3 + 5 * s) + v * 6, abs(math.cos(tt * (4 + 5 * q) + a * 6))
        R = np.array([[math.cos(th), -math.sin(th)], [math.sin(th), math.cos(th)]])
        pts = np.array([[-1, -0.6 * fl], [1, -0.6 * fl], [1, 0.6 * fl], [-1, 0.6 * fl]]) * sz @ R.T + [x * c.W, y * c.H]
        lit = 0.72 + 0.28 * fl
        cv2.fillConvexPoly(out, np.round(pts * 16).astype(np.int32), tuple(int(u * lit) for u in pal[int(v * 5) % 5]), cv2.LINE_AA, 4)
    return out


# --------------------------------------------------------------------------- pomocnicze


def ez_smooth(x: np.ndarray, a: float, b: float) -> np.ndarray:
    u = np.clip((x - a) / (b - a), 0, 1)
    return u * u * (3 - 2 * u)


def _tctx(c: FxCtx) -> T.Ctx:
    return T.Ctx(c.W, c.H, c.k, 0.1, c.seed, c.c1, c.c2)


def _gray(f: Frame) -> Frame:
    return cv2.cvtColor(cv2.cvtColor(f, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)


def _mul(f: Frame, m: np.ndarray) -> Frame:
    """Mnożenie obrazu przez maskę jasności (dowolna rozdzielczość, 0-1.2)."""
    if m.shape[:2] != f.shape[:2]:
        m = cv2.resize(m.astype(np.float32), (f.shape[1], f.shape[0]), interpolation=cv2.INTER_LINEAR)
    q = np.clip(m * 200 + 0.5, 0, 255).astype(np.uint8)
    return cv2.multiply(f, cv2.cvtColor(q, cv2.COLOR_GRAY2RGB), scale=1 / 200)


@lru_cache(maxsize=8)
def _vignette(w: int, h: int, s: float) -> np.ndarray:
    x, y = T.uv(w, h, 8)
    d = np.hypot((x - 0.5) * 1.15, y - 0.5)
    return 1 - ez_smooth(d, 0.28, 0.8) * s


@lru_cache(maxsize=4)
def _scan(h: int, w: int, period: int, depth: float) -> np.ndarray:
    v = 1 - depth * (0.5 + 0.5 * np.cos(np.arange(h) * 2 * math.pi / period))
    return np.repeat(v.astype(np.float32)[:, None], w, 1)


@lru_cache(maxsize=12)
def grain_plates(w: int, h: int, size: float) -> tuple[np.ndarray, ...]:
    """Zestaw gotowych płytek ziarna (losowanie w każdej klatce byłoby wolne)."""
    r = np.random.default_rng(7)
    out = []
    for _ in range(6):
        g = r.normal(0, 1, (max(2, int(h / size)) + 8, max(2, int(w / size)) + 8)).astype(np.float32)
        g = cv2.GaussianBlur(g, (0, 0), 0.6)
        g /= g.std()
        out.append(cv2.resize(g, (w + 64, h + 64), interpolation=cv2.INTER_LINEAR))
    return tuple(out)


def _grain(c: FxCtx, q: int, amp: float, size: float) -> np.ndarray:
    return grain(c.W, c.H, q + c.seed, amp, max(1.0, size * max(0.5, c.k)))


def grain(w: int, h: int, q: int, amp: float, size: float) -> np.ndarray:
    p = grain_plates(w, h, size)
    r = random.Random(q * 7919)
    ox, oy = r.randrange(0, 64), r.randrange(0, 64)
    g = p[q % len(p)][oy:oy + h, ox:ox + w]
    v = np.clip(g * max(0.0, amp), -127, 127).astype(np.int8)
    return cv2.merge([v, v, v])


def options() -> list[dict[str, str]]:
    return [{"key": k, "label": e.label, "group": g} for g in GROUPS for k, e in REGISTRY.items() if e.group == g]
