"""Analiza ujęć: co jest w materiale i które fragmenty są najlepsze do montażu.

Dla każdego klipu liczymy w czasie (kilka próbek na sekundę):
- ruch (zmiana obrazu) i kierunek ruchu kamery (korelacja fazowa) - do cięć "na akcji"
  i dopasowania kierunku przejść do ruchu w kadrze (match cut),
- ostrość (wariancja laplasjanu), ekspozycję i nasycenie barw,
- cięcia wewnątrz klipu (zmiana histogramu) - nie tniemy w poprzek cudzego cięcia,
- obecność mowy w dźwięku (modulacja sylabowa w paśmie głosu).
Na tej podstawie wybieramy najlepsze okna o zadanej długości.
"""

from __future__ import annotations

import colorsys
import json
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from . import ffmpeg

VERSION = 3
SAMPLE_FPS = 6.0
WIDTH = 160


@dataclass
class ClipAnalysis:
    kind: str  # video | image
    duration: float
    width: int
    height: int
    times: list[float] = field(default_factory=list)
    motion: list[float] = field(default_factory=list)  # 0-1 (znormalizowane globalnie)
    sharpness: list[float] = field(default_factory=list)  # 0-1
    brightness: list[float] = field(default_factory=list)  # 0-1
    colorfulness: list[float] = field(default_factory=list)  # 0-1
    pan_x: list[float] = field(default_factory=list)  # przesunięcie obrazu w poziomie (px/s w skali 160 px), + = w prawo
    pan_y: list[float] = field(default_factory=list)
    cuts: list[float] = field(default_factory=list)  # cięcia wewnątrz klipu (s)
    palette: list[str] = field(default_factory=list)  # dominujące kolory #rrggbb
    focus: tuple[float, float] = (0.5, 0.5)  # punkt skupienia uwagi (x, y 0-1)
    speech: float = 0.0  # 0-1 prawdopodobieństwo mowy
    loudness: float = 0.0  # 0-1 średni poziom dźwięku
    version: int = VERSION

    # ------------------------------------------------------------------ podsumowania

    @property
    def orientation(self) -> str:
        r = self.width / max(1, self.height)
        return "pionowe" if r < 0.8 else ("poziome" if r > 1.25 else "kwadrat")

    @property
    def energy(self) -> float:
        """Energia ujęcia 0-1: ile się dzieje (ruch) + żywość barw."""
        if self.kind == "image" or not self.motion:
            return round(0.15 + 0.25 * (np.mean(self.colorfulness) if self.colorfulness else 0.3), 3)
        m = float(np.percentile(self.motion, 70))
        return round(min(1.0, 0.75 * m + 0.25 * float(np.mean(self.colorfulness))), 3)

    @property
    def quality(self) -> float:
        """Jakość techniczna 0-1: ostrość i poprawna ekspozycja."""
        if not self.sharpness:
            return 0.5
        sharp = float(np.percentile(self.sharpness, 60))
        expo = float(np.mean([_exposure_score(b) for b in self.brightness]))
        return round(0.6 * sharp + 0.4 * expo, 3)

    @property
    def main_direction(self) -> str:
        """Dominujący kierunek ruchu kamery: left/right/up/down/static."""
        if not self.pan_x:
            return "static"
        px, py = float(np.median(self.pan_x)), float(np.median(self.pan_y))
        if max(abs(px), abs(py)) < 4:
            return "static"
        if abs(px) >= abs(py):
            return "right" if px > 0 else "left"
        return "down" if py > 0 else "up"

    def label(self) -> str:
        if self.kind == "image":
            b = self.brightness[0] if self.brightness else 0.5
            light = "ciemne" if b < 0.28 else ("jasne" if b > 0.68 else "")
            sharp = "nieostre" if self.quality < 0.35 else ""
            return ", ".join(x for x in ("zdjęcie", self.orientation, light, sharp) if x)
        e = self.energy
        tempo = "statyczne" if e < 0.18 else ("spokojne" if e < 0.38 else ("dynamiczne" if e < 0.62 else "bardzo dynamiczne"))
        bits = [tempo, self.orientation]
        if self.main_direction != "static":
            bits.append({"left": "ruch w lewo", "right": "ruch w prawo", "up": "ruch w górę", "down": "ruch w dół"}[self.main_direction])
        if self.speech > 0.55:
            bits.append("mowa")
        if self.brightness and float(np.mean(self.brightness)) < 0.25:
            bits.append("ciemne")
        return ", ".join(bits)

    # ------------------------------------------------------------------ wybór fragmentów

    def score_curve(self, energy_target: float = 0.5) -> np.ndarray:
        """Ocena każdej próbki: ostrość, ekspozycja, kolor i ruch dopasowany do docelowej energii."""
        if not self.times:
            return np.array([])
        sharp = np.array(self.sharpness)
        expo = np.array([_exposure_score(b) for b in self.brightness])
        col = np.array(self.colorfulness)
        mot = np.array(self.motion)
        # dla dynamicznej rolki ruch jest atutem, dla spokojnej - umiarkowany ruch, bez szarpania
        motion_fit = 1 - np.abs(mot - (0.25 + 0.6 * energy_target)) * 1.4
        return 0.32 * sharp + 0.22 * expo + 0.14 * col + 0.32 * np.clip(motion_fit, 0, 1)

    def best_window(self, length: float, energy_target: float = 0.5, avoid: list[tuple[float, float]] | None = None,
                    action_lead: float = 0.25) -> tuple[float, float]:
        """Najlepszy fragment długości `length` (sekunda startu, ocena 0-1).

        - nie przechodzi przez cięcie wewnątrz klipu,
        - omija fragmenty już użyte (avoid),
        - preferuje start tuż przed szczytem ruchu (cięcie "na akcji").
        """
        if self.kind == "image" or not self.times or self.duration <= length + 0.05:
            return 0.0, self.quality
        t = np.array(self.times)
        sc = self.score_curve(energy_target)
        mot = np.array(self.motion)
        best_s, best_v = 0.0, -1.0
        bounds = [0.0, *self.cuts, self.duration]
        step = 1 / SAMPLE_FPS
        start = 0.0
        while start + length <= self.duration - 0.05:
            end = start + length
            if any(start < c < end - 0.05 for c in self.cuts):
                start += step
                continue
            if avoid and any(start < b and end > a for a, b in avoid):
                start += step
                continue
            m = (t >= start) & (t < end)
            if m.any():
                v = float(sc[m].mean())
                lead = (t >= start + action_lead * 0.5) & (t < start + action_lead * 2.5)
                if lead.any():
                    v += 0.12 * float(mot[lead].max() - mot[m].mean())
                # okna zaczynające się tuż przy początku lub cięciu bywają "rozbiegówką" operatora
                if any(abs(start - b) < 0.15 for b in bounds[:-1]) and start > 0:
                    v -= 0.03
                if v > best_v:
                    best_s, best_v = start, v
            start += step
        return round(best_s, 2), round(max(0.0, best_v), 3)

    def direction_at(self, start: float, end: float) -> str:
        if not self.times:
            return "static"
        t = np.array(self.times)
        m = (t >= start) & (t < end)
        if not m.any():
            return "static"
        px, py = float(np.median(np.array(self.pan_x)[m])), float(np.median(np.array(self.pan_y)[m]))
        if max(abs(px), abs(py)) < 4:
            return "static"
        if abs(px) >= abs(py):
            return "right" if px > 0 else "left"
        return "down" if py > 0 else "up"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["focus"] = list(self.focus)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "ClipAnalysis":
        d = dict(d)
        d["focus"] = tuple(d.get("focus") or (0.5, 0.5))
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def summary(self) -> dict:
        return {
            "rodzaj": self.kind, "dlugosc_s": round(self.duration, 2), "orientacja": self.orientation,
            "energia": self.energy, "jakosc": self.quality, "kierunek_ruchu": self.main_direction,
            "ciecia_w_klipie": len(self.cuts), "mowa": round(self.speech, 2), "paleta": self.palette,
            "punkt_skupienia": [round(self.focus[0], 2), round(self.focus[1], 2)], "opis": self.label(),
        }


