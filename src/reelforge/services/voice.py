"""Lektor (synteza mowy) z czasami słów do napisów karaoke.

Dwa silniki:
- offline: głosy Windows (OneCore: np. Adam, Paulina; klasyczne SAPI) - działają bez internetu,
- online: neuronowe głosy Microsoft (edge-tts) - wyższa jakość, wymagają internetu.
"auto" wybiera najlepszy polski głos offline. Gdy głos online nie działa (brak sieci), program
automatycznie nagrywa głosem offline w tym samym języku.
"""

from __future__ import annotations

import asyncio
import functools
import importlib.util
import inspect
import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Asset, new_id
from ..render.storyboard import Word
from .assets import ingest
from .speech import save_words

log = logging.getLogger("reelforge.voice")

VOICES: list[tuple[str, str]] = [  # głosy online (edge-tts)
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
AUTO = "auto"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
LANG_NAMES = {"pl": "polski", "en": "angielski", "de": "niemiecki", "uk": "ukraiński", "cs": "czeski", "es": "hiszpański",
              "fr": "francuski", "it": "włoski", "ru": "rosyjski", "pt": "portugalski", "nl": "niderlandzki"}


class VoiceError(RuntimeError):
    pass


@dataclass(frozen=True)
class OfflineVoice:
    id: str  # "win:<nazwa>" (OneCore) albo "sapi:<nazwa>" (klasyczny SAPI)
    name: str
    lang: str  # np. pl-PL
    gender: str  # female | male

    @property
    def label(self) -> str:
        short = self.name.replace("Microsoft ", "").replace(" Desktop", "")
        lang = LANG_NAMES.get(self.lang[:2].lower(), self.lang)
        sex = "kobieta" if self.gender.lower().startswith("f") else "mężczyzna"
        return f"{short} - {lang}, {sex} · offline"


def available() -> bool:
    """Czy jakikolwiek lektor jest dostępny (offline lub online)."""
    return bool(offline_voices()) or importlib.util.find_spec("edge_tts") is not None


# --------------------------------------------------------------------------- głosy offline (Windows)

_PS_COMMON = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media,ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.DataReader,Windows.Storage.Streams,ContentType=WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(-1) | Out-Null; $task.Result }
"""

_PS_LIST = _PS_COMMON + r"""
$out = @()
try { foreach ($v in [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices) { $out += @{ engine = 'win'; name = $v.DisplayName; lang = $v.Language; gender = "$($v.Gender)" } } } catch {}
try {
  Add-Type -AssemblyName System.Speech
  $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
  foreach ($v in $s.GetInstalledVoices()) { if ($v.Enabled) { $i = $v.VoiceInfo; $out += @{ engine = 'sapi'; name = $i.Name; lang = $i.Culture.Name; gender = "$($i.Gender)" } } }
} catch {}
ConvertTo-Json -InputObject @($out) -Compress
"""

_PS_SPEAK = _PS_COMMON + r"""
$text = [IO.File]::ReadAllText($env:RF_TEXT, [Text.Encoding]::UTF8)
$syn = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer
$voice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object { $_.DisplayName -eq $env:RF_VOICE } | Select-Object -First 1
if (-not $voice) { throw "Brak głosu $($env:RF_VOICE)" }
$syn.Voice = $voice
$syn.Options.IncludeWordBoundaryMetadata = $true
$syn.Options.SpeakingRate = [double]::Parse($env:RF_RATE, [Globalization.CultureInfo]::InvariantCulture)
$syn.Options.AudioPitch = [double]::Parse($env:RF_PITCH, [Globalization.CultureInfo]::InvariantCulture)
$stream = Await ($syn.SynthesizeTextToStreamAsync($text)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])
$reader = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0))
$n = Await ($reader.LoadAsync([uint32]$stream.Size)) ([uint32])
$bytes = New-Object byte[] $n
$reader.ReadBytes($bytes)
[IO.File]::WriteAllBytes($env:RF_OUT, $bytes)
$cues = @()
foreach ($tr in $stream.TimedMetadataTracks) { foreach ($c in $tr.Cues) { $cues += @{ t = $c.Text; s = $c.StartTime.TotalSeconds; d = $c.Duration.TotalSeconds } } }
ConvertTo-Json -InputObject @($cues) -Compress
"""


def _powershell(script: str, env: dict[str, str] | None = None, timeout: int = 180) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8-sig") as fh:
        fh.write(script)
        path = fh.name
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", path],
                           capture_output=True, timeout=timeout, env={**os.environ, **(env or {})}, creationflags=NO_WINDOW)
    finally:
        os.unlink(path)
    out = r.stdout.decode("utf-8", "replace").strip()
    if r.returncode != 0:
        err = (r.stderr.decode("utf-8", "replace") or out).strip()
        first = next((ln.strip() for ln in err.splitlines() if ln.strip()), "błąd PowerShell")
        raise VoiceError(first[:300])
    return out


_list_lock = threading.Lock()


@functools.lru_cache(maxsize=1)
def _offline_cached() -> tuple[OfflineVoice, ...]:
    if sys.platform != "win32" or os.environ.get("REELFORGE_OFFLINE_TTS", "1") == "0":
        return ()
    try:
        data = json.loads(_powershell(_PS_LIST, timeout=60) or "[]")
    except Exception as exc:  # noqa: BLE001 - brak głosów to nie błąd programu
        log.info("Głosy offline niedostępne: %s", exc)
        return ()
    if isinstance(data, dict):
        data = [data]
    seen: set[str] = set()
    out: list[OfflineVoice] = []
    for v in data:
        engine, name = v.get("engine"), str(v.get("name", "")).strip()
        if not name or engine not in ("win", "sapi"):
            continue
        key = name.replace(" Desktop", "").lower()
        if engine == "sapi" and key in seen:  # ten sam głos w obu silnikach - zostaje lepszy OneCore
            continue
        seen.add(key)
        out.append(OfflineVoice(f"{engine}:{name}", name, str(v.get("lang", "")), str(v.get("gender", ""))))
    out.sort(key=lambda x: (not x.lang.lower().startswith("pl"), x.id.startswith("sapi:"), x.gender.lower().startswith("f"), x.name))
    return tuple(out)


def offline_voices() -> list[OfflineVoice]:
    with _list_lock:
        return list(_offline_cached())


def preload() -> None:
    """Wczytuje listę głosów w tle (pierwsze uruchomienie PowerShell trwa ~1-2 s)."""
    threading.Thread(target=offline_voices, daemon=True, name="voices").start()


def voice_options() -> list[tuple[str, str]]:
    """Lista do formularzy: auto, głosy offline, głosy online."""
    off = offline_voices()
    auto_label = f"Automatycznie - {off[0].label}" if off else "Automatycznie (głos online Zofia)"
    return [(AUTO, auto_label)] + [(v.id, v.label) for v in off] + [(vid, f"{label} · online") for vid, label in VOICES]


def resolve(voice: str | None, lang: str = "pl") -> str:
    """Konkretny głos dla 'auto' (najlepszy offline w języku marki, potem online)."""
    voice = voice or get_settings().tts_voice or AUTO
    if voice != AUTO:
        return voice
    off = offline_voices()
    for v in off:
        if v.lang.lower().startswith(lang.lower()):
            return v.id
    return "pl-PL-ZofiaNeural" if lang == "pl" else (off[0].id if off else "pl-PL-ZofiaNeural")


def label_of(voice: str) -> str:
    for v in offline_voices():
        if v.id == voice:
            return v.label.split(" - ")[0]
    return dict(VOICES).get(voice, voice).split(" - ")[0]


def _offline_fallback(voice: str) -> str | None:
    lang = voice[:2].lower()
    for v in offline_voices():
        if v.lang.lower().startswith(lang):
            return v.id
    return None


def _wav_duration(path: Path) -> float:
    try:
        with wave.open(str(path)) as w:
            return w.getnframes() / float(w.getframerate())
    except (wave.Error, OSError, ZeroDivisionError):
        return 0.0


def _words_from_cues(text: str, cues: list[dict[str, Any]], total: float) -> list[Word]:
    words: list[Word] = []
    cues = [c for c in cues if str(c.get("t", "")).strip()]
    for i, c in enumerate(cues):
        st = float(c.get("s", 0))
        nxt = float(cues[i + 1]["s"]) if i + 1 < len(cues) else total
        dur = float(c.get("d", 0) or 0)
        end = st + dur if dur > 0.05 else min(nxt, st + 0.12 + 0.07 * len(str(c["t"])))
        end = max(st + 0.08, min(end, nxt if nxt > st else end, total or end))
        words.append(Word(text=str(c["t"]).strip()[:60], start=round(st, 3), end=round(end, 3)))
    return words


def _synth_winrt(text: str, name: str, rate: int, pitch: int, dest: Path) -> list[Word]:
    fd, tmpname = tempfile.mkstemp(suffix=".txt")
    os.close(fd)
    txt = Path(tmpname)
    try:
        txt.write_text(text, encoding="utf-8")
        out = _powershell(_PS_SPEAK, {
            "RF_TEXT": str(txt), "RF_VOICE": name, "RF_OUT": str(dest),
            "RF_RATE": f"{max(0.5, min(3.0, 1 + rate / 100)):.2f}", "RF_PITCH": f"{max(0.0, min(2.0, 1 + pitch / 60)):.2f}",
        })
    finally:
        txt.unlink(missing_ok=True)
    data = json.loads(out or "[]")
    if isinstance(data, dict):
        data = [data]
    return _words_from_cues(text, data, _wav_duration(dest))


def _synth_sapi(text: str, name: str, rate: int, dest: Path) -> list[Word]:
    """Klasyczne głosy SAPI przez .NET System.Speech (pythonnet) - czasy słów z SpeakProgress."""
    try:
        import clr  # type: ignore[import-not-found]

        clr.AddReference("System.Speech, Version=4.0.0.0, Culture=neutral, PublicKeyToken=31bf3856ad364e35")
        from System.Speech.Synthesis import SpeechSynthesizer  # type: ignore[import-not-found]
    except Exception as exc:  # noqa: BLE001
        raise VoiceError(f"Głos {name} niedostępny: {exc}") from exc
    syn = SpeechSynthesizer()
    cues: list[dict[str, Any]] = []

    def on_progress(_sender: Any, e: Any) -> None:
        cues.append({"t": text[e.CharacterPosition:e.CharacterPosition + e.CharacterCount] or e.Text,
                     "s": e.AudioPosition.TotalSeconds, "d": 0})

    try:
        syn.SelectVoice(name)
        syn.Rate = max(-10, min(10, round(rate / 10)))
        syn.SpeakProgress += on_progress
        syn.SetOutputToWaveFile(str(dest))
        syn.Speak(text)
    finally:
        syn.SetOutputToNull()
        syn.Dispose()
    return _words_from_cues(text, cues, _wav_duration(dest))


def _synth_offline(text: str, voice: str, rate: int, pitch: int, dest: Path) -> list[Word]:
    engine, _, name = voice.partition(":")
    if engine == "win":
        return _synth_winrt(text, name, rate, pitch, dest)
    return _synth_sapi(text, name, rate, dest)


# --------------------------------------------------------------------------- głosy online (edge-tts)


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


# --------------------------------------------------------------------------- API


def synthesize(
    s: Session, text: str, voice: str | None = None, rate: int = 0, pitch: int = 0,
    progress: Callable[[str], None] | None = None,
) -> Asset:
    """Generuje nagranie lektora, dodaje je do biblioteki i zapisuje czasy słów (do napisów)."""
    say = progress or (lambda _m: None)
    text = " ".join(text.split())
    if not text:
        raise VoiceError("Pusty tekst lektora")
    if len(text) > 4000:
        raise VoiceError("Tekst lektora jest za długi (max 4000 znaków)")
    voice = resolve(voice)
    offline_ids = {v.id for v in offline_voices()}
    if voice not in VOICE_IDS and voice not in offline_ids:
        raise VoiceError(f"Nieznany głos: {voice}")
    rate = max(-50, min(50, int(rate)))
    pitch = max(-30, min(30, int(pitch)))
    work = get_settings().work_dir
    work.mkdir(parents=True, exist_ok=True)

    words: list[Word] = []
    tmp: Path | None = None
    used = voice
    if voice in VOICE_IDS:
        say("Nagrywam lektora (głos online)…")
        tmp = work / f"tts_{new_id()}.mp3"
        try:
            if importlib.util.find_spec("edge_tts") is None:
                raise VoiceError("brak pakietu edge-tts")
            words = asyncio.run(_synth(text, voice, rate, pitch, tmp))
            if not tmp.exists() or tmp.stat().st_size < 1000:
                raise VoiceError("usługa nie zwróciła nagrania")
        except Exception as exc:  # noqa: BLE001 - usługa sieciowa: przechodzimy na głos offline
            tmp.unlink(missing_ok=True)
            tmp = None
            fb = _offline_fallback(voice)
            if not fb:
                raise VoiceError(f"Głos online niedostępny (brak internetu?): {exc}. Wybierz głos oznaczony 'offline'.") from exc
            log.info("Głos online niedostępny (%s) - używam %s", exc, fb)
            say("Brak połączenia z głosem online - nagrywam głosem offline…")
            used = fb
    if tmp is None:
        say("Nagrywam lektora (głos offline)…")
        tmp = work / f"tts_{new_id()}.wav"
        try:
            words = _synth_offline(text, used, rate, pitch, tmp)
        except Exception as exc:  # noqa: BLE001
            tmp.unlink(missing_ok=True)
            raise VoiceError(f"Nie udało się nagrać lektora: {exc}") from exc
        if not tmp.exists() or _wav_duration(tmp) < 0.2:
            tmp.unlink(missing_ok=True)
            raise VoiceError("Syntezator nie zwrócił nagrania - spróbuj innego głosu")
    label = label_of(used)
    try:
        asset = ingest(s, tmp, f"Lektor {label} - {text[:40]}{tmp.suffix}",
                       description=f"Lektor ({label}): {text[:500]}", tags=["lektor", "tts"])
    finally:
        tmp.unlink(missing_ok=True)
    if words:
        save_words(asset.id, words, "tts")
    return asset
