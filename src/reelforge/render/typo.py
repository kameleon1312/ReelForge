"""Animowana typografia: każda litera, słowo i linia to osobna warstwa z własnym ruchem.

Tekst rasteryzujemy raz (Pillow), a potem w każdej klatce składamy z warstw RGBA
(alfa wstępnie przemnożona) z ruchem subpikselowym, skalą, obrotem, rozmyciem i maską.
Ten sam kod rysuje podgląd w edytorze i gotowy film.

W tekście działa wyróżnienie: `Rabat *50%* dziś` - fragment w gwiazdkach ma kolor akcentu.
"""

from __future__ import annotations

import math
import random
import re
import threading
from dataclasses import dataclass, replace
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image, ImageDraw

from ..brand import BrandKit, hex_to_rgb, readable_on
from . import easing as ez
from . import fonts
from .text import NBSP, bind_orphans, clean_text, safe_area

# --------------------------------------------------------------------------- listy opcji (schemat, edytor, agent)

TEXT_EFFECTS: dict[str, str] = {
    "shadow": "Miękki cień", "none": "Czysty", "outline": "Obrys", "outline_thick": "Gruby obrys", "glow": "Poświata", "neon": "Neon",
    "gradient": "Gradient", "gold": "Złoto", "chrome": "Chrom", "extrude": "Bryła 3D", "sticker": "Naklejka",
    "echo": "Echo (retro)", "glitch": "Glitch RGB", "hollow": "Sam kontur", "split": "Dwa kolory", "paper": "Wycinanka",
    "ice": "Lód", "fire": "Ogień",
}
TEXT_BOXES: dict[str, str] = {
    "none": "Bez tła", "lines": "Paski pod liniami", "panel": "Ciemny panel", "pill": "Pigułka", "glass": "Szkło (rozmyte tło)",
    "marker": "Zakreślacz", "frame": "Ramka", "solid": "Pełny blok", "underline": "Podkreślenie",
}
TEXT_ANIMATIONS: dict[str, str] = {
    "fade": "Pojawienie", "slide_up": "Wjazd z dołu", "pop": "Wyskok", "typewriter": "Maszyna do pisania", "none": "Brak",
    "words_pop": "Słowa wyskakują", "words_rise": "Słowa spod maski", "words_slam": "Słowa uderzają", "words_blur": "Słowa z rozmycia",
    "letters_rise": "Litery spod maski", "letters_drop": "Litery spadają", "letters_wave": "Fala liter", "letters_spin": "Obrót liter",
    "letters_scatter": "Litery się zbiegają", "lines_slide": "Linie z boków", "lines_up": "Linie spod maski", "slam": "Uderzenie",
    "zoom_out": "Z bliska", "zoom_blur": "Zoom z rozmyciem", "blur_in": "Wyostrzenie", "elastic": "Sprężyna", "bounce": "Odbicie",
    "flip": "Obrót 3D", "swing": "Kołysanie", "wipe": "Odsłonięcie", "tracking": "Rozsunięcie liter", "stretch": "Rozciągnięcie",
    "glitch_in": "Glitch", "scramble": "Dekodowanie", "count": "Licznik (liczby rosną)", "flicker_in": "Neon się zapala",
}
TEXT_OUTS: dict[str, str] = {
    "auto": "Automatycznie", "none": "Brak (cięcie)", "fade": "Zanikanie", "slide_down": "Zjazd w dół", "slide_up": "Odjazd w górę", "zoom": "W stronę widza",
    "shrink": "Zmniejszenie", "blur": "Rozmycie", "wipe": "Zasłonięcie", "letters_fall": "Litery spadają", "glitch": "Glitch",
}
TEXT_LOOPS: dict[str, str] = {
    "none": "Bez ruchu", "pulse": "Puls", "beat": "Puls w rytm muzyki", "float": "Unoszenie", "wiggle": "Drżenie", "swing": "Kołysanie",
    "shimmer": "Błysk światła", "flicker": "Migotanie", "wave": "Fala liter",
}


@dataclass(frozen=True)
class TypeStyle:
    font: str = fonts.DEFAULT
    weight: int = 800
    size: float = 84
    min_size: float = 40
    max_lines: int = 4
    upper: bool = False
    line_spacing: float = 1.02
    tracking: float = 0.0  # ułamek stopnia pisma
    effect: str = "shadow"
    box: str = "none"
    color: str | None = None
    color2: str | None = None
    accent: str | None = None
    box_color: str | None = None
    align: str = "center"
    rotation: float = 0.0
    word_space: float = 0.07


# wygląd domyślny ról (można nadpisać każdym polem warstwy)
ROLES: dict[str, TypeStyle] = {
    "hook": TypeStyle(weight=900, size=96, min_size=56, upper=True, box="lines", effect="none", line_spacing=1.02, tracking=-0.01),
    "title": TypeStyle(weight=800, size=84, min_size=50, effect="shadow", tracking=-0.015),
    "body": TypeStyle(weight=600, size=58, min_size=38, max_lines=7, box="panel", effect="none", line_spacing=1.1),
    "caption": TypeStyle(weight=800, size=66, min_size=44, max_lines=3, effect="outline"),
    "price": TypeStyle(weight=900, size=112, min_size=60, max_lines=2, box="pill", effect="none", tracking=-0.02),
    "cta": TypeStyle(weight=800, size=64, min_size=40, max_lines=2, upper=True, box="pill", effect="none"),
    "badge": TypeStyle(weight=800, size=40, min_size=28, max_lines=1, upper=True, box="pill", effect="none", tracking=0.04),
    "small": TypeStyle(weight=600, size=36, min_size=26, max_lines=3, effect="shadow"),
}


def _p(label: str, text: str, font: str, effect: str, animation: str, size: float, upper: bool = False, **kw: Any) -> dict[str, Any]:
    return {"label": label, "text": text, "font": font, "effect": effect, "animation": animation, "size": size, "uppercase": upper,
            "box": "none", "loop": "none", "rotation": 0, "letter_spacing": None, "line_spacing": None, **kw}


# gotowe zestawy "jednym kliknięciem" - krój + efekt + ruch
PRESETS: dict[str, dict[str, Any]] = {
    "viral": _p("Viral", "TO *DZIAŁA* ZAWSZE", "kanit", "outline_thick", "words_pop", 1.15, True),
    "impact": _p("Uderzenie", "ZOBACZ TO", "anton", "shadow", "words_slam", 1.5, True, line_spacing=0.98),
    "editorial": _p("Magazyn", "Nowa *kolekcja*", "playfair_italic", "shadow", "lines_up", 1.2),
    "luxury": _p("Luksus", "ESENCJA FORMY", "cormorant", "gold", "tracking", 1.3, True, letter_spacing=0.09, weight=700, loop="shimmer"),
    "minimal": _p("Minimal", "Mniej znaczy *więcej*", "outfit", "shadow", "words_rise", 0.95),
    "glass": _p("Szkło", "Dostępne dziś", "space", "none", "blur_in", 0.8, box="glass"),
    "neon": _p("Neon", "Otwarte do późna", "pacifico", "neon", "flicker_in", 1.05, loop="flicker"),
    "street": _p("Street", "NOWY DROP", "kanit_italic", "extrude", "slam", 1.35, True, rotation=-4),
    "retro": _p("Retro 70", "Dobry klimat", "righteous", "echo", "elastic", 1.2),
    "comic": _p("Komiks", "ŁAŁ, SERIO?!", "bangers", "sticker", "bounce", 1.35, True, rotation=-5, loop="wiggle"),
    "tech": _p("Technologia", "Wersja 2.0", "jetbrains", "glow", "scramble", 0.95),
    "cyber": _p("Cyber", "SYSTEM ONLINE", "unbounded", "glitch", "glitch_in", 0.95, True),
    "chrome": _p("Chrom Y2K", "FUTURE NOW", "syne", "chrome", "zoom_blur", 1.25, True, loop="shimmer"),
    "marker": _p("Zakreślacz", "Zapisz *na później*", "poppins", "none", "words_rise", 0.95, box="marker"),
    "handwritten": _p("Odręczny", "z miłości do detalu", "caveat", "shadow", "wipe", 1.15, rotation=-3),
    "cinema": _p("Kino", "ROZDZIAŁ PIERWSZY", "oswald", "shadow", "tracking", 0.8, True, letter_spacing=0.22),
    "ransom": _p("Wycinanka", "WIELKA WYPRZEDAŻ", "archivo", "paper", "words_slam", 1.0, True),
    "gradient": _p("Gradient", "Świeża energia", "outfit", "gradient", "letters_wave", 1.2),
    "outline": _p("Kontur", "BEZ *LIMITU*", "bebas", "hollow", "letters_rise", 1.4, True),
    "counter": _p("Licznik", "2500 klientów", "poppins", "shadow", "count", 1.2),
}
_PRESET_META = ("label", "text")


def preset_fields(name: str) -> dict[str, Any]:
    return {k: v for k, v in PRESETS[name].items() if k not in _PRESET_META}


