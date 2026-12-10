"""Instagram Content Publishing API (konto firmowe/twórcy powiązane ze stroną FB).

Rolki i relacje wideo wysyłamy uploadem wznawialnym (rupload) - nie wymagają
publicznego URL. Zdjęcia i karuzele Instagram pobiera z publicznego URL (JPEG).
"""

from __future__ import annotations

from typing import Any

from ..storage import public_url
from .base import PlatformError, PublishOutcome, PublishRequest, wait_until
from .meta import GraphClient

MAX_CAROUSEL = 10
CONTAINER_WAIT_S = 300


class InstagramClient:
    def __init__(self, graph: GraphClient, ig_user_id: str, token: str):
        self.g = graph
        self.ig = ig_user_id
        self.token = token

    # ------------------------------------------------------------------ info

    def profile(self) -> dict[str, Any]:
        return self.g.get(self.ig, self.token, fields="id,username,name,followers_count,media_count,profile_picture_url")

    def publishing_limit(self) -> dict[str, Any]:
        data = self.g.get(f"{self.ig}/content_publishing_limit", self.token, fields="quota_usage,config")
        row = (data.get("data") or [{}])[0]
        return {"used": row.get("quota_usage", 0), "total": (row.get("config") or {}).get("quota_total", 100)}

    # ------------------------------------------------------------------ publikacja

    def publish(self, req: PublishRequest) -> PublishOutcome:
        lim = self.publishing_limit()
        if lim["used"] >= lim["total"]:
            raise PlatformError(
                f"Wyczerpany dzienny limit publikacji Instagram ({lim['used']}/{lim['total']} w 24h)", retryable=True
            )
        kind = req.kind
        if kind in ("reel", "sales_video"):
            container = self._video_container(req, media_type="REELS")
        elif kind == "story":
            container = self._video_container(req, "STORIES") if req.is_video else self._image_container(req.media_rel[0], media_type="STORIES")
        elif kind == "post":
            if req.is_video:
                container = self._video_container(req, media_type="REELS")
            else:
                container = self._image_container(req.media_rel[0], caption=req.caption)
        elif kind == "carousel":
            container = self._carousel_container(req)
        else:
            raise PlatformError(f"Instagram nie obsługuje typu treści '{kind}'")
        return self.finish(container)

    def finish(self, container_id: str, wait_s: float | None = None) -> PublishOutcome:
        """Czeka na przetworzenie kontenera i publikuje. Gdy trwa dłużej - 'processing'."""
        status: dict[str, str] = {}
        wait_s = CONTAINER_WAIT_S if wait_s is None else wait_s

        def ready() -> bool:
            st = self.g.get(container_id, self.token, fields="status_code,status")
            status.update(code=st.get("status_code", ""), detail=st.get("status", ""))
            if status["code"] == "ERROR":
                raise PlatformError(f"Instagram odrzucił plik: {status['detail'] or 'błąd przetwarzania'}")
            if status["code"] == "EXPIRED":
                raise PlatformError("Kontener Instagram wygasł (24h) - opublikuj ponownie", retryable=False)
            return status["code"] in ("FINISHED", "PUBLISHED")

        if not wait_until(ready, wait_s, 5.0, self.g.sleep):
            return PublishOutcome(status="processing", state={"container_id": container_id}, note="Instagram przetwarza wideo")
        if status.get("code") == "PUBLISHED":
            raise PlatformError("Ten kontener został już opublikowany", retryable=False)
        res = self.g.post(f"{self.ig}/media_publish", self.token, {"creation_id": container_id}, retries=1)
        media_id = res["id"]
        link = ""
        try:
            link = self.g.get(media_id, self.token, fields="permalink").get("permalink", "")
        except PlatformError:
            pass
        return PublishOutcome(status="published", remote_id=media_id, permalink=link, state={"container_id": container_id})

    def _image_container(self, rel: str, caption: str | None = None, media_type: str | None = None, carousel_item: bool = False) -> str:
        data: dict[str, Any] = {"image_url": public_url(rel)}
        if caption is not None:
            data["caption"] = caption
        if media_type:
            data["media_type"] = media_type
        if carousel_item:
            data["is_carousel_item"] = "true"
        return self.g.post(f"{self.ig}/media", self.token, data)["id"]

    def _video_container(self, req: PublishRequest, media_type: str) -> str:
        data: dict[str, Any] = {"media_type": media_type, "upload_type": "resumable"}
        if media_type == "REELS":
            data["caption"] = req.caption
            data["share_to_feed"] = "true" if req.options.get("share_to_feed", True) else "false"
            if req.options.get("thumb_offset_ms") is not None:
                data["thumb_offset"] = int(req.options["thumb_offset_ms"])
            if req.cover_rel and req.options.get("use_cover_url", True):
                try:
                    data["cover_url"] = public_url(req.cover_rel)
                except RuntimeError:
                    pass  # brak publicznego URL - Instagram wybierze klatkę sam
            if req.options.get("collaborators"):
                data["collaborators"] = ",".join(req.options["collaborators"])
        res = self.g.post(f"{self.ig}/media", self.token, data)
        container_id = res["id"]
        upload_uri = res.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{self.g.version}/{container_id}"
        up = self.g.rupload(upload_uri, self.token, req.media[0])
        if isinstance(up, dict) and up.get("success") is False:
            raise PlatformError(f"Upload do Instagram nieudany: {up}", retryable=True)
        return container_id

    def _carousel_container(self, req: PublishRequest) -> str:
        if not 2 <= len(req.media_rel) <= MAX_CAROUSEL:
            raise PlatformError(f"Karuzela Instagram musi mieć 2-{MAX_CAROUSEL} elementów (jest {len(req.media_rel)})")
        children = [self._image_container(rel, carousel_item=True) for rel in req.media_rel]
        for cid in children:  # elementy muszą być gotowe przed złożeniem karuzeli
            wait_until(
                lambda c=cid: self.g.get(c, self.token, fields="status_code").get("status_code") == "FINISHED",
                120, 3.0, self.g.sleep,
            )
        data = {"media_type": "CAROUSEL", "children": ",".join(children), "caption": req.caption}
        return self.g.post(f"{self.ig}/media", self.token, data)["id"]

    # ------------------------------------------------------------------ statystyki

    def metrics(self, media_id: str, kind: str) -> dict[str, Any]:
        base = self.g.get(media_id, self.token, fields="like_count,comments_count,permalink,media_product_type")
        out: dict[str, Any] = {"likes": base.get("like_count", 0), "comments": base.get("comments_count", 0)}
        metric_sets = [
            "views,reach,saved,shares,total_interactions",
            "reach,saved,shares",
            "reach",
        ]
        if kind == "story":
            metric_sets = ["views,reach,replies,navigation", "reach"]
        for ms in metric_sets:
            try:
                ins = self.g.get(f"{media_id}/insights", self.token, metric=ms)
            except PlatformError:
                continue
            for row in ins.get("data", []):
                vals = row.get("values") or [{}]
                v = row.get("total_value", {}).get("value") if row.get("total_value") else vals[0].get("value")
                if isinstance(v, (int, float)):
                    out[row["name"]] = v
            break
        return out
