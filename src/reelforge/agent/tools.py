"""Narzędzia agenta: definicje (JSON Schema) i ich wykonanie."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select

from ..brand import BrandKit, load_brand, save_brand
from ..config import get_settings
from ..db import Account, Asset, ContentItem, Publication, PublicationStatus, get_setting, session_scope, utcnow
from ..platforms import captions as cap
from ..platforms.base import PlatformError
from ..render.graphics import GraphicSpec
from ..render.storyboard import Storyboard
from ..services import content as content_svc
from ..services import publisher
from ..services.accounts import account_health
from ..services.assets import make_thumbnail, thumb_path
from ..storage import abs_media
from ..render import ffmpeg


class ToolError(Exception):
    """Błąd zwracany modelowi jako is_error (model może go naprawić)."""


@dataclass
class ToolContext:
    session_id: str
    emit: Callable[[str, dict[str, Any]], None] = lambda _t, _d: None
    created: list[str] = field(default_factory=list)


@dataclass
class ToolOutput:
    content: list[dict[str, Any]]
    content_id: str | None = None

    @classmethod
    def text(cls, data: Any, content_id: str | None = None) -> "ToolOutput":
        txt = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, default=str, indent=1)
        return cls([{"type": "text", "text": txt}], content_id)


def _img_block(path: Any) -> dict[str, Any]:
    data = base64.standard_b64encode(open(path, "rb").read()).decode()
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}}


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _local(dt: datetime | None) -> str | None:
    return dt.astimezone(_tz()).strftime("%Y-%m-%d %H:%M") if dt else None


def _autopilot() -> bool:
    with session_scope() as s:
        return bool(get_setting(s, "autopilot", get_settings().autopilot))


# --------------------------------------------------------------------------- handlery


def get_brand(ctx: ToolContext, _inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        b = load_brand(s)
    return ToolOutput.text({"brand": b.model_dump(), "configured": b.is_configured()})


def update_brand(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    fields = inp.get("fields") or {}
    with session_scope() as s:
        cur = load_brand(s).model_dump()
        unknown = set(fields) - set(cur)
        if unknown:
            raise ToolError(f"Nieznane pola: {', '.join(sorted(unknown))}")
        cur.update(fields)
        try:
            b = BrandKit.model_validate(cur)
        except ValidationError as exc:
            raise ToolError(content_svc.format_validation(exc)) from exc
        save_brand(s, b)
    ctx.emit("brand_updated", {})
    return ToolOutput.text({"ok": True, "brand": b.model_dump()})


def list_assets(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    q = (inp.get("query") or "").lower()
    with session_scope() as s:
        stmt = select(Asset).order_by(Asset.created_at.desc())
        if inp.get("kind"):
            stmt = stmt.where(Asset.kind == inp["kind"])
        rows = s.scalars(stmt).all()
        out = []
        for a in rows:
            hay = f"{a.filename} {a.description} {' '.join(a.tags or [])}".lower()
            if q and q not in hay:
                continue
            out.append(
                {
                    "id": a.id,
                    "kind": a.kind,
                    "file": a.filename,
                    "description": a.description or "(brak opisu - obejrzyj view_asset)",
                    "tags": a.tags,
                    "size": f"{a.width}x{a.height}" if a.width else None,
                    "orientation": ("pion" if a.height > a.width else "poziom" if a.width > a.height else "kwadrat") if a.width and a.height else None,
                    "duration_s": round(a.duration, 1) if a.duration else None,
                    "is_logo": bool(a.is_logo),
                }
            )
    return ToolOutput.text({"count": len(out), "assets": out[:200]})


def view_asset(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    aid = inp["asset_id"]
    with session_scope() as s:
        a = s.get(Asset, aid)
        if a is None:
            raise ToolError(f"Brak zasobu {aid}")
        meta = {"id": a.id, "kind": a.kind, "file": a.filename, "description": a.description, "duration_s": a.duration, "size": f"{a.width}x{a.height}"}
        if a.kind == "audio":
            return ToolOutput.text({**meta, "info": "Plik audio - nie da się go obejrzeć. Oceń po nazwie/opisie."})
        if a.kind == "video" and a.duration:
            from ..render.video import contact_sheet

            dest = get_settings().work_dir / f"asset_sheet_{a.id}.jpg"
            if not dest.exists():
                contact_sheet(abs_media(a.path), a.duration, dest, frames=4, width=200)
            return ToolOutput([_img_block(dest), {"type": "text", "text": json.dumps(meta, ensure_ascii=False)}])
        tp = thumb_path(a.id)
        if not tp.exists():
            make_thumbnail(a)
    return ToolOutput([_img_block(tp), {"type": "text", "text": json.dumps(meta, ensure_ascii=False)}])


def describe_asset(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        a = s.get(Asset, inp["asset_id"])
        if a is None:
            raise ToolError("Brak zasobu")
        a.description = inp.get("description", a.description)[:1000]
        if inp.get("tags") is not None:
            a.tags = [str(t)[:40] for t in inp["tags"]][:20]
    return ToolOutput.text({"ok": True})


def _render_and_report(ctx: ToolContext, item_id: str) -> ToolOutput:
    ctx.emit("render_start", {"content_id": item_id})
    try:
        item = content_svc.render(item_id, progress=lambda m: ctx.emit("progress", {"content_id": item_id, "message": m}))
    except Exception as exc:  # noqa: BLE001
        ctx.emit("render_failed", {"content_id": item_id, "error": str(exc)[:500]})
        raise ToolError(f"Renderowanie nie powiodło się: {exc}") from exc
    ctx.emit("render_done", {"content_id": item_id})
    if item_id not in ctx.created:
        ctx.created.append(item_id)
    info = {
        "content_id": item.id,
        "title": item.title,
        "kind": item.kind,
        "status": item.status,
        "duration_s": round(item.duration, 1) if item.duration else None,
        "files": len(item.outputs),
        "next": "Oceń podgląd. Jeśli OK - set_captions, potem (na prośbę użytkownika) schedule_publication.",
    }
    blocks: list[dict[str, Any]] = []
    try:
        sheet = content_svc.preview_sheet(item)
        if sheet:
            blocks.append(_img_block(sheet))
    except (ffmpeg.RenderError, OSError):
        pass
    blocks.append({"type": "text", "text": json.dumps(info, ensure_ascii=False)})
    return ToolOutput(blocks, item.id)


def create_video(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    kind = inp.get("kind", "reel")
    if kind not in ("reel", "sales_video", "story"):
        raise ToolError("kind musi być: reel, sales_video lub story")
    with session_scope() as s:
        try:
            item = content_svc.create(s, kind, inp.get("title", ""), inp["storyboard"], brief=inp.get("brief", ""), created_by="agent")
        except content_svc.ContentError as exc:
            raise ToolError(str(exc)) from exc
        iid = item.id
    return _render_and_report(ctx, iid)


def create_graphics(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    kind = inp.get("kind", "post")
    if kind not in ("post", "carousel", "story"):
        raise ToolError("kind musi być: post, carousel lub story")
    with session_scope() as s:
        try:
            item = content_svc.create(s, kind, inp.get("title", ""), inp["spec"], brief=inp.get("brief", ""), created_by="agent")
        except content_svc.ContentError as exc:
            raise ToolError(str(exc)) from exc
        iid = item.id
    return _render_and_report(ctx, iid)


def update_content(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    cid = inp["content_id"]
    new_spec = inp.get("storyboard") or inp.get("spec")
    with session_scope() as s:
        item = s.get(ContentItem, cid)
        if item is None:
            raise ToolError(f"Brak treści {cid}")
        if inp.get("title"):
            item.title = inp["title"][:255]
        if not new_spec:
            return ToolOutput.text({"ok": True, "content_id": cid, "info": "Zmieniono tylko tytuł"})
        try:
            content_svc.update_spec(s, item, new_spec)
        except content_svc.ContentError as exc:
            raise ToolError(str(exc)) from exc
    return _render_and_report(ctx, cid)


def set_captions(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    cid = inp["content_id"]
    caps = {k: v for k, v in (inp.get("captions") or {}).items() if k in ("default", "instagram", "facebook", "tiktok") and v}
    if not caps:
        raise ToolError("Podaj co najmniej jeden opis (default/instagram/facebook/tiktok)")
    with session_scope() as s:
        item = s.get(ContentItem, cid)
        if item is None:
            raise ToolError(f"Brak treści {cid}")
        item.captions = {**(item.captions or {}), **caps}
        if inp.get("hashtags") is not None:
            item.hashtags = cap.normalize_tags(inp["hashtags"])[:30]
        result = {}
        for platform in ("instagram", "tiktok", "facebook"):
            final = publisher.caption_for(s, item, platform)
            result[platform] = {"chars": len(final), "issues": cap.validate(final, platform)}
    ctx.emit("content_updated", {"content_id": cid})
    return ToolOutput.text({"ok": True, "content_id": cid, "final_captions_check": result})


def list_content(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        stmt = select(ContentItem).order_by(ContentItem.created_at.desc()).limit(min(int(inp.get("limit", 30)), 100))
        if inp.get("status"):
            stmt = stmt.where(ContentItem.status == inp["status"])
        if inp.get("kind"):
            stmt = stmt.where(ContentItem.kind == inp["kind"])
        rows = [
            {
                "id": c.id,
                "kind": c.kind,
                "title": c.title,
                "status": c.status,
                "duration_s": round(c.duration, 1) if c.duration else None,
                "has_captions": bool(c.captions),
                "planned_for": _local(c.planned_for),
                "publications": [f"{p.platform}:{p.status}" for p in c.publications],
                "created": _local(c.created_at),
            }
            for c in s.scalars(stmt).all()
        ]
    return ToolOutput.text({"content": rows})


def get_content(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        c = s.get(ContentItem, inp["content_id"])
        if c is None:
            raise ToolError("Brak treści")
        data = {
            "id": c.id,
            "kind": c.kind,
            "title": c.title,
            "status": c.status,
            "error": c.error or None,
            "brief": c.brief,
            "spec": c.spec,
            "captions": c.captions,
            "hashtags": c.hashtags,
            "duration_s": c.duration,
            "publications": [
                {"id": p.id, "platform": p.platform, "status": p.status, "at": _local(p.scheduled_at), "link": p.permalink, "error": p.last_error or None}
                for p in c.publications
            ],
        }
    return ToolOutput.text(data)


def list_accounts(ctx: ToolContext, _inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        rows = [
            {"id": a.id, "platform": a.platform, "name": a.name, "username": a.username, "active": bool(a.active), "health": account_health(a)}
            for a in s.scalars(select(Account).order_by(Account.platform)).all()
        ]
    hint = None if rows else "Brak połączonych kont - użytkownik musi je połączyć w zakładce Konta."
    return ToolOutput.text({"accounts": rows, "hint": hint})


def tiktok_creator_info(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        acc = s.get(Account, inp["account_id"])
        if acc is None or acc.platform != "tiktok":
            raise ToolError("To nie jest konto TikTok")
        try:
            with publisher.platform_client(s, acc) as c:
                return ToolOutput.text(c.creator_info())
        except PlatformError as exc:
            raise ToolError(str(exc)) from exc


def _parse_when(value: str) -> datetime:
    v = (value or "").strip().lower()
    if v in ("", "now", "teraz"):
        return utcnow()
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ToolError(f"Nieprawidłowa data '{value}'. Użyj ISO, np. 2026-05-04T18:30") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_tz())
    if dt < utcnow() - timedelta(minutes=5):
        raise ToolError("Data publikacji jest w przeszłości")
    return dt


def schedule_publication(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    when = _parse_when(inp.get("publish_at", "now"))
    approved = _autopilot()
    results = []
    with session_scope() as s:
        item = s.get(ContentItem, inp["content_id"])
        if item is None:
            raise ToolError("Brak treści")
        for acc_id in inp.get("account_ids") or []:
            acc = s.get(Account, acc_id)
            if acc is None:
                results.append({"account_id": acc_id, "error": "Brak konta"})
                continue
            opts: dict[str, Any] = {}
            if acc.platform == "tiktok" and inp.get("tiktok_privacy_level"):
                opts["privacy_level"] = inp["tiktok_privacy_level"]
            if acc.platform == "instagram" and inp.get("share_to_feed") is not None:
                opts["share_to_feed"] = bool(inp["share_to_feed"])
            try:
                pub = publisher.schedule(s, item, acc, when, options=opts, approved=approved, created_by="agent")
                results.append({"publication_id": pub.id, "platform": acc.platform, "account": acc.name, "status": pub.status, "at": _local(pub.scheduled_at)})
            except (publisher.PublishError, PlatformError) as exc:
                results.append({"account_id": acc_id, "platform": acc.platform, "error": str(exc)})
        if when and item.planned_for is None:
            item.planned_for = when
    if not results:
        raise ToolError("Podaj account_ids (list_accounts)")
    ctx.emit("publications_changed", {})
    note = (
        "Autopilot włączony - publikacje wyjdą automatycznie o czasie."
        if approved
        else "Publikacje czekają na akceptację użytkownika (Pulpit / Kalendarz -> Zatwierdź)."
    )
    return ToolOutput.text({"results": results, "note": note})


def list_publications(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        stmt = select(Publication).order_by(Publication.scheduled_at.desc()).limit(min(int(inp.get("limit", 40)), 200))
        if inp.get("status"):
            stmt = stmt.where(Publication.status == inp["status"])
        rows = [
            {
                "id": p.id,
                "content_id": p.content_id,
                "title": p.content.title if p.content else "",
                "platform": p.platform,
                "status": p.status,
                "at": _local(p.scheduled_at),
                "link": p.permalink or None,
                "error": p.last_error or None,
                "metrics": p.metrics or None,
            }
            for p in s.scalars(stmt).all()
        ]
    return ToolOutput.text({"publications": rows})


def cancel_publication(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    with session_scope() as s:
        p = s.get(Publication, inp["publication_id"])
        if p is None:
            raise ToolError("Brak publikacji")
        if p.status not in (PublicationStatus.pending_approval.value, PublicationStatus.scheduled.value, PublicationStatus.failed.value):
            raise ToolError(f"Nie można anulować publikacji w statusie {p.status}")
        p.status = PublicationStatus.cancelled.value
    ctx.emit("publications_changed", {})
    return ToolOutput.text({"ok": True})


def get_performance(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    days = int(inp.get("days", 30))
    since = utcnow() - timedelta(days=days)
    with session_scope() as s:
        pubs = s.scalars(
            select(Publication).where(Publication.status == PublicationStatus.published.value, Publication.published_at >= since)
        ).all()
        rows = []
        for p in pubs:
            m = p.metrics or {}
            views = m.get("views") or m.get("reach") or 0
            eng = sum(int(m.get(k) or 0) for k in ("likes", "comments", "shares", "saved"))
            rows.append(
                {
                    "title": p.content.title if p.content else "",
                    "kind": p.content.kind if p.content else "",
                    "platform": p.platform,
                    "published": _local(p.published_at),
                    "views_or_reach": views,
                    "engagement": eng,
                    "engagement_rate": round(eng / views * 100, 2) if views else None,
                    "metrics": m,
                }
            )
    rows.sort(key=lambda r: r["views_or_reach"], reverse=True)
    summary: dict[str, Any] = {}
    for r in rows:
        key = f"{r['platform']}/{r['kind']}"
        agg = summary.setdefault(key, {"posts": 0, "views_or_reach": 0, "engagement": 0})
        agg["posts"] += 1
        agg["views_or_reach"] += r["views_or_reach"]
        agg["engagement"] += r["engagement"]
    return ToolOutput.text({"days": days, "published": len(rows), "by_platform_kind": summary, "top": rows[:10], "bottom": rows[-5:] if len(rows) > 10 else []})


def save_content_plan(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    saved = []
    with session_scope() as s:
        for it in inp.get("items") or []:
            planned = None
            if it.get("planned_for"):
                try:
                    planned = _parse_when(it["planned_for"])
                except ToolError:
                    planned = None
            item = content_svc.create(
                s, "idea", it.get("title", "Pomysł"), {"format_hint": it.get("kind", "reel")}, brief=it.get("brief", ""), created_by="agent"
            )
            item.planned_for = planned
            saved.append({"id": item.id, "title": item.title, "planned_for": _local(planned)})
    ctx.emit("content_updated", {})
    return ToolOutput.text({"saved": saved, "info": "Pomysły zapisane w planie treści (Treści -> Pomysły)."})


# --------------------------------------------------------------------------- studio: lektor, napisy, cisza, rytm


def generate_voiceover(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import voice

    with session_scope() as s:
        try:
            a = voice.synthesize(s, inp["text"], inp.get("voice"), int(inp.get("rate", 0) or 0),
                                 progress=lambda m: ctx.emit("progress", {"message": m}))
        except (voice.VoiceError, ValueError) as exc:
            raise ToolError(str(exc)) from exc
        return ToolOutput.text({
            "asset_id": a.id, "duration_s": round(a.duration or 0, 2),
            "info": "Dodano do biblioteki. Użyj jako storyboard.voiceover {asset_id}; dopasuj sumę scen do długości nagrania (+0,5 s), potem auto_subtitles.",
        })


def auto_subtitles(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import speech

    cid = inp["content_id"]
    with session_scope() as s:
        item = s.get(ContentItem, cid)
        if item is None or content_svc.spec_type(item.kind, item.spec) != "video":
            raise ToolError("auto_subtitles działa tylko dla treści wideo")
        sb = Storyboard.model_validate(item.spec)
        try:
            cues = speech.auto_subtitles(s, sb, lambda m: ctx.emit("progress", {"content_id": cid, "message": m}))
        except speech.SpeechError as exc:
            raise ToolError(str(exc)) from exc
        spec = dict(item.spec)
        spec["subtitles"] = [c.model_dump() for c in cues]
        if inp.get("style"):
            spec["subtitle_style"] = inp["style"]
        elif spec.get("subtitle_style", "classic") == "classic":
            spec["subtitle_style"] = "karaoke"
        if inp.get("position"):
            spec["subtitle_position"] = inp["position"]
        try:
            content_svc.update_spec(s, item, spec)
        except content_svc.ContentError as exc:
            raise ToolError(str(exc)) from exc
    out = _render_and_report(ctx, cid)
    out.content.append({"type": "text", "text": f"Dodano {len(cues)} napisów: " + " | ".join(c.text for c in cues[:12])})
    return out


def remove_silence(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import editing
    from ..services.assets import AssetError

    with session_scope() as s:
        a = s.get(Asset, inp["asset_id"])
        if a is None:
            raise ToolError("Brak zasobu")
        try:
            new, removed = editing.remove_silence(s, a, float(inp.get("threshold_db", -35)), float(inp.get("min_silence", 0.45)),
                                                  progress=lambda m: ctx.emit("progress", {"message": m}))
        except (AssetError, ffmpeg.RenderError) as exc:
            raise ToolError(str(exc)) from exc
        return ToolOutput.text({"asset_id": new.id, "duration_s": round(new.duration or 0, 2), "removed_s": removed})


def analyze_music(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..render.beats import analyze

    with session_scope() as s:
        a = s.get(Asset, inp["asset_id"])
        if a is None or a.kind not in ("audio", "video"):
            raise ToolError("Podaj ID pliku audio")
        path, dur = abs_media(a.path), a.duration
    try:
        info = analyze(path, start=float(inp.get("start", 0) or 0), duration=60)
    except ffmpeg.RenderError as exc:
        raise ToolError(str(exc)) from exc
    beat = 60 / info.bpm if info.bpm else 0.5
    return ToolOutput.text({
        "bpm": info.bpm, "beat_s": round(beat, 3), "rhythm_strength": info.strength, "duration_s": dur,
        "first_beats": info.beats[:16],
        "tip": f"Sceny po {round(beat * 4, 2)} s (4 beaty) lub {round(beat * 2, 2)} s (2 beaty); włącz beat_sync.",
    })


def analyze_footage(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import director

    ids = [str(x) for x in inp["asset_ids"]][:60]
    with session_scope() as s:
        q = director.questions(s, ids, lambda m: ctx.emit("progress", {"message": m}))
    return ToolOutput.text({
        "ujecia": q["clips"], "pytania_do_tworcy": [{"pytanie": x["question"], "dlaczego": x["why"]} for x in q["questions"]],
        "sugerowana_max_dlugosc_s": q["suggested_max_length"], "paleta": q["palette"],
        "wskazowka": "Energia/jakość pomagają wybrać otwarcie i kulminację. Zapytaj twórcę o brakujące decyzje, potem direct_reel.",
    })


def direct_reel(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import director

    data = {k: v for k, v in inp.items() if v is not None}
    data.setdefault("use_ai", False)  # teksty pisze agent sam (pola hook/message/cta) - bez drugiego wywołania modelu
    try:
        brief = director.Brief.model_validate(data)
    except Exception as exc:  # noqa: BLE001
        raise ToolError(f"Nieprawidłowy brief: {exc}") from exc
    with session_scope() as s:
        try:
            res = director.direct(s, brief, progress=lambda m: ctx.emit("progress", {"message": m}), render=False)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
    outs = []
    for cid in res.content_ids:
        outs.append(_render_and_report(ctx, cid))
    blocks: list[dict[str, Any]] = []
    for o in outs:
        blocks += o.content
    blocks.append({"type": "text", "text": json.dumps({"warianty": res.plans, "next": "Oceń warianty jak montażysta. Poprawki: update_content (scenariusz zawiera przejścia, efekty i muzykę)."}, ensure_ascii=False)})
    return ToolOutput(blocks, res.content_ids[0] if res.content_ids else None)


def compose_music(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..render import music as composer
    from ..services import music as music_svc

    style = inp.get("style", "energy")
    if style not in composer.STYLES:
        raise ToolError(f"Styl: {', '.join(composer.STYLES)}")
    with session_scope() as s:
        asset, plan, comp = music_svc.generate(
            s, style, float(inp.get("duration", 20)), seed=inp.get("seed"), bpm=inp.get("bpm"),
            energy=float(inp.get("energy", 0.6)), title=inp.get("title", ""),
        )
        return ToolOutput.text({
            "asset_id": asset.id, "styl": composer.STYLES[style].label, "bpm": plan.bpm, "tonacja": comp.key_name,
            "drop_s": plan.drop_times(), "dlugosc_s": round(plan.duration, 2),
            "wskazowka": f"Beat = {60 / plan.bpm:.3f} s. Cięcia na wielokrotnościach beatu, kulminacja na dropie. Utwór jest oryginalny i wolny od licencji.",
        })


def list_styles(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    """Katalog możliwości montażu: klucz -> nazwa. Bez parametru zwraca style montażu i listę sekcji."""
    from ..render import fonts, music as composer
    from ..services import editstyles
    from ..web.fx_routes import options

    o = options()
    grp = {"transitions": "transitionGroups", "effects": "effectGroups"}

    def rows(key: str) -> Any:
        if key == "presets":
            return {k: {"nazwa": v["label"], "czcionka": v["font"], "efekt": v["effect"], "animacja": v["animation"]} for k, v in o["presets"].items()}
        if key in grp:
            return {label: {r[0]: r[1] for r in o[key] if r[2] == g} for g, label in o[grp[key]]}
        return {r[0]: r[1] for r in o[key]}

    sections: dict[str, Callable[[], Any]] = {
        "style_montazu": lambda: {e["key"]: f"{e['label']} - {e['hint']}" for e in editstyles.options()},
        "przejscia": lambda: rows("transitions"), "efekty": lambda: rows("effects"), "filtry": lambda: rows("looks"),
        "ruch_kamery": lambda: rows("motions"), "kadry": lambda: rows("fits"), "rampy_predkosci": lambda: rows("ramps"),
        "style_tekstu": lambda: rows("presets"), "czcionki": lambda: {f["key"]: f"{f['label']} ({f['category']})" for f in fonts.options(system=False)},
        "animacje_wejscia": lambda: rows("animations"), "animacje_wyjscia": lambda: rows("outs"), "ruch_tekstu": lambda: rows("loops"),
        "efekty_liter": lambda: rows("textEffects"), "tla_tekstu": lambda: rows("boxes"), "napisy": lambda: rows("subStyles"),
        "dzwieki": lambda: rows("sfx"), "muzyka": lambda: {k: s.label for k, s in composer.STYLES.items()},
    }
    want = inp.get("sections") or []
    unknown = [k for k in want if k not in sections]
    if unknown:
        raise ToolError(f"Nieznane sekcje: {', '.join(unknown)}. Dostępne: {', '.join(sections)}")
    if not want:
        return ToolOutput.text({"style_montazu": sections["style_montazu"](), "pozostale_sekcje": [k for k in sections if k != "style_montazu"]})
    return ToolOutput.text({k: sections[k]() for k in want})


def restyle_video(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    from ..services import editstyles

    key = inp["edit_style"]
    if key not in editstyles.EDIT_STYLES:
        raise ToolError(f"Styl montażu: {', '.join(editstyles.EDIT_STYLES)}")
    cid = inp["content_id"]
    with session_scope() as s:
        item = s.get(ContentItem, cid)
        if item is None:
            raise ToolError(f"Brak treści {cid}")
        if content_svc.spec_type(item.kind, item.spec) != "video":
            raise ToolError("Styl montażu można nałożyć tylko na wideo")
        spec = editstyles.restyle(item.spec, key, int(inp.get("seed") or 1))
        try:
            if inp.get("as_copy"):
                item = content_svc.create(s, item.kind, f"{item.title} · {editstyles.EDIT_STYLES[key].label}", spec, brief=item.brief or "", created_by="agent")
                cid = item.id
            else:
                content_svc.update_spec(s, item, spec)
        except content_svc.ContentError as exc:
            raise ToolError(str(exc)) from exc
    return _render_and_report(ctx, cid)


def delete_items(ctx: ToolContext, inp: dict[str, Any]) -> ToolOutput:
    """Usuwa pliki z biblioteki i/lub treści. Bez confirm=true tylko pokazuje, co by zniknęło."""
    from ..services import assets as assets_svc

    aids, cids = list(dict.fromkeys(inp.get("asset_ids") or [])), list(dict.fromkeys(inp.get("content_ids") or []))
    if not aids and not cids:
        raise ToolError("Podaj asset_ids lub content_ids")
    with session_scope() as s:
        used = assets_svc.usage(s, aids)
        files = [a for a in (s.get(Asset, i) for i in aids) if a is not None]
        items = [c for c in (s.get(ContentItem, i) for i in cids) if c is not None]
        report: dict[str, Any] = {
            "pliki": [{"id": a.id, "nazwa": a.filename, "uzywany_w": used.get(a.id, [])} for a in files],
            "tresci": [{"id": c.id, "tytul": c.title, "status": c.status, "publikacje": len(c.publications)} for c in items],
            "nie_znaleziono": [i for i in aids if s.get(Asset, i) is None] + [i for i in cids if s.get(ContentItem, i) is None],
        }
        if inp.get("confirm") is not True:
            return ToolOutput.text({"usunieto": False, "do_usuniecia": report,
                                    "next": "Pokaż użytkownikowi tę listę. Po jego wyraźnej zgodzie wywołaj ponownie z confirm=true. Tego nie da się cofnąć."})
        errors, gone = [], 0
        for c in items:
            why = content_svc.blocked_delete(c)
            if why:
                errors.append(why)
            else:
                content_svc.delete(s, c)
                gone += 1
        n, freed, errs = assets_svc.delete_many(s, aids)
        return ToolOutput.text({"usunieto": {"pliki": n, "tresci": gone}, "pozycje": report, "zwolniono_mb": round(freed / 1e6, 1), "bledy": errors + errs})


# --------------------------------------------------------------------------- definicje


def _schema(model: Any) -> dict[str, Any]:
    sch = model.model_json_schema()
    sch.pop("title", None)
    return sch


def tool_definitions() -> list[dict[str, Any]]:
    from ..render.music import STYLES as MUSIC_STYLES
    from ..services.editstyles import EDIT_STYLES

    sb = _schema(Storyboard)
    gs = _schema(GraphicSpec)
    tools: list[dict[str, Any]] = [
        {
            "name": "get_brand",
            "description": "Zwraca profil marki: oferta, odbiorcy, ton, kolory, hashtagi, zakazane słowa.",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "update_brand",
            "description": "Aktualizuje wybrane pola profilu marki (font - klucz czcionki używanej we wszystkich filmach; name, handle, website, industry, offer, audience, tone, language, cta_default, hashtags_core, banned_words, notes, primary_color, secondary_color, accent_color, text_color, dark_color, watermark, logo_asset_id). Używaj, gdy użytkownik poda nowe informacje o marce.",
            "input_schema": {
                "type": "object",
                "properties": {"fields": {"type": "object", "description": "Pola do zmiany i nowe wartości"}},
                "required": ["fields"],
            },
        },
        {
            "name": "list_assets",
            "description": "Lista plików w bibliotece (zdjęcia, klipy wideo, audio) z ID, opisem, rozmiarem i długością.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["image", "video", "audio"]},
                    "query": {"type": "string", "description": "Szukaj w nazwie, opisie i tagach"},
                },
            },
        },
        {
            "name": "view_asset",
            "description": "Pokazuje podgląd zasobu (zdjęcie albo kilka klatek wideo). Użyj, zanim wykorzystasz zasób w treści.",
            "input_schema": {"type": "object", "properties": {"asset_id": {"type": "string"}}, "required": ["asset_id"]},
        },
        {
            "name": "describe_asset",
            "description": "Zapisuje opis i tagi zasobu po jego obejrzeniu (przyspiesza dobór materiałów w przyszłości).",
            "input_schema": {
                "type": "object",
                "properties": {"asset_id": {"type": "string"}, "description": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}}},
                "required": ["asset_id", "description"],
            },
        },
        {
            "name": "create_video",
            "description": "Tworzy i renderuje wideo (rolka, film sprzedażowy lub relacja wideo; format 9:16, 4:5, 1:1 lub 16:9) ze scenariusza. Nazwy przejść, efektów, filtrów i stylów tekstu: list_styles. Zwraca ID treści i podgląd klatek do oceny. Render trwa od kilkunastu sekund do ~2 minut.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["reel", "sales_video", "story"]},
                    "title": {"type": "string", "description": "Roboczy tytuł (widoczny w panelu)"},
                    "brief": {"type": "string", "description": "Cel i założenia treści (1-3 zdania)"},
                    "storyboard": sb,
                },
                "required": ["kind", "title", "storyboard"],
            },
        },
        {
            "name": "create_graphics",
            "description": "Tworzy i renderuje grafiki: post (1 slajd 4:5), karuzelę (2-10 slajdów 4:5) lub relację graficzną (1 slajd 9:16). Zwraca ID i podgląd.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["post", "carousel", "story"]},
                    "title": {"type": "string"},
                    "brief": {"type": "string"},
                    "spec": gs,
                },
                "required": ["kind", "title", "spec"],
            },
        },
        {
            "name": "update_content",
            "description": "Poprawia istniejącą treść: nowy pełny storyboard (wideo) lub spec (grafiki) i ponowny render. Można też zmienić tytuł.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "content_id": {"type": "string"},
                    "title": {"type": "string"},
                    "storyboard": {"type": "object", "description": "Pełny nowy storyboard (dla wideo)"},
                    "spec": {"type": "object", "description": "Pełny nowy spec (dla grafik)"},
                },
                "required": ["content_id"],
            },
        },
        {
            "name": "set_captions",
            "description": "Zapisuje opisy publikacji. 'default' działa dla wszystkich platform; instagram/facebook/tiktok nadpisują go. Hashtagi doklejane automatycznie (z limitami platform). Zwraca kontrolę długości.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "content_id": {"type": "string"},
                    "captions": {
                        "type": "object",
                        "properties": {
                            "default": {"type": "string"},
                            "instagram": {"type": "string"},
                            "facebook": {"type": "string"},
                            "tiktok": {"type": "string"},
                        },
                    },
                    "hashtags": {"type": "array", "items": {"type": "string"}, "description": "Hashtagi tematyczne (bez stałych hashtagów marki)"},
                },
                "required": ["content_id", "captions"],
            },
        },
        {
            "name": "list_content",
            "description": "Lista treści (filtr po statusie: idea|rendering|ready|failed i typie).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["idea", "rendering", "ready", "failed", "archived"]},
                    "kind": {"type": "string", "enum": ["reel", "sales_video", "story", "post", "carousel", "idea"]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100},
                },
            },
        },
        {
            "name": "get_content",
            "description": "Szczegóły treści: scenariusz/spec, opisy, publikacje.",
            "input_schema": {"type": "object", "properties": {"content_id": {"type": "string"}}, "required": ["content_id"]},
        },
        {
            "name": "list_accounts",
            "description": "Połączone konta Instagram, Facebook i TikTok (ID potrzebne do planowania publikacji).",
            "input_schema": {"type": "object", "properties": {}},
        },
        {
            "name": "tiktok_creator_info",
            "description": "Dostępne poziomy prywatności i limity konta TikTok (sprawdź przed publikacją bezpośrednią).",
            "input_schema": {"type": "object", "properties": {"account_id": {"type": "string"}}, "required": ["account_id"]},
        },
        {
            "name": "schedule_publication",
            "description": "Planuje publikację gotowej treści na wybranych kontach. publish_at: data ISO w strefie użytkownika (np. 2026-05-04T18:30) albo 'now'. Bez autopilota publikacja czeka na akceptację użytkownika.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "content_id": {"type": "string"},
                    "account_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "publish_at": {"type": "string"},
                    "tiktok_privacy_level": {
                        "type": "string",
                        "enum": ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "FOLLOWER_OF_CREATOR", "SELF_ONLY"],
                    },
                    "share_to_feed": {"type": "boolean", "description": "Instagram: pokaż rolkę także w siatce profilu (domyślnie tak)"},
                },
                "required": ["content_id", "account_ids", "publish_at"],
            },
        },
        {
            "name": "list_publications",
            "description": "Publikacje (zaplanowane, oczekujące na akceptację, opublikowane, błędy) ze statystykami.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": [s.value for s in PublicationStatus]},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                },
            },
        },
        {
            "name": "cancel_publication",
            "description": "Anuluje zaplanowaną lub oczekującą publikację.",
            "input_schema": {"type": "object", "properties": {"publication_id": {"type": "string"}}, "required": ["publication_id"]},
        },
        {
            "name": "get_performance",
            "description": "Wyniki opublikowanych treści (wyświetlenia/zasięg, polubienia, komentarze, udostępnienia, zapisy) z ostatnich N dni - podstawa do rekomendacji.",
            "input_schema": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 365}}},
        },
        {
            "name": "save_content_plan",
            "description": "Zapisuje plan treści (pomysły z datami) w panelu, bez renderowania.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "items": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "kind": {"type": "string", "enum": ["reel", "sales_video", "story", "post", "carousel"]},
                                "brief": {"type": "string", "description": "Haczyk, główna myśl, CTA, potrzebne materiały"},
                                "planned_for": {"type": "string", "description": "Data ISO"},
                            },
                            "required": ["title", "kind", "brief"],
                        },
                    }
                },
                "required": ["items"],
            },
        },
        {
            "name": "generate_voiceover",
            "description": "Generuje lektora z tekstu i dodaje nagranie do biblioteki. Zapisuje czasy słów, więc auto_subtitles działa natychmiast. voice: 'auto' (domyślnie - najlepszy polski głos offline Windows, działa bez internetu), głosy offline 'win:Microsoft Adam' (mężczyzna), 'win:Microsoft Paulina' (kobieta), albo online (wymagają internetu, przy braku sieci program sam przechodzi na offline): pl-PL-ZofiaNeural, pl-PL-MarekNeural, en-US-AvaNeural, en-US-AndrewNeural, de-DE-KatjaNeural, uk-UA-PolinaNeural.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Pełny tekst lektora (naturalny język mówiony, bez emoji)"},
                    "voice": {"type": "string", "description": "auto | win:<nazwa> | sapi:<nazwa> | identyfikator głosu online"},
                    "rate": {"type": "integer", "minimum": -50, "maximum": 50, "description": "Tempo w % (np. 8 = trochę szybciej, dobre dla rolek)"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "auto_subtitles",
            "description": "Automatyczne napisy do filmu: rozpoznaje mowę z lektora i oryginalnego dźwięku klipów, zapisuje napisy w scenariuszu (z czasami słów) i renderuje film ponownie.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "content_id": {"type": "string"},
                    "style": {"type": "string", "enum": ["classic", "karaoke", "bold"]},
                    "position": {"type": "string", "enum": ["upper", "center", "lower"]},
                },
                "required": ["content_id"],
            },
        },
        {
            "name": "remove_silence",
            "description": "Wycina pauzy z nagrania wideo/audio (dynamiczny jump cut) i zapisuje nową wersję w bibliotece. Dla nagrań mówionych do kamery.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "asset_id": {"type": "string"},
                    "threshold_db": {"type": "number", "description": "Próg ciszy, domyślnie -35 dB (głośne tło: -30)"},
                    "min_silence": {"type": "number", "description": "Minimalna pauza do wycięcia w s (domyślnie 0.45)"},
                },
                "required": ["asset_id"],
            },
        },
        {
            "name": "analyze_footage",
            "description": "Analiza ujęć jak u montażysty: energia (ruch), jakość (ostrość, ekspozycja), kierunek ruchu kamery, "
                           "mowa w dźwięku, paleta barw, cięcia w klipie. Zwraca też pytania, które warto zadać twórcy.",
            "input_schema": {"type": "object", "properties": {"asset_ids": {"type": "array", "items": {"type": "string"}}}, "required": ["asset_ids"]},
        },
        {
            "name": "direct_reel",
            "description": "REŻYSER: montuje rolkę z zestawu ujęć jak profesjonalny montażysta - dramaturgia (haczyk, budowanie, "
                           "kulminacja na dropie, CTA), cięcia na beat, przejścia i efekty dobrane do emocji, najlepsze fragmenty klipów, "
                           "oryginalna muzyka skomponowana pod montaż i sound design. Najlepszy wybór, gdy użytkownik daje zbiór ujęć. "
                           "Teksty (hook, message, cta) napisz sam - krótko, konkretnie, bez klisz.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "asset_ids": {"type": "array", "items": {"type": "string"}},
                    "goal": {"type": "string", "enum": ["sprzedaz", "zasieg", "marka", "edukacja", "wydarzenie", "opinie"]},
                    "story": {"type": "string", "enum": ["auto", "problem_rozwiazanie", "przed_po", "pokaz", "kulisy", "lista", "nastroj", "zapowiedz"]},
                    "feeling": {"type": "string", "enum": ["energia", "luksus", "cieplo", "humor", "napiecie", "spokoj", "inspiracja", "nostalgia"]},
                    "pace": {"type": "string", "enum": ["spokojne", "rytmiczne", "dynamiczne", "szalone"]},
                    "length": {"type": "number", "description": "Docelowa długość w s (5-90)"},
                    "format": {"type": "string", "enum": ["9:16", "4:5", "1:1", "16:9"], "description": "16:9 = YouTube / reklama pozioma"},
                    "edit_style": {"type": "string", "enum": ["auto", *EDIT_STYLES], "description": "Styl montażu: przejścia, efekty, filtr, typografia i muzyka z jednego pomysłu. auto = dobrany do emocji. Opisy: list_styles"},
                    "hook": {"type": "string", "description": "Tekst haczyka na pierwszym ujęciu (max ~7 słów)"},
                    "message": {"type": "string", "description": "Komunikat na kulminacji (opcjonalnie)"},
                    "cta": {"type": "string"},
                    "text_amount": {"type": "string", "enum": ["brak", "minimum", "narracja"]},
                    "music": {"type": "string", "enum": ["generate", "library", "none"]},
                    "music_style": {"type": "string", "enum": list(MUSIC_STYLES)},
                    "music_asset_id": {"type": "string"},
                    "first_asset_id": {"type": "string", "description": "Ujęcie otwierające"},
                    "hero_asset_id": {"type": "string", "description": "Ujęcie kulminacji"},
                    "keep_audio": {"type": "boolean"},
                    "vertical_fit": {"type": "string", "enum": ["cover", "contain_blur"]},
                    "look": {"type": "string"},
                    "cinematic_bars": {"type": "boolean"},
                    "variants": {"type": "integer", "description": "1-3 warianty (A brief, B odważniej, C filmowo)"},
                    "title": {"type": "string"},
                },
                "required": ["asset_ids"],
            },
        },
        {
            "name": "restyle_video",
            "description": "Nakłada gotowy styl montażu na istniejący film: zmienia przejścia, efekty, filtr, kadry i typografię; treść, ujęcia, "
                           "długości i muzyka zostają. Renderuje od nowa. as_copy=true tworzy osobną wersję do porównania.",
            "input_schema": {"type": "object", "properties": {
                "content_id": {"type": "string"}, "edit_style": {"type": "string", "enum": list(EDIT_STYLES)},
                "as_copy": {"type": "boolean"}, "seed": {"type": "integer", "description": "Inny numer = inny dobór przejść w tym samym stylu"},
            }, "required": ["content_id", "edit_style"]},
        },
        {
            "name": "list_styles",
            "description": "Katalog możliwości montażu (klucze do scenariusza): style montażu, przejścia, efekty, filtry, czcionki, style i animacje "
                           "tekstu, napisy, dźwięki, muzyka. Bez parametru: style montażu i nazwy sekcji.",
            "input_schema": {"type": "object", "properties": {"sections": {"type": "array", "items": {"type": "string"}, "description":
                "style_montazu, przejscia, efekty, filtry, ruch_kamery, kadry, rampy_predkosci, style_tekstu, czcionki, animacje_wejscia, "
                "animacje_wyjscia, ruch_tekstu, efekty_liter, tla_tekstu, napisy, dzwieki, muzyka"}}},
        },
        {
            "name": "delete_items",
            "description": "Trwale usuwa pliki z biblioteki lub treści - TYLKO gdy użytkownik o to poprosi. Najpierw wywołaj bez confirm: zwróci listę "
                           "i miejsca użycia. confirm=true dopiero po wyraźnej zgodzie użytkownika na tę listę.",
            "input_schema": {"type": "object", "properties": {
                "asset_ids": {"type": "array", "items": {"type": "string"}}, "content_ids": {"type": "array", "items": {"type": "string"}},
                "confirm": {"type": "boolean"},
            }},
        },
        {
            "name": "compose_music",
            "description": "Komponuje oryginalny utwór (aranżacja na próbkach prawdziwych instrumentów i syntezatorach, miks i mastering) i dodaje go do biblioteki. "
                           "Ma intro, budowanie, kulminację i zakończenie. Style: " + ", ".join(f"{k} ({s.label})" for k, s in MUSIC_STYLES.items()) + ".",
            "input_schema": {"type": "object", "properties": {
                "style": {"type": "string", "enum": list(MUSIC_STYLES)}, "duration": {"type": "number"}, "bpm": {"type": "number"},
                "energy": {"type": "number", "description": "0-1"}, "seed": {"type": "integer"}, "title": {"type": "string"},
            }, "required": ["style", "duration"]},
        },
        {
            "name": "analyze_music",
            "description": "Analizuje rytm utworu: tempo (BPM), długość beatu i pierwsze beaty - do planowania długości scen.",
            "input_schema": {"type": "object", "properties": {"asset_id": {"type": "string"}, "start": {"type": "number"}}, "required": ["asset_id"]},
        },
    ]
    for t in tools:  # strumieniowanie dużych argumentów (scenariuszy) bez buforowania
        t["eager_input_streaming"] = True
    return tools


HANDLERS: dict[str, Callable[[ToolContext, dict[str, Any]], ToolOutput]] = {
    "get_brand": get_brand,
    "update_brand": update_brand,
    "list_assets": list_assets,
    "view_asset": view_asset,
    "describe_asset": describe_asset,
    "create_video": create_video,
    "create_graphics": create_graphics,
    "update_content": update_content,
    "set_captions": set_captions,
    "list_content": list_content,
    "get_content": get_content,
    "list_accounts": list_accounts,
    "tiktok_creator_info": tiktok_creator_info,
    "schedule_publication": schedule_publication,
    "list_publications": list_publications,
    "cancel_publication": cancel_publication,
    "get_performance": get_performance,
    "save_content_plan": save_content_plan,
    "generate_voiceover": generate_voiceover,
    "auto_subtitles": auto_subtitles,
    "remove_silence": remove_silence,
    "analyze_music": analyze_music,
    "analyze_footage": analyze_footage,
    "direct_reel": direct_reel,
    "compose_music": compose_music,
    "restyle_video": restyle_video,
    "list_styles": list_styles,
    "delete_items": delete_items,
}

REQUIRED: dict[str, list[str]] = {t["name"]: t["input_schema"].get("required", []) for t in tool_definitions()}


def execute(ctx: ToolContext, name: str, inp: Any) -> tuple[ToolOutput, bool]:
    """Wykonuje narzędzie. Zwraca (wynik, is_error)."""
    handler = HANDLERS.get(name)
    if handler is None:
        return ToolOutput.text(f"Nieznane narzędzie: {name}"), True
    if not isinstance(inp, dict):
        return ToolOutput.text("INVALID_JSON: argumenty narzędzia muszą być obiektem JSON - wyślij wywołanie ponownie."), True
    missing = [k for k in REQUIRED.get(name, []) if k not in inp]
    if missing:
        return ToolOutput.text(f"INVALID_INPUT: brak wymaganych pól: {', '.join(missing)} (możliwe ucięcie argumentów) - wyślij ponownie."), True
    try:
        return handler(ctx, inp), False
    except ToolError as exc:
        return ToolOutput.text(f"Błąd: {exc}"), True
    except (KeyError, TypeError, ValueError) as exc:
        return ToolOutput.text(f"Błąd danych wejściowych: {exc}"), True
