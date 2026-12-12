"""Reżyser: analiza ujęć, kompozytor muzyki, sound design, plan montażu i kreator w panelu."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import numpy as np
import pytest

from reelforge import db
from reelforge.render import analysis, music, sound
from reelforge.render.storyboard import Storyboard

# --------------------------------------------------------------------------- dźwięk


@pytest.mark.parametrize("kind", list(sound.SFX_LABELS))
def test_sfx_are_stereo_and_clean(kind: str) -> None:
    audio, peak = sound.sfx(kind, seed=3)
    assert audio.ndim == 2 and audio.shape[1] == 2
    assert np.isfinite(audio).all()
    assert 0 < np.abs(audio).max() <= 1.0
    assert 0 <= peak <= len(audio) / sound.SR


# --------------------------------------------------------------------------- muzyka


@pytest.mark.parametrize("style", list(music.STYLES))
def test_music_every_style_renders(style: str) -> None:
    plan = music.simple_plan(style, 8, seed=5)
    audio, comp = music.render(plan)
    assert audio.shape[0] >= int(7.9 * music.SR)
    assert np.isfinite(audio).all() and np.abs(audio).max() <= 1.0
    assert comp.key_name and comp.events


def test_music_drop_is_louder_than_intro() -> None:
    plan = music.simple_plan("energy", 16, seed=2, drop_at=8.0)
    audio, _ = music.render(plan)
    mono = audio.mean(axis=1)

    def rms(a: float, b: float) -> float:
        seg = mono[int(a * music.SR): int(b * music.SR)]
        return float(np.sqrt((seg ** 2).mean()))

    assert rms(8.2, 11) > rms(0.5, 3.5) * 1.3


def test_music_write_is_normalized(tmp_path: Path) -> None:
    from reelforge.render import ffmpeg

    if ffmpeg.ffmpeg_bin() is None:
        pytest.skip("ffmpeg niedostępny")
    path, _ = music.write(music.simple_plan("chill", 6, seed=1), tmp_path / "t.m4a")
    assert path.exists() and path.stat().st_size > 10_000
    assert abs(ffmpeg.probe(path).duration - 6) < 0.4


# --------------------------------------------------------------------------- analiza ujęć


def test_analysis_detects_camera_pan(tmp_path: Path, media_dir: Path) -> None:
    from reelforge.render import ffmpeg

    src = tmp_path / "pan.mp4"
    # kadr przesuwa się w prawo po dużym obrazie -> treść ucieka w lewo
    subprocess.run([ffmpeg.ffmpeg_bin(), "-loglevel", "error", "-y", "-loop", "1", "-i", str(media_dir / "photo.jpg"),
                    "-vf", "crop=640:640:x='t*150':y=200", "-t", "3", "-r", "30", str(src)], check=True)
    a = analysis.analyze(src, "video")
    assert a.main_direction == "left"
    assert 0 <= a.energy <= 1 and 0 <= a.quality <= 1
    restored = analysis.ClipAnalysis.from_dict(a.to_dict())
    assert restored.main_direction == "left"
    start, score = a.best_window(1.0)
    assert 0 <= start <= a.duration - 1.0 + 1e-6 and 0 <= score <= 1.5


def test_analysis_image(media_dir: Path) -> None:
    a = analysis.analyze(media_dir / "photo.jpg", "image")
    assert a.kind == "image" and a.orientation == "poziome"
    assert a.label().startswith("zdjęcie")
    assert len(a.palette) >= 2


# --------------------------------------------------------------------------- scenariusz: przejścia per cięcie


def test_storyboard_per_cut_timing() -> None:
    sb = Storyboard.model_validate({
        "transition": "fade", "transition_duration": 0.4,
        "scenes": [
            {"duration": 2, "background": {"type": "color"}},
            {"duration": 2, "background": {"type": "color"}, "transition": "cut"},
            {"duration": 2, "background": {"type": "color"}, "transition": "whip_left"},
            {"duration": 2, "background": {"type": "color"}},
        ],
    })
    assert [sb.cut_duration(i) for i in range(1, 4)] == [0.0, 0.24, 0.4]
    assert sb.total_duration == pytest.approx(8 - 0.64)
    starts = sb.scene_starts()
    assert starts[1] == pytest.approx(2.0) and starts[2] == pytest.approx(3.76)
    assert sb.cut_times()[1] == pytest.approx(3.76 + 0.12)


def test_storyboard_rejects_scene_shorter_than_its_transitions() -> None:
    with pytest.raises(ValueError):
        Storyboard.model_validate({"scenes": [
            {"duration": 2, "background": {"type": "color"}},
            {"duration": 0.5, "background": {"type": "color"}, "transition": "leak"},
            {"duration": 2, "background": {"type": "color"}, "transition": "leak"},
        ]})


# --------------------------------------------------------------------------- reżyser


def _shots(media_dir: Path, tmp_path: Path) -> list[str]:
    from reelforge.render import ffmpeg
    from reelforge.services.assets import ingest

    exe = ffmpeg.ffmpeg_bin()
    files = []
    for i, (src, f) in enumerate([("testsrc2", "crop=720:1280:x='t*60':y=0"), ("mandelbrot", "scale=720:1280"), ("life", "scale=720:1280")]):
        p = tmp_path / f"shot{i}.mp4"
        size = "1600x1300" if src == "testsrc2" else "360x640"
        subprocess.run([exe, "-loglevel", "error", "-y", "-f", "lavfi", "-i", f"{src}=s={size}:r=25", "-vf", f, "-t", "3", "-pix_fmt", "yuv420p", str(p)], check=True)
        files.append(p)
    ids = []
    with db.session_scope() as s:
        for p in files:
            ids.append(ingest(s, p, p.name).id)
        ids.append(ingest(s, media_dir / "portrait.png", "portrait.png").id)
    return ids


def test_director_questions_and_plan(media_dir: Path, tmp_path: Path) -> None:
    from reelforge.services import director, footage

    ids = _shots(media_dir, tmp_path)
    with db.session_scope() as s:
        q = director.questions(s, ids)
        assert len(q["clips"]) == 4
        assert {x["id"] for x in q["questions"]} >= {"first_asset_id", "hero_asset_id"}
        an = footage.analyze_many(s, ids)
        for feeling in director.FEELINGS:
            brief = director.Brief(asset_ids=ids, feeling=feeling, length=12, hook="Test", cta="Kup", use_ai=False)
            plan = director.build_plan(s, brief, 0, 7, an)
            roles = [sl.role for sl in plan.slots]
            assert roles[0] == "hook" and roles[-1] == "cta" and "hero" in roles
            # cięcia trafiają w beat muzyki
            for sl in plan.slots[1:]:
                k = sl.start / plan.beat
                assert abs(k - round(k)) < 0.02
            director._place_texts(plan.slots, brief, {})
            sb = Storyboard.model_validate(director.to_storyboard(plan, brief, an, None))
            assert abs(sb.total_duration - plan.duration) < 0.6
            assert sb.scenes[0].texts and sb.scenes[-1].texts


def test_director_end_to_end(media_dir: Path, tmp_path: Path) -> None:
    from reelforge.db import Asset, ContentItem
    from reelforge.services import director

    ids = _shots(media_dir, tmp_path)
    brief = director.Brief(asset_ids=ids, feeling="energia", pace="dynamiczne", length=7, hook="Trzy sekundy", cta="Sprawdź",
                           use_ai=False, variants=1)
    msgs: list[str] = []
    with db.session_scope() as s:
        res = director.direct(s, brief, progress=msgs.append, seed=3)
    with db.session_scope() as s:
        c = s.get(ContentItem, res.content_ids[0])
        assert c.status == "ready", c.error
        assert c.created_by == "director"
        assert 6 <= c.duration <= 8.5
        sb = Storyboard.model_validate(c.spec)
        assert sb.music is not None
        track = s.get(Asset, sb.music.asset_id)
        assert "muzyka-reelforge" in (track.tags or [])
    assert any("Komponuję" in m for m in msgs)
    assert res.plans[0]["os_czasu"][0]["rola"] == "hook"


# --------------------------------------------------------------------------- panel


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch):
    from fastapi.testclient import TestClient

    from reelforge.web.app import create_app

    return TestClient(create_app(start_scheduler=False), follow_redirects=False)


def _wait(client, job: dict) -> dict:  # type: ignore[no-untyped-def]
    for _ in range(600):
        if job["status"] != "running":
            return job
        time.sleep(0.2)
        job = client.get(f"/api/jobs/{job['id']}").json()
    raise AssertionError("zadanie nie zakończyło się")


def test_director_page_and_api(client, assets: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    r = client.get("/director")
    assert r.status_code == 200 and "Reżyser" in r.text and "director.js" in r.text

    job = _wait(client, client.post("/api/director/analyze", json={"asset_ids": [assets["photo"], assets["clip"]]}).json())
    assert job["status"] == "done", job["error"]
    assert len(job["result"]["clips"]) == 2

    bad = client.post("/api/director/run", json={"brief": {"asset_ids": []}})
    assert bad.status_code == 422
    # podpowiedzi haczyków działają offline (wbudowany copywriter, bez klucza API)
    r = client.post("/api/director/hooks", json={"brief": {"asset_ids": [assets["photo"]], "goal": "sprzedaz"}})
    assert r.status_code == 200 and len(r.json()["hooks"]) == 5


def test_music_generator_api(client) -> None:  # type: ignore[no-untyped-def]
    job = _wait(client, client.post("/api/music/generate", json={"style": "luxury", "duration": 8}).json())
    assert job["status"] == "done", job["error"]
    assert job["result"]["asset"]["kind"] == "audio"
    assert client.post("/api/music/generate", json={"style": "polka"}).status_code == 400
    r = client.get("/library")
    assert "Kompozytor muzyki" in r.text


def test_agent_has_director_tools() -> None:
    from reelforge.agent import tools

    names = {t["name"] for t in tools.tool_definitions()}
    assert {"direct_reel", "compose_music", "analyze_footage"} <= names
    assert names == set(tools.HANDLERS)
