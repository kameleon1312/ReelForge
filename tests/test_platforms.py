"""Testy klientów API platform - pełne sekwencje wywołań na zamockowanym HTTP."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
import respx

from reelforge.platforms import captions as cap
from reelforge.platforms.base import PlatformError, PublishRequest
from reelforge.platforms.facebook import FacebookClient
from reelforge.platforms.instagram import InstagramClient
from reelforge.platforms.meta import GraphClient, authorize_url, parse_graph_error
from reelforge.platforms.tiktok import TikTokClient, TikTokOAuth, chunk_plan, parse_tiktok_error

G = "https://graph.facebook.com/v24.0"


@pytest.fixture
def video(tmp_path: Path) -> Path:
    p = tmp_path / "reel.mp4"
    p.write_bytes(b"\x00" * 2048)
    return p


@pytest.fixture
def jpgs(tmp_path: Path) -> list[Path]:
    out = []
    for i in range(3):
        p = tmp_path / f"s{i}.jpg"
        p.write_bytes(b"\xff\xd8" + b"0" * 100)
        out.append(p)
    return out


def form(req: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(req.content.decode()).items()}


# --------------------------------------------------------------------------- Instagram


@respx.mock
def test_instagram_reel_resumable_flow(video, no_sleep):
    limit = respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]})
    create = respx.post(f"{G}/1784/media").respond(json={"id": "C1", "uri": "https://rupload.facebook.com/ig-api-upload/v24.0/C1"})
    upload = respx.post("https://rupload.facebook.com/ig-api-upload/v24.0/C1").respond(json={"success": True})
    status = respx.get(f"{G}/C1").mock(
        side_effect=[httpx.Response(200, json={"status_code": "IN_PROGRESS"}), httpx.Response(200, json={"status_code": "FINISHED"})]
    )
    publish = respx.post(f"{G}/1784/media_publish").respond(json={"id": "M9"})
    respx.get(f"{G}/M9").respond(json={"permalink": "https://instagram.com/reel/abc"})

    g = GraphClient("v24.0")
    ig = InstagramClient(g, "1784", "TOKEN")
    req = PublishRequest(kind="reel", media=[video], media_rel=["output/x/reel.mp4"], caption="Opis #tag", cover_rel="output/x/reel.jpg")
    out = ig.publish(req)

    assert out.status == "published" and out.remote_id == "M9" and out.permalink.endswith("/abc")
    assert limit.called and status.call_count == 2
    body = form(create.calls[0].request)
    assert body["media_type"] == "REELS" and body["upload_type"] == "resumable"
    assert body["caption"] == "Opis #tag" and body["share_to_feed"] == "true"
    assert body["cover_url"].startswith("https://rf.example.com/public/")
    up = upload.calls[0].request
    assert up.headers["Authorization"] == "OAuth TOKEN"
    assert up.headers["offset"] == "0" and up.headers["file_size"] == "2048"
    assert len(up.content) == 2048
    assert form(publish.calls[0].request)["creation_id"] == "C1"


@respx.mock
def test_instagram_processing_timeout_returns_processing(video, no_sleep):
    respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]})
    respx.post(f"{G}/1784/media").respond(json={"id": "C1"})
    respx.post("https://rupload.facebook.com/ig-api-upload/v24.0/C1").respond(json={"success": True})
    respx.get(f"{G}/C1").respond(json={"status_code": "IN_PROGRESS"})
    ig = InstagramClient(GraphClient("v24.0"), "1784", "T")
    out = ig.publish(PublishRequest(kind="reel", media=[video], media_rel=["output/a.mp4"], caption="x"))
    assert out.status == "processing" and out.state == {"container_id": "C1"}


@respx.mock
def test_instagram_carousel(jpgs, no_sleep):
    respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]})
    ids = iter(["K1", "K2", "K3", "CAR"])
    media = respx.post(f"{G}/1784/media").mock(side_effect=lambda r: httpx.Response(200, json={"id": next(ids)}))
    respx.get(host="graph.facebook.com", path__regex=r"^/v24.0/(K\d|CAR)$").respond(json={"status_code": "FINISHED"})
    respx.post(f"{G}/1784/media_publish").respond(json={"id": "M1"})
    respx.get(f"{G}/M1").respond(json={"permalink": "https://instagram.com/p/x"})
    ig = InstagramClient(GraphClient("v24.0"), "1784", "T")
    rels = [f"output/c/s{i}.jpg" for i in range(3)]
    out = ig.publish(PublishRequest(kind="carousel", media=jpgs, media_rel=rels, caption="Karuzela"))
    assert out.status == "published"
    calls = [form(c.request) for c in media.calls]
    assert all(c["is_carousel_item"] == "true" and c["image_url"].startswith("https://rf.example.com/public/") for c in calls[:3])
    assert calls[3]["media_type"] == "CAROUSEL" and calls[3]["children"] == "K1,K2,K3" and calls[3]["caption"] == "Karuzela"


@respx.mock
def test_instagram_quota_exhausted(video):
    respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 100, "config": {"quota_total": 100}}]})
    ig = InstagramClient(GraphClient("v24.0"), "1784", "T")
    with pytest.raises(PlatformError) as e:
        ig.publish(PublishRequest(kind="reel", media=[video], media_rel=["output/a.mp4"], caption="x"))
    assert e.value.retryable


@respx.mock
def test_instagram_container_error(video, no_sleep):
    respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]})
    respx.post(f"{G}/1784/media").respond(json={"id": "C1"})
    respx.post("https://rupload.facebook.com/ig-api-upload/v24.0/C1").respond(json={"success": True})
    respx.get(f"{G}/C1").respond(json={"status_code": "ERROR", "status": "Error: unsupported codec"})
    ig = InstagramClient(GraphClient("v24.0"), "1784", "T")
    with pytest.raises(PlatformError, match="codec"):
        ig.publish(PublishRequest(kind="reel", media=[video], media_rel=["output/a.mp4"], caption="x"))


def test_graph_error_classification():
    r = httpx.Response(400)
    e = parse_graph_error(r, {"error": {"code": 190, "message": "Session expired"}})
    assert e and e.auth and not e.retryable
    e = parse_graph_error(r, {"error": {"code": 4, "message": "Too many calls"}})
    assert e and e.retryable and not e.auth
    e = parse_graph_error(r, {"error": {"code": 9007, "error_subcode": 2207027, "message": "Media not ready"}})
    assert e and e.retryable
    e = parse_graph_error(r, {"error": {"code": 10, "message": "Permission denied"}})
    assert e and not e.retryable and "uprawnienia" in str(e)
    assert parse_graph_error(httpx.Response(200), {"id": "1"}) is None


@respx.mock
def test_graph_retries_5xx(no_sleep):
    route = respx.get(f"{G}/me").mock(side_effect=[httpx.Response(503, json={}), httpx.Response(200, json={"id": "1"})])
    assert GraphClient("v24.0").get("me", "T") == {"id": "1"}
    assert route.call_count == 2


def test_meta_authorize_url():
    url = authorize_url("APP", "https://x/cb", "STATE", "v24.0")
    assert url.startswith("https://www.facebook.com/v24.0/dialog/oauth?")
    assert "instagram_content_publish" in url and "pages_manage_posts" in url and "state=STATE" in url


# --------------------------------------------------------------------------- Facebook


@respx.mock
def test_facebook_reel_flow(video, no_sleep):
    start = respx.post(f"{G}/555/video_reels").mock(
        side_effect=[
            httpx.Response(200, json={"video_id": "V1", "upload_url": "https://rupload.facebook.com/video-upload/v24.0/V1"}),
            httpx.Response(200, json={"success": True}),
        ]
    )
    up = respx.post("https://rupload.facebook.com/video-upload/v24.0/V1").respond(json={"success": True})
    respx.get(f"{G}/V1").mock(
        side_effect=[
            httpx.Response(200, json={"status": {"video_status": "processing", "publishing_phase": {"status": "in_progress"}}}),
            httpx.Response(200, json={"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}}, "permalink_url": "/reel/123"}),
        ]
    )
    fb = FacebookClient(GraphClient("v24.0"), "555", "PT")
    out = fb.publish(PublishRequest(kind="reel", media=[video], media_rel=["output/r.mp4"], caption="Rolka FB"))
    assert out.status == "published" and out.permalink == "https://www.facebook.com/reel/123"
    assert form(start.calls[0].request)["upload_phase"] == "start"
    fin = form(start.calls[1].request)
    assert fin["upload_phase"] == "finish" and fin["video_id"] == "V1" and fin["video_state"] == "PUBLISHED" and fin["description"] == "Rolka FB"
    assert up.calls[0].request.headers["file_size"] == "2048"


@respx.mock
def test_facebook_photo_and_multi_photo(jpgs):
    photos = respx.post(f"{G}/555/photos").mock(
        side_effect=[httpx.Response(200, json={"id": f"P{i}", "post_id": f"555_P{i}"}) for i in range(4)]
    )
    feed = respx.post(f"{G}/555/feed").respond(json={"id": "555_99"})
    respx.get(host="graph.facebook.com", path__regex=r"^/v24.0/555_\w+$").respond(json={"permalink_url": "https://facebook.com/p/1"})
    fb = FacebookClient(GraphClient("v24.0"), "555", "PT")

    out = fb.publish(PublishRequest(kind="post", media=jpgs[:1], media_rel=["output/a.jpg"], caption="Post"))
    assert out.remote_id == "555_P0" and out.permalink
    assert b'name="message"' in photos.calls[0].request.content and b"Post" in photos.calls[0].request.content

    out = fb.publish(PublishRequest(kind="carousel", media=jpgs, media_rel=["a", "b", "c"], caption="Wiele"))
    assert out.remote_id == "555_99"
    for c in photos.calls[1:]:
        assert b'name="published"\r\n\r\nfalse' in c.request.content
    body = form(feed.calls[0].request)
    assert json.loads(body["attached_media[0]"]) == {"media_fbid": "P1"}
    assert json.loads(body["attached_media[2]"]) == {"media_fbid": "P3"}
    assert body["message"] == "Wiele"


@respx.mock
def test_facebook_photo_story(jpgs):
    respx.post(f"{G}/555/photos").respond(json={"id": "P1"})
    st = respx.post(f"{G}/555/photo_stories").respond(json={"success": True, "post_id": "S1"})
    fb = FacebookClient(GraphClient("v24.0"), "555", "PT")
    out = fb.publish(PublishRequest(kind="story", media=jpgs[:1], media_rel=["a"], caption=""))
    assert out.remote_id == "S1" and form(st.calls[0].request)["photo_id"] == "P1"


# --------------------------------------------------------------------------- TikTok

T = "https://open.tiktokapis.com"


def test_chunk_plan():
    assert chunk_plan(3_000_000) == (3_000_000, 1)
    assert chunk_plan(64 * 1024 * 1024) == (64 * 1024 * 1024, 1)
    size = 150 * 1024 * 1024
    cs, n = chunk_plan(size)
    assert cs == 10 * 1024 * 1024 and n == 15 and size - cs * (n - 1) < 128 * 1024 * 1024


@respx.mock
def test_tiktok_direct_post(video, no_sleep):
    respx.post(f"{T}/v2/post/publish/creator_info/query/").respond(
        json={"data": {"privacy_level_options": ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], "max_video_post_duration_sec": 600, "duet_disabled": True}, "error": {"code": "ok"}}
    )
    init = respx.post(f"{T}/v2/post/publish/video/init/").respond(
        json={"data": {"publish_id": "PUB1", "upload_url": "https://open-upload.tiktokapis.com/upload/?id=1"}, "error": {"code": "ok"}}
    )
    put = respx.put("https://open-upload.tiktokapis.com/upload/?id=1").respond(status_code=201)
    respx.post(f"{T}/v2/post/publish/status/fetch/").mock(
        side_effect=[
            httpx.Response(200, json={"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok"}}),
            httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [7300000000000000001]}, "error": {"code": "ok"}}),
        ]
    )
    tt = TikTokClient("TT", mode="direct")
    out = tt.publish(PublishRequest(kind="reel", media=[video], media_rel=["output/r.mp4"], caption="TikTok #fyp", duration=20, options={"privacy_level": "PUBLIC_TO_EVERYONE"}))
    assert out.status == "published" and out.remote_id == "7300000000000000001"
    body = json.loads(init.calls[0].request.content)
    assert body["post_info"]["title"] == "TikTok #fyp"
    assert body["post_info"]["privacy_level"] == "PUBLIC_TO_EVERYONE"
    assert body["post_info"]["disable_duet"] is True  # wymuszone ustawieniem konta
    assert body["source_info"] == {"source": "FILE_UPLOAD", "video_size": 2048, "chunk_size": 2048, "total_chunk_count": 1}
    assert init.calls[0].request.headers["Authorization"] == "Bearer TT"
    r = put.calls[0].request
    assert r.headers["Content-Range"] == "bytes 0-2047/2048" and r.headers["Content-Type"] == "video/mp4"


@respx.mock
def test_tiktok_privacy_mismatch(video):
    respx.post(f"{T}/v2/post/publish/creator_info/query/").respond(json={"data": {"privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}})
    tt = TikTokClient("TT", mode="direct")
    with pytest.raises(PlatformError, match="SELF_ONLY"):
        tt.publish(PublishRequest(kind="reel", media=[video], media_rel=["a"], caption="x", options={"privacy_level": "PUBLIC_TO_EVERYONE"}))


@respx.mock
def test_tiktok_inbox_mode(video, no_sleep):
    init = respx.post(f"{T}/v2/post/publish/inbox/video/init/").respond(
        json={"data": {"publish_id": "PUB2", "upload_url": "https://up.example/2"}, "error": {"code": "ok"}}
    )
    respx.put("https://up.example/2").respond(status_code=201)
    respx.post(f"{T}/v2/post/publish/status/fetch/").respond(json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
    out = TikTokClient("TT", mode="inbox").publish(PublishRequest(kind="reel", media=[video], media_rel=["a"], caption="x"))
    assert out.status == "published" and "skrzynki" in out.note
    assert "post_info" not in json.loads(init.calls[0].request.content)


@respx.mock
def test_tiktok_multi_chunk_upload(tmp_path, no_sleep, monkeypatch):
    import reelforge.platforms.tiktok as tk

    monkeypatch.setattr(tk, "MAX_SINGLE", 1000)
    monkeypatch.setattr(tk, "CHUNK", 400)
    big = tmp_path / "big.mp4"
    big.write_bytes(b"a" * 1100)
    respx.post(f"{T}/v2/post/publish/inbox/video/init/").respond(json={"data": {"publish_id": "P", "upload_url": "https://up.example/3"}, "error": {"code": "ok"}})
    put = respx.put("https://up.example/3").respond(status_code=206)
    respx.post(f"{T}/v2/post/publish/status/fetch/").respond(json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
    TikTokClient("TT").publish(PublishRequest(kind="reel", media=[big], media_rel=["a"], caption="x"))
    ranges = [c.request.headers["Content-Range"] for c in put.calls]
    assert ranges == ["bytes 0-399/1100", "bytes 400-1099/1100"]  # ostatni kawałek zabiera resztę


@respx.mock
def test_tiktok_photo_post(jpgs, no_sleep):
    init = respx.post(f"{T}/v2/post/publish/content/init/").respond(json={"data": {"publish_id": "PH"}, "error": {"code": "ok"}})
    respx.post(f"{T}/v2/post/publish/status/fetch/").respond(json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
    TikTokClient("TT", mode="inbox").publish(
        PublishRequest(kind="carousel", media=jpgs, media_rel=["output/1.jpg", "output/2.jpg"], caption="Bardzo długi tytuł karuzeli " * 6 + "\n#tag")
    )
    body = json.loads(init.calls[0].request.content)
    assert body["media_type"] == "PHOTO" and body["post_mode"] == "MEDIA_UPLOAD"
    assert len(body["post_info"]["title"]) <= 90
    assert all(u.startswith("https://rf.example.com/public/") for u in body["source_info"]["photo_images"])


@respx.mock
def test_tiktok_failed_status():
    respx.post(f"{T}/v2/post/publish/status/fetch/").respond(json={"data": {"status": "FAILED", "fail_reason": "spam_risk_too_many_posts"}, "error": {"code": "ok"}})
    with pytest.raises(PlatformError, match="limit publikacji"):
        TikTokClient("TT").check("X")


def test_tiktok_error_parsing():
    e = parse_tiktok_error(httpx.Response(401), {"error": {"code": "access_token_invalid", "message": "bad"}})
    assert e and e.auth
    e = parse_tiktok_error(httpx.Response(429), {"error": {"code": "rate_limit_exceeded"}})
    assert e and e.retryable
    assert parse_tiktok_error(httpx.Response(200), {"data": {}, "error": {"code": "ok"}}) is None
    e = parse_tiktok_error(httpx.Response(400), {"error": "invalid_grant", "error_description": "expired"})
    assert e and e.auth


@respx.mock
def test_tiktok_oauth():
    tok = respx.post(f"{T}/v2/oauth/token/").respond(
        json={"access_token": "A", "refresh_token": "R", "open_id": "O", "expires_in": 86400, "refresh_expires_in": 31536000, "scope": "video.upload"}
    )
    o = TikTokOAuth("ck", "cs")
    assert "client_key=ck" in o.authorize_url("https://x/cb", "S") and "video.publish" in o.authorize_url("https://x/cb", "S")
    res = o.exchange_code("CODE", "https://x/cb")
    assert res["access_token"] == "A" and res["open_id"] == "O"
    body = form(tok.calls[0].request)
    assert body["grant_type"] == "authorization_code" and body["code"] == "CODE" and body["client_secret"] == "cs"


# --------------------------------------------------------------------------- opisy


def test_caption_compose_limits():
    text = "Haczyk #jeden\nTreść"
    out = cap.compose(text, ["#jeden", "dwa", "#trzy", "Dwa"], "instagram")
    assert out.endswith("#dwa #trzy") and out.count("#jeden") == 1
    many = [f"tag{i}" for i in range(50)]
    assert len(cap.HASHTAG.findall(cap.compose("x", many, "instagram"))) == 30
    assert len(cap.HASHTAG.findall(cap.compose("x", many, "tiktok"))) == 8
    long = cap.compose("a" * 3000, [], "instagram")
    assert len(long) == 2200
    assert cap.validate("#a " * 31, "instagram")
    assert not cap.validate("ok", "facebook")
    assert cap.first_line("Pierwsza linia #tag\ndruga", 90) == "Pierwsza linia"