def resolve_style(ov: Any, brand: BrandKit) -> TypeStyle:
    """Rola tekstu + nadpisania z warstwy -> pełny styl."""
    st = ROLES.get(ov.style, ROLES["title"])
    over: dict[str, Any] = {}

    def g(name: str) -> Any:
        return getattr(ov, name, None)

    font = g("font") or getattr(brand, "font", "") or None
    if font:
        over["font"] = font
    if g("weight"):
        over["weight"] = int(g("weight"))
    if g("size"):
        over.update(size=st.size * g("size"), min_size=st.min_size * min(1.0, g("size")))
    if g("uppercase") is not None:
        over["upper"] = g("uppercase")
    if g("letter_spacing") is not None:
        over["tracking"] = g("letter_spacing")
    for src, dst in (("effect", "effect"), ("box", "box"), ("color", "color"), ("color2", "color2"), ("accent_color", "accent"),
                     ("box_color", "box_color"), ("align", "align"), ("rotation", "rotation"), ("line_spacing", "line_spacing")):
        if g(src) is not None:
            over[dst] = g(src)
    st = replace(st, **over)
    if ov.style in ("price", "badge") and st.box == "pill" and not st.box_color:
        st = replace(st, box_color=brand.accent_color)
    return st


# --------------------------------------------------------------------------- składanie warstw

Sprite = np.ndarray  # (H, W, 4) uint8, RGB wstępnie przemnożone przez alfę
Clip = tuple[int, int, int, int]


def blend(frame: np.ndarray, sprite: Sprite, x: int, y: int, clip: Clip | None = None) -> None:
    """Nakłada warstwę (alfa przemnożona) na klatkę RGB w miejscu."""
    H, W = frame.shape[:2]
    cx0, cy0, cx1, cy1 = clip or (0, 0, W, H)
    x0, y0 = max(x, cx0, 0), max(y, cy0, 0)
    x1, y1 = min(x + sprite.shape[1], cx1, W), min(y + sprite.shape[0], cy1, H)
    if x1 <= x0 or y1 <= y0:
        return
    s = sprite[y0 - y:y1 - y, x0 - x:x1 - x]
    inv = cv2.cvtColor(cv2.bitwise_not(s[..., 3]), cv2.COLOR_GRAY2RGB)
    frame[y0:y1, x0:x1] = cv2.add(cv2.multiply(frame[y0:y1, x0:x1], inv, scale=1 / 255), cv2.cvtColor(s, cv2.COLOR_RGBA2RGB))


