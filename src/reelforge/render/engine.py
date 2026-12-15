"""Silnik składania filmu klatka po klatce (numpy + OpenCV).

Jeden kod rysuje podgląd w edytorze i gotowy plik: źródła -> wirtualna kamera -> efekty -> przyciemnienie
-> animowane teksty -> przejścia -> ziarno, napisy, logo, pasek. FFmpeg służy tylko do dekodowania i kodowania.
"""

from __future__ import annotations

import math
import os
import subprocess
import threading
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Protocol

import cv2
import numpy as np
from PIL import Image

from ..brand import BrandKit, hex_to_rgb
from . import easing as ez
from . import effects as fx
from . import ffmpeg, looks
from . import sources as so
from . import transitions as tr
from .effects import Pose
from .ffmpeg import RenderError
from .storyboard import Scene, Storyboard
from .text import safe_area
from .typo import Sprite, SubtitleTrack, TextClip, blend, blit, premultiply, rounded

Frame = np.ndarray
cv2.setNumThreads(1)  # równoległość jest na poziomie klatek


# --------------------------------------------------------------------------- dostęp do materiałów


class Media(Protocol):
    def kind(self, asset_id: str) -> str: ...

    def image(self, asset_id: str) -> Frame: ...

    def size(self, asset_id: str) -> tuple[int, int]: ...

    def balance(self, scene: Scene, strength: float) -> looks.Balance | None: ...

    def video(self, scene: Scene, times: np.ndarray, size: tuple[int, int], look: str, strength: float, balance: looks.Balance | None) -> so.Source: ...


class FileMedia:
    """Materiały z dysku dekodowane przez ffmpeg (render końcowy)."""

    def __init__(self, resolve: Callable[[str], Any], work: Path, sb: Storyboard):
        # ścieżki ustalamy od razu: resolver korzysta z sesji bazy danych, której nie wolno używać w wątkach silnika
        ids = {s.background.asset_id for s in sb.scenes if s.background.type == "asset" and s.background.asset_id}
        assets = {i: resolve(i) for i in ids}
        self.resolve: Callable[[str], Any] = assets.__getitem__
        self.work = work
        self._bal = so.BalanceCache(1.0)
        self._lock = threading.Lock()
        self._n = 0

    def kind(self, asset_id: str) -> str:
        a = self.resolve(asset_id)
        if a.kind not in ("image", "video"):
            raise RenderError(f"Zasób {asset_id} to {a.kind} - tłem może być obraz lub wideo")
        return a.kind

    def image(self, asset_id: str) -> Frame:
        p = self.resolve(asset_id).path
        try:
            return so.load_image(p)
        except (OSError, ValueError) as exc:
            raise RenderError(f"Nie można otworzyć obrazu {p.name}: {exc}") from exc

    def size(self, asset_id: str) -> tuple[int, int]:
        w, h = ffmpeg.probe(self.resolve(asset_id).path).display_size
        return w or 1080, h or 1920

    def balance(self, scene: Scene, strength: float) -> looks.Balance | None:
        bg = scene.background
        if strength <= 0 or not bg.asset_id:
            return None
        self._bal.strength = strength
        if self.kind(bg.asset_id) == "image":
            return self._bal.get(bg.asset_id, lambda: [self.image(bg.asset_id or "")])
        # osobno dla każdego ujęcia - ten sam klip może zaczynać się w cieniu, a kończyć w słońcu
        span = min(6.0, scene.duration * bg.speed)
        return self._bal.get(f"{bg.asset_id}@{bg.start:.1f}", lambda: so.sample_frames(self.resolve(bg.asset_id or "").path, bg.start, span, self.work))

    def video(self, scene: Scene, times: np.ndarray, size: tuple[int, int], look: str, strength: float, balance: looks.Balance | None) -> so.Source:
        bg = scene.background
        path = self.resolve(bg.asset_id or "").path
        with self._lock:
            self._n += 1
            n = self._n
        lut = None
        if not looks.is_neutral(look, balance) and (strength > 0 or balance is not None):
            lut = looks.write_cube(self.work / f"grade_{n:03d}.cube", look, strength, balance)
        trf = None
        if bg.stabilize:
            trf = self.work / f"stab_{n:03d}.trf"
            try:
                ffmpeg.run(["-ss", f"{bg.start:.3f}", "-t", f"{float(times[-1]) + 1:.3f}", "-i", str(path), "-an", "-vf",
                            f"vidstabdetect=shakiness=7:accuracy=9:result={so.filter_path(trf)}", "-f", "null", "-"])
                trf = trf if trf.exists() else None
            except RenderError:
                trf = None  # ffmpeg bez vid.stab - film powstanie bez stabilizacji
        return so.VideoSource(path, bg.start, times, size, focus=bg.focus, lut=lut, stabilize=trf)


