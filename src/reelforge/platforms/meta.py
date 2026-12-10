"""Meta Graph API: wspólny klient, obsługa błędów i logowanie OAuth (Facebook Login).

Jedno połączenie konta Meta daje dostęp do stron na Facebooku oraz
powiązanych z nimi kont Instagram (konto firmowe lub twórcy).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from .base import HttpClient, PlatformError

# Uprawnienia potrzebne do publikacji i statystyk
META_SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "pages_read_user_content",
    "read_insights",
    "business_management",
    "instagram_basic",
    "instagram_content_publish",
    "instagram_manage_insights",
]

RETRYABLE_CODES = {1, 2, 4, 17, 32, 341, 368, 613, 80001, 80002, 80004, 80005, 80006}
AUTH_CODES = {102, 190, 463, 467}
# Instagram: media jeszcze się przetwarza / niegotowe do publikacji
IG_NOT_READY_SUBCODES = {2207027, 2207032, 2207008, 2207055}


def parse_graph_error(resp: httpx.Response, data: Any) -> PlatformError | None:
    if not isinstance(data, dict) or "error" not in data:
        return None
    e = data["error"] or {}
    code = int(e.get("code") or 0)
    sub = int(e.get("error_subcode") or 0)
    msg = e.get("error_user_msg") or e.get("message") or "Nieznany błąd Graph API"
    title = e.get("error_user_title")
    text = f"Meta [{code}{'/' + str(sub) if sub else ''}]: {title + ' - ' if title else ''}{msg}"
    auth = code in AUTH_CODES
    if code in (10, 200) or 200 <= code <= 299:
        text += " (sprawdź uprawnienia aplikacji i roli na stronie)"
    retryable = code in RETRYABLE_CODES or sub in IG_NOT_READY_SUBCODES or bool(e.get("is_transient"))
    if code == 9007 or sub in IG_NOT_READY_SUBCODES:
        retryable = True
    return PlatformError(text, retryable=retryable, auth=auth, code=str(code), raw=e)


class GraphClient:
    def __init__(self, version: str, transport: httpx.BaseTransport | None = None):
        self.version = version
        self.base = f"https://graph.facebook.com/{version}"
        self.video_base = f"https://graph-video.facebook.com/{version}"
        self.http = HttpClient(parse_graph_error, timeout=60.0, transport=transport)

    def close(self) -> None:
        self.http.close()

    @property
    def sleep(self):  # type: ignore[no-untyped-def]
        return self.http.sleep

    def get(self, path: str, token: str, **params: Any) -> Any:
        return self.http.request("GET", f"{self.base}/{path.lstrip('/')}", params={**params, "access_token": token})

    def post(self, path: str, token: str, data: dict[str, Any] | None = None, files: Any = None, video: bool = False, retries: int = 3, upload_timeout: float | None = None) -> Any:
        base = self.video_base if video else self.base
        payload = {k: v for k, v in (data or {}).items() if v is not None}
        payload["access_token"] = token
        return self.http.request("POST", f"{base}/{path.lstrip('/')}", data=payload, files=files, retries=retries, upload_timeout=upload_timeout)

    def rupload(self, url: str, token: str, file_path: Any, *, file_url: str | None = None) -> Any:
        """Upload binarny na rupload.facebook.com (Reels FB, Reels/Stories IG)."""
        headers = {"Authorization": f"OAuth {token}"}
        if file_url:
            headers["file_url"] = file_url
            return self.http.request("POST", url, headers=headers)
        size = file_path.stat().st_size
        headers.update({"offset": "0", "file_size": str(size), "Content-Type": "application/octet-stream"})
        with open(file_path, "rb") as fh:
            body = fh.read()
        return self.http.request("POST", url, headers=headers, content=body, upload_timeout=900.0)


# --------------------------------------------------------------------------- OAuth


def authorize_url(app_id: str, redirect_uri: str, state: str, version: str) -> str:
    q = urlencode(
        {
            "client_id": app_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "response_type": "code",
            "scope": ",".join(META_SCOPES),
        }
    )
    return f"https://www.facebook.com/{version}/dialog/oauth?{q}"


def exchange_code(g: GraphClient, app_id: str, app_secret: str, redirect_uri: str, code: str) -> dict[str, Any]:
    """code -> krótki token -> długoterminowy token użytkownika (~60 dni)."""
    short = g.http.request(
        "GET",
        f"{g.base}/oauth/access_token",
        params={"client_id": app_id, "client_secret": app_secret, "redirect_uri": redirect_uri, "code": code},
    )
    long = g.http.request(
        "GET",
        f"{g.base}/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": app_id,
            "client_secret": app_secret,
            "fb_exchange_token": short["access_token"],
        },
    )
    expires = long.get("expires_in")
    return {
        "access_token": long["access_token"],
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=int(expires)) if expires else None,
    }


def list_pages(g: GraphClient, user_token: str) -> list[dict[str, Any]]:
    """Strony użytkownika z tokenami stron i powiązanymi kontami IG.

    Tokeny stron uzyskane z długoterminowego tokenu użytkownika nie wygasają.
    """
    pages: list[dict[str, Any]] = []
    params: dict[str, Any] = {
        "fields": "id,name,access_token,tasks,picture{url},instagram_business_account{id,username,name,profile_picture_url}",
        "limit": 100,
    }
    url = "me/accounts"
    while True:
        data = g.get(url, user_token, **params)
        pages.extend(data.get("data", []))
        nxt = data.get("paging", {}).get("cursors", {}).get("after")
        if not data.get("paging", {}).get("next") or not nxt:
            break
        params["after"] = nxt
    return pages


def debug_token(g: GraphClient, app_id: str, app_secret: str, token: str) -> dict[str, Any]:
    return g.get("debug_token", f"{app_id}|{app_secret}", input_token=token).get("data", {})