def blit(frame: np.ndarray, sprite: Sprite, cx: float, cy: float, sx: float = 1.0, sy: float = 1.0, rot: float = 0.0,
         alpha: float = 1.0, blur: float = 0.0, clip: Clip | None = None) -> None:
    """Warstwa ze środkiem w (cx, cy): skala, obrót, przezroczystość, rozmycie."""
    if alpha <= 0.004 or abs(sx) < 0.01 or abs(sy) < 0.01:
        return
    h, w = sprite.shape[:2]
    if blur > 0.4:
        p = int(blur * 2.5) + 1
        sprite = cv2.copyMakeBorder(sprite, p, p, p, p, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
        sprite = cv2.GaussianBlur(sprite, (0, 0), blur)
        h, w = sprite.shape[:2]
    if alpha < 0.996:
        sprite = cv2.convertScaleAbs(sprite, alpha=alpha)
    x, y = cx - w / 2, cy - h / 2
    if sx == 1 and sy == 1 and rot == 0 and abs(x - round(x)) < 0.02 and abs(y - round(y)) < 0.02:
        blend(frame, sprite, int(round(x)), int(round(y)), clip)
        return
    if max(abs(sx), abs(sy)) < 0.6:  # mocne pomniejszenie - najpierw uśrednianie (bez postrzępień)
        nw, nh = max(1, int(w * abs(sx))), max(1, int(h * abs(sy)))
        sprite = cv2.resize(sprite, (nw, nh), interpolation=cv2.INTER_AREA)
        sx, sy = math.copysign(1, sx), math.copysign(1, sy)
        h, w = nh, nw
    a = math.radians(rot)
    ca, sa = math.cos(a), math.sin(a)
    bw = abs(w * sx * ca) + abs(h * sy * sa) + 2
    bh = abs(w * sx * sa) + abs(h * sy * ca) + 2
    x0, y0 = math.floor(cx - bw / 2), math.floor(cy - bh / 2)
    x1, y1 = x0 + int(math.ceil(bw)) + 2, y0 + int(math.ceil(bh)) + 2
    H, W = frame.shape[:2]
    # liczymy tylko część widoczną w kadrze
    ox0, oy0, ox1, oy1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
    if ox1 <= ox0 or oy1 <= oy0:
        return
    mx, my = (w - 1) / 2, (h - 1) / 2
    tx, ty = cx - 0.5 - ox0, cy - 0.5 - oy0
    m = np.array([[sx * ca, -sy * sa, tx - (sx * ca * mx - sy * sa * my)],
                  [sx * sa, sy * ca, ty - (sx * sa * mx + sy * ca * my)]], np.float32)
    out = cv2.warpAffine(sprite, m, (ox1 - ox0, oy1 - oy0), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    blend(frame, out, ox0, oy0, clip)


def premultiply(rgba: np.ndarray) -> Sprite:
    a = rgba[..., 3:4].astype(np.uint16)
    out = rgba.copy()
    out[..., :3] = (rgba[..., :3].astype(np.uint16) * a + 127) // 255
    return out


def _over(dst: np.ndarray, rgb: Any, mask: np.ndarray) -> None:
    """dst (float, przemnożone) = kolor*maska nad dst. Maska 0-1."""
    dst *= (1 - mask)[..., None]
    dst[..., :3] += np.asarray(rgb, np.float32) * mask[..., None]
    dst[..., 3] += mask * 255


def _shift(m: np.ndarray, dx: float, dy: float) -> np.ndarray:
    return cv2.warpAffine(m, np.array([[1, 0, dx], [0, 1, dy]], np.float32), (m.shape[1], m.shape[0]))


def _u8(a: np.ndarray) -> np.ndarray:
    return np.clip(a + 0.5, 0, 255).astype(np.uint8)


# --------------------------------------------------------------------------- układ

Chars = list[tuple[str, bool]]


@dataclass
class Glyph:
    ch: str
    accent: bool
    x: float
    w: float
    word: int


@dataclass
class Line:
    glyphs: list[Glyph]
    width: float
    top: float = 0.0
    height: float = 0.0
    ascent: float = 0.0
    font: Any = None
    strike: bool = False
    dim: float = 1.0


def _markup(text: str) -> Chars:
    """`zwykły *ważny* tekst` -> znaki z flagą wyróżnienia (pojedyncza gwiazdka zostaje znakiem)."""
    out: Chars = []
    pos = 0
    for m in re.finditer(r"\*([^*\n]+)\*", text):
        out += [(c, False) for c in text[pos:m.start()]]
        out += [(c, True) for c in m.group(1)]
        pos = m.end()
    return out + [(c, False) for c in text[pos:]]


def plain(text: str) -> str:
    """Tekst bez znaczników wyróżnienia."""
    return "".join(c for c, _ in _markup(text))


def _split(cs: Chars, sep: str) -> list[Chars]:
    out: list[Chars] = [[]]
    for c in cs:
        if c[0] == sep:
            out.append([])
        else:
            out[-1].append(c)
    return out


WORD_SPACE = 0.07  # dodatkowy odstęp między słowami - w dużych tytułach słowa z obrysem i akcentem nie mogą się zlewać


def _text_w(cs: Chars, font: Any, tracking: float, ws: float = WORD_SPACE) -> float:
    s = "".join(c for c, _ in cs)
    return font.getlength(s) + tracking * max(0, len(s) - 1) + font.size * ws * (s.count(" ") + s.count(NBSP))


def _wrap(chars: Chars, font: Any, tracking: float, max_w: float, ws: float = WORD_SPACE) -> tuple[list[Chars], bool]:
    """Zawijanie słów; zwraca (linie, czy każde słowo mieści się na szerokość)."""

    def width(cs: Chars) -> float:
        return _text_w(cs, font, tracking, ws)

    lines: list[Chars] = []
    ok = True
    for para in _split(chars, "\n"):
        cur: Chars = []
        start = len(lines)
        for w in (w for w in _split(para, " ") if w):
            if width(w) > max_w:
                ok = False
            cand = [*cur, (" ", False), *w] if cur else w
            if cur and width(cand) > max_w:
                lines.append(cur)
                cur = w
            else:
                cur = cand
        if cur:
            lines.append(cur)
        if len(lines) - start >= 2:  # bez samotnego słowa w ostatniej linii akapitu
            last, prev = lines[-1], lines[-2]
            if not any(c == " " for c, _ in last) and sum(c == " " for c, _ in prev) >= 2:
                k = max(i for i, (c, _) in enumerate(prev) if c == " ")
                cand = [*prev[k + 1:], (" ", False), *last]
                if width(cand) <= max_w:
                    lines[-2], lines[-1] = prev[:k], cand
    return lines or [[]], ok


@dataclass
class Layout:
    lines: list[Line]
    width: float
    height: float
    size: int


def _glyphs(chars: Chars, f: Any, tr: float, first_word: int = 0, ws: float = WORD_SPACE) -> list[Glyph]:
    s = "".join(c for c, _ in chars)
    out, word, gap = [], first_word, 0.0
    for i, (c, acc) in enumerate(chars):
        if c in (" ", NBSP):
            word += 1
            gap += f.size * ws
            continue
        w = f.getlength(c)
        out.append(Glyph(c, acc, f.getlength(s[:i + 1]) - w + tr * i + gap, w, word))
    return out


def layout(text: str, st: TypeStyle, max_w: float, k: float, old_price: str = "") -> Layout:
    text = clean_text(text)
    if st.upper:
        text = text.upper()
    raw = _markup(text)
    bound = bind_orphans("".join(c for c, _ in raw))
    chars = [(b if b == NBSP else c, acc) for (c, acc), b in zip(raw, bound)] if len(bound) == len(raw) else raw
    f_k = fonts.size_factor(st.font) * k
    size, lo = st.size * f_k, st.min_size * f_k
    while True:
        f = fonts.load(st.font, st.weight, round(size))
        tr = st.tracking * size
        lines, ok = _wrap(chars, f, tr, max_w, st.word_space)
        if (ok and len(lines) <= st.max_lines) or size <= max(7.0, lo * 0.5):
            break
        if ok and size <= lo:
            break  # długi tekst: lepsza dodatkowa linia niż nieczytelny stopień pisma
        size = max(size * 0.95 - 0.5, lo * 0.5, 7.0)
    asc, desc = f.getmetrics()
    # wysokość optyczna - część krojów ma bardzo duże zapasy w metryce
    cap = -f.getbbox("H", anchor="ls")[1]
    a, d = min(asc, cap * 1.42), min(desc, cap * 0.46)
    out: list[Line] = []
    word = 0
    for ln in lines:
        gl = _glyphs(ln, f, tr, word, st.word_space)
        word = (gl[-1].word if gl else word) + 1
        out.append(Line(gl, _text_w(ln, f, tr, st.word_space), ascent=a, height=a + d, font=f))
    if old_price:
        of = fonts.load(st.font, min(st.weight, 700), round(size * 0.46))
        oasc, odesc = of.getmetrics()
        s = clean_text(old_price)
        out.insert(0, Line(_glyphs([(c, False) for c in s], of, 0.0, -50), _text_w([(c, False) for c in s], of, 0.0), ascent=oasc * 0.96, height=(oasc + odesc) * 0.95,
                           font=of, strike=True, dim=0.72))
    y = 0.0
    for ln in out:
        ln.top = y
        y += ln.height * (1.0 if ln.strike else st.line_spacing)
    return Layout(out, max((ln.width for ln in out), default=0.0), out[-1].top + out[-1].height, round(size))


# --------------------------------------------------------------------------- malowanie liter


def _luma(c: Any) -> float:
    return float(0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) / 255


def vivid_accent(brand: BrandKit) -> str:
    """Kolor wyróżnienia czytelny na zdjęciu: akcent marki, a gdy blady - ciepła żółć."""
    for c in (brand.accent_color, brand.primary_color):
        rgb = hex_to_rgb(c)
        if max(rgb) - min(rgb) > 60 and 0.16 < _luma(rgb) < 0.93:
            return c
    return "#FFD60A"


_METAL = {
    "gold": ((0.0, (255, 246, 205)), (0.32, (240, 200, 110)), (0.5, (206, 150, 62)), (0.56, (255, 236, 172)), (0.8, (232, 182, 88)), (1.0, (176, 118, 42))),
    "chrome": ((0.0, (255, 255, 255)), (0.4, (176, 196, 220)), (0.52, (54, 62, 84)), (0.56, (236, 242, 255)), (0.8, (150, 168, 200)), (1.0, (232, 238, 250))),
    "ice": ((0.0, (255, 255, 255)), (0.5, (170, 226, 255)), (1.0, (70, 160, 240))),
    "fire": ((0.0, (255, 246, 170)), (0.4, (255, 184, 40)), (0.75, (255, 84, 20)), (1.0, (190, 20, 20))),
}


def _ramp(stops: Any, u: np.ndarray) -> np.ndarray:
    xs = [s[0] for s in stops]
    return np.stack([np.interp(u, xs, [s[1][c] for s in stops]) for c in range(3)], axis=-1).astype(np.float32)


class Painter:
    """Maluje grupę liter (jednostkę animacji) w wybranym efekcie. Zwraca warstwę spodnią i wierzchnią."""

    DARK = (12, 12, 18)

    def __init__(self, st: TypeStyle, brand: BrandKit, lay: Layout):
        self.st, self.brand, self.lay = st, brand, lay
        self.S = S = lay.size
        self.pad = int(S * {"neon": 1.0, "glow": 0.95, "fire": 0.9, "ice": 0.6, "extrude": 0.5, "echo": 0.5}.get(st.effect, 0.36)) + 4
        box_bg = (st.box_color or brand.primary_color) if st.box in ("lines", "solid", "pill") else None
        if st.color:
            self.fill = hex_to_rgb(st.color)
        else:
            self.fill = hex_to_rgb(readable_on(box_bg)) if box_bg else hex_to_rgb(brand.text_color)
        acc = st.accent or vivid_accent(brand)
        if box_bg and not st.accent:  # na kolorowym pasku wyróżnienie nie może zniknąć
            acc = "#FFE14D" if self.fill == (255, 255, 255) else readable_on(box_bg)
        if st.box == "marker" and not st.accent:
            acc = readable_on(st.box_color or vivid_accent(brand))
        self.acc = hex_to_rgb(acc)
        self.second = hex_to_rgb(st.color2 or vivid_accent(brand))

    def _mask(self, ln: Line, glyphs: list[Glyph], x0: float, w: int, h: int, stroke: int = 0, accent: bool | None = None) -> np.ndarray:
        img = Image.new("L", (w, h), 0)
        d = ImageDraw.Draw(img)
        with fonts.RASTER_LOCK:
            for g in glyphs:
                if accent is None or g.accent == accent:
                    d.text((self.pad + g.x - x0, self.pad + ln.ascent), g.ch, font=ln.font, fill=255, anchor="ls", stroke_width=stroke)
        return np.asarray(img, np.float32) / 255

    def paint(self, ln: Line, glyphs: list[Glyph]) -> tuple[Sprite | None, Sprite, float, float]:
        """(spód, wierzch, przesunięcie x, przesunięcie y) - przesunięcia względem początku linii."""
        x0 = glyphs[0].x
        x1 = max(g.x + g.w for g in glyphs)
        p, S, st, brand = self.pad, self.S, self.st, self.brand
        eff = st.effect
        w, h = int(math.ceil(x1 - x0)) + 2 * p, int(math.ceil(ln.height)) + 2 * p

        def mask(stroke: int = 0, accent: bool | None = None) -> np.ndarray:
            return self._mask(ln, glyphs, x0, w, h, stroke, accent)

        def blur(m: np.ndarray, s: float) -> np.ndarray:
            return cv2.GaussianBlur(m, (0, 0), max(0.6, s))

        M = mask()
        A = mask(accent=True) if any(g.accent for g in glyphs) else None
        under = np.zeros((h, w, 4), np.float32)
        over = np.zeros((h, w, 4), np.float32)
        yy = np.clip((np.arange(h, dtype=np.float32) - p - ln.ascent * 0.25) / max(1.0, ln.ascent * 0.75), 0, 1)[:, None].repeat(w, 1)
        fill = np.empty((h, w, 3), np.float32)
        fill[:] = self.fill

        if eff == "gradient":
            xx = (np.arange(w, dtype=np.float32)[None, :].repeat(h, 0) - p + x0) / max(1.0, self.lay.width)
            u = np.clip(xx * 0.75 + yy * 0.25, 0, 1)[..., None]
            c1 = np.asarray(hex_to_rgb(st.color or brand.primary_color), np.float32)
            if _luma(c1) < 0.3 and not st.color:  # ciemny kolor marki zginąłby na zdjęciu
                c1 = c1 * 0.45 + 255 * 0.55
            fill = c1 * (1 - u) + np.asarray(self.second, np.float32) * u
        elif eff in _METAL:
            fill = _ramp(_METAL[eff], yy)
        elif eff == "split":
            fill = np.where((yy > 0.52)[..., None], np.asarray(self.second, np.float32), np.asarray(self.fill, np.float32)).astype(np.float32)
        if A is not None and eff not in _METAL:
            fill = fill * (1 - A[..., None]) + np.asarray(self.acc, np.float32) * A[..., None]

        if eff in ("shadow", "gradient", "split", "hollow", "gold", "chrome", "ice"):
            _over(under, (0, 0, 0), np.clip(blur(M, S * 0.2) * 0.6, 0, 0.4))
            _over(under, (0, 0, 0), np.clip(blur(_shift(M, 0, S * 0.045), S * 0.06) * 1.1, 0, 0.68))
            if eff in ("gold", "chrome"):  # cienkie litery z metalu potrzebują ciemnej aureoli, żeby nie ginęły na pstrym tle
                _over(under, (0, 0, 0), np.clip(blur(M, S * 0.12) * 1.6, 0, 0.62))
        if eff in ("outline", "outline_thick", "sticker", "extrude"):
            sw = max(2, int(S * {"outline": 0.075, "outline_thick": 0.13, "sticker": 0.15, "extrude": 0.05}[eff]))
            OM = mask(sw)
            col: Any = self.DARK
            if eff == "sticker":
                col = (255, 255, 255)
                _over(under, (0, 0, 0), np.clip(blur(_shift(OM, 0, S * 0.06), S * 0.05), 0, 0.5))
                if _luma(self.fill) > 0.8:  # białe litery na białej naklejce - bierzemy kolor marki
                    fill[:] = hex_to_rgb(brand.primary_color)
                    if A is not None:
                        fill = fill * (1 - A[..., None]) + np.asarray(self.DARK, np.float32) * A[..., None]
            elif eff == "extrude":
                side = np.asarray(hex_to_rgb(st.color2 or brand.primary_color), np.float32)
                depth = max(4, int(S * 0.16))
                _over(under, (0, 0, 0), np.clip(blur(_shift(OM, depth, depth * 1.1), S * 0.08), 0, 0.55))
                for q in range(depth, 0, -1):
                    _over(under, side * (0.45 + 0.35 * (1 - q / depth)), _shift(OM, q * 0.75, q))
            else:
                _over(under, (0, 0, 0), np.clip(blur(_shift(OM, 0, S * 0.05), S * 0.06), 0, 0.5))
            _over(under, col, OM)
        if eff in ("glow", "neon", "fire", "ice"):
            base = {"fire": (255, 96, 10), "ice": (90, 180, 255)}.get(eff) or (hex_to_rgb(st.color) if eff == "neon" and st.color else self.second)
            gcol = np.asarray(base, np.float32)
            for s, a in ((0.34, 0.75), (0.16, 0.8), (0.06, 0.85 if eff == "neon" else 0.5)):
                _over(under, gcol, np.clip(blur(M, S * s) * a * 1.5, 0, 0.92))
            if eff == "neon":  # rurka: biały środek, kolorowa krawędź
                core = blur(cv2.erode(M, np.ones((3, 3), np.uint8), iterations=max(1, int(S * 0.015))), S * 0.02)[..., None]
                fill = gcol * (1 - core) + np.asarray((255, 252, 248), np.float32) * core
            elif eff == "glow":
                _over(under, (0, 0, 0), np.clip(blur(M, S * 0.03) * 0.35, 0, 0.35))
        if eff == "echo":
            OM = mask(max(1, int(S * 0.03)))
            for q, c in ((3, brand.secondary_color), (2, brand.primary_color), (1, brand.accent_color)):
                _over(under, hex_to_rgb(c), _shift(OM, 0, q * S * 0.075))
            _over(under, self.DARK, OM)
        if eff == "glitch":
            off = max(2.0, S * 0.04)
            _over(under, (0, 0, 0), np.clip(blur(M, S * 0.1) * 0.6, 0, 0.5))
            _over(under, (0, 240, 255), _shift(M, -off, off * 0.2) * 0.9)
            _over(under, (255, 0, 80), _shift(M, off, -off * 0.2) * 0.9)
        if eff == "hollow":
            ring = np.clip(mask(max(2, int(S * 0.03))) - M, 0, 1)
            if A is not None:  # wyróżnione słowo wypełnione - reszta konturem
                ring = np.maximum(ring, A)
            _over(over, fill, ring)
        elif eff == "paper":
            self._paper(under, over, glyphs, M, w, h)
        else:
            _over(over, fill, M)
            if eff in ("gold", "chrome"):  # fazka: jasna krawędź od góry, ciemna od dołu
                z = max(1.0, S * 0.018)
                over[..., :3] = np.minimum(over[..., :3] + np.clip(M - _shift(M, 0, z), 0, 1)[..., None] * 90, over[..., 3:4])
                over[..., :3] = np.maximum(over[..., :3] - np.clip(M - _shift(M, 0, -z), 0, 1)[..., None] * 70, 0)
        if ln.dim < 1:
            over *= ln.dim
            under *= ln.dim
        return (_u8(under) if under[..., 3].max() > 1 else None), _u8(over), x0 - p, -float(p)

    def _paper(self, under: np.ndarray, over: np.ndarray, glyphs: list[Glyph], M: np.ndarray, w: int, h: int) -> None:
        S, p = self.S, self.pad
        r = random.Random("".join(g.ch for g in glyphs))
        acc = hex_to_rgb(self.brand.accent_color)
        cream = (246, 240, 226)
        col, ink = r.choice([(cream, self.DARK), (self.DARK, cream), (acc, hex_to_rgb(readable_on(self.brand.accent_color)))])
        q = S * 0.14
        ys = np.where(M.max(axis=1) > 0.1)[0]
        t, b = (ys[0] - q, ys[-1] + q) if ys.size else (p, h - p)

        def j() -> float:
            return r.uniform(-0.05, 0.05) * S

        # pole lekko nierówne - jak wycięte nożyczkami
        poly = np.array([[p - q + j(), t + j()], [w - p + q + j(), t + j()], [w - p + q + j(), b + j()], [p - q + j(), b + j()]], np.float32)
        bm = np.zeros((h, w), np.uint8)
        cv2.fillPoly(bm, [np.round(poly * 8).astype(np.int32)], 255, cv2.LINE_AA, 3)
        bmf = bm.astype(np.float32) / 255
        _over(under, (0, 0, 0), np.clip(cv2.GaussianBlur(_shift(bmf, S * 0.02, S * 0.05), (0, 0), S * 0.05), 0, 0.5))
        _over(under, col, bmf)
        _over(over, ink, M)


def rounded(w: int, h: int, r: float, scale: int = 3) -> np.ndarray:
    """Maska zaokrąglonego prostokąta z wygładzoną krawędzią (0-255)."""
    w, h = max(1, w), max(1, h)
    img = Image.new("L", (w * scale, h * scale), 0)
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), radius=r * scale, fill=255)
    return np.asarray(img.resize((w, h), Image.Resampling.LANCZOS))


