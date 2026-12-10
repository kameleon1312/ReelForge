"""Panel webowy: strony, logowanie, szybkie tworzenie, publikacje, OAuth."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from reelforge import config, db
from reelforge.services import content as content_svc


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    # render synchronicznie - test widzi gotowy wynik od razu
    monkeypatch.setattr(content_svc, "render_async", lambda cid: content_svc.render(cid))
    from reelforge.web.app import create_app

    return TestClient(create_app(start_scheduler=False), follow_redirects=False)


PAGES = ["/", "/studio", "/content", "/create", "/library", "/calendar", "/accounts", "/brand", "/analytics", "/settings", "/login"]


@pytest.mark.parametrize("path", PAGES)
def test_pages_render(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert r.status_code == 200, r.text[:500]
    assert "ReelForge" in r.text


def test_health(client: TestClient) -> None:
    assert client.get("/health").json()["ok"] is True


def test_login_required_when_password_set(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REELFORGE_ADMIN_PASSWORD", "tajne-haslo")
    config.reset_settings_cache()
    from reelforge.web.app import create_app

    c = TestClient(create_app(start_scheduler=False), follow_redirects=False)
    r = c.get("/content")
    assert r.status_code == 303 and r.headers["location"].startswith("/login")
    assert c.get("/health").status_code == 200
    r = c.post("/login", data={"password": "zle", "next": "/content"})
    assert r.headers["location"] == "/login"
    r = c.post("/login", data={"password": "tajne-haslo", "next": "//evil.com"})
    assert r.headers["location"] == "/"
    assert c.get("/content").status_code == 200
    c.post("/logout")
    assert c.get("/content").status_code == 303


def test_upload_and_quick_carousel(client: TestClient, media_dir: Path) -> None:
    with open(media_dir / "photo.jpg", "rb") as fh:
        r = client.post("/library/upload", files=[("files", ("zdjecie.jpg", fh, "image/jpeg"))], data={"description": "Rower"})
    assert r.status_code == 303
    with db.session_scope() as s:
        asset = s.query(db.Asset).one()
        assert asset.kind == "image" and asset.description == "Rower"
        aid = asset.id
    assert client.get(f"/thumb/{aid}").status_code == 200
    assert client.get("/library").status_code == 200

    r = client.post("/create/carousel", data={"title": "5 porad", "tips": "Jeden\nDwa\nTrzy", "cta": "Zapisz", "cover": aid, "theme": "brand"})
    assert r.status_code == 303
    cid = r.headers["location"].rsplit("/", 1)[-1]
    with db.session_scope() as s:
        item = s.get(db.ContentItem, cid)
        assert item.status == "ready", item.error
        outputs = list(item.outputs)
    detail = client.get(f"/content/{cid}")
    assert detail.status_code == 200 and "5 porad" in detail.text
    assert client.get(f"/media/{outputs[0]}").status_code == 200
    assert client.get("/api/content/" + cid + "/status").json()["status"] == "ready"
    assert client.get("/media/../secret").status_code == 404


def test_quick_sales_video_validation(client: TestClient) -> None:
    r = client.post("/create/sales", data={"product": ""})
    assert r.headers["location"].startswith("/create")


def test_schedule_approve_cancel(client: TestClient, make_account) -> None:  # type: ignore[no-untyped-def]
    acc = make_account("facebook")
    with db.session_scope() as s:
        item = db.ContentItem(kind="post", title="Post", status="ready", spec={}, outputs=["output/x/1.jpg"],
                              captions={"default": "Opis posta"})
        s.add(item)
        s.flush()
        cid = item.id
    r = client.post(f"/content/{cid}/schedule", data={"account_ids": acc, "mode": "schedule", "when": "2030-05-01T12:00"})
    assert r.status_code == 303
    with db.session_scope() as s:
        pub = s.query(db.Publication).one()
        assert pub.status == "scheduled" and pub.scheduled_at.year == 2030
        pid = pub.id
        pub.status = "pending_approval"
    client.post(f"/publications/{pid}/approve")
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "scheduled"
    client.post(f"/publications/{pid}/cancel")
    with db.session_scope() as s:
        assert s.get(db.Publication, pid).status == "cancelled"
    assert client.get("/calendar").status_code == 200
    assert client.get("/").status_code == 200


def test_schedule_rejects_past_date(client: TestClient, make_account) -> None:  # type: ignore[no-untyped-def]
    acc = make_account("facebook")
    with db.session_scope() as s:
        item = db.ContentItem(kind="post", title="Post", status="ready", spec={}, outputs=["output/x/1.jpg"])
        s.add(item)
        s.flush()
        cid = item.id
    past = (db.utcnow() - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M")
    client.post(f"/content/{cid}/schedule", data={"account_ids": acc, "mode": "schedule", "when": past})
    with db.session_scope() as s:
        assert s.query(db.Publication).count() == 0


def test_public_url_signature(client: TestClient, env: Path) -> None:
    from reelforge.storage import public_url

    out = config.get_settings().output_dir / "abc"
    out.mkdir(parents=True)
    (out / "1.jpg").write_bytes(b"jpg")
    url = public_url("output/abc/1.jpg")
    path = urlparse(url).path
    assert client.get(path).status_code == 200
    sig = path.split("/")[2]
    assert client.get(f"/public/{sig[:-1]}x/output/abc/1.jpg").status_code == 404
    assert client.get(f"/public/{sig}/output/abc/2.jpg").status_code == 404


def test_oauth_state_checked(client: TestClient) -> None:
    r = client.get("/connect/meta")
    assert r.status_code == 303
    loc = urlparse(r.headers["location"])
    assert loc.netloc == "www.facebook.com"
    qs = parse_qs(loc.query)
    assert "instagram_content_publish" in qs["scope"][0]
    # zły state -> odrzucone bez wymiany kodu
    r = client.get("/oauth/meta/callback", params={"code": "abc", "state": "wrong"})
    assert r.headers["location"] == "/accounts"

    r = client.get("/connect/tiktok")
    loc = urlparse(r.headers["location"])
    assert loc.netloc == "www.tiktok.com"
    assert "video.publish" in parse_qs(loc.query)["scope"][0]
    r = client.get("/oauth/tiktok/callback", params={"code": "abc", "state": "wrong"})
    assert r.headers["location"] == "/accounts"


def test_brand_save(client: TestClient) -> None:
    r = client.post("/brand", data={"name": "Rowerownia", "handle": "@rowerownia", "tone": "luźny", "language": "pl",
                                    "color_primary": "#FF5500", "color_secondary": "#111111", "color_accent": "#FFD400",
                                    "hashtags_core": "#rower #serwis", "banned_words": "tani, najtańszy"})
    assert r.status_code == 303
    from reelforge.brand import load_brand

    with db.session_scope() as s:
        b = load_brand(s)
        assert b.name == "Rowerownia" and "najtańszy" in b.banned_words


def test_chat_send_without_api_key_reports_error(client: TestClient) -> None:
    import time

    r = client.post("/api/chat/new/send", json={"text": "Cześć"})
    data = r.json()
    assert "run_id" in data
    from reelforge.agent.runner import runs

    run = runs.get(data["run_id"])
    run.thread.join(timeout=30)
    events = []
    while not run.events.empty():
        events.append(run.events.get())
    assert events[-1]["type"] == "closed"
    assert any(e["type"] in ("error", "done") for e in events)
    assert client.post("/api/chat/new/send", json={"text": ""}).status_code == 400
    time.sleep(0)
