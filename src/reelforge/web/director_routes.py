"""Reżyser: kreator montażu ze zbioru ujęć oraz generator muzyki bez licencji."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError
from sqlalchemy import select

from ..db import Asset, ContentItem, session_scope
from ..render import music as composer
from ..render.looks import LOOK_LABELS
from ..services import assets as assets_svc
from ..services import director, editstyles, jobs
from ..services import music as music_svc
from .studio_routes import _asset_json

ROLE_COLORS = {"hook": "#ff2e88", "build": "#8b5cf6", "hero": "#ffb547", "flow": "#22d3ee", "break": "#3a3a58", "cta": "#b6f24a"}
ROLE_LABELS = {"hook": "Haczyk", "build": "Budowanie", "hero": "Kulminacja", "flow": "Rozwinięcie", "break": "Oddech", "cta": "Puenta / CTA"}


def _options() -> dict[str, Any]:
    return {
        "goals": [[k, *v] for k, v in director.GOALS.items()],
        "stories": [[k, *v] for k, v in director.STORIES.items()],
        "feelings": [[k, *v] for k, v in director.FEELINGS.items()],
        "editStyles": [["auto", "Dobierz do emocji", "Każdy wariant dostanie inny styl pasujący do nastroju", "#8f8ea8"],
                       *[[o["key"], o["label"], o["hint"], o["color"]] for o in editstyles.options()]],
        "paces": [[k, *v] for k, v in director.PACES.items()],
        "music": [[k, st.label, st.description] for k, st in composer.STYLES.items()],
        "looks": [["auto", "Dobierz do emocji"]] + [[k, v] for k, v in LOOK_LABELS.items()],
        "variants": [[v[0], v[1]] for v in director.VARIANTS],
        "roles": {k: [ROLE_LABELS[k], c] for k, c in ROLE_COLORS.items()},
    }


def _brief(body: dict[str, Any]) -> director.Brief:
    data = {k: v for k, v in (body.get("brief") or body).items() if v not in (None, "")}
    if data.get("look") == "auto":
        data.pop("look")
    return director.Brief.model_validate(data)


def _err(exc: ValidationError) -> str:
    e = exc.errors()[0]
    return f"{'.'.join(str(x) for x in e['loc'])}: {e['msg']}"


def register(app: FastAPI, render: Callable[..., HTMLResponse]) -> None:
    @app.get("/director", response_class=HTMLResponse)
    def director_page(request: Request) -> HTMLResponse:
        with session_scope() as s:
            items = s.scalars(select(Asset).order_by(Asset.created_at.desc())).all()
            shots = [_asset_json(a) for a in items if a.kind in ("image", "video")]
            audio = [_asset_json(a) for a in items if a.kind == "audio"]
            recent = s.scalars(select(ContentItem).where(ContentItem.created_by == "director")
                               .order_by(ContentItem.created_at.desc()).limit(8)).all()
            boot = {"shots": shots, "audio": audio, "options": _options()}
            return render(request, "director.html", recent=recent,
                          boot=json.dumps(boot, ensure_ascii=False).replace("</", "<\\/"))

    @app.post("/api/director/upload")
    async def director_upload(files: list[UploadFile] = File(...)) -> JSONResponse:
        out, errs = [], []
        for uf in files:
            if not uf.filename:
                continue
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(uf.filename).suffix) as tmp:
                shutil.copyfileobj(uf.file, tmp)
                tmp_path = Path(tmp.name)
            try:
                def _ingest(path: Path = tmp_path, name: str = uf.filename) -> dict[str, Any]:
                    with session_scope() as s:
                        a = assets_svc.ingest(s, path, name)
                        s.flush()
                        return _asset_json(a)

                out.append(await asyncio.to_thread(_ingest))
            except assets_svc.AssetError as exc:
                errs.append(f"{uf.filename}: {exc}")
            finally:
                tmp_path.unlink(missing_ok=True)
        return JSONResponse({"assets": out, "errors": errs})

    @app.post("/api/director/analyze")
    async def director_analyze(request: Request) -> JSONResponse:
        body = await request.json()
        ids = [str(x) for x in body.get("asset_ids", [])][:60]
        if not ids:
            return JSONResponse({"error": "Wybierz ujęcia"}, status_code=400)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                return director.questions(s, ids, progress)

        return JSONResponse(jobs.start("analyze", work).as_dict())

    @app.post("/api/director/hooks")
    async def director_hooks(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            brief = _brief(body)
        except ValidationError as exc:
            return JSONResponse({"error": _err(exc)}, status_code=422)

        def work() -> list[str]:
            with session_scope() as s:
                return director.suggest_hooks(s, brief)

        hooks = await asyncio.to_thread(work)
        if not hooks:
            return JSONResponse({"error": "Brak podpowiedzi dla tych ustawień - wpisz haczyk sam."}, status_code=503)
        return JSONResponse({"hooks": hooks})

    @app.post("/api/director/run")
    async def director_run(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            brief = _brief(body)
        except ValidationError as exc:
            return JSONResponse({"error": _err(exc)}, status_code=422)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            with session_scope() as s:
                res = director.direct(s, brief, progress)
            out = []
            with session_scope() as s:
                for plan in res.plans:
                    c = s.get(ContentItem, plan["content_id"])
                    out.append({**plan, "title": c.title if c else "", "status": c.status if c else "failed",
                                "video": f"/media/{c.outputs[0]}" if c and c.outputs else "",
                                "error": (c.error or "") if c else "", "url": f"/content/{plan['content_id']}",
                                "editor": f"/content/{plan['content_id']}/editor"})
            ok = sum(1 for o in out if o["status"] == "ready")
            return {"variants": out, "copy": res.copy, "message": f"Gotowe: {ok} z {len(out)} wariantów"}

        return JSONResponse(jobs.start("director", work).as_dict())

    @app.post("/api/music/generate")
    async def music_generate(request: Request) -> JSONResponse:
        body = await request.json()
        style = str(body.get("style", "energy"))
        if style not in composer.STYLES:
            return JSONResponse({"error": "Nieznany styl"}, status_code=400)
        try:
            duration = min(180.0, max(6.0, float(body.get("duration", 20))))
            energy = min(1.0, max(0.0, float(body.get("energy", 0.6))))
            bpm = float(body["bpm"]) if body.get("bpm") else None
            seed = int(body["seed"]) if body.get("seed") not in (None, "") else None
        except (TypeError, ValueError):
            return JSONResponse({"error": "Nieprawidłowe parametry"}, status_code=400)

        def work(progress: Callable[[str], None]) -> dict[str, Any]:
            progress(f"Komponuję: {composer.STYLES[style].label}")
            with session_scope() as s:
                a, plan, comp = music_svc.generate(s, style, duration, seed=seed, bpm=bpm, energy=energy,
                                                   title=str(body.get("title", ""))[:80])
                s.flush()
                return {"asset": _asset_json(a), "bpm": round(plan.bpm), "key": comp.key_name,
                        "message": f"{composer.STYLES[style].label} · {plan.bpm:.0f} BPM · {comp.key_name}"}

        return JSONResponse(jobs.start("music", work).as_dict())

    @app.get("/api/director/recent")
    def director_recent() -> JSONResponse:
        with session_scope() as s:
            items = s.scalars(select(ContentItem).where(ContentItem.created_by == "director")
                              .order_by(ContentItem.created_at.desc()).limit(12)).all()
            return JSONResponse([{"id": c.id, "title": c.title, "status": c.status} for c in items])

