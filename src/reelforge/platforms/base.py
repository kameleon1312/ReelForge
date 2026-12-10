"""Wspólne typy i warstwa HTTP dla integracji z platformami."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import httpx

log = logging.getLogger("reelforge.platforms")

USER_AGENT = "ReelForge/1.0"


class PlatformError(RuntimeError):
    """Błąd zwrócony przez platformę.

    retryable - czy warto ponowić później (limity, chwilowe awarie, media w przetwarzaniu)
    auth      - token wygasł/odebrano uprawnienia -> trzeba połączyć konto ponownie
    """

    def __init__(self, message: str, *, retryable: bool = False, auth: bool = False, code: str = "", raw: Any = None):
        super().__init__(message)
        self.retryable = retryable
        self.auth = auth
        self.code = code
        self.raw = raw


@dataclass
class PublishRequest:
    kind: str                         # reel | sales_video | story | post | carousel
    media: list[Path]                 # pliki bezwzględne
    media_rel: list[str]              # ścieżki względne (do publicznych URL)
    caption: str
    cover: Path | None = None
    cover_rel: str = ""
    duration: float | None = None
    options: dict[str, Any] = field(default_factory=dict)

    @property
    def is_video(self) -> bool:
        return bool(self.media) and self.media[0].suffix.lower() in (".mp4", ".mov", ".m4v")


@dataclass
class PublishOutcome:
    status: str                       # published | processing
    remote_id: str = ""
    permalink: str = ""
    state: dict[str, Any] = field(default_factory=dict)
    note: str = ""


ErrorParser = Callable[[httpx.Response, Any], PlatformError | None]


class HttpClient:
    """httpx z ponawianiem przy błędach sieci, 5xx i 429."""

    def __init__(self, parse_error: ErrorParser, timeout: float = 60.0, transport: httpx.BaseTransport | None = None):
        self._parse_error = parse_error
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=15.0),
            headers={"User-Agent": USER_AGENT},
            transport=transport,
            follow_redirects=True,
        )
        self.sleep: Callable[[float], None] = time.sleep

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def request(self, method: str, url: str, *, retries: int = 3, upload_timeout: float | None = None, **kw: Any) -> Any:
        attempt = 0
        if upload_timeout is not None:
            kw["timeout"] = httpx.Timeout(upload_timeout, connect=15.0)
        while True:
            attempt += 1
            try:
                resp = self._client.request(method, url, **kw)
            except (httpx.ConnectError, httpx.ReadTimeout, httpx.WriteTimeout, httpx.RemoteProtocolError, httpx.PoolTimeout) as exc:
                if attempt <= retries:
                    self.sleep(min(30, 2 ** attempt))
                    continue
                raise PlatformError(f"Błąd sieci: {exc}", retryable=True) from exc
            try:
                data = resp.json() if resp.content else {}
            except ValueError:
                data = {"_raw": resp.text[:500]}
            err = self._parse_error(resp, data)
            if err is None and resp.status_code >= 400:
                err = PlatformError(f"HTTP {resp.status_code}: {str(data)[:300]}", retryable=resp.status_code >= 500 or resp.status_code == 429)
            if err is not None:
                if (resp.status_code >= 500 or resp.status_code == 429) and attempt <= retries:
                    wait = float(resp.headers.get("retry-after", 0) or 0) or min(30, 2 ** attempt)
                    self.sleep(wait)
                    continue
                raise err
            return data


def wait_until(check: Callable[[], bool], timeout_s: float, interval_s: float, sleep: Callable[[float], None]) -> bool:
    waited = 0.0
    while waited < timeout_s:
        if check():
            return True
        sleep(interval_s)
        waited += interval_s
    return check()
