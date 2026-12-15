"""Biblioteka zasobów: import plików, miniatury, rozwiązywanie ID dla renderera."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..brand import BrandKit, load_brand, save_brand
from ..config import get_settings
from ..db import Asset, ContentItem, new_id
from ..render import ffmpeg
from ..render.video import ResolvedAsset
from ..storage import abs_media, guess_mime, rel_media, safe_filename

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}
MAX_UPLOAD_MB = 1024


class AssetError(ValueError):
    pass


def detect_kind(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in IMAGE_EXT:
        return "image"
    if ext in VIDEO_EXT:
        return "video"
    if ext in AUDIO_EXT:
        return "audio"
    raise AssetError(f"Nieobsługiwany typ pliku: {ext or filename}. Obrazy: JPG/PNG/WEBP, wideo: MP4/MOV, audio: MP3/WAV/M4A.")


def thumb_path(asset_id: str) -> Path:
    return get_settings().assets_dir / "thumbs" / f"{asset_id}.jpg"


def ingest(s: Session, src: Path, original_name: str, description: str = "", tags: list[str] | None = None, is_logo: bool = False) -> Asset:
    kind = detect_kind(original_name)
    size = src.stat().st_size
    if size > MAX_UPLOAD_MB * 1024 * 1024:
        raise AssetError(f"Plik jest za duży (max {MAX_UPLOAD_MB} MB)")
    aid = new_id()
    dest_dir = get_settings().assets_dir / kind
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"{aid}_{safe_filename(original_name)}"

    width = height = None
    duration = None
    if kind == "image":
        try:
            with Image.open(src) as raw:
                rotated = raw.getexif().get(0x0112, 1) not in (0, 1)
                im = ImageOps.exif_transpose(raw)
                width, height = im.size
                # normalizacja: obrót wg EXIF, GIF/WEBP/BMP i nietypowe tryby -> PNG/JPEG
                if rotated or src.suffix.lower() in (".gif", ".webp", ".bmp") or im.mode not in ("RGB", "RGBA", "L"):
                    has_alpha = im.mode in ("RGBA", "LA", "P", "PA")
                    dest = dest.with_suffix(".png" if has_alpha or is_logo else ".jpg")
                    im.convert("RGBA" if has_alpha or is_logo else "RGB").save(dest, quality=95)
                else:
                    shutil.copyfile(src, dest)
        except (OSError, Image.DecompressionBombError) as exc:
            raise AssetError(f"Nie można otworzyć obrazu: {exc}") from exc
    else:
        shutil.copyfile(src, dest)
        try:
            info = ffmpeg.probe(dest)
        except ffmpeg.RenderError as exc:
            dest.unlink(missing_ok=True)
            raise AssetError(str(exc)) from exc
        if kind == "video" and not info.has_video:
            dest.unlink(missing_ok=True)
            raise AssetError("Plik wideo nie zawiera ścieżki obrazu")
        if kind == "audio" and not info.has_audio:
            dest.unlink(missing_ok=True)
            raise AssetError("Plik audio nie zawiera dźwięku")
        width, height = info.display_size
        duration = info.duration

    asset = Asset(
        id=aid,
        kind=kind,
        filename=original_name[:255],
        path=rel_media(dest),
        mime=guess_mime(dest),
        width=width,
        height=height,
        duration=duration,
        size_bytes=dest.stat().st_size,
        description=description,
        tags=tags or [],
        is_logo=1 if is_logo else 0,
    )
    s.add(asset)
    s.flush()
    make_thumbnail(asset)
    return asset


def make_thumbnail(asset: Asset) -> Path | None:
    tp = thumb_path(asset.id)
    tp.parent.mkdir(parents=True, exist_ok=True)
    src = abs_media(asset.path)
    try:
        if asset.kind == "image":
            with Image.open(src) as im:
                im = ImageOps.exif_transpose(im)
                bg = Image.new("RGB", im.size, (30, 30, 36))
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                    bg.paste(im, mask=im.getchannel("A"))
                else:
                    bg = im.convert("RGB")
                bg.thumbnail((480, 480))
                bg.save(tp, quality=82)
        elif asset.kind == "video":
            at = min(1.0, (asset.duration or 2) / 3)
            ffmpeg.extract_frame(src, at, tp, width=360)
        else:
            return None
    except Exception:  # miniatura nie jest krytyczna
        return None
    return tp


def usage(s: Session, ids: list[str] | set[str]) -> dict[str, list[str]]:
    """Które treści korzystają z zasobów: {id zasobu: [tytuły treści]}."""
    out: dict[str, list[str]] = {}
    if not ids:
        return out
    for title, spec in s.execute(select(ContentItem.title, ContentItem.spec)).all():
        raw = json.dumps(spec or {})
        for aid in ids:
            if f'"{aid}"' in raw:
                out.setdefault(aid, []).append(title or "Bez tytułu")
    return out


def delete_asset(s: Session, asset: Asset) -> None:
    """Usuwa plik z biblioteki razem z miniaturą, analizą i klatkami podglądu."""
    try:
        abs_media(asset.path).unlink(missing_ok=True)
    except OSError as exc:  # Windows nie pozwala usunąć pliku, który jest właśnie odtwarzany albo renderowany
        raise AssetError(f"Plik „{asset.filename}” jest teraz używany (odtwarzanie lub render). Zatrzymaj go i spróbuj ponownie.") from exc
    st = get_settings()
    for p in (thumb_path(asset.id), st.data_dir / "analysis" / f"{asset.id}.json", *(st.work_dir / "frames").glob(f"{asset.id}_*.jpg")):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass  # pliki pomocnicze - nie blokują usunięcia
    brand = load_brand(s)
    if brand.logo_asset_id == asset.id:
        brand.logo_asset_id = ""
        save_brand(s, brand)
    s.delete(asset)


def delete_many(s: Session, ids: list[str]) -> tuple[int, int, list[str]]:
    """Usuwa wiele plików: (ile usunięto, ile bajtów zwolniono, błędy)."""
    n, freed, errors = 0, 0, []
    for aid in dict.fromkeys(ids):
        a = s.get(Asset, aid)
        if a is None:
            continue
        size = a.size_bytes or 0
        try:
            delete_asset(s, a)
        except AssetError as exc:
            errors.append(str(exc))
            continue
        n, freed = n + 1, freed + size
    return n, freed, errors


def resolver(s: Session):  # type: ignore[no-untyped-def]
    def resolve(asset_id: str) -> ResolvedAsset:
        a = s.get(Asset, asset_id)
        if a is None:
            raise AssetError(f"Nie znaleziono zasobu o ID '{asset_id}'")
        p = abs_media(a.path)
        if not p.exists():
            raise AssetError(f"Plik zasobu '{a.filename}' zniknął z dysku")
        return ResolvedAsset(path=p, kind=a.kind, duration=a.duration)

    return resolve


def image_resolver(s: Session):  # type: ignore[no-untyped-def]
    r = resolver(s)

    def resolve(asset_id: str) -> Path:
        ra = r(asset_id)
        if ra.kind == "video":  # klatka z wideo jako zdjęcie
            frame = get_settings().work_dir / f"frame_{asset_id}.jpg"
            if not frame.exists():
                ffmpeg.extract_frame(ra.path, min(1.0, (ra.duration or 2) / 3), frame)
            return frame
        if ra.kind != "image":
            raise AssetError(f"Zasób '{asset_id}' nie jest obrazem")
        return ra.path

    return resolve


def logo_path(s: Session, brand: BrandKit) -> Path | None:
    if not brand.logo_asset_id:
        return None
    a = s.get(Asset, brand.logo_asset_id)
    if a is None or a.kind != "image":
        return None
    p = abs_media(a.path)
    return p if p.exists() else None
