"""Publikacja treści na kontach: przygotowanie żądania, ponawianie, statystyki."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..brand import load_brand
from ..config import get_settings
from ..db import Account, ContentItem, ContentStatus, Publication, PublicationStatus, session_scope, utcnow
from ..platforms import captions as cap
from ..platforms.base import PlatformError, PublishOutcome, PublishRequest
from ..platforms.facebook import FacebookClient
from ..platforms.instagram import InstagramClient
from ..platforms.meta import GraphClient
from ..platforms.tiktok import TikTokClient, TikTokOAuth
from ..storage import abs_media, decrypt, encrypt

log = logging.getLogger("reelforge.publisher")

MAX_ATTEMPTS = 5
BACKOFF_MIN = [2, 5, 15, 30, 60]
PROCESSING_CHECK_S = 60
PROCESSING_GIVE_UP_H = 24

SUPPORTED: dict[str, set[str]] = {
    "instagram": {"reel", "sales_video", "story", "post", "carousel"},
    "facebook": {"reel", "sales_video", "story", "post", "carousel"},
    "tiktok": {"reel", "sales_video", "post", "carousel"},
}


class PublishError(ValueError):
    pass


# --------------------------------------------------------------------------- klienci


@contextmanager
def platform_client(s: Session, account: Account) -> Iterator[Any]:
    settings = get_settings()
    if account.platform in ("instagram", "facebook"):
        g = GraphClient(settings.meta_graph_version)
        try:
            token = decrypt(account.access_token_enc)
            if account.platform == "instagram":
                yield InstagramClient(g, account.external_id, token)
            else:
                yield FacebookClient(g, account.external_id, token)
        finally:
            g.close()
    elif account.platform == "tiktok":
        token = ensure_tiktok_token(s, account)
        c = TikTokClient(token, mode=account.meta.get("post_mode") or settings.tiktok_post_mode)
        try:
            yield c
        finally:
            c.close()
    else:
        raise PublishError(f"Nieznana platforma {account.platform}")


def ensure_tiktok_token(s: Session, account: Account) -> str:
    """Token TikTok żyje 24h - odświeżamy z wyprzedzeniem refresh tokenem (365 dni)."""
    now = utcnow()
    if account.token_expires_at and account.token_expires_at - now > timedelta(minutes=10):
        return decrypt(account.access_token_enc)
    settings = get_settings()
    rt = decrypt(account.refresh_token_enc)
    if not rt:
        raise PlatformError("Brak refresh tokenu TikTok - połącz konto ponownie", auth=True)
    oauth = TikTokOAuth(settings.tiktok_client_key, settings.tiktok_client_secret)
    try:
        tok = oauth.refresh(rt)
    finally:
        oauth.close()
    account.access_token_enc = encrypt(tok["access_token"])
    if tok.get("refresh_token"):
        account.refresh_token_enc = encrypt(tok["refresh_token"])
    account.token_expires_at = tok["expires_at"]
    account.refresh_expires_at = tok["refresh_expires_at"]
    s.flush()
    return tok["access_token"]


# --------------------------------------------------------------------------- tworzenie publikacji


def caption_for(s: Session, item: ContentItem, platform: str) -> str:
    brand = load_brand(s)
    text = (item.captions or {}).get(platform) or (item.captions or {}).get("default") or item.title
    tags = list(item.hashtags or []) + list(brand.hashtags_core)
    return cap.compose(text, tags, platform)


def check_compat(item: ContentItem, account: Account) -> None:
    if item.kind not in SUPPORTED.get(account.platform, set()):
        names = {"story": "relacji", "carousel": "karuzel", "post": "postów"}
        raise PublishError(f"{account.platform.capitalize()} nie obsługuje {names.get(item.kind, item.kind)} przez API")
    if item.status != ContentStatus.ready.value or not item.outputs:
        raise PublishError(f"Treść '{item.title}' nie jest gotowa (status: {item.status}) - najpierw wyrenderuj")
    if account.platform == "instagram" and item.kind == "carousel" and len(item.outputs) > 10:
        raise PublishError("Instagram przyjmuje karuzele do 10 slajdów")
    if item.duration and item.kind in ("reel", "sales_video"):
        if item.duration < 3:
            raise PublishError("Wideo musi mieć co najmniej 3 sekundy")
        if account.platform == "instagram" and item.duration > 900:
            raise PublishError("Rolka Instagram może mieć maksymalnie 15 minut")
        if account.platform == "facebook" and (item.spec or {}).get("format", "9:16") != "9:16":
            raise PublishError("Rolki na Facebooku muszą mieć format 9:16 - zmień format filmu w edytorze i wyrenderuj ponownie")
    if item.kind == "story" and item.duration and item.duration > 60:
        raise PublishError("Relacja wideo może trwać maksymalnie 60 sekund")


def needs_public_url(item: ContentItem, platform: str) -> bool:
    images = bool(item.outputs) and not item.outputs[0].endswith(".mp4")
    return images and platform in ("instagram", "tiktok")


def schedule(
    s: Session,
    item: ContentItem,
    account: Account,
    when: datetime,
    *,
    caption: str | None = None,
    options: dict[str, Any] | None = None,
    approved: bool,
    created_by: str = "user",
) -> Publication:
    check_compat(item, account)
    if not account.active:
        raise PublishError(f"Konto {account.name} wymaga ponownego połączenia")
    if needs_public_url(item, account.platform) and not get_settings().base_url:
        raise PublishError(
            f"{account.platform.capitalize()} pobiera grafiki z publicznego adresu - ustaw REELFORGE_PUBLIC_BASE_URL"
        )
    if when.tzinfo is None:
        when = when.replace(tzinfo=ZoneInfo(get_settings().timezone))
    when = when.astimezone(timezone.utc)
    text = caption if caption is not None else caption_for(s, item, account.platform)
    issues = cap.validate(text, account.platform)
    if issues:
        raise PublishError("; ".join(issues))
    pub = Publication(
        content_id=item.id,
        account_id=account.id,
        platform=account.platform,
        scheduled_at=when,
        caption=text,
        options=options or {},
        status=(PublicationStatus.scheduled if approved else PublicationStatus.pending_approval).value,
        created_by=created_by,
    )
    s.add(pub)
    s.flush()
    return pub


# --------------------------------------------------------------------------- wykonanie


def _request(item: ContentItem, pub: Publication) -> PublishRequest:
    media_rel = list(item.outputs)
    media = [abs_media(r) for r in media_rel]
    for p in media:
        if not p.exists():
            raise PublishError(f"Brak pliku {p.name} - wyrenderuj treść ponownie")
    return PublishRequest(
        kind=item.kind,
        media=media,
        media_rel=media_rel,
        caption=pub.caption,
        cover=abs_media(item.cover) if item.cover else None,
        cover_rel=item.cover if item.cover and item.cover.endswith(".jpg") and media[0].suffix == ".mp4" else "",
        duration=item.duration,
        options=dict(pub.options or {}),
    )


def _apply(pub: Publication, out: PublishOutcome) -> None:
    pub.remote_state = {**(pub.remote_state or {}), **out.state, **({"note": out.note} if out.note else {})}
    if out.remote_id:
        pub.remote_id = out.remote_id
    if out.permalink:
        pub.permalink = out.permalink
    if out.status == "published":
        pub.status = PublicationStatus.published.value
        pub.published_at = utcnow()
        pub.next_attempt_at = utcnow() + timedelta(hours=1)  # pierwsze statystyki
        pub.last_error = ""
    else:
        pub.status = PublicationStatus.processing.value
        pub.next_attempt_at = utcnow() + timedelta(seconds=PROCESSING_CHECK_S)


def _fail(s: Session, pub: Publication, exc: Exception) -> None:
    pub.attempts += 1
    pub.last_error = str(exc)[:2000]
    retryable = isinstance(exc, PlatformError) and exc.retryable
    if isinstance(exc, PlatformError) and exc.auth:
        acc = s.get(Account, pub.account_id)
        if acc:
            acc.active = 0
            acc.meta = {**(acc.meta or {}), "error": str(exc)[:500]}
        retryable = False
    if retryable and pub.attempts < MAX_ATTEMPTS:
        pub.status = PublicationStatus.scheduled.value
        pub.next_attempt_at = utcnow() + timedelta(minutes=BACKOFF_MIN[min(pub.attempts - 1, len(BACKOFF_MIN) - 1)])
    else:
        pub.status = PublicationStatus.failed.value
        pub.next_attempt_at = None


def claim(pub_id: str) -> bool:
    """Atomowo przejmuje publikację do wysłania (chroni przed podwójną publikacją)."""
    from sqlalchemy import update

    with session_scope() as s:
        res = s.execute(
            update(Publication)
            .where(Publication.id == pub_id, Publication.status == PublicationStatus.scheduled.value)
            .values(status=PublicationStatus.publishing.value)
        )
        return res.rowcount == 1


def run_publication(pub_id: str) -> Publication:
    """Wysyła publikację (musi być wcześniej przejęta przez claim())."""
    with session_scope() as s:
        pub = s.get(Publication, pub_id)
        if pub is None:
            raise PublishError(f"Brak publikacji {pub_id}")
        item = s.get(ContentItem, pub.content_id)
        account = s.get(Account, pub.account_id)
        try:
            if item is None or account is None:
                raise PublishError("Treść lub konto zostały usunięte")
            if not account.active:
                raise PlatformError(f"Konto {account.name} wymaga ponownego połączenia", auth=True)
            req = _request(item, pub)
            with platform_client(s, account) as client:
                out = client.publish(req)
            _apply(pub, out)
            log.info("Opublikowano %s na %s (%s)", item.title, account.platform, pub.status)
        except Exception as exc:  # noqa: BLE001
            log.warning("Publikacja %s nieudana: %s", pub_id, exc)
            _fail(s, pub, exc)
        s.flush()
        s.expunge(pub)
        return pub


def publish_now(pub_id: str) -> Publication:
    with session_scope() as s:
        pub = s.get(Publication, pub_id)
        if pub is None:
            raise PublishError("Brak publikacji")
        if pub.status == PublicationStatus.failed.value:
            pub.attempts = 0
            pub.last_error = ""
        if pub.status in (PublicationStatus.pending_approval.value, PublicationStatus.failed.value):
            pub.status = PublicationStatus.scheduled.value
        pub.scheduled_at = utcnow()
        pub.next_attempt_at = None
    if not claim(pub_id):
        raise PublishError("Ta publikacja jest już w trakcie wysyłania lub zakończona")
    return run_publication(pub_id)


def check_processing(pub_id: str) -> None:
    with session_scope() as s:
        pub = s.get(Publication, pub_id)
        if pub is None or pub.status != PublicationStatus.processing.value:
            return
        account = s.get(Account, pub.account_id)
        state = pub.remote_state or {}
        try:
            if account is None:
                raise PublishError("Konto zostało usunięte")
            with platform_client(s, account) as client:
                if account.platform == "instagram":
                    out = client.finish(state["container_id"], wait_s=0)
                elif account.platform == "facebook":
                    out = client.check_reel(state["video_id"], wait_s=0)
                else:
                    out = client.check(state["publish_id"], wait_s=0)
            _apply(pub, out)
        except Exception as exc:  # noqa: BLE001
            if isinstance(exc, PlatformError) and exc.retryable:
                pub.next_attempt_at = utcnow() + timedelta(seconds=PROCESSING_CHECK_S * 2)
            else:
                pub.status = PublicationStatus.failed.value
                pub.last_error = str(exc)[:2000]
                pub.next_attempt_at = None
            return
        if pub.status == PublicationStatus.processing.value and pub.scheduled_at < utcnow() - timedelta(hours=PROCESSING_GIVE_UP_H):
            pub.status = PublicationStatus.failed.value
            pub.last_error = "Platforma nie zakończyła przetwarzania w ciągu 24h"


def refresh_metrics(pub_id: str) -> dict[str, Any]:
    with session_scope() as s:
        pub = s.get(Publication, pub_id)
        if pub is None or pub.status != PublicationStatus.published.value or not pub.remote_id:
            return {}
        account = s.get(Account, pub.account_id)
        item = s.get(ContentItem, pub.content_id)
        if account is None or item is None or not account.active:
            return {}
        try:
            with platform_client(s, account) as client:
                if account.platform == "tiktok":
                    m = client.metrics(pub.remote_id)
                else:
                    m = client.metrics(pub.remote_id, item.kind)
        except PlatformError as exc:
            log.info("Statystyki %s niedostępne: %s", pub_id, exc)
            m = {}
        if m.get("permalink") and not pub.permalink:
            pub.permalink = m.pop("permalink")
        m.pop("permalink", None)
        if m:
            pub.metrics = m
        pub.metrics_updated_at = utcnow()
        age = utcnow() - (pub.published_at or utcnow())
        # częściej w pierwszych dniach, potem rzadziej
        pub.next_attempt_at = utcnow() + (timedelta(hours=3) if age < timedelta(days=2) else timedelta(hours=24))
        if age > timedelta(days=30):
            pub.next_attempt_at = None
        return m


def due_publications(now: datetime | None = None) -> dict[str, list[str]]:
    now = now or utcnow()
    with session_scope() as s:
        to_send = s.scalars(
            select(Publication.id).where(
                Publication.status == PublicationStatus.scheduled.value,
                Publication.scheduled_at <= now,
                (Publication.next_attempt_at.is_(None)) | (Publication.next_attempt_at <= now),
            ).order_by(Publication.scheduled_at)
        ).all()
        processing = s.scalars(
            select(Publication.id).where(
                Publication.status == PublicationStatus.processing.value,
                (Publication.next_attempt_at.is_(None)) | (Publication.next_attempt_at <= now),
            )
        ).all()
        metrics = s.scalars(
            select(Publication.id).where(
                Publication.status == PublicationStatus.published.value,
                Publication.next_attempt_at.is_not(None),
                Publication.next_attempt_at <= now,
            ).limit(20)
        ).all()
    return {"send": list(to_send), "processing": list(processing), "metrics": list(metrics)}


def recover_stuck() -> int:
    """Po restarcie: publikacje 'publishing' sprzed >30 min wracają do kolejki."""
    from sqlalchemy import update

    with session_scope() as s:
        res = s.execute(
            update(Publication)
            .where(Publication.status == PublicationStatus.publishing.value)
            .values(status=PublicationStatus.scheduled.value, next_attempt_at=utcnow() + timedelta(minutes=1),
                    last_error="Przerwano wysyłanie (restart) - ponawiam")
        )
        return res.rowcount
