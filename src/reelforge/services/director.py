"""Reżyser montażu: z ujęć użytkownika i jego wskazówek buduje rolkę jak doświadczony montażysta.

Zasady warsztatowe, które realizuje (a których nie stosuje typowe "AI z szablonu"):
1. Haczyk w pierwszych 0,5 s - otwieramy najmocniejszym ujęciem i od razu w ruchu (bez wstępu).
2. Dramaturgia, nie równe kafelki: cięcia przyspieszają do kulminacji, na kulminacji
   (drop muzyki) długie ujęcie-bohater - kontrast tempa robi wrażenie, nie sama szybkość.
3. Montaż na muzyce: każde cięcie leży na beacie, zmiany sekcji na początku taktu.
4. 80-90% cięć to cięcia twarde. Efektowne przejścia tylko na granicach sekcji i na dropie -
   inaczej przestają cokolwiek znaczyć.
5. Ciągłość ruchu: "whip" w kierunku, w którym jedzie obraz poprzedniego ujęcia (match cut).
6. Cięcie "na akcji": fragment klipu zaczyna się tuż przed szczytem ruchu.
7. Rytm wizualny: przeplatamy plany i jasność, nie powtarzamy ujęcia obok siebie.
8. Zakończenie "na guzik": plansza CTA na akordzie kończącym muzykę.
9. Tekst minimalny, czytelny, poza punktem skupienia kadru. Żadnych wymyślonych faktów.

Muzyka jest komponowana pod gotowy plan montażu (render/music.py), więc pasuje co do klatki.
"""

from __future__ import annotations

import json
import logging
import math
import random
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import numpy as np
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from ..brand import BrandKit, load_brand
from ..config import get_settings
from ..db import Asset
from ..render import beats as beat_analysis
from ..render import music as composer
from ..render.analysis import ClipAnalysis
from ..render.storyboard import Storyboard
from ..storage import abs_media
from . import footage
from . import music as music_svc
from .editstyles import EDIT_STYLES, EditStyle, pick

log = logging.getLogger("reelforge.director")

Goal = Literal["sprzedaz", "zasieg", "marka", "edukacja", "wydarzenie", "opinie"]
Story = Literal["auto", "problem_rozwiazanie", "przed_po", "pokaz", "kulisy", "lista", "nastroj", "zapowiedz"]
Feeling = Literal["energia", "luksus", "cieplo", "humor", "napiecie", "spokoj", "inspiracja", "nostalgia"]
Pace = Literal["spokojne", "rytmiczne", "dynamiczne", "szalone"]

GOALS = {
    "sprzedaz": ("Sprzedać", "Produkt w roli głównej, oferta i wyraźne CTA na końcu"),
    "zasieg": ("Zasięg", "Maksymalnie mocny haczyk i tempo, które trzyma do końca"),
    "marka": ("Wizerunek", "Klimat i estetyka - widz ma zapamiętać markę"),
    "edukacja": ("Edukacja", "Czytelne kroki, więcej czasu na tekst"),
    "wydarzenie": ("Wydarzenie", "Emocje i energia z miejsca - zapowiedź lub relacja"),
    "opinie": ("Zaufanie", "Efekty, kulisy, prawdziwi ludzie"),
}
STORIES = {
    "auto": ("Dobierz sam", "Reżyser wybierze strukturę do celu"),
    "problem_rozwiazanie": ("Problem → rozwiązanie", "Najpierw ból odbiorcy, potem ulga"),
    "przed_po": ("Przed / po", "Transformacja - kulminacja na efekcie"),
    "pokaz": ("Pokaz produktu", "Detale, użycie, efekt"),
    "kulisy": ("Kulisy / proces", "Jak to powstaje - od surowca do efektu"),
    "lista": ("Lista / top", "Kolejne punkty w równym rytmie"),
    "nastroj": ("Film nastroju", "Klimat zamiast słów - montaż do muzyki"),
    "zapowiedz": ("Zapowiedź / teaser", "Niedopowiedzenie, napięcie, data na końcu"),
}
FEELINGS = {
    "energia": ("Energia", "#ff3d6e"),
    "luksus": ("Luksus", "#d4b26a"),
    "cieplo": ("Ciepło", "#ff9a3d"),
    "humor": ("Humor", "#ffd23f"),
    "napiecie": ("Napięcie", "#8b5cf6"),
    "spokoj": ("Spokój", "#3dd6c8"),
    "inspiracja": ("Inspiracja", "#5aa8ff"),
    "nostalgia": ("Nostalgia", "#e07a5f"),
}
PACES = {
    "spokojne": ("Spokojne", "Długie ujęcia, płynne przenikania"),
    "rytmiczne": ("Rytmiczne", "Cięcia co 2-4 beaty, wyraźny puls"),
    "dynamiczne": ("Dynamiczne", "Szybkie cięcia na beat, efektowne przejścia"),
    "szalone": ("Bardzo szybkie", "Cięcia co beat, serie ujęć, maksymalna energia"),
}


class Brief(BaseModel):
    """Wskazówki twórcy - odpowiedzi z kreatora Reżysera."""

    asset_ids: list[str] = Field(min_length=1, max_length=60)
    goal: Goal = "zasieg"
    story: Story = "auto"
    feeling: Feeling = "energia"
    edit_style: str = Field(default="auto", description="Styl montażu: auto albo " + ", ".join(EDIT_STYLES))
    pace: Pace = "rytmiczne"
    length: float = Field(default=15, ge=5, le=90)
    format: Literal["9:16", "4:5", "1:1", "16:9"] = "9:16"
    hook: str = Field(default="", max_length=120)
    message: str = Field(default="", max_length=200)
    cta: str = Field(default="", max_length=60)
    text_amount: Literal["brak", "minimum", "narracja"] = "minimum"
    music: Literal["generate", "library", "none"] = "generate"
    music_style: str | None = None
    music_asset_id: str | None = None
    first_asset_id: str | None = None
    hero_asset_id: str | None = None
    keep_audio: bool = False
    vertical_fit: Literal["cover", "contain_blur"] = "cover"
    look: str | None = None
    cinematic_bars: bool = False
    references: str = Field(default="", max_length=300)
    avoid: str = Field(default="", max_length=300)
    variants: int = Field(default=1, ge=1, le=3)
    use_ai: bool = True
    title: str = Field(default="", max_length=120)

    @field_validator("edit_style")
    @classmethod
    def _edit_style(cls, v: str) -> str:
        v = v or "auto"
        if v != "auto" and v not in EDIT_STYLES:
            raise ValueError(f"Nieznany styl montażu '{v}'. Dostępne: auto, {', '.join(EDIT_STYLES)}")
        return v