# --------------------------------------------------------------------------- miary obrazu


def _exposure_score(b: float) -> float:
    """1 dla dobrze naświetlonego kadru (~0,45), spada dla prześwietleń i niedoświetleń."""
    return float(np.clip(1 - abs(b - 0.47) / 0.42, 0, 1))


def _gray(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def _laplacian_var(g: np.ndarray) -> float:
    lap = -4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:]
    return float(lap.var())


def _colorfulness(rgb: np.ndarray) -> float:
    """Miara Haslera-Süsstrunka, przeskalowana do 0-1."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    rg = r - g
    yb = 0.5 * (r + g) - b
    c = np.sqrt(rg.std() ** 2 + yb.std() ** 2) + 0.3 * np.sqrt(rg.mean() ** 2 + yb.mean() ** 2)
    return float(np.clip(c / 110.0, 0, 1))


def _phase_shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Przesunięcie obrazu b względem a (korelacja fazowa) w pikselach."""
    win = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    A = np.fft.fft2((a - a.mean()) * win)
    B = np.fft.fft2((b - b.mean()) * win)
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-9
    corr = np.abs(np.fft.ifft2(R))
    y, x = np.unravel_index(int(np.argmax(corr)), corr.shape)
    h, w = a.shape
    dy = y if y <= h // 2 else y - h
    dx = x if x <= w // 2 else x - w
    # przesunięcie zawartości obrazu: dodatnie = treść jedzie w prawo/w dół
    return float(-dx), float(-dy)


