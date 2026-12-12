"""Schemat scenariusza rolki / filmu sprzedażowego (walidowany przez Pydantic)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from .text import POSITIONS, STYLE_NAMES

FORMATS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
}

Motion = Literal["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "none"]
Animation = Literal["fade", "slide_up", "pop", "typewriter", "none"]
Fit = Literal["cover", "contain_blur", "contain"]
# gotowe "looki" kolorystyczne (jak filtry w aplikacjach mobilnych)
Look = Literal["none", "vivid", "warm", "cool", "cinematic", "bw", "vintage", "matte", "bright", "moody"]
SubtitleStyle = Literal["classic", "karaoke", "bold"]
# przejścia ffmpeg (xfade) + przejścia "montażysty" składane z kilku efektów
XFADE_TRANSITIONS = (
    "fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideright", "slideup", "slidedown",
    "wipeleft", "wiperight", "wipeup", "wipedown", "smoothleft", "smoothright", "smoothup", "smoothdown",
    "circleopen", "circleclose", "radial", "zoomin", "hblur", "pixelize", "squeezeh", "squeezev",
    "coverleft", "coverright", "revealleft", "revealright", "diagtl", "diagbr", "hlwind", "hrwind",
)
DESIGNER_TRANSITIONS = (
    "cut",  # cięcie twarde - 90% cięć u najlepszych montażystów
    "whip_left", "whip_right", "whip_up", "whip_down",  # szybki "przerzut" kamery z rozmyciem ruchu
    "flash",  # błysk światła (akcent na beat / drop)
    "punch",  # cięcie + uderzenie zoomu w nowe ujęcie
    "glitch",  # cyfrowe zakłócenie RGB
    "leak",  # przenikanie z ciepłym "wyciekiem światła" (film analogowy)
    "dip",  # wyciemnienie przez czerń (zmiana rozdziału)
)
Transition = Literal[
    "fade", "fadeblack", "fadewhite", "dissolve", "slideleft", "slideright", "slideup", "slidedown",
    "wipeleft", "wiperight", "wipeup", "wipedown", "smoothleft", "smoothright", "smoothup", "smoothdown",
    "circleopen", "circleclose", "radial", "zoomin", "hblur", "pixelize", "squeezeh", "squeezev",
    "coverleft", "coverright", "revealleft", "revealright", "diagtl", "diagbr", "hlwind", "hrwind",
    "cut", "whip_left", "whip_right", "whip_up", "whip_down", "flash", "punch", "glitch", "leak", "dip",
    "none",
]
# domyślne długości przejść montażysty (s)
DESIGNER_DURATION = {"cut": 0.0, "punch": 0.0, "whip_left": 0.24, "whip_right": 0.24, "whip_up": 0.24,
                     "whip_down": 0.24, "flash": 0.22, "glitch": 0.12, "leak": 0.5, "dip": 0.5}
# efekty sceny: wejście (pierwsze ułamki sekundy) i stałe
Effect = Literal["punch_in", "shake", "flash_in", "glitch_in", "zoom_drift", "blur_in"]
SpeedRamp = Literal["none", "fast_slow", "slow_fast", "slow_middle"]
SfxKind = Literal["whoosh", "riser", "impact", "hit", "tick", "swell", "boom", "glitch"]


class Background(BaseModel):
    type: Literal["asset", "color", "gradient"] = "gradient"
    asset_id: str | None = None
    start: float = Field(default=0.0, ge=0, description="Start fragmentu wideo (s)")
    motion: Motion = "zoom_in"
    color: str | None = None
    color2: str | None = None
    fit: Fit = Field(default="cover", description="cover = wypełnij kadr; contain_blur = całe ujęcie na rozmytym tle (poziome wideo w pionie)")
    speed: float = Field(default=1.0, ge=0.25, le=4.0, description="Prędkość klipu wideo (0.5 = zwolnienie, 2 = przyspieszenie)")
    audio_volume: float = Field(default=0.0, ge=0, le=2, description="Głośność oryginalnego dźwięku klipu (0 = wyciszony)")
    look: Look | None = Field(default=None, description="Filtr kolorystyczny sceny (domyślnie wg projektu)")
    ramp: SpeedRamp = Field(default="none", description="Rampa prędkości klipu: fast_slow (szybko -> zwolnienie na akcji), slow_fast, slow_middle")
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
    effects: list[Effect] = Field(default_factory=list, max_length=4, description="Efekty sceny")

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
    format: Literal["9:16", "4:5", "1:1"] = "9:16"
    fps: int = Field(default=30, ge=24, le=60)
    scenes: list[Scene] = Field(min_length=1, max_length=80)
    transition: Transition = "fade"
    transition_duration: float = Field(default=0.35, ge=0, le=1.5)
    music: AudioTrack | None = None
    voiceover: AudioTrack | None = None
    subtitles: list[SubtitleCue] = Field(default_factory=list)
    subtitle_style: SubtitleStyle = Field(default="classic", description="classic | karaoke (podświetlane słowo) | bold (duże pojedyncze słowa)")
    subtitle_position: Literal["upper", "center", "lower"] = "lower"
    look: Look = Field(default="none", description="Filtr kolorystyczny całego filmu")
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
            if n > 1 and sc.duration <= need + 0.2:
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
        return DESIGNER_DURATION.get(tr, self.transition_duration)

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
