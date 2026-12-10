"""Generuje ikonę aplikacji (ICO + PNG): gradient marki ReelForge z symbolem odtwarzania."""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def icon(size: int = 1024) -> Image.Image:
    s = size
    grad = Image.new("RGB", (s, s))
    d = ImageDraw.Draw(grad)
    a, b = (255, 61, 110), (255, 138, 61)
    for i in range(s * 2):  # przekątny gradient
        t = i / (s * 2)
        col = tuple(int(a[k] + (b[k] - a[k]) * t) for k in range(3))
        d.line([(i, 0), (0, i)], fill=col, width=2)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.23), fill=255)
    out = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    out.paste(grad, (0, 0), mask)
    # trójkąt "play" z delikatnym cieniem
    tri = [(s * 0.39, s * 0.28), (s * 0.39, s * 0.72), (s * 0.75, s * 0.5)]
    shadow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).polygon([(x + s * 0.012, y + s * 0.02) for x, y in tri], fill=(120, 20, 40, 110))
    out.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(s * 0.02)))
    ImageDraw.Draw(out).polygon(tri, fill=(255, 255, 255, 255))
    return out


def main(dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    img = icon()
    img.save(dest / "icon.png")
    img.save(dest / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "assets")
