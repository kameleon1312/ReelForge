"""Ścieżka napisów: klasyczne, karaoke (podświetlane słowo) i "bold" (duże pojedyncze słowa).

Każdy styl to sekwencja przezroczystych klatek PNG z czasami trwania (ffconcat),
nakładana na gotowy film jednym przebiegiem ffmpeg.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from ..brand import BrandKit, hex_to_rgb
from .storyboard import Storyboard, SubtitleCue, Word
from .text import clean_text, font, place_on_canvas, safe_area, text_layer

Entry = tuple[Path, float]


def highlight_color(brand: BrandKit) -> tuple[int, int, int]:
    """Kolor podświetlenia: akcent marki, chyba że jest zbyt jasny/blady na tle białego tekstu."""
    for c in (brand.accent_color, brand.primary_color):
        r, g, b = hex_to_rgb(c)
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        sat = max(r, g, b) - min(r, g, b)
        if sat > 60 and lum < 235:
            return r, g, b
    return 255, 214, 10


def cue_words(cue: SubtitleCue) -> list[Word]:
    """Czasy słów: z transkrypcji, a gdy ich brak - rozłożone proporcjonalnie do długości."""
    if cue.words:
        return [w for w in cue.words if w.text.strip()]
    tokens = cue.text.split()
    if not tokens:
        return []
    span = cue.end - cue.start
    weights = [max(2, len(t)) for t in tokens]
    total = sum(weights)
    out, t = [], cue.start
    for tok, wgt in zip(tokens, weights):
        d = span * wgt / total
        out.append(Word(text=tok, start=t, end=t + d))
        t += d
    return out


def _layout(tokens: list[str], weight: str, size: int, min_size: int, max_w: int, max_lines: int):  # type: ignore[no-untyped-def]
    """Zawija słowa w linie; zmniejsza czcionkę, aż się zmieszczą."""
    s = size
    while True:
        f = font(weight, s)
        space = f.getlength(" ")
        lines: list[list[int]] = [[]]
        width = 0.0
        for i, tok in enumerate(tokens):
            tw = f.getlength(tok)
            if lines[-1] and width + space + tw > max_w:
                lines.append([i])
                width = tw
            else:
                width += (space if lines[-1] else 0) + tw
                lines[-1].append(i)
        if len(lines) <= max_lines or s <= min_size:
            return f, lines
        s = max(min_size, int(s * 0.9))


def word_layer(
    tokens: list[str],
    active: int,
    canvas: tuple[int, int],
    position: str,
    highlight: tuple[int, int, int],
    weight: str = "ExtraBold",
    size: int = 70,
    min_size: int = 44,
    max_lines: int = 2,
    scale_active: float = 1.0,
    all_highlight: bool = False,
) -> Image.Image:
    W, H = canvas
    k = W / 1080
    sa = safe_area(W, H)
    max_w = W - sa.left - sa.right
    f, lines = _layout(tokens, weight, int(size * k), int(min_size * k), max_w, max_lines)
    stroke = max(3, int(f.size * 0.11))
    asc, desc = f.getmetrics()
    line_h = int((asc + desc) * 1.08)
    space = f.getlength(" ")
    widths = [sum(f.getlength(tokens[i]) for i in ln) + space * (len(ln) - 1) for ln in lines]
    bw = int(max(widths) + stroke * 4)
    bh = int(line_h * len(lines) + stroke * 4)
    block = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(block), ImageDraw.Draw(shadow)
    for li, ln in enumerate(lines):
        x = (bw - widths[li]) / 2
        y = stroke * 2 + li * line_h
        for i in ln:
            tok = tokens[i]
            on = all_highlight or i == active
            fill = (*highlight, 255) if on else (255, 255, 255, 255)
            ds.text((x + 2 * k, y + 5 * k), tok, font=f, fill=(0, 0, 0, 150), stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
            d.text((x, y), tok, font=f, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0, 255))
            x += f.getlength(tok) + space
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(2, int(6 * k))))
    shadow.alpha_composite(block)
    block = shadow
    if scale_active != 1.0:
        nw, nh = max(1, int(bw * scale_active)), max(1, int(bh * scale_active))
        small = block.resize((nw, nh), Image.Resampling.LANCZOS)
        block = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
        block.alpha_composite(small, ((bw - nw) // 2, (bh - nh) // 2))
    layer, _ = place_on_canvas(block, canvas, position)
    return layer


def _tokens(words: list[Word], upper: bool = False) -> list[str]:
    out = []
    for w in words:
        t = clean_text(w.text).strip()
        out.append((t.upper() if upper else t) or "·")
    return out


def build_track(sb: Storyboard, brand: BrandKit, workdir: Path, total: float) -> list[Entry]:
    """Lista (klatka PNG, czas trwania) pokrywająca cały film."""
    W, H = sb.size
    blank = workdir / "sub_blank.png"
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
    hl = highlight_color(brand)
    pos = sb.subtitle_position
    entries: list[Entry] = []
    t = 0.0
    n = 0

    def add(img: Image.Image, start: float, end: float) -> None:
        nonlocal t, n
        start, end = max(start, t), min(end, total)
        if end - start < 0.01:
            return
        if start > t:
            entries.append((blank, start - t))
        p = workdir / f"sub_{n:04d}.png"
        n += 1
        img.save(p)
        entries.append((p, end - start))
        t = end

    for cue in sorted(sb.subtitles, key=lambda c: c.start):
        if sb.subtitle_style == "classic":
            add(text_layer(cue.text, "caption", brand, (W, H), pos), cue.start, cue.end)
            continue
        words = cue_words(cue)
        if not words:
            continue
        if sb.subtitle_style == "karaoke":
            toks = _tokens(words)
            if words[0].start > cue.start + 0.02:
                add(word_layer(toks, -1, (W, H), pos, hl), cue.start, words[0].start)
            for i, w in enumerate(words):
                nxt = words[i + 1].start if i + 1 < len(words) else cue.end
                add(word_layer(toks, i, (W, H), pos, hl), w.start, max(nxt, w.end) if i + 1 == len(words) else nxt)
        else:  # bold: jedno słowo naraz, "wyskakuje"
            toks = _tokens(words, upper=True)
            dt = 1 / sb.fps
            for i, w in enumerate(words):
                nxt = words[i + 1].start if i + 1 < len(words) else max(cue.end, w.end)
                emphasize = len(toks[i]) >= 7 or i % 4 == 2
                seq = [0.82, 0.94, 1.03] if nxt - w.start > 4 * dt else []
                tt = w.start
                for sc in seq:
                    add(word_layer([toks[i]], 0, (W, H), pos, hl, weight="Black", size=112, min_size=60, max_lines=2,
                                   scale_active=sc, all_highlight=emphasize), tt, tt + dt)
                    tt += dt
                add(word_layer([toks[i]], 0, (W, H), pos, hl, weight="Black", size=112, min_size=60, max_lines=2,
                               all_highlight=emphasize), tt, nxt)
    if t < total:
        entries.append((blank, total - t))
    return entries


def group_words(words: list[Word], max_words: int = 4, max_chars: int = 26, max_gap: float = 0.6) -> list[SubtitleCue]:
    """Grupuje słowa z transkrypcji w krótkie napisy (czytelne na rolce)."""
    cues: list[SubtitleCue] = []
    cur: list[Word] = []

    def flush() -> None:
        if cur:
            text = " ".join(w.text.strip() for w in cur).strip()
            if text:
                end = max(cur[-1].end, cur[0].start + 0.3)
                cues.append(SubtitleCue(text=text[:120], start=round(cur[0].start, 3), end=round(end, 3), words=list(cur)))
            cur.clear()

    for w in words:
        if not w.text.strip():
            continue
        if cur:
            chars = sum(len(x.text) + 1 for x in cur) + len(w.text)
            gap = w.start - cur[-1].end
            if len(cur) >= max_words or chars > max_chars or gap > max_gap:
                flush()
        cur.append(w)
        if w.text.rstrip()[-1:] in ".!?…":
            flush()
    flush()
    # bez nakładania i "dziur" krótszych niż 0,15 s (płynne przejścia)
    for a, b in zip(cues, cues[1:]):
        if b.start - a.end < 0.15:
            a.end = max(a.start + 0.1, b.start)
    return cues
