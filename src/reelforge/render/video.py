"""Renderer wideo: scenariusz -> gotowy plik MP4 (H.264/AAC, zgodny z Reels/TikTok/FB).

Etapy:
1. obraz: silnik `engine` składa każdą klatkę (kamera, efekty, teksty, przejścia, napisy) i koduje H.264,
2. dźwięk: muzyka z duckingiem pod głos, lektor, dźwięk klipów, sound design, mastering do -14 LUFS,
3. okładka (JPEG) z wybranej klatki.
"""

from __future__ import annotations

import math
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image

from ..brand import BrandKit
from . import effects as fx
from . import engine, ffmpeg, transitions
from .beats import analyze as analyze_beats
from .beats import snap_to_beats
from .ffmpeg import RenderError
from .storyboard import Scene, Storyboard


@dataclass
class ResolvedAsset:
    path: Path
    kind: str  # image | video | audio
    duration: float | None = None


AssetResolver = Callable[[str], ResolvedAsset]


@dataclass
class RenderResult:
    video: Path
    cover: Path
    duration: float
    width: int
    height: int


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


# --------------------------------------------------------------------------- dźwięk


def _atempo(speed: float) -> str:
    """atempo przyjmuje 0.5-2.0 - większe zmiany składamy z kilku filtrów."""
    parts, s = [], speed
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 1e-3:
        parts.append(f"atempo={s:.4f}")
    return ",".join(parts)


def render_scene_audio(scene: Scene, index: int, sb: Storyboard, resolve: AssetResolver, workdir: Path) -> Path | None:
    """Oryginalny dźwięk klipu wideo sceny (z prędkością i wejściem/wyjściem pod przejścia)."""
    bg = scene.background
    if bg.type != "asset" or bg.audio_volume <= 0 or not bg.asset_id:
        return None
    asset = resolve(bg.asset_id)
    if asset.kind != "video" or bg.ramp != "none" or not ffmpeg.probe(asset.path).has_audio:
        return None  # rampa prędkości = dźwięk klipu wyciszony (jak w profesjonalnym montażu)
    dur = scene.duration
    fade_in = max(0.04, sb.cut_duration(index)) if index > 0 else 0.06
    fade_out = max(0.04, sb.cut_duration(index + 1)) if index < len(sb.scenes) - 1 else 0.3
    chain = [c for c in (_atempo(bg.speed),) if c]
    chain += [
        "aformat=sample_rates=48000:channel_layouts=stereo",
        "apad",
        f"atrim=0:{_fmt(dur)}",
        "asetpts=PTS-STARTPTS",
        f"afade=t=in:d={_fmt(fade_in)}",
        f"afade=t=out:st={_fmt(max(0.0, dur - fade_out))}:d={_fmt(fade_out)}",
        f"volume={_fmt(bg.audio_volume)}",
    ]
    out = workdir / f"scene_{index:02d}.wav"
    ffmpeg.run([
        "-ss", _fmt(bg.start), "-stream_loop", "-1", "-i", str(asset.path),
        "-t", _fmt(dur * bg.speed + 0.2), "-vn", "-af", ",".join(chain), "-ar", "48000", "-ac", "2", str(out),
    ])
    return out


# przejście / efekt -> efekt dźwiękowy (automatyczny sound design)
TRANSITION_SFX: dict[str, tuple[str, float]] = {"punch": ("impact", 0.7), **{k: t.sfx for k, t in transitions.REGISTRY.items() if t.sfx}}
EFFECT_SFX: dict[str, tuple[str, float]] = {k: e.sfx for k, e in fx.REGISTRY.items() if e.sfx}
TEXT_SFX: dict[str, tuple[str, float]] = {"slam": ("hit", 0.4), "words_slam": ("hit", 0.35), "typewriter": ("typing", 0.4), "scramble": ("typing", 0.3)}


