"""Publikator i harmonogram: planowanie, wysyłka, ponawianie, wygasłe tokeny, statystyki."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
import respx

from reelforge import db
from reelforge.services import content, publisher, scheduler, templates
from reelforge.storage import decrypt, encrypt

G = "https://graph.facebook.com/v24.0"


@pytest.fixture
def reel(assets) -> str:
    spec = templates.photo_reel([assets["photo"]], hook="Haczyk", cta="Kup teraz")
    with db.session_scope() as s:
        item = content.create(s, "reel", "Rolka testowa", spec, captions={"default": "Opis rolki"}, hashtags=["test", "reels"])
        cid = item.id
    content.render(cid)
    return cid


def ig_mocks() -> dict[str, respx.Route]:
    return {
        "limit": respx.get(f"{G}/1784/content_publishing_limit").respond(json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]}),
        "media": respx.post(f"{G}/1784/media").respond(json={"id": "C1"}),
        "up": respx.post("https://rupload.facebook.com/ig-api-upload/v24.0/C1").respond(json={"success": True}),
        "status": respx.get(f"{G}/C1").respond(json={"status_code": "FINISHED"}),
        "publish": respx.post(f"{G}/1784/media_publish").respond(json={"id": "M1"}),
        "link": respx.get(f"{G}/M1").respond(json={"permalink": "https://instagram.com/reel/M1"}),
    }


def test_schedule_requires_ready_and_compat(assets, make_account):
    acc = make_account("tiktok", "open1")
    with db.session_scope() as s:
        idea = content.create(s, "story", "Relacja", {"slides": [{"layout": "cta", "headline": "Hej"}]})
        a = s.get(db.Account, acc)
        with pytest.raises(publisher.PublishError, match="relacji"):
            publisher.schedule(s, idea, a, db.utcnow(), approved=True)


def test_caption_composition_with_brand_tags(reel, make_account):
    from reelforge.brand import BrandKit, save_brand

    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        save_brand(s, BrandKit(hashtags_core=["#marka"]))
        item = s.get(db.ContentItem, reel)
        pub = publisher.schedule(s, item, s.get(db.Account, acc), db.utcnow() + timedelta(hours=2), approved=False)
        assert pub.status == "pending_approval"
        assert pub.caption == "Opis rolki\n\n#test #reels #marka"


@respx.mock
def test_scheduler_publishes_due_and_skips_pending(reel, make_account, no_sleep):
    m = ig_mocks()
    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        item = s.get(db.ContentItem, reel)
        a = s.get(db.Account, acc)
        due = publisher.schedule(s, item, a, db.utcnow() - timedelta(minutes=1), approved=True).id
        pending = publisher.schedule(s, item, a, db.utcnow() - timedelta(minutes=1), approved=False).id
        later = publisher.schedule(s, item, a, db.utcnow() + timedelta(days=1), approved=True).id
    res = scheduler.tick()
    assert res["sent"] == 1
    with db.session_scope() as s:
        p = s.get(db.Publication, due)
        assert p.status == "published" and p.remote_id == "M1" and p.permalink.endswith("/M1")
        assert s.get(db.Publication, pending).status == "pending_approval"
        assert s.get(db.Publication, later).status == "scheduled"
    assert m["publish"].call_count == 1
    # drugi przebieg nie publikuje ponownie
    assert scheduler.tick()["sent"] == 0


@respx.mock
def test_retry_with_backoff_then_success(reel, make_account, no_sleep):
    respx.get(f"{G}/1784/content_publishing_limit").mock(
        side_effect=[httpx.Response(200, json={"error": {"code": 4, "message": "Application request limit reached"}})]
        + [httpx.Response(200, json={"data": [{"quota_usage": 0, "config": {"quota_total": 100}}]})]
    )
    respx.post(f"{G}/1784/media").respond(json={"id": "C1"})
    respx.post("https://rupload.facebook.com/ig-api-upload/v24.0/C1").respond(json={"success": True})
    respx.get(f"{G}/C1").respond(json={"status_code": "FINISHED"})
    respx.post(f"{G}/1784/media_publish").respond(json={"id": "M1"})
    respx.get(f"{G}/M1").respond(json={"permalink": "x"})
    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        pid = publisher.schedule(s, s.get(db.ContentItem, reel), s.get(db.Account, acc), db.utcnow(), approved=True).id
    scheduler.tick()
    with db.session_scope() as s:
        p = s.get(db.Publication, pid)
        assert p.status == "scheduled" and p.attempts == 1 and p.next_attempt_at > db.utcnow()
        assert "limit" in p.last_error
        p.next_attempt_at = db.utcnow() - timedelta(seconds=1)
    scheduler.tick()
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "published"


@respx.mock
def test_expired_token_deactivates_account(reel, make_account, no_sleep):
    respx.get(f"{G}/1784/content_publishing_limit").respond(status_code=401, json={"error": {"code": 190, "message": "Error validating access token"}})
    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        pid = publisher.schedule(s, s.get(db.ContentItem, reel), s.get(db.Account, acc), db.utcnow(), approved=True).id
    scheduler.tick()
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "failed"
        a = s.get(db.Account, acc)
        assert a.active == 0 and "access token" in a.meta["error"]


@respx.mock
def test_processing_then_finished_on_next_tick(reel, make_account, no_sleep, monkeypatch):
    import reelforge.platforms.instagram as ig

    monkeypatch.setattr(ig, "CONTAINER_WAIT_S", 0)
    m = ig_mocks()
    m["status"].mock(side_effect=[httpx.Response(200, json={"status_code": "IN_PROGRESS"})] + [httpx.Response(200, json={"status_code": "FINISHED"})] * 3)
    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        pid = publisher.schedule(s, s.get(db.ContentItem, reel), s.get(db.Account, acc), db.utcnow(), approved=True).id
    publisher.claim(pid)
    publisher.run_publication(pid)
    with db.session_scope() as s:
        p = s.get(db.Publication, pid)
        assert p.status == "processing" and p.remote_state["container_id"] == "C1"
        p.next_attempt_at = db.utcnow() - timedelta(seconds=1)
    scheduler.tick()
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "published"


def test_claim_prevents_double_send(reel, make_account):
    acc = make_account("facebook", "555")
    with db.session_scope() as s:
        pid = publisher.schedule(s, s.get(db.ContentItem, reel), s.get(db.Account, acc), db.utcnow(), approved=True).id
    assert publisher.claim(pid) is True
    assert publisher.claim(pid) is False
    assert publisher.recover_stuck() == 1
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "scheduled"


@respx.mock
def test_tiktok_token_refresh_before_publish(reel, make_account, no_sleep):
    tok = respx.post("https://open.tiktokapis.com/v2/oauth/token/").respond(
        json={"access_token": "NEW", "refresh_token": "R2", "open_id": "O", "expires_in": 86400, "refresh_expires_in": 31536000}
    )
    init = respx.post("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/").respond(
        json={"data": {"publish_id": "P", "upload_url": "https://up.example/1"}, "error": {"code": "ok"}}
    )
    respx.put("https://up.example/1").respond(status_code=201)
    respx.post("https://open.tiktokapis.com/v2/post/publish/status/fetch/").respond(json={"data": {"status": "SEND_TO_USER_INBOX"}, "error": {"code": "ok"}})
    acc = make_account("tiktok", "O", token="OLD", refresh_token_enc=encrypt("R1"), token_expires_at=db.utcnow() - timedelta(minutes=1))
    with db.session_scope() as s:
        pid = publisher.schedule(s, s.get(db.ContentItem, reel), s.get(db.Account, acc), db.utcnow(), approved=True).id
    pub = publisher.publish_now(pid)
    assert pub.status == "published"
    assert tok.called and init.calls[0].request.headers["Authorization"] == "Bearer NEW"
    with db.session_scope() as s:
        a = s.get(db.Account, acc)
        assert decrypt(a.access_token_enc) == "NEW" and decrypt(a.refresh_token_enc) == "R2"


@respx.mock
def test_metrics_refresh(reel, make_account):
    respx.get(f"{G}/M1").respond(json={"like_count": 10, "comments_count": 2})
    respx.get(f"{G}/M1/insights").respond(
        json={"data": [{"name": "views", "values": [{"value": 1500}]}, {"name": "reach", "values": [{"value": 900}]}, {"name": "saved", "values": [{"value": 7}]}]}
    )
    acc = make_account("instagram", "1784")
    with db.session_scope() as s:
        p = db.Publication(content_id=reel, account_id=acc, platform="instagram", status="published", remote_id="M1", published_at=db.utcnow())
        s.add(p)
        s.flush()
        pid = p.id
    m = publisher.refresh_metrics(pid)
    assert m == {"likes": 10, "comments": 2, "views": 1500, "reach": 900, "saved": 7}


def test_public_url_required_for_ig_images(assets, make_account, monkeypatch):
    from reelforge import config

    monkeypatch.setenv("REELFORGE_PUBLIC_BASE_URL", "")
    config.reset_settings_cache()
    spec = templates.tips_carousel("T", ["a", "b"])
    with db.session_scope() as s:
        cid = content.create(s, "carousel", "K", spec).id
    content.render(cid)
    acc = make_account("instagram", "1784")
    fb = make_account("facebook", "555")
    with db.session_scope() as s:
        item = s.get(db.ContentItem, cid)
        with pytest.raises(publisher.PublishError, match="PUBLIC_BASE_URL"):
            publisher.schedule(s, item, s.get(db.Account, acc), db.utcnow(), approved=True)
        assert publisher.schedule(s, item, s.get(db.Account, fb), db.utcnow(), approved=True).status == "scheduled"
