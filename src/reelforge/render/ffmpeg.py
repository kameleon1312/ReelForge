"""Cienka warstwa nad ffmpeg/ffprobe.

Kolejność szukania programów:
1. zmienne REELFORGE_FFMPEG / REELFORGE_FFPROBE,
2. katalog `ffmpeg/` obok aplikacji (wersja instalowana),
3. PATH systemu,
4. ffmpeg z pakietu imageio-ffmpeg (zawsze dostępny po `pip install`).

Gdy brakuje ffprobe, informacje o pliku odczytujemy z `ffmpeg -i` (wystarcza do pracy).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


class RenderError(RuntimeError):
    pass


# bez migających okien konsoli w aplikacji okienkowej (Windows)
NO_WINDOW = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
_NO_WINDOW = NO_WINDOW


def _app_dirs() -> list[Path]:
    dirs = []
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        dirs += [exe_dir / "ffmpeg", Path(getattr(sys, "_MEIPASS", exe_dir)) / "ffmpeg"]
    root = Path(__file__).resolve().parents[3]
    dirs += [root / "packaging" / "vendor" / "ffmpeg"]
    return dirs


def _find(tool: str) -> str | None:
    env = os.environ.get(f"REELFORGE_{tool.upper()}")
    if env and Path(env).is_file():
        return env
    exe = tool + (".exe" if sys.platform == "win32" else "")
    for d in _app_dirs():
        if (d / exe).is_file():
            return str(d / exe)
    found = shutil.which(tool)
    if found:
        return found
    if tool == "ffmpeg":
        try:
            import imageio_ffmpeg

            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:  # noqa: BLE001 - pakiet opcjonalny / brak binarki
            return None
    return None


@lru_cache
def ffmpeg_bin() -> str | None:
    return _find("ffmpeg")


@lru_cache
def ffprobe_bin() -> str | None:
    return _find("ffprobe")


def available() -> bool:
    return ffmpeg_bin() is not None


def version() -> str:
    exe = ffmpeg_bin()
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=20, **_NO_WINDOW).stdout
        return out.splitlines()[0] if out else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def require_ffmpeg() -> str:
    exe = ffmpeg_bin()
    if exe is None:
        raise RenderError("Nie znaleziono programu ffmpeg. Zainstaluj ffmpeg (https://ffmpeg.org) lub pakiet imageio-ffmpeg.")
    return exe


def _exec(cmd: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **_NO_WINDOW)


def run(args: list[str], timeout: int = 1800) -> None:
    cmd = [require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args]
    try:
        proc = _exec(cmd, timeout)
    except subprocess.TimeoutExpired as exc:
        raise RenderError("Renderowanie przekroczyło limit czasu") from exc
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RenderError(f"ffmpeg zakończył się błędem:\n{tail}")


def run_capture(args: list[str], timeout: int = 900) -> str:
    """Uruchamia ffmpeg i zwraca stderr (analizy: silencedetect, astats...)."""
    cmd = [require_ffmpeg(), "-hide_banner", "-nostats", *args]
    try:
        proc = _exec(cmd, timeout)
    except subprocess.TimeoutExpired as exc:
        raise RenderError("Analiza przekroczyła limit czasu") from exc
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-10:])
        raise RenderError(f"ffmpeg zakończył się błędem:\n{tail}")
    return proc.stderr


def read_pcm(path: Path | str, rate: int = 16000, start: float = 0.0, duration: float | None = None) -> bytes:
    """Dekoduje audio do surowego PCM s16le mono (analiza rytmu, ciszy, transkrypcja)."""
    cmd = [require_ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}"]
    if duration:
        cmd += ["-t", f"{duration:.3f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]
    proc = subprocess.run(cmd, capture_output=True, timeout=900, **_NO_WINDOW)
    if proc.returncode != 0:
        raise RenderError("Nie można zdekodować audio: " + proc.stderr.decode("utf-8", "replace")[-300:])
    return proc.stdout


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
    if ffprobe_bin():
        return _probe_ffprobe(path)
    return _probe_ffmpeg(path)


def _probe_ffprobe(path: Path | str) -> MediaInfo:
    proc = _exec([ffprobe_bin() or "ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)], 60)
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


_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_VID = re.compile(r"Stream #\d+:\d+.*?: Video: .*?(\d{2,5})x(\d{2,5})")
_ROT = re.compile(r"rotation of (-?\d+(?:\.\d+)?) degrees|rotate\s*:\s*(-?\d+)")


def _probe_ffmpeg(path: Path | str) -> MediaInfo:
    """Odczyt informacji z `ffmpeg -i` (gdy w systemie nie ma ffprobe)."""
    proc = _exec([require_ffmpeg(), "-hide_banner", "-i", str(path)], 60)
    err = proc.stderr
    if "Stream #" not in err:
        raise RenderError(f"Nie można odczytać pliku multimedialnego: {Path(path).name}")
    m = _DUR.search(err)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None
    vm = _VID.search(err)
    # okładki w plikach audio (attached pic) to nie wideo
    vid_line = next((ln for ln in err.splitlines() if ": Video: " in ln), "")
    has_video = bool(vm) and "attached pic" not in err[err.find(vid_line):err.find(vid_line) + 400]
    rotation = 0
    rm = _ROT.search(err)
    if rm:
        rotation = int(float(rm.group(1) or rm.group(2))) % 360
    if Path(path).suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"):
        duration = None
    return MediaInfo(
        width=int(vm.group(1)) if vm else None,
        height=int(vm.group(2)) if vm else None,
        duration=duration,
        has_audio=": Audio: " in err,
        has_video=has_video,
        rotation=rotation,
    )


@dataclass(frozen=True)
class StreamInfo:
    fps: float | None
    hdr: bool  # HLG / PQ (iPhone, nowe Androidy) - wymaga mapowania tonów do SDR


_FPS = re.compile(r"(\d+(?:\.\d+)?) fps")


@lru_cache(maxsize=512)
def _stream_info(path: str, _mtime: float) -> StreamInfo:
    err = _exec([require_ffmpeg(), "-hide_banner", "-i", path], 60).stderr
    line = next((ln for ln in err.splitlines() if ": Video: " in ln), "")
    m = _FPS.search(line)
    return StreamInfo(fps=min(240.0, float(m.group(1))) if m and float(m.group(1)) > 0 else None,
                      hdr="arib-std-b67" in line or "smpte2084" in line)


def stream_info(path: Path | str) -> StreamInfo:
    """Klatkaż i przestrzeń barw pierwszego strumienia wideo (z pamięcią podręczną)."""
    p = Path(path)
    return _stream_info(str(p), p.stat().st_mtime if p.exists() else 0.0)


def extract_frame(video: Path, at: float, dest: Path, width: int | None = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    run(["-ss", f"{max(0.0, at):.3f}", "-i", str(video), "-frames:v", "1", *vf, "-q:v", "2", str(dest)])
    return dest


@lru_cache
def major_version() -> int:
    m = re.search(r"ffmpeg version [nN]?(\d+)\.", version())
    return int(m.group(1)) if m else 99  # kompilacje z gałęzi głównej ("N-...") traktujemy jako nowe


def filter_complex_args(graph: str, script_path: Path) -> list[str]:
    """Krótki graf - w argumencie; długi - z pliku (limit długości wiersza poleceń w Windows)."""
    if len(graph) < 20000:
        return ["-filter_complex", graph]
    script_path.write_text(graph, encoding="utf-8")
    return ["-/filter_complex", str(script_path)] if major_version() >= 7 else ["-filter_complex_script", str(script_path)]