class FrameMedia:
    """Materiały dla podglądu: pojedyncze klatki z pamięci podręcznej edytora."""

    def __init__(self, frame_of: Callable[[str, float], Image.Image | None]):
        self.frame_of = frame_of
        self._img: dict[tuple[str, float], Frame] = {}
        self._kind: dict[str, str] = {}

    def _get(self, asset_id: str, at: float) -> Frame:
        key = (asset_id, round(at, 2))
        if key not in self._img:
            im = self.frame_of(asset_id, at)
            if im is None:
                self._kind[asset_id] = "missing"
                self._img[key] = np.full((320, 180, 3), 34, np.uint8)
            else:
                self._kind[asset_id] = "video" if im.info.get("kind") == "video" else "image"
                self._img[key] = so.load_image(im)
            while len(self._img) > 24:
                self._img.pop(next(iter(self._img)))
        return self._img[key]

    def kind(self, asset_id: str) -> str:
        if asset_id not in self._kind:
            self._get(asset_id, 0.0)
        return "image" if self._kind[asset_id] == "missing" else self._kind[asset_id]

    def image(self, asset_id: str) -> Frame:
        return self._get(asset_id, 0.0)

    def size(self, asset_id: str) -> tuple[int, int]:
        f = self._get(asset_id, 0.0)
        return f.shape[1], f.shape[0]

    def balance(self, scene: Scene, strength: float) -> looks.Balance | None:
        bg = scene.background
        if strength <= 0 or not bg.asset_id:
            return None
        return looks.measure([self._get(bg.asset_id, bg.start if self.kind(bg.asset_id) == "video" else 0.0)], strength)

    def video(self, scene: Scene, times: np.ndarray, size: tuple[int, int], look: str, strength: float, balance: looks.Balance | None) -> so.Source:
        bg = scene.background

        def get(at: float) -> Frame:
            return looks.apply(crop_cover(self._get(bg.asset_id or "", at), size, bg.focus), look, strength, balance)

        return so.CallbackSource(times, bg.start, get)


def crop_cover(img: Frame, size: tuple[int, int], focus: tuple[float, float] | None) -> Frame:
    w, h = size
    im = so.resize(img, so.fit_size((img.shape[1], img.shape[0]), size, True))
    fxy = focus or (0.5, 0.5)
    x = int(min(max(0, fxy[0] * im.shape[1] - w / 2), im.shape[1] - w))
    y = int(min(max(0, fxy[1] * im.shape[0] - h / 2), im.shape[0] - h))
    return np.ascontiguousarray(im[y:y + h, x:x + w])


# --------------------------------------------------------------------------- kamera


@dataclass
class View:
    """Skąd patrzy kamera: powiększenie i środek kadru (w ułamkach dostępnego zakresu źródła)."""

    zoom: float = 1.0
    ux: float = 0.5
    uy: float = 0.5
    rot: float = 0.0
    tilt: float = 0.0
    pitch: float = 0.0
    dx: float = 0.0
    dy: float = 0.0


def motion_view(motion: str, u: float, t: float, seed: int, amp: float = 1.0, focus: tuple[float, float] | None = None) -> View:
    """Ruch kamery w chwili u (0-1). Prędkość prawie stała - ujęcie "płynie" przez całe cięcie, bez dohamowań."""
    e = 0.72 * u + 0.28 * ez.smooth(u)
    fx0, fy0 = focus or (0.5, 0.5)
    v = View(1.0, fx0, fy0)
    if motion == "zoom_in":
        v.zoom = 1.0 + 0.17 * amp * e
    elif motion == "zoom_out":
        v.zoom = 1.18 - 0.17 * e if amp >= 1 else 1 + 0.17 * amp * (1 - e)
    elif motion == "push_fast":
        v.zoom = 1.0 + 0.34 * amp * (0.82 * ez.out_expo(u * 1.6) + 0.18 * u)
    elif motion == "pull_fast":
        v.zoom = 1 + 0.36 * amp * (1 - 0.85 * ez.out_expo(u * 1.6) - 0.15 * u)
    elif motion in ("pan_left", "pan_right"):
        v.zoom = 1 + 0.14 * amp
        v.ux = 1 - e if motion == "pan_left" else e
    elif motion in ("pan_up", "pan_down"):
        v.zoom = 1 + 0.14 * amp
        v.uy = 1 - e if motion == "pan_up" else e
    elif motion in ("orbit_left", "orbit_right"):
        s = -1 if motion == "orbit_left" else 1
        v.zoom = 1.17 + 0.05 * e
        v.tilt = s * (e - 0.5) * 17 * max(0.6, amp)
        v.pitch = 2.2 * math.cos(u * math.pi)
        v.ux = 0.5 + s * (e - 0.5) * 0.7
    elif motion == "rise":
        v.zoom = 1.2 - 0.08 * e
        v.uy = 1 - e
        v.pitch = (0.5 - e) * 9
    elif motion == "diagonal":
        v.zoom = 1.06 + 0.12 * amp * e
        v.ux, v.uy = 0.12 + 0.76 * e, 0.85 - 0.7 * e
    elif motion == "roll":
        v.zoom = 1.13 + 0.15 * amp * e
        v.rot = -3.4 + 6.8 * e
    elif motion in ("handheld", "float"):
        c = fx.FxCtx(1080, 1920, 1, 30, seed, 1.25)
        p = (fx.REGISTRY["handheld"].cam if motion == "handheld" else fx.REGISTRY["float"].cam)(t, c)  # type: ignore[misc]
        v.zoom, v.rot, v.dx, v.dy = p.zoom + 0.03 + 0.05 * e, p.rot, p.dx, p.dy
    return v


