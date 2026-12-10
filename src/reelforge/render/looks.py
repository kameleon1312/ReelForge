"""Filtry kolorystyczne ("looki"): łańcuchy ffmpeg do renderu i przybliżenia Pillow do podglądu."""

from __future__ import annotations

from PIL import Image, ImageEnhance, ImageFilter, ImageOps

LOOK_LABELS: dict[str, str] = {
    "none": "Bez filtra",
    "vivid": "Żywe kolory",
    "warm": "Ciepły",
    "cool": "Chłodny",
    "cinematic": "Filmowy (teal & orange)",
    "bw": "Czarno-biały",
    "vintage": "Vintage",
    "matte": "Matowy",
    "bright": "Jasny i świeży",
    "moody": "Nastrojowy",
}

LOOK_FILTERS: dict[str, str] = {
    "none": "",
    "vivid": "eq=saturation=1.35:contrast=1.08",
    "warm": "colorbalance=rs=0.07:gs=0.02:bs=-0.07:rm=0.05:bm=-0.05,eq=saturation=1.08",
    "cool": "colorbalance=rs=-0.06:bs=0.08:rm=-0.04:bm=0.06,eq=saturation=1.02",
    "cinematic": "colorbalance=rs=-0.06:bs=0.08:rh=0.08:bh=-0.07,eq=contrast=1.1:saturation=0.92",
    "bw": "hue=s=0,eq=contrast=1.15",
    "vintage": "curves=preset=vintage,eq=saturation=0.88",
    "matte": "curves=all='0/0.07 0.5/0.5 1/0.93',eq=saturation=0.9",
    "bright": "eq=brightness=0.04:gamma=1.08:saturation=1.12",
    "moody": "eq=brightness=-0.03:contrast=1.12:saturation=0.78,vignette=angle=PI/4.5",
}


def ffmpeg_filter(look: str | None) -> str:
    return LOOK_FILTERS.get(look or "none", "")


def _balance(img: Image.Image, r: float, g: float, b: float) -> Image.Image:
    ch = img.split()
    out = [c.point(lambda v, k=k: max(0, min(255, int(v * (1 + k))))) for c, k in zip(ch[:3], (r, g, b))]
    return Image.merge("RGB", out)


def apply_preview(img: Image.Image, look: str | None) -> Image.Image:
    """Szybkie przybliżenie filtra do podglądu w edytorze (Pillow)."""
    look = look or "none"
    img = img.convert("RGB")
    if look == "vivid":
        img = ImageEnhance.Contrast(ImageEnhance.Color(img).enhance(1.35)).enhance(1.08)
    elif look == "warm":
        img = ImageEnhance.Color(_balance(img, 0.08, 0.02, -0.08)).enhance(1.08)
    elif look == "cool":
        img = _balance(img, -0.06, 0.0, 0.09)
    elif look == "cinematic":
        img = ImageEnhance.Contrast(ImageEnhance.Color(_balance(img, 0.03, -0.01, 0.04)).enhance(0.92)).enhance(1.1)
    elif look == "bw":
        img = ImageEnhance.Contrast(ImageOps.grayscale(img).convert("RGB")).enhance(1.15)
    elif look == "vintage":
        img = ImageEnhance.Color(_balance(img, 0.06, 0.03, -0.1)).enhance(0.85)
        img = img.point(lambda v: int(18 + v * 0.88))
    elif look == "matte":
        img = ImageEnhance.Color(img.point(lambda v: int(18 + v * 0.86))).enhance(0.9)
    elif look == "bright":
        img = ImageEnhance.Color(ImageEnhance.Brightness(img).enhance(1.08)).enhance(1.12)
    elif look == "moody":
        img = ImageEnhance.Color(ImageEnhance.Contrast(ImageEnhance.Brightness(img).enhance(0.94)).enhance(1.12)).enhance(0.78)
        img = _vignette(img)
    return img


def _vignette(img: Image.Image) -> Image.Image:
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    from PIL import ImageDraw

    ImageDraw.Draw(mask).ellipse((-w * 0.25, -h * 0.15, w * 1.25, h * 1.15), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(w, h) // 8))
    dark = ImageEnhance.Brightness(img).enhance(0.55)
    return Image.composite(img, dark, mask)