def sound_cues(sb: Storyboard) -> list[tuple[str, float, float]]:
    """Lista (rodzaj, moment akcentu, głośność): ręczne efekty + automatyczne pod przejścia i efekty scen."""
    cues = [(c.kind, c.at, c.volume) for c in sb.sfx]
    if sb.auto_sfx:
        cut_t = sb.cut_times()
        starts = sb.scene_starts()
        for i in range(1, len(sb.scenes)):
            m = TRANSITION_SFX.get(sb.transition_into(i))
            if m:
                cues.append((m[0], cut_t[i - 1], m[1]))
        for i, sc in enumerate(sb.scenes):
            for e in sc.effects:
                # przejście z własnym dźwiękiem wystarcza - bez dublowania tego samego momentu
                if e in EFFECT_SFX and not (i > 0 and sb.transition_into(i) in TRANSITION_SFX):
                    cues.append((EFFECT_SFX[e][0], starts[i] + 0.02, EFFECT_SFX[e][1]))
            for tx in sc.texts:
                if tx.animation in TEXT_SFX:
                    cues.append((TEXT_SFX[tx.animation][0], starts[i] + tx.start + 0.1, TEXT_SFX[tx.animation][1]))
    total = sb.total_duration
    # bez dublowania efektów w tym samym miejscu
    out: list[tuple[str, float, float]] = []
    for kind, at, vol in sorted(cues, key=lambda c: c[1]):
        if 0 <= at < total and not any(abs(at - o[1]) < 0.12 and o[0] == kind for o in out):
            out.append((kind, at, vol))
    return out[:80]


def render_sfx_files(cues: list[tuple[str, float, float]], workdir: Path) -> list[tuple[Path, float, float, float]]:
    """Pliki WAV efektów: (plik, opóźnienie startu, ile uciąć z początku, głośność)."""
    from .sound import sfx, write_wav

    out = []
    for k, (kind, at, vol) in enumerate(cues):
        data, peak = sfx(kind, seed=k)
        path = write_wav(workdir / f"sfx_{k:02d}_{kind}.wav", data)
        start = at - peak
        out.append((path, max(0.0, start), max(0.0, -start), vol * 0.6))
    return out