def _hist(rgb: np.ndarray) -> np.ndarray:
    q = (rgb // 32).astype(np.int32)
    idx = q[..., 0] * 64 + q[..., 1] * 8 + q[..., 2]
    h = np.bincount(idx.ravel(), minlength=512).astype(np.float64)
    return h / h.sum()


def _palette(frames: list[np.ndarray], n: int = 4) -> list[str]:
    """Dominujące kolory (kwantyzacja mediany), posortowane od najbardziej nasyconych."""
    if not frames:
        return []
    mosaic = np.concatenate([f[::4, ::4].reshape(-1, 3) for f in frames[:: max(1, len(frames) // 12)]])
    side = int(np.ceil(np.sqrt(mosaic.shape[0])))
    pad = np.zeros((side * side - mosaic.shape[0], 3))
    img = Image.fromarray(np.concatenate([mosaic, pad]).reshape(side, side, 3).astype(np.uint8))
    q = img.quantize(colors=n + 2, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[: (n + 2) * 3]
    counts = sorted(q.getcolors(), reverse=True)
    cols = []
    for _cnt, i in counts:
        r, g, b = pal[i * 3: i * 3 + 3]
        if r + g + b < 30 and len(counts) > n:  # pomijamy czerń z dopełnienia
            continue
        cols.append((r, g, b))
    cols = cols[:n]
    cols.sort(key=lambda c: -colorsys.rgb_to_hsv(*(v / 255 for v in c))[1])
    return [f"#{r:02x}{g:02x}{b:02x}" for r, g, b in cols]


def _focus_point(rgb: np.ndarray) -> tuple[float, float]:
    """Gdzie patrzy widz: środek ciężkości kontrastowych krawędzi i nasyconych barw (z lekką preferencją środka)."""
    g = _gray(rgb)
    gx = np.abs(np.diff(g, axis=1))[:-1, :]
    gy = np.abs(np.diff(g, axis=0))[:, :-1]
    edge = gx + gy
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = ((mx - mn) / (mx + 1e-6))[:-1, :-1]
    sal = edge * (0.5 + sat)
    h, w = sal.shape
    yy, xx = np.mgrid[0:h, 0:w]
    center = np.exp(-(((xx / w - 0.5) / 0.45) ** 2 + ((yy / h - 0.5) / 0.45) ** 2))
    sal = sal * center
    sal = np.where(sal > np.percentile(sal, 85), sal, 0)
    tot = sal.sum()
    if tot <= 0:
        return 0.5, 0.5
    fx = float((sal * xx).sum() / tot / w)
    fy = float((sal * yy).sum() / tot / h)
    return round(min(0.85, max(0.15, fx)), 3), round(min(0.85, max(0.15, fy)), 3)


# --------------------------------------------------------------------------- czytanie materiału


def read_frames(path: Path, fps: float = SAMPLE_FPS, width: int = WIDTH, max_seconds: float = 240) -> tuple[list[np.ndarray], tuple[int, int]]:
    info = ffmpeg.probe(path)
    dw, dh = info.display_size
    dw, dh = dw or 16, dh or 9
    h = max(2, int(round(width * dh / dw / 2)) * 2)
    cmd = [
        ffmpeg.require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-t", f"{max_seconds:.1f}", "-i", str(path),
        "-vf", f"fps={fps},scale={width}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=900, **ffmpeg._NO_WINDOW)
    if proc.returncode != 0:
        raise ffmpeg.RenderError("Nie można odczytać klatek: " + proc.stderr.decode("utf-8", "replace")[-300:])
    frame_bytes = width * h * 3
    n = len(proc.stdout) // frame_bytes
    arr = np.frombuffer(proc.stdout[: n * frame_bytes], dtype=np.uint8).reshape(n, h, width, 3).astype(np.float32)
    return list(arr), (dw, dh)


def speech_likelihood(path: Path, duration: float) -> tuple[float, float]:
    """(prawdopodobieństwo mowy, poziom dźwięku) - mowa ma modulację energii 2-8 Hz w paśmie 300-3400 Hz."""
    try:
        raw = ffmpeg.read_pcm(path, rate=8000, duration=min(duration, 90))
    except ffmpeg.RenderError:
        return 0.0, 0.0
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
    if x.size < 8000:
        return 0.0, 0.0
    hop = 160  # 20 ms
    n = x.size // hop
    frames = x[: n * hop].reshape(n, hop)
    spec = np.abs(np.fft.rfft(frames * np.hanning(hop), axis=1))
    f = np.fft.rfftfreq(hop, 1 / 8000)
    voice = spec[:, (f >= 300) & (f <= 3400)].sum(axis=1)
    total = spec.sum(axis=1) + 1e-9
    rms = np.sqrt((frames ** 2).mean(axis=1))
    loud = float(np.clip(np.sqrt(np.mean(rms ** 2)) * 6, 0, 1))
    if rms.max() < 0.01:
        return 0.0, loud
    env = voice - voice.mean()
    m = np.abs(np.fft.rfft(env))
    mf = np.fft.rfftfreq(env.size, hop / 8000)
    band = m[(mf >= 2) & (mf <= 8)].sum() / (m[(mf > 0.3) & (mf <= 25)].sum() + 1e-9)
    ratio = float((voice / total).mean())
    active = float((rms > rms.max() * 0.08).mean())
    # mowa: dużo energii w paśmie głosu, sylabowa modulacja, pauzy (nie 100% aktywności jak muzyka)
    score = 1.6 * (band - 0.25) + 0.9 * (ratio - 0.45) + (0.25 if 0.35 < active < 0.92 else -0.15)
    return float(np.clip(score + 0.35, 0, 1)), loud


def analyze_image(path: Path) -> ClipAnalysis:
    with Image.open(path) as im:
        from PIL import ImageOps

        im = ImageOps.exif_transpose(im).convert("RGB")
        w, h = im.size
        small = im.resize((WIDTH, max(2, int(WIDTH * h / w))), Image.Resampling.BOX)
    rgb = np.asarray(small, dtype=np.float32)
    g = _gray(rgb)
    sharp = float(np.clip(np.log1p(_laplacian_var(g)) / 7.0, 0, 1))
    return ClipAnalysis(
        kind="image", duration=0.0, width=w, height=h, sharpness=[sharp], brightness=[float(g.mean() / 255)],
        colorfulness=[_colorfulness(rgb)], palette=_palette([rgb]), focus=_focus_point(rgb),
    )


def analyze_video(path: Path) -> ClipAnalysis:
    info = ffmpeg.probe(path)
    frames, (dw, dh) = read_frames(path)
    duration = info.duration or len(frames) / SAMPLE_FPS
    if not frames:
        raise ffmpeg.RenderError("Klip nie zawiera klatek wideo")
    grays = [_gray(f) for f in frames]
    times = [round(i / SAMPLE_FPS, 3) for i in range(len(frames))]
    sharp_raw = np.array([np.log1p(_laplacian_var(g)) for g in grays])
    bright = [float(g.mean() / 255) for g in grays]
    col = [_colorfulness(f) for f in frames]
    diffs = [0.0] + [float(np.abs(grays[i] - grays[i - 1]).mean()) for i in range(1, len(grays))]
    hists = [_hist(f) for f in frames]
    hd = [0.0] + [float(np.abs(hists[i] - hists[i - 1]).sum()) for i in range(1, len(hists))]
    cuts = []
    for i in range(1, len(hd)):
        local = np.median(hd[max(1, i - 6): i + 6]) if len(hd) > 2 else 0
        if hd[i] > 0.55 and hd[i] > 3 * local:
            cuts.append(round(times[i] - 0.5 / SAMPLE_FPS, 2))
    pans_x, pans_y = [0.0], [0.0]
    for i in range(1, len(grays)):
        if times[i] - 0.5 / SAMPLE_FPS in cuts:
            pans_x.append(0.0)
            pans_y.append(0.0)
            continue
        dx, dy = _phase_shift(grays[i - 1], grays[i])
        pans_x.append(dx * SAMPLE_FPS)
        pans_y.append(dy * SAMPLE_FPS)
    # ruch: różnica klatek bez skoków na cięciach, skala absolutna (25 = bardzo dużo)
    mot = np.array(diffs)
    for c in cuts:
        k = int(round((c + 0.5 / SAMPLE_FPS) * SAMPLE_FPS))
        if 0 <= k < mot.size:
            mot[k] = mot[k - 1] if k > 0 else 0
    mot = np.clip(mot / 22.0, 0, 1)
    if mot.size > 1:
        mot[0] = mot[1]
    sharp = np.clip((sharp_raw - 2.0) / 5.0, 0, 1)
    speech, loud = speech_likelihood(path, duration) if info.has_audio else (0.0, 0.0)
    mid = frames[len(frames) // 2]
    return ClipAnalysis(
        kind="video", duration=round(duration, 3), width=int(dw), height=int(dh), times=times,
        motion=[round(float(v), 3) for v in mot], sharpness=[round(float(v), 3) for v in sharp],
        brightness=[round(v, 3) for v in bright], colorfulness=[round(v, 3) for v in col],
        pan_x=[round(v, 1) for v in pans_x], pan_y=[round(v, 1) for v in pans_y], cuts=cuts,
        palette=_palette(frames), focus=_focus_point(mid), speech=round(speech, 3), loudness=round(loud, 3),
    )


def analyze(path: Path, kind: str) -> ClipAnalysis:
    if kind == "image":
        return analyze_image(path)
    if kind == "video":
        return analyze_video(path)
    raise ValueError("Analiza dotyczy zdjęć i wideo")


def load_cached(cache_file: Path) -> ClipAnalysis | None:
    try:
        d = json.loads(cache_file.read_text(encoding="utf-8"))
        if d.get("version") != VERSION:
            return None
        return ClipAnalysis.from_dict(d)
    except (OSError, ValueError, TypeError):
        return None


def save_cached(cache_file: Path, a: ClipAnalysis) -> None:
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(a.to_dict()), encoding="utf-8")