# --------------------------------------------------------------------------- styl reżyserski


# długości ujęć w beatach dla tempa (losowane z wagami)
SHOT_BEATS: dict[str, tuple[tuple[float, ...], tuple[float, ...]]] = {
    "spokojne": ((4, 6, 8), (0.45, 0.3, 0.25)),
    "rytmiczne": ((2, 3, 4), (0.45, 0.2, 0.35)),
    "dynamiczne": ((1, 2, 3), (0.4, 0.45, 0.15)),
    "szalone": ((1, 1, 2), (0.5, 0.3, 0.2)),
}
PACE_ORDER = ["spokojne", "rytmiczne", "dynamiczne", "szalone"]
PACE_BPM = {"spokojne": 0.0, "rytmiczne": 0.4, "dynamiczne": 0.75, "szalone": 1.0}
ENERGY_TARGET = {"spokojne": 0.25, "rytmiczne": 0.5, "dynamiczne": 0.75, "szalone": 0.9}

VARIANTS = [
    ("A", "Zgodnie z briefem", {}),
    ("B", "Odważniej", {"pace_shift": 1, "accent_boost": 0.12, "style_index": 1}),
    ("C", "Filmowo", {"pace_shift": -1, "cinematic": True, "style_index": 2}),
]


# --------------------------------------------------------------------------- plan


@dataclass
class Slot:
    role: str  # hook | build | hero | flow | break | cta
    start: float  # czas cięcia otwierającego (s)
    end: float
    energy: float
    transition: str = "cut"
    fit: str = ""  # puste = wg orientacji ujęcia i briefu
    asset_id: str | None = None
    clip_start: float = 0.0
    motion: str = "none"
    effects: list[str] = field(default_factory=list)
    ramp: str = "none"
    texts: list[dict[str, Any]] = field(default_factory=list)
    direction: str = "static"
    score: float = 0.0
    focus: tuple[float, float] | None = None

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass
class EditPlan:
    variant: str
    variant_label: str
    style: EditStyle
    bpm: float
    beat: float
    duration: float
    slots: list[Slot]
    music_plan: composer.MusicPlan | None
    music_style: str | None
    look: str
    grain: float
    letterbox: bool
    drop_time: float
    cta_time: float
    music_asset_id: str | None = None
    music_start: float = 0.0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        trans = [s.transition for s in self.slots[1:]]
        return {
            "wariant": f"{self.variant} · {self.variant_label}",
            "styl": self.style.label,
            "dlugosc_s": round(self.duration, 1),
            "tempo_bpm": round(self.bpm),
            "ujecia": len(self.slots),
            "ciecia_twarde": sum(1 for t in trans if t == "cut"),
            "przejscia": sorted({t for t in trans if t != "cut"}),
            "kulminacja_s": round(self.drop_time, 2),
            "muzyka": composer.STYLES[self.music_style].label if self.music_style else ("z biblioteki" if self.music_asset_id else "brak"),
            "look": self.look,
            "decyzje": self.notes,
            "os_czasu": [{"rola": sl.role, "s": round(sl.length, 2), "przejscie": sl.transition, "efekty": sl.effects}
                         for sl in self.slots],
        }


def _choice(r: random.Random, opts: tuple[str, ...] | list[str]) -> str:
    return opts[r.randrange(len(opts))] if opts else "cut"


def _shot_lengths(r: random.Random, pace: str, beat: float, total_beats: int, accelerate: bool) -> list[int]:
    vals, w = SHOT_BEATS[pace]
    min_beats = max(1, math.ceil(0.42 / beat))  # ujęcie krótsze niż ~0,4 s jest nieczytelne
    out, acc = [], 0
    while acc < total_beats:
        v = int(r.choices(vals, weights=w)[0])
        if beat > 0.58:  # wolny utwór: ujęcie dłuższe niż ~3 s usypia niezależnie od tempa muzyki
            v = min(v, 4) if v != 6 else 3
        v = max(v, min_beats)
        if accelerate and out:  # przyspieszanie: każde kolejne nie dłuższe od poprzedniego
            v = min(v, out[-1])
        v = min(v, total_beats - acc)
        out.append(v)
        acc += v
    return out


