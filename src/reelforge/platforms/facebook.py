"""Publikacja na stronie Facebook: Reels, zdjęcia, posty wielozdjęciowe, relacje."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .base import PlatformError, PublishOutcome, PublishRequest, wait_until
from .meta import GraphClient

REEL_WAIT_S = 300


class FacebookClient:
    def __init__(self, graph: GraphClient, page_id: str, page_token: str):
        self.g = graph
        self.page = page_id
        self.token = page_token

    def profile(self) -> dict[str, Any]:
        return self.g.get(self.page, self.token, fields="id,name,fan_count,followers_count,link")

    # ------------------------------------------------------------------ publikacja

    def publish(self, req: PublishRequest) -> PublishOutcome:
        if req.kind in ("reel", "sales_video") or (req.kind == "post" and req.is_video):
            return self._reel(req)
        if req.kind == "story":
            return self._video_story(req) if req.is_video else self._photo_story(req)
        if req.kind == "post":
            return self._photo(req)
        if req.kind == "carousel":
            return self._multi_photo(req)
        raise PlatformError(f"Facebook nie obsługuje typu treści '{req.kind}'")

    def _upload_photo(self, path: Path, published: bool, message: str | None = None) -> dict[str, Any]:
        with open(path, "rb") as fh:
            return self.g.post(
                f"{self.page}/photos",
                self.token,
                {"published": "true" if published else "false", "message": message},
                files={"source": (path.name, fh, "image/jpeg")},
                upload_timeout=300.0,
            )

    def _photo(self, req: PublishRequest) -> PublishOutcome:
        res = self._upload_photo(req.media[0], True, req.caption)
        post_id = res.get("post_id") or res.get("id", "")
        return PublishOutcome(status="published", remote_id=post_id, permalink=self._permalink(post_id), state={"photo_id": res.get("id")})

    def _multi_photo(self, req: PublishRequest) -> PublishOutcome:
        ids = [self._upload_photo(p, False)["id"] for p in req.media]
        data: dict[str, Any] = {"message": req.caption}
        for i, pid in enumerate(ids):
            data[f"attached_media[{i}]"] = json.dumps({"media_fbid": pid})
        res = self.g.post(f"{self.page}/feed", self.token, data, retries=1)
        post_id = res["id"]
        return PublishOutcome(status="published", remote_id=post_id, permalink=self._permalink(post_id), state={"photo_ids": ids})

    def _photo_story(self, req: PublishRequest) -> PublishOutcome:
        pid = self._upload_photo(req.media[0], False)["id"]
        res = self.g.post(f"{self.page}/photo_stories", self.token, {"photo_id": pid}, retries=1)
        return PublishOutcome(status="published", remote_id=str(res.get("post_id", pid)), state={"photo_id": pid})

    def _start_video(self, edge: str) -> tuple[str, str]:
        res = self.g.post(f"{self.page}/{edge}", self.token, {"upload_phase": "start"})
        video_id = res["video_id"]
        upload_url = res.get("upload_url") or f"https://rupload.facebook.com/video-upload/{self.g.version}/{video_id}"
        return video_id, upload_url

    def _video_story(self, req: PublishRequest) -> PublishOutcome:
        video_id, url = self._start_video("video_stories")
        self.g.rupload(url, self.token, req.media[0])
        res = self.g.post(f"{self.page}/video_stories", self.token, {"upload_phase": "finish", "video_id": video_id}, retries=1)
        return PublishOutcome(status="published", remote_id=str(res.get("post_id", video_id)), state={"video_id": video_id})

    def _reel(self, req: PublishRequest) -> PublishOutcome:
        video_id, url = self._start_video("video_reels")
        up = self.g.rupload(url, self.token, req.media[0])
        if isinstance(up, dict) and up.get("success") is False:
            raise PlatformError(f"Upload do Facebook nieudany: {up}", retryable=True)
        data: dict[str, Any] = {
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": req.caption,
        }
        if req.options.get("title"):
            data["title"] = req.options["title"]
        self.g.post(f"{self.page}/video_reels", self.token, data, retries=1)
        return self.check_reel(video_id, wait_s=REEL_WAIT_S)

    def check_reel(self, video_id: str, wait_s: float = 0) -> PublishOutcome:
        st: dict[str, Any] = {}

        def done() -> bool:
            data = self.g.get(video_id, self.token, fields="status,permalink_url")
            st.clear()
            st.update(data)
            status = data.get("status") or {}
            vs = status.get("video_status")
            phase = (status.get("publishing_phase") or {}).get("status")
            proc = (status.get("processing_phase") or {}).get("status")
            if vs == "error" or phase == "error" or proc == "error":
                err = (status.get("processing_phase") or {}).get("errors") or status
                raise PlatformError(f"Facebook odrzucił wideo: {err}")
            return phase == "complete" or vs in ("ready", "published")

        ok = wait_until(done, wait_s, 6.0, self.g.sleep) if wait_s else done()
        link = st.get("permalink_url", "")
        if link and link.startswith("/"):
            link = "https://www.facebook.com" + link
        if not ok:
            return PublishOutcome(status="processing", remote_id=video_id, state={"video_id": video_id}, note="Facebook przetwarza wideo")
        return PublishOutcome(status="published", remote_id=video_id, permalink=link, state={"video_id": video_id})

    def _permalink(self, post_id: str) -> str:
        if not post_id:
            return ""
        try:
            return self.g.get(post_id, self.token, fields="permalink_url").get("permalink_url", "")
        except PlatformError:
            return ""

    # ------------------------------------------------------------------ statystyki

    def metrics(self, remote_id: str, kind: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if kind in ("reel", "sales_video"):
            for metric in ("blue_reels_play_count", "post_impressions_unique", "post_video_likes_by_reaction_type"):
                try:
                    data = self.g.get(f"{remote_id}/video_insights", self.token, metric=metric)
                except PlatformError:
                    continue
                for row in data.get("data", []):
                    v = (row.get("values") or [{}])[0].get("value")
                    if row["name"] == "blue_reels_play_count" and isinstance(v, (int, float)):
                        out["views"] = v
                    elif row["name"] == "post_impressions_unique" and isinstance(v, (int, float)):
                        out["reach"] = v
                    elif isinstance(v, dict):
                        out["likes"] = sum(x for x in v.values() if isinstance(x, (int, float)))
            return out
        try:
            data = self.g.get(
                remote_id,
                self.token,
                fields="reactions.summary(total_count).limit(0),comments.summary(total_count).limit(0),shares",
            )
            out["likes"] = (data.get("reactions") or {}).get("summary", {}).get("total_count", 0)
            out["comments"] = (data.get("comments") or {}).get("summary", {}).get("total_count", 0)
            out["shares"] = (data.get("shares") or {}).get("count", 0)
        except PlatformError:
            pass
        try:
            ins = self.g.get(f"{remote_id}/insights", self.token, metric="post_impressions_unique")
            for row in ins.get("data", []):
                v = (row.get("values") or [{}])[0].get("value")
                if isinstance(v, (int, float)):
                    out["reach"] = v
        except PlatformError:
            pass
        return out
