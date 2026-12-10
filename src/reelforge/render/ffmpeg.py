"""Cienka warstwa nad ffmpeg/ffprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class RenderError(RuntimeError):
    pass


def require_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise RenderError(f"Nie znaleziono '{tool}'. Zainstaluj ffmpeg (https://ffmpeg.org).")


def run(args: list[str], timeout: int = 900) -> None:
    require_ffmpeg()
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise RenderError("Renderowanie przekroczyło limit czasu") from exc
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RenderError(f"ffmpeg zakończył się błędem:\n{tail}")


@dataclass
class MediaInfo:
    width: int | None
    height: int | None
    duration: float | None
    has_audio: bool
    has_video: bool
    rotation: int = 0

    @property
    def display_size(self) -> tuple[int | None, int | None]:
        if self.rotation in (90, 270, -90):
            return self.height, self.width
        return self.width, self.height


def probe(path: Path | str) -> MediaInfo:
    require_ffmpeg()
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    if proc.returncode != 0:
        raise RenderError(f"Nie można odczytać pliku multimedialnego: {Path(path).name}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    dur = data.get("format", {}).get("duration")
    rotation = 0
    if v:
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(sd["rotation"]) % 360
        tags_rot = (v.get("tags") or {}).get("rotate")
        if tags_rot:
            rotation = int(tags_rot) % 360
    # obraz statyczny ma "duration" N/A lub bardzo krótkie - traktujemy jako brak
    duration = float(dur) if dur not in (None, "N/A") else None
    return MediaInfo(
        width=int(v["width"]) if v and v.get("width") else None,
        height=int(v["height"]) if v and v.get("height") else None,
        duration=duration,
        has_audio=a is not None,
        has_video=v is not None,
        rotation=rotation,
    )


def extract_frame(video: Path, at: float, dest: Path, width: int | None = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    run(["-ss", f"{max(0.0, at):.3f}", "-i", str(video), "-frames:v", "1", *vf, "-q:v", "2", str(dest)])
    return dest
