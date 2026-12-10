"""Szablony grafik: post 4:5, karuzela, relacja 9:16 (JPEG zgodny z Instagramem)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Literal

from PIL import Image, ImageDraw, ImageFilter, ImageOps
from pydantic import BaseModel, Field, model_validator

from ..brand import BrandKit, hex_to_rgb, readable_on
from .storyboard import FORMATS
from .text import clean_text, fit, font, render_block

Layout = Literal["cover", "text", "list", "quote", "offer", "cta", "image"]


class Slide(BaseModel):
    layout: Layout = "text"
    headline: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=900)
    items: list[str] = Field(default_factory=list, max_length=8)
    image_asset_id: str | None = None
    badge: str = Field(default="", max_length=30)
    price: str = Field(default="", max_length=40, description="np. '129 zł' albo '199 zł|129 zł'")
    cta: str = Field(default="", max_length=60)
    author: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _check(self) -> "Slide":
        if self.layout in ("offer", "image") and not self.image_asset_id:
            raise ValueError(f"Układ '{self.layout}' wymaga image_asset_id")
        if self.layout == "list" and not self.items:
            raise ValueError("Układ 'list' wymaga items")
        if self.layout in ("cover", "text", "quote", "cta") and not (self.headline or self.body):
            raise ValueError(f"Układ '{self.layout}' wymaga headline lub body")
        return self


class GraphicSpec(BaseModel):
    format: Literal["4:5", "1:1", "9:16"] = "4:5"
    theme: Literal["dark", "light", "brand"] = "dark"
    slides: list[Slide] = Field(min_length=1, max_length=20)
    show_counter: bool = True


ImageResolver = Callable[[str], Path]


# --------------------------------------------------------------------------- pomocnicze


def _theme_colors(brand: BrandKit, theme: str) -> tuple[str, str, str]:
    """(tło, tekst, akcent)"""
    if theme == "light":
        return "#F7F5F2", "#15151F", brand.primary_color
    if theme == "brand":
        return brand.primary_color, readable_on(brand.primary_color), brand.accent_color
    return brand.dark_color, "#FFFFFF", brand.primary_color


def _cover_image(path: Path, size: tuple[int, int]) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img).convert("RGB")
    return ImageOps.fit(img, size, Image.Resampling.LANCZOS, centering=(0.5, 0.45))


def _bottom_shade(size: tuple[int, int], start: float = 0.35, strength: int = 235) -> Image.Image:
    w, h = size
    grad = Image.new("L", (1, 256))
    gp = grad.load()
    for y in range(256):
        t = y / 255
        v = 0 if t < start else ((t - start) / (1 - start)) ** 1.4
        gp[0, y] = int(strength * v)
    shade = Image.new("RGBA", size, (0, 0, 0, 255))
    shade.putalpha(grad.resize(size))
    return shade


def _bg(size: tuple[int, int], color: str, accent: str) -> Image.Image:
    w, h = size
    img = Image.new("RGB", size, hex_to_rgb(color))
    glow = Image.new("L", size, 0)
    ImageDraw.Draw(glow).ellipse((w * 0.45, -h * 0.25, w * 1.35, h * 0.45), fill=60)
    glow = glow.filter(ImageFilter.GaussianBlur(w // 5))
    return Image.composite(Image.new("RGB", size, hex_to_rgb(accent)), img, glow)


def _draw_text(
    img: Image.Image,
    text: str,
    box: tuple[int, int, int, int],
    weight: str,
    size: int,
    min_size: int,
    max_lines: int,
    color: str,
    align: str = "left",
    spacing: float = 1.15,
    valign: str = "top",
) -> int:
    """Rysuje tekst w prostokącie; zwraca dolną krawędź narysowanego tekstu."""
    text = clean_text(text)
    if not text:
        return box[1]
    x0, y0, x1, y1 = box
    f, lines = fit(text, weight, x1 - x0, max_lines, size, min_size)
    asc, desc = f.getmetrics()
    lh = int((asc + desc) * spacing)
    total = lh * len(lines)
    y = y0 if valign == "top" else (y1 - total if valign == "bottom" else y0 + (y1 - y0 - total) // 2)
    d = ImageDraw.Draw(img)
    for ln in lines:
        w = f.getlength(ln)
        x = x0 if align == "left" else (x1 - w if align == "right" else x0 + (x1 - x0 - w) / 2)
        d.text((x, y), ln, font=f, fill=hex_to_rgb(color))
        y += lh
    return y


def _paste_block(img: Image.Image, block: Image.Image, x: int, y: int) -> None:
    base = img.convert("RGBA")
    base.alpha_composite(block, (max(0, x), max(0, y)))
    img.paste(base.convert("RGB"))


def _footer(img: Image.Image, brand: BrandKit, idx: int, total: int, color: str, accent: str, show_counter: bool, logo: Path | None) -> None:
    w, h = img.size
    m = int(w * 0.07)
    d = ImageDraw.Draw(img)
    f = font("SemiBold", int(w * 0.028))
    label = brand.handle or brand.name
    d.text((m, h - m * 0.9), label, font=f, fill=hex_to_rgb(color), anchor="ls")
    if total > 1 and show_counter:
        cnt = f"{idx + 1}/{total}"
        d.text((w - m, h - m * 0.9), cnt, font=f, fill=hex_to_rgb(color), anchor="rs")
        if idx < total - 1:  # strzałka "przesuń"
            cw = f.getlength(cnt)
            ax = w - m - cw - 34
            ay = h - m * 0.9 - f.size * 0.36
            d.line((ax - 26, ay, ax, ay), fill=hex_to_rgb(accent), width=5)
            d.polygon([(ax + 4, ay), (ax - 10, ay - 10), (ax - 10, ay + 10)], fill=hex_to_rgb(accent))
    if logo and logo.exists():
        lg = Image.open(logo).convert("RGBA")
        lw = int(w * 0.11)
        lg = lg.resize((lw, max(1, int(lg.height * lw / lg.width))), Image.Resampling.LANCZOS)
        if lg.height > h * 0.07:
            r = h * 0.07 / lg.height
            lg = lg.resize((max(1, int(lg.width * r)), max(1, int(lg.height * r))), Image.Resampling.LANCZOS)
        _paste_block(img, lg, w - m - lg.width, int(m * 0.8))


# --------------------------------------------------------------------------- układy


def render_slide(
    slide: Slide,
    spec: GraphicSpec,
    idx: int,
    brand: BrandKit,
    resolve: ImageResolver,
    logo: Path | None = None,
) -> Image.Image:
    size = FORMATS[spec.format]
    w, h = size
    m = int(w * 0.08)
    bg, fg, accent = _theme_colors(brand, spec.theme)
    s = w / 1080
    tall = h / w > 1.6
    top_pad = int(h * 0.12) if tall else m

    if slide.layout in ("cover", "image") and slide.image_asset_id:
        img = _cover_image(resolve(slide.image_asset_id), size)
        img = Image.alpha_composite(img.convert("RGBA"), _bottom_shade(size, 0.3 if slide.headline else 0.75)).convert("RGB")
        fg_here = "#FFFFFF"
    elif slide.layout == "cover":
        img = _bg(size, bg, accent)
        fg_here = fg
    else:
        img = _bg(size, bg, accent) if slide.layout != "offer" else Image.new("RGB", size, hex_to_rgb(bg))
        fg_here = fg

    if slide.layout in ("cover", "image"):
        bottom = h - int(m * 1.9) - (int(h * 0.12) if tall else 0)
        y_top = int(h * 0.42)
        if slide.badge:
            blk = render_block(slide.badge, "badge", brand, w - 2 * m, scale=s)
            _paste_block(img, blk, m - 30, top_pad - 30)
        body_h = 0
        if slide.body:
            fb, lb = fit(clean_text(slide.body), "Medium", w - 2 * m, 3, int(40 * s), int(30 * s))
            body_h = int(sum(fb.getmetrics()) * 1.25) * len(lb) + int(24 * s)
            _draw_text(img, slide.body, (m, bottom - body_h + int(24 * s), w - m, bottom), "Medium", int(40 * s), int(30 * s), 3, "#E8E8EE" if slide.image_asset_id else fg_here, spacing=1.25)
        if slide.headline:
            # akcent - krótka belka nad nagłówkiem
            fh, lh_ = fit(clean_text(slide.headline), "ExtraBold", w - 2 * m, 4, int(92 * s), int(54 * s))
            hh = int(sum(fh.getmetrics()) * 1.08) * len(lh_)
            ytxt = max(y_top, bottom - body_h - hh)
            ImageDraw.Draw(img).rounded_rectangle((m, ytxt - int(34 * s), m + int(90 * s), ytxt - int(22 * s)), radius=6, fill=hex_to_rgb(accent))
            _draw_text(img, slide.headline, (m, ytxt, w - m, bottom - body_h), "ExtraBold", int(92 * s), int(54 * s), 4, fg_here, spacing=1.08)

    elif slide.layout == "text":
        y = top_pad + int(20 * s)
        num = f"{idx:02d}" if spec.slides[0].layout == "cover" and idx > 0 else ""
        if num:
            ImageDraw.Draw(img).text((m, y), num, font=font("Black", int(120 * s)), fill=hex_to_rgb(accent))
            y += int(150 * s)
        if slide.headline:
            y = _draw_text(img, slide.headline, (m, y, w - m, int(h * 0.55)), "ExtraBold", int(76 * s), int(46 * s), 4, fg_here, spacing=1.1)
            y += int(36 * s)
        if slide.body:
            _draw_text(img, slide.body, (m, y, w - m, h - int(m * 2)), "Medium", int(44 * s), int(30 * s), 12, fg_here, spacing=1.38)

    elif slide.layout == "list":
        y = top_pad + int(10 * s)
        if slide.headline:
            y = _draw_text(img, slide.headline, (m, y, w - m, int(h * 0.4)), "ExtraBold", int(72 * s), int(44 * s), 3, fg_here, spacing=1.08) + int(44 * s)
        avail = h - int(m * 2) - y
        per = max(int(70 * s), min(int(170 * s), avail // max(1, len(slide.items))))
        d = ImageDraw.Draw(img)
        nf = font("Black", int(34 * s))
        for i, it in enumerate(slide.items):
            r = int(30 * s)
            cy = y + r + 4
            d.ellipse((m, cy - r, m + 2 * r, cy + r), fill=hex_to_rgb(accent))
            d.text((m + r, cy), str(i + 1), font=nf, fill=hex_to_rgb(readable_on(accent)), anchor="mm")
            _draw_text(img, it, (m + 2 * r + int(28 * s), y - int(2 * s), w - m, y + per - int(10 * s)), "SemiBold", int(42 * s), int(28 * s), 3, fg_here, spacing=1.2)
            y += per

    elif slide.layout == "quote":
        d = ImageDraw.Draw(img)
        qf = font("Black", int(260 * s))
        d.text((m - int(10 * s), top_pad - int(40 * s)), "„", font=qf, fill=hex_to_rgb(accent))
        bottom = _draw_text(img, slide.headline or slide.body, (m, int(h * 0.28), w - m, int(h * 0.82)), "Bold", int(72 * s), int(40 * s), 7, fg_here, spacing=1.2)
        if slide.author:
            _draw_text(img, "— " + slide.author, (m, bottom + int(30 * s), w - m, bottom + int(120 * s)), "SemiBold", int(38 * s), int(28 * s), 1, accent)

    elif slide.layout == "offer":
        card_h = int(h * (0.42 if not tall else 0.4))
        photo = _cover_image(resolve(slide.image_asset_id or ""), (w - 2 * m, card_h))
        mask = Image.new("L", photo.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, *photo.size), radius=int(36 * s), fill=255)
        img.paste(photo, (m, top_pad), mask)
        if slide.badge:
            blk = render_block(slide.badge, "badge", brand, w - 2 * m, scale=s)
            _paste_block(img, blk, m - 30 + int(24 * s), top_pad - 30 + int(24 * s))
        y = top_pad + card_h + int(44 * s)
        if slide.headline:
            y = _draw_text(img, slide.headline, (m, y, w - m, y + int(220 * s)), "ExtraBold", int(64 * s), int(40 * s), 2, fg_here, spacing=1.08) + int(10 * s)
        if slide.body:
            y = _draw_text(img, slide.body, (m, y, w - m, y + int(150 * s)), "Medium", int(38 * s), int(28 * s), 3, fg_here, spacing=1.3) + int(20 * s)
        pb = render_block(slide.price, "price", brand, int(w * 0.5), scale=s * 0.75, align="left") if slide.price else None
        cb = render_block(slide.cta, "cta", brand, int(w * 0.45), scale=s * 0.8) if slide.cta else None
        row_h = max((b.height - 60 for b in (pb, cb) if b), default=0)
        footer_top = h - int(m * 1.45) - (int(h * 0.1) if tall else 0)
        row_y = max(y, footer_top - row_h)
        if pb:
            _paste_block(img, pb, m - 30, row_y - 30)
        if cb:
            cy = row_y - 30 + (row_h - (cb.height - 60)) // 2
            _paste_block(img, cb, w - m - cb.width + 30, cy)

    elif slide.layout == "cta":
        y = _draw_text(img, slide.headline, (m, int(h * 0.25), w - m, int(h * 0.55)), "ExtraBold", int(86 * s), int(48 * s), 4, fg_here, align="center", spacing=1.08, valign="bottom")
        if slide.body:
            y = _draw_text(img, slide.body, (m, y + int(30 * s), w - m, y + int(260 * s)), "Medium", int(42 * s), int(30 * s), 4, fg_here, align="center", spacing=1.3)
        label = slide.cta or brand.cta_default
        cb = render_block(label, "cta", brand, w - 2 * m, scale=s)
        _paste_block(img, cb, (w - cb.width) // 2, y + int(50 * s))

    _footer(img, brand, idx, len(spec.slides), fg_here if slide.layout not in ("cover", "image") or not slide.image_asset_id else "#FFFFFF", accent, spec.show_counter, logo if brand.watermark else None)
    return img


def render_graphics(
    spec: GraphicSpec,
    brand: BrandKit,
    resolve: ImageResolver,
    out_dir: Path,
    logo: Path | None = None,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for i, sl in enumerate(spec.slides):
        img = render_slide(sl, spec, i, brand, resolve, logo)
        p = out_dir / f"slide_{i + 1:02d}.jpg"
        img.save(p, "JPEG", quality=92, optimize=True, progressive=True, subsampling=0)
        paths.append(p)
    return paths


def contact_sheet_images(paths: list[Path], dest: Path, height: int = 400) -> Path:
    ims = []
    for p in paths[:10]:
        im = Image.open(p).convert("RGB")
        ims.append(im.resize((int(im.width * height / im.height), height), Image.Resampling.LANCZOS))
    gap = 8
    sheet = Image.new("RGB", (sum(i.width for i in ims) + gap * (len(ims) - 1), height), (20, 20, 20))
    x = 0
    for im in ims:
        sheet.paste(im, (x, 0))
        x += im.width + gap
    sheet.save(dest, quality=85)
    return dest
