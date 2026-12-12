"""Studio: nowe opcje scenariusza, napisy karaoke, rytm, wycinanie ciszy, podgląd, edytor, ustawienia."""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from reelforge import config, db
from reelforge.brand import BrandKit
from reelforge.render import beats, ffmpeg, subtitles
from reelforge.render.preview import fit_canvas, render_frame
from reelforge.render.storyboard import Storyboard, SubtitleCue, Word
from reelforge.services import editing, speech


def _sb(**kw) -> Storyboard:  # type: ignore[no-untyped-def]
    base = {"scenes": [{"duration": 2.0}, {"duration": 2.0}, {"duration": 2.0}], "transition": "fade", "transition_duration": 0.3}
    base.update(kw)
    return Storyboard.model_validate(base)


# --------------------------------------------------------------------------- scenariusz


def test_new_storyboard_fields_and_defaults() -> None:
    sb = Storyboard.model_validate({
        "scenes": [{"duration": 3, "background": {"type": "gradient", "fit": "contain_blur", "speed": 0.5, "audio_volume": 1, "look": "warm"}}],
        "look": "cinematic", "progress_bar": True, "beat_sync": True, "subtitle_style": "karaoke",
    })
    assert sb.scene_look(sb.scenes[0]) == "warm"
    old = Storyboard.model_validate({"scenes": [{"duration": 3}]})  # stare scenariusze dalej działają
    assert old.look == "none" and old.subtitle_style == "classic" and old.scenes[0].background.fit == "cover"
    with pytest.raises(ValueError):
        Storyboard.model_validate({"scenes": [{"duration": 3, "background": {"speed": 8}}]})
    with pytest.raises(ValueError):
        Storyboard.model_validate({"scenes": [{"duration": 3}], "look": "neon"})


# --------------------------------------------------------------------------- rytm


def test_tempo_detection_on_click_track() -> None:
    rate, bpm = beats.RATE, 120
    sig = np.random.default_rng(0).normal(0, 0.003, rate * 12).astype(np.float32)
    period = int(rate * 60 / bpm)
    click = (np.sin(np.linspace(0, 60 * np.pi, 300)) * np.exp(-np.linspace(0, 6, 300))).astype(np.float32)
    for pos in range(int(0.25 * rate), sig.size - 300, period):
        sig[pos:pos + 300] += click
    env = beats.onset_envelope(sig)
    est, strength = beats.estimate_tempo(env)
    assert abs(est - bpm) < 4, est
    bt = beats.track_beats(env, est)
    assert len(bt) >= 20
    diffs = np.diff(bt)
    assert abs(float(np.median(diffs)) - 0.5) < 0.03
    assert abs((bt[0] - 0.25) % 0.5) < 0.05 or abs((bt[0] - 0.25) % 0.5 - 0.5) < 0.05
    assert strength > 0.1


def test_snap_to_beats_moves_cuts_onto_beats() -> None:
    sb = _sb(scenes=[{"duration": 2.1, "texts": [{"text": "A", "start": 1.9}]}, {"duration": 1.7}, {"duration": 2.4}])
    grid = [round(i * 0.5, 3) for i in range(30)]
    out = beats.snap_to_beats(sb, grid)
    td = out.effective_transition
    t = 0.0
    for i in range(len(out.scenes) - 1):
        t += out.scenes[i].duration - (td if i > 0 else 0)
        cut = t - td / 2
        assert min(abs(cut - g) for g in grid) < 1e-6, cut
    assert all(sc.duration >= 0.8 for sc in out.scenes)
    assert out.scenes[0].texts[0].start < out.scenes[0].duration


# --------------------------------------------------------------------------- napisy


