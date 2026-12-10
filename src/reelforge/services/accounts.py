"""Łączenie kont (OAuth) i zapis tokenów."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Account, utcnow
from ..platforms import meta
from ..platforms.base import PlatformError
from ..platforms.meta import GraphClient
from ..platforms.tiktok import TikTokClient, TikTokOAuth
from ..storage import encrypt


def _upsert(s: Session, platform: str, external_id: str) -> Account:
    acc = s.scalar(select(Account).where(Account.platform == platform, Account.external_id == external_id))
    if acc is None:
        acc = Account(platform=platform, external_id=external_id)
        s.add(acc)
    return acc


def connect_meta(s: Session, code: str, redirect_uri: str) -> list[Account]:
    """Wymienia kod OAuth na tokeny i zapisuje wszystkie strony FB + powiązane konta IG."""
    st = get_settings()
    if not (st.meta_app_id and st.meta_app_secret):
        raise PlatformError("Brak META_APP_ID / META_APP_SECRET w konfiguracji")
    g = GraphClient(st.meta_graph_version)
    try:
        user = meta.exchange_code(g, st.meta_app_id, st.meta_app_secret, redirect_uri, code)
        pages = meta.list_pages(g, user["access_token"])
    finally:
        g.close()
    if not pages:
        raise PlatformError(
            "Nie znaleziono stron Facebook. Upewnij się, że podczas logowania zaznaczono strony "
            "i masz na nich rolę administratora/redaktora."
        )
    saved: list[Account] = []
    for p in pages:
        acc = _upsert(s, "facebook", p["id"])
        acc.name = p.get("name", "")
        acc.username = p.get("name", "")
        acc.access_token_enc = encrypt(p["access_token"])
        acc.token_expires_at = None  # token strony z długiego tokenu - bez wygasania
        acc.meta = {"picture": ((p.get("picture") or {}).get("data") or {}).get("url", ""), "tasks": p.get("tasks", [])}
        acc.active = 1
        saved.append(acc)
        ig = p.get("instagram_business_account")
        if ig:
            iacc = _upsert(s, "instagram", ig["id"])
            iacc.name = ig.get("name") or ig.get("username", "")
            iacc.username = ig.get("username", "")
            iacc.access_token_enc = encrypt(p["access_token"])  # IG Graph używa tokenu strony
            iacc.token_expires_at = None
            iacc.meta = {"page_id": p["id"], "picture": ig.get("profile_picture_url", "")}
            iacc.active = 1
            saved.append(iacc)
    s.flush()
    return saved


def connect_tiktok(s: Session, code: str, redirect_uri: str) -> Account:
    st = get_settings()
    if not (st.tiktok_client_key and st.tiktok_client_secret):
        raise PlatformError("Brak TIKTOK_CLIENT_KEY / TIKTOK_CLIENT_SECRET w konfiguracji")
    oauth = TikTokOAuth(st.tiktok_client_key, st.tiktok_client_secret)
    try:
        tok = oauth.exchange_code(code, redirect_uri)
    finally:
        oauth.close()
    client = TikTokClient(tok["access_token"])
    try:
        info: dict[str, Any] = client.user_info()
    except PlatformError:
        info = {}
    finally:
        client.close()
    acc = _upsert(s, "tiktok", tok["open_id"] or info.get("open_id", ""))
    acc.name = info.get("display_name") or "TikTok"
    acc.username = info.get("username", "")
    acc.access_token_enc = encrypt(tok["access_token"])
    acc.refresh_token_enc = encrypt(tok["refresh_token"])
    acc.token_expires_at = tok["expires_at"]
    acc.refresh_expires_at = tok["refresh_expires_at"]
    acc.meta = {"picture": info.get("avatar_url", ""), "scope": tok.get("scope", ""), "post_mode": st.tiktok_post_mode}
    acc.active = 1
    s.flush()
    return acc


def account_health(acc: Account) -> dict[str, Any]:
    issues = []
    if not acc.active:
        issues.append((acc.meta or {}).get("error") or "Wymaga ponownego połączenia")
    if acc.platform == "tiktok" and acc.refresh_expires_at and acc.refresh_expires_at < utcnow():
        issues.append("Refresh token TikTok wygasł - połącz ponownie")
    if acc.platform == "tiktok":
        scope = (acc.meta or {}).get("scope", "")
        mode = (acc.meta or {}).get("post_mode", "inbox")
        need = "video.publish" if mode == "direct" else "video.upload"
        if scope and need not in scope:
            issues.append(f"Brak uprawnienia {need}")
    return {"ok": not issues, "issues": issues}
