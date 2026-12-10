"""Typografia: renderowanie bloków tekstu (Pillow) w stylach marki.

Tekst rysujemy w Pillow zamiast `drawtext` w ffmpeg - daje to pełną kontrolę nad
zawijaniem, polskimi znakami, tłem pod liniami, obrysem i automatycznym
dopasowaniem rozmiaru czcionki.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ..brand import BrandKit, hex_to_rgb, readable_on
from ..config import get_settings

WEIGHTS = ("Regular", "Medium", "SemiBold", "Bold", "ExtraBold", "Black")
FALLBACK_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


@lru_cache(maxsize=256)
def font(weight: str, size: int) -> ImageFont.FreeTypeFont:
    fonts_dir = Path(get_settings().fonts_dir)
    for ext in ("ttf", "otf"):
        p = fonts_dir / f"Montserrat-{weight}.{ext}"
        if p.exists():
            return ImageFont.truetype(str(p), size)
    for p in FALLBACK_FONTS:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default(size)


def clean_text(text: str) -> str:
    """Usuwa emoji i symbole, których czcionka nie ma (w podpisach emoji zostają)."""
    out = []
    for ch in text:
        cp = ord(ch)
        if cp > 0xFFFF or cp in (0xFE0F, 0x200D, 0x20E3):
            continue
        if unicodedata.category(ch) == "So" or 0x2190 <= cp <= 0x2BFF:
            continue
        out.append(ch)
    return "\n".join(" ".join(line.split()) for line in "".join(out).split("\n")).strip()


def text_width(f: ImageFont.FreeTypeFont, s: str) -> float:
    return f.getlength(s)


NBSP = "\u00a0"
_ORPHAN = re.compile(r"(?:(?<=\s)|^)([aiouwzAIOUWZ]|\d{1,3}|[-–—])\s+")


def bind_orphans(text: str) -> str:
    """Polska typografia: jednoliterowe spójniki i liczby nie zostają na końcu linii."""
    return _ORPHAN.sub(lambda m: m.group(1) + NBSP, text)


def wrap(text: str, f: ImageFont.FreeTypeFont, max_width: float) -> list[str]:
    lines: list[str] = []
    for para in bind_orphans(text).split("\n"):
        words = [w for w in re.split(r"[ \t]+", para) if w]
        if not words:
            lines.append("")
            continue
        cur = ""
        for w in words:
            # bardzo długie słowo - łamiemy znakowo
            while text_width(f, w) > max_width and len(w) > 1:
                cut = len(w)
                while cut > 1 and text_width(f, w[:cut] + "-") > max_width:
                    cut -= 1
                if cur:
                    lines.append(cur)
                    cur = ""
                lines.append(w[:cut] + "-")
                w = w[cut:]
            cand = f"{cur} {w}".strip()
            if text_width(f, cand) <= max_width:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = w
        lines.append(cur)
    # nie zostawiamy pojedynczego krótkiego słowa w ostatniej linii, jeśli się da
    if len(lines) >= 2 and len(lines[-1].split()) == 1 and len(lines[-2].split()) > 2:
        prev = lines[-2].split()
        cand_last = f"{prev[-1]} {lines[-1]}"
        if text_width(f, cand_last) <= max_width:
            lines[-2] = " ".join(prev[:-1])
            lines[-1] = cand_last
    return lines


def fit(text: str, weight: str, max_width: float, max_lines: int, size: int, min_size: int) -> tuple[ImageFont.FreeTypeFont, list[str]]:
    s = size
    while s > min_size:
        f = font(weight, s)
        lines = wrap(text, f, max_width)
        if len(lines) <= max_lines:
            return f, lines
        s -= 2
    f = font(weight, min_size)
    return f, wrap(text, f, max_width)


# --------------------------------------------------------------------------- style


@dataclass(frozen=True)
class Style:
    weight: str
    size: int
    min_size: int
    max_lines: int
    upper: bool = False
    mode: str = "plain"  # plain | lines_bg | panel | pill | stroke
    line_spacing: float = 1.12


STYLES: dict[str, Style] = {
    "hook": Style("Black", 96, 56, 4, upper=True, mode="lines_bg", line_spacing=1.05),
    "title": Style("ExtraBold", 84, 50, 4, mode="plain"),
    "body": Style("SemiBold", 58, 38, 7, mode="panel", line_spacing=1.22),
    "caption": Style("ExtraBold", 66, 44, 3, mode="stroke"),
    "price": Style("Black", 104, 60, 2, mode="pill"),
    "cta": Style("ExtraBold", 64, 40, 2, upper=True, mode="pill"),
    "badge": Style("ExtraBold", 40, 28, 1, upper=True, mode="pill"),
    "small": Style("SemiBold", 36, 26, 3, mode="plain"),
}

STYLE_NAMES = tuple(STYLES)


def _rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    return (*hex_to_rgb(hex_color), alpha)


def scale_style(st: Style, scale: float) -> Style:
    return Style(
        st.weight,
        max(10, int(st.size * scale)),
        max(10, int(st.min_size * scale)),
        st.max_lines,
        st.upper,
        st.mode,
        st.line_spacing,
    )


def render_block(
    text: str,
    style: str,
    brand: BrandKit,
    max_width: int,
    *,
    align: str = "center",
    scale: float = 1.0,
    color: str | None = None,
) -> Image.Image:
    """Renderuje blok tekstu do przezroczystego obrazu dopasowanego do treści."""
    st = scale_style(STYLES.get(style, STYLES["title"]), scale)
    text = clean_text(text)
    if st.upper:
        text = text.upper()

    # cena z przekreśloną starą: "199 zł|129 zł"
    old_price = ""
    if style == "price" and "|" in text:
        old_price, text = (p.strip() for p in text.split("|", 1))

    pad_x = int(st.size * (0.42 if st.mode in ("lines_bg", "pill") else 0.6))
    pad_y = int(st.size * (0.18 if st.mode == "lines_bg" else 0.38))
    inner_w = max_width - 2 * pad_x
    f, lines = fit(text, st.weight, inner_w, st.max_lines, st.size, st.min_size)
    ascent, descent = f.getmetrics()
    line_h = int((ascent + descent) * st.line_spacing)
    widths = [text_width(f, ln) for ln in lines]
    block_w = int(max(widths or [0]))
    text_h = line_h * len(lines) - int((ascent + descent) * (st.line_spacing - 1))

    old_f = font("Bold", max(10, int(st.size * 0.45))) if old_price else None
    old_h = int(sum(old_f.getmetrics()) * 1.1) if old_f else 0

    if st.mode in ("panel", "pill"):
        W = min(max_width, block_w + 2 * pad_x)
        if old_f:
            W = max(W, int(text_width(old_f, old_price)) + 2 * pad_x)
        H = text_h + 2 * pad_y + old_h
    elif st.mode == "lines_bg":
        W = min(max_width, block_w + 2 * pad_x)
        H = len(lines) * line_h + pad_y * 2
    else:
        W = min(max_width, block_w + 24)
        H = text_h + 24

    margin = 30  # miejsce na cień
    img = Image.new("RGBA", (W + 2 * margin, H + 2 * margin), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def x_for(w: float, left: int, width: int) -> float:
        if align == "left":
            return left
        if align == "right":
            return left + width - w
        return left + (width - w) / 2

    if st.mode == "lines_bg":
        bg = brand.primary_color
        fg = color or readable_on(bg)
        r = int(st.size * 0.22)
        y = margin + pad_y // 2
        for ln, w in zip(lines, widths):
            bw = w + 2 * pad_x * 0.6
            bx = x_for(bw, margin, W)
            d.rounded_rectangle(
                (bx, y, bx + bw, y + line_h + pad_y * 0.6), radius=r, fill=_rgba(bg)
            )
            d.text((bx + pad_x * 0.6, y + pad_y * 0.3), ln, font=f, fill=_rgba(fg))
            y += line_h
        return img

    if st.mode == "panel":
        d.rounded_rectangle(
            (margin, margin, margin + W, margin + H), radius=int(st.size * 0.6), fill=(0, 0, 0, 150)
        )
        fg = color or brand.text_color
        y = margin + pad_y
        for ln, w in zip(lines, widths):
            d.text((x_for(w, margin + pad_x, W - 2 * pad_x), y), ln, font=f, fill=_rgba(fg))
            y += line_h
        return img

    if st.mode == "pill":
        bg = brand.accent_color if style in ("price", "badge") else brand.primary_color
        fg = color or readable_on(bg)
        # delikatny cień
        shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        ImageDraw.Draw(shadow).rounded_rectangle(
            (margin, margin + 8, margin + W, margin + H + 8), radius=H // 2 if len(lines) == 1 and not old_price else int(st.size * 0.5), fill=(0, 0, 0, 110)
        )
        img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)))
        d = ImageDraw.Draw(img)
        radius = H // 2 if len(lines) == 1 and not old_price else int(st.size * 0.5)
        d.rounded_rectangle((margin, margin, margin + W, margin + H), radius=radius, fill=_rgba(bg))
        y = margin + pad_y
        if old_f:
            ow = text_width(old_f, old_price)
            ox = x_for(ow, margin + pad_x, W - 2 * pad_x)
            d.text((ox, y), old_price, font=old_f, fill=_rgba(fg, 170))
            oy = y + old_f.getmetrics()[0] * 0.62
            d.line((ox - 4, oy, ox + ow + 4, oy), fill=_rgba(fg, 200), width=max(3, old_f.size // 10))
            y += old_h
        for ln, w in zip(lines, widths):
            d.text((x_for(w, margin + pad_x, W - 2 * pad_x), y), ln, font=f, fill=_rgba(fg))
            y += line_h
        return img

    fg = color or brand.text_color
    if st.mode == "stroke":
        y = margin + 12
        sw = max(3, int(st.size * 0.1))
        for ln, w in zip(lines, widths):
            d.text(
                (x_for(w, margin + 12, W - 24), y), ln, font=f, fill=_rgba(fg),
                stroke_width=sw, stroke_fill=(0, 0, 0, 255),
            )
            y += line_h
        return img

    # plain + miękki cień
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    y = margin + 12
    for ln, w in zip(lines, widths):
        sd.text((x_for(w, margin + 12, W - 24) + 3, y + 5), ln, font=f, fill=(0, 0, 0, 190))
        y += line_h
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(7)))
    d = ImageDraw.Draw(img)
    y = margin + 12
    for ln, w in zip(lines, widths):
        d.text((x_for(w, margin + 12, W - 24), y), ln, font=f, fill=_rgba(fg))
        y += line_h
    return img


# --------------------------------------------------------------------------- układ na kanwie wideo


@dataclass(frozen=True)
class SafeArea:
    top: int
    bottom: int
    left: int
    right: int


def safe_area(w: int, h: int) -> SafeArea:
    """Bezpieczne strefy - poza interfejsem Reels/TikTok (opis, przyciski, nazwa)."""
    if h / w > 1.6:  # 9:16
        return SafeArea(top=int(h * 0.12), bottom=int(h * 0.24), left=int(w * 0.08), right=int(w * 0.14))
    return SafeArea(top=int(h * 0.06), bottom=int(h * 0.06), left=int(w * 0.07), right=int(w * 0.07))


POSITIONS = ("top", "upper", "center", "lower", "bottom")


def place_on_canvas(block: Image.Image, canvas: tuple[int, int], position: str) -> tuple[Image.Image, tuple[int, int, int, int]]:
    """Umieszcza blok na pełnej przezroczystej kanwie; zwraca kanwę i bbox."""
    w, h = canvas
    sa = safe_area(w, h)
    usable_w = w - sa.left - sa.right
    bw, bh = block.size
    x = sa.left + (usable_w - bw) // 2
    usable_top, usable_bottom = sa.top, h - sa.bottom
    anchors = {
        "top": usable_top,
        "upper": int(usable_top + (usable_bottom - usable_top) * 0.22 - bh / 2),
        "center": int(usable_top + (usable_bottom - usable_top) * 0.5 - bh / 2),
        "lower": int(usable_top + (usable_bottom - usable_top) * 0.78 - bh / 2),
        "bottom": usable_bottom - bh,
    }
    y = anchors.get(position, anchors["center"])
    y = max(0, min(h - bh, y))
    x = max(0, min(w - bw, x))
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    layer.alpha_composite(block, (x, y))
    return layer, (x, y, x + bw, y + bh)


def text_layer(text: str, style: str, brand: BrandKit, canvas: tuple[int, int], position: str) -> Image.Image:
    w, h = canvas
    sa = safe_area(w, h)
    scale = w / 1080
    block = render_block(text, style, brand, max_width=w - sa.left - sa.right + 60, scale=scale)
    layer, _ = place_on_canvas(block, canvas, position)
    return layer