def test_group_words_into_short_cues() -> None:
    words = [Word(text=w, start=i * 0.35, end=i * 0.35 + 0.3) for i, w in enumerate("To jest bardzo prosty test napisów. Kolejne zdanie tutaj".split())]
    cues = subtitles.group_words(words)
    assert all(len(c.words) <= 4 for c in cues)
    assert cues[0].start == 0 and cues[-1].text.endswith("tutaj")
    assert any(c.text.endswith("napisów.") for c in cues)  # podział na końcu zdania
    for a, b in zip(cues, cues[1:]):
        assert a.end <= b.start + 1e-6


def test_cue_words_distributed_without_timings() -> None:
    ws = subtitles.cue_words(SubtitleCue(text="raz dwa trzy", start=1.0, end=2.5))
    assert [w.text for w in ws] == ["raz", "dwa", "trzy"]
    assert ws[0].start == 1.0 and abs(ws[-1].end - 2.5) < 1e-6


@pytest.mark.parametrize("style", ["classic", "karaoke", "bold"])
def test_subtitle_track_covers_whole_video(style: str, tmp_path: Path) -> None:
    sb = _sb(subtitle_style=style, subtitles=[
        {"text": "Pierwszy napis tutaj", "start": 0.2, "end": 1.6},
        {"text": "Drugi", "start": 2.0, "end": 3.0, "words": [{"text": "Drugi", "start": 2.1, "end": 2.6}]},
    ])
    total = sb.total_duration
    entries = subtitles.build_track(sb, BrandKit(), tmp_path, total)
    assert abs(sum(d for _, d in entries) - total) < 1e-6
    assert all(d > 0 for _, d in entries)
    frames = {p for p, _ in entries}
    assert len(frames) >= (2 if style == "classic" else 3)
    img = Image.open(entries[1][0])
    assert img.size == sb.size and img.getchannel("A").getbbox() is not None


def test_highlight_color_avoids_pale_accent() -> None:
    assert subtitles.highlight_color(BrandKit(accent_color="#FFFFFF", primary_color="#FF3D6E")) == (255, 61, 110)


# --------------------------------------------------------------------------- podgląd


def test_fit_canvas_modes() -> None:
    wide = Image.new("RGB", (1600, 900), (200, 30, 30))
    for fit in ("cover", "contain_blur", "contain"):
        out = fit_canvas(wide, (540, 960), fit)
        assert out.size == (540, 960)
    contained = fit_canvas(wide, (540, 960), "contain", dark="#000000")
    assert contained.getpixel((270, 10)) == (0, 0, 0) and contained.getpixel((270, 480))[0] > 150


def test_preview_frame_renders_all_layers() -> None:
    sb = Storyboard.model_validate({
        "scenes": [
            {"duration": 3, "background": {"type": "asset", "asset_id": "img", "fit": "contain_blur"},
             "texts": [{"text": "Haczyk", "style": "hook", "position": "upper"}]},
            {"duration": 3},
        ],
        "subtitles": [{"text": "Mowa do kamery", "start": 0.5, "end": 2.0}],
        "subtitle_style": "karaoke", "look": "vivid", "progress_bar": True,
    })
    photo = Image.new("RGB", (1200, 800), (40, 120, 200))
    img = render_frame(sb, 0, 1.0, BrandKit(), lambda aid, t: photo, width=360)
    assert img.size == (360, 640)
    img2 = render_frame(sb, 1, 1.0, BrandKit(), lambda aid, t: None, width=360)  # gradient
    assert img2.size == (360, 640)


# --------------------------------------------------------------------------- cisza


def test_keep_segments_from_silences() -> None:
    segs = editing.keep_segments([(1.0, 2.0), (4.0, 4.3), (6.5, 10.0)], duration=10.0, pad=0.1)
    assert segs[0] == (0.0, 1.1)
    assert segs[1][0] == pytest.approx(1.9)
    # krótka pauza 4.0-4.3 z zapasem 0.1 s -> zostaje 0.1 s przerwy - za mało na cięcie, fragmenty sklejone
    assert len(segs) == 2 and segs[1][1] == pytest.approx(6.6)


