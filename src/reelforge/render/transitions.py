"""Przejścia między ujęciami - własny silnik zamiast gotowych filtrów.

Każde przejście to funkcja (klatka A, klatka B, postęp 0-1) -> klatka. Wspólne zasady:
- ruch po krzywych (powolny start, gwałtowny środek, miękkie lądowanie), nigdy liniowo,
- rozmycie ruchu wynika z prędkości w danej klatce (jak prawdziwa migawka 180°),
- brzegi ruchomych obrazów są lustrzane, więc nigdy nie widać czarnych krawędzi.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

import cv2
import numpy as np

from . import easing as ez

Frame = np.ndarray
Field = np.ndarray


@dataclass(frozen=True)
class Ctx:
    W: int
    H: int
    k: float  # skala względem 1080 px
    dt: float  # postęp na jedną klatkę (do rozmycia ruchu)
    seed: int
    c1: tuple[int, int, int]
    c2: tuple[int, int, int]


Fn = Callable[[Frame, Frame, float, Ctx], Frame]


@dataclass(frozen=True)
class Transition:
    fn: Fn
    label: str
    group: str
    duration: float
    sfx: tuple[str, float] | None = None


GROUPS = {
    "cuts": "Cięcia", "camera": "Ruch kamery", "light": "Światło i film", "digital": "Cyfrowe", "shape": "Kształty i maski",
    "space": "3D", "liquid": "Płynne", "classic": "Klasyczne",
}
REGISTRY: dict[str, Transition] = {}


def reg(name: str, label: str, group: str, duration: float, sfx: tuple[str, float] | None = None) -> Callable[[Fn], Fn]:
    def wrap(fn: Fn) -> Fn:
        REGISTRY[name] = Transition(fn, label, group, duration, sfx)
        return fn
    return wrap


# --------------------------------------------------------------------------- narzędzia


def mix(a: Frame, b: Frame, t: float) -> Frame:
    t = ez.clamp(t)
    return a if t <= 0 else b if t >= 1 else cv2.addWeighted(a, 1 - t, b, t, 0)


def mask_mix(a: Frame, b: Frame, m: Field) -> Frame:
    """m (0-1, dowolna rozdzielczość): 0 = A, 1 = B."""
    h, w = a.shape[:2]
    if m.shape != (h, w):
        m = cv2.resize(m, (w, h), interpolation=cv2.INTER_LINEAR)
    m = m.astype(np.float32, copy=False)
    return cv2.blendLinear(a, b, 1 - m, m)


def add_light(img: Frame, light: np.ndarray) -> Frame:
    """Światło dodawane jak na kliszy (screen) - rozjaśnia, ale nie wypala wszystkiego na biało."""
    if light.shape[:2] != img.shape[:2]:
        light = cv2.resize(light, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    L = light if light.dtype == np.uint8 else np.clip(light, 0, 255).astype(np.uint8)
    inv = cv2.multiply(cv2.bitwise_not(img), cv2.bitwise_not(L), scale=1 / 255)
    return cv2.bitwise_not(inv)


def gain(img: Frame, g: float, add: float = 0.0) -> Frame:
    return cv2.convertScaleAbs(img, alpha=g, beta=add)


def matrix(W: int, H: int, zoom: float = 1.0, rot: float = 0.0, dx: float = 0.0, dy: float = 0.0, sy: float | None = None) -> np.ndarray:
    a = math.radians(rot)
    ca, sa = math.cos(a), math.sin(a)
    zx, zy = zoom, zoom if sy is None else sy
    cx, cy = (W - 1) / 2, (H - 1) / 2
    m = np.array([[zx * ca, -zy * sa, 0], [zx * sa, zy * ca, 0]], np.float32)
    m[0, 2] = cx + dx - m[0, 0] * cx - m[0, 1] * cy
    m[1, 2] = cy + dy - m[1, 0] * cx - m[1, 1] * cy
    return m


def warp(img: Frame, m: np.ndarray, size: tuple[int, int] | None = None) -> Frame:
    h, w = img.shape[:2]
    return cv2.warpAffine(img, m, size or (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def moving(img: Frame, pose: Callable[[float], dict[str, float]], p: float, c: Ctx, shutter: float = 0.9) -> Frame:
    """Obraz w ruchu (zoom/obrót/przesunięcie) z rozmyciem zależnym od prędkości w tej klatce."""
    W, H = c.W, c.H
    m0, m1 = matrix(W, H, **pose(p - c.dt * shutter / 2)), matrix(W, H, **pose(p + c.dt * shutter / 2))
    corners = np.array([[0, 0, 1], [W, 0, 1], [0, H, 1], [W, H, 1]], np.float32).T
    travel = float(np.abs((m1 - m0) @ corners).max()) / c.k
    if travel < 5:
        return warp(img, matrix(W, H, **pose(p)))
    n = int(min(16, max(4, travel / 13)))
    s = 0.5 if travel > 26 else 1.0  # rozmyty kadr liczymy w połowie rozdzielczości - bez widocznej różnicy
    w, h = int(W * s), int(H * s)
    src = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA) if s < 1 else img
    acc = np.zeros((h, w, 3), np.float32)
    for i in range(n):
        m = matrix(W, H, **pose(p + c.dt * shutter * ((i + 0.5) / n - 0.5))).copy()
        m[:, 2] *= s
        cv2.accumulate(warp(src, m), acc)
    out = cv2.convertScaleAbs(acc, alpha=1 / n)
    return cv2.resize(out, (W, H), interpolation=cv2.INTER_CUBIC) if s < 1 else out


def box(img: Frame, kx: float, ky: float) -> Frame:
    kx, ky = int(kx) | 1, int(ky) | 1
    if kx < 3 and ky < 3:
        return img
    return cv2.blur(img, (max(1, kx), max(1, ky)), borderType=cv2.BORDER_REFLECT_101)


def soft(img: Frame, sigma: float, c: Ctx) -> Frame:
    """Duże rozmycie liczone w małej skali."""
    sigma *= c.k
    if sigma < 0.6:
        return img
    s = min(1.0, 2.2 / sigma)
    if s > 0.6:
        return cv2.GaussianBlur(img, (0, 0), sigma)
    w, h = max(4, int(c.W * s)), max(4, int(c.H * s))
    small = cv2.GaussianBlur(cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA), (0, 0), sigma * s)
    return cv2.resize(small, (c.W, c.H), interpolation=cv2.INTER_CUBIC)


def remap(img: Frame, dx: Field, dy: Field) -> Frame:
    """Przesunięcie pikseli polem (w pikselach pełnej klatki, pole może być w małej skali)."""
    h, w = img.shape[:2]
    gx, gy = _grid(w, h)
    if dx.shape != (h, w):
        dx, dy = (cv2.resize(d.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR) for d in (dx, dy))
    return cv2.remap(img, gx + dx, gy + dy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


@lru_cache(maxsize=4)
def _grid(w: int, h: int) -> tuple[Field, Field]:
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return gx, gy


@lru_cache(maxsize=8)
def uv(w: int, h: int, div: int = 4) -> tuple[Field, Field]:
    """Współrzędne 0-1 w małej siatce."""
    sw, sh = max(8, w // div), max(8, h // div)
    x, y = np.meshgrid((np.arange(sw, dtype=np.float32) + 0.5) / sw, (np.arange(sh, dtype=np.float32) + 0.5) / sh)
    return x, y


@lru_cache(maxsize=32)
def noise(w: int, h: int, seed: int, cells: int = 5, octaves: int = 4) -> Field:
    """Miękki szum fraktalny 0-1 (chmury, atrament, ogień)."""
    r = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, total = 1.0, 0.0
    asp = h / w
    for o in range(octaves):
        n = cells * 2 ** o
        g = r.random((max(2, round(n * asp)) + 1, n + 1)).astype(np.float32)
        out += cv2.resize(g, (w, h), interpolation=cv2.INTER_CUBIC) * amp
        total += amp
        amp *= 0.5
    out /= total
    return rank(out)


def rank(f: Field) -> Field:
    """Wyrównuje rozkład pola do 0-1, żeby odsłanianie szło w równym tempie."""
    qs = np.quantile(f, np.linspace(0, 1, 65))
    qs += np.arange(65) * 1e-7
    return np.interp(f, qs, np.linspace(0, 1, 65)).astype(np.float32)


def edge(f: Field, p: float, softness: float) -> Field:
    """Maska B: pole f mówi, w jakim momencie (0-1) dany punkt się odsłania."""
    x = np.clip((p * (1 + softness) - f) / softness, 0, 1)
    return x * x * (3 - 2 * x)


@lru_cache(maxsize=48)
def field(kind: str, w: int, h: int, seed: int = 0) -> Field:
    x, y = uv(w, h)
    asp = h / w
    if kind == "left":  # nowe ujęcie wchodzi z prawej, krawędź jedzie w lewo
        return 1 - x
    if kind == "right":
        return x
    if kind == "up":
        return 1 - y
    if kind == "down":
        return y
    if kind == "diagtl":
        return 1 - (x + y) / 2
    if kind == "diagbr":
        return (x + y) / 2
    if kind == "circle":
        d = np.hypot(x - 0.5, (y - 0.5) * asp)
        return d / d.max()
    if kind == "clock":
        return (np.arctan2(x - 0.5, -(y - 0.5) * asp) / (2 * math.pi)) % 1.0
    if kind == "heart":
        u, v = (x - 0.5) * 2.1, -(y - 0.5) * asp * 2.1 + 0.16
        q = np.cbrt(u * u * v * v * v)
        r = np.sqrt(np.maximum(u * u + v * v - q, 0))
        return r / r.max()
    if kind == "star":
        u, v = x - 0.5, (y - 0.5) * asp
        ang = np.arctan2(u, -v)
        seg = 2 * math.pi / 5
        a = np.abs((ang + seg / 2) % seg - seg / 2)
        r = np.hypot(u, v) * (np.cos(a) * 1.0 + np.sin(a) * 1.35)
        return r / r.max()
    if kind == "blinds_h":
        return np.clip((y * 9) % 1 * 0.72 + y * 0.28, 0, 1)
    if kind == "blinds_v":
        return np.clip((x * 7) % 1 * 0.72 + x * 0.28, 0, 1)
    if kind == "tiles":
        n = 6
        r = np.random.default_rng(seed)
        m = round(n * asp)
        g = r.random((m, n)).astype(np.float32) * 0.55 + np.linspace(0, 0.45, m, dtype=np.float32)[:, None]
        return cv2.resize(g, (x.shape[1], x.shape[0]), interpolation=cv2.INTER_NEAREST)
    if kind == "ink":
        n = noise(x.shape[1], x.shape[0], seed + 3, 4, 5)
        d = np.hypot(x - 0.5, (y - 0.5) * asp)
        return rank(d / d.max() * 0.85 + n * 0.6)
    if kind == "smoke":
        return rank(noise(x.shape[1], x.shape[0], seed + 11, 3, 5) * 0.8 + (1 - y) * 0.5)
    if kind == "burn":
        return rank(noise(x.shape[1], x.shape[0], seed + 5, 4, 6) * 0.75 + np.abs(x - 0.35) * 0.5)
    if kind == "brush":
        rows = 5
        r = np.random.default_rng(seed + 2)
        wob = noise(x.shape[1], x.shape[0], seed + 8, 7, 4) - 0.5
        yy = np.clip(y + wob * 0.05 + (x - 0.5) * 0.05, 0, 0.999) * rows
        row = yy.astype(int)
        u = np.where(row % 2 == 0, x, 1 - x)
        streak = cv2.resize(r.random((x.shape[0], 1)).astype(np.float32), (x.shape[1], x.shape[0]))
        return np.clip((row + u * 0.92 + streak * 0.16) / (rows + 0.1), 0, 1).astype(np.float32)
    if kind == "zigzag":
        tri = np.abs((y * 5) % 1 * 2 - 1)
        return np.clip((1 - x) * 0.86 + tri * 0.14, 0, 1)
    raise KeyError(kind)


def fit_field(kind: str, c: Ctx) -> Field:
    return field(kind, c.W, c.H, c.seed % 7 if kind in ("ink", "smoke", "burn", "brush", "tiles") else 0)


def paste_quad(dst: Frame, img: Frame, quad: np.ndarray, shade: float = 1.0) -> None:
    """Obraz rozpięty na czworokącie (perspektywa) na tle dst."""
    h, w = img.shape[:2]
    H, W = dst.shape[:2]
    src = np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32)
    quad = quad.astype(np.float32)
    if abs(cv2.contourArea(quad)) < 60:
        return
    m = cv2.getPerspectiveTransform(src, quad)
    out = cv2.warpPerspective(img, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if shade < 0.995:
        out = gain(out, max(0.0, shade))
    mask = np.zeros((H, W), np.uint8)
    cv2.fillConvexPoly(mask, np.round(quad * 16).astype(np.int32), 255, lineType=cv2.LINE_AA, shift=4)
    m3 = cv2.cvtColor(mask, cv2.COLOR_GRAY2RGB)
    dst[:] = cv2.add(cv2.multiply(dst, cv2.bitwise_not(m3), scale=1 / 255), cv2.multiply(out, m3, scale=1 / 255))


def project(pts: np.ndarray, c: Ctx, cam: float = 1.9) -> np.ndarray:
    """Punkty 3D (środek kadru = 0, jednostka = szerokość kadru) -> piksele."""
    z = np.maximum(pts[:, 2] + cam, 0.05)
    f = cam * c.W
    return np.stack([c.W / 2 + pts[:, 0] * f / z, c.H / 2 + pts[:, 1] * f / z], -1)


def stage(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    """Tło scen 3D: przygaszone, rozmyte ujęcie."""
    return gain(soft(mix(a, b, p), 46, c), 0.26)


def split_rgb(img: Frame, dx: float, dy: float = 0.0) -> Frame:
    d = int(round(dx)), int(round(dy))
    if d == (0, 0):
        return img
    out = img.copy()
    for ch, s in ((0, 1), (2, -1)):
        out[..., ch] = np.roll(img[..., ch], (d[1] * s, d[0] * s), (0, 1))
    return out


def grain(shape: tuple[int, int], seed: int, amp: float) -> np.ndarray:
    return np.random.default_rng(seed).normal(0, amp, shape).astype(np.float32)


def tape_noise(img: Frame, seed: int, amount: float, k: float) -> Frame:
    """Zakłócenia taśmy: przesunięte pasy, rozjazd koloru, szum."""
    r = random.Random(seed)
    out = split_rgb(img, 10 * k * amount)
    H = img.shape[0]
    for _ in range(int(3 + 7 * amount)):
        y = r.randrange(0, H)
        h = int(r.uniform(6, 90) * k) + 1
        out[y:y + h] = np.roll(out[y:y + h], int(r.uniform(-120, 120) * k * amount), 1)
    g = cv2.resize(grain((H // 3, img.shape[1] // 3), seed, 26 * amount), (img.shape[1], H), interpolation=cv2.INTER_NEAREST)
    return np.clip(out.astype(np.int16) + g[..., None].astype(np.int16), 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------- ruch kamery


def _pan(a: Frame, b: Frame, offs: float, vel: float, horizontal: bool, sign: int, blur: float) -> Frame:
    """Panorama [A|B]: offs 0-1 = ile drogi za nami, vel = przesunięcie w tej klatce (ułamek kadru)."""
    n = a.shape[1 if horizontal else 0]
    o = int(round(ez.clamp(offs) * n))
    first, second = (a, b) if sign > 0 else (b, a)
    cut = o if sign > 0 else n - o
    if cut <= 0:
        out = first
    elif cut >= n:
        out = second
    elif horizontal:
        out = np.concatenate([first[:, cut:], second[:, :cut]], 1)
    else:
        out = np.concatenate([first[cut:], second[:cut]], 0)
    k = abs(vel) * n * blur
    return box(box(out, k * 0.6, 1), k * 0.5, 1) if horizontal else box(box(out, 1, k * 0.6), 1, k * 0.5)


def _whip(horizontal: bool, sign: int) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        e = ez.in_out_expo
        v = e(p + c.dt / 2) - e(p - c.dt / 2)
        return _pan(a, b, e(p), max(v, 0.16 * math.sin(math.pi * p) ** 2), horizontal, sign, 1.15)
    return fn


def _slide(horizontal: bool, sign: int, curve: Callable[[float], float], blur: float) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        return _pan(a, b, curve(p), curve(p + c.dt / 2) - curve(p - c.dt / 2), horizontal, sign, blur)
    return fn


for _n, _l, _h, _s in (("left", "w lewo", True, 1), ("right", "w prawo", True, -1), ("up", "w górę", False, 1), ("down", "w dół", False, -1)):
    reg(f"whip_{_n}", f"Przerzut kamery {_l}", "camera", 0.3, ("whoosh", 0.75))(_whip(_h, _s))
    reg(f"slide{_n}", f"Przesunięcie {_l}", "classic", 0.45, ("whoosh", 0.4))(_slide(_h, _s, ez.in_out_cubic, 0.7))


def _elastic(horizontal: bool, sign: int) -> Fn:
    def curve(t: float) -> float:
        return ez.spring(ez.clamp(t), 6.0, 9.0)

    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        o = curve(p)
        v = curve(p + c.dt / 2) - curve(p - c.dt / 2)
        n = c.W if horizontal else c.H
        base = _pan(a, b, min(o, 1.0), v, horizontal, sign, 0.8)
        if o > 1:  # przestrzelenie: obraz odbija się i wraca
            d = -(o - 1) * n * sign
            return warp(b, matrix(c.W, c.H, 1.0, 0, d if horizontal else 0, 0 if horizontal else d))
        return base
    return fn


reg("elastic_left", "Sprężyste pchnięcie w lewo", "camera", 0.6, ("whoosh", 0.55))(_elastic(True, 1))
reg("elastic_up", "Sprężyste pchnięcie w górę", "camera", 0.6, ("whoosh", 0.55))(_elastic(False, 1))


def _two_phase(pa: Callable[[float], dict[str, float]], pb: Callable[[float], dict[str, float]], seam: float = 0.5, cross: float = 0.12) -> Fn:
    """A rozpędza się do punktu cięcia, B z niego wyhamowuje - cięcie ukryte w rozmyciu."""
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        def scaled(pose: Callable[[float], dict[str, float]]) -> Callable[[float], dict[str, float]]:
            return lambda q: {n: v * c.k if n in ("dx", "dy") else v for n, v in pose(q).items()}

        lo, hi = seam - cross / 2, seam + cross / 2
        if p <= lo:
            return moving(a, scaled(pa), p, c)
        if p >= hi:
            return moving(b, scaled(pb), p, c)
        return mix(moving(a, scaled(pa), p, c), moving(b, scaled(pb), p, c), (p - lo) / cross)
    return fn


def _acc(p: float) -> float:
    """Rozpęd A (0 -> 1 do połowy przejścia)."""
    return ez.clamp(p * 2) ** 3


def _dec(p: float) -> float:
    """Wyhamowanie B (1 -> 0 od połowy)."""
    return 1 - ez.out_expo(ez.clamp(p * 2 - 1))


reg("zoom_in_blur", "Zoom do środka", "camera", 0.42, ("whoosh", 0.65))(
    _two_phase(lambda p: {"zoom": 1 + 1.6 * _acc(p)}, lambda p: {"zoom": 1 - 0.45 * _dec(p)}))
reg("zoom_out_blur", "Zoom na zewnątrz", "camera", 0.42, ("whoosh", 0.65))(
    _two_phase(lambda p: {"zoom": 1 - 0.5 * _acc(p)}, lambda p: {"zoom": 1 + 1.4 * _dec(p)}))
reg("zoomin", "Zoom z przenikaniem", "camera", 0.4, ("whoosh", 0.4))(
    _two_phase(lambda p: {"zoom": 1 + 0.9 * ez.in_cubic(p)}, lambda p: {"zoom": 1.0}, 0.6, 0.5))
reg("spin_cw", "Obrót kamery w prawo", "camera", 0.46, ("whoosh", 0.7))(
    _two_phase(lambda p: {"zoom": 1 + 0.55 * _acc(p), "rot": 85 * _acc(p)}, lambda p: {"zoom": 1 + 0.55 * _dec(p), "rot": -85 * _dec(p)}))
reg("spin_ccw", "Obrót kamery w lewo", "camera", 0.46, ("whoosh", 0.7))(
    _two_phase(lambda p: {"zoom": 1 + 0.55 * _acc(p), "rot": -85 * _acc(p)}, lambda p: {"zoom": 1 + 0.55 * _dec(p), "rot": 85 * _dec(p)}))
reg("roll_left", "Toczenie w lewo", "camera", 0.44, ("whoosh", 0.65))(
    _two_phase(lambda p: {"rot": -26 * _acc(p), "dx": -900 * _acc(p), "zoom": 1 + 0.2 * _acc(p)},
               lambda p: {"rot": 26 * _dec(p), "dx": 900 * _dec(p), "zoom": 1 + 0.2 * _dec(p)}))
reg("roll_right", "Toczenie w prawo", "camera", 0.44, ("whoosh", 0.65))(
    _two_phase(lambda p: {"rot": 26 * _acc(p), "dx": 900 * _acc(p), "zoom": 1 + 0.2 * _acc(p)},
               lambda p: {"rot": -26 * _dec(p), "dx": -900 * _dec(p), "zoom": 1 + 0.2 * _dec(p)}))
reg("stretch", "Rozciągnięcie", "liquid", 0.42, ("whoosh", 0.6))(
    _two_phase(lambda p: {"zoom": 1.0, "sy": 1 + 4.5 * _acc(p)}, lambda p: {"zoom": 1.0, "sy": 1 + 4.5 * _dec(p)}))
reg("stretch_h", "Rozciągnięcie w bok", "liquid", 0.42, ("whoosh", 0.6))(
    _two_phase(lambda p: {"zoom": 1 + 5 * _acc(p), "sy": 1.0}, lambda p: {"zoom": 1 + 5 * _dec(p), "sy": 1.0}))


@reg("diagonal", "Przerzut po skosie", "camera", 0.36, ("whoosh", 0.7))
def _diagonal(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.in_out_expo
    if p < 0.5:
        return moving(a, lambda q: {"dx": -c.W * 0.9 * e(q), "dy": -c.H * 0.9 * e(q), "zoom": 1.0}, p, c)
    return moving(b, lambda q: {"dx": c.W * 0.9 * (1 - e(q)), "dy": c.H * 0.9 * (1 - e(q)), "zoom": 1.0}, p, c)


@reg("shake_cut", "Wstrząs", "camera", 0.36, ("impact", 0.75))
def _shake_cut(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    amp = math.sin(math.pi * p) ** 0.7
    r = random.Random(c.seed)
    f1, f2 = r.uniform(5.2, 6.2), r.uniform(4.2, 5.0)
    pose = lambda q: {"zoom": 1 + 0.16 * amp, "rot": 3.2 * amp * math.sin(q * 2 * math.pi * 3.1),  # noqa: E731
                      "dx": 70 * c.k * amp * math.sin(q * 2 * math.pi * f1), "dy": 80 * c.k * amp * math.cos(q * 2 * math.pi * f2)}
    return moving(a if p < 0.45 else b, pose, p, c, 1.2)


def _parallax(sign: int) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        """Nowe ujęcie wsuwa się nad stare, które ucieka wolniej i ciemnieje (głębia)."""
        e = ez.in_out_cubic(p)
        v = ez.in_out_cubic(p + c.dt / 2) - ez.in_out_cubic(p - c.dt / 2)
        under = gain(warp(a, matrix(c.W, c.H, 1.0, 0, -sign * c.W * 0.32 * e)), 1 - 0.55 * e)
        over = box(b, v * c.W * 0.5, 1)
        x = int(round(c.W * (1 - e)))
        out = under
        if sign > 0:
            out[:, x:] = over[:, :c.W - x]
            x0, x1 = max(0, x - int(70 * c.k)), x
            if x1 > x0:
                ramp = 1 - 0.5 * np.linspace(0, 1, x1 - x0, dtype=np.float32) ** 2
                out[:, x0:x1] = (out[:, x0:x1] * ramp[None, :, None]).astype(np.uint8)
        else:
            w = c.W - x
            out[:, :w] = over[:, c.W - w:]
            x0, x1 = w, min(c.W, w + int(70 * c.k))
            if x1 > x0:
                ramp = 0.5 + 0.5 * np.linspace(0, 1, x1 - x0, dtype=np.float32) ** 0.5
                out[:, x0:x1] = (out[:, x0:x1] * ramp[None, :, None]).astype(np.uint8)
        return out
    return fn


reg("parallax_left", "Nasunięcie z głębią (lewo)", "camera", 0.6, ("whoosh", 0.35))(_parallax(1))
reg("parallax_right", "Nasunięcie z głębią (prawo)", "camera", 0.6, ("whoosh", 0.35))(_parallax(-1))


# --------------------------------------------------------------------------- światło i film


@reg("flash", "Błysk światła", "light", 0.26, ("hit", 0.6))
def _flash(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    up = ez.smooth(p / 0.35) if p < 0.35 else 1 - ez.out_cubic((p - 0.35) / 0.65)
    img = a if p < 0.38 else b
    # błysk = prześwietlenie (świecą jasne partie), nie biała plansza
    hot = soft(img, 26, c)
    return add_light(gain(img, 1 + 1.5 * up, 40 * up), gain(hot, 1.6 * up, 170 * up))


@reg("flash_zoom", "Błysk z zoomem", "light", 0.4, ("hit", 0.65))
def _flash_zoom(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    img = moving(a, lambda q: {"zoom": 1 + 0.5 * _acc(q)}, p, c) if p < 0.5 else moving(b, lambda q: {"zoom": 1 + 0.35 * _dec(q)}, p, c)
    up = math.exp(-((p - 0.5) / 0.16) ** 2)
    return add_light(img, gain(soft(img, 30, c), 1.5 * up, 120 * up))


def _leak_light(p: float, c: Ctx, strength: float = 1.0) -> np.ndarray:
    x, y = uv(c.W, c.H, 8)
    asp = c.H / c.W
    out = np.zeros((*x.shape, 3), np.float32)
    env = math.sin(math.pi * ez.clamp(p)) ** 0.8 * strength
    r = random.Random(c.seed)
    for col, r0, sp, w in (((255, 120, 30), 0.5, 1.5, 1.0), ((255, 50, 70), 0.38, 1.15, 0.75), ((255, 205, 120), 0.3, 1.9, 0.9), (c.c2, 0.28, 0.9, 0.45)):
        cy = r.uniform(0.1, 0.9)
        cx = -0.35 + sp * p + r.uniform(-0.1, 0.1)
        d = ((x - cx) / r0) ** 2 + ((y - cy) * asp / (r0 * 2.4)) ** 2
        out += np.exp(-d * 1.6)[..., None] * np.asarray(col, np.float32) * w
    return np.clip(out * env * 1.15, 0, 255).astype(np.uint8)


@reg("leak", "Wyciek światła (klisza)", "light", 0.7, ("swell", 0.45))
def _leak(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    return add_light(mix(a, b, ez.smooth((p - 0.3) / 0.4)), _leak_light(p, c))


@reg("film_burn", "Przepalona klisza", "light", 0.6, ("swell", 0.5))
def _film_burn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    f = fit_field("burn", c)
    m = edge(f, p, 0.16)
    band = np.clip(1 - np.abs(p * 1.16 - f - 0.04) / 0.17, 0, 1)
    glow = cv2.GaussianBlur(band, (0, 0), 9 * max(0.3, c.k))
    fire = np.stack([glow * 300 + band ** 2 * 170, glow ** 1.5 * 190 + band ** 4 * 200, band ** 5 * 190], -1) * math.sin(math.pi * min(1, p * 1.02)) ** 0.35
    return add_light(mask_mix(a, b, m), np.clip(fire, 0, 255).astype(np.uint8))


@reg("light_sweep", "Smuga światła", "light", 0.55, ("swell", 0.4))
def _light_sweep(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    x, y = uv(c.W, c.H)
    f = (x + y * 0.35) / 1.35
    e = ez.in_out_cubic(p)
    m = edge(f, e, 0.09)
    d = (e * 1.09 - f - 0.045)
    line = np.exp(-(d / 0.05) ** 2) * 255 + np.exp(-(d / 0.19) ** 2) * 120
    col = np.asarray([1.0, 0.93, 0.82], np.float32)
    return add_light(mask_mix(a, b, m), np.clip(line[..., None] * col * min(1, 5 * p, 5 * (1 - p)), 0, 255).astype(np.uint8))


@reg("glow_dissolve", "Rozświetlone przenikanie", "light", 0.6, ("swell", 0.35))
def _glow_dissolve(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    img = mix(a, b, ez.smooth(p))
    w = math.sin(math.pi * p)
    return add_light(img, gain(soft(img, 40, c), 1.1 * w))


@reg("strobe", "Stroboskop", "light", 0.36, ("hit", 0.5))
def _strobe(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    q = int(p * 6)
    img = a if q in (0, 2) else b
    return gain(img, 1.7, 60) if q in (1, 3) else img


@reg("dip", "Wyciemnienie (nowy rozdział)", "light", 0.5, ("swell", 0.4))
def _dip(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    return gain(a, 1 - ez.smooth(p / 0.5)) if p < 0.5 else gain(b, ez.smooth((p - 0.5) / 0.5))


# --------------------------------------------------------------------------- cyfrowe


@reg("glitch", "Glitch RGB", "digital", 0.24, ("glitch", 0.55))
def _glitch(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    q = int(p / max(c.dt, 0.02))
    r = random.Random(c.seed * 31 + q)
    amp = math.sin(math.pi * ez.clamp(p)) ** 0.5
    img = (a if r.random() > p else b).copy()
    other = b if p < 0.5 else a
    for _ in range(int(4 + 9 * amp)):
        y, h = r.randrange(0, c.H), int(r.uniform(12, 150) * c.k)
        src = other if r.random() < 0.35 else img
        img[y:y + h] = np.roll(src[y:y + h], int(r.uniform(-0.28, 0.28) * c.W * amp), 1)
    for _ in range(int(4 * amp)):
        bw, bh = int(r.uniform(60, 330) * c.k), int(r.uniform(14, 90) * c.k)
        x, y = r.randrange(0, max(1, c.W - bw)), r.randrange(0, max(1, c.H - bh))
        img[y:y + bh, x:x + bw] = cv2.bitwise_not(img[y:y + bh, x:x + bw]) if r.random() < 0.4 else np.roll(img[y:y + bh, x:x + bw], 1, 2)
    return split_rgb(img, r.uniform(14, 42) * c.k * amp, r.uniform(-8, 8) * c.k * amp)


@reg("rgb_slices", "Rozjechane kanały", "digital", 0.34, ("glitch", 0.5))
def _rgb_slices(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    out = np.empty_like(a)
    for ch, d in ((0, 0.0), (1, 0.14), (2, 0.28)):  # każdy kanał przejeżdża chwilę później
        q = ez.in_out_expo(ez.clamp((p - d * 0.7) / 0.8))
        n = int(round(q * c.W))
        out[..., ch] = np.concatenate([a[:, n:, ch], b[:, :n, ch]], 1) if n else a[..., ch]
    return out


@reg("vhs", "Przewijanie VHS", "digital", 0.4, ("glitch", 0.45))
def _vhs(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.in_out_cubic(p)
    amp = math.sin(math.pi * p) ** 0.6
    img = _pan(a, b, e, 0.05 * amp, False, 1, 1.0)
    return tape_noise(img, c.seed * 17 + int(p / max(c.dt, 0.02)), amp, c.k)


@reg("tv_off", "Wyłączenie telewizora", "digital", 0.46, ("glitch", 0.5))
def _tv_off(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    q = p / 0.5 if p < 0.5 else (1 - p) / 0.5
    img = a if p < 0.5 else b
    q = ez.clamp(q)
    sy = max(0.004, 1 - ez.in_cubic(min(1, q / 0.62)))
    sx = max(0.01, 1 - ez.in_cubic(ez.clamp((q - 0.62) / 0.38)))
    h, w = max(2, int(c.H * sy)), max(2, int(c.W * sx))
    out = np.zeros_like(a)
    sm = gain(cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA), 1 + 2.2 * q, 130 * q)
    y0, x0 = (c.H - h) // 2, (c.W - w) // 2
    out[y0:y0 + h, x0:x0 + w] = sm
    return add_light(out, soft(out, 24, c)) if q > 0.3 else out


@reg("pixelize", "Pikselizacja", "digital", 0.45, ("glitch", 0.3))
def _pixelize(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    amp = math.sin(math.pi * p)
    img = mix(a, b, ez.smooth((p - 0.35) / 0.3))
    cell = max(1, int(2 ** (amp * 6.3) * c.k))
    if cell <= 1:
        return img
    s = cv2.resize(img, (max(2, c.W // cell), max(2, c.H // cell)), interpolation=cv2.INTER_AREA)
    return cv2.resize(s, (c.W, c.H), interpolation=cv2.INTER_NEAREST)


@reg("mosaic", "Mozaika", "digital", 0.55, ("tick", 0.4))
def _mosaic(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    f = fit_field("tiles", c)
    local = np.clip((p * 1.3 - f) / 0.3, 0, 1)
    out = mask_mix(a, b, (local > 0.5).astype(np.float32))
    return add_light(out, (np.repeat((np.sin(math.pi * local) ** 3)[..., None], 3, 2) * 150).astype(np.uint8))


@reg("static", "Śnieżenie ekranu", "digital", 0.3, ("glitch", 0.45))
def _static(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    amp = math.sin(math.pi * p) ** 0.7
    g = np.random.default_rng(c.seed * 13 + int(p * 997)).integers(0, 255, (c.H // 4, c.W // 4), np.uint8)
    n = cv2.cvtColor(cv2.resize(g, (c.W, c.H), interpolation=cv2.INTER_NEAREST), cv2.COLOR_GRAY2RGB)
    return mix(split_rgb(a if p < 0.5 else b, 14 * c.k * amp), n, amp * 0.85)


@reg("datamosh", "Rozpłynięte piksele", "digital", 0.55, ("glitch", 0.45))
def _datamosh(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.in_out_cubic(p)
    sw, sh = max(9, c.W // 40), max(16, c.H // 40)
    n1, n2 = noise(sw, sh, c.seed % 9, 3, 3) - 0.5, noise(sw, sh, c.seed % 9 + 40, 3, 3) - 0.5
    up = lambda n: np.round(cv2.resize(n, (c.W // 4, c.H // 4), interpolation=cv2.INTER_NEAREST) * 9) / 9  # noqa: E731
    amp_a, amp_b = 620 * c.k * ez.in_cubic(p), 420 * c.k * (1 - ez.out_cubic(p))
    f1, f2 = up(n1), up(n2)
    return mask_mix(remap(a, f1 * amp_a, f2 * amp_a), remap(b, f1 * amp_b, f2 * amp_b), edge(up(noise(sw, sh, c.seed % 9 + 80, 4, 3)), e, 0.25))


# --------------------------------------------------------------------------- kształty i maski


def _wipe(kind: str, softness: float, curve: Callable[[float], float] = ez.in_out_cubic, invert: bool = False) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        f = fit_field(kind, c)
        return mask_mix(a, b, edge(1 - f if invert else f, curve(p), softness))
    return fn


for _n, _l in (("left", "w lewo"), ("right", "w prawo"), ("up", "w górę"), ("down", "w dół")):
    reg(f"wipe{_n}", f"Wycieranie {_l}", "shape", 0.45)(_wipe(_n, 0.012))
    reg(f"smooth{_n}", f"Miękkie wycieranie {_l}", "shape", 0.5, ("whoosh", 0.3))(_wipe(_n, 0.4))


def _iris(kind: str, zoom: bool = True) -> Fn:
    """Kształt rosnący ze środka, z cienką jasną obwódką; nowe ujęcie lekko dojeżdża."""
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        f = fit_field(kind, c)
        e = ez.in_out_cubic(p)
        bb = warp(b, matrix(c.W, c.H, 1 + 0.18 * (1 - e))) if zoom else b
        out = mask_mix(a, bb, edge(f, e, 0.02))
        ring = np.clip(1 - np.abs(e * 1.02 - f + 0.006) / 0.018, 0, 1) * min(1, 6 * (1 - p))
        return add_light(out, (np.repeat(ring[..., None], 3, 2) * 210).astype(np.uint8))
    return fn


reg("circleopen", "Okrąg ze środka", "shape", 0.5, ("whoosh", 0.35))(_iris("circle"))
reg("circleclose", "Okrąg do środka", "shape", 0.5, ("whoosh", 0.35))(_wipe("circle", 0.02, invert=True))
reg("heart", "Serce", "shape", 0.6, ("swell", 0.35))(_iris("heart"))
reg("star", "Gwiazda", "shape", 0.6, ("swell", 0.35))(_iris("star"))
reg("radial", "Zegar", "shape", 0.55)(_wipe("clock", 0.02))
reg("diagtl", "Skos w lewy górny róg", "shape", 0.5)(_wipe("diagtl", 0.015))
reg("diagbr", "Skos w prawy dolny róg", "shape", 0.5)(_wipe("diagbr", 0.015))
reg("blinds_h", "Żaluzje poziome", "shape", 0.55, ("whoosh", 0.3))(_wipe("blinds_h", 0.03))
reg("blinds_v", "Żaluzje pionowe", "shape", 0.55, ("whoosh", 0.3))(_wipe("blinds_v", 0.03))
reg("zigzag", "Zygzak", "shape", 0.5, ("whoosh", 0.35))(_wipe("zigzag", 0.01))
reg("brush", "Pędzel", "shape", 0.7, ("whoosh", 0.4))(_wipe("brush", 0.05, ez.smooth))
reg("ink", "Atrament", "liquid", 0.7, ("swell", 0.4))(_wipe("ink", 0.07))
reg("smoke", "Dym", "liquid", 0.8, ("swell", 0.4))(_wipe("smoke", 0.45, ez.smooth))


@reg("luma_fade", "Przenikanie po świetle", "light", 0.6, ("swell", 0.3))
def _luma(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    """Nowe ujęcie wyłania się najpierw w jasnych partiach starego - klasyka filmów reklamowych."""
    g = cv2.cvtColor(cv2.resize(a, (c.W // 6, c.H // 6), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY)
    f = 1 - cv2.GaussianBlur(g, (0, 0), 2.2).astype(np.float32) / 255
    return mask_mix(a, b, edge(rank(f + np.linspace(0, 1e-3, f.size, dtype=np.float32).reshape(f.shape)), ez.smooth(p), 0.4))


@reg("stripes", "Kolorowe pasy marki", "shape", 0.6, ("whoosh", 0.6))
def _stripes(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    x, y = uv(c.W, c.H, 2)
    f = np.clip((x + y * 0.3) / 1.3, 0, 1)
    out = a
    for col, d in ((c.c1, 0.0), (c.c2, 0.09), ((255, 255, 255), 0.18)):
        plate = np.empty_like(a)
        plate[:] = col
        out = mask_mix(out, plate, edge(f, ez.in_out_cubic(ez.clamp((p - d) / 0.72)), 0.006))
    return mask_mix(out, b, edge(f, ez.in_out_cubic(ez.clamp((p - 0.27) / 0.73)), 0.006))


@reg("split_slide", "Rozcięte połówki", "shape", 0.5, ("whoosh", 0.55))
def _split_slide(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.in_out_expo
    v = (e(p + c.dt / 2) - e(p - c.dt / 2))
    out = np.empty_like(a)
    h = c.H // 2
    out[:h] = _pan(a[:h], b[:h], e(p), v, True, 1, 0.8)
    out[h:] = _pan(a[h:], b[h:], e(p), v, True, -1, 0.8)
    return out


@reg("columns", "Kolumny", "shape", 0.6, ("whoosh", 0.5))
def _columns(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    out = np.empty_like(a)
    n = 5
    e = ez.in_out_cubic
    for i in range(n):
        x0, x1 = c.W * i // n, c.W * (i + 1) // n
        q = ez.clamp((p - i * 0.08) / 0.68)
        dq = c.dt / 0.68
        out[:, x0:x1] = _pan(a[:, x0:x1], b[:, x0:x1], e(q), e(q + dq / 2) - e(q - dq / 2), False, 1 if i % 2 == 0 else -1, 0.7)
    return out


def _wind(sign: int) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        x, y = uv(c.W, c.H, 2)
        r = np.random.default_rng(c.seed % 5).random((y.shape[0] // max(1, int(5 * c.k)) + 1, 1)).astype(np.float32)
        rows = cv2.resize(r, (x.shape[1], x.shape[0]), interpolation=cv2.INTER_NEAREST)
        f = (x if sign > 0 else 1 - x) * 0.75 + rows * 0.25
        return mask_mix(box(a, 260 * c.k * ez.in_cubic(p), 1), b, edge(f, ez.in_out_cubic(p), 0.12))
    return fn


reg("hlwind", "Wiatr w lewo", "shape", 0.5, ("whoosh", 0.45))(_wind(-1))
reg("hrwind", "Wiatr w prawo", "shape", 0.5, ("whoosh", 0.45))(_wind(1))


# --------------------------------------------------------------------------- 3D


def _face(x: float, y: float, z: float, ry: float, rx: float, c: Ctx, w: float = 1.0) -> np.ndarray:
    """Prostokąt kadru obrócony w 3D wokół własnego środka."""
    h = c.H / c.W
    pts = np.array([[-w / 2, -h / 2, 0], [w / 2, -h / 2, 0], [w / 2, h / 2, 0], [-w / 2, h / 2, 0]], np.float64)
    cy, sy, cx, sx = math.cos(ry), math.sin(ry), math.cos(rx), math.sin(rx)
    R = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]]) @ np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]])
    return pts @ R.T + np.array([x, y, z])


def _cube(horizontal: bool, sign: int) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        e = ez.in_out_cubic(p) * math.pi / 2
        r = 0.5 if horizontal else c.H / c.W / 2
        back = 0.35 * math.sin(math.pi * p)
        out = stage(a, b, p, c)
        faces = []
        for img, ang in ((a, -e * sign), (b, (math.pi / 2 - e) * sign)):
            # ściana sześcianu: obrót wokół środka bryły
            if horizontal:
                f = _face(0, 0, 0, 0, 0, c) + np.array([0, 0, -r])
                R = np.array([[math.cos(ang), 0, -math.sin(ang)], [0, 1, 0], [math.sin(ang), 0, math.cos(ang)]])
            else:
                f = _face(0, 0, 0, 0, 0, c) + np.array([0, 0, -r])
                R = np.array([[1, 0, 0], [0, math.cos(ang), -math.sin(ang)], [0, math.sin(ang), math.cos(ang)]])
            f = f @ R.T + np.array([0, 0, r + back])
            faces.append((f[:, 2].mean(), img, f, max(0.0, math.cos(ang))))
        for _, img, f, lit in sorted(faces, key=lambda v: -v[0]):
            if lit > 0.02:
                paste_quad(out, img, project(f, c), 0.35 + 0.65 * lit)
        return out
    return fn


reg("cube_left", "Sześcian w lewo", "space", 0.6, ("whoosh", 0.5))(_cube(True, 1))
reg("cube_right", "Sześcian w prawo", "space", 0.6, ("whoosh", 0.5))(_cube(True, -1))
reg("cube_up", "Sześcian w górę", "space", 0.6, ("whoosh", 0.5))(_cube(False, 1))


def _flip(horizontal: bool) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        ang = ez.in_out_cubic(p) * math.pi
        img, w = (a, ang) if ang < math.pi / 2 else (b, ang - math.pi)
        out = stage(a, b, p, c)
        z = 0.5 * math.sin(math.pi * p)
        f = _face(0, 0, z, w if horizontal else 0, 0 if horizontal else w, c)
        paste_quad(out, img, project(f, c), 0.3 + 0.7 * abs(math.cos(ang)))
        return out
    return fn


reg("flip_h", "Karta w poziomie", "space", 0.6, ("whoosh", 0.45))(_flip(True))
reg("flip_v", "Karta w pionie", "space", 0.6, ("whoosh", 0.45))(_flip(False))


@reg("doors", "Otwierające się drzwi", "space", 0.65, ("whoosh", 0.45))
def _doors(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.in_out_cubic(p)
    out = gain(warp(b, matrix(c.W, c.H, 1.25 - 0.25 * e)), 0.35 + 0.65 * e)
    h = c.H / c.W / 2
    ang = e * math.radians(100)
    mid = c.W // 2
    if ang < math.pi / 2:
        cs, sn = math.cos(ang) / 2, math.sin(ang) / 2
        left = np.array([[-0.5, -h, 0], [-0.5 + cs, -h, -sn], [-0.5 + cs, h, -sn], [-0.5, h, 0]])
        right = np.array([[0.5 - cs, -h, -sn], [0.5, -h, 0], [0.5, h, 0], [0.5 - cs, h, -sn]])
        paste_quad(out, a[:, :mid], project(left, c), 1 - 0.6 * e)
        paste_quad(out, a[:, mid:], project(right, c), 1 - 0.6 * e)
    return out


@reg("swing_in", "Wahadło", "space", 0.6, ("whoosh", 0.45))
def _swing_in(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.spring(p, 5.5, 8.5)
    ang = (1 - e) * math.radians(82)
    h = c.H / c.W
    cs, sn = math.cos(ang), math.sin(ang)
    out = gain(a, 1 - 0.7 * ez.smooth(p * 1.6))
    f = np.array([[-0.5, -h / 2, 0], [0.5, -h / 2, 0], [0.5, -h / 2 + h * cs, h * sn], [-0.5, -h / 2 + h * cs, h * sn]])
    paste_quad(out, b, project(f, c), ez.clamp(0.45 + 0.55 * cs))
    return out


@reg("tunnel", "Wlot w głąb", "space", 0.6, ("whoosh", 0.6))
def _tunnel(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    """Nowe ujęcie nadlatuje z głębi, stare mija kamerę."""
    e = ez.in_out_cubic(p)
    out = gain(soft(b, 40, c), 0.3)
    zb = 6 * (1 - ez.out_cubic(p)) ** 1.6
    paste_quad(out, b, project(_face(0, 0, zb, 0, 0, c), c), 0.4 + 0.6 * e)
    front = moving(a, lambda q: {"zoom": max(1.0, 1.9 / max(0.1, 1.9 - 1.6 * ez.in_cubic(q)))}, p, c)
    return mix(out, front, 1 - ez.smooth((p - 0.25) / 0.4))


@reg("shatter", "Rozbite szkło", "space", 0.7, ("impact", 0.65))
def _shatter(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    e = ez.clamp((p - 0.06) / 0.94)
    out = warp(b, matrix(c.W, c.H, 1.12 - 0.12 * ez.out_cubic(p)))
    tris = _shards(c.W, c.H, c.seed % 5)
    r = random.Random(c.seed)
    small = 0.5
    src = cv2.resize(a, (int(c.W * small), int(c.H * small)), interpolation=cv2.INTER_AREA)
    acc = cv2.resize(out, (src.shape[1], src.shape[0]), interpolation=cv2.INTER_AREA)
    full = mask = np.zeros(acc.shape[:2], np.uint8)
    for tri in tris:
        cen = tri.mean(0)
        d = (cen - np.array([c.W / 2, c.H * 0.45])) / c.W
        dist = float(np.hypot(*d))
        q = ez.clamp((e - dist * 0.22) / 0.78)
        sp, rot = r.uniform(0.7, 1.4), r.uniform(-1.4, 1.4)
        ang = rot * q * 1.8
        off = d * c.W * 1.3 * sp * q + np.array([0, c.H * 0.9 * q * q])
        sc = 1 + 0.5 * q * sp
        R = np.array([[math.cos(ang), -math.sin(ang)], [math.sin(ang), math.cos(ang)]]) * sc
        dst = ((tri - cen) @ R.T + cen + off) * small
        x0, y0 = np.floor(dst.min(0)).astype(int)
        x1, y1 = np.ceil(dst.max(0)).astype(int) + 1
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(acc.shape[1], x1), min(acc.shape[0], y1)
        if x1 <= x0 or y1 <= y0:
            continue
        o = np.array([x0, y0])
        m = cv2.getAffineTransform((tri * small).astype(np.float32), (dst - o).astype(np.float32))
        piece = cv2.warpAffine(src, m, (x1 - x0, y1 - y0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        if q > 0:
            piece = gain(piece, 1 + 0.35 * math.sin(ang * 3), 18 * q)
        pm = np.zeros((y1 - y0, x1 - x0), np.uint8)
        cv2.fillConvexPoly(pm, np.round((dst - o) * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
        roi = acc[y0:y1, x0:x1]
        pm3 = cv2.cvtColor(pm, cv2.COLOR_GRAY2RGB)
        acc[y0:y1, x0:x1] = cv2.add(cv2.multiply(roi, cv2.bitwise_not(pm3), scale=1 / 255), cv2.multiply(piece, pm3, scale=1 / 255))
        np.maximum(mask[y0:y1, x0:x1], pm, out=full[y0:y1, x0:x1])
    # ostre tło zostaje w pełnej rozdzielczości, odłamki są w ruchu
    up = cv2.resize(acc, (c.W, c.H), interpolation=cv2.INTER_CUBIC)
    return mask_mix(out, up, full.astype(np.float32) / 255)


@lru_cache(maxsize=6)
def _shards(w: int, h: int, seed: int) -> list[np.ndarray]:
    r = np.random.default_rng(seed)
    nx, ny = 5, max(5, round(5 * h / w))
    pts = np.zeros((ny + 1, nx + 1, 2))
    for j in range(ny + 1):
        for i in range(nx + 1):
            jx = 0 if i in (0, nx) else r.uniform(-0.34, 0.34)
            jy = 0 if j in (0, ny) else r.uniform(-0.34, 0.34)
            pts[j, i] = ((i + jx) * w / nx, (j + jy) * h / ny)
    out = []
    for j in range(ny):
        for i in range(nx):
            q = pts[j, i], pts[j, i + 1], pts[j + 1, i + 1], pts[j + 1, i]
            out += [np.array([q[0], q[1], q[2]]), np.array([q[0], q[2], q[3]])] if (i + j) % 2 else [np.array([q[0], q[1], q[3]]), np.array([q[1], q[2], q[3]])]
    return out


# --------------------------------------------------------------------------- płynne


@reg("ripple", "Fala na wodzie", "liquid", 0.7, ("swell", 0.4))
def _ripple(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    x, y = uv(c.W, c.H)
    dx, dy = x - 0.5, (y - 0.5) * c.H / c.W
    d = np.hypot(dx, dy) + 1e-4
    amp = math.sin(math.pi * p)
    w = np.sin((d * 9 - p * 5) * 2 * math.pi) * 46 * c.k * amp * np.exp(-d * 1.2)
    return mix(remap(a, dx / d * w, dy / d * w), remap(b, dx / d * w, dy / d * w), ez.smooth((p - 0.2) / 0.6))


@reg("swirl", "Wir", "liquid", 0.6, ("whoosh", 0.55))
def _swirl(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    x, y = uv(c.W, c.H)
    dx, dy = (x - 0.5) * c.W, (y - 0.5) * c.H
    d = np.hypot(dx, dy) / (0.75 * c.W)
    fall = np.clip(1 - d, 0, 1) ** 2
    q, img = (ez.in_cubic(p * 2), a) if p < 0.5 else (-ez.in_cubic((1 - p) * 2), b)
    other = None
    if 0.42 < p < 0.58:
        other = _swirl_img(b if p < 0.5 else a, dx, dy, fall * -q * 5.5)
    out = _swirl_img(img, dx, dy, fall * q * 5.5)
    return out if other is None else mix(out, other, 0.5 - abs(p - 0.5) / 0.16)


def _swirl_img(img: Frame, dx: Field, dy: Field, ang: Field) -> Frame:
    ca, sa = np.cos(ang), np.sin(ang)
    return remap(img, dx * ca - dy * sa - dx, dx * sa + dy * ca - dy)


@reg("liquid", "Płynne odkształcenie", "liquid", 0.65, ("swell", 0.4))
def _liquid(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    sw, sh = max(8, c.W // 8), max(8, c.H // 8)
    n1 = noise(sw, sh, c.seed % 6 + 1, 2, 3) - 0.5
    n2 = noise(sw, sh, c.seed % 6 + 21, 2, 3) - 0.5
    ka, kb = 520 * c.k * ez.in_cubic(p), 520 * c.k * (1 - ez.out_cubic(p))
    return mix(remap(a, n1 * ka, n2 * ka), remap(b, -n1 * kb, -n2 * kb), ez.smooth((p - 0.25) / 0.5))


@reg("morph_blur", "Miękkie rozmycie", "liquid", 0.5, ("swell", 0.3))
def _morph_blur(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    w = math.sin(math.pi * p) ** 1.2
    img = mix(a, b, ez.smooth((p - 0.25) / 0.5))
    return soft(warp(img, matrix(c.W, c.H, 1 + 0.05 * w)), 34 * w, c)


@reg("hblur", "Rozmycie w ruchu", "liquid", 0.4, ("whoosh", 0.35))
def _hblur(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    w = math.sin(math.pi * p) ** 1.5
    k = 420 * c.k * w
    return box(box(mix(a, b, ez.smooth((p - 0.3) / 0.4)), k, 1), k * 0.6, 1)


@reg("kaleido", "Kalejdoskop", "liquid", 0.6, ("swell", 0.45))
def _kaleido(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    x, y = uv(c.W, c.H, 2)
    dx, dy = (x - 0.5) * c.W, (y - 0.5) * c.H
    r, an = np.hypot(dx, dy), np.arctan2(dy, dx)
    seg = math.pi / 4
    w = ez.smooth(math.sin(math.pi * p) * 1.4)
    an2 = np.abs((an + p * 1.6) % (2 * seg) - seg) + seg * 0.5
    tx, ty = r * np.cos(an2) * 0.8, r * np.sin(an2) * 0.8
    img = a if p < 0.5 else b
    return mix(img, remap(img, tx - dx, ty - dy), w)


# --------------------------------------------------------------------------- klasyczne


@reg("fade", "Przenikanie", "classic", 0.35)
def _fade(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    return mix(a, b, ez.smooth(p))


@reg("fadeblack", "Przez czerń", "classic", 0.5)
def _fadeblack(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    return _dip(a, b, p, c)


@reg("fadewhite", "Przez biel", "classic", 0.5, ("swell", 0.3))
def _fadewhite(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    img, w = (a, ez.smooth(p * 2)) if p < 0.5 else (b, ez.smooth(2 - p * 2))
    return gain(img, 1 - 0.4 * w, 255 * w)


@reg("dissolve", "Rozsypanie", "classic", 0.5)
def _dissolve(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
    n = np.random.default_rng(c.seed % 5).random((c.H // 3, c.W // 3)).astype(np.float32)
    return mask_mix(a, b, edge(n, ez.smooth(p), 0.12))


def _cover(horizontal: bool, sign: int, reveal: bool) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        e = ez.in_out_cubic(p)
        out = (b if reveal else a).copy()
        n = c.W
        o = int(round(n * e))
        if reveal:  # stare ujęcie odjeżdża i odsłania nowe
            if o < n:
                if sign > 0:
                    out[:, :n - o] = a[:, o:]
                else:
                    out[:, o:] = a[:, :n - o]
        elif o > 0:
            if sign > 0:
                out[:, n - o:] = b[:, :o]
            else:
                out[:, :o] = b[:, n - o:]
        return out
    return fn


reg("coverleft", "Nasunięcie z prawej", "classic", 0.45, ("whoosh", 0.3))(_cover(True, 1, False))
reg("coverright", "Nasunięcie z lewej", "classic", 0.45, ("whoosh", 0.3))(_cover(True, -1, False))
reg("revealleft", "Odsunięcie w lewo", "classic", 0.45, ("whoosh", 0.3))(_cover(True, 1, True))
reg("revealright", "Odsunięcie w prawo", "classic", 0.45, ("whoosh", 0.3))(_cover(True, -1, True))


def _squeeze(horizontal: bool) -> Fn:
    def fn(a: Frame, b: Frame, p: float, c: Ctx) -> Frame:
        s = 1 - ez.in_out_cubic(p)
        out = b.copy()
        w, h = (max(1, int(c.W * s)), c.H) if horizontal else (c.W, max(1, int(c.H * s)))
        if s > 0.01:
            y, x = (c.H - h) // 2, (c.W - w) // 2
            out[y:y + h, x:x + w] = cv2.resize(a, (w, h), interpolation=cv2.INTER_AREA)
        return out
    return fn


reg("squeezeh", "Ściśnięcie w poziomie", "classic", 0.4)(_squeeze(True))
reg("squeezev", "Ściśnięcie w pionie", "classic", 0.4)(_squeeze(False))


# --------------------------------------------------------------------------- użycie


def render(name: str, a: Frame, b: Frame, p: float, *, dt: float, seed: int = 0,
           c1: tuple[int, int, int] = (108, 92, 231), c2: tuple[int, int, int] = (255, 214, 10)) -> Frame:
    h, w = a.shape[:2]
    tr = REGISTRY.get(name) or REGISTRY["fade"]
    return tr.fn(a, b, ez.clamp(p), Ctx(w, h, min(w, h) / 1080, max(1e-3, dt), seed, c1, c2))


CUTS = {"cut": "Cięcie", "punch": "Cięcie z uderzeniem zoomu"}


def options() -> list[dict[str, object]]:
    """Lista dla edytora: nazwa, etykieta, grupa, domyślna długość."""
    out: list[dict[str, object]] = [{"key": k, "label": v, "group": "cuts", "duration": 0.0} for k, v in CUTS.items()]
    for g in GROUPS:
        out += [{"key": k, "label": t.label, "group": g, "duration": t.duration} for k, t in REGISTRY.items() if t.group == g]
    return out
