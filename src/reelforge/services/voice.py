"""Lektor AI (synteza mowy) - neuronowe głosy, z czasami słów do napisów karaoke."""

from __future__ import annotations

import asyncio
import importlib.util
import inspect
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Asset, new_id
from ..render.storyboard import Word
from .assets import ingest
from .speech import save_words

VOICES: list[tuple[str, str]] = [
    ("pl-PL-ZofiaNeural", "Zofia - polski, kobieta"),
    ("pl-PL-MarekNeural", "Marek - polski, mężczyzna"),
    ("en-US-AvaNeural", "Ava - angielski (US), kobieta"),
    ("en-US-AndrewNeural", "Andrew - angielski (US), mężczyzna"),
    ("en-GB-SoniaNeural", "Sonia - angielski (UK), kobieta"),
    ("de-DE-KatjaNeural", "Katja - niemiecki, kobieta"),
    ("de-DE-ConradNeural", "Conrad - niemiecki, mężczyzna"),
    ("uk-UA-PolinaNeural", "Polina - ukraiński, kobieta"),
    ("uk-UA-OstapNeural", "Ostap - ukraiński, mężczyzna"),
    ("cs-CZ-VlastaNeural", "Vlasta - czeski, kobieta"),
    ("es-ES-ElviraNeural", "Elvira - hiszpański, kobieta"),
    ("fr-FR-DeniseNeural", "Denise - francuski, kobieta"),
]
VOICE_IDS = {v for v, _ in VOICES}


class VoiceError(RuntimeError):
    pass


def available() -> bool:
    return importlib.util.find_spec("edge_tts") is not None


async def _synth(text: str, voice: str, rate: int, pitch: int, dest: Path) -> list[Word]:
    import edge_tts

    kwargs: dict[str, Any] = {"rate": f"{rate:+d}%", "pitch": f"{pitch:+d}Hz"}
    if "boundary" in inspect.signature(edge_tts.Communicate.__init__).parameters:
        kwargs["boundary"] = "WordBoundary"
    comm = edge_tts.Communicate(text, voice, **kwargs)
    words: list[Word] = []
    with open(dest, "wb") as fh:
        async for chunk in comm.stream():
            if chunk["type"] == "audio":
                fh.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                st = chunk["offset"] / 1e7
                words.append(Word(text=str(chunk["text"])[:60], start=round(st, 3), end=round(st + chunk["duration"] / 1e7, 3)))
    return words


def synthesize(
    s: Session, text: str, voice: str | None = None, rate: int = 0, pitch: int = 0,
    progress: Callable[[str], None] | None = None,
) -> Asset:
    """Generuje nagranie lektora, dodaje je do biblioteki i zapisuje czasy słów (do napisów)."""
    text = " ".join(text.split())
    if not text:
        raise VoiceError("Pusty tekst lektora")
    if len(text) > 4000:
        raise VoiceError("Tekst lektora jest za długi (max 4000 znaków)")
    if not available():
        raise VoiceError("Lektor AI wymaga pakietu edge-tts (pip install edge-tts).")
    voice = voice or get_settings().tts_voice
    if voice not in VOICE_IDS:
        raise VoiceError(f"Nieznany głos: {voice}")
    rate = max(-50, min(50, int(rate)))
    pitch = max(-30, min(30, int(pitch)))
    (progress or (lambda _m: None))("Nagrywam lektora…")
    tmp = get_settings().work_dir / f"tts_{new_id()}.mp3"
    try:
        words = asyncio.run(_synth(text, voice, rate, pitch, tmp))
    except Exception as exc:  # noqa: BLE001 - usługa sieciowa
        tmp.unlink(missing_ok=True)
        raise VoiceError(f"Nie udało się wygenerować lektora (wymagany internet): {exc}") from exc
    if not tmp.exists() or tmp.stat().st_size < 1000:
        tmp.unlink(missing_ok=True)
        raise VoiceError("Usługa lektora nie zwróciła nagrania - spróbuj ponownie")
    label = dict(VOICES).get(voice, voice).split(" - ")[0]
    try:
        asset = ingest(s, tmp, f"Lektor {label} - {text[:40]}.mp3", description=f"Lektor AI ({label}): {text[:500]}", tags=["lektor", "tts"])
    finally:
        tmp.unlink(missing_ok=True)
    if words:
        save_words(asset.id, words, "tts")
    return asset
