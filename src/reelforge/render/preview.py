"""Szybki podgląd klatki scenariusza (Pillow) - na żywo w edytorze, bez renderu ffmpeg."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageOps

from ..brand import BrandKit, hex_to_rgb
from .looks import apply_preview
from .storyboard import Storyboard
from .subtitles import cue_words, highlight_color, word_layer
from .text import clean_text, safe_area, text_layer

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


def _motion_crop(img: Image.Image, motion: str, p: float) -> Image.Image:
    """Przybliżenie ruchu kamery (Ken Burns) w chwili p (0-1)."""
    W, H = img.size
    e = p * p * (3 - 2 * p)
    if motion == "zoom_in":
        z, cx, cy = 1 + 0.14 * e, 0.5, 0.5
    elif motion == "zoom_out":
        z, cx, cy = 1.14 - 0.14 * e, 0.5, 0.5
    elif motion in ("pan_left", "pan_right", "pan_up", "pan_down"):
        z = 1.15
        k = (1 - e) if motion in ("pan_left", "pan_up") else e
        cx, cy = (k, 0.5) if motion in ("pan_left", "pan_right") else (0.5, k)
    else:
        return img
    cw, ch = W / z, H / z
    x0, y0 = (W - cw) * cx, (H - ch) * cy
    return img.crop((int(x0), int(y0), int(x0 + cw), int(y0 + ch))).resize((W, H), Image.Resampling.BILINEAR)


def _gradient(size: tuple[int, int], c1: str, c2: str, glow: str | None = None) -> Image.Image:
    """Ten sam gradient z poświatą marki co w renderze (liczony w małej skali - szybko)."""
    W, H = size
    w, h = max(1, W // 6), max(1, H // 6)
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    col = Image.new("RGB", (1, 256))
    for y in range(256):
        t = y / 255
        t = t * t * (3 - 2 * t)
        col.putpixel((0, y), tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    img = col.resize((w, h), Image.Resampling.BICUBIC)
    mask = Image.new("L", (w, h), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse((-w * 0.35, -h * 0.2, w * 0.95, h * 0.5), fill=95)
    d.ellipse((w * 0.4, h * 0.7, w * 1.4, h * 1.2), fill=55)
    mask = mask.filter(ImageFilter.GaussianBlur(max(1, w // 5)))
    tint = hex_to_rgb(glow) if glow else (255, 255, 255)
    img = Image.composite(Image.new("RGB", (w, h), tint), img, mask)
    return img.resize((W, H), Image.Resampling.BICUBIC)


def _dim(size: tuple[int, int], strength: float) -> Image.Image:
    W, H = size
    base = int(255 * strength * 0.55)
    g = Image.new("L", (1, 256))
    for y in range(256):
        t = y / 255
        edge = max(0.0, 1 - t / 0.3) ** 2 + max(0.0, (t - 0.55) / 0.45) ** 1.6
        g.putpixel((0, y), min(235, int(base + 255 * strength * 0.75 * edge)))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.putalpha(g.resize((W, H), Image.Resampling.BICUBIC))
    return layer


def render_frame(
    sb: Storyboard,
    scene_index: int,
    t: float,
    brand: BrandKit,
    frame_of: FrameResolver,
    logo: Path | None = None,
    width: int = 540,
) -> Image.Image:
    W, H = sb.size
    scene_index = max(0, min(scene_index, len(sb.scenes) - 1))
    sc = sb.scenes[scene_index]
    t = max(0.0, min(t, sc.duration - 0.01))
    bg = sc.background

    base: Image.Image | None = None
    if bg.type == "asset" and bg.asset_id:
        src = frame_of(bg.asset_id, bg.start + t * bg.speed)
        if src is not None:
            base = fit_canvas(src, (W, H), bg.fit, brand.dark_color)
            if src.info.get("kind") != "video":
                base = _motion_crop(base, bg.motion, t / max(0.01, sc.duration))
    if base is None:
        c1 = bg.color or (brand.secondary_color if bg.type != "color" else brand.dark_color)
        c2 = bg.color2 or (brand.dark_color if bg.type != "color" else c1)
        base = _gradient((W, H), c1, c2, brand.primary_color)
    base = apply_preview(base, sb.scene_look(sc)).convert("RGBA")
    if sc.dim > 0.01:
        base.alpha_composite(_dim((W, H), sc.dim))

    for ov in sc.texts:
        end = ov.end if ov.end is not None else sc.duration
        if ov.start <= t <= end:
            base.alpha_composite(text_layer(ov.text, ov.style, brand, (W, H), ov.position))

    gt = sb.scene_starts()[scene_index] + t
    for cue in sb.subtitles:
        if cue.start <= gt < cue.end:
            if sb.subtitle_style == "classic":
                base.alpha_composite(text_layer(cue.text, "caption", brand, (W, H), sb.subtitle_position))
            else:
                words = cue_words(cue)
                act = next((i for i, w in reversed(list(enumerate(words))) if w.start <= gt), 0)
                if sb.subtitle_style == "karaoke":
                    toks = [clean_text(w.text) or "·" for w in words]
                    base.alpha_composite(word_layer(toks, act, (W, H), sb.subtitle_position, highlight_color(brand)))
                elif words:
                    tok = (clean_text(words[act].text) or "·").upper()
                    base.alpha_composite(word_layer([tok], 0, (W, H), sb.subtitle_position, highlight_color(brand),
                                                    weight="Black", size=112, min_size=60, all_highlight=len(tok) >= 7))
            break

    if sb.progress_bar:
        total = sb.total_duration
        d = ImageDraw.Draw(base)
        d.rectangle((0, 0, W, 9), fill=(255, 255, 255, 70))
        d.rectangle((0, 0, int(W * gt / max(0.01, total)), 9), fill=(*hex_to_rgb(brand.primary_color), 255))

    use_logo = brand.watermark if sb.watermark is None else sb.watermark
    if use_logo and logo and logo.exists():
        with Image.open(logo) as lg:
            lg = lg.convert("RGBA")
            tw = int(W * 0.15)
            lg = lg.resize((tw, max(1, int(lg.height * tw / lg.width))), Image.Resampling.LANCZOS)
            sa = safe_area(W, H)
            base.alpha_composite(lg, (sa.left, int(sa.top * 0.45)))

    out = base.convert("RGB")
    if width and width < W:
        out = out.resize((width, int(H * width / W)), Image.Resampling.LANCZOS)
    return out