def mix_audio(sb: Storyboard, resolve: AssetResolver, workdir: Path, say: Callable[[str], None]) -> Path:
    """Cała ścieżka dźwiękowa filmu jako WAV 48 kHz, wyrównana głośnością do standardu platform."""
    total = sb.total_duration
    starts = sb.scene_starts()
    args: list[str] = []
    f: list[str] = []
    n_in = 0
    scene_audio: list[tuple[int, Path]] = []
    for i, sc in enumerate(sb.scenes):
        wav = render_scene_audio(sc, i, sb, resolve, workdir)
        if wav:
            scene_audio.append((i, wav))

    music_lbl = vo_lbl = None
    if sb.music:
        m = resolve(sb.music.asset_id)
        if m.kind not in ("audio", "video"):
            raise RenderError("Muzyka musi być plikiem audio")
        args += ["-stream_loop", "-1", "-ss", _fmt(sb.music.start), "-i", str(m.path)]
        fo = max(0.0, total - 1.3)
        f.append(
            f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:{_fmt(total)},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d=0.04,afade=t=out:st={_fmt(fo)}:d=1.25:curve=qsin,volume={_fmt(sb.music.volume * 0.5)}[mus]"
        )
        music_lbl, n_in = "mus", n_in + 1
    if sb.voiceover:
        v = resolve(sb.voiceover.asset_id)
        if v.kind not in ("audio", "video"):
            raise RenderError("Lektor musi być plikiem audio")
        args += ["-ss", _fmt(sb.voiceover.start), "-i", str(v.path)]
        # tor wokalny jak w studiu: bez dudnienia, wyrównana dynamika, odrobina powietrza
        f.append(
            f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,highpass=f=75,"
            f"acompressor=threshold=0.1:ratio=3:attack=6:release=140:makeup=1.6,equalizer=f=4200:t=q:w=1.1:g=2,apad,atrim=0:{_fmt(total)},"
            f"asetpts=PTS-STARTPTS,volume={_fmt(sb.voiceover.volume)}[vo]"
        )
        vo_lbl, n_in = "vo", n_in + 1

    # oryginalny dźwięk klipów - każdy w swoim miejscu osi czasu
    clip_lbls = []
    for i, wav in scene_audio:
        ms = int(round(starts[i] * 1000))
        args += ["-i", str(wav)]
        f.append(f"[{n_in}:a]adelay={ms}|{ms}[c{i}]")
        clip_lbls.append(f"c{i}")
        n_in += 1
    voice = [x for x in (vo_lbl, *clip_lbls) if x]
    voice_lbl = None
    if len(voice) == 1 and not clip_lbls:
        voice_lbl = voice[0]
    elif voice:
        f.append(
            "".join(f"[{x}]" for x in voice)
            + f"amix=inputs={len(voice)}:normalize=0:duration=longest,apad,atrim=0:{_fmt(total)},asetpts=PTS-STARTPTS[voice]"
        )
        voice_lbl = "voice"

    if music_lbl and voice_lbl:
        f.append(f"[{voice_lbl}]asplit=2[vo1][vo2]")
        f.append("[mus][vo1]sidechaincompress=threshold=0.02:ratio=9:attack=12:release=320:knee=4[duck]")
        f.append("[duck][vo2]amix=inputs=2:normalize=0:duration=first[premix]")
    elif music_lbl or voice_lbl:
        f.append(f"[{music_lbl or voice_lbl}]anull[premix]")
    else:
        args += ["-f", "lavfi", "-t", _fmt(total), "-i", "anullsrc=r=48000:cl=stereo"]
        f.append(f"[{n_in}:a]anull[premix]")
        n_in += 1

    # sound design: efekty dźwiękowe wyrównane akcentem do cięć
    cues = sound_cues(sb)
    sfx_lbls: list[str] = []
    if cues:
        say("Dodaję efekty dźwiękowe")
        for k, (path, delay, trim, vol) in enumerate(render_sfx_files(cues, workdir)):
            args += ["-i", str(path)]
            ms = int(round(delay * 1000))
            f.append(
                f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=start={_fmt(trim)},"
                f"asetpts=PTS-STARTPTS,volume={_fmt(vol)},adelay={ms}|{ms}[fx{k}]"
            )
            sfx_lbls.append(f"fx{k}")
            n_in += 1
    if sfx_lbls:
        f.append("[premix]" + "".join(f"[{x}]" for x in sfx_lbls) + f"amix=inputs={len(sfx_lbls) + 1}:normalize=0:duration=first[aout]")
    else:
        f.append("[premix]anull[aout]")
    raw = workdir / "mix_raw.wav"
    ffmpeg.run([*args, *ffmpeg.filter_complex_args(";".join(f), workdir / "audio.graph"), "-map", "[aout]", "-t", _fmt(total),
                "-c:a", "pcm_f32le", "-ar", "48000", "-ac", "2", str(raw)])
    if not (music_lbl or voice_lbl):
        target = None  # same efekty - bez podbijania ciszy
    else:
        own = [x for x in (sb.music.volume if sb.music else None, sb.voiceover.volume if sb.voiceover else None) if x is not None]
        own += [s.background.audio_volume for s in sb.scenes if s.background.audio_volume > 0] if clip_lbls else []
        level = max(own, default=1.0)  # ściszenie wszystkiego przez użytkownika zostaje słyszalne
        target = -14 + 20 * math.log10(min(1.0, max(0.03, level)))
    return master(raw, workdir / "mix.wav", target)


_LUFS = re.compile(r"I:\s+(-?\d+(?:\.\d+)?) LUFS")


def loudness(path: Path) -> float | None:
    """Głośność zintegrowana (LUFS, EBU R128) albo None dla ciszy."""
    m = _LUFS.findall(ffmpeg.run_capture(["-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"]))
    v = float(m[-1]) if m else -70.0
    return v if v > -60 else None


def master(src: Path, dest: Path, target: float | None) -> Path:
    """Głośność do celu i limiter szczytów -1 dB (bez pompowania, jedna stała korekta)."""
    gain = 0.0
    if target is not None:
        now = loudness(src)
        if now is not None:
            gain = max(-18.0, min(14.0, target - now))
    ffmpeg.run(["-i", str(src), "-af", f"volume={gain:.2f}dB,alimiter=limit=0.89:attack=4:release=60:level=false", "-c:a", "pcm_s16le", "-ar", "48000", str(dest)])
    return dest


# --------------------------------------------------------------------------- całość


BEAT_EFFECTS = {k for k, e in fx.REGISTRY.items() if e.group == "beat"}