# --------------------------------------------------------------------------- animacje


@dataclass
class State:
    dx: float = 0.0
    dy: float = 0.0
    sx: float = 1.0
    sy: float = 1.0
    rot: float = 0.0
    alpha: float = 1.0
    blur: float = 0.0
    masked: bool = False  # ruch spod maski linii
    reveal: float = 1.0


def _zoomed(s: float, **kw: Any) -> State:
    return State(sx=s, sy=s, **kw)


def _animate(name: str, t: float, i: int, n: int, S: float, r: random.Random) -> State:
    """Ruch jednej jednostki (bloku, linii, słowa, litery): t 0 -> 1."""
    c = ez.clamp
    ox = ez.out_expo(t)
    if name == "none":
        return State()
    if name == "fade":
        return _zoomed(0.985 + 0.015 * ez.out_cubic(t), alpha=ez.smooth(t))
    if name == "slide_up":
        return State(dy=S * 1.5 * (1 - ox), alpha=c(t * 4))
    if name == "pop":
        return _zoomed(0.45 + 0.55 * ez.spring(t), alpha=c(t * 6))
    if name == "typewriter":
        return State(alpha=1.0 if t > 0 else 0.0)
    if name == "words_pop":
        return _zoomed(0.5 + 0.5 * ez.spring(t, 6, 10), alpha=c(t * 8))
    if name == "words_rise":
        return State(dy=S * 1.25 * (1 - ox), masked=True)
    if name in ("words_slam", "slam"):
        return _zoomed(1 + (1.9 if name == "words_slam" else 1.6) * (1 - ox), alpha=c(t * 3), blur=S * 0.1 * (1 - ox))
    if name == "words_blur":
        e = ez.out_cubic(t)
        return State(dy=S * 0.22 * (1 - e), alpha=ez.smooth(t), blur=S * 0.2 * (1 - e))
    if name == "letters_rise":
        return State(dy=S * 1.25 * (1 - ox), rot=8 * (1 - ox), masked=True)
    if name == "letters_drop":
        return State(dy=-S * 1.6 * (1 - ez.out_bounce(t)), alpha=c(t * 6))
    if name == "letters_wave":
        return State(dy=S * 0.75 * (1 - ez.out_back(t, 2.6)), alpha=c(t * 4))
    if name == "letters_spin":
        e = ez.out_back(t, 1.4)
        return _zoomed(max(0.02, e), rot=-160 * (1 - e), alpha=c(t * 4))
    if name == "letters_scatter":
        return State(dx=r.uniform(-5, 5) * S * (1 - ox), dy=r.uniform(-4, 4) * S * (1 - ox), rot=r.uniform(-120, 120) * (1 - ox), alpha=c(t * 3), blur=S * 0.06 * (1 - ox))
    if name == "lines_slide":
        return State(dx=(-1 if i % 2 else 1) * S * 9 * (1 - ox), alpha=c(t * 5))
    if name == "lines_up":
        return State(dy=S * 1.3 * (1 - ox), masked=True)
    if name == "zoom_out":
        return _zoomed(1 + 0.35 * (1 - ox), alpha=ez.smooth(t * 1.6))
    if name == "zoom_blur":
        return _zoomed(0.55 + 0.45 * ox, alpha=ez.smooth(t * 2), blur=S * 0.28 * (1 - ox))
    if name == "blur_in":
        return State(alpha=ez.smooth(t * 1.3), blur=S * 0.32 * (1 - ez.out_cubic(t)))
    if name == "elastic":
        e = ez.spring(t, 5, 15)
        return State(sx=0.3 + 0.7 * e, sy=0.3 + 0.7 * (2 - e if e > 1 else e), alpha=c(t * 8))
    if name == "bounce":
        return State(dy=-S * 4 * (1 - ez.out_bounce(t)), alpha=c(t * 8))
    if name == "flip":
        return State(sy=max(0.02, ez.out_back(t, 1.2)), dy=S * 0.4 * (1 - ez.out_cubic(t)), alpha=c(t * 5))
    if name == "swing":
        return State(rot=-22 * (1 - ez.spring(t, 4.5, 12)), dy=-S * 0.6 * (1 - ez.out_cubic(t)), alpha=c(t * 6))
    if name == "wipe":
        return State(reveal=ez.in_out_cubic(t))
    if name == "tracking":
        return State(dx=(i - (n - 1) / 2) * S * 0.16 * (ox - 1), alpha=ez.smooth(t * 1.4), blur=S * 0.05 * (1 - ez.out_cubic(t)))
    if name == "stretch":
        e = ez.out_back(t, 1.3)
        return State(sx=2.4 - 1.4 * e, sy=0.2 + 0.8 * e, alpha=c(t * 5), blur=S * 0.05 * (1 - c(e)))
    if name == "glitch_in":
        return State(dx=r.choice((-1, 1)) * r.random() * S * 0.9 * (1 - t) if t < 0.85 else 0.0, sx=1 + 0.25 * r.random() * (1 - t),
                     alpha=1.0 if r.random() < 0.45 + t * 0.6 else 0.0)
    if name == "scramble":
        return State(alpha=c(t * 6))
    if name == "count":
        return _zoomed(1 + 0.05 * math.sin(math.pi * c(t)), alpha=c(t * 6))
    if name == "flicker_in":
        return State(alpha=1.0 if t > 0.8 or math.sin(t * 61 + i * 2.1) + math.sin(t * 37 + i) > 0.35 - t else 0.12)
    return State(alpha=ez.smooth(t))


