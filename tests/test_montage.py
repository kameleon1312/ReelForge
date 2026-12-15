"""Silnik montażu: przejścia, efekty, filtry, typografia, style, muzyka, edytor i usuwanie z biblioteki."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelforge import db
from reelforge.brand import BrandKit
from reelforge.render import effects, fonts, looks, sampler, transitions, typo
from reelforge.render.engine import Composer, FrameMedia
from reelforge.render.storyboard import Storyboard
from reelforge.services import content as content_svc
from reelforge.services import director, editstyles, showcase

W, H = 180, 320


def plate(seed: int) -> np.ndarray:
    r = np.random.default_rng(seed)
    small = r.integers(20, 235, (8, 5, 3), dtype=np.uint8)
    return np.repeat(np.repeat(small, H // 8, 0), W // 5, 1)


def comp(spec: dict) -> Composer:
    sb = Storyboard.model_validate(spec)
    return Composer(sb, BrandKit(), FrameMedia(lambda *_a, **_k: plate(1)), width=W)


def scene(**kw) -> dict:  # type: ignore[no-untyped-def]
    return {"duration": 2.0, "background": {"type": "gradient", "color": "#203060", "color2": "#104020"}, **kw}


# --------------------------------------------------------------------------- przejścia, efekty, filtry


@pytest.mark.parametrize("name", sorted(transitions.REGISTRY))
def test_transition_starts_at_a_and_ends_at_b(name: str) -> None:
    a, b = plate(1), plate(2)
    keep = a.copy(), b.copy()
    for p in (0.0, 0.25, 0.5, 0.75, 1.0):
        f = transitions.render(name, a, b, p, dt=0.1, seed=3)
        assert f.shape == a.shape and f.dtype == np.uint8, (name, p)
    assert (a == keep[0]).all() and (b == keep[1]).all(), "przejście zmieniło klatki źródłowe"
    first = transitions.render(name, a, b, 0.0, dt=0.03, seed=3).astype(int)
    last = transitions.render(name, a, b, 1.0, dt=0.03, seed=3).astype(int)
    # początek bliżej ujęcia A, koniec bliżej ujęcia B - bez skoku na cięciu
    assert np.abs(first - a).mean() < np.abs(first - b).mean(), name
    assert np.abs(last - b).mean() < np.abs(last - a).mean(), name


@pytest.mark.parametrize("name", sorted(effects.REGISTRY))
def test_effect_renders_and_is_visible(name: str) -> None:
    bright = {"type": "gradient", "color": "#FFF6E0", "color2": "#203060"}  # część efektów działa na światłach
    base, fx = (comp({"scenes": [scene(background=bright, effects=e), scene()]}) for e in ([], [name]))
    diff = 0.0
    for t in (0.03, 0.2, 0.5, 1.0, 1.5):
        f = fx.frame(t)
        assert f.shape[:2] == (H, W) and f.dtype == np.uint8
        diff = max(diff, float(np.abs(f.astype(int) - base.frame(t).astype(int)).max()))
    assert diff > 0, f"{name} nic nie zmienia"


def test_looks_change_image_and_strength_scales() -> None:
    img = plate(4)
    for key in looks.LOOK_LABELS:
        out = looks.apply(img, key)
        assert out.shape == img.shape and out.dtype == np.uint8
        if key != "none":
            full = np.abs(out.astype(int) - img).mean()
            half = np.abs(looks.apply(img, key, 0.5).astype(int) - img).mean()
            assert 0 < half < full, key


def test_catalogue_is_rich_and_consistent() -> None:
    from reelforge.render.music import STYLES
    from reelforge.render.sound import SFX_LABELS, sfx

    assert len(transitions.REGISTRY) >= 90 and len(effects.REGISTRY) >= 50 and len(looks.LOOK_LABELS) >= 25
    assert len(typo.PRESETS) >= 20 and len(STYLES) >= 20 and len(editstyles.EDIT_STYLES) >= 15
    for kind in SFX_LABELS:
        x, _peak = sfx(kind, seed=1)
        assert np.isfinite(x).all() and 0.05 < np.abs(x).max() <= 1.01, kind


# --------------------------------------------------------------------------- tekst


def test_bundled_fonts_support_polish() -> None:
    for o in fonts.options(system=False):
        assert fonts.supports_polish(fonts.load(o["key"], 700, 40)), o["key"]


@pytest.mark.parametrize("field,names", [
    ("preset", list(typo.PRESETS)), ("effect", list(typo.TEXT_EFFECTS)), ("box", list(typo.TEXT_BOXES)),
    ("animation", list(typo.TEXT_ANIMATIONS)), ("animation_out", list(typo.TEXT_OUTS)), ("loop", list(typo.TEXT_LOOPS)),
])
def test_every_text_option_draws(field: str, names: list[str]) -> None:
    clean = comp({"scenes": [scene(), scene()]}).frame(1.0)
    for n in names:
        c = comp({"scenes": [scene(texts=[{"text": "Zażółć *gęślą* jaźń", "style": "title", "start": 0, "end": 1.8, field: n}]), scene()]})
        for t in (0.0, 0.1, 1.7, 1.79):
            c.frame(t)
        diff = np.abs(c.frame(1.0).astype(int) - clean.astype(int)).max(axis=2)
        assert (diff > 40).sum() > 60, f"{field}={n}: tekst niewidoczny"


def test_text_stays_in_frame_when_dragged_to_edge() -> None:
    sb = Storyboard.model_validate({"scenes": [scene(texts=[{"text": "Długi tekst przy krawędzi", "x": 1.0, "y": 0.0}]), scene()]})
    x0, y0, x1, y1 = typo.TextClip(sb.scenes[0].texts[0], BrandKit(), (1080, 1920), 2.0).bbox
    assert x0 >= 0 and y0 >= 0 and x1 <= 1080 and y1 <= 1920


def test_unknown_names_are_rejected() -> None:
    for bad in ({"transition": "nie_ma"}, {"effects": ["nie_ma"]}, {"texts": [{"text": "a", "color": "zielony"}]}):
        with pytest.raises(ValidationError):
            Storyboard.model_validate({"scenes": [scene(), scene(**bad)]})


def test_emphasize_marks_one_word() -> None:
    assert director.emphasize("Zrób to w 5 minut").count("*") == 2
    assert "5" in director.emphasize("Zrób to w 5 minut").split("*")[1]
    assert director.emphasize("Mam *własne* słowo") == "Mam *własne* słowo"
    assert director.emphasize("199 zł|129 zł") == "199 zł|129 zł"


# --------------------------------------------------------------------------- style montażu


@pytest.mark.parametrize("key", list(editstyles.EDIT_STYLES))
def test_restyle_keeps_content(key: str) -> None:
    spec = Storyboard.model_validate({"transition": "cut", "scenes": [
        scene(duration=1.4, texts=[{"text": "Haczyk", "style": "hook"}]), scene(duration=0.7), scene(duration=2.5),
        scene(duration=0.5), scene(texts=[{"text": "Zamów", "style": "cta"}]),
    ]}).model_dump(mode="json")
    before = json.dumps(spec)
    out = Storyboard.model_validate(editstyles.restyle(spec, key, seed=2)).model_dump(mode="json")
    assert json.dumps(spec) == before, "oryginał nie może się zmienić"
    assert [s["duration"] for s in out["scenes"]] == [s["duration"] for s in spec["scenes"]]
    assert [[t["text"].replace("*", "") for t in s["texts"]] for s in out["scenes"]] == [[t["text"] for t in s["texts"]] for s in spec["scenes"]]
    assert out != spec


def test_edit_styles_use_existing_names() -> None:
    from reelforge.render.music import STYLES

    for fam in editstyles.FEELING_STYLES.values():
        assert set(fam) <= set(editstyles.EDIT_STYLES)
    assert set(director.Brief.model_fields) >= {"edit_style", "format"}
    with pytest.raises(ValidationError):
        director.Brief.model_validate({"asset_ids": ["x"], "edit_style": "nie_ma"})
    for s in editstyles.EDIT_STYLES.values():
        assert s.label and s.hint and s.color.startswith("#")
    assert {"energy", "cinematic", "chill"} <= set(STYLES)


# --------------------------------------------------------------------------- muzyka


def test_soundfont_note_has_pitch() -> None:
    if not sampler.available():
        pytest.skip("brak pliku SoundFont")
    x = sampler.note(0, 0, 69, 100, 1.0)  # fortepian, a1 = 440 Hz
    mono = np.asarray(x, float).reshape(len(x), -1).mean(axis=1)
    seg = mono[4000:4000 + 32768] if len(mono) > 36768 else mono
    spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
    from reelforge.render.sound import SR

    f = np.fft.rfftfreq(len(seg), 1 / SR)
    band = (f > 300) & (f < 600)
    assert abs(f[band][spec[band].argmax()] - 440) < 5


def test_music_without_soundfont_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.render import music

    monkeypatch.setattr(sampler, "available", lambda: False)
    x, comp_ = music.render(music.simple_plan("energy", 6, seed=3))
    assert np.isfinite(x).all() and np.abs(x).max() > 0.2 and comp_.key_name


# --------------------------------------------------------------------------- miniatury i edytor


def test_showcase_thumbnails_are_cached() -> None:
    p = showcase.thumbnail("transition", "whip_left")
    assert p.read_bytes()[8:12] == b"WEBP"
    m = p.stat().st_mtime_ns
    assert showcase.thumbnail("transition", "whip_left").stat().st_mtime_ns == m
    with pytest.raises(KeyError):
        showcase.thumbnail("transition", "../../x")


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(content_svc, "render_async", lambda cid: None)
    from reelforge.web.app import create_app

    return TestClient(create_app(start_scheduler=False), follow_redirects=False)


def make_video(assets: dict[str, str], title: str = "Film testowy") -> str:
    with db.session_scope() as s:
        c = content_svc.create(s, "reel", title, {
            "scenes": [scene(background={"type": "asset", "asset_id": assets["photo"]}, texts=[{"text": "Hej"}]), scene()],
            "music": {"asset_id": assets["music"], "volume": 0.5},
        })
        c.status = "ready"
        return c.id


def test_editor_options_and_fonts_api(client: TestClient, assets: dict[str, str]) -> None:
    cid = make_video(assets)
    page = client.get(f"/content/{cid}/editor")
    assert page.status_code == 200
    boot = json.loads(page.text.split('id="edBoot"', 1)[1].split(">", 1)[1].split("</script>", 1)[0].replace("<\\/", "</"))
    assert len(boot["options"]["transitions"]) > 90 and boot["healed"] == []
    assert client.get("/api/font-sample", params={"key": "anton", "text": "Żółć"}).headers["content-type"] == "image/png"
    assert client.get("/api/font-sample", params={"key": "nie_ma"}).status_code == 404
    assert client.get("/api/showcase/preset/viral").status_code == 200
    assert client.get("/api/showcase/preset/nie_ma").status_code == 404


def test_custom_font_upload_use_and_delete(client: TestClient) -> None:
    src = Path(fonts.__file__).resolve().parents[3] / "assets" / "fonts"
    ttf = next(src.glob("*.ttf"))
    r = client.post("/api/fonts", files={"file": ("Moja Czcionka.ttf", ttf.read_bytes())})
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    assert any(o["key"] == key for o in client.get("/api/fonts", params={"system": False}).json())
    Storyboard.model_validate({"scenes": [scene(texts=[{"text": "ż", "font": key}]), scene()]})
    assert client.post("/api/fonts", files={"file": ("zla.ttf", b"to nie jest czcionka")}).status_code == 422
    assert client.post("/api/fonts/delete", json={"key": key}).json()["ok"]
    assert client.post("/api/fonts/delete", json={"key": "anton"}).status_code == 404  # wbudowanych nie usuwamy


def test_restyle_and_preview_video_api(client: TestClient, assets: dict[str, str]) -> None:
    spec = {"scenes": [scene(texts=[{"text": "Cześć"}]), scene()], "auto_sfx": True}
    r = client.post("/api/restyle", json={"style": "viral", "spec": spec})
    assert r.status_code == 200 and r.json()["label"] == "Viral"
    assert client.post("/api/restyle", json={"style": "nie_ma", "spec": spec}).status_code == 400
    job = client.post("/api/preview-video", json={"spec": r.json()["spec"]}).json()
    for _ in range(240):
        st = client.get(f"/api/jobs/{job['id']}").json()
        if st["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert st["status"] == "done", st
    res = st.get("result") or st
    video = client.get(res["url"])
    assert video.status_code == 200 and video.content[4:8] == b"ftyp"
    assert client.get("/api/preview-video/..%2F..%2Freelforge.db").status_code == 404


# --------------------------------------------------------------------------- usuwanie


def test_library_delete_and_project_healing(client: TestClient, assets: dict[str, str], env: Path) -> None:
    cid = make_video(assets)
    ids = [assets["photo"], assets["music"], assets["clip"]]
    used = client.post("/api/library/usage", json={"ids": ids}).json()
    assert used[assets["photo"]] == ["Film testowy"] and assets["clip"] not in used
    with db.session_scope() as s:
        from reelforge.storage import abs_media

        files = [abs_media(s.get(db.Asset, i).path) for i in ids]
    assert all(f.exists() for f in files)
    r = client.post("/api/library/delete", json={"ids": [*ids, "nie-ma"]}).json()
    assert r["deleted"] == 3 and r["errors"] == [] and not any(f.exists() for f in files)
    assert client.get("/library").status_code == 200

    with db.session_scope() as s:
        spec = s.get(db.ContentItem, cid).spec
        healed, notes = content_svc.heal_spec(s, spec)
        assert healed["music"] is None and healed["scenes"][0]["background"]["type"] == "gradient" and len(notes) == 2
        assert spec["music"], "zapisany scenariusz nie może się zmienić bez zapisu"
    assert client.post(f"/api/content/{cid}/spec", json={"spec": spec}).status_code == 422
    assert client.post(f"/api/content/{cid}/spec", json={"spec": healed}).status_code == 200


def test_content_delete_skips_busy(client: TestClient, assets: dict[str, str]) -> None:
    a, b = make_video(assets, "Wolny"), make_video(assets, "Zajęty")
    with db.session_scope() as s:
        s.get(db.ContentItem, b).status = "rendering"
    r = client.post("/api/content/delete", json={"ids": [a, b]}).json()
    assert r["deleted"] == 1 and "Zajęty" in r["errors"][0]
    with db.session_scope() as s:
        assert s.get(db.ContentItem, a) is None and s.get(db.ContentItem, b) is not None


def test_interrupted_render_is_recovered(assets: dict[str, str]) -> None:
    from datetime import timedelta

    a, b = make_video(assets, "Przerwany"), make_video(assets, "W toku")
    with db.session_scope() as s:
        for cid, age in ((a, 45), (b, 2)):
            c = s.get(db.ContentItem, cid)
            c.status, c.updated_at = "rendering", db.utcnow() - timedelta(minutes=age)
    assert content_svc.recover_stuck() == 1
    with db.session_scope() as s:
        assert s.get(db.ContentItem, a).status == "failed" and s.get(db.ContentItem, b).status == "rendering"


def test_deleting_logo_clears_brand(assets: dict[str, str]) -> None:
    from reelforge.brand import load_brand, save_brand
    from reelforge.services.assets import delete_many

    with db.session_scope() as s:
        b = load_brand(s)
        b.logo_asset_id = assets["photo"]
        save_brand(s, b)
        delete_many(s, [assets["photo"]])
        assert not load_brand(s).logo_asset_id


# --------------------------------------------------------------------------- agent


def test_agent_styles_restyle_and_delete(assets: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.agent import tools

    def fake_render(_c, cid: str):  # type: ignore[no-untyped-def]
        with db.session_scope() as s:
            s.get(db.ContentItem, cid).status = "ready"
        return tools.ToolOutput.text({"content_id": cid})

    monkeypatch.setattr(tools, "_render_and_report", fake_render)
    ctx = tools.ToolContext(session_id="t", emit=lambda *_a: None)

    def call(name: str, **kw) -> dict:  # type: ignore[no-untyped-def]
        out, err = tools.execute(ctx, name, kw)
        assert not err, out.content
        return json.loads(out.content[0]["text"])

    top = call("list_styles")
    assert "viral" in top["style_montazu"]
    everything = call("list_styles", sections=top["pozostale_sekcje"])
    assert all(everything.values())
    cid = make_video(assets)
    copy_id = call("restyle_video", content_id=cid, edit_style="cinematic", as_copy=True)["content_id"]
    assert copy_id != cid
    plan = call("delete_items", asset_ids=[assets["photo"]], content_ids=[copy_id])
    assert plan["usunieto"] is False and plan["do_usuniecia"]["pliki"][0]["uzywany_w"]
    with db.session_scope() as s:
        assert s.get(db.ContentItem, copy_id) is not None and s.get(db.Asset, assets["photo"]) is not None
    assert call("delete_items", asset_ids=[assets["photo"]], content_ids=[copy_id], confirm=True)["usunieto"] == {"pliki": 1, "tresci": 1}
    with db.session_scope() as s:
        assert s.get(db.ContentItem, copy_id) is None and s.get(db.Asset, assets["photo"]) is None


def test_facebook_reel_requires_vertical(assets: dict[str, str]) -> None:
    from types import SimpleNamespace

    from reelforge.services import publisher

    with db.session_scope() as s:
        c = content_svc.create(s, "reel", "Poziomy", {"format": "16:9", "scenes": [scene(), scene()]})
        c.status, c.outputs, c.duration = "ready", ["x.mp4"], 4.0
        with pytest.raises(Exception, match="9:16"):
            publisher.check_compat(c, SimpleNamespace(platform="facebook"))
