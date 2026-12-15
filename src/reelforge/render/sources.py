"""Źródła obrazu scen: zdjęcia, gradienty i klipy wideo z rampą prędkości.

Klipy dekodujemy sekwencyjnie (potok z ffmpeg), a czas materiału liczymy z krzywej prędkości:
- zwolnienie: brakujące klatki powstają z przepływu optycznego (płynne slow-motion, bez "duchów"),
- przyspieszenie: klatki uśredniamy w czasie otwarcia migawki (naturalne rozmycie ruchu).
"""

from __future__ import annotations

import subprocess
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

import cv2
import numpy as np
from PIL import Image, ImageOps

from ..brand import BrandKit, hex_to_rgb
from . import easing as ez
from . import ffmpeg, looks
from .ffmpeg import RenderError

Frame = np.ndarray  # (H, W, 3) uint8 RGB


# --------------------------------------------------------------------------- prędkość


def _ramp_curve(name: str, u: np.ndarray) -> np.ndarray:
    """Mnożnik prędkości w chwili u (0-1) trwania sceny."""
    s = lambda a, b: np.clip((u - a) / (b - a), 0, 1) ** 2 * (3 - 2 * np.clip((u - a) / (b - a), 0, 1))  # noqa: E731
    if name == "fast_slow":
        return 2.6 + (0.4 - 2.6) * s(0.2, 0.5)
    if name == "slow_fast":
        return 0.4 + (2.6 - 0.4) * s(0.5, 0.8)
    if name == "slow_middle":
        return 2.3 + (0.35 - 2.3) * (s(0.15, 0.38) - s(0.62, 0.85))
    if name == "velocity":  # "velocity edit": naprzemienne szarpnięcia i zawieszenia
        return 1.15 + 1.05 * np.sign(np.cos(u * np.pi * 6)) * np.abs(np.cos(u * np.pi * 6)) ** 0.5
    return np.ones_like(u)


def source_times(duration: float, speed: float, ramp: str, frames: int) -> np.ndarray:
    """Sekunda materiału (od początku fragmentu) dla każdej klatki wyjściowej."""
    fine = max(frames, 2) * 8
    u = (np.arange(fine) + 0.5) / fine
    v = _ramp_curve(ramp, u) * speed
    cum = np.concatenate([[0.0], np.cumsum(v)]) * duration / fine
    return np.interp(np.arange(frames) / max(1, frames), np.linspace(0, 1, fine + 1), cum)


def ramp_factor(ramp: str) -> float:
    """Ile materiału zużywa rampa względem stałej prędkości."""
    return float(_ramp_curve(ramp, (np.arange(400) + 0.5) / 400).mean())


# --------------------------------------------------------------------------- interpolacja klatek


_dis = threading.local()