# nazwa -> (jednostka ruchu, czas jednostki, największe opóźnienie ostatniej jednostki)
TIMING: dict[str, tuple[str, float, float]] = {
    "none": ("block", 0.001, 0), "fade": ("block", 0.35, 0), "slide_up": ("block", 0.55, 0), "pop": ("block", 0.5, 0), "typewriter": ("letter", 0.01, 1.3),
    "words_pop": ("word", 0.4, 0.75), "words_rise": ("word", 0.6, 0.45), "words_slam": ("word", 0.26, 0.7), "words_blur": ("word", 0.6, 0.6),
    "letters_rise": ("letter", 0.55, 0.5), "letters_drop": ("letter", 0.6, 0.6), "letters_wave": ("letter", 0.55, 0.6), "letters_spin": ("letter", 0.55, 0.5),
    "letters_scatter": ("letter", 0.75, 0.2), "lines_slide": ("line", 0.6, 0.25), "lines_up": ("line", 0.75, 0.3), "slam": ("block", 0.3, 0),
    "zoom_out": ("block", 0.7, 0), "zoom_blur": ("block", 0.6, 0), "blur_in": ("block", 0.6, 0), "elastic": ("word", 0.8, 0.3), "bounce": ("block", 0.75, 0),
    "flip": ("line", 0.55, 0.2), "swing": ("block", 0.9, 0), "wipe": ("block", 0.7, 0), "tracking": ("letter", 1.0, 0), "stretch": ("word", 0.5, 0.3),
    "glitch_in": ("line", 0.42, 0.08), "scramble": ("text", 0.75, 0), "count": ("text", 1.1, 0), "flicker_in": ("word", 0.7, 0.25),
}
OUT_DUR = {"none": 0.0, "fade": 0.22, "auto": 0.2, "letters_fall": 0.5, "wipe": 0.35, "blur": 0.3, "zoom": 0.26}


def _out_state(name: str, t: float, S: float) -> State:
    """Wyjście całego bloku: t 0 -> 1."""
    e = ez.in_cubic(t)
    if name in ("slide_down", "slide_up"):
        return State(dy=S * 1.6 * e * (1 if name == "slide_down" else -1), alpha=1 - ez.smooth(t))
    if name == "zoom":
        return _zoomed(1 + 0.9 * e, alpha=1 - ez.smooth(t), blur=S * 0.18 * e)
    if name == "shrink":
        return _zoomed(max(0.02, 1 - 0.75 * e), alpha=1 - e)
    if name == "blur":
        return State(alpha=1 - ez.smooth(t), blur=S * 0.3 * t)
    if name == "glitch":
        k = int(t * 9)
        return State(dx=S * 0.5 * t * (-1 if k % 2 else 1), alpha=0.0 if k % 3 == 2 else 1 - t * 0.5)
    return State(alpha=1 - ez.smooth(t))


@dataclass
class Unit:
    under: Sprite | None
    over: Sprite
    cx: float  # środek względem środka bloku
    cy: float
    line: int
    top: float
    bottom: float


_PAD_X = {"lines": 0.26, "pill": 0.52, "panel": 0.48, "glass": 0.52, "frame": 0.48, "solid": 0.42}
_PAD_Y = {"lines": 0.1, "pill": 0.26, "panel": 0.36, "glass": 0.36, "frame": 0.36, "solid": 0.28}


class TextBlock:
    """Ułożony i namalowany tekst: warstwa statyczna + jednostki do animacji."""

    def __init__(self, text: str, st: TypeStyle, brand: BrandKit, max_w: float, k: float, unit: str = "block"):
        self.st, self.brand, self.k = st, brand, k
        old = ""
        if "|" in text and st.box == "pill":
            old, text = (p.strip() for p in text.split("|", 1))
        S0 = st.size * k
        self.lay = layout(text, st, max_w - 2 * S0 * _PAD_X.get(st.box, 0.0), k, old)
        self.S = S = self.lay.size
        painter = self.painter = Painter(st, brand, self.lay)
        self.pad_x, self.pad_y = S * _PAD_X.get(st.box, 0.0), S * _PAD_Y.get(st.box, 0.0)
        tw, th = self.lay.width, self.lay.height
        if st.box == "lines":
            th += 2 * self.pad_y * len(self.lay.lines)
            for i, ln in enumerate(self.lay.lines):
                ln.top += self.pad_y * (2 * i + 1)
        self.w, self.h = tw + 2 * self.pad_x, th + (0 if st.box == "lines" else 2 * self.pad_y)
        self.oy = oy = -self.h / 2 + (0 if st.box == "lines" else self.pad_y)
        self.units: list[Unit] = []
        for li, ln in enumerate(self.lay.lines):
            if not ln.glyphs:
                continue
            lx = self._line_x(ln)
            if ln.strike or unit in ("block", "line") and st.effect != "paper":
                groups = [ln.glyphs]
            elif unit == "letter" and st.effect != "paper":
                groups = [[g] for g in ln.glyphs]
            else:
                groups = []
                for g in ln.glyphs:
                    if groups and groups[-1][0].word == g.word:
                        groups[-1].append(g)
                    else:
                        groups.append([g])
            for gl in groups:
                u, o, dx, dy = painter.paint(ln, gl)
                hh, ww = o.shape[:2]
                top = oy + ln.top
                if ln.strike:  # przekreślenie starej ceny
                    yy, e = painter.pad + ln.ascent * 0.66, S * 0.05
                    cv2.line(o, (int(painter.pad - e), int(yy + e / 2)), (int(ww - painter.pad + e), int(yy - e / 2)), (*painter.fill, 255), max(2, int(e)), cv2.LINE_AA)
                self.units.append(Unit(u, o, lx + dx + ww / 2, top + dy + hh / 2, li, top, top + ln.height))
        self.box_mask: np.ndarray | None = None
        self.box = self._make_box() if st.box != "none" else None
        # całość w spoczynku
        ext_x = max([self.w / 2 + S * 0.5, *(abs(u.cx) + u.over.shape[1] / 2 for u in self.units)]) + 4
        ext_y = max([self.h / 2 + S * 0.5, *(abs(u.cy) + u.over.shape[0] / 2 for u in self.units)]) + 4
        self.ext = (ext_x, ext_y)
        self.sprite: Sprite = np.zeros((int(ext_y) * 2, int(ext_x) * 2, 4), np.uint8)
        if self.box is not None and st.box != "glass":
            _merge(self.sprite, self.box, 0, 0)
        for attr in ("under", "over"):
            for un in self.units:
                s = getattr(un, attr)
                if s is not None:
                    _merge(self.sprite, s, un.cx, un.cy)

    def _line_x(self, ln: Line) -> float:
        if self.st.align == "left":
            return -self.w / 2 + self.pad_x
        if self.st.align == "right":
            return self.w / 2 - self.pad_x - ln.width
        return -ln.width / 2

    def _make_box(self) -> Sprite:
        st, S, brand = self.st, self.S, self.brand
        m = int(S * 0.3) + 4
        W, H = int(math.ceil(self.w)) + 2 * m, int(math.ceil(self.h)) + 2 * m
        out = np.zeros((H, W, 4), np.float32)
        col = hex_to_rgb(st.box_color) if st.box_color else None

        def rect(x: float, y: float, w: float, h: float, r: float) -> np.ndarray:
            mk = np.zeros((H, W), np.float32)
            rm = rounded(int(round(w)), int(round(h)), r).astype(np.float32) / 255
            x0, y0 = int(round(x)), int(round(y))
            y1, x1 = min(H, y0 + rm.shape[0]), min(W, x0 + rm.shape[1])
            mk[max(0, y0):y1, max(0, x0):x1] = rm[max(0, -y0):y1 - y0, max(0, -x0):x1 - x0]
            return mk

        cx, cy = W / 2, H / 2
        if st.box in ("lines", "marker", "underline"):
            marked = any(g.accent for x in self.lay.lines for g in x.glyphs)
            for ln in self.lay.lines:
                if not ln.glyphs:
                    continue
                lx, top = cx + self._line_x(ln), cy + self.oy + ln.top
                if st.box == "lines":
                    _over(out, col or hex_to_rgb(brand.primary_color),
                          rect(lx - self.pad_x, top - self.pad_y, ln.width + 2 * self.pad_x, ln.height + 2 * self.pad_y + 1, S * 0.16))
                    continue
                runs: list[list[float]] = []  # wyróżnione słowa, a gdy ich nie ma - cała linia
                for g in ln.glyphs:
                    if marked and not g.accent:
                        continue
                    if runs and g.x - runs[-1][1] < S * 0.5:
                        runs[-1][1] = g.x + g.w
                    else:
                        runs.append([g.x, g.x + g.w])
                for a, b in runs:
                    r = (rect(lx + a - S * 0.12, top + ln.ascent * 0.14, b - a + S * 0.24, ln.ascent * 1.06, S * 0.06) if st.box == "marker"
                         else rect(lx + a, top + ln.ascent + S * 0.1, b - a, max(4, S * 0.09), S * 0.04))
                    _over(out, col or hex_to_rgb(vivid_accent(brand)), r * 0.97)
            return _u8(out)
        radius = {"pill": min(self.h / 2, S * 0.95) if len(self.lay.lines) == 1 else S * 0.5, "panel": S * 0.42, "glass": S * 0.5, "frame": S * 0.1, "solid": S * 0.12}[st.box]
        mk = rect(m, m, self.w, self.h, radius)
        if st.box == "panel":
            _over(out, col or (10, 10, 16), mk * 0.66)
        elif st.box == "frame":
            t = max(3, int(S * 0.06))
            ring = np.clip(mk - rect(m + t, m + t, self.w - 2 * t, self.h - 2 * t, max(1.0, radius - t)), 0, 1)
            _over(out, (0, 0, 0), cv2.GaussianBlur(ring, (0, 0), S * 0.06) * 0.5)
            _over(out, col or self.painter.fill, ring)
        elif st.box == "glass":
            self.box_mask = mk
            edge = np.clip(mk - cv2.erode(mk, np.ones((3, 3), np.uint8), iterations=max(1, int(S * 0.02))), 0, 1)
            grad = np.linspace(1.0, 0.35, H, dtype=np.float32)[:, None]
            _over(out, (255, 255, 255), mk * (0.1 + 0.1 * grad))
            _over(out, (255, 255, 255), edge * 0.55 * grad)
        else:
            _over(out, (0, 0, 0), np.clip(cv2.GaussianBlur(_shift(mk, 0, S * 0.08), (0, 0), S * 0.1), 0, 0.45))
            _over(out, col or hex_to_rgb(brand.primary_color), mk)
        return _u8(out)


