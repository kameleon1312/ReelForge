"""Tworzenie i renderowanie treści (rolki, filmy sprzedażowe, posty, karuzele, relacje)."""

from __future__ import annotations

import copy
import shutil
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Callable

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..brand import load_brand
from ..config import get_settings
from ..db import Asset, ContentItem, ContentKind, ContentStatus, session_scope, utcnow
from ..render.graphics import GraphicSpec, contact_sheet_images, render_graphics
from ..render.storyboard import Storyboard
from ..render.video import contact_sheet, render_storyboard
from ..storage import abs_media, rel_media, slugify
from .assets import AssetError, image_resolver, logo_path, resolver

VIDEO_KINDS = {"reel", "sales_video"}
GRAPHIC_KINDS = {"post", "carousel"}

_render_lock = threading.Semaphore(2)  # max 2 równoległe rendery


class ContentError(ValueError):
    pass


def format_validation(exc: ValidationError) -> str:
    parts = []
    for e in exc.errors()[:8]:
        loc = ".".join(str(x) for x in e.get("loc", ()))
        parts.append(f"{loc}: {e.get('msg')}" if loc else str(e.get("msg")))
    return "; ".join(parts)


def spec_type(kind: str, spec: dict[str, Any]) -> str:
    """'video' albo 'graphic' (relacja może być jednym i drugim)."""
    if kind in VIDEO_KINDS:
        return "video"
    if kind in GRAPHIC_KINDS:
        return "graphic"
    if kind == "story":
        return "video" if "scenes" in spec else "graphic"
    return "none"


def validate_spec(kind: str, spec: dict[str, Any]) -> dict[str, Any]:
    st = spec_type(kind, spec)
    try:
        if st == "video":
            sb = Storyboard.model_validate(spec)
            if kind == "story" and sb.format != "9:16":
                raise ContentError("Relacje muszą mieć format 9:16")
            if sb.total_duration < 3:
                raise ContentError("Wideo musi trwać co najmniej 3 sekundy")
            return sb.model_dump(mode="json")
        if st == "graphic":
            gs = GraphicSpec.model_validate(spec)
            if kind == "post" and len(gs.slides) != 1:
                raise ContentError("Post ma dokładnie 1 grafikę - dla wielu użyj karuzeli")
            if kind == "carousel" and not 2 <= len(gs.slides) <= 10:
                raise ContentError("Karuzela musi mieć 2-10 slajdów")
            if kind == "story" and gs.format != "9:16":
                gs.format = "9:16"
            if kind == "story" and len(gs.slides) != 1:
                raise ContentError("Relacja graficzna ma dokładnie 1 slajd")
            return gs.model_dump(mode="json")
    except ValidationError as exc:
        raise ContentError(format_validation(exc)) from exc
    if kind == "idea":
        return spec
    raise ContentError(f"Nieznany typ treści: {kind}")


def check_assets(s: Session, kind: str, spec: dict[str, Any]) -> None:
    r = resolver(s)
    ids: set[str] = set()
    if spec_type(kind, spec) == "video":
        ids = Storyboard.model_validate(spec).asset_ids()
    elif spec_type(kind, spec) == "graphic":
        ids = {sl.image_asset_id for sl in GraphicSpec.model_validate(spec).slides if sl.image_asset_id}
    for aid in ids:
        r(aid)


