"""Czcionki: zestaw dołączony do programu (OFL), czcionki użytkownika i zainstalowane w Windows."""

from __future__ import annotations

import os
import re
import sys
import threading
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from ..config import get_settings

WEIGHT_NUM = {"Regular": 400, "Medium": 500, "SemiBold": 600, "Bold": 700, "ExtraBold": 800, "Black": 900}
FONT_EXT = {".ttf", ".otf", ".ttc"}
# rasteryzacja FreeType na wspólnym obiekcie czcionki nie jest bezpieczna wątkowo
RASTER_LOCK = threading.RLock()


@dataclass(frozen=True)
class FontFamily:
    key: str
    label: str
    category: str
    files: dict[int, str] = field(hash=False, default_factory=dict)  # grubość -> plik
    variable: bool = False
    size_factor: float = 1.0  # wyrównanie optyczne (wąskie kroje potrzebują większego stopnia)


def _f(key: str, label: str, cat: str, files: dict[int, str] | str, var: bool = False, k: float = 1.0) -> FontFamily:
    return FontFamily(key, label, cat, {400: files} if isinstance(files, str) else files, var, k)


BUILTIN: dict[str, FontFamily] = {f.key: f for f in (
    _f("montserrat", "Montserrat", "Nowoczesne", {n: f"Montserrat-{w}.ttf" for w, n in WEIGHT_NUM.items()}),
    _f("poppins", "Poppins", "Nowoczesne", {500: "Poppins-Medium.ttf", 600: "Poppins-SemiBold.ttf", 700: "Poppins-Bold.ttf", 900: "Poppins-Black.ttf"}),
    _f("outfit", "Outfit", "Nowoczesne", "Outfit-VF.ttf", True, 1.04),
    _f("spartan", "League Spartan", "Nowoczesne", "LeagueSpartan-VF.ttf", True, 1.12),
    _f("rubik", "Rubik", "Nowoczesne", "Rubik-VF.ttf", True),
    _f("space", "Space Grotesk", "Nowoczesne", "SpaceGrotesk-VF.ttf", True),
    _f("unbounded", "Unbounded", "Nowoczesne", "Unbounded-VF.ttf", True, 0.82),
    _f("syne", "Syne", "Nowoczesne", "Syne-VF.ttf", True, 0.96),
    _f("anton", "Anton", "Mocne", "Anton-Regular.ttf", k=1.18),
    _f("bebas", "Bebas Neue", "Mocne", "BebasNeue-Regular.ttf", k=1.34),
    _f("oswald", "Oswald", "Mocne", "Oswald-VF.ttf", True, 1.1),
    _f("archivo", "Archivo Black", "Mocne", "ArchivoBlack-Regular.ttf", k=0.96),
    _f("kanit", "Kanit", "Mocne", {700: "Kanit-Bold.ttf", 900: "Kanit-Black.ttf"}, k=1.08),
    _f("kanit_italic", "Kanit Italic", "Mocne", "Kanit-BlackItalic.ttf", k=1.08),
    _f("poppins_italic", "Poppins Italic", "Mocne", "Poppins-BlackItalic.ttf"),
    _f("bangers", "Bangers", "Zabawne", "Bangers-Regular.ttf", k=1.2),
    _f("righteous", "Righteous", "Zabawne", "Righteous-Regular.ttf"),
    _f("playfair", "Playfair Display", "Eleganckie", "PlayfairDisplay-VF.ttf", True),
    _f("playfair_italic", "Playfair Italic", "Eleganckie", "PlayfairDisplay-Italic-VF.ttf", True),
    _f("dmserif", "DM Serif Display", "Eleganckie", "DMSerifDisplay-Regular.ttf", k=1.06),
    _f("dmserif_italic", "DM Serif Italic", "Eleganckie", "DMSerifDisplay-Italic.ttf", k=1.06),
    _f("cormorant", "Cormorant", "Eleganckie", "CormorantGaramond-VF.ttf", True, 1.18),
    _f("cormorant_italic", "Cormorant Italic", "Eleganckie", "CormorantGaramond-Italic-VF.ttf", True, 1.18),
    _f("abril", "Abril Fatface", "Eleganckie", "AbrilFatface-Regular.ttf", k=1.04),
    _f("caveat", "Caveat", "Odręczne", "Caveat-VF.ttf", True, 1.3),
    _f("pacifico", "Pacifico", "Odręczne", "Pacifico-Regular.ttf"),
    _f("lobster", "Lobster", "Odręczne", "Lobster-Regular.ttf", k=1.1),
    _f("jetbrains", "JetBrains Mono", "Techniczne", "JetBrainsMono-VF.ttf", True, 0.92),
)}
DEFAULT = "montserrat"


def custom_dir() -> Path:
    return get_settings().data_dir / "fonts"


