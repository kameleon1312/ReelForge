"""Generowanie oryginalnej muzyki do biblioteki (utwory bez licencji, własność użytkownika)."""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Asset
from ..render import music as composer
from .assets import ingest


def generate(
    s: Session, style: str, duration: float, seed: int | None = None, bpm: float | None = None,
    energy: float = 0.6, plan: composer.MusicPlan | None = None, title: str = "",
) -> tuple[Asset, composer.MusicPlan, composer.Composition]:
    """Komponuje utwór i dodaje go do biblioteki jako zasób audio."""
    if style not in composer.STYLES:
        raise ValueError(f"Nieznany styl muzyki: {style}. Dostępne: {', '.join(composer.STYLES)}")
    if plan is None:
        duration = max(4.0, min(180.0, float(duration)))
        plan = composer.simple_plan(style, duration, seed=seed if seed is not None else int(uuid.uuid4().int % 10_000), bpm=bpm, energy=energy)
    work = get_settings().work_dir / f"music_{uuid.uuid4().hex[:8]}"
    work.mkdir(parents=True, exist_ok=True)
    st = composer.STYLES[plan.style]
    name = f"{title or 'ReelForge'} - {st.label} {plan.bpm:.0f} BPM.m4a".replace("/", "-")
    path, comp = composer.write(plan, work / "track.m4a")
    try:
        asset = ingest(s, path, name, description=composer.describe(plan, comp), tags=["muzyka-reelforge", plan.style])
    finally:
        path.unlink(missing_ok=True)
        try:
            work.rmdir()
        except OSError:
            pass
    return asset, plan, comp
