"""Rozpoznawanie mowy (Whisper, lokalnie) i automatyczne napisy do filmu."""

from __future__ import annotations

import importlib.util
import json
import threading
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..brand import load_brand
from ..config import get_settings
from ..db import Asset
from ..render.storyboard import Storyboard, SubtitleCue, Word
from ..render.subtitles import group_words
from ..storage import abs_media

_models: dict[str, Any] = {}
_model_lock = threading.Lock()


class SpeechError(RuntimeError):
    pass


def available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def transcripts_dir() -> Path:
    d = get_settings().data_dir / "transcripts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_words(asset_id: str, words: list[Word], source: str) -> None:
    data = {"source": source, "words": [w.model_dump() for w in words]}
    (transcripts_dir() / f"{asset_id}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def cached_words(asset_id: str) -> list[Word] | None:
    p = transcripts_dir() / f"{asset_id}.json"
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return [Word.model_validate(w) for w in data.get("words", [])]
    except (ValueError, OSError):
        return None


def _model(progress: Callable[[str], None]) -> Any:
    if not available():
        raise SpeechError("Rozpoznawanie mowy wymaga pakietu faster-whisper (pip install faster-whisper).")
    st = get_settings()
    name = st.whisper_model
    with _model_lock:
        if name not in _models:
            from faster_whisper import WhisperModel

            root = st.data_dir / "models"
            root.mkdir(parents=True, exist_ok=True)
            progress(f"Ładuję model mowy '{name}' (pierwszy raz pobierany z internetu)…")
            _models[name] = WhisperModel(name, device="cpu", compute_type="int8", download_root=str(root))
        return _models[name]


def transcribe_file(path: Path, language: str | None, progress: Callable[[str], None]) -> list[Word]:
    model = _model(progress)
    progress("Rozpoznaję mowę…")
    # Dekodujemy własnym ffmpeg (16 kHz mono) zamiast PyAV: działa z każdym formatem,
    # który obsługuje renderer, i nie zależy od wersji biblioteki av.
    import numpy as np

    from reelforge.render.ffmpeg import RenderError, read_pcm

    try:
        pcm = read_pcm(path, rate=16000)
    except RenderError as exc:
        raise SpeechError(str(exc)) from exc
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    if audio.size < 1600:
        return []
    segments, info = model.transcribe(
        audio, language=language or None, word_timestamps=True, vad_filter=True, beam_size=5,
        condition_on_previous_text=False,
    )
    words: list[Word] = []
    total = getattr(info, "duration", 0) or 0
    for seg in segments:
        for w in seg.words or []:
            txt = (w.word or "").strip()
            if txt and w.end > w.start:
                words.append(Word(text=txt[:60], start=round(w.start, 3), end=round(w.end, 3)))
        if total:
            progress(f"Rozpoznaję mowę… {min(99, int(seg.end / total * 100))}%")
    return words


def words_for_asset(s: Session, asset_id: str, progress: Callable[[str], None]) -> list[Word]:
    cached = cached_words(asset_id)
    if cached is not None:
        return cached
    a = s.get(Asset, asset_id)
    if a is None:
        raise SpeechError(f"Brak zasobu {asset_id}")
    if a.kind not in ("audio", "video"):
        raise SpeechError("Napisy można wygenerować tylko z nagrania audio lub wideo")
    lang = (load_brand(s).language or "pl")[:2]
    words = transcribe_file(abs_media(a.path), lang, progress)
    save_words(asset_id, words, "whisper")
    return words


def auto_subtitles(s: Session, sb: Storyboard, progress: Callable[[str], None]) -> list[SubtitleCue]:
    """Napisy dla całego filmu: z lektora i/lub oryginalnego dźwięku klipów (z ich prędkością i przycięciem)."""
    total = sb.total_duration
    timeline: list[Word] = []
    if sb.voiceover:
        for w in words_for_asset(s, sb.voiceover.asset_id, progress):
            if w.start >= sb.voiceover.start:
                st, en = w.start - sb.voiceover.start, w.end - sb.voiceover.start
                if st < total:
                    timeline.append(Word(text=w.text, start=round(st, 3), end=round(min(en, total), 3)))
    starts = sb.scene_starts()
    for i, sc in enumerate(sb.scenes):
        bg = sc.background
        if bg.type != "asset" or not bg.asset_id or bg.audio_volume <= 0:
            continue
        a = s.get(Asset, bg.asset_id)
        if a is None or a.kind != "video":
            continue
        span = sc.duration * bg.speed
        for w in words_for_asset(s, bg.asset_id, progress):
            if bg.start <= w.start < bg.start + span:
                st = starts[i] + (w.start - bg.start) / bg.speed
                en = starts[i] + (min(w.end, bg.start + span) - bg.start) / bg.speed
                if en > st:
                    timeline.append(Word(text=w.text, start=round(st, 3), end=round(en, 3)))
    if not timeline:
        if not sb.voiceover and not any(sc.background.audio_volume > 0 for sc in sb.scenes):
            raise SpeechError("Film nie ma mowy: dodaj lektora albo włącz oryginalny dźwięk klipu w scenie.")
        raise SpeechError("Nie rozpoznano mowy w nagraniu.")
    timeline.sort(key=lambda w: w.start)
    return group_words(timeline)