def _merge(dst: Sprite, src: Sprite, cx: float, cy: float) -> None:
    """Warstwa nad warstwą (obie z przemnożoną alfą), pozycja względem środka."""
    H, W = dst.shape[:2]
    h, w = src.shape[:2]
    fx, fy = W / 2 + cx - w / 2, H / 2 + cy - h / 2
    x, y = math.floor(fx), math.floor(fy)
    if abs(fx - x) > 0.02 or abs(fy - y) > 0.02:
        src = cv2.warpAffine(src, np.array([[1, 0, fx - x], [0, 1, fy - y]], np.float32), (w + 1, h + 1))
        h, w = src.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    s = src[y0 - y:y1 - y, x0 - x:x1 - x]
    inv = cv2.merge([cv2.bitwise_not(s[..., 3])] * 4)
    dst[y0:y1, x0:x1] = cv2.add(cv2.multiply(dst[y0:y1, x0:x1], inv, scale=1 / 255), s)


# --------------------------------------------------------------------------- teksty zmienne w czasie (licznik, dekodowanie)

_NUM = re.compile(r"\d(?:[\d  ]*\d)?(?:[.,]\d+)?")


def count_texts(text: str, n: int = 26) -> list[str]:
    """Kolejne stany licznika: liczby rosną od zera do wartości z tekstu."""
    out = []
    for q in range(n - 1):
        u = ez.out_expo(q / (n - 1))

        def sub(m: re.Match[str], u: float = u) -> str:
            raw = m.group(0)
            digits = raw.replace(" ", "").replace(NBSP, "")
            sep = "," if "," in digits else "."
            dec = len(digits.split(sep)[1]) if sep in digits else 0
            whole, _, frac = f"{float(digits.replace(',', '.')) * u:.{dec}f}".partition(".")
            if " " in raw or NBSP in raw:
                whole = re.sub(r"(?<=\d)(?=(\d{3})+$)", " ", whole)
            return whole + (sep + frac if dec else "")

        out.append(_NUM.sub(sub, text))
    return [*out, text]


def scramble_texts(text: str, n: int = 14) -> list[str]:
    rnd = random.Random(text)
    pool = "ABCDEFGHKLMNPRSTUWXYZ0123456789#%&"
    out = []
    for q in range(n):
        keep = q / (n - 1) * len(text)
        out.append("".join(c if (j < keep or c in " |*\n") else rnd.choice(pool) for j, c in enumerate(text)))
    return out


# --------------------------------------------------------------------------- warstwa tekstu na osi czasu sceny