def camera_matrix(src: tuple[int, int], W: int, H: int, v: View, p: Pose) -> np.ndarray:
    """Macierz 3x3: piksel źródła -> piksel kadru."""
    iw, ih = src
    base = max(W / iw, H / ih)
    s = base * v.zoom
    half_w, half_h = W / 2 / s, H / 2 / s
    # panorama nie leci przez całe szerokie zdjęcie: najwyżej ~45% szerokości kadru, wokół punktu skupienia
    cx = _along(v.ux, half_w, iw)
    cy = _along(v.uy, half_h, ih)
    s *= p.zoom
    rot = v.rot + p.rot
    if rot:  # obrót nie odsłania narożników
        a = math.radians(abs(rot))
        s *= max(1.0, (math.cos(a) + math.sin(a) * max(W / H, H / W)) / max(1.0, v.zoom * p.zoom) ** 0.8)
    a = math.radians(rot)
    ca, sa = math.cos(a) * s, math.sin(a) * s
    ox, oy = (W - 1) / 2 + (v.dx + p.dx) * W, (H - 1) / 2 + (v.dy + p.dy) * W
    m = np.array([[ca, -sa, ox - ca * cx + sa * cy], [sa, ca, oy - sa * cx - ca * cy], [0, 0, 1]], np.float64)
    tilt, pitch = v.tilt + p.tilt, v.pitch + p.pitch
    if abs(tilt) > 0.01 or abs(pitch) > 0.01:
        c = tr.Ctx(W, H, 1, 0.1, 0, (0, 0, 0), (0, 0, 0))
        quad = tr.project(tr._face(0, 0, 0, math.radians(tilt), math.radians(pitch), c), c)
        src_q = np.array([[0, 0], [W, 0], [W, H], [0, H]], np.float32)
        m = cv2.getPerspectiveTransform(src_q, quad.astype(np.float32)) @ m
    return m


def _along(u: float, half: float, full: float) -> float:
    """Środek kadru na osi: u 0-1 w dostępnym zakresie (z ograniczeniem drogi przy szerokich zdjęciach)."""
    lo, hi = half, full - half
    if hi <= lo:
        return full / 2
    span = hi - lo
    lim = half * 2 * 0.45
    if span > lim:
        mid = (lo + hi) / 2
        lo, hi = mid - lim / 2, mid + lim / 2
    return lo + (hi - lo) * u


def warp3(img: Frame, m: np.ndarray, size: tuple[int, int], border: int = cv2.BORDER_REFLECT_101) -> Frame:
    if abs(m[2, 0]) < 1e-9 and abs(m[2, 1]) < 1e-9:
        return cv2.warpAffine(img, m[:2], size, flags=cv2.INTER_LINEAR, borderMode=border)
    return cv2.warpPerspective(img, m, size, flags=cv2.INTER_LINEAR, borderMode=border)


