"""TikTok Content Posting API v2 + logowanie OAuth (Login Kit).

Tryby:
- direct: publikacja bezpośrednio na profilu (scope video.publish; aplikacja po audycie,
  przed audytem tylko prywatność SELF_ONLY),
- inbox:  wideo trafia do skrzynki w aplikacji TikTok jako szkic do dokończenia
  (scope video.upload) - działa od razu, bez audytu.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from ..storage import public_url
from .base import HttpClient, PlatformError, PublishOutcome, PublishRequest, wait_until
from .captions import TIKTOK_PHOTO_TITLE, first_line

API = "https://open.tiktokapis.com"
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
SCOPES = ["user.info.basic", "user.info.stats", "video.publish", "video.upload", "video.list"]

MIN_CHUNK = 5 * 1024 * 1024
MAX_SINGLE = 64 * 1024 * 1024
CHUNK = 10 * 1024 * 1024
STATUS_WAIT_S = 240

AUTH_ERRORS = {"access_token_invalid", "scope_not_authorized", "scope_permission_missed", "token_expired"}
RETRY_ERRORS = {"rate_limit_exceeded", "internal_error", "spam_risk_too_many_pending_share", "reached_active_user_cap"}
MESSAGES = {
    "unaudited_client_can_only_post_to_private_accounts": "Aplikacja TikTok nie przeszła audytu - publikacja bezpośrednia możliwa tylko jako prywatna (SELF_ONLY) lub użyj trybu 'inbox'.",
    "url_ownership_unverified": "Domena REELFORGE_PUBLIC_BASE_URL nie jest zweryfikowana w TikTok Developer Portal (wymagane dla zdjęć).",
    "privacy_level_option_mismatch": "Wybrany poziom prywatności nie jest dostępny dla tego konta TikTok.",
    "spam_risk_too_many_posts": "TikTok: przekroczono dzienny limit publikacji dla konta.",
    "spam_risk_user_banned_from_posting": "TikTok: konto ma zablokowaną możliwość publikacji.",
    "duration_check_failed": "TikTok: długość wideo przekracza limit konta.",
}


def parse_tiktok_error(resp: httpx.Response, data: Any) -> PlatformError | None:
    if not isinstance(data, dict):
        return None
    err = data.get("error")
    # endpoint OAuth zwraca {"error": "invalid_grant", "error_description": ...}
    if isinstance(err, str):
        return PlatformError(f"TikTok OAuth: {err} - {data.get('error_description', '')}", auth=True, code=err)
    if not isinstance(err, dict):
        return None
    code = err.get("code", "ok")
    if code == "ok":
        return None
    msg = MESSAGES.get(code) or err.get("message") or code
    return PlatformError(
        f"TikTok [{code}]: {msg}",
        auth=code in AUTH_ERRORS,
        retryable=code in RETRY_ERRORS or resp.status_code >= 500,
        code=code,
        raw=err,
    )


def chunk_plan(size: int) -> tuple[int, int]:
    """(chunk_size, total_chunk_count) wg zasad TikTok (5-64 MB, ostatni do 128 MB)."""
    if size <= MAX_SINGLE:
        return size, 1
    count = size // CHUNK
    return CHUNK, count


class TikTokOAuth:
    def __init__(self, client_key: str, client_secret: str, transport: httpx.BaseTransport | None = None):
        self.key = client_key
        self.secret = client_secret
        self.http = HttpClient(parse_tiktok_error, transport=transport)

    def authorize_url(self, redirect_uri: str, state: str) -> str:
        q = urlencode(
            {
                "client_key": self.key,
                "scope": ",".join(SCOPES),
                "response_type": "code",
                "redirect_uri": redirect_uri,
                "state": state,
            }
        )
        return f"{AUTH_URL}?{q}"

    def _token(self, data: dict[str, str]) -> dict[str, Any]:
        res = self.http.request(
            "POST",
            f"{API}/v2/oauth/token/",
            data={"client_key": self.key, "client_secret": self.secret, **data},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        now = datetime.now(timezone.utc)
        return {
            "access_token": res["access_token"],
            "refresh_token": res.get("refresh_token", ""),
            "open_id": res.get("open_id", ""),
            "scope": res.get("scope", ""),
            "expires_at": now + timedelta(seconds=int(res.get("expires_in", 86400))),
            "refresh_expires_at": now + timedelta(seconds=int(res.get("refresh_expires_in", 31536000))),
        }

    def exchange_code(self, code: str, redirect_uri: str) -> dict[str, Any]:
        return self._token({"code": code, "grant_type": "authorization_code", "redirect_uri": redirect_uri})

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        return self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    def close(self) -> None:
        self.http.close()


class TikTokClient:
    def __init__(self, token: str, mode: str = "inbox", transport: httpx.BaseTransport | None = None):
        self.token = token
        self.mode = mode
        self.http = HttpClient(parse_tiktok_error, timeout=60.0, transport=transport)

    def close(self) -> None:
        self.http.close()

    def _post(self, path: str, body: dict[str, Any], params: dict[str, Any] | None = None, retries: int = 3) -> dict[str, Any]:
        res = self.http.request(
            "POST",
            f"{API}{path}",
            json=body,
            params=params,
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json; charset=UTF-8"},
            retries=retries,
        )
        return res.get("data", {}) if isinstance(res, dict) else {}

    # ------------------------------------------------------------------ info

    def user_info(self) -> dict[str, Any]:
        res = self.http.request(
            "GET",
            f"{API}/v2/user/info/",
            params={"fields": "open_id,union_id,avatar_url,display_name,username,follower_count,video_count"},
            headers={"Authorization": f"Bearer {self.token}"},
        )
        return (res.get("data") or {}).get("user", {})

    def creator_info(self) -> dict[str, Any]:
        return self._post("/v2/post/publish/creator_info/query/", {})

    # ------------------------------------------------------------------ publikacja

    def publish(self, req: PublishRequest) -> PublishOutcome:
        if req.kind == "story":
            raise PlatformError("TikTok API nie obsługuje relacji (stories)")
        if req.is_video:
            return self._video(req)
        if req.kind in ("post", "carousel"):
            return self._photos(req)
        raise PlatformError(f"TikTok nie obsługuje typu treści '{req.kind}'")

    def _post_info(self, req: PublishRequest, creator: dict[str, Any]) -> dict[str, Any]:
        opts = req.options
        privacy = opts.get("privacy_level") or "PUBLIC_TO_EVERYONE"
        allowed = creator.get("privacy_level_options") or []
        if allowed and privacy not in allowed:
            raise PlatformError(
                f"TikTok: poziom prywatności {privacy} niedostępny dla tego konta. Dostępne: {', '.join(allowed)}",
                code="privacy_level_option_mismatch",
            )
        return {
            "privacy_level": privacy,
            "disable_comment": bool(opts.get("disable_comment", False) or creator.get("comment_disabled", False)),
            "brand_content_toggle": bool(opts.get("brand_content", False)),
            "brand_organic_toggle": bool(opts.get("brand_organic", False)),
        }

    def _video(self, req: PublishRequest) -> PublishOutcome:
        path = req.media[0]
        size = path.stat().st_size
        chunk_size, count = chunk_plan(size)
        source = {"source": "FILE_UPLOAD", "video_size": size, "chunk_size": chunk_size, "total_chunk_count": count}
        if self.mode == "direct":
            creator = self.creator_info()
            max_dur = creator.get("max_video_post_duration_sec")
            if max_dur and req.duration and req.duration > max_dur:
                raise PlatformError(f"TikTok: wideo ma {req.duration:.0f}s, limit konta to {max_dur}s")
            info = self._post_info(req, creator)
            info.update(
                {
                    "title": req.caption,
                    "disable_duet": bool(req.options.get("disable_duet", False) or creator.get("duet_disabled", False)),
                    "disable_stitch": bool(req.options.get("disable_stitch", False) or creator.get("stitch_disabled", False)),
                    "video_cover_timestamp_ms": int(req.options.get("cover_timestamp_ms", 1000)),
                    "is_aigc": bool(req.options.get("is_aigc", False)),
                }
            )
            data = self._post("/v2/post/publish/video/init/", {"post_info": info, "source_info": source}, retries=1)
        else:
            data = self._post("/v2/post/publish/inbox/video/init/", {"source_info": source}, retries=1)
        publish_id, upload_url = data["publish_id"], data["upload_url"]
        self._upload(upload_url, path, size, chunk_size, count)
        return self.check(publish_id, wait_s=STATUS_WAIT_S)

    def _upload(self, url: str, path: Any, size: int, chunk_size: int, count: int) -> None:
        with open(path, "rb") as fh:
            for i in range(count):
                start = i * chunk_size
                end = size - 1 if i == count - 1 else start + chunk_size - 1
                fh.seek(start)
                body = fh.read(end - start + 1)
                self.http.request(
                    "PUT",
                    url,
                    content=body,
                    headers={
                        "Content-Type": "video/mp4",
                        "Content-Length": str(len(body)),
                        "Content-Range": f"bytes {start}-{end}/{size}",
                    },
                    upload_timeout=600.0,
                )

    def _photos(self, req: PublishRequest) -> PublishOutcome:
        urls = [public_url(r) for r in req.media_rel[:35]]
        post_mode = "DIRECT_POST" if self.mode == "direct" else "MEDIA_UPLOAD"
        info: dict[str, Any] = {
            "title": first_line(req.caption, TIKTOK_PHOTO_TITLE),
            "description": req.caption[:4000],
            "auto_add_music": bool(req.options.get("auto_add_music", True)),
        }
        if post_mode == "DIRECT_POST":
            info.update(self._post_info(req, self.creator_info()))
        body = {
            "post_info": info,
            "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": 0, "photo_images": urls},
            "post_mode": post_mode,
            "media_type": "PHOTO",
        }
        data = self._post("/v2/post/publish/content/init/", body, retries=1)
        return self.check(data["publish_id"], wait_s=STATUS_WAIT_S)

    def check(self, publish_id: str, wait_s: float = 0) -> PublishOutcome:
        st: dict[str, Any] = {}

        def done() -> bool:
            data = self._post("/v2/post/publish/status/fetch/", {"publish_id": publish_id})
            st.clear()
            st.update(data)
            status = data.get("status")
            if status == "FAILED":
                reason = data.get("fail_reason", "nieznany powód")
                raise PlatformError(f"TikTok odrzucił publikację: {MESSAGES.get(reason, reason)}", code=reason)
            return status in ("PUBLISH_COMPLETE", "SEND_TO_USER_INBOX")

        ok = wait_until(done, wait_s, 5.0, self.http.sleep) if wait_s else done()
        if not ok:
            return PublishOutcome(status="processing", state={"publish_id": publish_id}, note="TikTok przetwarza wideo")
        ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
        remote = str(ids[0]) if ids else ""
        note = "Wysłano do skrzynki TikTok - dokończ publikację w aplikacji" if st.get("status") == "SEND_TO_USER_INBOX" else ""
        return PublishOutcome(
            status="published", remote_id=remote or publish_id, state={"publish_id": publish_id, "tiktok_status": st.get("status")}, note=note
        )

    # ------------------------------------------------------------------ statystyki

    def metrics(self, video_id: str) -> dict[str, Any]:
        if not video_id.isdigit():
            return {}
        data = self._post(
            "/v2/video/query/",
            {"filters": {"video_ids": [video_id]}},
            params={"fields": "id,view_count,like_count,comment_count,share_count,share_url"},
        )
        vids = data.get("videos") or []
        if not vids:
            return {}
        v = vids[0]
        return {
            "views": v.get("view_count", 0),
            "likes": v.get("like_count", 0),
            "comments": v.get("comment_count", 0),
            "shares": v.get("share_count", 0),
            "permalink": v.get("share_url", ""),
        }


def total_chunks_ok(size: int) -> bool:
    cs, n = chunk_plan(size)
    last = size - cs * (n - 1)
    return n >= 1 and (n == 1 or (MIN_CHUNK <= cs <= MAX_SINGLE and last <= 128 * 1024 * 1024)) and math.isfinite(size)
