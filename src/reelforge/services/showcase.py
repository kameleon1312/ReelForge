"""Animowane miniatury przejść, efektów, filtrów, ruchów kamery, kadrów i stylów tekstu do galerii w edytorze.

Miniatury powstają tym samym silnikiem co film (widać dokładnie to, co się dostanie) i trafiają do pamięci podręcznej na dysku.
"""

from __future__ import annotations

import io
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .. import __version__
from ..brand import BrandKit
from ..config import get_settings
from ..render import effects, fonts, looks, transitions, typo
from ..render.engine import Composer, FrameMedia
from ..render.storyboard import FITS, MOTIONS, Storyboard

W, H = 360, 640  # plansze testowe
THUMB_W = 132  # szerokość miniatury (2x większa niż w siatce nie jest potrzebna)
FPS = 15
KINDS = ("transition", "effect", "look", "motion", "fit", "preset", "animation", "texteffect", "box", "loop", "subtitles", "font", "out")
_lock = threading.Lock()
_busy: dict[str, threading.Lock] = {}


# --------------------------------------------------------------------------- plansze


def _gradient(stops: list[tuple[float, tuple[int, int, int]]]) -> np.ndarray:
    y = np.linspace(0, 1, H)
    xs = [s[0] for s in stops]
    col = np.stack([np.interp(y, xs, [s[1][c] for s in stops]) for c in range(3)], axis=-1)
    return np.repeat(col[:, None, :], W, axis=1).astype(np.float32)


def _ridge(img: np.ndarray, base: float, amp: float, seed: int, color: tuple[int, int, int], haze: tuple[int, int, int]) -> None:
    r = np.random.default_rng(seed)
    x = np.linspace(0, 1, W)
    line = sum(np.sin(x * np.pi * 2 * f + r.uniform(0, 6)) * amp / f for f in (1.2, 2.7, 5.1, 11.0))
    top = (base + line) * H
    yy = np.arange(H)[:, None]
    m = np.clip(yy - top[None, :], 0, 1)[..., None]
    depth = np.clip((yy - top[None, :]) / (H * 0.5), 0, 1)[..., None]
    col = np.asarray(color, np.float32) * (1 - depth * 0.45) + np.asarray(haze, np.float32) * 0.12
    img[:] = img * (1 - m) + col * m


def _glow(img: np.ndarray, cx: float, cy: float, rad: float, color: tuple[int, int, int], core: float) -> None:
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.hypot(xx - cx * W, yy - cy * H)
    img += (np.exp(-(d / (rad * W)) ** 2)[..., None] * np.asarray(color, np.float32)) * 0.75
    disc = np.clip(core * W - d, 0, 1)[..., None]
    img[:] = img * (1 - disc) + np.asarray((255, 250, 235), np.float32) * disc


@lru_cache(maxsize=4)
def plate(name: str) -> Image.Image:
    """Dwie plansze: ciepły zachód słońca i chłodna noc - przejście między nimi dobrze widać."""
    if name == "b":
        img = _gradient([(0, (8, 16, 52)), (0.45, (24, 78, 128)), (0.62, (92, 170, 190)), (1, (20, 60, 90))])
        _glow(img, 0.3, 0.24, 0.3, (120, 190, 255), 0.085)
        r = np.random.default_rng(4)
        for _ in range(70):
            x, y = int(r.integers(0, W)), int(r.integers(0, H // 2))
            img[y, x] = 235
        for b, a, s, c in ((0.6, 0.05, 1, (58, 116, 142)), (0.7, 0.06, 2, (30, 78, 108)), (0.83, 0.05, 3, (10, 38, 62))):
            _ridge(img, b, a, s, c, (120, 190, 210))
    else:
        img = _gradient([(0, (52, 24, 92)), (0.32, (206, 70, 110)), (0.56, (255, 160, 92)), (0.7, (255, 214, 150)), (1, (120, 50, 70))])
        _glow(img, 0.62, 0.5, 0.36, (255, 170, 90), 0.13)
        for b, a, s, c in ((0.62, 0.05, 7, (176, 78, 100)), (0.72, 0.06, 8, (112, 44, 84)), (0.84, 0.05, 9, (48, 20, 52))):
            _ridge(img, b, a, s, c, (255, 190, 140))
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))


