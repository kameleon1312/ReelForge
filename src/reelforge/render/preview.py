"""Podgląd klatki scenariusza na żywo w edytorze - ten sam silnik, który renderuje film."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from ..brand import BrandKit, hex_to_rgb
from .engine import Composer, FrameMedia
from .storyboard import Storyboard

FrameResolver = Callable[[str, float], Image.Image | None]  # (asset_id, sekunda klipu) -> klatka


def fit_canvas(img: Image.Image, size: tuple[int, int], fit: str, dark: str = "#0E0E16") -> Image.Image:
    """Dopasowanie obrazu do kadru: cover (kadrowanie), contain_blur (rozmyte tło), contain (pasy)."""
    W, H = size
    img = ImageOps.exif_transpose(img).convert("RGB")
    if fit == "cover":
        return ImageOps.fit(img, (W, H), Image.Resampling.LANCZOS, centering=(0.5, 0.45))
    if fit == "contain_blur":
        small = ImageOps.fit(img, (max(1, W // 8), max(1, H // 8)), Image.Resampling.BILINEAR)
        bg = small.filter(ImageFilter.GaussianBlur(6)).resize((W, H), Image.Resampling.BICUBIC)
        bg = ImageEnhance.Brightness(bg).enhance(0.78)
    else:
        bg = Image.new("RGB", (W, H), hex_to_rgb(dark))
    fg = ImageOps.contain(img, (W, H), Image.Resampling.LANCZOS)
    bg.paste(fg, ((W - fg.width) // 2, (H - fg.height) // 2))
    return bg


def render_frame(
    sb: Storyboard,
    scene_index: int,
    t: float,
    brand: BrandKit,
    frame_of: FrameResolver,
    logo: Path | None = None,
    width: int = 540,
    beats: list[float] | None = None,
) -> Image.Image:
    """Klatka w chwili t sceny - z przejściem, efektami, tekstami i napisami, dokładnie jak w filmie."""
    i = max(0, min(scene_index, len(sb.scenes) - 1))
    t = max(0.0, min(t, sb.scenes[i].duration - 0.01))
    comp = Composer(sb, brand, FrameMedia(frame_of), logo=logo, width=width, beats=beats)
    try:
        return Image.fromarray(comp.frame(comp.S[i] / sb.fps + t))
    finally:
        comp.close()
