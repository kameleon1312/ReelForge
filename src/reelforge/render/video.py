"""Renderer wideo: scenariusz -> gotowy plik MP4 (H.264/AAC, zgodny z Reels/TikTok/FB).

Etapy:
1. każda scena renderowana osobno (tło + ruch kamery + przyciemnienie + animowane teksty),
2. montaż: przejścia (xfade), napisy, znak wodny, muzyka z duckingiem pod lektora,
3. okładka (JPEG) z wybranej klatki.
"""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter

from ..brand import BrandKit, hex_to_rgb
from . import ffmpeg
from .ffmpeg import RenderError
from .beats import analyze as analyze_beats
from .beats import snap_to_beats
from .looks import ffmpeg_filter as ffmpeg_look
from .preview import fit_canvas
from .storyboard import Background, Scene, Storyboard, TextOverlay
from .subtitles import build_track
from .text import place_on_canvas, render_block, safe_area, text_layer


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


PRESCALE = 3  # nadpróbkowanie zdjęć - płynny ruch kamery bez "drgań" zoompan


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".") or "0"


# --------------------------------------------------------------------------- grafiki pomocnicze


def make_gradient(size: tuple[int, int], c1: str, c2: str, dest: Path, glow_color: str | None = None) -> Path:
    w, h = size
    r1, g1, b1 = hex_to_rgb(c1)
    r2, g2, b2 = hex_to_rgb(c2)
    small = Image.new("RGB", (2, 256))
    px = small.load()
    for y in range(256):
        t = y / 255
        t = t * t * (3 - 2 * t)
        col = (int(r1 + (r2 - r1) * t), int(g1 + (g2 - g1) * t), int(b1 + (b2 - b1) * t))
        px[0, y] = col
        px[1, y] = col
    img = small.resize((w, h), Image.Resampling.BICUBIC)
    # miękka poświata dla głębi
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((-w * 0.35, -h * 0.2, w * 0.95, h * 0.5), fill=95)
    ImageDraw.Draw(glow).ellipse((w * 0.4, h * 0.7, w * 1.4, h * 1.2), fill=55)
    glow = glow.filter(ImageFilter.GaussianBlur(w // 5))
    tint = hex_to_rgb(glow_color) if glow_color else (255, 255, 255)
    img = Image.composite(Image.new("RGB", (w, h), tint), img, glow)
    img.save(dest, quality=95)
    return dest


def make_dim_overlay(size: tuple[int, int], strength: float, dest: Path) -> Path:
    """Przyciemnienie: równomierne + mocniejsze u góry i dołu (czytelność tekstu)."""
    w, h = size
    base = int(255 * strength * 0.55)
    grad = Image.new("L", (1, 256))
    gp = grad.load()
    for y in range(256):
        t = y / 255
        edge = max(0.0, 1 - t / 0.3) ** 2 + max(0.0, (t - 0.55) / 0.45) ** 1.6
        gp[0, y] = min(235, int(base + 255 * strength * 0.75 * edge))
    alpha = grad.resize((w, h), Image.Resampling.BICUBIC)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img.putalpha(alpha)
    img.save(dest)
    return dest


# --------------------------------------------------------------------------- sceny


def _motion_expr(motion: str, frames: int, focus: tuple[float, float] | None = None) -> tuple[str, str, str]:
    p = f"(on/{max(1, frames - 1)})"
    e = f"({p}*{p}*(3-2*{p}))"  # smoothstep
    cx, cy = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if focus is not None:  # zoom zmierza do punktu skupienia (np. twarz, produkt), nie do środka kadru
        fx, fy = focus
        cx = f"max(0,min(iw-iw/zoom,{_fmt(fx)}*iw-iw/zoom/2))"
        cy = f"max(0,min(ih-ih/zoom,{_fmt(fy)}*ih-ih/zoom/2))"
    if motion == "zoom_in":
        return f"1+0.14*{e}", cx, cy
    if motion == "zoom_out":
        return f"1.14-0.14*{e}", cx, cy
    if motion == "pan_left":
        return "1.15", f"(iw-iw/zoom)*(1-{e})", cy
    if motion == "pan_right":
        return "1.15", f"(iw-iw/zoom)*{e}", cy
    if motion == "pan_up":
        return "1.15", cx, f"(ih-ih/zoom)*(1-{e})"
    if motion == "pan_down":
        return "1.15", cx, f"(ih-ih/zoom)*{e}"
    return "1", "0", "0"


def _anim_frames(
    ov: TextOverlay, brand: BrandKit, size: tuple[int, int], fps: int, workdir: Path, tag: str
) -> list[tuple[Path, float]]:
    """Klatki animacji 'pop' (skalowanie ze sprężyną) i 'typewriter' (pisanie)."""
    frames: list[tuple[Path, float]] = []
    dt = 1 / fps
    if ov.animation == "typewriter":
        txt = ov.text
        steps = min(len(txt), max(6, int(len(txt) * 0.9)))
        per = max(dt, min(0.06, 1.2 / max(1, steps)))
        for i in range(1, steps + 1):
            part = txt[: math.ceil(len(txt) * i / steps)]
            p = workdir / f"{tag}_tw{i:03d}.png"
            text_layer(part, ov.style, brand, size, ov.position).save(p)
            frames.append((p, per))
        return frames
    # pop
    full = render_block(ov.text, ov.style, brand, max_width=size[0] - sum(
        (safe_area(*size).left, safe_area(*size).right)) + 60, scale=size[0] / 1080)
    _, (x0, y0, x1, y1) = place_on_canvas(full, size, ov.position)
    cxy = ((x0 + x1) / 2, (y0 + y1) / 2)
    n = max(6, int(0.42 * fps))
    for i in range(n):
        t = (i + 1) / n
        # sprężyna: przestrzelenie ~8% i powrót
        s = 1 - math.exp(-6 * t) * math.cos(7.5 * t)
        s = max(0.05, s)
        bw, bh = max(1, int(full.width * s)), max(1, int(full.height * s))
        blk = full.resize((bw, bh), Image.Resampling.LANCZOS)
        if t < 0.35:
            a = blk.getchannel("A").point(lambda v, k=t / 0.35: int(v * k))
            blk.putalpha(a)
        layer = Image.new("RGBA", size, (0, 0, 0, 0))
        layer.alpha_composite(blk, (int(cxy[0] - bw / 2), int(cxy[1] - bh / 2)))
        p = workdir / f"{tag}_pop{i:03d}.png"
        layer.save(p)
        frames.append((p, dt))
    return frames


def _write_concat(entries: list[tuple[Path, float]], dest: Path) -> Path:
    lines = ["ffconcat version 1.0"]
    for path, dur in entries:
        lines.append(f"file '{path.resolve().as_posix()}'")
        lines.append(f"duration {_fmt(max(dur, 0.001))}")
    if entries:  # ostatni plik musi być powtórzony, aby respektować duration
        lines.append(f"file '{entries[-1][0].resolve().as_posix()}'")
    dest.write_text("\n".join(lines) + "\n")
    return dest


# fragmenty rampy prędkości: (udział w czasie sceny, mnożnik prędkości)
RAMPS: dict[str, list[tuple[float, float]]] = {
    "fast_slow": [(0.38, 2.2), (0.62, 0.45)],
    "slow_fast": [(0.6, 0.45), (0.4, 2.2)],
    "slow_middle": [(0.3, 2.0), (0.4, 0.4), (0.3, 2.0)],
}


def _speed_chain(speed: float, ramp: str, dur: float, fps: int) -> str:
    """Łańcuch czasu klipu: stała prędkość albo rampa (szybko -> zwolnienie) z płynnym slow-motion."""
    smooth = f"framerate=fps={fps}" if speed < 0.95 or ramp != "none" else f"fps={fps}"
    parts = RAMPS.get(ramp)
    if not parts:
        return f"[0:v]setpts=(PTS-STARTPTS)/{_fmt(speed)},{smooth}"
    k = len(parts)
    graph = [f"[0:v]setpts=PTS-STARTPTS,split={k}" + "".join(f"[r{i}]" for i in range(k))]
    t_in = 0.0
    for i, (share, mult) in enumerate(parts):
        sp = speed * mult
        ln = share * dur * sp  # ile sekund materiału zużywa ten fragment
        graph.append(f"[r{i}]trim=start={_fmt(t_in)}:end={_fmt(t_in + ln + 0.05)},setpts=(PTS-STARTPTS)/{_fmt(sp)}[q{i}]")
        t_in += ln
    graph.append("".join(f"[q{i}]" for i in range(k)) + f"concat=n={k}:v=1:a=0[rmp]")
    return ";".join(graph) + f";[rmp]{smooth}"


WHIP_ANGLE = {"whip_left": 0, "whip_right": 0, "whip_up": 90, "whip_down": 90}


def _scene_fx(scene: Scene, index: int, sb: Storyboard, W: int, H: int, fps: int) -> str:
    """Filtry efektów nałożone na tło sceny (przed tekstami - napisy zostają ostre)."""
    dur = scene.duration
    chain: list[str] = []
    into = sb.transition_into(index) if index > 0 else "cut"
    out_tr = sb.transition_into(index + 1) if index + 1 < len(sb.scenes) else "cut"
    td_in = sb.cut_duration(index) if index > 0 else 0.0
    td_out = sb.cut_duration(index + 1) if index + 1 < len(sb.scenes) else 0.0

    zoom_terms = []
    if "punch_in" in scene.effects or into == "punch":
        zoom_terms.append("0.2*pow(max(0,1-in_time/0.32),2)")
    if "zoom_drift" in scene.effects and scene.background.type == "asset":
        zoom_terms.append(f"0.07*min(1,in_time/{_fmt(dur)})")
    if zoom_terms:
        z = "1+" + "+".join(zoom_terms)
        chain.append(f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}")
    if "shake" in scene.effects:
        sw, sh = (int(W * 1.06) // 2) * 2, (int(H * 1.06) // 2) * 2
        chain.append(
            f"scale={sw}:{sh},crop={W}:{H}:x='(iw-ow)/2+(iw-ow)/2*0.85*sin(t*61)*exp(-t*4.5)'"
            f":y='(ih-oh)/2+(ih-oh)/2*0.85*cos(t*47)*exp(-t*4.5)'"
        )
    # rozmycie ruchu: koniec sceny przed "whipem" i początek sceny po nim
    # (kąt, siła, okno) - słabsze rozmycie na rozbiegu, mocne w samym przerzucie
    windows: list[tuple[int, int, str]] = []
    if out_tr in WHIP_ANGLE and td_out > 0:
        a = WHIP_ANGLE[out_tr]
        windows += [(a, 28, f"between(t,{_fmt(dur - td_out - 0.06)},{_fmt(dur - td_out * 0.5)})"),
                    (a, 70, f"gte(t,{_fmt(dur - td_out * 0.5)})")]
    if into in WHIP_ANGLE and td_in > 0:
        a = WHIP_ANGLE[into]
        windows += [(a, 70, f"lte(t,{_fmt(td_in * 0.5)})"),
                    (a, 28, f"between(t,{_fmt(td_in * 0.5)},{_fmt(td_in + 0.06)})")]
    for angle, radius, en in windows:
        chain.append(f"dblur=angle={angle}:radius={radius}:enable='{en}'")
    glitch: list[str] = []
    if "glitch_in" in scene.effects or into == "glitch":
        glitch.append(f"lte(t,{_fmt(max(0.16, td_in + 0.08))})")
    if out_tr == "glitch":
        glitch.append(f"gte(t,{_fmt(dur - td_out - 0.1)})")
    for en in glitch:
        chain.append(f"rgbashift=rh=-24:bh=24:rv=6:enable='{en}'")
        chain.append(f"noise=alls=38:allf=t:enable='{en}'")
    if "blur_in" in scene.effects:
        chain.append("boxblur=24:enable='lte(t,0.12)'")
        chain.append("boxblur=10:enable='between(t,0.12,0.28)'")
    if sb.letterbox:
        bar = int(H * 0.075)
        chain.append(f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    return ",".join(chain)


def render_scene(
    scene: Scene,
    index: int,
    sb: Storyboard,
    brand: BrandKit,
    resolve: AssetResolver,
    workdir: Path,
) -> Path:
    W, H = sb.size
    fps = sb.fps
    dur = scene.duration
    frames = max(1, round(dur * fps))
    out = workdir / f"scene_{index:02d}.mp4"
    tag = f"s{index:02d}"

    args: list[str] = []
    filters: list[str] = []
    bg: Background = scene.background

    # ---- tło
    look = ffmpeg_look(sb.scene_look(scene))
    look_chain = f",{look}" if look else ""
    if bg.type == "asset":
        asset = resolve(bg.asset_id or "")
        if asset.kind == "video":
            args += ["-ss", _fmt(bg.start), "-stream_loop", "-1", "-i", str(asset.path)]
            pre = _speed_chain(bg.speed, bg.ramp, dur, fps)
            if bg.fit == "contain_blur":
                sw, shh = max(2, W // 8), max(2, H // 8)
                filters.append(
                    f"{pre},split=2[va][vb];"
                    f"[va]scale={sw}:{shh}:force_original_aspect_ratio=increase,crop={sw}:{shh},gblur=sigma=5,"
                    f"scale={W}:{H}:flags=bicubic,eq=brightness=-0.09[vblur];"
                    f"[vb]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos[vfg];"
                    f"[vblur][vfg]overlay=(W-w)/2:(H-h)/2,setsar=1{look_chain},"
                    f"trim=duration={_fmt(dur)},setpts=PTS-STARTPTS,format=rgba[bg]"
                )
            elif bg.fit == "contain":
                filters.append(
                    f"{pre},scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,"
                    f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{brand.dark_color.lstrip('#')},setsar=1{look_chain},"
                    f"trim=duration={_fmt(dur)},setpts=PTS-STARTPTS,format=rgba[bg]"
                )
            else:
                filters.append(
                    f"{pre},scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,"
                    f"crop={W}:{H},setsar=1{look_chain},trim=duration={_fmt(dur)},setpts=PTS-STARTPTS,format=rgba[bg]"
                )
        elif asset.kind == "image":
            src = asset.path
            if bg.fit != "cover":  # zdjęcie na rozmytym tle / z pasami - przygotowane w Pillow
                with Image.open(asset.path) as im:
                    canvas = fit_canvas(im, (W * PRESCALE, H * PRESCALE), bg.fit, brand.dark_color)
                src = workdir / f"{tag}_fit.jpg"
                canvas.save(src, quality=93)
            args += ["-i", str(src)]
            z, x, y = _motion_expr(bg.motion, frames, bg.focus)
            filters.append(
                f"[0:v]scale={W * PRESCALE}:{H * PRESCALE}:force_original_aspect_ratio=increase:flags=lanczos,"
                f"crop={W * PRESCALE}:{H * PRESCALE},setsar=1,"
                f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps}{look_chain},"
                f"trim=duration={_fmt(dur)},format=rgba[bg]"
            )
        else:
            raise RenderError(f"Zasób {bg.asset_id} to {asset.kind} - tłem może być obraz lub wideo")
    else:
        c1 = bg.color or (brand.secondary_color if bg.type == "gradient" else brand.dark_color)
        c2 = bg.color2 or (brand.dark_color if bg.type == "gradient" else c1)
        grad = make_gradient((W, H), c1, c2, workdir / f"{tag}_bg.jpg", glow_color=brand.primary_color)
        args += ["-i", str(grad)]
        z, x, y = _motion_expr("zoom_in" if bg.motion != "none" else "none", frames)
        filters.append(
            f"[0:v]scale={W * 2}:{H * 2},zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s={W}x{H}:fps={fps}{look_chain},"
            f"trim=duration={_fmt(dur)},format=rgba[bg]"
        )

    last = "bg"
    n_in = 1

    # ---- efekty sceny i "połówki" przejść montażysty (rozmycie ruchu, glitch)
    fx = _scene_fx(scene, index, sb, W, H, fps)
    if fx:
        filters.append(f"[bg]{fx},format=rgba[bgfx]")
        last = "bgfx"

    # ---- przyciemnienie
    if scene.dim > 0.01:
        dim = make_dim_overlay((W, H), scene.dim, workdir / f"{tag}_dim.png")
        args += ["-loop", "1", "-framerate", str(fps), "-t", _fmt(dur), "-i", str(dim)]
        filters.append(f"[{last}][{n_in}:v]overlay=0:0:format=auto[d0]")
        last, n_in = "d0", n_in + 1

    # ---- teksty
    for k, ov in enumerate(scene.texts):
        start = ov.start
        end = min(ov.end if ov.end is not None else dur, dur)
        fade_out = end < dur - 0.05
        lbl = f"t{k}"
        if ov.animation in ("pop", "typewriter"):
            blank = workdir / f"{tag}_blank.png"
            if not blank.exists():
                Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
            anim = _anim_frames(ov, brand, (W, H), fps, workdir, f"{tag}_{k}")
            final = workdir / f"{tag}_{k}_final.png"
            text_layer(ov.text, ov.style, brand, (W, H), ov.position).save(final)
            used = sum(d for _, d in anim)
            entries: list[tuple[Path, float]] = []
            if start > 0:
                entries.append((blank, start))
            entries += anim
            entries.append((final, max(0.04, end - start - used)))
            if end < dur:
                entries.append((blank, dur - end))
            cc = _write_concat(entries, workdir / f"{tag}_{k}.ffconcat")
            args += ["-f", "concat", "-safe", "0", "-i", str(cc)]
            chain = f"[{n_in}:v]fps={fps},format=rgba"
            if fade_out:
                chain += f",fade=t=out:st={_fmt(end - 0.25)}:d=0.25:alpha=1"
            filters.append(chain + f"[{lbl}]")
            filters.append(f"[{last}][{lbl}]overlay=0:0:format=auto:eof_action=pass[o{k}]")
        else:
            png = workdir / f"{tag}_{k}.png"
            text_layer(ov.text, ov.style, brand, (W, H), ov.position).save(png)
            args += ["-loop", "1", "-framerate", str(fps), "-t", _fmt(dur), "-i", str(png)]
            chain = f"[{n_in}:v]format=rgba"
            if ov.animation != "none":
                chain += f",fade=t=in:st={_fmt(start)}:d=0.3:alpha=1"
            if fade_out:
                chain += f",fade=t=out:st={_fmt(end - 0.25)}:d=0.25:alpha=1"
            filters.append(chain + f"[{lbl}]")
            y_expr = "0"
            if ov.animation == "slide_up":
                y_expr = f"'110*pow(max(0,1-(t-{_fmt(start)})/0.5),3)'"
            enable = f"between(t,{_fmt(start)},{_fmt(end)})"
            filters.append(f"[{last}][{lbl}]overlay=x=0:y={y_expr}:format=auto:enable='{enable}'[o{k}]")
        last, n_in = f"o{k}", n_in + 1

    tail = ""
    if "flash_in" in scene.effects:
        tail = ",fade=t=in:st=0:d=0.22:color=white"
    filters.append(f"[{last}]setsar=1,format=yuv420p{tail}[vout]")
    ffmpeg.run(
        [
            *args,
            *ffmpeg.filter_complex_args(";".join(filters), workdir / f"{tag}.graph"),
            "-map", "[vout]",
            "-t", _fmt(dur),
            "-r", str(fps),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "15", "-pix_fmt", "yuv420p",
            "-an",
            str(out),
        ]
    )
    return out


# --------------------------------------------------------------------------- montaż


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


def _subtitle_track(sb: Storyboard, brand: BrandKit, workdir: Path, total: float) -> Path | None:
    if not sb.subtitles:
        return None
    entries = build_track(sb, brand, workdir, total)
    return _write_concat(entries, workdir / "subs.ffconcat")


def _logo_layer(logo: Path, size: tuple[int, int], workdir: Path) -> Path:
    W, H = size
    sa = safe_area(W, H)
    img = Image.open(logo).convert("RGBA")
    target_w = int(W * 0.15)
    ratio = target_w / img.width
    img = img.resize((target_w, max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
    if img.height > H * 0.08:
        r = (H * 0.08) / img.height
        img = img.resize((max(1, int(img.width * r)), max(1, int(img.height * r))), Image.Resampling.LANCZOS)
    a = img.getchannel("A").point(lambda v: int(v * 0.85))
    img.putalpha(a)
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    layer.alpha_composite(img, (sa.left, int(sa.top * 0.45)))
    dest = workdir / "logo_layer.png"
    layer.save(dest)
    return dest


XFADE_MAP = {
    "whip_left": "slideleft", "whip_right": "slideright", "whip_up": "slideup", "whip_down": "slidedown",
    "flash": "fadewhite", "glitch": "pixelize", "leak": "fade", "dip": "fadeblack",
}


def xfade_name(tr: str) -> str:
    return XFADE_MAP.get(tr, tr)


def make_light_leak(size: tuple[int, int], brand: BrandKit, dest: Path) -> Path:
    """Ciepły "wyciek światła" jak na kliszy: rozmyte plamy pomarańczu, różu i akcentu marki.

    Obraz jest 1,6x szerszy od kadru i wygasa do przezroczystości na brzegach - przesuwany po kadrze
    nie pokazuje krawędzi.
    """
    w, h = size
    lw = int(w * 1.6)
    sw, sh = lw // 4, h // 4
    img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    blobs = [((255, 140, 40), 0.32, 0.38, 0.17, 150), ((255, 70, 100), 0.55, 0.2, 0.14, 120),
             ((*hex_to_rgb(brand.accent_color),), 0.68, 0.66, 0.13, 105), ((255, 215, 150), 0.45, 0.78, 0.12, 135)]
    for col, cx, cy, r, a in blobs:
        rr = r * sw
        d.ellipse((cx * sw - rr, cy * sh - rr * 2.2, cx * sw + rr, cy * sh + rr * 2.2), fill=(*col, a))
    img = img.filter(ImageFilter.GaussianBlur(sw // 12))
    # wygaszenie alfy ku brzegom (bez twardych krawędzi)
    mask = Image.new("L", (sw, 1))
    mp = mask.load()
    for x in range(sw):
        u = x / (sw - 1)
        mp[x, 0] = int(255 * min(1.0, u / 0.22, (1 - u) / 0.22))
    mask = mask.resize((sw, sh))
    alpha = Image.composite(img.getchannel("A"), Image.new("L", (sw, sh), 0), mask)
    img.putalpha(alpha)
    img.resize((lw, h), Image.Resampling.BICUBIC).save(dest)
    return dest


# przejście -> efekt dźwiękowy (automatyczny sound design)
TRANSITION_SFX: dict[str, tuple[str, float]] = {
    "whip_left": ("whoosh", 0.75), "whip_right": ("whoosh", 0.75), "whip_up": ("whoosh", 0.75), "whip_down": ("whoosh", 0.75),
    "flash": ("hit", 0.6), "punch": ("impact", 0.7), "glitch": ("glitch", 0.55), "leak": ("swell", 0.45), "dip": ("swell", 0.4),
    "slideleft": ("whoosh", 0.4), "slideright": ("whoosh", 0.4), "slideup": ("whoosh", 0.4), "slidedown": ("whoosh", 0.4),
    "smoothleft": ("whoosh", 0.35), "smoothright": ("whoosh", 0.35), "zoomin": ("whoosh", 0.4),
}
EFFECT_SFX: dict[str, tuple[str, float]] = {"shake": ("impact", 0.6), "punch_in": ("hit", 0.45), "glitch_in": ("glitch", 0.45)}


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
                if e in EFFECT_SFX and not (i > 0 and sb.transition_into(i) in ("punch", "glitch")):
                    cues.append((EFFECT_SFX[e][0], starts[i] + 0.02, EFFECT_SFX[e][1]))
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


def render_storyboard(
    sb: Storyboard,
    brand: BrandKit,
    resolve: AssetResolver,
    out_path: Path,
    workdir: Path,
    logo_path: Path | None = None,
    progress: Callable[[str], None] | None = None,
) -> RenderResult:
    ffmpeg.require_ffmpeg()
    workdir.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    W, H = sb.size
    fps = sb.fps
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

    segments = []
    scene_audio: list[tuple[int, Path]] = []
    for i, sc in enumerate(sb.scenes):
        say(f"Renderuję scenę {i + 1}/{len(sb.scenes)}")
        segments.append(render_scene(sc, i, sb, brand, resolve, workdir))
        wav = render_scene_audio(sc, i, sb, resolve, workdir)
        if wav:
            scene_audio.append((i, wav))

    total = sb.total_duration
    starts = sb.scene_starts()
    args: list[str] = []
    for seg in segments:
        args += ["-i", str(seg)]
    n_in = len(segments)
    f: list[str] = []

    # każde cięcie osobno: twarde (concat) albo przejście (xfade) o własnej długości
    for i in range(len(segments)):
        f.append(f"[{i}:v]setsar=1,settb=AVTB[sg{i}]")
    prev = "sg0"
    for i in range(1, len(segments)):
        tr, td = sb.transition_into(i), sb.cut_duration(i)
        lbl = f"x{i}"
        if td <= 0:
            f.append(f"[{prev}][sg{i}]concat=n=2:v=1:a=0,settb=AVTB[{lbl}]")
        else:
            f.append(
                f"[{prev}][sg{i}]xfade=transition={xfade_name(tr)}:duration={_fmt(td)}:offset={_fmt(starts[i])},settb=AVTB[{lbl}]"
            )
        prev = lbl
    f.append(f"[{prev}]null[vx]")
    last = "vx"

    # "wyciek światła" na przejściach typu leak
    leaks = [i for i in range(1, len(segments)) if sb.transition_into(i) == "leak"]
    if leaks:
        leak_png = make_light_leak((W, H), brand, workdir / "leak.png")
        for k, i in enumerate(leaks):
            win = max(0.7, sb.cut_duration(i) + 0.5)
            st = max(0.0, sb.cut_times()[i - 1] - win / 2)
            args += ["-loop", "1", "-framerate", str(fps), "-t", _fmt(win), "-i", str(leak_png)]
            f.append(
                f"[{n_in}:v]format=rgba,fade=t=in:st=0:d={_fmt(win * 0.45)}:alpha=1,"
                f"fade=t=out:st={_fmt(win * 0.55)}:d={_fmt(win * 0.45)}:alpha=1,setpts=PTS+{_fmt(st)}/TB[lk{k}]"
            )
            # obraz 1,6x szerszy od kadru przejeżdża z lewej na prawą
            f.append(
                f"[{last}][lk{k}]overlay=x='-0.6*W+0.6*W*(t-{_fmt(st)})/{_fmt(win)}':y=0:format=auto:eof_action=pass[vk{k}]"
            )
            last, n_in = f"vk{k}", n_in + 1
        if sb.letterbox:  # pasy kinowe zawsze na wierzchu
            bar = int(H * 0.075)
            f.append(f"[{last}]drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill[vlb]")
            last = "vlb"

    if sb.grain > 0:
        f.append(f"[{last}]noise=alls={int(5 + sb.grain * 20)}:allf=t+u[vg]")
        last = "vg"

    subs = _subtitle_track(sb, brand, workdir, total)
    if subs:
        args += ["-f", "concat", "-safe", "0", "-i", str(subs)]
        f.append(f"[{n_in}:v]fps={fps},format=rgba[subs]")
        f.append(f"[{last}][subs]overlay=0:0:format=auto:eof_action=pass[vs]")
        last, n_in = "vs", n_in + 1

    use_logo = brand.watermark if sb.watermark is None else sb.watermark
    if use_logo and logo_path and logo_path.exists():
        layer = _logo_layer(logo_path, (W, H), workdir)
        args += ["-loop", "1", "-framerate", str(fps), "-t", _fmt(total), "-i", str(layer)]
        f.append(f"[{last}][{n_in}:v]overlay=0:0:format=auto[vl]")
        last, n_in = "vl", n_in + 1

    if sb.progress_bar:
        r, g, b = hex_to_rgb(brand.primary_color)
        bar_h = max(6, H // 200)
        args += ["-f", "lavfi", "-t", _fmt(total), "-i", f"color=c=0x{r:02x}{g:02x}{b:02x}:s={W}x{bar_h}:r={fps}"]
        f.append(f"[{last}]drawbox=x=0:y=0:w=iw:h={bar_h}:color=white@0.28:t=fill[pb0]")
        f.append(f"[pb0][{n_in}:v]overlay=x='-w+w*t/{_fmt(total)}':y=0:format=auto[pb]")
        last, n_in = "pb", n_in + 1
    f.append(f"[{last}]format=yuv420p[vout]")

    # ---- audio
    say("Miksuję audio")
    music_lbl = vo_lbl = None
    if sb.music:
        m = resolve(sb.music.asset_id)
        if m.kind not in ("audio", "video"):
            raise RenderError("Muzyka musi być plikiem audio")
        args += ["-stream_loop", "-1", "-ss", _fmt(sb.music.start), "-i", str(m.path)]
        fo = max(0.0, total - 1.6)
        f.append(
            f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:{_fmt(total)},asetpts=PTS-STARTPTS,"
            f"afade=t=in:d=0.5,afade=t=out:st={_fmt(fo)}:d=1.5,volume={_fmt(sb.music.volume * 0.35)}[mus]"
        )
        music_lbl, n_in = "mus", n_in + 1
    if sb.voiceover:
        v = resolve(sb.voiceover.asset_id)
        if v.kind not in ("audio", "video"):
            raise RenderError("Lektor musi być plikiem audio")
        args += ["-ss", _fmt(sb.voiceover.start), "-i", str(v.path)]
        f.append(
            f"[{n_in}:a]aformat=sample_rates=48000:channel_layouts=stereo,apad,atrim=0:{_fmt(total)},"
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
        f.append("[mus][vo1]sidechaincompress=threshold=0.02:ratio=10:attack=15:release=350[duck]")
        f.append("[duck][vo2]amix=inputs=2:normalize=0:duration=first[premix]")
    elif music_lbl:
        f.append("[mus]anull[premix]")
    elif voice_lbl:
        f.append(f"[{voice_lbl}]anull[premix]")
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
        f.append(
            "[premix]" + "".join(f"[{x}]" for x in sfx_lbls)
            + f"amix=inputs={len(sfx_lbls) + 1}:normalize=0:duration=first,alimiter=limit=0.95[aout]"
        )
    else:
        f.append("[premix]alimiter=limit=0.95[aout]")

    say("Kodowanie końcowe")
    ffmpeg.run(
        [
            *args,
            *ffmpeg.filter_complex_args(";".join(f), workdir / "assemble.graph"),
            "-map", "[vout]", "-map", "[aout]",
            "-t", _fmt(total),
            "-r", str(fps),
            "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "19",
            "-maxrate", "14M", "-bufsize", "28M", "-g", str(fps * 2), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(out_path),
        ]
    )

    # ---- okładka
    if sb.cover_time is not None:
        cover_t = min(max(0.0, sb.cover_time), max(0.0, total - 0.05))
    else:
        first = sb.scenes[0]
        text_in = min((t.start for t in first.texts), default=0.0)
        cover_t = min(starts[0] + text_in + 0.9, first.duration - 0.1)
    cover = out_path.with_suffix(".jpg")
    ffmpeg.extract_frame(out_path, cover_t, cover)

    info = ffmpeg.probe(out_path)
    if not info.has_video:
        raise RenderError("Wynikowy plik nie zawiera wideo")
    return RenderResult(video=out_path, cover=cover, duration=info.duration or total, width=W, height=H)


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