def _wide() -> Image.Image:
    """Plansza pozioma - na niej widać, co robi dopasowanie kadru."""
    a = np.asarray(plate("a"))
    return Image.fromarray(np.hstack([a[180:520, ::-1], a[180:520]]).copy())


def _media() -> FrameMedia:
    return FrameMedia(lambda aid, _t: _wide() if aid == "wide" else plate(aid))


# --------------------------------------------------------------------------- scenariusze miniatur


def _text_sb(text: dict[str, Any], dur: float = 2.2) -> dict[str, Any]:
    return {"fps": 30, "watermark": False, "scenes": [{"duration": dur, "dim": 0.35, "background": {"type": "asset", "asset_id": "b", "motion": "zoom_in"},
                                                     "texts": [{"position": "center", "style": "title", "max_width": 0.94, **text}]}]}


def _spec(kind: str, key: str) -> tuple[dict[str, Any], float, float, int]:
    """(scenariusz, początek, koniec, liczba klatek)."""
    if kind == "transition":
        d = transitions.REGISTRY[key].duration if key in transitions.REGISTRY else 0.0
        sb = {"fps": 30, "transition": "cut", "watermark": False, "scenes": [
            {"duration": 1.5, "dim": 0, "background": {"type": "asset", "asset_id": "a", "motion": "none"}},
            {"duration": 1.5, "dim": 0, "transition": key, "background": {"type": "asset", "asset_id": "b", "motion": "none"},
             **({"transition_duration": max(d, 0.45)} if d else {})}]}
        mid = 1.5 - max(d, 0.45 if d else 0) / 2
        return sb, mid - 0.5, mid + 0.6, 16
    if kind == "effect":
        return {"fps": 30, "watermark": False, "scenes": [{"duration": 2.4, "dim": 0, "effects": [key], "background": {"type": "asset", "asset_id": "a", "motion": "none"}}]}, 0.0, 1.5, 20
    if kind == "look":
        return {"fps": 30, "watermark": False, "look": key, "scenes": [{"duration": 1, "dim": 0, "background": {"type": "asset", "asset_id": "a", "motion": "none"}}]}, 0.3, 0.3, 1
    if kind == "motion":
        return {"fps": 30, "watermark": False, "scenes": [{"duration": 2.0, "dim": 0, "background": {"type": "asset", "asset_id": "a", "motion": key}}]}, 0.0, 1.95, 22
    if kind == "fit":
        return {"fps": 30, "watermark": False, "scenes": [{"duration": 2.0, "dim": 0, "background": {"type": "asset", "asset_id": "wide", "motion": "zoom_in", "fit": key}}]}, 0.5, 0.5, 1
    if kind == "preset":
        return _text_sb({"preset": key, "text": typo.PRESETS[key]["text"], "size": min(1.5, typo.PRESETS[key]["size"] * 1.05)}), 0.0, 2.0, 24
    if kind == "animation":
        text = "2500 zł" if key == "count" else "Twój *napis* tutaj"
        return _text_sb({"text": text, "animation": key, "animation_out": "none", "size": 1.25}), 0.0, 1.5, 20
    if kind == "out":
        return _text_sb({"text": "Twój *napis* tutaj", "animation": "none", "animation_out": key, "size": 1.25, "end": 1.0}, 1.4), 0.3, 1.2, 14
    if kind == "loop":
        return _text_sb({"text": "Twój *napis*", "animation": "none", "animation_out": "none", "loop": key, "size": 1.35}), 0.0, 2.0, 24
    if kind == "texteffect":
        return _text_sb({"text": "Aą *Bc*", "effect": key, "animation": "none", "size": 2.2}), 1.0, 1.0, 1
    if kind == "box":
        return _text_sb({"text": "Twój *napis* tutaj", "box": key, "effect": "none", "animation": "none", "size": 1.1}), 1.0, 1.0, 1
    if kind == "subtitles":
        words = ["Tak", "wyglądają", "napisy"]
        cue = {"text": " ".join(words), "start": 0.0, "end": 1.8, "words": [{"text": w, "start": 0.1 + i * 0.5, "end": 0.55 + i * 0.5} for i, w in enumerate(words)]}
        return {"fps": 30, "watermark": False, "subtitle_style": key, "subtitle_position": "center", "subtitle_size": 1.15, "subtitles": [cue],
                "scenes": [{"duration": 2.0, "dim": 0.3, "background": {"type": "asset", "asset_id": "b", "motion": "none"}}]}, 0.05, 1.75, 18
    raise KeyError(kind)


