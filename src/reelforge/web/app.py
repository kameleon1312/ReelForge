"""Panel webowy ReelForge (FastAPI + Jinja2)."""

from __future__ import annotations

import asyncio
import calendar as cal
import hmac
import json
import logging
import os
import secrets
import time
import shutil
import tempfile
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from starlette.middleware.sessions import SessionMiddleware

from .. import __version__
from ..agent.runner import runs
from ..brand import BrandKit, load_brand, save_brand
from ..config import EDITABLE_KEYS, live_settings, save_user_config, user_env_path
from ..db import (
    Account,
    Asset,
    ChatSession,
    ContentItem,
    Publication,
    PublicationStatus,
    get_setting,
    session_scope,
    set_setting,
    utcnow,
)
from ..platforms import captions as cap
from ..platforms import meta
from ..platforms.base import PlatformError
from ..platforms.tiktok import TikTokOAuth
from ..render import ffmpeg, fonts
from ..services import accounts as accounts_svc
from ..services import assets as assets_svc
from ..services import content as content_svc
from ..services import publisher, templates
from ..services.scheduler import Scheduler
from ..storage import abs_media, verify_signature

log = logging.getLogger("reelforge.web")
WEB_DIR = Path(__file__).parent
KIND_LABELS = {
    "reel": "Rolka",
    "sales_video": "Film sprzedażowy",
    "story": "Relacja",
    "post": "Post",
    "carousel": "Karuzela",
    "idea": "Pomysł",
}
STATUS_LABELS = {
    "idea": "Pomysł",
    "rendering": "Renderowanie",
    "ready": "Gotowe",
    "failed": "Błąd",
    "archived": "Archiwum",
    "pending_approval": "Do akceptacji",
    "scheduled": "Zaplanowane",
    "publishing": "Wysyłanie",
    "processing": "Przetwarzanie",
    "published": "Opublikowane",
    "cancelled": "Anulowane",
}
PLATFORM_LABELS = {"instagram": "Instagram", "facebook": "Facebook", "tiktok": "TikTok"}
PUBLIC_PATHS = ("/login", "/static/", "/public/", "/health", "/oauth/")
SECRET_KEYS = {"ANTHROPIC_API_KEY", "META_APP_SECRET", "TIKTOK_CLIENT_SECRET", "REELFORGE_ADMIN_PASSWORD"}


def _cc_connected() -> bool:
    """Czy Claude Code ma dostęp do ReelForge (rejestracja użytkownika albo folder roboczy)."""
    try:
        from .. import claude_code

        i = claude_code.info()
        return bool(i["registered"] or i["workspace_exists"])
    except Exception:  # noqa: BLE001
        return False