class FramePair:
    """Dwie sąsiednie klatki klipu; przepływ optyczny liczony raz, na żądanie."""

    def __init__(self, a: Frame, b: Frame):
        self.a, self.b = a, b
        self._flow: np.ndarray | None = None
        self._ok = True
        self._lock = threading.Lock()

    def _compute(self) -> None:
        h, w = self.a.shape[:2]
        k = max(1, round(w / 270))
        sw, sh = max(16, w // k), max(16, h // k)
        ga, gb = (cv2.cvtColor(cv2.resize(f, (sw, sh), interpolation=cv2.INTER_AREA), cv2.COLOR_RGB2GRAY) for f in (self.a, self.b))
        if not hasattr(_dis, "calc"):
            _dis.calc = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        fl = _dis.calc.calc(ga, gb, None)
        # kontrola: klatka A przesunięta przepływem powinna przypominać B (inaczej to cięcie albo błysk)
        gx, gy = np.meshgrid(np.arange(sw, dtype=np.float32), np.arange(sh, dtype=np.float32))
        back = cv2.remap(gb, gx + fl[..., 0], gy + fl[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        err = float(cv2.absdiff(back, ga).mean())
        raw = float(cv2.absdiff(gb, ga).mean())
        self._ok = err < 9 and (raw < 4 or err < raw * 0.85)
        fl = cv2.GaussianBlur(fl, (0, 0), 1.2)
        self._flow = fl * np.array([w / sw, h / sh], np.float32)

    def at(self, t: float) -> Frame:
        if t < 0.04:
            return self.a
        if t > 0.96:
            return self.b
        with self._lock:
            if self._flow is None:
                self._compute()
        if not self._ok:
            return self.a if t < 0.5 else self.b
        h, w = self.a.shape[:2]
        fl = self._flow
        assert fl is not None
        # siatkę przesunięć budujemy w małej skali i powiększamy - różnicy nie widać, a jest kilka razy szybciej
        big = cv2.resize(fl, (w, h), interpolation=cv2.INTER_LINEAR)
        gx, gy = _grid(w, h)
        a = cv2.remap(self.a, gx - big[..., 0] * t, gy - big[..., 1] * t, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        b = cv2.remap(self.b, gx + big[..., 0] * (1 - t), gy + big[..., 1] * (1 - t), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        return cv2.addWeighted(a, 1 - t, b, t, 0)


_grids: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]] = {}


def _grid(w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    g = _grids.get((w, h))
    if g is None:
        gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        g = _grids[(w, h)] = (gx, gy)
        while len(_grids) > 6:
            _grids.pop(next(iter(_grids)))
    return g


def average(frames: list[Frame]) -> Frame:
    if len(frames) == 1:
        return frames[0]
    acc = np.zeros(frames[0].shape, np.float32)
    for f in frames:
        cv2.accumulate(f, acc)
    return cv2.convertScaleAbs(acc, alpha=1 / len(frames))


# --------------------------------------------------------------------------- interfejs


class Source(Protocol):
    """Źródło obrazu sceny. `fetch` woła się po kolei, `resolve` może działać w wielu wątkach."""

    still: bool

    def fetch(self, i: int) -> Any: ...

    def resolve(self, token: Any) -> Frame: ...

    def close(self) -> None: ...


@dataclass
class StillSource:
    image: Frame
    still: bool = True

    def fetch(self, i: int) -> Any:
        return None

    def resolve(self, token: Any) -> Frame:
        return self.image

    def close(self) -> None:
        pass


@dataclass
class CallbackSource:
    """Klatki na żądanie (podgląd w edytorze): funkcja sekunda materiału -> obraz."""

    times: np.ndarray
    start: float
    get: Callable[[float], Frame]
    still: bool = False

    def fetch(self, i: int) -> Any:
        return self.start + float(self.times[min(max(0, i), len(self.times) - 1)])

    def resolve(self, token: Any) -> Frame:
        return self.get(token)

    def close(self) -> None:
        pass


def filter_path(p: Path) -> str:
    """Ścieżka jako wartość opcji filtra ffmpeg (dwukropek dysku Windows wymaga ucieczki)."""
    return "'" + p.resolve().as_posix().replace("'", r"'\\\''").replace(":", r"\:") + "'"


HDR_TO_SDR = ("zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=mobius:param=0.4:desat=0,"
              "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


class VideoSource:
    """Klip dekodowany na bieżąco w rozmiarze potrzebnym scenie."""

    still = False

    def __init__(self, path: Path, start: float, times: np.ndarray, size: tuple[int, int], *, focus: tuple[float, float] | None = None,
                 cover: bool = True, lut: Path | None = None, stabilize: Path | None = None):
        info = ffmpeg.stream_info(path)
        w, h = size
        self.size = size
        self.times = times
        native = info.fps or 30.0
        self.rate = 30.0 if abs(native - 30) < 0.2 else 60.0 if native > 55 else round(native, 3)
        step = float(np.diff(times).max()) if len(times) > 1 else 1 / 30
        if self.rate > 30 and step >= 1 / 31:  # nadmiar klatek przydaje się tylko w zwolnieniu
            self.rate = 30.0 if float(np.diff(times).min()) >= 1 / 31 else self.rate
        fx, fy = focus or (0.5, 0.5)
        chain = []
        if info.hdr:
            chain.append(HDR_TO_SDR)
        if stabilize is not None:
            chain.append(f"vidstabtransform=input={filter_path(stabilize)}:smoothing=18:zoom=2:optzoom=1,unsharp=5:5:0.4")
        chain.append(f"fps={self.rate}")
        if cover:
            chain.append(f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=bicubic,"
                         f"crop={w}:{h}:x='max(0,min(iw-ow,{fx:.4f}*iw-ow/2))':y='max(0,min(ih-oh,{fy:.4f}*ih-oh/2))'")
        else:
            chain.append(f"scale={w}:{h}:flags=bicubic")
        chain.append("setsar=1,format=rgb24")
        if lut is not None:
            chain.append(f"lut3d=file={filter_path(lut)}:interp=tetrahedral")
        # zapas na koniec klipu: zapętlenie, żeby scena nigdy nie została bez obrazu
        cmd = [ffmpeg.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{max(0.0, start):.3f}", "-stream_loop", "-1", "-i", str(path),
               "-an", "-sn", "-vf", ",".join(chain), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, bufsize=w * h * 3, **ffmpeg.NO_WINDOW)
        self._buf: OrderedDict[int, Frame] = OrderedDict()
        self._pairs: OrderedDict[int, FramePair] = OrderedDict()
        self._next = 0
        self._last: Frame | None = None
        self.name = path.name

    def _read(self, k: int) -> Frame:
        while self._next <= k:
            assert self.proc.stdout is not None
            n = self.size[0] * self.size[1] * 3
            data = self.proc.stdout.read(n)
            if len(data) < n:
                if self._last is None:
                    err = (self.proc.stderr.read() if self.proc.stderr else b"").decode("utf-8", "replace").strip()[-400:]
                    raise RenderError(f"Nie można odczytać klipu {self.name}: {err or 'brak klatek'}")
                fr = self._last  # koniec pliku - zatrzymana ostatnia klatka
            else:
                fr = np.frombuffer(data, np.uint8).reshape(self.size[1], self.size[0], 3)
            self._last = fr
            self._buf[self._next] = fr
            self._next += 1
            while len(self._buf) > 8:
                self._buf.popitem(last=False)
        return self._buf.get(k) if k in self._buf else next(iter(self._buf.values()))  # type: ignore[return-value]

    def fetch(self, i: int) -> Any:
        i = min(max(0, i), len(self.times) - 1)
        pos = float(self.times[i]) * self.rate
        nxt = float(self.times[i + 1]) * self.rate if i + 1 < len(self.times) else pos + 1
        step = nxt - pos
        if step >= 1.7:  # przyspieszenie: migawka obejmuje połowę drogi do następnej klatki
            a = int(round(pos))
            cnt = min(5, max(2, int(round(step * 0.6))))
            return [self._read(a + q) for q in range(cnt)]
        if step >= 0.97:
            return [self._read(int(round(pos)))]
        k = int(pos)
        fr = pos - k
        if fr < 0.04:
            return [self._read(k)]
        pair = self._pairs.get(k)
        if pair is None:
            a = self._read(k)
            pair = self._pairs[k] = FramePair(a, self._read(k + 1))
            while len(self._pairs) > 3:
                self._pairs.popitem(last=False)
        return pair, fr

    def resolve(self, token: Any) -> Frame:
        if isinstance(token, tuple):
            return token[0].at(token[1])
        return average(token)

    def close(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass
        for p in (self.proc.stdout, self.proc.stderr):
            if p is not None:
                p.close()
        self.proc.wait()


# --------------------------------------------------------------------------- zdjęcia i tła


def load_image(path_or_img: Path | Image.Image) -> Frame:
    if isinstance(path_or_img, Image.Image):
        im = path_or_img
    else:
        im = Image.open(path_or_img)
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P", "PA"):
        rgba = im.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, (244, 244, 247, 255))  # zdjęcie produktu bez tła - jasne studio
        bg.alpha_composite(rgba)
        im = bg
    return np.asarray(im.convert("RGB"))


def fit_size(src: tuple[int, int], box: tuple[int, int], cover: bool) -> tuple[int, int]:
    """Rozmiar obrazu wpisanego w pole (contain) albo wypełniającego je (cover)."""
    r = (max if cover else min)(box[0] / src[0], box[1] / src[1])
    return max(2, round(src[0] * r)), max(2, round(src[1] * r))


def resize(img: Frame, size: tuple[int, int]) -> Frame:
    if (img.shape[1], img.shape[0]) == size:
        return img
    inter = cv2.INTER_AREA if size[0] < img.shape[1] else cv2.INTER_CUBIC
    return cv2.resize(img, size, interpolation=inter)


def gradient(size: tuple[int, int], c1: str, c2: str, glow: str | None = None) -> Frame:
    """Tło marki: miękki gradient z poświatami i drobnym ditheringiem (bez pasów na gładkich przejściach)."""
    w, h = size
    sw, sh = max(8, w // 4), max(8, h // 4)
    a, b = (np.asarray(hex_to_rgb(c), np.float32) for c in (c1, c2))
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    u, v = xx / sw, yy / sh
    t = np.clip(v * 0.85 + u * 0.15, 0, 1)
    t = (t * t * (3 - 2 * t))[..., None]
    img = a * (1 - t) + b * t
    tint = np.asarray(hex_to_rgb(glow), np.float32) if glow else np.full(3, 255, np.float32)
    asp = h / w
    for cx, cy, r, s in ((0.25, 0.12, 0.62, 0.42), (0.95, 0.9, 0.55, 0.26)):
        d = np.sqrt((u - cx) ** 2 + ((v - cy) * asp) ** 2) / r
        g = (np.exp(-(d ** 2) * 2.2) * s)[..., None]
        img = img * (1 - g) + tint * g
    big = cv2.resize(img, (w, h), interpolation=cv2.INTER_CUBIC)
    big += np.random.default_rng(1).uniform(-0.8, 0.8, big.shape).astype(np.float32)
    return np.clip(big, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------- ocena klatek do wyrównania koloru


@dataclass
class BalanceCache:
    """Korekta ekspozycji i bieli liczona raz na materiał (spójna między scenami z tego samego klipu)."""

    strength: float = 0.0
    items: dict[str, looks.Balance] = field(default_factory=dict)

    def get(self, key: str, frames: Callable[[], list[Frame]]) -> looks.Balance | None:
        if self.strength <= 0:
            return None
        if key not in self.items:
            try:
                self.items[key] = looks.measure(frames(), self.strength)
            except (RenderError, OSError, ValueError):
                self.items[key] = looks.Balance()
        return self.items[key]


def sample_frames(path: Path, start: float, span: float, work: Path, n: int = 3) -> list[Frame]:
    out = []
    for q in range(n):
        dest = work / f"bal_{abs(hash((str(path), round(start, 2), q))) % 10**10}.jpg"
        try:
            ffmpeg.extract_frame(path, start + span * (q + 0.5) / n, dest, width=240)
            with Image.open(dest) as im:
                out.append(np.asarray(im.convert("RGB")))
        except (RenderError, OSError):
            continue
        finally:
            dest.unlink(missing_ok=True)
    return out


def background_frame(brand: BrandKit, size: tuple[int, int], kind: str, c1: str | None, c2: str | None) -> Frame:
    a = c1 or (brand.secondary_color if kind != "color" else brand.dark_color)
    b = c2 or (brand.dark_color if kind != "color" else a)
    if kind == "color":
        out = np.empty((size[1], size[0], 3), np.uint8)
        out[:] = hex_to_rgb(a)
        return out
    return gradient(size, a, b, brand.primary_color)


__all__ = ["BalanceCache", "CallbackSource", "Frame", "Source", "StillSource", "VideoSource", "average", "background_frame", "ez", "fit_size",
           "gradient", "load_image", "ramp_factor", "resize", "sample_frames", "source_times"]
