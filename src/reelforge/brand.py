"""Identyfikacja marki (brand kit) - używana przez renderer, agenta i UI."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from .db import get_setting, set_setting

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class BrandKit(BaseModel):
    name: str = Field(default="Moja marka", max_length=120)
    handle: str = Field(default="", max_length=60, description="np. @mojamarka")
    website: str = Field(default="", max_length=300)
    industry: str = Field(default="", max_length=300, description="Branża / nisza")
    offer: str = Field(default="", max_length=3000, description="Produkty/usługi, ceny, USP")
    audience: str = Field(default="", max_length=2000, description="Grupa docelowa, jej problemy i pragnienia")
    tone: str = Field(default="konkretny, energiczny, przyjazny", max_length=500)
    language: str = Field(default="pl", max_length=10)
    cta_default: str = Field(default="Link w bio", max_length=120)
    hashtags_core: list[str] = Field(default_factory=list, description="Stałe hashtagi marki")
    banned_words: list[str] = Field(default_factory=list)
    notes: str = Field(default="", max_length=3000, description="Dodatkowe wytyczne")

    primary_color: str = "#FF3D6E"
    secondary_color: str = "#1B1B2F"
    accent_color: str = "#FFD23F"
    text_color: str = "#FFFFFF"
    dark_color: str = "#0E0E16"
    font: str = Field(default="", max_length=120, description="Krój pisma marki (klucz z listy krojów; pusty = dobrany do stylu)")
    logo_asset_id: str = ""
    watermark: bool = True

    @field_validator("primary_color", "secondary_color", "accent_color", "text_color", "dark_color")
    @classmethod
    def _hex(cls, v: str) -> str:
        v = v.strip()
        if not v.startswith("#"):
            v = "#" + v
        if not HEX.match(v):
            raise ValueError(f"Nieprawidłowy kolor HEX: {v}")
        return v.upper()

    @field_validator("hashtags_core", mode="before")
    @classmethod
    def _split_tags(cls, v: object) -> object:
        if isinstance(v, str):
            v = [x for x in re.split(r"[,\s]+", v) if x]
        return v

    @field_validator("banned_words", mode="before")
    @classmethod
    def _split_phrases(cls, v: object) -> object:
        if isinstance(v, str):
            v = [x.strip() for x in v.split(",") if x.strip()]
        return v

    @field_validator("hashtags_core")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for t in v:
            t = "#" + t.strip().lstrip("#")
            if len(t) > 1 and t.lower() not in [x.lower() for x in out]:
                out.append(t)
        return out

    def is_configured(self) -> bool:
        return bool(self.offer.strip() or self.industry.strip())


def load_brand(s: Session) -> BrandKit:
    raw = get_setting(s, "brand")
    return BrandKit.model_validate(raw) if raw else BrandKit()


def save_brand(s: Session, brand: BrandKit) -> None:
    set_setting(s, "brand", brand.model_dump())


def hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def luminance(h: str) -> float:
    r, g, b = (c / 255 for c in hex_to_rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def readable_on(bg_hex: str) -> str:
    """Kolor tekstu czytelny na danym tle."""
    return "#111111" if luminance(bg_hex) > 0.6 else "#FFFFFF"
