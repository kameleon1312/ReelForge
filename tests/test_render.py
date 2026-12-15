from __future__ import annotations

import pytest
from PIL import Image

from reelforge import db
from reelforge.brand import BrandKit
from reelforge.render import ffmpeg
from reelforge.render.graphics import GraphicSpec
from reelforge.render.storyboard import Storyboard
from reelforge.render.text import bind_orphans, clean_text, fit, font, render_block, wrap
from reelforge.services import content, templates
from reelforge.storage import abs_media


def test_orphans_and_emoji():
    assert bind_orphans("Zrób to w 5 minut i zyskaj") == "Zrób to w 5 minut i zyskaj"
    assert clean_text("Hej 🚀 świecie ✨!") == "Hej świecie !"
    f = font("Bold", 40)
    lines = wrap("Zautomatyzuj treści w 5 minut dziennie", f, 420)
    assert all(not ln.endswith((" w", " 5")) for ln in lines)


def test_fit_shrinks_long_text():
    f, lines = fit("Bardzo długi nagłówek " * 6, "ExtraBold", 600, 3, 90, 40)
    assert len(lines) <= 3 or f.size == 40


@pytest.mark.parametrize("style", ["hook", "title", "body", "caption", "price", "cta", "badge", "small"])
def test_styles_render(style):
    img = render_block("Cena 199 zł|129 zł" if style == "price" else "Zażółć gęślą jaźń", style, BrandKit(), 900)
    assert img.mode == "RGBA" and img.width > 50 and img.getbbox() is not None


def test_storyboard_validation():
    with pytest.raises(ValueError):
        Storyboard.model_validate({"scenes": []})
    with pytest.raises(ValueError):  # tekst po końcu sceny
        Storyboard.model_validate({"scenes": [{"duration": 2, "texts": [{"text": "x", "start": 3}]}]})
    with pytest.raises(ValueError):  # nieznany styl
        Storyboard.model_validate({"scenes": [{"duration": 2, "texts": [{"text": "x", "style": "nope"}]}]})
    sb = Storyboard.model_validate({"scenes": [{"duration": 3}, {"duration": 2}], "transition_duration": 0.5})
    assert sb.total_duration == pytest.approx(4.5)
    assert sb.scene_starts() == [0.0, 2.5]


def test_reel_render_full_pipeline(assets):
    spec = {
        "format": "9:16",
        "scenes": [
            {"duration": 2.0, "background": {"type": "asset", "asset_id": assets["photo"], "motion": "zoom_in"},
             "texts": [{"text": "Haczyk 🔥 testowy", "style": "hook", "position": "upper", "animation": "pop"}]},
            {"duration": 2.0, "background": {"type": "asset", "asset_id": assets["clip"]},
             "texts": [{"text": "Korzyść", "style": "body", "animation": "slide_up", "start": 0.2, "end": 1.6},
                       {"text": "Pisze się", "style": "small", "position": "bottom", "animation": "typewriter"}]},
            {"duration": 2.0, "background": {"type": "gradient"},
             "texts": [{"text": "99 zł|59 zł", "style": "price", "animation": "pop"}, {"text": "Kup", "style": "cta", "position": "lower"}]},
        ],
        "transition": "slideleft",
        "music": {"asset_id": assets["music"], "volume": 0.8},
        "voiceover": {"asset_id": assets["voice"]},
        "subtitles": [{"text": "Napis pierwszy", "start": 0.2, "end": 1.5}, {"text": "Drugi", "start": 2.0, "end": 3.0}],
    }
    with db.session_scope() as s:
        cid = content.create(s, "sales_video", "Test", spec).id
    item = content.render(cid)
    assert item.status == "ready"
    video = abs_media(item.outputs[0])
    info = ffmpeg.probe(video)
    assert (info.width, info.height) == (1080, 1920)
    assert info.has_audio and info.has_video
    assert info.duration == pytest.approx(5.3, abs=0.15)  # 6 s - 2 * 0.35 s przejścia
    cover = Image.open(abs_media(item.cover))
    assert cover.size == (1080, 1920)
    sheet = content.preview_sheet(item)
    assert sheet and sheet.exists()


