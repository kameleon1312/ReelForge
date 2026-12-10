"""Edycja materiałów: automatyczne wycinanie ciszy (jump cut) i przycinanie klipów."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Asset, new_id
from ..render import ffmpeg
from ..storage import abs_media
from .assets import AssetError, ingest

_SIL_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SIL_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")


def detect_silences(path: Path, threshold_db: float = -35, min_silence: float = 0.45) -> list[tuple[float, float]]:
    err = ffmpeg.run_capture(["-i", str(path), "-vn", "-af", f"silencedetect=noise={threshold_db}dB:d={min_silence}", "-f", "null", "-"])
    starts = [float(x) for x in _SIL_START.findall(err)]
    ends = [float(x) for x in _SIL_END.findall(err)]
    out = []
    for i, st in enumerate(starts):
        en = ends[i] if i < len(ends) else float("inf")
        out.append((max(0.0, st), en))
    return out


def keep_segments(silences: list[tuple[float, float]], duration: float, pad: float = 0.12, min_len: float = 0.2) -> list[tuple[float, float]]:
    """Fragmenty do zachowania (mowa) z niewielkim zapasem wokół słów."""
    keep, t = [], 0.0
    for st, en in silences:
        a, b = t, min(duration, st + pad)
        if b - a >= min_len:
            keep.append((round(a, 3), round(b, 3)))
        t = max(t, en - pad)
    if duration - t >= min_len:
        keep.append((round(t, 3), round(duration, 3)))
    merged: list[tuple[float, float]] = []
    for a, b in keep:
        if merged and a <= merged[-1][1] + 0.15:  # mikroprzerwy nie są warte cięcia
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def remove_silence(
    s: Session, asset: Asset, threshold_db: float = -35, min_silence: float = 0.45,
    progress: Callable[[str], None] | None = None,
) -> tuple[Asset, float]:
    """Tworzy nową wersję nagrania bez przerw. Zwraca (nowy zasób, ile sekund wycięto)."""
    say = progress or (lambda _m: None)
    if asset.kind not in ("video", "audio"):
        raise AssetError("Wycinanie ciszy działa dla wideo i audio")
    src = abs_media(asset.path)
    info = ffmpeg.probe(src)
    if not info.has_audio:
        raise AssetError("Ten klip nie ma dźwięku - nie ma czego analizować")
    duration = info.duration or asset.duration or 0
    say("Szukam pauz w nagraniu…")
    segs = keep_segments(detect_silences(src, threshold_db, min_silence), duration)
    removed = duration - sum(b - a for a, b in segs)
    if not segs or removed < 0.3:
        raise AssetError("Nie znaleziono pauz do wycięcia (spróbuj czulszego progu)")
    if len(segs) > 400:
        raise AssetError("Zbyt wiele fragmentów - zwiększ minimalną długość pauzy")
    video = asset.kind == "video" and info.has_video
    parts = []
    for i, (a, b) in enumerate(segs):
        ln = b - a
        if video:
            parts.append(f"[0:v]trim=start={a}:end={b},setpts=PTS-STARTPTS[v{i}]")
        parts.append(
            f"[0:a]atrim=start={a}:end={b},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d=0.012,afade=t=out:st={max(0.0, ln - 0.012):.3f}:d=0.012[a{i}]"
        )
    n = len(segs)
    pads = "".join(f"[v{i}][a{i}]" if video else f"[a{i}]" for i in range(n))
    parts.append(f"{pads}concat=n={n}:v={1 if video else 0}:a=1" + ("[v][a]" if video else "[a]"))
    graph = ";".join(parts)
    work = get_settings().work_dir
    script = work / f"cut_{new_id()}.txt"
    ext = ".mp4" if video else ".m4a"
    out = work / f"cut_{new_id()}{ext}"
    say(f"Montuję {n} fragmentów…")
    maps = ["-map", "[v]", "-map", "[a]"] if video else ["-map", "[a]"]
    codecs = ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"] if video else []
    try:
        ffmpeg.run(["-i", str(src), *ffmpeg.filter_complex_args(graph, script), *maps, *codecs,
                    "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)])
        stem = Path(asset.filename).stem
        new = ingest(s, out, f"{stem} (bez pauz){ext}",
                     description=(asset.description + " " if asset.description else "") + f"[bez pauz, -{removed:.1f} s]",
                     tags=list(asset.tags or []) + ["bez-pauz"])
    finally:
        script.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
    return new, round(removed, 1)
