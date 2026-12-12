"""Analiza materiałów z biblioteki (z pamięcią podręczną na dysku)."""

from __future__ import annotations

from typing import Callable

from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import Asset
from ..render import analysis
from ..render.analysis import ClipAnalysis
from ..storage import abs_media


def _cache_file(asset_id: str):  # type: ignore[no-untyped-def]
    return get_settings().data_dir / "analysis" / f"{asset_id}.json"


def get(s: Session, asset: Asset) -> ClipAnalysis:
    """Analiza zasobu - liczona raz, potem z pamięci podręcznej."""
    cf = _cache_file(asset.id)
    cached = analysis.load_cached(cf)
    if cached is not None:
        return cached
    a = analysis.analyze(abs_media(asset.path), asset.kind)
    analysis.save_cached(cf, a)
    return a


def analyze_many(s: Session, asset_ids: list[str], progress: Callable[[str], None] | None = None) -> dict[str, ClipAnalysis]:
    say = progress or (lambda _m: None)
    out: dict[str, ClipAnalysis] = {}
    ids = [i for i in dict.fromkeys(asset_ids)]
    for n, aid in enumerate(ids, 1):
        a = s.get(Asset, aid)
        if a is None or a.kind not in ("image", "video"):
            continue
        say(f"Analizuję ujęcie {n}/{len(ids)}: {a.filename}")
        out[aid] = get(s, a)
    return out


def forget(asset_id: str) -> None:
    _cache_file(asset_id).unlink(missing_ok=True)
