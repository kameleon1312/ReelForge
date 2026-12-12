"""Edytor wideo (oś czasu), podgląd klatek i narzędzia AI studia: lektor, napisy, cisza, rytm."""

from __future__ import annotations

import asyncio
import io
import json
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from PIL import Image
from pydantic import ValidationError
from sqlalchemy import select

from ..brand import load_brand
from ..config import get_settings
from ..db import Asset, ContentItem, session_scope
from ..render import ffmpeg
from ..render.looks import LOOK_LABELS
from ..render.preview import render_frame
from ..render.storyboard import FORMATS, Storyboard
from ..render.text import POSITIONS, STYLE_NAMES
from ..services import content as content_svc
from ..services import jobs, speech, voice
from ..services.assets import AssetError, logo_path
from ..storage import abs_media

STYLE_LABELS = {
    "hook": "Haczyk (paski)", "title": "Tytuł", "body": "Tekst w panelu", "caption": "Napis z obrysem",
    "price": "Cena", "cta": "Przycisk CTA", "badge": "Etykieta", "small": "Mały tekst",
}
POSITION_LABELS = {"top": "Góra", "upper": "Wyżej", "center": "Środek", "lower": "Niżej", "bottom": "Dół"}
ANIMATION_LABELS = {"pop": "Wyskok", "slide_up": "Wjazd z dołu", "fade": "Pojawienie", "typewriter": "Maszyna do pisania", "none": "Brak"}
MOTION_LABELS = {
    "zoom_in": "Przybliżenie", "zoom_out": "Oddalenie", "pan_left": "W lewo", "pan_right": "W prawo",
    "pan_up": "W górę", "pan_down": "W dół", "none": "Bez ruchu",
}
TRANSITION_LABELS = {
    "cut": "Cięcie (twarde)", "punch": "Cięcie z uderzeniem", "whip_left": "Whip pan w lewo", "whip_right": "Whip pan w prawo",
    "whip_up": "Whip pan w górę", "whip_down": "Whip pan w dół", "flash": "Błysk", "glitch": "Glitch", "leak": "Light leak",
    "dip": "Przez czerń (miękko)", "fade": "Przenikanie", "dissolve": "Rozpuszczenie", "fadeblack": "Przez czerń",
    "fadewhite": "Przez biel", "slideleft": "Przesunięcie w lewo", "slideright": "Przesunięcie w prawo",
    "slideup": "Przesunięcie w górę", "slidedown": "Przesunięcie w dół", "smoothleft": "Płynne w lewo",
    "smoothright": "Płynne w prawo", "wipeleft": "Wycieranie", "circleopen": "Koło", "radial": "Radialne",
    "zoomin": "Zoom", "pixelize": "Pikselizacja", "hblur": "Rozmycie", "none": "Brak (cięcie)",
}
EFFECT_LABELS = {"punch_in": "Uderzenie zoomu", "shake": "Wstrząs", "flash_in": "Błysk na wejściu", "glitch_in": "Glitch na wejściu",
                 "zoom_drift": "Powolny najazd", "blur_in": "Wyostrzenie"}
RAMP_LABELS = {"none": "Bez rampy", "fast_slow": "Szybko → zwolnienie", "slow_fast": "Zwolnienie → szybko", "slow_middle": "Zwolnienie w środku"}
FIT_LABELS = {"cover": "Wypełnij kadr", "contain_blur": "Całość na rozmytym tle", "contain": "Całość z pasami"}
SUB_STYLE_LABELS = {"karaoke": "Karaoke (podświetlane słowo)", "bold": "Bold (duże słowa)", "classic": "Klasyczne"}


def _asset_json(a: Asset) -> dict[str, Any]:
    return {
        "id": a.id, "kind": a.kind, "name": a.filename, "duration": round(a.duration, 2) if a.duration else None,
        "width": a.width, "height": a.height, "thumb": f"/thumb/{a.id}" if a.kind != "audio" else "",
        "url": f"/media/{a.path}", "description": a.description or "",
    }


