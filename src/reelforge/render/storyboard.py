"""Schemat scenariusza rolki / filmu sprzedażowego (walidowany przez Pydantic)."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, WithJsonSchema, field_validator, model_validator

from ..brand import hex_to_rgb
from . import effects as fx
from . import fonts, looks, transitions, typo
from .sound import SFX_LABELS
from .text import POSITIONS, STYLE_NAMES

FORMATS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}


def _choice(what: str, names: tuple[str, ...]) -> Any:
    """Typ "jedna z nazw" z czytelnym błędem po polsku i pełną listą w schemacie (edytor, agent)."""

    def check(v: str) -> str:
        if v not in names:
            raise ValueError(f"{what}: nieznana wartość '{v}'. Dostępne: {', '.join(names)}")
        return v

    return Annotated[str, AfterValidator(check), WithJsonSchema({"type": "string", "enum": list(names)})]


MOTIONS: dict[str, str] = {
    "zoom_in": "Najazd", "zoom_out": "Odjazd", "pan_left": "Panorama w lewo", "pan_right": "Panorama w prawo", "pan_up": "Panorama w górę",
    "pan_down": "Panorama w dół", "push_fast": "Szybki najazd i zwolnienie", "pull_fast": "Szybki odjazd i zwolnienie", "orbit_left": "Orbita 3D w lewo",
    "orbit_right": "Orbita 3D w prawo", "rise": "Wzniesienie (żuraw)", "diagonal": "Po skosie", "roll": "Najazd z obrotem", "handheld": "Kamera z ręki",
    "float": "Unoszenie", "none": "Bez ruchu",
}
FITS: dict[str, str] = {
    "cover": "Wypełnij kadr", "contain_blur": "Całe ujęcie na rozmytym tle", "contain": "Całe ujęcie (pasy)", "card": "Karta 3D na rozmytym tle",
    "polaroid": "Polaroid", "phone": "Ekran telefonu", "split3": "Potrójny ekran", "split2": "Podwójny ekran", "filmstrip": "Klatka filmowa",
    "circle": "Okrągły kadr",
}
SPEED_RAMPS: dict[str, str] = {
    "none": "Stała prędkość", "fast_slow": "Szybko, potem zwolnienie", "slow_fast": "Wolno, potem szybko", "slow_middle": "Zwolnienie w środku",
    "velocity": "Velocity (szarpnięcia w rytm)",
}
Motion = _choice("ruch kamery", tuple(MOTIONS))
Animation = _choice("animacja tekstu", tuple(typo.TEXT_ANIMATIONS))
Fit = _choice("dopasowanie", tuple(FITS))
Look = _choice("filtr", tuple(looks.LOOK_LABELS))
SubtitleStyle = _choice("styl napisów", tuple(typo.SUBTITLE_STYLES))
TRANSITIONS: tuple[str, ...] = ("cut", "punch", "none", *transitions.REGISTRY)
Transition = _choice("przejście", TRANSITIONS)
Effect = _choice("efekt", tuple(fx.REGISTRY))
TextEffect = _choice("efekt tekstu", tuple(typo.TEXT_EFFECTS))
TextBox = _choice("tło tekstu", tuple(typo.TEXT_BOXES))
TextOut = _choice("wyjście tekstu", tuple(typo.TEXT_OUTS))
TextLoop = _choice("ruch tekstu", tuple(typo.TEXT_LOOPS))
TextPreset = _choice("gotowy styl tekstu", tuple(typo.PRESETS))
SpeedRamp = _choice("rampa prędkości", tuple(SPEED_RAMPS))

# klasyczne przejścia biorą długość z projektu, pozostałe mają własną, dobraną do ruchu
CLASSIC = ("fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideright", "slideup", "slidedown", "wipeleft", "wiperight", "wipeup", "wipedown",
           "smoothleft", "smoothright", "smoothup", "smoothdown", "circleopen", "circleclose", "radial", "zoomin", "hblur", "pixelize", "squeezeh",
           "squeezev", "coverleft", "coverright", "revealleft", "revealright", "diagtl", "diagbr", "hlwind", "hrwind")
DESIGNER_DURATION: dict[str, float] = {"cut": 0.0, "punch": 0.0, **{k: t.duration for k, t in transitions.REGISTRY.items() if k not in CLASSIC}}
SFX_KINDS = SFX_LABELS
SfxKind = _choice("efekt dźwiękowy", tuple(SFX_KINDS))


def _color(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    try:
        hex_to_rgb(v)
    except ValueError as exc:
        raise ValueError(f"Kolor '{v}' - podaj w formacie #RRGGBB") from exc
    return v


def _font(v: str | None) -> str | None:
    # brak pliku (np. projekt z innego komputera) nie blokuje pracy - użyjemy kroju domyślnego
    return v or None


Color = Annotated[str | None, AfterValidator(_color)]
FontKey = Annotated[str | None, AfterValidator(_font)]


class Background(BaseModel):
    type: Literal["asset", "color", "gradient"] = "gradient"
    asset_id: str | None = None
    start: float = Field(default=0.0, ge=0, description="Start fragmentu wideo (s)")
    motion: Motion = "zoom_in"
    color: Color = None
    color2: Color = None
    fit: Fit = Field(default="cover", description="cover = wypełnij kadr; contain_blur = całe ujęcie na rozmytym tle (poziome wideo w pionie); "
                     "card / phone / polaroid / circle / filmstrip = ujęcie w ramce; split2 / split3 = powielony ekran")
    speed: float = Field(default=1.0, ge=0.25, le=4.0, description="Prędkość klipu wideo (0.5 = zwolnienie, 2 = przyspieszenie)")
    audio_volume: float = Field(default=0.0, ge=0, le=2, description="Głośność oryginalnego dźwięku klipu (0 = wyciszony)")
    look: Look | None = Field(default=None, description="Filtr kolorystyczny sceny (domyślnie wg projektu)")
    ramp: SpeedRamp = Field(default="none", description="Rampa prędkości klipu: fast_slow (szybko -> zwolnienie na akcji), slow_fast, slow_middle, velocity")
    stabilize: bool = Field(default=False, description="Stabilizacja drżącego nagrania")
    focus: tuple[float, float] | None = Field(default=None, description="Punkt skupienia (x, y 0-1) - ruch kamery na zdjęciu zmierza do niego")

    @field_validator("focus")
    @classmethod
    def _focus(cls, v: tuple[float, float] | None) -> tuple[float, float] | None:
        if v is None:
            return v
        return (min(1.0, max(0.0, float(v[0]))), min(1.0, max(0.0, float(v[1]))))

    @model_validator(mode="after")
    def _check(self) -> "Background":
        if self.type == "asset" and not self.asset_id:
            raise ValueError("background.type='asset' wymaga asset_id")
        return self


class TextOverlay(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    style: str = "title"
    position: str = "center"
    animation: Animation = "fade"
    start: float = Field(default=0.0, ge=0, description="Sekunda pojawienia się w scenie")
    end: float | None = Field(default=None, description="Sekunda zniknięcia w scenie (domyślnie koniec)")
    # wygląd - każde pole opcjonalne, nadpisuje rolę (style); preset wypełnia je gotowym zestawem
    preset: TextPreset | None = Field(default=None, description="Gotowy styl: krój + efekt + animacja (viral, impact, editorial, luxury, neon, street...)")
    font: FontKey = Field(default=None, description="Krój pisma (klucz z listy krojów)")
    weight: int | None = Field(default=None, ge=100, le=900)
    size: float | None = Field(default=None, ge=0.3, le=4, description="Mnożnik wielkości (1 = domyślna)")
    color: Color = None
    color2: Color = Field(default=None, description="Drugi kolor (gradient, obrys, cień bryły)")
    accent_color: Color = Field(default=None, description="Kolor słów w *gwiazdkach*")
    box_color: Color = None
    effect: TextEffect | None = None
    box: TextBox | None = None
    uppercase: bool | None = None
    letter_spacing: float | None = Field(default=None, ge=-0.1, le=1.0, description="Odstęp liter (ułamek wielkości)")
    line_spacing: float | None = Field(default=None, ge=0.6, le=2.5)
    align: Literal["left", "center", "right"] | None = None
    rotation: float | None = Field(default=None, ge=-180, le=180)
    x: float | None = Field(default=None, ge=0, le=1, description="Środek tekstu w poziomie (0-1); zastępuje position")
    y: float | None = Field(default=None, ge=0, le=1, description="Środek tekstu w pionie (0-1); zastępuje position")
    max_width: float | None = Field(default=None, ge=0.15, le=1)
    animation_out: TextOut | None = None
    animation_speed: float = Field(default=1.0, ge=0.3, le=3)
    loop: TextLoop | None = Field(default=None, description="Ciągły ruch po wejściu (pulse, beat, float, shimmer...)")

    @model_validator(mode="after")
    def _apply_preset(self) -> "TextOverlay":
        """Preset wypełnia tylko pola, których nie podano wprost."""
        if self.preset:
            given = self.model_fields_set
            for name, value in typo.preset_fields(self.preset).items():
                if name not in given and name in type(self).model_fields:
                    object.__setattr__(self, name, value)
        return self

    @field_validator("style")
    @classmethod
    def _style(cls, v: str) -> str:
        if v not in STYLE_NAMES:
            raise ValueError(f"Nieznany styl '{v}'. Dostępne: {', '.join(STYLE_NAMES)}")
        return v

    @field_validator("position")
    @classmethod
    def _pos(cls, v: str) -> str:
        if v not in POSITIONS:
            raise ValueError(f"Nieznana pozycja '{v}'. Dostępne: {', '.join(POSITIONS)}")
        return v


class Scene(BaseModel):
    duration: float = Field(ge=0.3, le=30)
    background: Background = Field(default_factory=Background)
    texts: list[TextOverlay] = Field(default_factory=list, max_length=6)
    dim: float = Field(default=0.25, ge=0, le=0.85, description="Przyciemnienie tła pod tekst")
    note: str = Field(default="", description="Notatka (nie renderowana)")
    transition: Transition | None = Field(default=None, description="Przejście DO tej sceny (domyślnie wg projektu)")
    transition_duration: float | None = Field(default=None, ge=0, le=1.5)
    effects: list[Effect] = Field(default_factory=list, max_length=8, description="Efekty sceny")
    fx_strength: float = Field(default=1.0, ge=0.1, le=2, description="Siła efektów sceny")

    @model_validator(mode="after")
    def _times(self) -> "Scene":
        for t in self.texts:
            if t.start >= self.duration:
                raise ValueError(f"Tekst '{t.text[:30]}' startuje po końcu sceny ({self.duration}s)")
            if t.end is not None and t.end <= t.start:
                raise ValueError(f"Tekst '{t.text[:30]}': end musi być > start")
        return self


class AudioTrack(BaseModel):
    asset_id: str
    volume: float = Field(default=1.0, ge=0, le=2)
    start: float = Field(default=0.0, ge=0, description="Od której sekundy pliku zacząć")


class SfxCue(BaseModel):
    kind: SfxKind
    at: float = Field(ge=0, description="Moment akcentu (s, oś całego filmu) - np. środek przejścia")
    volume: float = Field(default=0.8, ge=0, le=2)


class Word(BaseModel):
    text: str = Field(min_length=1, max_length=60)
    start: float = Field(ge=0)
    end: float


class SubtitleCue(BaseModel):
    text: str = Field(min_length=1, max_length=120)
    start: float = Field(ge=0)
    end: float
    words: list[Word] = Field(default_factory=list, description="Czasy słów (napisy karaoke)")

    @model_validator(mode="after")
    def _t(self) -> "SubtitleCue":
        if self.end <= self.start:
            raise ValueError("napis: end musi być > start")
        return self


class Storyboard(BaseModel):
    format: Literal["9:16", "4:5", "1:1", "16:9"] = "9:16"
    fps: int = Field(default=30, ge=24, le=60)
    scenes: list[Scene] = Field(min_length=1, max_length=80)
    transition: Transition = "fade"
    transition_duration: float = Field(default=0.35, ge=0, le=1.5)
    music: AudioTrack | None = None
    voiceover: AudioTrack | None = None
    subtitles: list[SubtitleCue] = Field(default_factory=list)
    subtitle_style: SubtitleStyle = Field(default="classic", description="karaoke (podświetlane słowo), bold (pojedyncze słowa), viral (wyskakujące), box (blok pod słowem), reveal, glow, clean, panel, serif, anton, classic")
    subtitle_font: FontKey = None
    subtitle_size: float = Field(default=1.0, ge=0.4, le=2.5)
    subtitle_color: Color = None
    subtitle_accent: Color = Field(default=None, description="Kolor aktywnego słowa")
    subtitle_uppercase: bool | None = None
    subtitle_y: float | None = Field(default=None, ge=0.03, le=0.97, description="Wysokość napisów (0-1); zastępuje subtitle_position")
    subtitle_position: Literal["upper", "center", "lower"] = "lower"
    look: Look = Field(default="none", description="Filtr kolorystyczny całego filmu")
    look_strength: float = Field(default=1.0, ge=0, le=1, description="Siła filtra")
    auto_grade: float = Field(default=0.0, ge=0, le=1, description="Automatyczne wyrównanie ekspozycji i bieli ujęć (0 = wył., 0.7 = zalecane)")
    progress_bar: bool = Field(default=False, description="Pasek postępu u góry (zatrzymuje widza)")
    beat_sync: bool = Field(default=False, description="Cięcia scen na beat muzyki")
    watermark: bool | None = Field(default=None, description="Logo w rogu (domyślnie wg brand kit)")
    cover_time: float | None = Field(default=None, description="Sekunda klatki na okładkę")
    grain: float = Field(default=0.0, ge=0, le=1, description="Ziarno filmowe (0-1)")
    letterbox: bool = Field(default=False, description="Kinowe pasy u góry i dołu")
    sfx: list[SfxCue] = Field(default_factory=list, max_length=80, description="Efekty dźwiękowe")
    auto_sfx: bool = Field(default=False, description="Automatyczny sound design pod przejścia (whoosh, uderzenia)")

    @model_validator(mode="after")
    def _check(self) -> "Storyboard":
        n = len(self.scenes)
        for i, sc in enumerate(self.scenes):
            need = (self.cut_duration(i) if i > 0 else 0.0) + (self.cut_duration(i + 1) if i + 1 < n else 0.0)
            if n > 1 and sc.duration <= need + 0.1:
                raise ValueError(f"Scena {i + 1} jest za krótka na przejścia ({need:.2f}s)")
        total = self.total_duration
        if total > 180:
            raise ValueError(f"Film ma {total:.1f}s - maksimum to 180s")
        for c in self.subtitles:
            if c.start >= total:
                raise ValueError(f"Napis '{c.text[:25]}' zaczyna się po końcu filmu ({total:.1f}s)")
        return self

    @property
    def size(self) -> tuple[int, int]:
        return FORMATS[self.format]

    def transition_into(self, i: int) -> str:
        """Nazwa przejścia z sceny i-1 do i ('cut' = cięcie twarde)."""
        if i <= 0 or i >= len(self.scenes):
            return "cut"
        tr = self.scenes[i].transition
        if tr is None:
            tr = self.transition
        return "cut" if tr in ("none", "cut") else tr

    def cut_duration(self, i: int) -> float:
        """Długość nakładki przejścia do sceny i (0 = cięcie twarde lub punch)."""
        tr = self.transition_into(i)
        if tr in ("cut", "punch"):
            return 0.0
        own = self.scenes[i].transition_duration
        if own is not None:
            return own
        # długość domyślna skraca się przy krótkich scenach - szybki montaż nie wymaga ręcznego ustawiania
        room = 0.4 * min(self.scenes[i - 1].duration, self.scenes[i].duration)
        return round(min(DESIGNER_DURATION.get(tr, self.transition_duration), room), 3)

    @property
    def effective_transition(self) -> float:
        """Najdłuższa nakładka przejścia (zgodność wsteczna)."""
        return max((self.cut_duration(i) for i in range(1, len(self.scenes))), default=0.0)

    @property
    def total_duration(self) -> float:
        return sum(s.duration for s in self.scenes) - sum(self.cut_duration(i) for i in range(1, len(self.scenes)))

    def scene_starts(self) -> list[float]:
        """Moment startu każdej sceny na osi czasu gotowego filmu."""
        starts, t = [], 0.0
        for i, s in enumerate(self.scenes):
            t -= self.cut_duration(i) if i > 0 else 0.0
            starts.append(t)
            t += s.duration
        return starts

    def cut_times(self) -> list[float]:
        """Środki przejść (moment "cięcia") na osi czasu filmu - dla scen 1..n-1."""
        starts = self.scene_starts()
        return [starts[i] + self.cut_duration(i) / 2 for i in range(1, len(self.scenes))]

    def scene_look(self, scene: "Scene") -> str:
        return scene.background.look or self.look

    def asset_ids(self) -> set[str]:
        ids = {s.background.asset_id for s in self.scenes if s.background.asset_id}
        for tr in (self.music, self.voiceover):
            if tr:
                ids.add(tr.asset_id)
        return ids