def music_beats(sb: Storyboard, resolve: AssetResolver) -> list[float]:
    """Uderzenia muzyki na osi filmu (dla efektów i tekstów w rytm)."""
    uses = any(BEAT_EFFECTS & set(s.effects) or any(t.loop == "beat" for t in s.texts) for s in sb.scenes)
    if not (uses and sb.music):
        return []
    try:
        return list(analyze_beats(resolve(sb.music.asset_id).path, start=sb.music.start, duration=sb.total_duration + 1).beats)
    except (RenderError, ValueError, OSError):
        return []


def render_storyboard(
    sb: Storyboard,
    brand: BrandKit,
    resolve: AssetResolver,
    out_path: Path,
    workdir: Path,
    logo_path: Path | None = None,
    progress: Callable[[str], None] | None = None,
    draft: bool = False,
) -> RenderResult:
    """draft=True: szybki podgląd w małej rozdzielczości (ten sam obraz, gorsza kompresja)."""
    ffmpeg.require_ffmpeg()
    workdir.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda _m: None)

    if sb.beat_sync and sb.music and len(sb.scenes) > 1:
        say("Dopasowuję cięcia do rytmu muzyki")
        try:
            m = resolve(sb.music.asset_id)
            info = analyze_beats(m.path, start=sb.music.start, duration=sb.total_duration + 15)
            if info.beats and info.strength > 0.05:
                sb = snap_to_beats(sb, info.beats)
        except (RenderError, ValueError):
            pass  # brak wyraźnego rytmu - zostają oryginalne długości scen

    say("Przygotowuję ujęcia")
    comp = engine.Composer(sb, brand, engine.FileMedia(resolve, workdir, sb), logo=logo_path, width=480 if draft else None, beats=music_beats(sb, resolve))
    last = -1

    def tick(done: int, total: int) -> None:
        nonlocal last
        pc = done * 100 // total
        if pc // 4 != last:
            last = pc // 4
            say(f"Renderuję film: {pc}%")

    silent = engine.encode(comp, workdir / "video.mp4", crf=27 if draft else 18, preset="ultrafast" if draft else "veryfast", on_frame=tick)
    say("Miksuję dźwięk")
    audio = mix_audio(sb, resolve, workdir, say)
    say("Zapisuję plik")
    ffmpeg.run(["-i", str(silent), "-i", str(audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k" if draft else "256k",
                "-ar", "48000", "-t", _fmt(comp.total / sb.fps), "-movflags", "+faststart", str(out_path)])

    # ---- okładka
    total = comp.total / sb.fps
    if sb.cover_time is not None:
        cover_t = min(max(0.0, sb.cover_time), max(0.0, total - 0.05))
    else:
        first = sb.scenes[0]
        text_in = min((t.start for t in first.texts), default=0.0)
        cover_t = max(0.0, min(text_in + 0.9, first.duration - sb.cut_duration(1) - 0.1))
    cover = out_path.with_suffix(".jpg")
    ffmpeg.extract_frame(out_path, cover_t, cover)

    info = ffmpeg.probe(out_path)
    if not info.has_video:
        raise RenderError("Wynikowy plik nie zawiera wideo")
    return RenderResult(video=out_path, cover=cover, duration=info.duration or total, width=comp.W, height=comp.H)


def contact_sheet(video: Path, duration: float, dest: Path, frames: int = 4, width: int = 270) -> Path:
    """Zestaw kilku klatek obok siebie - podgląd dla agenta i UI."""
    tmp = dest.parent / (dest.stem + "_frames")
    tmp.mkdir(parents=True, exist_ok=True)
    imgs = []
    for i in range(frames):
        t = duration * (i + 0.5) / frames
        p = ffmpeg.extract_frame(video, t, tmp / f"f{i}.jpg", width=width)
        imgs.append(Image.open(p).convert("RGB"))
    gap = 8
    sheet = Image.new("RGB", (sum(i.width for i in imgs) + gap * (len(imgs) - 1), max(i.height for i in imgs)), (20, 20, 20))
    x = 0
    for im in imgs:
        sheet.paste(im, (x, 0))
        x += im.width + gap
    sheet.save(dest, quality=85)
    shutil.rmtree(tmp, ignore_errors=True)
    return dest