def _frame_resolver(s: Any) -> Callable[[str, float], Image.Image | None]:
    cache = get_settings().work_dir / "frames"
    cache.mkdir(parents=True, exist_ok=True)

    def frame_of(asset_id: str, at: float) -> Image.Image | None:
        a = s.get(Asset, asset_id)
        if a is None:
            return None
        p = abs_media(a.path)
        if not p.exists():
            return None
        if a.kind == "image":
            img = Image.open(p)
            img.load()
            return img
        if a.kind == "video":
            dur = a.duration or 0
            at = at % dur if dur > 0.2 else 0
            f = cache / f"{asset_id}_{at:.1f}.jpg"
            if not f.exists():
                try:
                    ffmpeg.extract_frame(p, at, f, width=1080)
                except ffmpeg.RenderError:
                    return None
            img = Image.open(f)
            img.load()
            img.info["kind"] = "video"
            return img
        return None

    return frame_of


def register(app: FastAPI, render: Callable[..., HTMLResponse], flash: Callable[..., None]) -> None:
    @app.get("/content/{cid}/editor", response_class=HTMLResponse)
    def editor(request: Request, cid: str) -> Response:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            if content_svc.spec_type(c.kind, c.spec) != "video":
                flash(request, "Edytor osi czasu jest dla wideo - grafiki edytujesz w zakładce Scenariusz", "error")
                return RedirectResponse(f"/content/{cid}", status_code=303)
            assets = [_asset_json(a) for a in s.scalars(select(Asset).order_by(Asset.created_at.desc())).all()]
            brand = load_brand(s)
            boot = {
                "id": c.id, "title": c.title, "kind": c.kind, "status": c.status, "spec": c.spec,
                "video": f"/media/{c.outputs[0]}" if c.outputs else "", "assets": assets,
                "brand": {"primary": brand.primary_color, "secondary": brand.secondary_color, "accent": brand.accent_color, "dark": brand.dark_color},
                "options": {
                    "styles": [[k, STYLE_LABELS.get(k, k)] for k in STYLE_NAMES],
                    "positions": [[k, POSITION_LABELS[k]] for k in POSITIONS],
                    "animations": list(ANIMATION_LABELS.items()), "motions": list(MOTION_LABELS.items()),
                    "transitions": list(TRANSITION_LABELS.items()), "fits": list(FIT_LABELS.items()),
                    "effects": list(EFFECT_LABELS.items()), "ramps": list(RAMP_LABELS.items()),
                    "looks": list(LOOK_LABELS.items()), "subStyles": list(SUB_STYLE_LABELS.items()),
                    "voices": voice.voice_options(), "defaultVoice": get_settings().tts_voice,
                    "formats": list(FORMATS),
                },
                "features": {"speech": speech.available(), "tts": voice.available(), "ffmpeg": ffmpeg.available()},
            }
            return render(request, "editor.html", c=c, boot=json.dumps(boot, ensure_ascii=False).replace("</", "<\\/"))

    @app.post("/api/content/{cid}/spec")
    async def save_spec(request: Request, cid: str) -> JSONResponse:
        body = await request.json()
        spec = body.get("spec")
        if not isinstance(spec, dict):
            return JSONResponse({"error": "Brak scenariusza"}, status_code=400)
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            if body.get("title"):
                c.title = str(body["title"]).strip()[:255] or c.title
            try:
                if body.get("render"):
                    content_svc.update_spec(s, c, spec)
                else:  # zapis bez renderu - status bez zmian
                    clean = content_svc.validate_spec(c.kind, spec)
                    content_svc.check_assets(s, c.kind, clean)
                    c.spec = clean
            except (content_svc.ContentError, AssetError) as exc:
                return JSONResponse({"error": str(exc)}, status_code=422)
        if body.get("render"):
            content_svc.render_async(cid)
        return JSONResponse({"ok": True, "rendering": bool(body.get("render"))})

    @app.post("/api/preview-frame")
    async def preview_frame(request: Request) -> Response:
        body = await request.json()
        try:
            sb = Storyboard.model_validate(body.get("spec") or {})
        except ValidationError as exc:
            return JSONResponse({"error": content_svc.format_validation(exc)}, status_code=422)
        scene, t = int(body.get("scene", 0)), float(body.get("t", 0.5))

        def work() -> bytes:
            with session_scope() as s:
                brand = load_brand(s)
                img = render_frame(sb, scene, t, brand, _frame_resolver(s), logo_path(s, brand), width=int(body.get("width", 540)))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=84)
            return buf.getvalue()

        data = await asyncio.to_thread(work)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/api/assets")
    def list_assets_api(kind: str = "") -> JSONResponse:
        with session_scope() as s:
            stmt = select(Asset).order_by(Asset.created_at.desc())
            if kind:
                stmt = stmt.where(Asset.kind == kind)
            return JSONResponse([_asset_json(a) for a in s.scalars(stmt).all()])

    @app.get("/api/jobs/{job_id}")
    def job_status(job_id: str) -> JSONResponse:
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404)
        return JSONResponse(job.as_dict())

    @app.post("/api/tts")
    async def tts(request: Request) -> JSONResponse:
        body = await request.json()
        text = str(body.get("text", "")).strip()
        if not text:
            return JSONResponse({"error": "Wpisz tekst lektora"}, status_code=400)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                a = voice.synthesize(s, text, body.get("voice"), int(body.get("rate", 0) or 0), int(body.get("pitch", 0) or 0), progress)
                return {"asset": _asset_json(a), "message": f"Lektor gotowy ({a.duration or 0:.1f} s)"}

        return JSONResponse(jobs.start("tts", work).as_dict())

    @app.post("/api/subtitles")
    async def subtitles(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            sb = Storyboard.model_validate(body.get("spec") or {})
        except ValidationError as exc:
            return JSONResponse({"error": content_svc.format_validation(exc)}, status_code=422)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                cues = speech.auto_subtitles(s, sb, progress)
            return {"subtitles": [c.model_dump() for c in cues], "message": f"Rozpoznano {len(cues)} napisów"}

        return JSONResponse(jobs.start("subtitles", work).as_dict())

    @app.post("/api/assets/{aid}/remove-silence")
    async def remove_silence(request: Request, aid: str) -> JSONResponse:
        body: dict[str, Any] = {}
        if request.headers.get("content-type", "").startswith("application/json"):
            body = await request.json()
        from ..services import editing

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                a = s.get(Asset, aid)
                if a is None:
                    raise AssetError("Brak zasobu")
                new, removed = editing.remove_silence(s, a, float(body.get("threshold_db", -35)), float(body.get("min_silence", 0.45)), progress)
                return {"asset": _asset_json(new), "message": f"Wycięto {removed:.1f} s pauz - nowa wersja w bibliotece"}

        return JSONResponse(jobs.start("silence", work).as_dict())

    @app.get("/api/assets/{aid}/beats")
    async def beats(aid: str, start: float = 0.0) -> JSONResponse:
        from ..render.beats import analyze

        with session_scope() as s:
            a = s.get(Asset, aid)
            if a is None or a.kind not in ("audio", "video"):
                raise HTTPException(404)
            path = abs_media(a.path)
        try:
            info = await asyncio.to_thread(analyze, path, start, 60)
        except ffmpeg.RenderError as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        return JSONResponse({"bpm": info.bpm, "beats": info.beats[:64], "strength": info.strength})

    @app.post("/api/create/talking")
    async def create_talking(request: Request) -> JSONResponse:
        """Rolka z nagrania mówionego: wycięcie pauz, haczyk, napisy z mowy, filtr, muzyka - jednym kliknięciem."""
        body = await request.json()
        aid = str(body.get("video", ""))
        with session_scope() as s:
            a = s.get(Asset, aid)
            if a is None or a.kind != "video":
                return JSONResponse({"error": "Wybierz nagranie wideo"}, status_code=400)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            from ..services import editing

            with session_scope() as s:
                clip = s.get(Asset, aid)
                assert clip is not None
                if body.get("cut"):
                    try:
                        clip, removed = editing.remove_silence(s, clip, progress=progress)
                        progress(f"Wycięto {removed:.1f} s pauz")
                    except AssetError:
                        pass  # brak pauz - zostaje oryginał
                total = min(float(clip.duration or 0), 180.0)
                if total < 3:
                    raise AssetError("Nagranie jest za krótkie (minimum 3 s)")
                scenes, t = [], 0.0
                while t < total - 0.05:  # scena ma maks. 30 s - dłuższe nagranie dzielimy (bez przejść, ciągłość)
                    d = round(min(30.0, total - t), 3)
                    if d < 0.8 and scenes:
                        scenes[-1]["duration"] = round(scenes[-1]["duration"] + d, 3)
                        break
                    scenes.append({"duration": d, "dim": 0.12, "texts": [],
                                   "background": {"type": "asset", "asset_id": clip.id, "start": round(t, 3), "motion": "none",
                                                  "fit": "contain_blur" if (clip.width or 0) > (clip.height or 1) else "cover", "audio_volume": 1.0}})
                    t += d
                hook = str(body.get("hook", "")).strip()
                if hook:
                    scenes[0]["texts"].append({"text": hook[:90], "style": "hook", "position": "upper", "animation": "pop",
                                               "start": 0, "end": min(3.0, scenes[0]["duration"])})
                sub_style = str(body.get("sub_style", "karaoke"))
                spec: dict[str, Any] = {
                    "format": "9:16", "scenes": scenes, "transition": "none", "look": str(body.get("look", "none")),
                    "progress_bar": bool(body.get("progress_bar")),
                    "subtitle_style": sub_style if sub_style in ("karaoke", "bold", "classic") else "karaoke",
                }
                if body.get("music"):
                    spec["music"] = {"asset_id": str(body["music"]), "volume": 0.6}
                if sub_style != "none":
                    try:
                        spec["subtitles"] = [c.model_dump() for c in speech.auto_subtitles(s, Storyboard.model_validate(spec), progress)]
                    except speech.SpeechError as exc:
                        progress(f"Bez napisów: {exc}")
                title = hook or f"Rolka: {clip.filename.rsplit('.', 1)[0]}"
                item = content_svc.create(s, "reel", title[:120], spec)
                cid = item.id
            progress("Montuję rolkę…")
            content_svc.render(cid, progress)
            return {"content_id": cid, "url": f"/content/{cid}/editor", "message": "Rolka gotowa"}

        return JSONResponse(jobs.start("talking", work).as_dict())

    @app.post("/create/blank")
    async def create_blank(request: Request) -> Response:
        form = await request.form()
        kind = str(form.get("kind", "reel"))
        if kind not in ("reel", "sales_video", "story"):
            kind = "reel"
        spec = {
            "format": "9:16",
            "scenes": [
                {"duration": 2.5, "background": {"type": "gradient"}, "texts": [{"text": "Twój haczyk tutaj", "style": "hook", "animation": "pop"}]},
                {"duration": 3.0, "background": {"type": "gradient"}, "texts": [{"text": "Główna myśl", "style": "title", "animation": "slide_up"}]},
                {"duration": 2.5, "background": {"type": "gradient"}, "texts": [{"text": "Obserwuj po więcej", "style": "cta", "animation": "pop"}]},
            ],
            "transition": "fade",
        }
        with session_scope() as s:
            item = content_svc.create(s, kind, str(form.get("title", "")).strip() or "Nowy projekt", spec)
            cid = item.id
        content_svc.render_async(cid)
        return RedirectResponse(f"/content/{cid}/editor", status_code=303)
