"""Galerie efektów z animowanymi miniaturami, czcionki, zmiana stylu montażu i podgląd filmu z dźwiękiem."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import ValidationError

from ..brand import load_brand
from ..config import get_settings
from ..db import session_scope
from ..render import effects, fonts, transitions, typo
from ..render.looks import LOOK_LABELS
from ..render.sound import SFX_LABELS
from ..render.storyboard import DESIGNER_DURATION, FITS, FORMATS, MOTIONS, SPEED_RAMPS, Storyboard
from ..render.text import POSITIONS, STYLE_NAMES
from ..render.video import render_storyboard
from ..services import content as content_svc
from ..services import editstyles, jobs, showcase
from ..services.assets import logo_path, resolver

STYLE_LABELS = {
    "hook": "Haczyk (paski)", "title": "Tytuł", "body": "Tekst w panelu", "caption": "Napis z obrysem",
    "price": "Cena", "cta": "Przycisk CTA", "badge": "Etykieta", "small": "Mały tekst",
}
POSITION_LABELS = {"top": "Góra", "upper": "Wyżej", "center": "Środek", "lower": "Niżej", "bottom": "Dół"}
FORMAT_LABELS = {"9:16": "Pion 9:16 (rolki, TikTok)", "4:5": "Pion 4:5 (feed)", "1:1": "Kwadrat 1:1", "16:9": "Poziom 16:9 (YouTube)"}
PREVIEW_KEEP = 24  # tyle ostatnich podglądów trzymamy na dysku


def options() -> dict[str, Any]:
    """Wszystkie możliwości edytora w jednym miejscu (klucz, nazwa, grupa)."""
    return {
        "styles": [[k, STYLE_LABELS.get(k, k)] for k in STYLE_NAMES],
        "roles": {k: {"font": r.font, "upper": r.upper, "effect": r.effect, "box": r.box, "align": r.align} for k, r in typo.ROLES.items()},
        "positions": [[k, POSITION_LABELS[k]] for k in POSITIONS],
        "formats": [[k, FORMAT_LABELS[k]] for k in FORMATS],
        "transitions": [[t["key"], t["label"], t["group"], t["duration"]] for t in transitions.options()],
        "designerDur": DESIGNER_DURATION,
        "transitionGroups": list(transitions.GROUPS.items()),
        "effects": [[e["key"], e["label"], e["group"]] for e in effects.options()],
        "effectGroups": list(effects.GROUPS.items()),
        "looks": list(LOOK_LABELS.items()),
        "motions": list(MOTIONS.items()),
        "fits": list(FITS.items()),
        "ramps": list(SPEED_RAMPS.items()),
        "presets": {k: {"label": p["label"], **typo.preset_fields(k)} for k, p in typo.PRESETS.items()},
        "animations": list(typo.TEXT_ANIMATIONS.items()),
        "outs": list(typo.TEXT_OUTS.items()),
        "loops": list(typo.TEXT_LOOPS.items()),
        "textEffects": list(typo.TEXT_EFFECTS.items()),
        "boxes": list(typo.TEXT_BOXES.items()),
        "subStyles": [[k, v["label"]] for k, v in typo.SUBTITLE_STYLES.items()],
        "sfx": list(SFX_LABELS.items()),
        "fonts": fonts.options(system=False),
        "editStyles": editstyles.options(),
    }


def register(app: FastAPI) -> None:
    @app.get("/api/showcase/{kind}/{key}")
    def showcase_thumb(kind: str, key: str) -> FileResponse:
        try:
            p = showcase.thumbnail(kind, key)
        except KeyError:
            raise HTTPException(404)
        return FileResponse(p, media_type="image/webp", headers={"Cache-Control": "private, max-age=2592000, immutable"})

    # ------------------------------------------------------------------ czcionki

    @app.get("/api/fonts")
    def font_list(system: bool = True) -> JSONResponse:
        return JSONResponse(fonts.options(system=system))

    @app.get("/api/font-sample")
    def font_sample(key: str, text: str = "") -> Response:
        if not fonts.exists(key):
            raise HTTPException(404)
        data = showcase.font_sample(key, (text or "Zażółć gęślą")[:40])
        return Response(data, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @app.post("/api/fonts")
    async def font_upload(file: UploadFile = File(...)) -> JSONResponse:
        with tempfile.NamedTemporaryFile(delete=False, suffix=Path(file.filename or "x.ttf").suffix) as tmp:
            shutil.copyfileobj(file.file, tmp)
            path = Path(tmp.name)
        try:
            if path.stat().st_size > 30 * 1024 * 1024:
                raise ValueError("Plik czcionki jest za duży (max 30 MB)")
            key, label = fonts.install(path, file.filename or "")
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        finally:
            path.unlink(missing_ok=True)
        return JSONResponse({"key": key, "label": label, "category": "Twoje czcionki"})

    @app.post("/api/fonts/delete")
    async def font_delete(request: Request) -> JSONResponse:
        key = str((await request.json()).get("key", ""))
        try:
            ok = fonts.remove(key)
        except OSError:
            return JSONResponse({"error": "Czcionka jest właśnie używana - spróbuj za chwilę"}, status_code=409)
        return JSONResponse({"ok": ok}, status_code=200 if ok else 404)

    # ------------------------------------------------------------------ styl montażu

    @app.post("/api/restyle")
    async def restyle(request: Request) -> JSONResponse:
        body = await request.json()
        key = str(body.get("style", ""))
        if key not in editstyles.EDIT_STYLES:
            return JSONResponse({"error": "Nieznany styl montażu"}, status_code=400)
        try:
            sb = Storyboard.model_validate(body.get("spec") or {})
            spec = editstyles.restyle(sb.model_dump(mode="json"), key, seed=int(body.get("seed", 1) or 1))
            Storyboard.model_validate(spec)
        except ValidationError as exc:
            return JSONResponse({"error": content_svc.format_validation(exc)}, status_code=422)
        return JSONResponse({"spec": spec, "label": editstyles.EDIT_STYLES[key].label})

    # ------------------------------------------------------------------ podgląd z dźwiękiem

    def _preview_dir() -> Path:
        return get_settings().work_dir / "preview"

    @app.post("/api/preview-video")
    async def preview_video(request: Request) -> JSONResponse:
        """Szybki render całego filmu w małej rozdzielczości: ten sam obraz i dźwięk co w gotowym pliku."""
        body = await request.json()
        try:
            sb = Storyboard.model_validate(body.get("spec") or {})
        except ValidationError as exc:
            return JSONResponse({"error": content_svc.format_validation(exc)}, status_code=422)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                brand = load_brand(s)
                digest = hashlib.sha1(json.dumps([sb.model_dump(mode="json"), brand.model_dump()], sort_keys=True).encode()).hexdigest()[:16]
                d = _preview_dir()
                out = d / f"{digest}.mp4"
                if not out.exists():
                    tmp = d / f"{digest}-work"
                    try:
                        render_storyboard(sb, brand, resolver(s), tmp / "out.mp4", tmp / "w", logo_path(s, brand), progress, draft=True)
                        (tmp / "out.mp4").replace(out)
                    finally:
                        shutil.rmtree(tmp, ignore_errors=True)
                    old = sorted(d.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[PREVIEW_KEEP:]
                    for p in old:
                        try:
                            p.unlink()
                        except OSError:
                            pass  # plik jest właśnie odtwarzany
                return {"url": f"/api/preview-video/{digest}.mp4", "duration": sb.total_duration, "message": "Podgląd gotowy"}

        job = await asyncio.to_thread(jobs.start, "preview", work)
        return JSONResponse(job.as_dict())

    @app.get("/api/preview-video/{name}")
    def preview_file(name: str) -> FileResponse:
        p = _preview_dir() / Path(name).name
        if p.suffix != ".mp4" or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, media_type="video/mp4")