def heal_spec(s: Session, spec: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Projekt wideo po usunięciu plików z biblioteki: brakujące tło -> gradient, brakująca ścieżka -> cisza.

    Zwraca (scenariusz, lista zmian po polsku). Oryginał nie jest modyfikowany."""
    spec = copy.deepcopy(spec)
    notes: list[str] = []

    def missing(aid: Any) -> bool:
        return bool(aid) and s.get(Asset, aid) is None

    gone = []
    for i, sc in enumerate(spec.get("scenes") or []):
        bg = sc.get("background") or {}
        if missing(bg.get("asset_id")):
            sc["background"] = {"type": "gradient"}
            gone.append(str(i + 1))
    if gone:
        notes.append(f"Usunięto z biblioteki ujęcie ze sceny {', '.join(gone)} - wstaw tam inne")
    for key, label in (("music", "muzykę"), ("voiceover", "lektora")):
        if missing((spec.get(key) or {}).get("asset_id")):
            spec[key] = None
            notes.append(f"Usunięto z biblioteki {label} - wybierz w zakładce Audio")
    return spec, notes


def create(
    s: Session,
    kind: str,
    title: str,
    spec: dict[str, Any] | None = None,
    brief: str = "",
    created_by: str = "user",
    captions: dict[str, str] | None = None,
    hashtags: list[str] | None = None,
) -> ContentItem:
    try:
        ContentKind(kind)
    except ValueError as exc:
        raise ContentError(f"Nieznany typ treści: {kind}") from exc
    clean = validate_spec(kind, spec or {}) if kind != "idea" else (spec or {})
    if kind != "idea":
        try:
            check_assets(s, kind, clean)
        except AssetError as exc:
            raise ContentError(str(exc)) from exc
    item = ContentItem(
        kind=kind,
        title=title.strip()[:255] or "Bez tytułu",
        spec=clean,
        brief=brief,
        status=ContentStatus.idea.value if kind == "idea" else ContentStatus.rendering.value,
        created_by=created_by,
        captions=captions or {},
        hashtags=hashtags or [],
    )
    s.add(item)
    s.flush()
    return item


def update_spec(s: Session, item: ContentItem, spec: dict[str, Any]) -> None:
    clean = validate_spec(item.kind, spec)
    try:
        check_assets(s, item.kind, clean)
    except AssetError as exc:
        raise ContentError(str(exc)) from exc
    item.spec = clean
    item.status = ContentStatus.rendering.value


def render(content_id: str, progress: Callable[[str], None] | None = None) -> ContentItem:
    """Renderuje treść synchronicznie i zapisuje wynik w bazie."""
    settings = get_settings()
    with _render_lock:
        with session_scope() as s:
            item = s.get(ContentItem, content_id)
            if item is None:
                raise ContentError(f"Brak treści {content_id}")
            item.status = ContentStatus.rendering.value
            item.error = ""
            kind, spec, title = item.kind, dict(item.spec), item.title
            brand = load_brand(s)
            logo = logo_path(s, brand)

        stamp = time.strftime("%Y%m%d-%H%M%S")
        out_dir = settings.output_dir / content_id
        work = settings.work_dir / f"{content_id}-{stamp}"
        try:
            with session_scope() as s:
                st = spec_type(kind, spec)
                if st == "video":
                    sb = Storyboard.model_validate(spec)
                    out = out_dir / f"{slugify(title, 40)}-{stamp}.mp4"
                    res = render_storyboard(sb, brand, resolver(s), out, work, logo_path=logo, progress=progress)
                    outputs, cover, duration = [rel_media(res.video)], rel_media(res.cover), res.duration
                elif st == "graphic":
                    gs = GraphicSpec.model_validate(spec)
                    if kind == "story":
                        gs.format = "9:16"
                    paths = render_graphics(gs, brand, image_resolver(s), out_dir / stamp, logo)
                    outputs, cover, duration = [rel_media(p) for p in paths], rel_media(paths[0]), None
                else:
                    raise ContentError("Ten typ treści nie wymaga renderu")
        except Exception as exc:  # noqa: BLE001 - zapisujemy każdy błąd renderu
            with session_scope() as s:
                item = s.get(ContentItem, content_id)
                if item is not None:
                    item.status = ContentStatus.failed.value
                    item.error = str(exc)[:4000]
            shutil.rmtree(work, ignore_errors=True)
            raise
        shutil.rmtree(work, ignore_errors=True)

        with session_scope() as s:
            item = s.get(ContentItem, content_id)
            assert item is not None
            old = list(item.outputs or []) + ([item.cover] if item.cover else [])
            item.outputs = outputs
            item.cover = cover
            item.duration = duration
            item.status = ContentStatus.ready.value
            item.updated_at = utcnow()
            _cleanup_old(old, set(outputs) | {cover})
            s.flush()
            s.expunge(item)
            return item


def render_async(content_id: str) -> threading.Thread:
    def run() -> None:
        try:
            render(content_id)
        except Exception:  # noqa: BLE001 - błąd zapisany w bazie
            pass

    t = threading.Thread(target=run, name=f"render-{content_id}", daemon=True)
    t.start()
    return t


def _cleanup_old(old: list[str], keep: set[str]) -> None:
    for rel in old:
        if rel and rel not in keep:
            try:
                p = abs_media(rel)
                p.unlink(missing_ok=True)
                if p.parent.is_dir() and not any(p.parent.iterdir()) and p.parent.name != "output":
                    p.parent.rmdir()
            except (OSError, ValueError):
                pass


def preview_sheet(item: ContentItem) -> Path | None:
    """Podgląd do oceny przez agenta: kilka klatek wideo lub miniatury slajdów."""
    if not item.outputs:
        return None
    first = abs_media(item.outputs[0])
    dest = get_settings().work_dir / f"preview_{item.id}.jpg"
    if first.suffix == ".mp4":
        return contact_sheet(first, item.duration or 5, dest, frames=5, width=240)
    return contact_sheet_images([abs_media(r) for r in item.outputs], dest, height=420)


def duplicate(s: Session, item: ContentItem) -> ContentItem:
    copy = ContentItem(
        kind=item.kind,
        title=f"{item.title} (kopia)"[:255],
        spec=dict(item.spec),
        brief=item.brief,
        captions=dict(item.captions or {}),
        hashtags=list(item.hashtags or []),
        status=ContentStatus.rendering.value if item.kind != "idea" else ContentStatus.idea.value,
    )
    s.add(copy)
    s.flush()
    return copy


def recover_stuck(minutes: int = 30) -> int:
    """Render przerwany zamknięciem programu: treść wraca do stanu, z którego można ją wyrenderować lub usunąć."""
    limit = utcnow() - timedelta(minutes=minutes)
    with session_scope() as s:
        stuck = s.scalars(select(ContentItem).where(ContentItem.status == ContentStatus.rendering.value, ContentItem.updated_at < limit)).all()
        for c in stuck:
            c.status = ContentStatus.failed.value
            c.error = "Render został przerwany (np. zamknięciem programu) - kliknij „Renderuj” ponownie"
        return len(stuck)


def blocked_delete(item: ContentItem) -> str:
    """Powód, dla którego treści nie można teraz usunąć (pusty = można)."""
    if any(p.status in ("publishing", "processing") for p in item.publications):
        return f"„{item.title}” jest właśnie publikowana"
    if item.status == ContentStatus.rendering.value:
        return f"„{item.title}” jest właśnie renderowana"
    return ""


def delete(s: Session, item: ContentItem) -> None:
    out_dir = get_settings().output_dir / item.id
    shutil.rmtree(out_dir, ignore_errors=True)
    s.delete(item)