def test_rerender_replaces_files(assets):
    spec = templates.photo_reel([assets["portrait"]], hook="Hej", cta="")
    with db.session_scope() as s:
        cid = content.create(s, "reel", "R", spec).id
    first = content.render(cid)
    old = abs_media(first.outputs[0])
    import time

    time.sleep(1.1)  # inny znacznik czasu w nazwie pliku
    second = content.render(cid)
    assert not old.exists()
    assert abs_media(second.outputs[0]).exists()


def test_render_failure_is_recorded(assets):
    spec = templates.photo_reel([assets["photo"]], hook="x")
    with db.session_scope() as s:
        cid = content.create(s, "reel", "R", spec).id
        a = s.get(db.Asset, assets["photo"])
        abs_media(a.path).unlink()
    with pytest.raises(Exception):
        content.render(cid)
    with db.session_scope() as s:
        c = s.get(db.ContentItem, cid)
        assert c.status == "failed" and "zniknął" in c.error


def test_carousel_render(assets):
    spec = templates.tips_carousel("5 błędów w rolkach", ["Brak haczyka: zacznij mocno", "Za długie ujęcia", "Brak CTA: powiedz co dalej"], cover_image_id=assets["photo"])
    spec["slides"].insert(3, {"layout": "offer", "headline": "Pakiet", "price": "199 zł|149 zł", "cta": "Kup", "image_asset_id": assets["clip"], "badge": "-25%"})
    spec["slides"].insert(3, {"layout": "list", "headline": "Lista", "items": ["a", "b", "c"]})
    spec["slides"].insert(3, {"layout": "quote", "headline": "Cytat", "author": "Ktoś"})
    with db.session_scope() as s:
        cid = content.create(s, "carousel", "K", spec).id
    item = content.render(cid)
    assert len(item.outputs) == len(spec["slides"])
    for rel in item.outputs:
        im = Image.open(abs_media(rel))
        assert im.size == (1080, 1350) and im.format == "JPEG"


def test_story_graphic_forced_vertical(assets):
    spec = {"format": "4:5", "slides": [{"layout": "cta", "headline": "Wpadnij dziś!", "cta": "Sprawdź"}]}
    with db.session_scope() as s:
        cid = content.create(s, "story", "S", spec).id
    item = content.render(cid)
    assert Image.open(abs_media(item.outputs[0])).size == (1080, 1920)


def test_content_validation_messages(assets):
    with db.session_scope() as s:
        with pytest.raises(content.ContentError, match="karuzeli"):
            content.create(s, "post", "P", {"slides": [{"layout": "text", "headline": "a"}, {"layout": "text", "headline": "b"}]})
        with pytest.raises(content.ContentError, match="Nie znaleziono zasobu"):
            content.create(s, "reel", "R", {"scenes": [{"duration": 3, "background": {"type": "asset", "asset_id": "nope"}}]})
        with pytest.raises(content.ContentError, match="9:16"):
            content.create(s, "story", "R", {"format": "1:1", "scenes": [{"duration": 3}]})


def test_graphic_spec_requires_image_for_offer():
    with pytest.raises(ValueError):
        GraphicSpec.model_validate({"slides": [{"layout": "offer", "headline": "x"}]})


def test_sales_template_structure():
    sb = Storyboard.model_validate(templates.sales_video("Krem", "Sucha skóra?", ["Nawilża 24h", "Naturalny skład"], price="129 zł", old_price="199 zł"))
    assert sb.scenes[0].texts[0].style == "hook"
    last = sb.scenes[-1]
    assert any(t.style == "price" and t.text == "199 zł|129 zł" for t in last.texts)
    assert any(t.style == "cta" for t in last.texts)
    assert 10 < sb.total_duration < 45