def shoot(img: Frame, at: Callable[[float], np.ndarray], t: float, dt: float, W: int, H: int) -> Frame:
    """Zdjęcie kamerą w ruchu: przy szybkim ruchu uśrednia kilka położeń w czasie otwarcia migawki."""
    m = at(t)
    ih, iw = img.shape[:2]
    pts = np.array([[W * 0.1, H * 0.1, 1], [W * 0.9, H * 0.1, 1], [W * 0.5, H * 0.9, 1]], np.float64).T
    inv = np.linalg.inv(m) @ pts
    q0, q1 = at(max(0.0, t - dt * 0.3)) @ inv, at(t + dt * 0.3) @ inv
    travel = float(np.abs(q1[:2] / q1[2] - q0[:2] / q0[2]).max()) / (min(W, H) / 1080)
    if travel < 9:
        return warp3(img, m, (W, H))
    n = int(min(12, max(3, travel / 9)))
    s = 0.5 if travel > 30 else 1.0
    w, h = int(W * s), int(H * s)
    S = np.diag([s, s, 1.0])
    src, A = img, np.eye(3)
    if s < 1:
        src = cv2.resize(img, (max(2, iw // 2), max(2, ih // 2)), interpolation=cv2.INTER_AREA)
        A = np.diag([iw / src.shape[1], ih / src.shape[0], 1.0])
    acc = np.zeros((h, w, 3), np.float32)
    for i in range(n):
        cv2.accumulate(warp3(src, S @ at(max(0.0, t + dt * 0.6 * ((i + 0.5) / n - 0.5))) @ A, (w, h)), acc)
    out = cv2.convertScaleAbs(acc, alpha=1 / n)
    return cv2.resize(out, (W, H), interpolation=cv2.INTER_CUBIC) if s < 1 else out


# --------------------------------------------------------------------------- ramki (karta, telefon, polaroid...)


@dataclass
class Plate:
    """Ramka z oknem na obraz: gotowa warstwa RGBA + maska okna."""

    sprite: Sprite
    x: int
    y: int
    mask: np.ndarray
    over: Sprite | None = None

    def fill(self, content: Frame) -> Sprite:
        h, w = self.mask.shape
        out = self.sprite.copy()
        m4 = cv2.merge([self.mask] * 4)
        roi = out[self.y:self.y + h, self.x:self.x + w]
        c4 = cv2.cvtColor(content, cv2.COLOR_RGB2RGBA)
        out[self.y:self.y + h, self.x:self.x + w] = cv2.add(cv2.multiply(roi, cv2.bitwise_not(m4), scale=1 / 255), cv2.multiply(c4, m4, scale=1 / 255))
        if self.over is not None:
            inv = cv2.merge([cv2.bitwise_not(self.over[..., 3])] * 4)
            out = cv2.add(cv2.multiply(out, inv, scale=1 / 255), self.over)
        return out


def _shadowed(w: int, h: int, pad: int, shape: np.ndarray, color: tuple[int, int, int], k: float, strength: float = 0.62) -> np.ndarray:
    """Kształt w kolorze na miękkim cieniu (RGBA przemnożone)."""
    H, W = h + 2 * pad, w + 2 * pad
    base = np.zeros((H, W), np.uint8)
    base[pad:pad + h, pad:pad + w] = shape
    s = max(1.0, 26 * k)
    sh = cv2.GaussianBlur(np.roll(base, int(18 * k), 0), (0, 0), s).astype(np.float32) / 255 * strength
    a = base.astype(np.float32) / 255
    out = np.zeros((H, W, 4), np.float32)
    out[..., 3] = (a + sh * (1 - a)) * 255
    out[..., :3] = np.asarray(color, np.float32) * a[..., None]
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def window_size(fit: str, media: tuple[int, int], W: int, H: int) -> tuple[int, int]:
    """Rozmiar okna na obraz w danej ramce."""
    if fit == "card":
        return so.fit_size(media, (int(W * 0.86), int(H * 0.7)), False)
    if fit == "phone":
        h = min(int(H * 0.74), int(W * 0.8 * 19.5 / 9))
        return int(h * 9 / 19.5), h
    if fit == "polaroid":
        w = int(min(W * 0.76, H * 0.56))
        return w, int(w * 1.06)
    if fit == "circle":
        d = int(min(W * 0.82, H * 0.7))
        return d, d
    if fit == "filmstrip":
        w = int(min(W * 0.8, H * 0.95))
        return w, int(w * 1.16 if H > W else w * 0.56)
    return so.fit_size(media, (W, H), False)


def make_plate(fit: str, w: int, h: int, k: float, brand: BrandKit) -> Plate:
    pad = int(64 * k) + 2
    if fit == "phone":
        b = max(3, int(17 * k))
        r = w * 0.135
        body = rounded(w + 2 * b, h + 2 * b, r + b)
        sp = _shadowed(w + 2 * b, h + 2 * b, pad, body, (16, 16, 19), k, 0.75)
        rim = rounded(w + 2 * b, h + 2 * b, r + b)
        e = max(1, int(2.5 * k))
        inner = np.zeros_like(rim)
        inner[e:-e, e:-e] = rounded(w + 2 * b - 2 * e, h + 2 * b - 2 * e, r + b - e)
        ring = cv2.subtract(rim, inner)[..., None].astype(np.float32) / 255
        roi = sp[pad:pad + h + 2 * b, pad:pad + w + 2 * b, :3]
        roi[:] = (roi * (1 - ring) + np.array([120, 122, 130]) * ring).astype(np.uint8)
        over = np.zeros_like(sp)  # wysepka aparatu
        iw, ih = int(w * 0.29), int(w * 0.082)
        isl = rounded(iw, ih, ih / 2)
        x, y = pad + b + (w - iw) // 2, pad + b + int(w * 0.035)
        over[y:y + ih, x:x + iw, 3] = isl
        return Plate(sp, pad + b, pad + b, rounded(w, h, r), over)
    if fit == "polaroid":
        s, bt = int(w * 0.052), int(w * 0.2)
        paper = rounded(w + 2 * s, h + s + bt, 5 * k)
        return Plate(_shadowed(w + 2 * s, h + s + bt, pad, paper, (250, 248, 243), k), pad + s, pad + s, np.full((h, w), 255, np.uint8))
    if fit == "circle":
        b = max(3, int(10 * k))
        ring = rounded(w + 2 * b, h + 2 * b, (w + 2 * b) / 2)
        return Plate(_shadowed(w + 2 * b, h + 2 * b, pad, ring, (255, 255, 255), k), pad + b, pad + b, rounded(w, h, w / 2))
    if fit == "filmstrip":
        s, tb = int(w * 0.115), int(w * 0.03)
        fw, fh = w + 2 * s, h + 2 * tb
        film = np.full((fh, fw), 255, np.uint8)
        hw, hh = int(s * 0.46), int(s * 0.34)
        hole = rounded(hw, hh, hh * 0.28)
        n = max(3, int(fh / (hh * 2.3)))
        for i in range(n):
            y = int((i + 0.5) * fh / n - hh / 2)
            for x in ((s - hw) // 2, fw - s + (s - hw) // 2):
                film[y:y + hh, x:x + hw] = cv2.subtract(film[y:y + hh, x:x + hw], hole)
        return Plate(_shadowed(fw, fh, pad, film, (14, 12, 11), k), pad + s, pad + tb, rounded(w, h, 8 * k))
    if fit == "card":
        m = rounded(w, h, 34 * k)
        return Plate(_shadowed(w, h, pad, m, (20, 20, 24), k, 0.7), pad, pad, m)
    m = np.full((h, w), 255, np.uint8)
    return Plate(_shadowed(w, h, pad, m, (20, 20, 24), k, 0.55), pad, pad, m)


def place(frame: Frame, sprite: Sprite, v: View, p: Pose, W: int, H: int) -> None:
    """Warstwa z ramką w przestrzeni: skala, obrót, pochylenie 3D."""
    z = v.zoom * p.zoom
    cx, cy = W / 2 + (v.dx + p.dx) * W, H / 2 + (v.dy + p.dy) * W
    tilt, pitch = v.tilt + p.tilt, v.pitch + p.pitch
    if abs(tilt) < 0.05 and abs(pitch) < 0.05:
        blit(frame, sprite, cx, cy, z, z, v.rot + p.rot)
        return
    h, w = sprite.shape[:2]
    c = tr.Ctx(W, H, 1, 0.1, 0, (0, 0, 0), (0, 0, 0))
    hw, hh = w / W / 2 * z, h / W / 2 * z
    a, b = math.radians(tilt), math.radians(pitch)
    pts = np.array([[-hw, -hh, 0], [hw, -hh, 0], [hw, hh, 0], [-hw, hh, 0]], np.float64)
    ra = math.radians(v.rot + p.rot)
    rz = np.array([[math.cos(ra), -math.sin(ra), 0], [math.sin(ra), math.cos(ra), 0], [0, 0, 1]])
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rx = np.array([[1, 0, 0], [0, math.cos(b), -math.sin(b)], [0, math.sin(b), math.cos(b)]])
    q = tr.project(pts @ (rz @ ry @ rx).T, c) + np.array([cx - W / 2, cy - H / 2])
    m = cv2.getPerspectiveTransform(np.array([[0, 0], [w, 0], [w, h], [0, h]], np.float32), q.astype(np.float32))
    blend(frame, cv2.warpPerspective(sprite, m, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0)), 0, 0)


# --------------------------------------------------------------------------- scena


FRAMED = ("contain_blur", "contain", "card", "polaroid", "phone", "filmstrip", "circle")


class SceneLayer:
    """Jedna scena: tło, kamera, efekty i teksty. `prepare` można wołać z wyprzedzeniem w innym wątku."""

    def __init__(self, sb: Storyboard, index: int, frames: int, brand: BrandKit, size: tuple[int, int], media: Media, beats: list[float], start: float):
        self.sb, self.i, self.n = sb, index, max(1, frames)
        self.scene = sb.scenes[index]
        self.brand, self.media = brand, media
        self.W, self.H = size
        self.k = min(size) / 1080
        self.fps = sb.fps
        self.dur = self.n / sb.fps
        self.beats = [b - start for b in beats if -1 < b - start < self.dur + 1]
        self.c1, self.c2 = hex_to_rgb(brand.primary_color), hex_to_rgb(brand.accent_color)
        self._lock = threading.Lock()
        self._ready = False
        self.source: so.Source | None = None

    # ---- przygotowanie

    def prepare(self) -> None:
        with self._lock:
            if not self._ready:
                self._prepare()
                self._ready = True

    def _prepare(self) -> None:
        sc, bg = self.scene, self.scene.background
        W, H = self.W, self.H
        look, strength = self.sb.scene_look(sc), self.sb.look_strength
        self.fit = bg.fit if bg.type == "asset" else "cover"
        self.plate: Plate | None = None
        self.card: Sprite | None = None
        self.backdrop: Frame | None = None
        self.motion = bg.motion
        self.amp = 1.0
        if bg.type != "asset":
            img = so.background_frame(self.brand, (int(W * 1.1), int(H * 1.1)), bg.type, bg.color, bg.color2)
            self.source = so.StillSource(looks.apply(img, look, strength))
            self.motion = "none" if bg.motion == "none" or bg.type == "color" else "zoom_in"
        else:
            aid = bg.asset_id or ""
            still = self.media.kind(aid) == "image"
            bal = self.media.balance(sc, self.sb.auto_grade)
            box = self._box(aid)
            if still:
                raw = self.media.image(aid)
                if self.fit == "cover":
                    img = self._oversized(raw)
                elif self.fit in FRAMED and self.fit in ("contain", "contain_blur", "card"):
                    img = so.resize(raw, box)
                else:
                    img = crop_cover(raw, box, bg.focus)
                self.source = so.StillSource(looks.apply(np.ascontiguousarray(img), look, strength, bal))
            else:
                times = so.source_times(self.dur, bg.speed, bg.ramp, self.n)
                self.source = self.media.video(sc, times, box, look, strength, bal)
                self.amp = 0.62
            if self.fit in FRAMED:
                self.plate = make_plate(self.fit, *box, self.k, self.brand)
                if still:
                    c = self.source.resolve(None)
                    self.card = self.plate.fill(c)
                    self.backdrop = self._blurred(c)
        self.dim = self._dim_map(sc.dim) if sc.dim > 0.01 else None
        self.texts = [TextClip(t, self.brand, (W, H), self.dur, self.beats) for t in sc.texts]
        names = list(dict.fromkeys(sc.effects))
        if self.i > 0 and self.sb.transition_into(self.i) == "punch" and "punch_in" not in names:
            names.insert(0, "punch_in")
        self.cams = [fx.REGISTRY[n].cam for n in names if fx.REGISTRY[n].cam]
        self.pixs = [fx.REGISTRY[n].pix for n in names if fx.REGISTRY[n].pix]
        self.ctx = fx.FxCtx(W, H, self.dur, self.fps, 11 + self.i * 17, sc.fx_strength, self.beats, self.c1, self.c2)

    def _box(self, aid: str) -> tuple[int, int]:
        W, H = self.W, self.H
        if self.fit == "split3":
            return (W, _ceil(H / 3)) if H >= W else (_ceil(W / 3), H)
        if self.fit == "split2":
            return (W, _ceil(H / 2)) if H >= W else (_ceil(W / 2), H)
        if self.fit in FRAMED:
            w, h = window_size(self.fit, self.media.size(aid), W, H)
            return max(2, w), max(2, h)
        return W, H

    def _oversized(self, raw: Frame) -> Frame:
        """Zdjęcie z zapasem rozdzielczości na najazdy i z całą szerokością na panoramy."""
        W, H = self.W, self.H
        ih, iw = raw.shape[:2]
        fx0, fy0 = self.scene.background.focus or (0.5, 0.5)
        r = max(W / iw, H / ih)
        vw, vh = W / r, H / r  # kadr w pikselach źródła
        cw, ch = min(iw, vw * 1.7), min(ih, vh * 1.5)
        x0 = int(min(max(0, fx0 * iw - cw / 2), iw - cw))
        y0 = int(min(max(0, fy0 * ih - ch / 2), ih - ch))
        crop = raw[y0:y0 + int(ch), x0:x0 + int(cw)]
        s = min(1.3, max(1.0, 1 / r)) * r
        return so.resize(np.ascontiguousarray(crop), (max(2, round(crop.shape[1] * s)), max(2, round(crop.shape[0] * s))))

    def _blurred(self, img: Frame) -> Frame:
        """Rozmyte, przygaszone tło z tego samego ujęcia."""
        W, H = self.W, self.H
        if self.fit == "contain":
            out = np.empty((H, W, 3), np.uint8)
            out[:] = hex_to_rgb(self.brand.dark_color)
            return out
        sw, sh = max(8, W // 12), max(8, H // 12)
        s = cv2.GaussianBlur(crop_cover(img, (sw, sh), None), (0, 0), 3.2)
        # lekki wzrost nasycenia - po rozmyciu kolory nie robią się szare
        g = cv2.cvtColor(cv2.cvtColor(s, cv2.COLOR_RGB2GRAY), cv2.COLOR_GRAY2RGB)
        s = cv2.addWeighted(s, 1.25 * 0.66, g, -0.25 * 0.66, 0)
        return cv2.resize(s, (W, H), interpolation=cv2.INTER_CUBIC)

    def _dim_map(self, strength: float) -> np.ndarray:
        """Przyciemnienie: równomierne + mocniejsze u góry i dołu (czytelność tekstu)."""
        t = (np.arange(self.H, dtype=np.float32) + 0.5) / self.H
        edge = np.maximum(0, 1 - t / 0.3) ** 2 + np.maximum(0, (t - 0.55) / 0.45) ** 1.6
        a = np.minimum(0.92, strength * (0.55 + 0.75 * edge))
        col = np.clip((1 - a) * 255, 0, 255).astype(np.uint8)
        return np.repeat(np.repeat(col[:, None], self.W, 1)[..., None], 3, 2)

    # ---- klatki

    def fetch(self, j: int) -> Any:
        self.prepare()
        assert self.source is not None
        return self.source.fetch(j)

    def _pose(self, t: float) -> Pose:
        p = Pose()
        for c in self.cams:
            p = p * c(t, self.ctx)  # type: ignore[misc]
        return p

    def _view(self, t: float) -> View:
        return motion_view(self.motion, ez.clamp(t / self.dur), t, self.ctx.seed, self.amp, self.scene.background.focus)

    def draw(self, j: int, token: Any, gt: float, texts: bool = True) -> Frame:
        assert self.source is not None
        t = j / self.fps
        W, H = self.W, self.H
        img = self.source.resolve(token)
        dt = 1 / self.fps
        if self.fit in FRAMED:
            frame = self._framed(img, t)
        else:
            if self.fit in ("split2", "split3"):
                img = self._split(img)
            src = (img.shape[1], img.shape[0])
            frame = shoot(img, lambda q: camera_matrix(src, W, H, self._view(q), self._pose(q)), t, dt, W, H)
        for f in self.pixs:
            frame = f(frame, t, self.ctx)  # type: ignore[misc]
        if frame is img or not frame.flags.writeable or not frame.flags.c_contiguous:
            frame = frame.copy()
        if self.dim is not None:
            frame = cv2.multiply(frame, self.dim, scale=1 / 255)
        if texts:
            for tx in self.texts:
                tx.draw(frame, t, t)
        return frame

    def _framed(self, img: Frame, t: float) -> Frame:
        W, H = self.W, self.H
        assert self.plate is not None
        back = self.backdrop if self.backdrop is not None else self._blurred(img)
        card = self.card if self.card is not None else self.plate.fill(img)
        pose = self._pose(t)
        v = self._view(t)
        u = ez.clamp(t / self.dur)
        soft = View(1.12 - 0.05 * u if self.fit != "contain" else 1.0)
        frame = warp3(back, camera_matrix((W, H), W, H, soft, Pose(1 + (pose.zoom - 1) * 0.4, pose.rot * 0.4, pose.dx * 0.4, pose.dy * 0.4)), (W, H))
        if self.motion == "none":
            v = View()
        elif self.fit in ("contain_blur", "contain"):
            # całe ujęcie zostaje w kadrze: ruch tylko delikatny
            v = View(1 + (v.zoom - 1) * 0.35, dx=(0.5 - v.ux) * 0.03, dy=(0.5 - v.uy) * 0.03, rot=v.rot * 0.2)
        else:
            s = -1 if self.i % 2 else 1
            enter = 1 - ez.out_expo(t / 0.55)
            tilt = v.tilt * 1.3 if v.tilt else s * (9 * (u - 0.5) * 2)
            v = View(0.97 + 0.05 * u + (v.zoom - 1) * 0.15 - 0.07 * enter, tilt=tilt + s * 14 * enter, pitch=2.5 - 5 * u, dy=0.06 * enter,
                     rot={"polaroid": s * (3.2 - 1.4 * u), "filmstrip": s * 2.0}.get(self.fit, 0.0) + v.rot)
        place(frame, card, v, pose, W, H)
        return frame

    def _split(self, img: Frame) -> Frame:
        W, H = self.W, self.H
        out = np.empty((H, W, 3), np.uint8)
        n = 3 if self.fit == "split3" else 2
        vert = H >= W
        gap = max(2, int(6 * self.k))
        alt = cv2.warpAffine(img, tr.matrix(img.shape[1], img.shape[0], 1.35), (img.shape[1], img.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        if n == 3:
            alt = cv2.convertScaleAbs(alt, alpha=0.62)
        full = H if vert else W
        for q in range(n):
            a, b = q * full // n, (q + 1) * full // n
            piece = img if (q == 1 if n == 3 else q == 0) else alt
            if vert:
                out[a:b] = piece[:b - a]
                if q:
                    out[a - gap // 2:a + gap // 2 + 1] = 255
            else:
                out[:, a:b] = piece[:, :b - a]
                if q:
                    out[:, a - gap // 2:a + gap // 2 + 1] = 255
        return out

    def close(self) -> None:
        if self.source is not None:
            self.source.close()
            self.source = None


def _ceil(x: float) -> int:
    return int(math.ceil(x))


# --------------------------------------------------------------------------- film


class Composer:
    """Cały film jako funkcja numeru klatki."""

    def __init__(self, sb: Storyboard, brand: BrandKit, media: Media, *, logo: Path | None = None, width: int | None = None, beats: list[float] | None = None):
        W, H = sb.size
        if width and width < W:
            H, W = int(round(H * width / W / 2)) * 2, int(round(width / 2)) * 2
        self.sb, self.brand = sb, brand
        self.W, self.H = W, H
        self.k = min(W, H) / 1080
        fps = sb.fps
        n = len(sb.scenes)
        starts = sb.scene_starts()
        self.total = max(1, round(sb.total_duration * fps))
        self.S = [round(s * fps) for s in starts]
        self.T = [0] + [round(sb.cut_duration(i) * fps) for i in range(1, n)]
        self.E = [min(self.total, self.S[i + 1] + self.T[i + 1]) if i + 1 < n else self.total for i in range(n)]
        self.beats = beats or []
        self.layers = [SceneLayer(sb, i, max(1, self.E[i] - self.S[i]), brand, (W, H), media, self.beats, self.S[i] / fps) for i in range(n)]
        self.subs = SubtitleTrack(sb, brand, (W, H)) if sb.subtitles else None
        self.c1, self.c2 = hex_to_rgb(brand.primary_color), hex_to_rgb(brand.accent_color)
        use_logo = brand.watermark if sb.watermark is None else sb.watermark
        self.logo = self._logo(logo) if use_logo and logo and Path(logo).exists() else None
        self.bar = int(H * 0.075) if sb.letterbox and H >= W else int(H * 0.11) if sb.letterbox else 0

    def _logo(self, path: Path) -> tuple[Sprite, int, int] | None:
        try:
            with Image.open(path) as im:
                im = im.convert("RGBA")
                tw = min(self.W, self.H) * 0.15
                r = min(tw / im.width, self.H * 0.08 / im.height)
                im = im.resize((max(1, int(im.width * r)), max(1, int(im.height * r))), Image.Resampling.LANCZOS)
                a = np.asarray(im).copy()
        except OSError:
            return None
        a[..., 3] = (a[..., 3] * 0.85).astype(np.uint8)
        sa = safe_area(self.W, self.H)
        return premultiply(a), sa.left, int(sa.top * 0.45)

    def active(self, g: int) -> list[int]:
        """Sceny widoczne w klatce g (dwie w trakcie przejścia)."""
        return [i for i in range(len(self.layers)) if self.S[i] <= g < self.E[i]][:3] or [len(self.layers) - 1]

    def tokens(self, g: int) -> list[tuple[int, int, Any]]:
        return [(i, g - self.S[i], self.layers[i].fetch(g - self.S[i])) for i in self.active(g)]

    def compose(self, g: int, tokens: list[tuple[int, int, Any]], texts: bool = True) -> Frame:
        gt = g / self.sb.fps
        i, j, tok = tokens[0]
        frame = self.layers[i].draw(j, tok, gt, texts)
        for i, j, tok in tokens[1:]:
            nxt = self.layers[i].draw(j, tok, gt, texts)
            n = max(1, self.T[i])
            frame = tr.render(self.sb.transition_into(i), frame, nxt, (j + 1) / (n + 1), dt=1 / (n + 1), seed=i * 7 + 3, c1=self.c1, c2=self.c2)
        return self._finish(frame, g, gt)

    def _finish(self, frame: Frame, g: int, gt: float) -> Frame:
        sb, W, H = self.sb, self.W, self.H
        if not frame.flags.writeable or not frame.flags.c_contiguous:
            frame = frame.copy()
        if sb.grain > 0:
            frame = cv2.add(frame, fx.grain(W, H, int(gt * 24), 3 + 13 * sb.grain, max(1.0, 1.6 * self.k)), dtype=cv2.CV_8U)
        if self.bar:
            frame[:self.bar] = 0
            frame[H - self.bar:] = 0
        if self.subs:
            self.subs.draw(frame, gt)
        if self.logo:
            blend(frame, *self.logo)
        if sb.progress_bar:
            h = max(3, int(9 * self.k))
            frame[:h] = cv2.addWeighted(frame[:h], 0.72, np.full_like(frame[:h], 255), 0.28, 0)
            frame[:h, :max(1, int(W * (g + 1) / self.total))] = self.c1
        return frame

    def frame(self, gt: float, texts: bool = True) -> Frame:
        """Dowolna klatka (podgląd)."""
        g = min(max(0, int(round(gt * self.sb.fps))), self.total - 1)
        return self.compose(g, self.tokens(g), texts)

    def close(self) -> None:
        for la in self.layers:
            la.close()

    # ---- render całości

    def frames(self, workers: int | None = None, on_frame: Callable[[int, int], None] | None = None) -> Iterator[Frame]:
        """Wszystkie klatki po kolei; składanie równoległe, dekodowanie klipów sekwencyjne."""
        workers = workers or worker_count()
        if self.subs:
            self.subs.prepare()
        pool = ThreadPoolExecutor(workers, thread_name_prefix="rf-frame")
        prep = ThreadPoolExecutor(2, thread_name_prefix="rf-prep")
        queue: deque[tuple[int, Future[Frame]]] = deque()
        ahead: dict[int, Future[None]] = {}
        closed = 0
        try:
            for g in range(self.total):
                cur = self.active(g)
                for i in range(cur[0], min(len(self.layers), cur[-1] + 3)):  # kolejne sceny ładują się w tle
                    if i not in ahead:
                        ahead[i] = prep.submit(self.layers[i].prepare)
                for i in cur:
                    ahead[i].result()
                queue.append((g, pool.submit(self.compose, g, self.tokens(g))))
                while len(queue) > workers + 3 or (queue and g == self.total - 1):
                    k, fut = queue.popleft()
                    yield fut.result()
                    if on_frame:
                        on_frame(k + 1, self.total)
                    while closed < len(self.layers) and self.E[closed] <= k:
                        self.layers[closed].close()
                        closed += 1
        finally:
            for _, fut in queue:
                fut.cancel()
            pool.shutdown(wait=True, cancel_futures=True)
            prep.shutdown(wait=True, cancel_futures=True)
            self.close()


def worker_count() -> int:
    return max(2, min(10, (os.cpu_count() or 4) // 2))


def encode(comp: Composer, dest: Path, *, crf: int = 18, preset: str = "fast", on_frame: Callable[[int, int], None] | None = None) -> Path:
    """Koduje obraz filmu (bez dźwięku) do H.264 z poprawnymi znacznikami BT.709."""
    W, H, fps = comp.W, comp.H, comp.sb.fps
    log = dest.with_suffix(".log")
    cmd = [ffmpeg.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-vf", "scale=in_range=full:out_range=tv:out_color_matrix=bt709:flags=bicubic+accurate_rnd,format=yuv420p",
           "-c:v", "libx264", "-profile:v", "high", "-preset", preset, "-crf", str(crf), "-maxrate", "14M", "-bufsize", "28M", "-g", str(fps * 2),
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv", "-an", "-movflags", "+faststart", str(dest)]
    with open(log, "wb") as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err, bufsize=W * H * 3, **ffmpeg.NO_WINDOW)
        assert proc.stdin is not None
        it = comp.frames(on_frame=on_frame)
        try:
            for f in it:
                proc.stdin.write(memoryview(np.ascontiguousarray(f)).cast("B"))
            proc.stdin.close()
            code = proc.wait()
        except (BrokenPipeError, OSError) as exc:
            proc.kill()
            proc.wait()
            raise RenderError("Koder wideo przerwał pracę: " + log.read_text("utf-8", "replace")[-400:]) from exc
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        finally:
            it.close()  # type: ignore[attr-defined]
    if code != 0:
        raise RenderError("Błąd kodowania wideo: " + log.read_text("utf-8", "replace")[-400:])
    log.unlink(missing_ok=True)
    return dest
