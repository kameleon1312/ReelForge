"""Gotowe szablony - szybkie tworzenie bez AI (formularze 'Szybki start')."""

from __future__ import annotations

from typing import Any

MOTIONS = ["zoom_in", "pan_right", "zoom_out", "pan_left", "pan_up"]


def _clip(text: str, n: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def sales_video(
    product: str,
    hook: str,
    benefits: list[str],
    price: str = "",
    old_price: str = "",
    cta: str = "Link w bio",
    image_ids: list[str] | None = None,
    music_id: str | None = None,
    proof: str = "",
) -> dict[str, Any]:
    """Film sprzedażowy wg struktury: haczyk -> produkt -> korzyści -> dowód -> oferta -> CTA."""
    imgs = [i for i in (image_ids or []) if i]
    benefits = [b for b in benefits if b.strip()][:4]

    def bg(i: int) -> dict[str, Any]:
        if imgs:
            return {"type": "asset", "asset_id": imgs[i % len(imgs)], "motion": MOTIONS[i % len(MOTIONS)]}
        return {"type": "gradient", "motion": "zoom_in"}

    scenes: list[dict[str, Any]] = [
        {
            "duration": 2.6,
            "background": bg(0),
            "dim": 0.35,
            "texts": [{"text": _clip(hook, 90), "style": "hook", "position": "upper", "animation": "pop"}],
        },
        {
            "duration": 2.8,
            "background": bg(1),
            "dim": 0.3,
            "texts": [
                {"text": "Poznaj", "style": "badge", "position": "upper", "animation": "fade"},
                {"text": _clip(product, 70), "style": "title", "position": "center", "animation": "slide_up", "start": 0.2},
            ],
        },
    ]
    for k, b in enumerate(benefits):
        scenes.append(
            {
                "duration": 2.4,
                "background": bg(2 + k),
                "dim": 0.35,
                "texts": [{"text": _clip(b, 110), "style": "body", "position": "center", "animation": "slide_up", "start": 0.15}],
            }
        )
    if proof.strip():
        scenes.append(
            {
                "duration": 2.6,
                "background": bg(len(scenes)),
                "dim": 0.45,
                "texts": [{"text": _clip(proof, 140), "style": "body", "position": "center", "animation": "fade"}],
            }
        )
    final_texts: list[dict[str, Any]] = [
        {"text": _clip(product, 60), "style": "title", "position": "upper", "animation": "fade"}
    ]
    if price.strip():
        p = f"{old_price.strip()}|{price.strip()}" if old_price.strip() else price.strip()
        final_texts.append({"text": p, "style": "price", "position": "center", "animation": "pop", "start": 0.3})
    final_texts.append({"text": _clip(cta, 40), "style": "cta", "position": "lower", "animation": "pop", "start": 0.7})
    scenes.append({"duration": 3.6, "background": {"type": "gradient", "motion": "zoom_in"}, "dim": 0.0, "texts": final_texts})

    sb: dict[str, Any] = {"format": "9:16", "scenes": scenes, "transition": "slideleft", "transition_duration": 0.3}
    if music_id:
        sb["music"] = {"asset_id": music_id, "volume": 1.0}
    return sb


def photo_reel(
    image_ids: list[str],
    hook: str,
    lines: list[str] | None = None,
    cta: str = "",
    music_id: str | None = None,
    seconds_per_photo: float = 2.2,
) -> dict[str, Any]:
    """Dynamiczna rolka ze zdjęć/klipów z tekstami."""
    if not image_ids:
        raise ValueError("Dodaj co najmniej jedno zdjęcie lub klip")
    lines = [ln for ln in (lines or []) if ln.strip()]
    scenes: list[dict[str, Any]] = []
    for i, aid in enumerate(image_ids[:20]):
        texts: list[dict[str, Any]] = []
        if i == 0 and hook.strip():
            texts.append({"text": _clip(hook, 90), "style": "hook", "position": "upper", "animation": "pop"})
        elif i - 1 < len(lines) and i >= 1:
            texts.append({"text": _clip(lines[i - 1], 110), "style": "body", "position": "lower", "animation": "slide_up", "start": 0.15})
        scenes.append(
            {
                "duration": max(1.6, min(6.0, seconds_per_photo + (0.6 if i == 0 else 0))),
                "background": {"type": "asset", "asset_id": aid, "motion": MOTIONS[i % len(MOTIONS)]},
                "dim": 0.3 if texts else 0.1,
                "texts": texts,
            }
        )
    if cta.strip():
        scenes.append(
            {
                "duration": 2.8,
                "background": {"type": "gradient"},
                "dim": 0.0,
                "texts": [{"text": _clip(cta, 60), "style": "cta", "position": "center", "animation": "pop"}],
            }
        )
    # minimalna długość wideo na platformach to 3 s - wydłużamy krótkie rolki
    total = sum(sc["duration"] for sc in scenes) - 0.3 * (len(scenes) - 1)
    if total < 4.0:
        k = 4.0 / max(total, 0.1)
        for sc in scenes:
            sc["duration"] = round(min(30.0, sc["duration"] * k), 2)
    sb: dict[str, Any] = {"format": "9:16", "scenes": scenes, "transition": "fade", "transition_duration": 0.3}
    if music_id:
        sb["music"] = {"asset_id": music_id, "volume": 1.0}
    return sb


def tips_carousel(title: str, tips: list[str], cta: str = "Zapisz na później", cover_image_id: str | None = None, theme: str = "dark") -> dict[str, Any]:
    tips = [t for t in tips if t.strip()][:8]
    if not tips:
        raise ValueError("Dodaj co najmniej jedną wskazówkę")
    slides: list[dict[str, Any]] = []
    cover: dict[str, Any] = {"layout": "cover", "headline": _clip(title, 120), "body": "Przesuń i zapisz na później"}
    if cover_image_id:
        cover["image_asset_id"] = cover_image_id
    slides.append(cover)
    for t in tips:
        head, _, body = t.partition(":")
        slides.append({"layout": "text", "headline": _clip(head, 120), "body": _clip(body, 500) if body else ""})
    slides.append({"layout": "cta", "headline": "Było pomocne?", "body": "Obserwuj, żeby nie przegapić kolejnych porad", "cta": _clip(cta, 40)})
    return {"format": "4:5", "theme": theme, "slides": slides[:10]}