def valid(kind: str, key: str) -> bool:
    table: dict[str, Any] = {
        "transition": {**transitions.REGISTRY, "cut": 1, "punch": 1}, "effect": effects.REGISTRY, "look": looks.LOOK_LABELS, "motion": MOTIONS, "fit": FITS,
        "preset": typo.PRESETS, "animation": typo.TEXT_ANIMATIONS, "out": typo.TEXT_OUTS, "loop": typo.TEXT_LOOPS, "texteffect": typo.TEXT_EFFECTS,
        "box": typo.TEXT_BOXES, "subtitles": typo.SUBTITLE_STYLES,
    }
    return key in table.get(kind, {})


def _render(kind: str, key: str) -> bytes:
    spec, t0, t1, n = _spec(kind, key)
    sb = Storyboard.model_validate(spec)
    beats = [i * 0.5 for i in range(8)]
    text_kind = kind in ("preset", "animation", "out", "loop", "texteffect", "box", "subtitles")
    scale = 2 if text_kind else 1
    comp = Composer(sb, BrandKit(), _media(), width=THUMB_W * 2, beats=beats)
    frames = []
    try:
        for t in np.linspace(t0, t1, n):
            f = comp.frame(float(t))
            if text_kind:  # napis jest na środku - pokazujemy sam środkowy pas kadru, dwa razy większy
                h = f.shape[0]
                f = f[int(h * 0.31):int(h * 0.6)]
            size = (THUMB_W * scale, round(f.shape[0] * THUMB_W * scale / f.shape[1]))
            frames.append(Image.fromarray(cv2.resize(f, size, interpolation=cv2.INTER_AREA)))
    finally:
        comp.close()
    buf = io.BytesIO()
    if len(frames) == 1:
        frames[0].save(buf, "WEBP", quality=82)
    else:
        step = int(1000 / FPS)
        last = [step] * len(frames)
        last[-1] = 550  # chwila przerwy, zanim pętla ruszy od nowa
        frames[0].save(buf, "WEBP", save_all=True, append_images=frames[1:], duration=last, loop=0, quality=64, method=2)
    return buf.getvalue()


def thumbnail(kind: str, key: str) -> Path:
    """Miniatura z pamięci podręcznej albo świeżo wyrenderowana."""
    if not valid(kind, key):
        raise KeyError(f"{kind}/{key}")
    d = get_settings().data_dir / "cache" / f"showcase-{__version__}"
    p = d / f"{kind}-{key}.webp"
    if p.exists():
        return p
    with _lock:
        own = _busy.setdefault(p.name, threading.Lock())
    with own:
        if not p.exists():
            d.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(_render(kind, key))
            tmp.replace(p)
    return p


def font_sample(key: str, text: str, weight: int = 700) -> bytes:
    """Nazwa czcionki napisana nią samą (PNG z przezroczystością)."""
    f = fonts.load(key, weight, 44)
    with fonts.RASTER_LOCK:
        x0, y0, x1, y1 = f.getbbox(text)
        im = Image.new("RGBA", (max(1, int(x1 - x0)) + 8, 64), (255, 255, 255, 0))
        ImageDraw.Draw(im).text((4 - x0, 32 - (y0 + y1) / 2), text, font=f, fill=(255, 255, 255, 255))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()