class TextClip:
    def __init__(self, ov: Any, brand: BrandKit, size: tuple[int, int], scene_duration: float, beats: list[float] | None = None):
        W, H = size
        self.W, self.H = W, H
        k = min(W, H) / 1080
        self.st = st = resolve_style(ov, brand)
        self.anim = anim = ov.animation if ov.animation in TIMING else "fade"
        unit, ud, stag = TIMING[anim]
        self.loop = getattr(ov, "loop", None) or "none"
        self.out = getattr(ov, "animation_out", None) or "auto"
        if self.loop == "wave" or self.out == "letters_fall":
            unit = "letter"
        sa = safe_area(W, H)
        bx, by = getattr(ov, "x", None), getattr(ov, "y", None)
        # własna pozycja = cały kadr do dyspozycji, inaczej strefa wolna od przycisków aplikacji
        max_w = W * 0.92 if bx is not None else W - sa.left - sa.right + 60 * k
        if getattr(ov, "max_width", None):
            max_w = W * ov.max_width
        self.unit = unit
        self.block = TextBlock(ov.text, st, brand, max_w, k, "block" if unit == "text" else unit)
        self.frames: list[TextBlock] = []
        if unit == "text":
            fixed = replace(st, size=self.block.S / (k * fonts.size_factor(st.font)), min_size=1, max_lines=20)
            texts = count_texts(ov.text) if anim == "count" else scramble_texts(ov.text)
            self.frames = [TextBlock(t, fixed, brand, max_w * 1.5 if "\n" not in t else max_w, k) for t in texts[:-1]] if len(self.block.lay.lines) == 1 else \
                          [TextBlock(t, fixed, brand, max_w, k) for t in texts[:-1]]
        self.start = float(ov.start)
        self.end = min(float(ov.end) if ov.end is not None else scene_duration, scene_duration)
        cuts_out = self.end >= scene_duration - 0.05  # tekst do końca sceny znika razem z nią
        life = max(0.05, self.end - self.start)
        n = len(self.block.units)
        stagger = min(stag / (n - 1), 0.05 if unit == "letter" else 0.1) if n > 1 else 0.0
        speed = float(getattr(ov, "animation_speed", None) or 1.0)
        total = (ud + stagger * max(0, n - 1)) / speed
        self.in_dur = min(total, life * 0.6)
        q = self.in_dur / total if total > 0 else 1.0
        self.ud, self.stagger = ud / speed * q, stagger / speed * q
        self.out_dur = 0.0 if self.out == "none" or (self.out == "auto" and cuts_out) else min(OUT_DUR.get(self.out, 0.3), life * 0.35)
        self.beats = beats or []
        bw, bh = self.block.w, self.block.h
        self.cx = sa.left + (W - sa.left - sa.right) / 2
        if st.align == "left":
            self.cx = sa.left + bw / 2
        elif st.align == "right":
            self.cx = W - sa.right - bw / 2
        top, bottom = sa.top, H - sa.bottom
        if ov.position == "top":
            self.cy = top + bh / 2
        elif ov.position == "bottom":
            self.cy = bottom - bh / 2
        else:
            self.cy = top + (bottom - top) * {"upper": 0.22, "lower": 0.78}.get(ov.position, 0.5)
        if bx is not None:
            self.cx = W * bx
        if by is not None:
            self.cy = H * by
        m = 8 * k
        if bh < H - 2 * m:
            self.cy = min(max(self.cy, bh / 2 + m), H - bh / 2 - m)
        if bw < W - 2 * m:
            self.cx = min(max(self.cx, bw / 2 + m), W - bw / 2 - m)

    @property
    def bbox(self) -> tuple[float, float, float, float]:
        return self.cx - self.block.w / 2, self.cy - self.block.h / 2, self.cx + self.block.w / 2, self.cy + self.block.h / 2

    def _loop_state(self, t: float, gt: float) -> State:
        s = State()
        S = self.block.S
        if self.loop == "pulse":
            s.sx = s.sy = 1 + 0.035 * (0.5 - 0.5 * math.cos(2 * math.pi * t / 0.9))
        elif self.loop == "beat":
            last = max((b for b in self.beats if b <= gt + 1e-3), default=None) if self.beats else gt - (gt % 0.5)
            if last is not None:
                s.sx = s.sy = 1 + 0.09 * math.exp(-(gt - last) * 9)
        elif self.loop == "float":
            s.dy, s.rot = math.sin(t * 2.1) * S * 0.09, math.sin(t * 1.3) * 0.8
        elif self.loop == "wiggle":
            r = random.Random(int(t * 9))
            s.rot, s.dx, s.dy = r.uniform(-1.8, 1.8), r.uniform(-1, 1) * S * 0.02, r.uniform(-1, 1) * S * 0.02
        elif self.loop == "swing":
            s.rot = math.sin(t * 3.0) * 3.2
        elif self.loop == "flicker":
            v = math.sin(t * 23.0) + math.sin(t * 41.7) + math.sin(t * 7.3)
            s.alpha = 0.55 if v > 2.05 else 0.93 + 0.07 * math.sin(t * 60)
        return s

    def draw(self, frame: np.ndarray, t: float, gt: float = 0.0) -> None:
        """Rysuje warstwę w chwili t sceny (gt = czas całego filmu, do rytmu)."""
        if t < self.start - 1e-6 or t >= self.end:
            return
        lt = t - self.start
        b = self.block
        S = b.S
        base_rot = self.st.rotation
        left = self.end - t
        exiting = self.out_dur > 0 and left < self.out_dur
        out_t = 1 - left / self.out_dur if exiting else 0.0
        lp = self._loop_state(lt, gt)
        if exiting and self.out not in ("letters_fall", "wipe"):
            o = _out_state("fade" if self.out == "auto" else self.out, out_t, S)
            lp = State(lp.dx + o.dx, lp.dy + o.dy, lp.sx * o.sx, lp.sy * o.sy, lp.rot + o.rot, lp.alpha * o.alpha, o.blur)
        animating = lt < self.in_dur
        cx, cy = self.cx + lp.dx, self.cy + lp.dy

        if self.frames and animating:
            u = lt / self.in_dur
            s = _animate(self.anim, u, 0, 1, S, random.Random(0))
            self._glass(frame, cx, cy, s.alpha * lp.alpha)
            blk = self.frames[min(int(u * len(self.frames)), len(self.frames) - 1)]
            blit(frame, blk.sprite, cx, cy, s.sx * lp.sx, s.sy * lp.sy, base_rot + lp.rot, s.alpha * lp.alpha)
            return
        if not animating and self.loop != "wave" and not (exiting and self.out == "letters_fall"):
            clip = None
            if exiting and self.out == "wipe":
                clip = (int(cx - b.ext[0] + 2 * b.ext[0] * ez.in_out_cubic(out_t)), 0, self.W, self.H)
            self._glass(frame, cx, cy, lp.alpha)
            blit(frame, b.sprite, cx, cy, lp.sx, lp.sy, base_rot + lp.rot, lp.alpha, lp.blur, clip)
            if self.loop == "shimmer":
                self._shimmer(frame, cx, cy, lt, lp.alpha, base_rot)
            return
        if animating and self.unit == "block":
            s = _animate(self.anim, ez.clamp(lt / self.ud), 0, 1, S, random.Random(0))
            clip = (0, 0, int(cx - b.ext[0] + 2 * b.ext[0] * s.reveal), self.H) if s.reveal < 1 else None
            self._glass(frame, cx + s.dx, cy + s.dy, s.alpha * lp.alpha * (0.0 if s.reveal < 0.5 else 1.0))
            blit(frame, b.sprite, cx + s.dx, cy + s.dy, s.sx * lp.sx, s.sy * lp.sy, base_rot + s.rot + lp.rot, s.alpha * lp.alpha, s.blur + lp.blur, clip)
            return
        self._draw_units(frame, lt, cx, cy, lp, animating, out_t if exiting and self.out == "letters_fall" else 0.0)

    def _draw_units(self, frame: np.ndarray, lt: float, cx: float, cy: float, lp: State, animating: bool, fall: float) -> None:
        b = self.block
        S, rot = b.S, self.st.rotation
        if b.box is not None:
            e = ez.out_expo(lt / max(0.12, min(0.35, self.in_dur))) if animating else 1.0
            flat = self.st.box in ("marker", "underline")  # zakreślacz "maluje się" na szerokość
            self._glass(frame, cx, cy, e * lp.alpha)
            if self.st.box != "glass":
                blit(frame, b.box, cx, cy, e if flat else 0.6 + 0.4 * e, 1.0, rot, e * lp.alpha * (1 - fall))
        n = len(b.units)
        ca, sa = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        states: list[State] = []
        for i in range(n):
            s = State()
            if animating:
                ut = (lt - i * self.stagger) / self.ud
                if ut < 0:
                    states.append(State(alpha=0))
                    continue
                s = _animate(self.anim, ez.clamp(ut), i, n, S, random.Random(i * 977 + (int(lt * 30) if self.anim == "glitch_in" else 0)))
            if self.loop == "wave":
                s.dy += math.sin(lt * 4.2 - i * 0.45) * S * 0.09
            if fall > 0:
                r = random.Random(i)
                q = ez.clamp(fall * 1.5 - r.random() * 0.5)
                s.dy += S * 6 * q * q
                s.rot += r.uniform(-90, 90) * q
                s.alpha *= 1 - ez.smooth(q)
            states.append(s)
        for attr in ("under", "over"):
            for u, s in zip(b.units, states):
                sp = getattr(u, attr)
                if sp is None or s.alpha <= 0:
                    continue
                x, y = u.cx + s.dx, u.cy + s.dy
                clip = (0, int(cy + u.top - S * 0.12), self.W, int(cy + u.bottom + S * 0.14)) if s.masked and rot == 0 else None
                blit(frame, sp, cx + x * ca - y * sa, cy + x * sa + y * ca, s.sx, s.sy, rot + s.rot, s.alpha * lp.alpha, s.blur, clip)

    def _roi(self, w: int, h: int, cx: float, cy: float) -> tuple[int, int, int, int, int, int] | None:
        x0, y0 = int(round(cx - w / 2)), int(round(cy - h / 2))
        X0, Y0, X1, Y1 = max(0, x0), max(0, y0), min(self.W, x0 + w), min(self.H, y0 + h)
        return None if X1 <= X0 or Y1 <= Y0 else (x0, y0, X0, Y0, X1, Y1)

    def _glass(self, frame: np.ndarray, cx: float, cy: float, alpha: float) -> None:
        """Matowe szkło: rozmyte tło filmu pod panelem."""
        b = self.block
        if b.box_mask is None or b.box is None or alpha < 0.01:
            return
        m = b.box_mask
        box = self._roi(m.shape[1], m.shape[0], cx, cy)
        if box is None:
            return
        x0, y0, X0, Y0, X1, Y1 = box
        roi = frame[Y0:Y1, X0:X1]
        small = cv2.resize(roi, (max(2, (X1 - X0) // 8), max(2, (Y1 - Y0) // 8)), interpolation=cv2.INTER_AREA)
        bl = cv2.resize(cv2.GaussianBlur(small, (0, 0), max(0.8, b.S * 0.035)), (X1 - X0, Y1 - Y0), interpolation=cv2.INTER_CUBIC)
        a = (m[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0] * alpha).astype(np.float32)
        frame[Y0:Y1, X0:X1] = cv2.blendLinear(bl, roi, a, 1 - a)
        blit(frame, b.box, round(cx - m.shape[1] / 2) + m.shape[1] / 2, round(cy - m.shape[0] / 2) + m.shape[0] / 2, alpha=alpha)

    def _shimmer(self, frame: np.ndarray, cx: float, cy: float, t: float, alpha: float, rot: float) -> None:
        """Smuga światła przechodząca po literach co kilka sekund."""
        u = (t % 2.4) / 0.9
        sp = self.block.sprite
        h, w = sp.shape[:2]
        box = self._roi(w, h, cx, cy)
        if u > 1 or rot or box is None:
            return
        x0, y0, X0, Y0, X1, Y1 = box
        xs = np.arange(X0 - x0, X1 - x0, dtype=np.float32)[None, :] + np.arange(Y0 - y0, Y1 - y0, dtype=np.float32)[:, None] * 0.45
        band = np.exp(-((xs - (u * 1.6 - 0.2) * w) / (self.block.S * 0.38)) ** 2)
        s = sp[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
        lum = s[..., :3].max(axis=2).astype(np.float32) / 255 * (s[..., 3] > 200)  # same litery, bez cienia
        add = (band * lum * 190 * alpha).astype(np.uint8)
        frame[Y0:Y1, X0:X1] = cv2.add(frame[Y0:Y1, X0:X1], cv2.cvtColor(add, cv2.COLOR_GRAY2RGB))


# --------------------------------------------------------------------------- napisy z mowy

SUBTITLE_STYLES: dict[str, dict[str, Any]] = {
    "karaoke": {"label": "Karaoke (podświetlane słowo)", "font": "montserrat", "size": 70, "effect": "outline", "mode": "color", "lines": 2},
    "bold": {"label": "Bold (duże pojedyncze słowa)", "font": "montserrat", "weight": 900, "size": 118, "effect": "outline", "mode": "single", "upper": True, "lines": 2},
    "classic": {"label": "Klasyczne", "font": "montserrat", "size": 62, "effect": "outline", "mode": "none", "lines": 3},
    "viral": {"label": "Viral (słowa wyskakują)", "font": "kanit", "weight": 900, "size": 88, "effect": "outline_thick", "mode": "pop", "upper": True, "lines": 2},
    "box": {"label": "Kolorowy blok pod słowem", "font": "poppins", "weight": 800, "size": 72, "effect": "shadow", "mode": "box", "lines": 2},
    "reveal": {"label": "Słowa pojawiają się z mową", "font": "poppins", "weight": 700, "size": 68, "effect": "shadow", "mode": "reveal", "lines": 3},
    "glow": {"label": "Świecące słowo", "font": "outfit", "weight": 800, "size": 74, "effect": "shadow", "mode": "glow", "lines": 2},
    "clean": {"label": "Dyskretne (dokument)", "font": "outfit", "weight": 600, "size": 52, "effect": "shadow", "mode": "none", "lines": 2},
    "panel": {"label": "Na ciemnym panelu", "font": "rubik", "weight": 600, "size": 56, "effect": "none", "box": "panel", "mode": "none", "lines": 3},
    "serif": {"label": "Elegancka kursywa", "font": "playfair_italic", "weight": 600, "size": 72, "effect": "shadow", "mode": "reveal", "lines": 2},
    "anton": {"label": "Mocny nagłówek", "font": "anton", "size": 96, "effect": "shadow", "mode": "color", "upper": True, "lines": 2},
}


def _word_text(w: Any) -> str:
    return clean_text(w.text).replace("*", "").replace("\n", " ").strip()


def _ink_len(s: str) -> int:
    return len(s.replace(" ", "").replace(NBSP, ""))


class SubtitleTrack:
    def __init__(self, sb: Any, brand: BrandKit, size: tuple[int, int]):
        from .subtitles import cue_words

        self.W, self.H = size
        self.brand = brand
        self.cfg = SUBTITLE_STYLES.get(sb.subtitle_style, SUBTITLE_STYLES["classic"])
        self.cues = sorted(sb.subtitles, key=lambda c: c.start)
        self.cue_words = cue_words
        self.k = min(size) / 1080
        self.pos = sb.subtitle_position
        self.y = getattr(sb, "subtitle_y", None)
        self.hl: str = getattr(sb, "subtitle_accent", None) or vivid_accent(brand)
        up = getattr(sb, "subtitle_uppercase", None)
        self.st = TypeStyle(font=getattr(sb, "subtitle_font", None) or self.cfg["font"], weight=self.cfg.get("weight", 800),
                            size=self.cfg["size"] * (getattr(sb, "subtitle_size", None) or 1.0), min_size=30, max_lines=self.cfg["lines"],
                            upper=self.cfg.get("upper", False) if up is None else up, effect=self.cfg["effect"],
                            box=self.cfg.get("box", "none"), color=getattr(sb, "subtitle_color", None) or "#FFFFFF", line_spacing=1.04,
                            word_space=0.2 if self.cfg["mode"] in ("pop", "glow", "box") else 0.1)  # aktywne słowo rośnie - potrzebuje miejsca
        self._cache: dict[Any, Any] = {}
        self._lock = threading.Lock()

    def prepare(self) -> None:
        for i in range(len(self.cues)):
            self._build(i)

    def _build(self, i: int) -> Any:
        with self._lock:
            if i not in self._cache:
                self._cache[i] = self._make(self.cues[i])
            return self._cache[i]

    def _make(self, cue: Any) -> Any:
        sa = safe_area(self.W, self.H)
        max_w = self.W - sa.left - sa.right
        words = [w for w in self.cue_words(cue) if _word_text(w)]
        mode = self.cfg["mode"]

        def block(text: str, st: TypeStyle, unit: str = "block") -> TextBlock:
            return TextBlock(text, st, self.brand, max_w, self.k, unit)

        if mode == "none" or not words:
            return "static", block(cue.text, self.st), None, words, []
        if mode == "single":
            return "single", [block(_word_text(w), replace(self.st, color=self.hl if len(w.text) >= 7 or q % 4 == 2 else self.st.color))
                              for q, w in enumerate(words)], None, words, []
        # każde słowo malujemy w stanie zwykłym i aktywnym; układ wspólny, żeby nic nie skakało
        text = " ".join(_word_text(w) for w in words)
        active = {"box": replace(self.st, color=readable_on(self.hl), effect="none"),
                  "glow": replace(self.st, color="#FFFFFF", color2=self.hl, effect="glow")}.get(mode, replace(self.st, color=self.hl))
        normal = block(text, self.st, "word")
        return mode, normal, block(text, active, "word"), words, self._owners(normal, words)

    @staticmethod
    def _owners(blk: TextBlock, words: list[Any]) -> list[int]:
        """Które słowo mowy odpowiada każdej jednostce układu (słowo mowy może mieć w środku spację)."""
        owners: list[int] = []
        wi, left = 0, _ink_len(_word_text(words[0]))
        for ln in blk.lay.lines:
            counts: list[list[int]] = []
            for g in ln.glyphs:
                if counts and counts[-1][0] == g.word:
                    counts[-1][1] += 1
                else:
                    counts.append([g.word, 1])
            for _, c in counts:
                owners.append(wi)
                left -= c
                while left <= 0 and wi < len(words) - 1:
                    wi += 1
                    left += _ink_len(_word_text(words[wi]))
        return owners

    def _center(self, h: float) -> tuple[float, float]:
        sa = safe_area(self.W, self.H)
        top, bottom = sa.top, self.H - sa.bottom
        cy = self.H * self.y if self.y is not None else top + (bottom - top) * {"upper": 0.22, "center": 0.5}.get(self.pos, 0.82)
        return sa.left + (self.W - sa.left - sa.right) / 2, min(max(cy, h / 2 + 4), self.H - h / 2 - 4)

    def draw(self, frame: np.ndarray, t: float) -> None:
        i = next((i for i, c in enumerate(self.cues) if c.start <= t < c.end), None)
        if i is None:
            return
        mode, a, b, words, owner = self._build(i)
        ct = t - self.cues[i].start
        if mode == "static":
            cx, cy = self._center(a.h)
            blit(frame, a.sprite, cx, cy, alpha=ez.clamp(0.3 + ct / 0.1))
            return
        act = max((q for q, w in enumerate(words) if w.start <= t + 1e-3), default=-1)
        if mode == "single":
            q = max(0, act)
            e = 0.72 + 0.28 * ez.spring((t - words[q].start) / 0.3, 7, 10)
            cx, cy = self._center(a[q].h)
            blit(frame, a[q].sprite, cx, cy, e, e)
            return
        cx, cy = self._center(a.h)
        S = a.S
        staged = mode in ("pop", "reveal")  # słowa pojawiają się dopiero, gdy padają
        intro = 1.0 if staged else ez.out_expo(ct / 0.18)
        oy = (1 - intro) * S * 0.25
        if mode == "box" and act >= 0:
            self._active_box(frame, a, owner, act, cx, cy + oy, t - words[act].start, intro)
        for layer in ("under", "over"):
            for un, ua, o in zip(a.units, b.units, owner):
                if staged and o > act:
                    continue
                on = o == act
                sp = getattr(ua if on and mode != "reveal" else un, layer)
                if sp is None:
                    continue
                s, al, dy, wt = 1.0, intro, oy, t - words[o].start
                if mode == "pop":
                    s = (0.6 + 0.4 * ez.spring(wt / 0.32, 6.5, 10)) * (1.06 if on else 1.0)
                elif mode == "reveal":
                    al = ez.clamp(wt / 0.16)
                    dy = (1 - ez.out_expo(wt / 0.3)) * S * 0.22
                elif on and mode in ("color", "glow"):
                    s = 1 + 0.07 * math.sin(math.pi * ez.clamp(wt / 0.22))
                blit(frame, sp, cx + un.cx, cy + un.cy + dy, s, s, 0, al)

    def _active_box(self, frame: np.ndarray, a: TextBlock, owner: list[int], act: int, cx: float, cy: float, wt: float, alpha: float) -> None:
        us = [u for u, o in zip(a.units, owner) if o == act]
        if not us:
            return
        S, pad = a.S, a.painter.pad
        # słowo przeniesione do nowej linii: blok tylko pod pierwszą częścią
        us = [u for u in us if u.line == us[0].line]
        x0 = min(u.cx - u.over.shape[1] / 2 for u in us) + pad - S * 0.2
        x1 = max(u.cx + u.over.shape[1] / 2 for u in us) - pad + S * 0.2
        y0, y1 = us[0].top - S * 0.02, us[0].bottom + S * 0.02
        key = ("box", int(x1 - x0), int(y1 - y0))
        sp = self._cache.get(key)
        if sp is None:
            m = rounded(key[1], key[2], S * 0.2)
            rgba = np.zeros((*m.shape, 4), np.uint8)
            rgba[..., :3] = hex_to_rgb(self.hl)
            rgba[..., 3] = m
            sp = self._cache[key] = premultiply(rgba)
        e = 0.86 + 0.14 * ez.out_back(wt / 0.16, 1.6)
        blit(frame, sp, cx + (x0 + x1) / 2, cy + (y0 + y1) / 2, e, e, alpha=alpha)