def _system_dirs() -> list[Path]:
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        return [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts", *([Path(local) / "Microsoft/Windows/Fonts"] if local else [])]
    if sys.platform == "darwin":
        return [Path("/Library/Fonts"), Path.home() / "Library/Fonts"]
    return [Path("/usr/share/fonts/truetype")]


def supports_polish(f: ImageFont.FreeTypeFont) -> bool:
    """Czy krój ma polskie znaki (brakujący znak rysuje się jak pusta ramka .notdef)."""
    with RASTER_LOCK:
        nd = bytes(f.getmask("\ufffe"))
        return all(bytes(f.getmask(c)) != nd for c in "ąęłńśżŁŚŻ")


@lru_cache(maxsize=1)
def system_fonts() -> list[tuple[str, str]]:
    """Czcionki zainstalowane w systemie, które mają polskie znaki: (klucz, nazwa)."""
    out: dict[str, str] = {}
    for d in _system_dirs():
        if not d.is_dir():
            continue
        for p in sorted(d.iterdir()):
            if p.suffix.lower() not in (".ttf", ".otf"):
                continue
            try:
                f = ImageFont.truetype(str(p), 24)
                fam, sty = f.getname()
                if not supports_polish(f):
                    continue
            except (OSError, ValueError):
                continue
            label = f"{fam} {sty}".replace(" Regular", "").strip()
            out.setdefault(label, f"sys:{p.name}")
    return [(k, lab) for lab, k in sorted(out.items(), key=lambda x: x[0].lower())]


def custom_fonts() -> list[tuple[str, str]]:
    d = custom_dir()
    if not d.is_dir():
        return []
    return [(f"custom:{p.name}", p.stem.replace("_", " ")) for p in sorted(d.iterdir()) if p.suffix.lower() in FONT_EXT]


def install(src: Path, name: str) -> tuple[str, str]:
    """Dodaje czcionkę użytkownika (TTF/OTF). Zwraca (klucz, nazwa)."""
    ext = Path(name).suffix.lower()
    if ext not in (".ttf", ".otf"):
        raise ValueError("Czcionka musi być plikiem TTF lub OTF")
    try:
        f = ImageFont.truetype(str(src), 40)
        fam, sty = f.getname()
        f.getmask("Aa")
    except (OSError, ValueError) as exc:
        raise ValueError("Nie można odczytać pliku czcionki") from exc
    label = f"{fam or Path(name).stem} {sty or ''}".replace(" Regular", "").strip()
    safe = re.sub(r"[^\w\- ]+", "", label, flags=re.UNICODE).strip().replace(" ", "_") or "czcionka"
    dest = custom_dir() / f"{safe}{ext}"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes())
    _load.cache_clear()
    return f"custom:{dest.name}", label


def remove(key: str) -> bool:
    p = _path_of(key) if key.startswith("custom:") else None
    if p is None or not p.exists():
        return False
    _load.cache_clear()
    p.unlink()
    return True


def _path_of(key: str) -> Path | None:
    kind, _, name = key.partition(":")
    if not name or Path(name).name != name:  # bez wychodzenia poza katalog czcionek
        return None
    if kind == "custom":
        return custom_dir() / name
    if kind == "sys":
        return next((d / name for d in _system_dirs() if (d / name).is_file()), None)
    return None


def exists(key: str | None) -> bool:
    if not key or key in BUILTIN:
        return True
    p = _path_of(key)
    return p is not None and p.is_file()


def size_factor(key: str | None) -> float:
    fam = BUILTIN.get(key or DEFAULT)
    return fam.size_factor if fam else 1.0


@lru_cache(maxsize=512)
def _load(key: str, weight: int, size: int) -> ImageFont.FreeTypeFont:
    fam = BUILTIN.get(key)
    if fam is None:
        p = _path_of(key)
        if p is not None and p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                pass
        fam = BUILTIN[DEFAULT]
    base = Path(get_settings().fonts_dir)
    w = min(fam.files, key=lambda k: abs(k - weight))
    path = base / fam.files[w]
    if not path.exists():  # brak pliku (np. własny katalog czcionek) - wracamy do kroju podstawowego
        for p in (base / "Montserrat-Bold.ttf", Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")):
            if p.exists():
                return ImageFont.truetype(str(p), size)
        return ImageFont.load_default(size)  # type: ignore[return-value]
    f = ImageFont.truetype(str(path), size)
    if fam.variable:
        ax = f.get_variation_axes()[0]
        f.set_variation_by_axes([max(ax["minimum"], min(ax["maximum"], weight))])
    return f


def load(key: str | None, weight: int | str, size: int) -> ImageFont.FreeTypeFont:
    w = WEIGHT_NUM.get(weight, 700) if isinstance(weight, str) else int(weight)
    with RASTER_LOCK:
        return _load(key or DEFAULT, w, max(6, int(size)))


def options(system: bool = True) -> list[dict[str, str]]:
    """Lista do wyboru w edytorze: dołączone, własne i systemowe."""
    out = [{"key": f.key, "label": f.label, "category": f.category} for f in BUILTIN.values()]
    out += [{"key": k, "label": lab, "category": "Twoje czcionki"} for k, lab in custom_fonts()]
    if system:
        out += [{"key": k, "label": lab, "category": "Zainstalowane w systemie"} for k, lab in system_fonts()]
    return out