def plan_timeline(brief: Brief, variant: int, seed: int, bpm: float, grid_offset: float = 0.0) -> tuple[list[Slot], float, float, float]:
    """Szkielet montażu na siatce beatów: (sloty, czas dropu, czas CTA, długość)."""
    r = random.Random(seed)
    _, _, mods = VARIANTS[variant]
    pace = PACE_ORDER[max(0, min(3, PACE_ORDER.index(brief.pace) + mods.get("pace_shift", 0)))]
    beat = 60.0 / bpm
    bar = 4 * beat
    # długość filmu: pełne takty + wybrzmienie CTA
    cta_bars = 1 if bar >= 1.6 else 2
    body_bars = max(2, int(round((brief.length - cta_bars * bar) / bar)))
    # drop na początku taktu ~30-40% filmu (krótkie filmy: wcześniej)
    drop_bar = max(1, int(round(body_bars * (0.28 if brief.length <= 12 else 0.36))))
    if brief.story in ("zapowiedz", "przed_po"):
        drop_bar = max(1, int(round(body_bars * 0.5)))
    # bohater trzymany ~2 s lub dłużej - kontrast z szybkim budowaniem
    hero_beats = 8 if 4 * beat < 1.8 or (pace == "spokojne" and 8 * beat <= 4.4) else 4
    hero_beats = min(hero_beats, (body_bars - drop_bar) * 4)
    slots: list[Slot] = []
    t_beat = 0
    # 1) haczyk
    hook_beats = max(math.ceil(1.3 / beat), 2 if pace in ("dynamiczne", "szalone") else 3)
    hook_beats = min(hook_beats, drop_bar * 4 - 1) if drop_bar * 4 > 2 else hook_beats
    slots.append(Slot("hook", 0.0, hook_beats * beat, ENERGY_TARGET[pace]))
    t_beat = hook_beats
    # 2) budowanie z przyspieszeniem do dropu
    build_total = drop_bar * 4 - t_beat
    if build_total > 0:
        for b in _shot_lengths(r, pace, beat, build_total, accelerate=True):
            slots.append(Slot("build", t_beat * beat, (t_beat + b) * beat, ENERGY_TARGET[pace]))
            t_beat += b
    # 3) bohater na dropie
    drop_time = drop_bar * bar
    slots.append(Slot("hero", drop_time, drop_time + hero_beats * beat, 0.9))
    t_beat = drop_bar * 4 + hero_beats
    # 4) główny przebieg (z ewentualnym oddechem w długich filmach)
    end_beat = body_bars * 4
    brk = None
    if body_bars - drop_bar >= 10:
        brk = (drop_bar + (body_bars - drop_bar) // 2) * 4
    while t_beat < end_beat:
        if brk is not None and brk <= t_beat < brk + 8:
            b = min(8, end_beat - t_beat, brk + 8 - t_beat)
            slots.append(Slot("break", t_beat * beat, (t_beat + b) * beat, 0.25))
            t_beat += b
            continue
        limit = end_beat - t_beat if brk is None or t_beat >= brk else brk - t_beat
        for b in _shot_lengths(r, pace, beat, min(limit, 8), accelerate=False):
            slots.append(Slot("flow", t_beat * beat, (t_beat + b) * beat, ENERGY_TARGET[pace]))
            t_beat += b
    # 5) CTA
    cta_time = end_beat * beat
    cta_len = max(cta_bars * bar, 1.8)
    slots.append(Slot("cta", cta_time, cta_time + cta_len, 0.3))
    total = cta_time + cta_len
    return slots, drop_time, cta_time, total


# --------------------------------------------------------------------------- dobór ujęć


@dataclass
class Footage:
    asset: Asset
    an: ClipAnalysis
    uses: list[tuple[float, float]] = field(default_factory=list)
    last_slot: int = -99

    @property
    def is_video(self) -> bool:
        return self.an.kind == "video"


def _assign(slots: list[Slot], pool: list[Footage], brief: Brief, r: random.Random, d: EditStyle) -> None:
    by_id = {f.asset.id: f for f in pool}
    prev: Footage | None = None
    motions_img = list(d.motions)
    mi = r.randrange(len(motions_img))
    for i, sl in enumerate(slots):
        forced = None
        if sl.role == "hook" and brief.first_asset_id in by_id:
            forced = by_id[brief.first_asset_id]
        if sl.role == "hero" and brief.hero_asset_id in by_id:
            forced = by_id[brief.hero_asset_id]
        best, best_v, best_start = None, -9.0, 0.0
        need = sl.length + 0.2 + (sl.length * 0.12 if sl.role == "hero" else 0)
        for f in [forced] if forced else pool:
            an = f.an
            if f.is_video:
                if an.duration < min(need, 0.6):
                    continue
                ln = min(need, an.duration - 0.05)
                start, q = an.best_window(ln, sl.energy, avoid=f.uses)
                if q <= 0 and f.uses:
                    start, q = an.best_window(ln, sl.energy)
                    q -= 0.25
            else:
                start, q = 0.0, an.quality * 0.8 + 0.2
            v = q
            v += {"hook": 0.35 * an.energy + 0.15 * float(np.mean(an.colorfulness or [0.3])),
                  "hero": 0.3 * an.quality + 0.2 * an.energy,
                  "cta": (0.2 if not f.is_video or an.energy < 0.35 else 0.0) + 0.25 * an.quality
                  + 0.15 * (float(np.mean(an.brightness)) if an.brightness else 0.4),
                  "break": 0.2 * (1 - an.energy)}.get(sl.role, 0.15 * (1 - abs(an.energy - sl.energy)))
            if an.orientation == "pionowe" and brief.format == "9:16":
                v += 0.08
            gap = i - f.last_slot
            if gap <= 1:
                v -= 0.9
            elif gap <= 4:
                v -= 0.6 / gap
            # każde kolejne użycie tego samego materiału kosztuje więcej (widz zauważa powtórki)
            v -= 0.22 * len(f.uses) + 0.08 * len(f.uses) ** 2
            if f.is_video and f.uses:
                near = min(abs(start - a) for a, _b in f.uses)
                if near < 1.5:  # prawie ten sam fragment
                    v -= 0.35 * (1.5 - near) / 1.5
            if prev is not None and prev.an.brightness and an.brightness:  # rytm wizualny: kontrast jasności
                d = abs(float(np.mean(prev.an.brightness)) - float(np.mean(an.brightness)))
                v += 0.08 * min(1.0, d * 4)
            v += r.uniform(0, 0.04)
            if v > best_v:
                best, best_v, best_start = f, v, start
        if best is None:
            best = pool[i % len(pool)]
            best_start = 0.0
        sl.asset_id = best.asset.id
        sl.score = round(best_v, 3)
        if best.is_video:
            sl.clip_start = best_start
            ln = sl.length * (1.12 if sl.ramp != "none" else 1)
            best.uses.append((best_start, best_start + ln))
            sl.direction = best.an.direction_at(best_start, best_start + sl.length)
            sl.motion = "none"
        else:
            # ruch kamery: kontynuacja kierunku poprzedniego ujęcia albo przeplot
            if prev is not None and prev.is_video and slots[i - 1].direction in ("left", "right"):
                sl.motion = "pan_left" if slots[i - 1].direction == "left" else "pan_right"
            else:
                sl.motion = motions_img[mi % len(motions_img)]
                mi += 1
            sl.focus = best.an.focus
            sl.direction = {"pan_left": "left", "pan_right": "right", "pan_up": "up", "pan_down": "down"}.get(sl.motion, "static")
            best.uses.append((0.0, 0.0))
        best.last_slot = i
        prev = best


# --------------------------------------------------------------------------- przejścia, efekty, teksty


DIRECTED = {  # rodzina przejść kierunkowych -> wariant zgodny z ruchem w kadrze (ciągłość ruchu)
    "whip": {"left": "whip_left", "right": "whip_right", "up": "whip_up", "down": "whip_down"},
    "parallax_left": {"left": "parallax_left", "right": "parallax_right"},
    "parallax_right": {"left": "parallax_left", "right": "parallax_right"},
    "elastic_left": {"left": "elastic_left", "up": "elastic_up"},
    "cube_left": {"left": "cube_left", "right": "cube_right", "up": "cube_up"},
    "smoothleft": {"left": "smoothleft", "right": "smoothright", "up": "smoothup", "down": "smoothdown"},
}
QUICK = ("cut", "whip", "glitch", "flash", "shake_cut", "zoom_in_blur", "diagonal", "rgb_slices", "strobe")


def _oriented(tr: str, direction: str, r: random.Random) -> str:
    table = DIRECTED.get(tr)
    if not table:
        return tr
    return table.get(direction) or r.choice(list(table.values())[:2])


def _fresh(r: random.Random, opts: tuple[str, ...], used: list[str]) -> str:
    """Losuje z puli, omijając przejścia użyte przed chwilą - film nie powtarza w kółko jednej sztuczki."""
    recent = used[-2:]
    return _choice(r, [x for x in opts if x not in recent] or list(opts))


def _decorate(slots: list[Slot], d: EditStyle, brief: Brief, variant: int, r: random.Random, bar: float) -> list[str]:
    notes: list[str] = []
    mods = VARIANTS[variant][2]
    accent_rate = d.accent_rate + (mods.get("accent_boost", 0.0) if not d.calm else 0.0)
    if mods.get("cinematic") or brief.pace == "spokojne":
        accent_rate *= 0.5
    used: list[str] = []
    for i in range(1, len(slots)):
        sl, prev = slots[i], slots[i - 1]
        on_bar = abs(sl.start / bar - round(sl.start / bar)) < 1e-3
        tr = "cut"
        if sl.role == "hero":
            tr = _fresh(r, d.impact, used)
        elif sl.role == "cta":
            tr = _fresh(r, d.final, used)
        elif sl.role == "break" or prev.role == "break":
            tr = _fresh(r, d.section, used)
        elif on_bar and r.random() < d.section_rate:
            tr = _fresh(r, d.section, used)
        elif r.random() < accent_rate:
            tr = _fresh(r, d.accent, used)
        if sl.role not in ("hero", "cta"):
            # efekt powtarzany cięcie po cięciu tanieje - dwa efektowne przejścia z rzędu tylko na dropie i CTA
            if prev.transition != "cut" and i > 1:
                tr = "cut"
            # długie, płynne przejście nie zmieści się w krótkim ujęciu
            if min(sl.length, prev.length) < 0.75 and tr not in QUICK:
                tr = "cut"
        if tr != "cut":
            used.append(tr)
        sl.transition = _oriented(tr, prev.direction, r)
    # tuż przed dropem cięcie twarde: po takcie ciszy uderzenie ma należeć wyłącznie do bohatera
    for i in range(1, len(slots) - 1):
        if slots[i + 1].role == "hero" and slots[i].role != "hook" and not slots[i].transition.startswith("whip"):
            slots[i].transition = "cut"

    slots[0].effects = list(d.hook_fx)
    slots[-1].effects = list(d.cta_fx)
    hero = next((s for s in slots if s.role == "hero"), None)
    if hero:
        hero.effects = [*d.drop_fx, *d.hero_fx]
        if d.ramp != "none" and brief.pace != "szalone":
            hero.ramp = d.ramp
        notes.append(f"Kulminacja w {hero.start:.1f} s: wejście bitu, przejście „{_tr_label(hero.transition)}”, długie ujęcie-bohater")
    # środek filmu: wejścia po cięciu, puls w rytm, urozmaicone kadry - rzadko i nigdy dwa razy z rzędu
    last_fit = last_beat = -9
    ramps = 0
    for i, sl in enumerate(slots):
        if sl.role not in ("build", "flow", "break"):
            continue
        if d.in_fx and sl.transition == "cut" and sl.length >= 0.5 and r.random() < d.in_rate:
            sl.effects.append(_choice(r, d.in_fx))
        if d.beat_fx and sl.role == "flow" and sl.length >= 0.9 and i - last_beat > 2 and r.random() < d.beat_rate:
            sl.effects.append(_choice(r, d.beat_fx))
            last_beat = i
        if d.fits and sl.length >= 0.7 and i - last_fit > 3 and r.random() < d.fit_rate * 1.6:
            sl.fit = _choice(r, d.fits)
            last_fit = i
        if d.flow_ramp != "none" and sl.role == "flow" and sl.length >= 1.2 and ramps < 2 and r.random() < 0.4:
            sl.ramp = d.flow_ramp
            ramps += 1
    cuts = sum(1 for s in slots[1:] if s.transition == "cut")
    notes.append(f"{cuts} z {len(slots) - 1} cięć to cięcia twarde na beat - efekty tylko tam, gdzie coś znaczą")
    notes.append(f"Styl montażu „{d.label}”: {d.hint[0].lower() + d.hint[1:]}")
    return notes


def _tr_label(key: str) -> str:
    from ..render import transitions

    t = transitions.REGISTRY.get(key)
    return t.label if t else {"cut": "cięcie", "punch": "uderzenie"}.get(key, key)


def _text_position(focus: tuple[float, float] | None, prefer: str = "center") -> str:
    """Tekst tam, gdzie nie zasłania punktu skupienia kadru."""
    if focus is None:
        return prefer
    fy = focus[1]
    if prefer == "center":
        return "upper" if fy > 0.55 else ("lower" if fy < 0.42 else "upper")
    return prefer


_SMALL_WORDS = {"jest", "przez", "przy", "twój", "twoja", "twoje", "nasz", "nasza", "nasze", "który", "która", "które", "kiedy", "tylko", "jeszcze", "żeby"}


def emphasize(text: str) -> str:
    """Wyróżnia *jedno* najważniejsze słowo (liczbę albo najmocniejsze znaczące). Tekst z własnymi gwiazdkami zostaje bez zmian."""
    if "*" in text or "|" in text:
        return text
    words = text.split(" ")
    if len(words) < 2:
        return text

    def core(w: str) -> str:
        return re.sub(r"\W", "", w)

    best = next((i for i, w in enumerate(words) if re.search(r"\d", w)), None)
    if best is None:
        real = [i for i, w in enumerate(words) if len(core(w)) >= 4 and core(w).lower() not in _SMALL_WORDS]
        if not real:
            return text
        best = max(real, key=lambda i: len(core(words[i])) + i * 2.2)
    m = re.match(r"^(\W*)(.*?)([^\w%]*)$", words[best], re.S)
    if not m or not m.group(2):
        return text
    words[best] = f"{m.group(1)}*{m.group(2)}*{m.group(3)}"
    return " ".join(words)


def _place_texts(slots: list[Slot], brief: Brief, copy: dict[str, Any], d: EditStyle | None = None,
                 brand: BrandKit | None = None) -> None:
    d = d or pick(brief.edit_style, brief.feeling)
    font = brand.font if brand else ""
    own_font = {"font": font} if font else {}
    hook_text = (copy.get("hook") or brief.hook).strip()
    message = (copy.get("message") or brief.message).strip()
    cta = (copy.get("cta") or brief.cta).strip()
    lines = [x for x in copy.get("lines", []) if x.strip()]
    if brief.text_amount == "brak":
        hook_text, message, lines = "", "", []
    if hook_text:
        slots[0].texts.append({"text": emphasize(hook_text), "style": "hook", "preset": d.hook_text, "start": 0.0,
                               "position": _text_position(slots[0].focus), **own_font})
    hero = next((s for s in slots if s.role == "hero"), None)
    if message and hero and hero.length >= 1.0:
        hero.texts.append({"text": emphasize(message), "style": "title", "preset": d.title_text, "start": round(min(0.35, hero.length / 3), 2),
                           "position": _text_position(hero.focus, "lower"), **own_font})
    if brief.text_amount == "narracja" and lines:
        flow = [s for s in slots if s.role in ("flow", "build") and s.length >= 1.1]
        step = max(1, len(flow) // max(1, len(lines)))
        for line, sl in zip(lines, flow[::step]):
            sl.texts.append({"text": emphasize(line), "style": "caption", "preset": d.line_text, "start": 0.1,
                             "position": _text_position(sl.focus, "lower"), **own_font})
    # plansza końcowa: nazwa marki, wezwanie do działania, adres profilu
    named = brand is not None and brand.name.strip() not in ("", BrandKit().name) and brief.text_amount != "brak"
    if cta:
        slots[-1].texts.append({"text": cta, "style": "cta", "animation": "blur_in" if d.calm else "elastic", "start": 0.3 if named else 0.2,
                                "size": 1.3, "x": 0.5, "y": 0.57 if named else 0.5, "font": font or d.cta_font, "loop": d.cta_loop})
    if named and brand is not None:
        slots[-1].texts.append({"text": brand.name.strip(), "style": "title", "preset": d.title_text, "start": 0.1, "x": 0.5, "y": 0.42, **own_font})
        if cta and brand.handle.strip():
            slots[-1].texts.append({"text": brand.handle.strip(), "style": "caption", "font": font or d.cta_font, "animation": "fade", "start": 0.6,
                                    "x": 0.5, "y": 0.66})


# --------------------------------------------------------------------------- teksty od AI


COPY_SYSTEM = """Jesteś copywriterem krótkich form wideo (Reels/TikTok) o wyczuciu najlepszych marek, nie generatorem sloganów.
Piszesz napisy na ekran do gotowego montażu. Zasady:
- Haczyk: max 7 słów, konkret albo napięcie (liczba, ból, zaskoczenie, obietnica efektu). Działa bez dźwięku.
- Pisz jak człowiek z branży mówi do klienta: prosto, konkretnie, z charakterem marki.
- ZAKAZ klisz typowych dla AI: "odkryj", "przenieś na wyższy poziom", "w świecie, gdzie", "magia", "rewolucja",
  "niezapomniane wrażenia", "twoja podróż", "nie czekaj", "wyjątkowy" bez konkretu, wykrzykniki co zdanie, emoji w tekstach na ekranie.
- Nie wymyślaj faktów: cen, liczb, opinii, nagród, terminów, których nie ma w briefie.
- Tekst musi być czytelny w 1,5 s: krótkie linie, bez przecinków-łańcuszków.
- CTA: jedno konkretne działanie (2-4 słowa).
Odpowiadasz wyłącznie JSON-em zgodnym ze schematem."""

COPY_SCHEMA = {
    "type": "object",
    "properties": {
        "hooks": {"type": "array", "items": {"type": "string"}, "description": "3 warianty haczyka"},
        "hook": {"type": "string"},
        "message": {"type": "string", "description": "Główny komunikat na kulminacji (max 6 słów) lub pusty"},
        "lines": {"type": "array", "items": {"type": "string"}, "description": "Krótkie linie narracji (max 5 słów każda)"},
        "cta": {"type": "string"},
        "caption": {"type": "string", "description": "Opis posta: pierwsza linia haczyk, potem wartość i CTA, 2-5 hashtagów"},
        "title": {"type": "string", "description": "Roboczy tytuł treści (do 6 słów)"},
    },
    "required": ["hooks", "hook", "message", "lines", "cta", "caption", "title"],
    "additionalProperties": False,
}


def ai_copy(brief: Brief, brand: BrandKit, footage_desc: list[str], n_lines: int) -> dict[str, Any]:
    """Teksty na ekran i opis od modelu AI (Claude). Bez klucza lub przy błędzie - pusty słownik."""
    st = get_settings()
    if not brief.use_ai:
        return {}
    if not st.api_enabled:  # tryb offline: wbudowany copywriter
        from . import copywriter

        return copywriter.write(brief, brand, footage_desc, n_lines, seed=_copy_seed(brief))
    try:
        from ..agent.runner import make_client

        client = make_client()
        prompt = {
            "marka": {k: v for k, v in brand.model_dump().items() if k in ("name", "industry", "offer", "audience", "tone", "language", "cta_default", "banned_words")},
            "cel": GOALS[brief.goal][0], "struktura": STORIES[brief.story][0], "emocja": FEELINGS[brief.feeling][0],
            "tempo": PACES[brief.pace][0], "dlugosc_s": brief.length,
            "haczyk_od_tworcy": brief.hook, "komunikat_od_tworcy": brief.message, "cta_od_tworcy": brief.cta,
            "inspiracje": brief.references, "unikaj": brief.avoid,
            "ilosc_tekstu": brief.text_amount, "liczba_linii_narracji": n_lines if brief.text_amount == "narracja" else 0,
            "ujecia": footage_desc[:20],
        }
        msg = client.messages.create(
            model=st.ai_model,
            max_tokens=4000,
            system=COPY_SYSTEM,
            messages=[{"role": "user", "content": "Brief montażu (JSON):\n" + json.dumps(prompt, ensure_ascii=False)
                       + "\n\nJeśli twórca podał własny haczyk/komunikat/CTA - dopracuj je, zachowując sens. "
                         "Język tekstów = język marki."}],
            output_config={"format": {"type": "json_schema", "schema": COPY_SCHEMA}},
        )
        text = next((b.text for b in msg.content if getattr(b, "type", "") == "text"), "")
        data = json.loads(text)
        banned = [w.lower() for w in brand.banned_words]
        for k in ("hook", "message", "cta"):
            if any(w and w in str(data.get(k, "")).lower() for w in banned):
                data[k] = ""
        return data
    except Exception as exc:  # noqa: BLE001 - bez AI reżyser pisze teksty wbudowanym copywriterem
        log.info("Teksty AI niedostępne (%s) - używam copywritera offline", exc)
        from . import copywriter

        return copywriter.write(brief, brand, footage_desc, n_lines, seed=_copy_seed(brief))


def _copy_seed(brief: Brief) -> int:
    """Stałe ziarno dla tego samego zestawu ujęć i odpowiedzi - ten sam brief daje te same teksty."""
    import zlib

    key = "|".join(brief.asset_ids) + f"|{brief.goal}|{brief.story}|{brief.feeling}|{brief.title}"
    return zlib.crc32(key.encode("utf-8")) % 100_000


def suggest_hooks(s: Session, brief: Brief) -> list[str]:
    brand = load_brand(s)
    if not get_settings().api_enabled:
        from . import copywriter
        import random as _r

        return copywriter.hooks(brand, brief.goal, brief.story, brief.feeling, n=5, seed=_r.randrange(1, 100_000))
    data = ai_copy(brief.model_copy(update={"use_ai": True}), brand, [], 0)
    return [h for h in data.get("hooks", []) if h][:5]


# --------------------------------------------------------------------------- pytania reżysera


def questions(s: Session, asset_ids: list[str], progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Analiza materiału + pytania, które naprowadzają montaż (zależne od tego, co jest w ujęciach)."""
    an = footage.analyze_many(s, asset_ids, progress)
    assets = {a.id: a for a in s.query(Asset).filter(Asset.id.in_(list(an))).all()}
    clips = []
    for aid, a in an.items():
        clips.append({"id": aid, "name": assets[aid].filename, "kind": a.kind, "label": a.label(), "energy": a.energy,
                      "quality": a.quality, "duration": round(a.duration, 1), "palette": a.palette, "direction": a.main_direction,
                      "speech": a.speech, "orientation": a.orientation})
    clips.sort(key=lambda c: -(c["energy"] * 0.6 + c["quality"] * 0.4))
    qs: list[dict[str, Any]] = []
    total_video = sum(a.duration for a in an.values() if a.kind == "video")
    n_img = sum(1 for a in an.values() if a.kind == "image")
    if clips:
        qs.append({"id": "first_asset_id", "kind": "asset",
                   "question": "Od którego ujęcia zaczynamy?",
                   "why": "Pierwsze pół sekundy decyduje, czy widz zostanie. Wybrałem najbardziej przyciągające - zmień, jeśli masz lepszy pomysł.",
                   "options": [c["id"] for c in clips[:6]], "default": clips[0]["id"]})
        hero_default = max(clips, key=lambda c: c["quality"] * 0.6 + c["energy"] * 0.4)["id"]
        qs.append({"id": "hero_asset_id", "kind": "asset",
                   "question": "Który moment ma być kulminacją?",
                   "why": "Na tym ujęciu wejdzie pełny bit - to „wow” całej rolki. Zwykle: produkt w akcji, efekt, reakcja.",
                   "options": [c["id"] for c in clips[:8]], "default": hero_default})
    horizontal = [c for c in clips if c["orientation"] == "poziome"]
    if horizontal:
        qs.append({"id": "vertical_fit", "kind": "choice",
                   "question": f"{len(horizontal)} z {len(clips)} ujęć jest poziomych. Jak pokazać je w pionie?",
                   "why": "Kadrowanie wypełnia ekran (najlepsze dla zasięgu), rozmyte tło pokazuje całość kadru.",
                   "options": [["cover", "Kadruj do pionu", "pełny ekran, środek akcji"], ["contain_blur", "Całe ujęcie", "na rozmytym tle"]],
                   "default": "cover"})
    speech = [c for c in clips if c["speech"] > 0.55 and c["kind"] == "video"]
    if speech:
        qs.append({"id": "keep_audio", "kind": "choice",
                   "question": "W części ujęć słychać głos lub dźwięk otoczenia. Zostawić go pod muzyką?",
                   "why": "Prawdziwy dźwięk (śmiech, silnik, fale) dodaje autentyczności. Mowę lepiej zmontować w „Rolce z nagrania”.",
                   "options": [[False, "Tylko muzyka", "czysty montaż muzyczny"], [True, "Zostaw dźwięk", "ściszony pod muzyką"]],
                   "default": False})
    dark = [c for c in clips if "ciemne" in c["label"]]
    if dark:
        qs.append({"id": "look", "kind": "choice",
                   "question": "Kilka ujęć jest ciemnych. Jaki klimat obrazu?",
                   "why": "Możemy je rozjaśnić albo pójść w nastrój i z ciemności zrobić atut.",
                   "options": [["bright", "Rozjaśnij", "czysto i świeżo"], ["moody", "Nastrojowo", "głębokie cienie"], ["auto", "Dobierz do emocji", ""]],
                   "default": "auto"})
    if n_img and n_img == len(clips):
        qs.append({"id": "pace_hint", "kind": "info",
                   "question": "Same zdjęcia - ożywię je ruchem kamery prowadzonym do punktu skupienia kadru.",
                   "why": "Przy zdjęciach lepiej działa tempo rytmiczne lub dynamiczne niż bardzo szybkie.", "options": [], "default": None})
    max_len = round(min(90, max(6, total_video * 0.8 + n_img * 2.4)))
    return {"clips": clips, "questions": qs, "suggested_max_length": max_len, "palette": _merge_palettes([a.palette for a in an.values()])}


def _merge_palettes(pals: list[list[str]]) -> list[str]:
    out: list[str] = []
    for p in pals:
        for c in p[:2]:
            if c not in out:
                out.append(c)
    return out[:6]


# --------------------------------------------------------------------------- budowa scenariusza


def _music_for_library(s: Session, asset_id: str, length: float) -> tuple[float, float, float | None]:
    """(bpm, start w utworze, sugerowany czas dropu) dla muzyki z biblioteki."""
    a = s.get(Asset, asset_id)
    if a is None:
        raise ValueError("Wybrany utwór nie istnieje w bibliotece")
    path = abs_media(a.path)
    info = beat_analysis.analyze(path, duration=min(180, (a.duration or 120)))
    bpm = info.bpm if info.strength > 0.08 else 110.0
    start = info.beats[0] if info.beats else 0.0
    # szukamy największego wzrostu głośności (wejście refrenu / drop) w rozsądnym miejscu
    drop = None
    try:
        raw = beat_analysis.ffmpeg.read_pcm(path, rate=4000, start=start, duration=length + 4)
        x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
        bar = 240 / bpm
        n = int(len(x) / (bar * 4000))
        if n >= 4:
            rms = [float(np.sqrt((x[int(k * bar * 4000): int((k + 1) * bar * 4000)] ** 2).mean())) for k in range(n)]
            rises = [(rms[k] - rms[k - 1], k) for k in range(1, n) if 0.2 * length <= k * bar <= 0.6 * length]
            if rises:
                d, k = max(rises)
                if d > 0.15 * max(rms):
                    drop = k * bar
    except Exception:  # noqa: BLE001
        drop = None
    return bpm, start, drop


def build_plan(s: Session, brief: Brief, variant: int = 0, seed: int = 1,
               analyses: dict[str, ClipAnalysis] | None = None) -> EditPlan:
    r = random.Random(seed * 7919 + variant)
    d = pick(brief.edit_style, brief.feeling, variant)
    mods = VARIANTS[variant][2]
    an = analyses or footage.analyze_many(s, brief.asset_ids)
    assets = {a.id: a for a in s.query(Asset).filter(Asset.id.in_(list(an))).all()}
    pool = [Footage(assets[aid], a) for aid, a in an.items() if aid in assets]
    if not pool:
        raise ValueError("Brak ujęć do montażu (dodaj zdjęcia lub klipy wideo)")

    music_style = None
    music_asset = None
    music_start = 0.0
    lib_drop = None
    if brief.music == "generate":
        styles = list(d.music)
        if brief.music_style in composer.STYLES:
            styles = [brief.music_style] + [x for x in styles if x != brief.music_style]
        # przy jednym stylu montażu warianty różnią się muzyką; w trybie auto każdy wariant ma już inny styl i jego muzykę
        own = brief.edit_style in EDIT_STYLES or bool(brief.music_style)
        music_style = styles[min(len(styles) - 1, mods.get("style_index", 0))] if own else styles[0]
        if variant and brief.music_style in composer.STYLES and variant == 1:
            music_style = brief.music_style  # wariant B zachowuje wybrany styl, zmienia montaż
        lo, hi = composer.STYLES[music_style].bpm
        pace_eff = PACE_ORDER[max(0, min(3, PACE_ORDER.index(brief.pace) + mods.get("pace_shift", 0)))]
        bpm = round(lo + (hi - lo) * PACE_BPM[pace_eff])
    elif brief.music == "library" and brief.music_asset_id:
        bpm, music_start, lib_drop = _music_for_library(s, brief.music_asset_id, brief.length)
        music_asset = brief.music_asset_id
    else:
        bpm = 112.0
    # zbyt wolne tempo dla bardzo szybkiego montażu - liczymy w półnutach (2x)
    if bpm < 95 and brief.pace in ("dynamiczne", "szalone") and music_style is None and music_asset is None:
        bpm *= 2

    slots, drop_time, cta_time, total = plan_timeline(brief, variant, seed + variant, bpm)
    if lib_drop is not None:
        # utwór z biblioteki: przesuwamy start utworu tak, by jego refren/drop wszedł dokładnie na ujęciu-bohaterze
        # (oba punkty leżą na siatce taktów, więc cięcia nadal trafiają w beat)
        shifted = music_start + lib_drop - drop_time
        if shifted >= 0:
            music_start = shifted
    _assign(slots, pool, brief, r, d)
    notes = _decorate(slots, d, brief, variant, r, 240 / bpm)
    look = brief.look if brief.look and brief.look != "auto" else d.look
    grain = d.grain + (0.15 if mods.get("cinematic") else 0)
    letterbox = brief.cinematic_bars or (d.letterbox and brief.format in ("9:16", "16:9"))

    music_plan = None
    if music_style:
        music_plan = _music_plan(music_style, bpm, slots, drop_time, cta_time, total, seed + variant, brief)
    hook = slots[0]
    notes.insert(0, f"Otwarcie: najmocniejsze ujęcie od pierwszej klatki ({hook.length:.1f} s), bez wstępu")
    if music_style:
        notes.append(f"Muzyka skomponowana pod ten montaż: {composer.STYLES[music_style].label}, {bpm:.0f} BPM, drop w {drop_time:.1f} s, akord końcowy na CTA")
    return EditPlan(
        variant=VARIANTS[variant][0], variant_label=VARIANTS[variant][1], style=d, bpm=bpm, beat=60 / bpm, duration=total,
        slots=slots, music_plan=music_plan, music_style=music_style, look=look, grain=round(min(1.0, grain), 2),
        letterbox=letterbox, drop_time=drop_time, cta_time=cta_time, music_asset_id=music_asset,
        music_start=music_start, notes=notes,
    )


def _music_plan(style: str, bpm: float, slots: list[Slot], drop_time: float, cta_time: float, total: float,
                seed: int, brief: Brief) -> composer.MusicPlan:
    bar = 240 / bpm
    drop_bar = int(round(drop_time / bar))
    cta_bar = int(round(cta_time / bar))
    sections: list[composer.Section] = []
    calm = brief.pace == "spokojne" or brief.feeling in ("spokoj",)
    peak = 2 if calm else 3
    if drop_bar >= 2:
        sections.append(composer.Section(0, drop_bar - 1, 1, "intro"))
    if drop_bar >= 1:
        sections.append(composer.Section(drop_bar - 1, 1, 1, "build"))
    # główna część z ewentualnym oddechem (break) dopasowanym do slotów typu "break"
    brk = [sl for sl in slots if sl.role == "break"]
    cur = drop_bar
    if brk:
        b0 = int(round(brk[0].start / bar))
        b1 = int(round(brk[-1].end / bar))
        sections.append(composer.Section(cur, max(1, b0 - cur), peak, "drop"))
        sections.append(composer.Section(b0, max(1, b1 - b0 - 1), 1, "break"))
        sections.append(composer.Section(b1 - 1, 1, 1, "build"))
        cur = b1
        sections.append(composer.Section(cur, max(1, cta_bar - cur), peak, "drop"))
    else:
        sections.append(composer.Section(cur, max(1, cta_bar - cur), peak, "drop"))
    tail_bars = max(1, int(math.ceil((total - cta_time) / bar)))
    sections.append(composer.Section(cta_bar, tail_bars, 1, "outro"))
    return composer.MusicPlan(style=style, bpm=bpm, duration=total, sections=sections, seed=seed, end_hit=cta_time,
                              sfx_drop=not calm, stop_before_drop=not calm)


def _fit(sl: Slot, a: ClipAnalysis | None, brief: Brief) -> str:
    if sl.fit:
        return sl.fit
    if a is None:
        return "cover"
    if brief.format == "16:9":  # kadr poziomy: pionowe ujęcia na rozmytym tle
        return "contain_blur" if a.orientation == "pionowe" else "cover"
    if a.orientation == "pionowe" or (a.kind == "image" and a.orientation != "poziome"):
        return "cover"
    return brief.vertical_fit


def to_storyboard(plan: EditPlan, brief: Brief, analyses: dict[str, ClipAnalysis], music_asset_id: str | None) -> dict[str, Any]:
    """Plan montażu -> scenariusz renderu (z przejściami o długościach liczonych wokół beatów)."""
    from ..render import transitions

    n = len(plan.slots)
    tds = [0.0] * (n + 1)
    for i in range(1, n):
        tr = plan.slots[i].transition
        base = transitions.REGISTRY[tr].duration if tr in transitions.REGISTRY else 0.0
        # przejście nie dłuższe niż 40% krótszego z sąsiednich ujęć
        lim = 0.4 * min(plan.slots[i - 1].length, plan.slots[i].length)
        td = min(base, lim)
        if tr not in ("cut", "punch") and td < 0.12:
            plan.slots[i].transition, td = "cut", 0.0
        if tr in ("cut", "punch"):
            td = 0.0
        tds[i] = round(td, 3)
    scenes = []
    for i, sl in enumerate(plan.slots):
        # cięcie (środek przejścia) dokładnie na beacie
        start = sl.start - tds[i] / 2
        end = sl.end + tds[i + 1] / 2 if i + 1 < n else sl.end
        dur = round(end - start, 3)
        a = analyses.get(sl.asset_id or "")
        bg: dict[str, Any] = {"type": "asset", "asset_id": sl.asset_id}
        if a is not None and a.kind == "video":
            bg.update({"start": round(sl.clip_start, 2), "motion": "none", "ramp": sl.ramp,
                       "fit": _fit(sl, a, brief),
                       "audio_volume": 0.45 if brief.keep_audio and a.speech > 0.2 else 0.0})
        else:
            bg.update({"motion": sl.motion, "fit": _fit(sl, a, brief)})
            if sl.focus and bg["fit"] == "cover":
                bg["focus"] = list(sl.focus)
        sc: dict[str, Any] = {"duration": dur, "background": bg, "texts": [], "effects": list(dict.fromkeys(sl.effects))[:4],
                              "fx_strength": plan.style.fx_strength, "dim": 0.0, "note": f"{sl.role}"}
        if i > 0:
            sc["transition"] = sl.transition
            if tds[i] > 0:
                sc["transition_duration"] = tds[i]
        for t in sl.texts:
            tt = dict(t)
            tt["start"] = round(min(tt.get("start", 0.0), max(0.0, dur - 0.6)), 2)
            sc["texts"].append(tt)
        if sc["texts"]:
            sc["dim"] = 0.34 if sl.role == "cta" else 0.22 if sl.role == "hook" else 0.16
            if plan.style.hook_text == "luxury" and sl.role != "cta":  # złoto świeci na ciemnym
                sc["dim"] = 0.4
        if sl.role == "cta" and a is not None and a.kind == "image":
            bg["motion"] = "zoom_out"
        scenes.append(sc)
    sb: dict[str, Any] = {
        "format": brief.format, "fps": 30, "scenes": scenes, "transition": "cut", "transition_duration": 0.3,
        "look": plan.look, "auto_grade": 0.6, "subtitle_style": plan.style.subtitles, "grain": plan.grain, "letterbox": plan.letterbox, "auto_sfx": True,
        "progress_bar": brief.goal == "edukacja" and plan.duration > 20,
    }
    if music_asset_id:
        sb["music"] = {"asset_id": music_asset_id, "volume": 1.0 if not brief.keep_audio else 0.8, "start": round(plan.music_start, 3)}
        if plan.music_asset_id and not plan.music_style:  # utwór z biblioteki: akcenty dźwiękowe dodajemy sami
            sb["sfx"] = [{"kind": "riser", "at": round(plan.drop_time, 3), "volume": 0.55},
                         {"kind": "impact", "at": round(plan.drop_time, 3), "volume": 0.6}]
    Storyboard.model_validate(sb)  # walidacja przed renderem
    return sb


@dataclass
class DirectorResult:
    content_ids: list[str]
    plans: list[dict[str, Any]]
    copy: dict[str, Any]


def direct(s: Session, brief: Brief, progress: Callable[[str], None] | None = None, seed: int | None = None,
           render: bool = True) -> DirectorResult:
    """Pełny proces: analiza -> teksty -> plan montażu -> muzyka pod montaż -> render wariantów."""
    from . import content as content_svc

    say = progress or (lambda _m: None)
    seed = seed if seed is not None else random.randrange(1, 10_000)
    analyses = footage.analyze_many(s, brief.asset_ids, say)
    if not analyses:
        raise ValueError("Wybrane pliki nie są zdjęciami ani wideo")
    brand = load_brand(s)
    say("Piszę teksty pod montaż…" if brief.use_ai else "Układam montaż…")
    assets = {a.id: a for a in s.query(Asset).filter(Asset.id.in_(list(analyses))).all()}
    desc = [f"{assets[k].filename}: {assets[k].description or v.label()}" for k, v in analyses.items() if k in assets]
    copy = ai_copy(brief, brand, desc, n_lines=4) if (brief.use_ai and brief.text_amount != "brak") else {}
    ids, plans = [], []
    for v in range(brief.variants):
        say(f"Reżyseruję wariant {VARIANTS[v][0]} · {VARIANTS[v][1]}")
        plan = build_plan(s, brief, v, seed, analyses)
        say(f"Styl wariantu {plan.variant}: {plan.style.label}")
        _place_texts(plan.slots, brief, copy, plan.style, brand)
        music_asset_id = plan.music_asset_id
        if plan.music_plan is not None:
            say(f"Komponuję muzykę dla wariantu {plan.variant} ({composer.STYLES[plan.music_style or 'energy'].label}, {plan.bpm:.0f} BPM)")
            asset, _mp, _comp = music_svc.generate(s, plan.music_style or "energy", plan.duration, plan=plan.music_plan,
                                                   title=brief.title or "Reżyser")
            music_asset_id = asset.id
        sb = to_storyboard(plan, brief, analyses, music_asset_id)
        title = (brief.title or copy.get("title") or brief.hook or "Rolka Reżysera")[:90]
        captions = {"default": copy["caption"]} if copy.get("caption") else {}
        item = content_svc.create(s, "reel", f"{title} · {plan.variant}", sb, brief=json.dumps(
            {"rezyser": brief.model_dump(), "plan": plan.summary()}, ensure_ascii=False), created_by="director", captions=captions)
        ids.append(item.id)
        plans.append({"content_id": item.id, **plan.summary()})
    s.commit()
    if render:
        for i, cid in enumerate(ids):
            say(f"Renderuję wariant {plans[i]['wariant']} ({i + 1}/{len(ids)})")
            content_svc.render(cid, progress=lambda m, k=i: say(f"Wariant {plans[k]['wariant'][0]}: {m}"))
    return DirectorResult(content_ids=ids, plans=plans, copy=copy)