# --------------------------------------------------------------------------- automatyczne napisy (z zapisanych czasów słów)


def test_auto_subtitles_maps_clip_and_voiceover_time() -> None:
    with db.session_scope() as s:
        s.add(db.Asset(id="vid", kind="video", filename="v.mp4", path="assets/video/v.mp4", duration=20))
        s.add(db.Asset(id="vo", kind="audio", filename="vo.mp3", path="assets/audio/vo.mp3", duration=10))
    speech.save_words("vid", [Word(text="klip", start=5.0, end=5.4), Word(text="poza", start=12.0, end=12.5)], "test")
    speech.save_words("vo", [Word(text="Cześć", start=0.2, end=0.6), Word(text="wszystkim", start=0.7, end=1.2)], "tts")
    sb = Storyboard.model_validate({
        "scenes": [{"duration": 3}, {"duration": 3, "background": {"type": "asset", "asset_id": "vid", "start": 4.0, "speed": 2.0, "audio_volume": 1}}],
        "transition": "none", "voiceover": {"asset_id": "vo"},
    })
    with db.session_scope() as s:
        cues = speech.auto_subtitles(s, sb, lambda _m: None)
    words = [w for c in cues for w in c.words]
    texts = [w.text for w in words]
    assert texts == ["Cześć", "wszystkim", "klip"]  # "poza" jest poza fragmentem klipu
    klip = words[-1]
    assert klip.start == pytest.approx(3.0 + (5.0 - 4.0) / 2.0)


def test_auto_subtitles_without_speech_explains() -> None:
    with db.session_scope() as s:
        with pytest.raises(speech.SpeechError, match="nie ma mowy"):
            speech.auto_subtitles(s, _sb(), lambda _m: None)


# --------------------------------------------------------------------------- ffprobe zastępczy