def create_app(start_scheduler: bool = True) -> FastAPI:
    settings: Any = live_settings  # zawsze aktualne (zmiany z panelu bez restartu)
    scheduler = Scheduler()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):  # type: ignore[no-untyped-def]
        from ..services import voice

        voice.preload()  # lista głosów offline w tle - formularze lektora otwierają się bez czekania
        if start_scheduler:
            scheduler.start()
        yield
        scheduler.stop()

    app = FastAPI(title="ReelForge", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.scheduler = scheduler
    tpl = Jinja2Templates(directory=str(WEB_DIR / "templates"))
    tz = ZoneInfo(settings.timezone)

    # ------------------------------------------------------------------ filtry szablonów

    def local(dt: datetime | None, fmt: str = "%d.%m.%Y %H:%M") -> str:
        if not dt:
            return ""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(tz).strftime(fmt)

    def media_url(rel: str | None) -> str:
        return f"/media/{quote(rel)}" if rel else ""

    def num(v: Any) -> str:
        try:
            n = float(v)
        except (TypeError, ValueError):
            return "–"
        if n >= 1_000_000:
            return f"{n / 1_000_000:.1f} mln".replace(".", ",")
        if n >= 10_000:
            return f"{n / 1000:.1f} tys.".replace(".", ",")
        return f"{int(n):,}".replace(",", " ")

    tpl.env.filters.update(local=local, media=media_url, num=num)
    tpl.env.globals.update(
        KIND=KIND_LABELS, STATUS=STATUS_LABELS, PLATFORM=PLATFORM_LABELS, version=__version__, thumb=lambda a: f"/thumb/{a}"
    )

    def render(request: Request, name: str, **ctx: Any) -> HTMLResponse:
        flash = request.session.pop("flash", None) if "session" in request.scope else None
        return tpl.TemplateResponse(
            request,
            name,
            {
                "flash": flash,
                "auth_enabled": bool(settings.admin_password),
                "nav": "studio" if name.startswith("studio") else name.split(".")[0],
                "offline": not settings.api_enabled,
                **ctx,
            },
        )

    def flash(request: Request, message: str, kind: str = "ok") -> None:
        request.session["flash"] = {"message": message, "kind": kind}

    def back(request: Request, fallback: str = "/") -> RedirectResponse:
        ref = request.headers.get("referer") or fallback
        return RedirectResponse(ref, status_code=303)

    # ------------------------------------------------------------------ autoryzacja

    @app.middleware("http")
    async def auth(request: Request, call_next):  # type: ignore[no-untyped-def]
        path = request.url.path
        if settings.admin_password and not path.startswith(PUBLIC_PATHS) and not request.session.get("auth"):
            if path.startswith("/api/") or path.startswith("/media/"):
                return JSONResponse({"error": "Wymagane logowanie"}, status_code=401)
            return RedirectResponse(f"/login?next={quote(path)}", status_code=303)
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        return resp

    # SessionMiddleware musi otaczać middleware autoryzacji (dodany jako ostatni = zewnętrzny)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="reelforge_session",
        max_age=60 * 60 * 24 * 30,
        same_site="lax",
        # bez flagi Secure: panel bywa otwierany lokalnie po http, a publiczny URL to tunel https
        https_only=False,
    )
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, next: str = "/") -> HTMLResponse:
        return render(request, "login.html", next=next)

    @app.post("/login")
    def login(request: Request, password: str = Form(...), next: str = Form("/")) -> Response:
        if settings.admin_password and hmac.compare_digest(password.encode(), settings.admin_password.encode()):
            request.session["auth"] = True
            target = next if next.startswith("/") and not next.startswith("//") else "/"
            return RedirectResponse(target, status_code=303)
        flash(request, "Nieprawidłowe hasło", "error")
        return RedirectResponse("/login", status_code=303)

    @app.post("/logout")
    def logout(request: Request) -> Response:
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "scheduler": scheduler.running}

    # ------------------------------------------------------------------ pliki

    @app.get("/media/{rel:path}")
    def media(rel: str) -> FileResponse:
        try:
            p = abs_media(rel)
        except ValueError:
            raise HTTPException(404)
        if not p.is_file():
            raise HTTPException(404)
        return FileResponse(p)

    @app.get("/public/{sig}/{rel:path}")
    def public_media(sig: str, rel: str) -> FileResponse:
        if not rel.startswith("output/") or not verify_signature(rel, sig):
            raise HTTPException(404)
        try:
            p = abs_media(rel)
        except ValueError:
            raise HTTPException(404)
        if not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/thumb/{asset_id}")
    def thumb(asset_id: str) -> Response:
        p = assets_svc.thumb_path(asset_id)
        if not p.exists():
            with session_scope() as s:
                a = s.get(Asset, asset_id)
                if a is None or assets_svc.make_thumbnail(a) is None:
                    raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "private, max-age=3600"})

    # ------------------------------------------------------------------ pulpit

    @app.get("/", response_class=HTMLResponse)
    def dashboard(request: Request) -> HTMLResponse:
        now = utcnow()
        with session_scope() as s:
            pending = s.scalars(
                select(Publication).where(Publication.status == PublicationStatus.pending_approval.value).order_by(Publication.scheduled_at)
            ).all()
            upcoming = s.scalars(
                select(Publication)
                .where(Publication.status.in_([PublicationStatus.scheduled.value, PublicationStatus.publishing.value, PublicationStatus.processing.value]))
                .order_by(Publication.scheduled_at)
                .limit(12)
            ).all()
            failed = s.scalars(
                select(Publication).where(Publication.status == PublicationStatus.failed.value).order_by(Publication.scheduled_at.desc()).limit(5)
            ).all()
            recent = s.scalars(select(ContentItem).where(ContentItem.kind != "idea").order_by(ContentItem.updated_at.desc()).limit(8)).all()
            week = now - timedelta(days=7)
            stats = {
                "content": s.scalar(select(func.count(ContentItem.id)).where(ContentItem.kind != "idea")) or 0,
                "published_week": s.scalar(
                    select(func.count(Publication.id)).where(Publication.status == "published", Publication.published_at >= week)
                ) or 0,
                "scheduled": s.scalar(select(func.count(Publication.id)).where(Publication.status == "scheduled")) or 0,
                "accounts": s.scalar(select(func.count(Account.id)).where(Account.active == 1)) or 0,
                "assets": s.scalar(select(func.count(Asset.id))) or 0,
            }
            brand = load_brand(s)
            autopilot = bool(get_setting(s, "autopilot", settings.autopilot))
            for p in [*pending, *upcoming, *failed]:
                _ = p.content, p.account
            setup = {
                "brand": brand.is_configured(),
                "assets": stats["assets"] > 0,
                "accounts": stats["accounts"] > 0,
                "ai": settings.api_enabled or _cc_connected(),
            }
            return render(
                request, "dashboard.html", pending=pending, upcoming=upcoming, failed=failed, recent=recent, stats=stats,
                brand=brand, autopilot=autopilot, setup=setup,
            )

    @app.post("/settings/autopilot")
    def toggle_autopilot(request: Request, enabled: str = Form("0")) -> Response:
        with session_scope() as s:
            set_setting(s, "autopilot", enabled == "1")
        flash(request, "Autopilot włączony - zaplanowane publikacje będą wychodzić automatycznie." if enabled == "1" else "Autopilot wyłączony - publikacje wymagają akceptacji.")
        return back(request)

    # ------------------------------------------------------------------ studio (agent)

    @app.get("/studio", response_class=HTMLResponse)
    def studio(request: Request, s_id: str | None = None, s: str | None = None) -> HTMLResponse:
        sid = s or s_id
        with session_scope() as db:
            sessions = db.scalars(select(ChatSession).order_by(ChatSession.updated_at.desc()).limit(50)).all()
            current = db.get(ChatSession, sid) if sid else (sessions[0] if sessions else None)
            transcript = list(current.transcript) if current else []
            active = runs.active_for(current.id) if current else None
            if not settings.api_enabled:  # tryb offline: agentem jest Claude Code
                from .. import claude_code

                return render(request, "studio_offline.html", cc=claude_code.info(), has_chats=bool(sessions))
            return render(
                request, "studio.html", sessions=sessions, current=current, transcript=transcript,
                active_run=active.id if active else "", ai_ready=True,
            )

    @app.post("/studio/new")
    def studio_new() -> Response:
        with session_scope() as s:
            chat = ChatSession()
            s.add(chat)
            s.flush()
            sid = chat.id
        return RedirectResponse(f"/studio?s={sid}", status_code=303)

    @app.post("/studio/{sid}/delete")
    def studio_delete(request: Request, sid: str) -> Response:
        with session_scope() as s:
            chat = s.get(ChatSession, sid)
            if chat:
                s.delete(chat)
        return RedirectResponse("/studio", status_code=303)

    @app.post("/api/chat/{sid}/send")
    async def chat_send(request: Request, sid: str) -> JSONResponse:
        body = await request.json()
        text = (body.get("text") or "").strip()
        if not text:
            return JSONResponse({"error": "Pusta wiadomość"}, status_code=400)
        if len(text) > 20000:
            return JSONResponse({"error": "Wiadomość jest za długa"}, status_code=400)
        with session_scope() as s:
            chat = s.get(ChatSession, sid)
            if chat is None:
                chat = ChatSession(id=sid) if len(sid) == 12 else ChatSession()
                s.add(chat)
                s.flush()
            sid = chat.id
        try:
            run = runs.start(sid, text)
        except RuntimeError as exc:
            return JSONResponse({"error": str(exc)}, status_code=409)
        return JSONResponse({"run_id": run.id, "session_id": sid})

    @app.get("/api/runs/{run_id}/events")
    async def run_events(run_id: str) -> Response:
        run = runs.get(run_id)
        if run is None:
            return JSONResponse({"error": "Brak przebiegu"}, status_code=404)

        async def gen():  # type: ignore[no-untyped-def]
            idle = 0.0
            while True:
                try:
                    ev = run.events.get_nowait()
                except Exception:  # noqa: BLE001 - pusta kolejka
                    if run.done and run.events.empty():
                        yield "event: closed\ndata: {}\n\n"
                        return
                    await asyncio.sleep(0.1)
                    idle += 0.1
                    if idle >= 15:
                        idle = 0
                        yield ": ping\n\n"
                    continue
                idle = 0
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if ev.get("type") == "closed":
                    return

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.post("/api/runs/{run_id}/cancel")
    def run_cancel(run_id: str) -> JSONResponse:
        run = runs.get(run_id)
        if run:
            run.cancel.set()
        return JSONResponse({"ok": True})

    @app.get("/api/content/{cid}/card")
    def content_card(cid: str) -> JSONResponse:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                return JSONResponse({"error": "Brak"}, status_code=404)
            return JSONResponse(_card(c))

    def _card(c: ContentItem) -> dict[str, Any]:
        first = c.outputs[0] if c.outputs else ""
        return {
            "id": c.id,
            "title": c.title,
            "kind": c.kind,
            "kind_label": KIND_LABELS.get(c.kind, c.kind),
            "status": c.status,
            "status_label": STATUS_LABELS.get(c.status, c.status),
            "error": c.error,
            "video": media_url(first) if first.endswith(".mp4") else "",
            "images": [media_url(r) for r in c.outputs] if first and not first.endswith(".mp4") else [],
            "cover": media_url(c.cover),
            "duration": round(c.duration, 1) if c.duration else None,
            "url": f"/content/{c.id}",
        }

    # ------------------------------------------------------------------ treści

    @app.get("/content", response_class=HTMLResponse)
    def content_list(request: Request, kind: str = "", status: str = "", q: str = "") -> HTMLResponse:
        with session_scope() as s:
            stmt = select(ContentItem).order_by(ContentItem.updated_at.desc())
            if kind:
                stmt = stmt.where(ContentItem.kind == kind)
            else:
                stmt = stmt.where(ContentItem.kind != "idea")
            if status:
                stmt = stmt.where(ContentItem.status == status)
            if q:
                stmt = stmt.where(ContentItem.title.ilike(f"%{q}%"))
            items = s.scalars(stmt.limit(300)).all()
            for c in items:
                _ = c.publications
            ideas = s.scalar(select(func.count(ContentItem.id)).where(ContentItem.kind == "idea")) or 0
            return render(request, "content_list.html", items=items, kind=kind, status=status, q=q, ideas=ideas)

    @app.get("/content/{cid}", response_class=HTMLResponse)
    def content_detail(request: Request, cid: str) -> HTMLResponse:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            accounts = s.scalars(select(Account).order_by(Account.platform, Account.name)).all()
            pubs = list(c.publications)
            for p in pubs:
                _ = p.account
            previews = {pl: publisher.caption_for(s, c, pl) for pl in ("instagram", "facebook", "tiktok")}
            issues = {pl: cap.validate(t, pl) for pl, t in previews.items()}
            compat = {a.id: (a.platform in publisher.SUPPORTED and c.kind in publisher.SUPPORTED[a.platform]) for a in accounts}
            default_when = (datetime.now(tz) + timedelta(hours=1)).replace(minute=0, second=0).strftime("%Y-%m-%dT%H:%M")
            return render(
                request, "content_detail.html", c=c, accounts=accounts, pubs=pubs, previews=previews, issues=issues,
                compat=compat, default_when=default_when, spec_json=json.dumps(c.spec, ensure_ascii=False, indent=2),
                card=_card(c), public_ok=bool(settings.base_url),
            )

    @app.get("/api/content/{cid}/status")
    def content_status(cid: str) -> JSONResponse:
        return content_card(cid)

    @app.post("/content/{cid}/captions")
    def content_captions(
        request: Request, cid: str, default: str = Form(""), instagram: str = Form(""), facebook: str = Form(""),
        tiktok: str = Form(""), hashtags: str = Form(""), title: str = Form(""),
    ) -> Response:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            c.captions = {k: v.strip() for k, v in {"default": default, "instagram": instagram, "facebook": facebook, "tiktok": tiktok}.items() if v.strip()}
            c.hashtags = cap.normalize_tags([t for t in hashtags.replace(",", " ").split() if t])[:30]
            if title.strip():
                c.title = title.strip()[:255]
        flash(request, "Zapisano opisy")
        return RedirectResponse(f"/content/{cid}#captions", status_code=303)

    @app.post("/content/{cid}/spec")
    def content_spec(request: Request, cid: str, spec: str = Form(...)) -> Response:
        try:
            data = json.loads(spec)
        except json.JSONDecodeError as exc:
            flash(request, f"Niepoprawny JSON: {exc}", "error")
            return RedirectResponse(f"/content/{cid}#spec", status_code=303)
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            try:
                content_svc.update_spec(s, c, data)
            except content_svc.ContentError as exc:
                flash(request, f"Błąd scenariusza: {exc}", "error")
                return RedirectResponse(f"/content/{cid}#spec", status_code=303)
        content_svc.render_async(cid)
        flash(request, "Zapisano - trwa renderowanie")
        return RedirectResponse(f"/content/{cid}", status_code=303)

    @app.post("/content/{cid}/render")
    def content_render(request: Request, cid: str) -> Response:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None or c.kind == "idea":
                raise HTTPException(404)
            c.status = "rendering"
        content_svc.render_async(cid)
        flash(request, "Renderowanie rozpoczęte")
        return RedirectResponse(f"/content/{cid}", status_code=303)

    @app.post("/content/{cid}/duplicate")
    def content_duplicate(request: Request, cid: str) -> Response:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            new = content_svc.duplicate(s, c)
            nid = new.id
        if new.kind != "idea":
            content_svc.render_async(nid)
        flash(request, "Utworzono kopię")
        return RedirectResponse(f"/content/{nid}", status_code=303)

    @app.post("/content/{cid}/delete")
    def content_delete(request: Request, cid: str) -> Response:
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            if why := content_svc.blocked_delete(c):
                flash(request, f"Nie można teraz usunąć: {why}", "error")
                return RedirectResponse(f"/content/{cid}", status_code=303)
            content_svc.delete(s, c)
        flash(request, "Usunięto treść")
        return RedirectResponse("/content", status_code=303)

    @app.post("/api/content/delete")
    async def content_delete_many(request: Request) -> JSONResponse:
        ids = [str(x) for x in (await request.json()).get("ids", [])][:500]
        n, errors = 0, []
        with session_scope() as s:
            for cid in dict.fromkeys(ids):
                c = s.get(ContentItem, cid)
                if c is None:
                    continue
                if why := content_svc.blocked_delete(c):
                    errors.append(why)
                    continue
                content_svc.delete(s, c)
                n += 1
        return JSONResponse({"deleted": n, "errors": errors})

    @app.post("/content/{cid}/schedule")
    async def content_schedule(request: Request, cid: str) -> Response:
        form = await request.form()
        account_ids = [str(x) for x in form.getlist("account_ids")]
        mode = str(form.get("mode", "schedule"))
        when_raw = str(form.get("when", ""))
        if not account_ids:
            flash(request, "Wybierz co najmniej jedno konto", "error")
            return RedirectResponse(f"/content/{cid}#publish", status_code=303)
        try:
            when = utcnow() if mode == "now" else datetime.fromisoformat(when_raw).replace(tzinfo=tz)
        except ValueError:
            flash(request, "Nieprawidłowa data", "error")
            return RedirectResponse(f"/content/{cid}#publish", status_code=303)
        if mode != "now" and when < datetime.now(tz) - timedelta(minutes=2):
            flash(request, "Data publikacji jest w przeszłości", "error")
            return RedirectResponse(f"/content/{cid}#publish", status_code=303)
        created, errors = [], []
        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                raise HTTPException(404)
            for aid in account_ids:
                acc = s.get(Account, aid)
                if acc is None:
                    continue
                opts: dict[str, Any] = {}
                if acc.platform == "tiktok":
                    opts["privacy_level"] = str(form.get("tiktok_privacy", "PUBLIC_TO_EVERYONE"))
                    opts["disable_comment"] = form.get("tiktok_disable_comment") == "1"
                    opts["disable_duet"] = form.get("tiktok_disable_duet") == "1"
                    opts["disable_stitch"] = form.get("tiktok_disable_stitch") == "1"
                    opts["brand_content"] = form.get("tiktok_brand_content") == "1"
                    opts["brand_organic"] = form.get("tiktok_brand_organic") == "1"
                    opts["is_aigc"] = form.get("tiktok_aigc") == "1"
                if acc.platform == "instagram":
                    opts["share_to_feed"] = "1" in form.getlist("ig_share_to_feed")
                custom = str(form.get(f"caption_{acc.platform}", "")).strip()
                try:
                    pub = publisher.schedule(s, c, acc, when, caption=custom or None, options=opts, approved=True)
                    created.append(pub.id)
                except (publisher.PublishError, PlatformError) as exc:
                    errors.append(f"{acc.name}: {exc}")
        if mode == "now":
            for pid in created:
                try:
                    pub = await asyncio.to_thread(publisher.publish_now, pid)
                    if pub.status == "failed":
                        errors.append(pub.last_error)
                except publisher.PublishError as exc:
                    errors.append(str(exc))
        if errors:
            flash(request, " | ".join(errors), "error")
        elif mode == "now":
            flash(request, "Opublikowano (lub w przetwarzaniu po stronie platformy) - sprawdź status poniżej")
        else:
            flash(request, f"Zaplanowano {len(created)} publikacji")
        return RedirectResponse(f"/content/{cid}#publish", status_code=303)

    # ------------------------------------------------------------------ szybkie tworzenie

    @app.get("/create", response_class=HTMLResponse)
    def create_page(request: Request) -> HTMLResponse:
        with session_scope() as s:
            images = s.scalars(select(Asset).where(Asset.kind.in_(["image", "video"])).order_by(Asset.created_at.desc())).all()
            audio = s.scalars(select(Asset).where(Asset.kind == "audio").order_by(Asset.created_at.desc())).all()
            brand = load_brand(s)
            from ..render.looks import LOOK_LABELS
            from ..render.typo import SUBTITLE_STYLES

            return render(request, "create.html", images=images, audio=audio, brand=brand, looks=list(LOOK_LABELS.items()),
                          sub_styles=[(k, v["label"]) for k, v in SUBTITLE_STYLES.items()])

    def _quick(request: Request, kind: str, title: str, spec: dict[str, Any], captions: dict[str, str] | None = None) -> Response:
        with session_scope() as s:
            try:
                item = content_svc.create(s, kind, title, spec, captions=captions or {})
            except content_svc.ContentError as exc:
                flash(request, str(exc), "error")
                return RedirectResponse("/create", status_code=303)
            cid = item.id
        content_svc.render_async(cid)
        flash(request, "Tworzę treść - render potrwa chwilę")
        return RedirectResponse(f"/content/{cid}", status_code=303)

    @app.post("/create/sales")
    async def create_sales(request: Request) -> Response:
        f = await request.form()
        product = str(f.get("product", "")).strip()
        if not product:
            flash(request, "Podaj nazwę produktu", "error")
            return RedirectResponse("/create#sales", status_code=303)
        spec = templates.sales_video(
            product=product,
            hook=str(f.get("hook", "")) or f"Szukasz {product}?",
            benefits=[str(f.get(f"benefit{i}", "")) for i in range(1, 5)],
            price=str(f.get("price", "")),
            old_price=str(f.get("old_price", "")),
            cta=str(f.get("cta", "")) or "Link w bio",
            image_ids=[str(x) for x in f.getlist("images")],
            music_id=str(f.get("music", "")) or None,
            proof=str(f.get("proof", "")),
        )
        return _quick(request, "sales_video", f"Film sprzedażowy: {product}", spec, {"default": str(f.get("caption", "")).strip()} if f.get("caption") else None)

    @app.post("/create/reel")
    async def create_reel(request: Request) -> Response:
        f = await request.form()
        imgs = [str(x) for x in f.getlist("images")]
        try:
            spec = templates.photo_reel(
                imgs,
                hook=str(f.get("hook", "")),
                lines=str(f.get("lines", "")).splitlines(),
                cta=str(f.get("cta", "")),
                music_id=str(f.get("music", "")) or None,
                seconds_per_photo=float(f.get("seconds", 2.2) or 2.2),
            )
        except ValueError as exc:
            flash(request, str(exc), "error")
            return RedirectResponse("/create#reel", status_code=303)
        return _quick(request, "reel", str(f.get("title", "")) or (str(f.get("hook", "")) or "Rolka")[:80], spec)

    @app.post("/create/carousel")
    async def create_carousel(request: Request) -> Response:
        f = await request.form()
        try:
            spec = templates.tips_carousel(
                title=str(f.get("title", "")).strip() or "Poradnik",
                tips=str(f.get("tips", "")).splitlines(),
                cta=str(f.get("cta", "")) or "Zapisz na później",
                cover_image_id=str(f.get("cover", "")) or None,
                theme=str(f.get("theme", "dark")),
            )
        except ValueError as exc:
            flash(request, str(exc), "error")
            return RedirectResponse("/create#carousel", status_code=303)
        return _quick(request, "carousel", str(f.get("title", "")) or "Karuzela", spec)

    # ------------------------------------------------------------------ biblioteka

    @app.get("/library", response_class=HTMLResponse)
    def library(request: Request, kind: str = "") -> HTMLResponse:
        with session_scope() as s:
            stmt = select(Asset).order_by(Asset.created_at.desc())
            if kind:
                stmt = stmt.where(Asset.kind == kind)
            items = s.scalars(stmt).all()
            used = assets_svc.usage(s, {a.id for a in items})
            total_mb = sum(a.size_bytes or 0 for a in items) / 1048576
            brand = load_brand(s)
            from ..services import voice

            from ..render.music import STYLES

            return render(request, "library.html", items=items, kind=kind, used=used, total_mb=total_mb, brand=brand, voices=voice.voice_options(),
                          default_voice=settings.tts_voice, music_styles=list(STYLES.items()))

    @app.post("/library/upload")
    async def library_upload(request: Request, files: list[UploadFile] = File(...), description: str = Form("")) -> Response:
        ok, errs = 0, []
        for uf in files:
            if not uf.filename:
                continue
            with tempfile.NamedTemporaryFile(delete=False, suffix=Path(uf.filename).suffix) as tmp:
                shutil.copyfileobj(uf.file, tmp)
                tmp_path = Path(tmp.name)
            try:
                def _ingest(path: Path = tmp_path, name: str = uf.filename) -> None:
                    with session_scope() as s:
                        assets_svc.ingest(s, path, name, description=description)

                await asyncio.to_thread(_ingest)
                ok += 1
            except assets_svc.AssetError as exc:
                errs.append(f"{uf.filename}: {exc}")
            finally:
                tmp_path.unlink(missing_ok=True)
        if request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"ok": ok, "errors": errs})
        flash(request, f"Dodano {ok} plików" + (f". Błędy: {'; '.join(errs)}" if errs else ""), "error" if errs and not ok else "ok")
        return RedirectResponse("/library", status_code=303)

    @app.post("/library/{aid}/edit")
    def library_edit(request: Request, aid: str, description: str = Form(""), tags: str = Form("")) -> Response:
        with session_scope() as s:
            a = s.get(Asset, aid)
            if a is None:
                raise HTTPException(404)
            a.description = description.strip()[:1000]
            a.tags = [t.strip() for t in tags.split(",") if t.strip()][:20]
        flash(request, "Zapisano")
        return back(request, "/library")

    @app.post("/library/{aid}/logo")
    def library_logo(request: Request, aid: str) -> Response:
        with session_scope() as s:
            a = s.get(Asset, aid)
            if a is None or a.kind != "image":
                raise HTTPException(404)
            for other in s.scalars(select(Asset).where(Asset.is_logo == 1)).all():
                other.is_logo = 0
            a.is_logo = 1
            brand = load_brand(s)
            brand.logo_asset_id = a.id
            save_brand(s, brand)
        flash(request, "Ustawiono logo marki (znak wodny na wideo i grafikach)")
        return back(request, "/library")

    @app.post("/library/{aid}/delete")
    def library_delete(request: Request, aid: str) -> Response:
        with session_scope() as s:
            a = s.get(Asset, aid)
            if a is None:
                raise HTTPException(404)
            try:
                assets_svc.delete_asset(s, a)
            except assets_svc.AssetError as exc:
                flash(request, str(exc), "error")
                return back(request, "/library")
        flash(request, "Usunięto plik")
        return back(request, "/library")

    @app.post("/api/library/usage")
    async def library_usage(request: Request) -> JSONResponse:
        ids = [str(x) for x in (await request.json()).get("ids", [])][:1000]
        with session_scope() as s:
            return JSONResponse(assets_svc.usage(s, ids))

    @app.post("/api/library/delete")
    async def library_delete_many(request: Request) -> JSONResponse:
        ids = [str(x) for x in (await request.json()).get("ids", [])][:1000]
        with session_scope() as s:
            n, freed, errors = assets_svc.delete_many(s, ids)
        return JSONResponse({"deleted": n, "freed_mb": round(freed / 1048576, 1), "errors": errors})

    # ------------------------------------------------------------------ kalendarz i publikacje

    @app.get("/calendar", response_class=HTMLResponse)
    def calendar_view(request: Request, m: str = "") -> HTMLResponse:
        today = datetime.now(tz).date()
        try:
            first = datetime.strptime(m, "%Y-%m").date() if m else today.replace(day=1)
        except ValueError:
            first = today.replace(day=1)
        weeks = cal.Calendar(firstweekday=0).monthdatescalendar(first.year, first.month)
        start = datetime.combine(weeks[0][0], datetime.min.time(), tz).astimezone(timezone.utc)
        end = datetime.combine(weeks[-1][-1] + timedelta(days=1), datetime.min.time(), tz).astimezone(timezone.utc)
        with session_scope() as s:
            pubs = s.scalars(
                select(Publication).where(Publication.scheduled_at >= start, Publication.scheduled_at < end, Publication.status != "cancelled").order_by(Publication.scheduled_at)
            ).all()
            ideas = s.scalars(select(ContentItem).where(ContentItem.planned_for >= start, ContentItem.planned_for < end, ContentItem.kind == "idea")).all()
            by_day: dict[date, list[Any]] = {}
            for p in pubs:
                _ = p.content
                by_day.setdefault(p.scheduled_at.astimezone(tz).date(), []).append(p)
            ideas_by_day: dict[date, list[Any]] = {}
            for i in ideas:
                if i.planned_for:
                    ideas_by_day.setdefault(i.planned_for.astimezone(tz).date(), []).append(i)
            prev_m = (first - timedelta(days=1)).strftime("%Y-%m")
            next_m = (first + timedelta(days=32)).replace(day=1).strftime("%Y-%m")
            months = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"]
            return render(
                request, "calendar.html", weeks=weeks, first=first, today=today, by_day=by_day, ideas_by_day=ideas_by_day,
                prev_m=prev_m, next_m=next_m, month_name=f"{months[first.month - 1].capitalize()} {first.year}",
            )

    @app.post("/publications/{pid}/approve")
    def pub_approve(request: Request, pid: str) -> Response:
        with session_scope() as s:
            p = s.get(Publication, pid)
            if p is None:
                raise HTTPException(404)
            if p.status == "pending_approval":
                p.status = "scheduled"
                if p.scheduled_at < utcnow():
                    p.scheduled_at = utcnow()
        flash(request, "Zatwierdzono - publikacja wyjdzie zgodnie z harmonogramem")
        return back(request)

    @app.post("/publications/approve-all")
    def pub_approve_all(request: Request) -> Response:
        with session_scope() as s:
            n = 0
            for p in s.scalars(select(Publication).where(Publication.status == "pending_approval")).all():
                p.status = "scheduled"
                if p.scheduled_at < utcnow():
                    p.scheduled_at = utcnow()
                n += 1
        flash(request, f"Zatwierdzono {n} publikacji")
        return back(request)

    @app.post("/publications/{pid}/cancel")
    def pub_cancel(request: Request, pid: str) -> Response:
        with session_scope() as s:
            p = s.get(Publication, pid)
            if p is None:
                raise HTTPException(404)
            if p.status in ("pending_approval", "scheduled", "failed"):
                p.status = "cancelled"
        flash(request, "Anulowano")
        return back(request)

    @app.post("/publications/{pid}/reschedule")
    def pub_reschedule(request: Request, pid: str, when: str = Form(...)) -> Response:
        try:
            dt = datetime.fromisoformat(when).replace(tzinfo=tz).astimezone(timezone.utc)
        except ValueError:
            flash(request, "Nieprawidłowa data", "error")
            return back(request)
        with session_scope() as s:
            p = s.get(Publication, pid)
            if p is None:
                raise HTTPException(404)
            if p.status in ("pending_approval", "scheduled", "failed"):
                p.scheduled_at = dt
                p.next_attempt_at = None
                if p.status == "failed":
                    p.status, p.attempts, p.last_error = "scheduled", 0, ""
        flash(request, "Zmieniono termin")
        return back(request)

    @app.post("/publications/{pid}/now")
    async def pub_now(request: Request, pid: str) -> Response:
        try:
            p = await asyncio.to_thread(publisher.publish_now, pid)
            if p.status == "failed":
                flash(request, f"Nie udało się: {p.last_error}", "error")
            elif p.status == "scheduled":
                flash(request, f"Chwilowy błąd - ponowię automatycznie: {p.last_error}", "error")
            else:
                flash(request, "Wysłano" + (" - platforma jeszcze przetwarza wideo" if p.status == "processing" else ""))
        except publisher.PublishError as exc:
            flash(request, str(exc), "error")
        return back(request)

    # ------------------------------------------------------------------ konta

    def _redirect_uri(request: Request, provider: str) -> str:
        base = settings.base_url or str(request.base_url).rstrip("/")
        return f"{base}/oauth/{provider}/callback"

    # Stan OAuth trzymamy po stronie serwera: powrót z Meta/TikTok może trafić na publiczny adres
    # (tunel), a panel działa lokalnie - ciasteczko sesji byłoby wtedy inne.
    oauth_states: dict[str, tuple[str, str, float]] = {}
    oauth_results: dict[str, tuple[str, str]] = {}

    def _new_state(request: Request, provider: str) -> str:
        now = time.time()
        for k in [k for k, v in oauth_states.items() if v[2] < now]:
            oauth_states.pop(k, None)
        state = secrets.token_urlsafe(24)
        oauth_states[state] = (provider, str(request.base_url).rstrip("/"), now + 900)
        return state

    def _take_state(provider: str, state: str) -> str | None:
        item = oauth_states.pop(state, None) if state else None
        if item is None or item[0] != provider or item[2] < time.time():
            return None
        return item[1]

    def _oauth_done(request: Request, origin: str | None, message: str, kind: str = "ok") -> Response:
        flash(request, message, kind)
        if not origin:
            return RedirectResponse("/accounts", status_code=303)
        token = secrets.token_urlsafe(12)
        oauth_results[token] = (message, kind)
        return RedirectResponse(f"{origin}/accounts?m={token}", status_code=303)

    @app.get("/accounts", response_class=HTMLResponse)
    def accounts_page(request: Request, m: str = "") -> HTMLResponse:
        if m and m in oauth_results:
            msg, kind = oauth_results.pop(m)
            flash(request, msg, kind)
        with session_scope() as s:
            accs = s.scalars(select(Account).order_by(Account.platform, Account.name)).all()
            health = {a.id: accounts_svc.account_health(a) for a in accs}
            return render(
                request, "accounts.html", accounts=accs, health=health,
                meta_ready=bool(settings.meta_app_id and settings.meta_app_secret),
                tiktok_ready=bool(settings.tiktok_client_key and settings.tiktok_client_secret),
                meta_redirect=_redirect_uri(request, "meta"), tiktok_redirect=_redirect_uri(request, "tiktok"),
                public_url=settings.base_url,
            )

    @app.get("/connect/meta")
    def connect_meta(request: Request) -> Response:
        if not settings.meta_app_id:
            flash(request, "Wpisz Meta App ID i App Secret w Ustawieniach", "error")
            return RedirectResponse("/accounts", status_code=303)
        state = _new_state(request, "meta")
        return RedirectResponse(meta.authorize_url(settings.meta_app_id, _redirect_uri(request, "meta"), state, settings.meta_graph_version), status_code=303)

    @app.get("/oauth/meta/callback")
    async def meta_callback(request: Request, code: str = "", state: str = "", error_description: str = "", error: str = "") -> Response:
        origin = _take_state("meta", state)
        if error or not code:
            return _oauth_done(request, origin, f"Logowanie Meta przerwane: {error_description or error or 'brak kodu'}", "error")
        if origin is None:
            return _oauth_done(request, None, "Nieprawidłowy lub wygasły stan OAuth - spróbuj ponownie", "error")
        redirect = _redirect_uri(request, "meta")

        def work() -> list[str]:
            with session_scope() as s:
                return [f"{PLATFORM_LABELS[a.platform]}: {a.name}" for a in accounts_svc.connect_meta(s, code, redirect)]

        try:
            names = await asyncio.to_thread(work)
        except PlatformError as exc:
            return _oauth_done(request, origin, str(exc), "error")
        return _oauth_done(request, origin, "Połączono: " + ", ".join(names))

    @app.get("/connect/tiktok")
    def connect_tiktok(request: Request) -> Response:
        if not settings.tiktok_client_key:
            flash(request, "Wpisz TikTok Client Key i Client Secret w Ustawieniach", "error")
            return RedirectResponse("/accounts", status_code=303)
        state = _new_state(request, "tiktok")
        oauth = TikTokOAuth(settings.tiktok_client_key, settings.tiktok_client_secret)
        url = oauth.authorize_url(_redirect_uri(request, "tiktok"), state)
        oauth.close()
        return RedirectResponse(url, status_code=303)

    @app.get("/oauth/tiktok/callback")
    async def tiktok_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = "") -> Response:
        origin = _take_state("tiktok", state)
        if error or not code:
            return _oauth_done(request, origin, f"Logowanie TikTok przerwane: {error_description or error or 'brak kodu'}", "error")
        if origin is None:
            return _oauth_done(request, None, "Nieprawidłowy lub wygasły stan OAuth - spróbuj ponownie", "error")
        redirect = _redirect_uri(request, "tiktok")

        def work() -> str:
            with session_scope() as s:
                return accounts_svc.connect_tiktok(s, code, redirect).name

        try:
            name = await asyncio.to_thread(work)
        except PlatformError as exc:
            return _oauth_done(request, origin, str(exc), "error")
        return _oauth_done(request, origin, f"Połączono TikTok: {name}")

    @app.post("/accounts/{aid}/test")
    async def account_test(request: Request, aid: str) -> Response:
        def work() -> str:
            with session_scope() as s:
                acc = s.get(Account, aid)
                if acc is None:
                    raise HTTPException(404)
                with publisher.platform_client(s, acc) as c:
                    if acc.platform == "instagram":
                        prof = c.profile()
                        lim = c.publishing_limit()
                        return f"OK: @{prof.get('username')} - {prof.get('followers_count', '?')} obserwujących, limit publikacji {lim['used']}/{lim['total']} (24h)"
                    if acc.platform == "facebook":
                        prof = c.profile()
                        return f"OK: {prof.get('name')} - {prof.get('followers_count') or prof.get('fan_count') or '?'} obserwujących"
                    info = c.user_info()
                    try:
                        ci = c.creator_info()
                        opts = ", ".join(ci.get("privacy_level_options", []))
                    except PlatformError:
                        opts = "brak uprawnienia video.publish (tryb inbox)"
                    return f"OK: {info.get('display_name')} - {info.get('follower_count', '?')} obserwujących; prywatność: {opts}"

        try:
            msg = await asyncio.to_thread(work)
            with session_scope() as s:
                acc = s.get(Account, aid)
                if acc:
                    acc.active = 1
                    acc.meta = {k: v for k, v in (acc.meta or {}).items() if k != "error"}
            flash(request, msg)
        except PlatformError as exc:
            flash(request, f"Błąd połączenia: {exc}", "error")
        return RedirectResponse("/accounts", status_code=303)

    @app.post("/accounts/{aid}/mode")
    def account_mode(request: Request, aid: str, mode: str = Form(...)) -> Response:
        with session_scope() as s:
            acc = s.get(Account, aid)
            if acc is None or acc.platform != "tiktok" or mode not in ("direct", "inbox"):
                raise HTTPException(400)
            acc.meta = {**(acc.meta or {}), "post_mode": mode}
        flash(request, "Tryb TikTok: " + ("publikacja bezpośrednia" if mode == "direct" else "szkic w skrzynce TikTok"))
        return RedirectResponse("/accounts", status_code=303)

    @app.post("/accounts/{aid}/delete")
    def account_delete(request: Request, aid: str) -> Response:
        with session_scope() as s:
            acc = s.get(Account, aid)
            if acc is None:
                raise HTTPException(404)
            s.delete(acc)
        flash(request, "Odłączono konto")
        return RedirectResponse("/accounts", status_code=303)

    @app.get("/api/accounts/{aid}/tiktok-options")
    async def tiktok_options(aid: str) -> JSONResponse:
        def work() -> dict[str, Any]:
            with session_scope() as s:
                acc = s.get(Account, aid)
                if acc is None or acc.platform != "tiktok":
                    return {"error": "To nie jest konto TikTok"}
                mode = (acc.meta or {}).get("post_mode") or settings.tiktok_post_mode
                if mode != "direct":
                    return {"mode": "inbox"}
                with publisher.platform_client(s, acc) as c:
                    return {"mode": "direct", **c.creator_info()}

        try:
            return JSONResponse(await asyncio.to_thread(work))
        except PlatformError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    # ------------------------------------------------------------------ marka

    @app.get("/brand", response_class=HTMLResponse)
    def brand_page(request: Request) -> HTMLResponse:
        with session_scope() as s:
            brand = load_brand(s)
            logos = s.scalars(select(Asset).where(Asset.kind == "image").order_by(Asset.is_logo.desc(), Asset.created_at.desc())).all()
            return render(request, "brand.html", brand=brand, logos=logos, fonts=fonts.options(system=False))

    @app.post("/brand")
    async def brand_save(request: Request) -> Response:
        form = await request.form()
        data: dict[str, Any] = {k: str(v) for k, v in form.items()}
        data["watermark"] = form.get("watermark") == "1"
        try:
            with session_scope() as s:
                cur = load_brand(s).model_dump()
                cur.update(data)
                save_brand(s, BrandKit.model_validate(cur))
            flash(request, "Zapisano profil marki")
        except Exception as exc:  # noqa: BLE001 - błąd walidacji do użytkownika
            flash(request, f"Błąd: {exc}", "error")
        return RedirectResponse("/brand", status_code=303)

    # ------------------------------------------------------------------ analityka

    @app.get("/analytics", response_class=HTMLResponse)
    def analytics(request: Request, days: int = 30) -> HTMLResponse:
        since = utcnow() - timedelta(days=days)
        with session_scope() as s:
            pubs = s.scalars(
                select(Publication).where(Publication.status == "published", Publication.published_at >= since).order_by(Publication.published_at.desc())
            ).all()
            rows = []
            totals: dict[str, dict[str, float]] = {}
            for p in pubs:
                m = p.metrics or {}
                views = float(m.get("views") or m.get("reach") or 0)
                eng = sum(float(m.get(k) or 0) for k in ("likes", "comments", "shares", "saved"))
                rows.append({"p": p, "c": p.content, "views": views, "eng": eng, "rate": (eng / views * 100) if views else None, "m": m})
                t = totals.setdefault(p.platform, {"posts": 0, "views": 0, "eng": 0})
                t["posts"] += 1
                t["views"] += views
                t["eng"] += eng
            max_views = max((r["views"] for r in rows), default=0) or 1
            return render(request, "analytics.html", rows=rows, totals=totals, days=days, max_views=max_views)

    @app.post("/analytics/refresh")
    async def analytics_refresh(request: Request) -> Response:
        with session_scope() as s:
            ids = s.scalars(
                select(Publication.id).where(Publication.status == "published", Publication.published_at >= utcnow() - timedelta(days=60))
            ).all()
        n = 0
        for pid in ids:
            if await asyncio.to_thread(publisher.refresh_metrics, pid):
                n += 1
        flash(request, f"Zaktualizowano statystyki {n}/{len(ids)} publikacji")
        return back(request, "/analytics")

    # ------------------------------------------------------------------ ustawienia / diagnostyka

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request) -> HTMLResponse:
        try:
            ffmpeg.require_ffmpeg()
            ff = True
        except ffmpeg.RenderError:
            ff = False
        with session_scope() as s:
            autopilot = bool(get_setting(s, "autopilot", settings.autopilot))
        from .. import claude_code

        cc = claude_code.info()
        checks = [
            ("Agent: Claude Code" if settings.offline else "Agent: API Claude",
             cc["registered"] or cc["workspace_exists"] if settings.offline else settings.api_enabled,
             ("Połączony - narzędzia ReelForge są dostępne w Claude Code." if cc["registered"] or cc["workspace_exists"]
              else "Niepołączony - kliknij „Połącz z Claude Code” w karcie Claude Code.") if settings.offline
             else ("Klucz API ustawiony." if settings.api_enabled else "Brak klucza API - wklej go albo włącz tryb offline.")),
            ("ffmpeg", ff, "Wymagany do renderowania wideo (dołączony do programu)."),
            ("Publiczny adres (REELFORGE_PUBLIC_BASE_URL)", bool(settings.base_url), "Wymagany do publikacji zdjęć/karuzel na Instagramie i TikToku oraz do OAuth na serwerze."),
            ("Aplikacja Meta (META_APP_ID/SECRET)", bool(settings.meta_app_id and settings.meta_app_secret), "Instagram + Facebook."),
            ("Aplikacja TikTok (TIKTOK_CLIENT_KEY/SECRET)", bool(settings.tiktok_client_key and settings.tiktok_client_secret), "TikTok."),
            ("Hasło panelu (REELFORGE_ADMIN_PASSWORD)", bool(settings.admin_password), "Zalecane, gdy panel jest dostępny z internetu."),
            ("Własny klucz szyfrowania (REELFORGE_SECRET_KEY)", settings.secret_key != "dev-change-me", "Szyfruje tokeny kont - ustaw losową wartość."),
            ("Harmonogram publikacji", scheduler.running, scheduler.last_error or "Działa w tle."),
        ]
        from ..services import speech, voice

        ms = speech.model_status()
        local = ms["selected"] in ms["bundled"] or ms["selected"] in ms["downloaded"]
        checks.insert(2, ("Automatyczne napisy (offline)", speech.available() and ms["offline_ready"],
                          f"Model '{ms['selected']}' " + ("na dysku - działa bez internetu." if local else
                          f"pobierany przy pierwszym użyciu; bez internetu działa wbudowany ({', '.join(ms['bundled']) or 'brak'}).")))
        off = voice.offline_voices()
        checks.insert(3, ("Lektor offline", bool(off), (", ".join(v.label.split(" · ")[0] for v in off[:4]) + " - bez internetu.") if off
                          else "Brak głosów Windows - działają głosy online (wymagają internetu)."))
        values = {k: os.environ.get(k, "") for k in EDITABLE_KEYS}
        for k, attr in (("ANTHROPIC_API_KEY", "anthropic_api_key"), ("META_APP_ID", "meta_app_id"), ("META_APP_SECRET", "meta_app_secret"),
                        ("TIKTOK_CLIENT_KEY", "tiktok_client_key"), ("TIKTOK_CLIENT_SECRET", "tiktok_client_secret"),
                        ("REELFORGE_PUBLIC_BASE_URL", "public_base_url"), ("REELFORGE_AI_MODEL", "ai_model"), ("REELFORGE_AI_EFFORT", "ai_effort"),
                        ("TIKTOK_POST_MODE", "tiktok_post_mode"), ("REELFORGE_WHISPER_MODEL", "whisper_model"), ("REELFORGE_TTS_VOICE", "tts_voice"),
                        ("REELFORGE_TIMEZONE", "timezone"), ("REELFORGE_ADMIN_PASSWORD", "admin_password")):
            values[k] = values[k] or str(getattr(settings, attr) or "")
        values["REELFORGE_OFFLINE"] = "1" if settings.offline else "0"
        return render(request, "settings.html", checks=checks, autopilot=autopilot, settings=settings, values=values,
                      env_path=str(user_env_path().resolve()), voices=voice.voice_options(), ff_version=ffmpeg.version(), cc=cc)

    @app.post("/settings/claude-code/register")
    def claude_code_register(request: Request) -> Response:
        from .. import claude_code

        try:
            claude_code.register()
            flash(request, "Połączono: ReelForge jest dostępny w Claude Code (każdy projekt). Uruchom ponownie Claude Code, jeśli był otwarty.")
        except Exception as exc:  # noqa: BLE001
            flash(request, f"Nie udało się połączyć automatycznie: {exc}", "error")
        return RedirectResponse(request.headers.get("referer") or "/settings#claude-code", status_code=303)

    @app.post("/settings/claude-code/workspace")
    def claude_code_workspace(request: Request) -> Response:
        from .. import claude_code

        try:
            ws = claude_code.create_workspace()
            if os.name == "nt" and settings.desktop:
                os.startfile(ws)  # type: ignore[attr-defined]
            flash(request, f"Folder roboczy gotowy: {ws} - otwórz go w Claude Code (VS Code: Plik → Otwórz folder).")
        except OSError as exc:
            flash(request, f"Nie udało się utworzyć folderu: {exc}", "error")
        return RedirectResponse(request.headers.get("referer") or "/settings#claude-code", status_code=303)

    @app.post("/api/content/{cid}/caption-suggest")
    def caption_suggest(cid: str) -> JSONResponse:
        """Opis posta z wbudowanego copywritera (offline) - z tekstów na ekranie, profilu marki i hashtagów."""
        import random as _random

        from ..services import copywriter

        with session_scope() as s:
            c = s.get(ContentItem, cid)
            if c is None:
                return JSONResponse({"error": "Nie ma takiej treści"}, status_code=404)
            brand = load_brand(s)
            text = copywriter.caption_for(brand, c.title, copywriter.texts_from_spec(c.spec or {}), c.kind,
                                          seed=_random.randrange(1, 100_000))
        return JSONResponse({"caption": text})

    @app.post("/settings/config")
    async def settings_config(request: Request) -> Response:
        form = await request.form()
        updates = {}
        for k in EDITABLE_KEYS:
            if k in form:
                v = str(form.get(k, "")).strip()
                # puste pole sekretu = bez zmian (wartości nie odsyłamy do przeglądarki)
                if k in SECRET_KEYS and not v:
                    continue
                updates[k] = v
        if form.get("clear_admin_password") == "1":
            updates["REELFORGE_ADMIN_PASSWORD"] = ""
        if "REELFORGE_AI_EFFORT" in updates and updates["REELFORGE_AI_EFFORT"] not in ("low", "medium", "high", "xhigh", "max"):
            updates.pop("REELFORGE_AI_EFFORT")
        if "REELFORGE_OFFLINE" in updates and updates["REELFORGE_OFFLINE"] not in ("0", "1"):
            updates.pop("REELFORGE_OFFLINE")
        if "TIKTOK_POST_MODE" in updates and updates["TIKTOK_POST_MODE"] not in ("inbox", "direct"):
            updates.pop("TIKTOK_POST_MODE")
        if updates.get("REELFORGE_PUBLIC_BASE_URL") and not updates["REELFORGE_PUBLIC_BASE_URL"].startswith("https://"):
            flash(request, "Publiczny adres musi zaczynać się od https://", "error")
            return RedirectResponse("/settings#config", status_code=303)
        try:
            save_user_config(updates)
        except OSError as exc:
            flash(request, f"Nie udało się zapisać ustawień: {exc}", "error")
            return RedirectResponse("/settings#config", status_code=303)
        if updates.get("REELFORGE_ADMIN_PASSWORD"):
            request.session["auth"] = True  # nie wylogowujemy osoby, która ustawia hasło
        flash(request, "Zapisano ustawienia")
        return RedirectResponse("/settings#config", status_code=303)

    from .studio_routes import register as register_studio

    register_studio(app, render, flash)
    from .fx_routes import register as register_fx

    register_fx(app)
    from .director_routes import register as register_director

    register_director(app, render)
    return app