def test_probe_fallback_parses_ffmpeg_output(monkeypatch: pytest.MonkeyPatch) -> None:
    out = (
        "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'x.mp4':\n  Duration: 00:01:02.50, start: 0.000000, bitrate: 900 kb/s\n"
        "  Stream #0:0[0x1](und): Video: h264 (High) (avc1 / 0x31637661), yuv420p(progressive), 1920x1080 [SAR 1:1 DAR 16:9], 30 fps\n"
        "      Side data:\n        displaymatrix: rotation of -90.00 degrees\n"
        "  Stream #0:1[0x2](und): Audio: aac (LC) (mp4a / 0x6134706D), 48000 Hz, stereo, fltp, 128 kb/s\n"
    )

    class P:
        stderr = out
        returncode = 1

    monkeypatch.setattr(ffmpeg, "require_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(ffmpeg, "_exec", lambda cmd, timeout: P())
    info = ffmpeg._probe_ffmpeg("x.mp4")
    assert info.duration == pytest.approx(62.5)
    assert (info.width, info.height, info.rotation) == (1920, 1080, 270)
    assert info.display_size == (1080, 1920)
    assert info.has_audio and info.has_video


# --------------------------------------------------------------------------- konfiguracja z panelu


def test_save_user_config_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / "user.env"
    env.write_text("# komentarz\nANTHROPIC_API_KEY=old\nOTHER=1\n", encoding="utf-8")
    monkeypatch.setenv("REELFORGE_ENV_FILE", str(env))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    config.save_user_config({"ANTHROPIC_API_KEY": "sk-new value", "META_APP_ID": "123", "NOT_ALLOWED": "x"})
    text = env.read_text(encoding="utf-8")
    assert "# komentarz" in text and "OTHER=1" in text and "NOT_ALLOWED" not in text
    assert "ANTHROPIC_API_KEY='sk-new value'" in text and "META_APP_ID=123" in text
    assert config.get_settings().anthropic_api_key == "sk-new value"


def test_ensure_secret_key_is_stable(tmp_path: Path) -> None:
    k1 = config.ensure_secret_key(tmp_path / "secret.key")
    assert len(k1) > 40 and config.ensure_secret_key(tmp_path / "secret.key") == k1


# --------------------------------------------------------------------------- panel: edytor i API


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from reelforge.services import content as content_svc

    monkeypatch.setattr(content_svc, "render_async", lambda cid: None)
    from reelforge.web.app import create_app

    return TestClient(create_app(start_scheduler=False), follow_redirects=False)


def _video_item() -> str:
    with db.session_scope() as s:
        it = db.ContentItem(kind="reel", title="Rolka", status="ready", spec=_sb().model_dump(mode="json"), outputs=[])
        s.add(it)
        s.flush()
        return it.id


def test_editor_page_and_spec_api(client: TestClient) -> None:
    cid = _video_item()
    r = client.get(f"/content/{cid}/editor")
    assert r.status_code == 200 and 'id="edBoot"' in r.text
    boot = json.loads(r.text.split('id="edBoot">', 1)[1].split("</script>", 1)[0])
    assert boot["id"] == cid and boot["options"]["looks"] and boot["options"]["voices"]

    spec = boot["spec"]
    spec["look"] = "warm"
    spec["subtitle_style"] = "bold"
    r = client.post(f"/api/content/{cid}/spec", json={"spec": spec, "title": "Nowy tytuł"})
    assert r.status_code == 200, r.text
    with db.session_scope() as s:
        it = s.get(db.ContentItem, cid)
        assert it.spec["look"] == "warm" and it.title == "Nowy tytuł" and it.status == "ready"

    spec["scenes"] = []
    r = client.post(f"/api/content/{cid}/spec", json={"spec": spec})
    assert r.status_code == 422 and "scenes" in r.json()["error"]

    spec2 = _sb().model_dump(mode="json")
    r = client.post(f"/api/content/{cid}/spec", json={"spec": spec2, "render": True})
    assert r.json()["rendering"] is True
    with db.session_scope() as s:
        assert s.get(db.ContentItem, cid).status == "rendering"


def test_preview_frame_endpoint(client: TestClient) -> None:
    spec = _sb(look="bw", progress_bar=True).model_dump(mode="json")
    spec["scenes"][0]["texts"] = [{"text": "Hej", "style": "hook"}]
    r = client.post("/api/preview-frame", json={"spec": spec, "scene": 0, "t": 0.5, "width": 270})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert Image.open(io.BytesIO(r.content)).size == (270, 480)
    r = client.post("/api/preview-frame", json={"spec": {"scenes": []}})
    assert r.status_code == 422


def test_blank_project_opens_editor(client: TestClient) -> None:
    r = client.post("/create/blank", data={"title": "Od zera"})
    assert r.status_code == 303 and r.headers["location"].endswith("/editor")


def test_graphics_redirect_from_editor(client: TestClient) -> None:
    with db.session_scope() as s:
        it = db.ContentItem(kind="post", title="Post", status="ready", spec={"slides": [{"layout": "cover", "headline": "x"}]})
        s.add(it)
        s.flush()
        cid = it.id
    assert client.get(f"/content/{cid}/editor").status_code == 303


def test_jobs_api_and_tts_validation(client: TestClient) -> None:
    assert client.post("/api/tts", json={"text": ""}).status_code == 400
    assert client.get("/api/jobs/nope").status_code == 404


def test_settings_config_saves_without_exposing_secrets(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / "panel.env"
    monkeypatch.setenv("REELFORGE_ENV_FILE", str(env))
    r = client.post("/settings/config", data={"ANTHROPIC_API_KEY": "sk-secret-123", "META_APP_ID": "999", "REELFORGE_AI_EFFORT": "medium"})
    assert r.status_code == 303
    page = client.get("/settings").text
    assert "sk-secret-123" not in page and "999" in page
    # pusty sekret = bez zmian
    client.post("/settings/config", data={"ANTHROPIC_API_KEY": "", "META_APP_ID": "999"})
    assert config.get_settings().anthropic_api_key == "sk-secret-123"
    r = client.post("/settings/config", data={"REELFORGE_PUBLIC_BASE_URL": "http://insecure"})
    assert "REELFORGE_PUBLIC_BASE_URL" not in env.read_text(encoding="utf-8")


def test_oauth_callback_redirects_to_origin(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from reelforge.services import accounts as accounts_svc

    r = client.get("/connect/tiktok")
    state = r.headers["location"].split("state=")[1].split("&")[0]
    monkeypatch.setattr(accounts_svc, "connect_tiktok", lambda s, code, redirect: type("A", (), {"name": "@sklep"})())
    r = client.get("/oauth/tiktok/callback", params={"code": "c", "state": state})
    assert r.status_code == 303 and r.headers["location"].startswith("http://testserver/accounts?m=")
    page = client.get(r.headers["location"].replace("http://testserver", ""))
    assert "@sklep" in page.text
    # stan jednorazowy
    r = client.get("/oauth/tiktok/callback", params={"code": "c", "state": state})
    assert r.headers["location"] == "/accounts"


# --------------------------------------------------------------------------- pełny render nowych efektów (wymaga ffmpeg)


def test_render_with_studio_effects(assets, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from reelforge.services import content as content_svc

    speech.save_words(assets["clip"], [Word(text="Dzień", start=0.3, end=0.7), Word(text="dobry", start=0.8, end=1.2)], "test")
    speech.save_words(assets["voice"], [Word(text="Witaj", start=0.2, end=0.6)], "test")
    spec = {
        "format": "9:16",
        "scenes": [
            {"duration": 2.0, "background": {"type": "asset", "asset_id": assets["clip"], "fit": "contain_blur", "speed": 1.5, "audio_volume": 1}},
            {"duration": 2.0, "background": {"type": "asset", "asset_id": assets["photo"], "fit": "contain_blur", "look": "bw"},
             "texts": [{"text": "Efekty", "style": "hook", "animation": "pop"}]},
            {"duration": 2.0, "background": {"type": "gradient"}, "texts": [{"text": "Koniec", "style": "cta"}]},
        ],
        "look": "cinematic", "progress_bar": True, "beat_sync": True, "subtitle_style": "karaoke",
        "music": {"asset_id": assets["music"], "volume": 0.8},
        "voiceover": {"asset_id": assets["voice"]},
    }
    with db.session_scope() as s:
        sb = Storyboard.model_validate(spec)
        spec["subtitles"] = [c.model_dump() for c in speech.auto_subtitles(s, sb, lambda _m: None)]
        item = content_svc.create(s, "reel", "Efekty", spec)
        cid = item.id
    out = content_svc.render(cid)
    assert out.status == "ready", out.error
    info = ffmpeg.probe(config.get_settings().media_dir / out.outputs[0])
    assert info.has_audio and info.has_video and (info.width, info.height) == (1080, 1920)


def test_talking_reel_requires_video(client: TestClient) -> None:
    assert client.post("/api/create/talking", json={"video": "missing"}).status_code == 400
    assert client.get("/create").status_code == 200


def test_talking_reel_full_flow(client: TestClient, assets, monkeypatch: pytest.MonkeyPatch) -> None:  # type: ignore[no-untyped-def]
    from reelforge.services import jobs

    speech.save_words(assets["clip"], [Word(text="Cześć", start=0.2, end=0.6)], "test")
    r = client.post("/api/create/talking", json={"video": assets["clip"], "hook": "Haczyk", "sub_style": "karaoke", "look": "vivid"})
    job = jobs.wait(jobs.get(r.json()["id"]), timeout=300)
    assert job.status == "done", job.error
    with db.session_scope() as s:
        it = s.get(db.ContentItem, job.result["content_id"])
        assert it.status == "ready" and it.spec["subtitles"] and it.spec["scenes"][0]["texts"][0]["text"] == "Haczyk"
