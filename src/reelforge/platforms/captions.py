"""Limity opisów na platformach i składanie finalnego podpisu."""

from __future__ import annotations

import re
from dataclasses import dataclass

HASHTAG = re.compile(r"(?<![\w#])#([\wÀ-ɏ]+)", re.UNICODE)
MENTION = re.compile(r"(?<![\w@])@([\w.]+)")


@dataclass(frozen=True)
class Limits:
    max_chars: int
    max_hashtags: int | None = None
    max_mentions: int | None = None


LIMITS: dict[str, Limits] = {
    "instagram": Limits(2200, 30, 20),
    "facebook": Limits(63206),
    "tiktok": Limits(2200),
}
TIKTOK_PHOTO_TITLE = 90


def normalize_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for t in tags:
        t = "#" + re.sub(r"[^\wÀ-ɏ]", "", t.strip().lstrip("#"))
        if len(t) > 1 and t.lower() not in seen:
            seen.add(t.lower())
            out.append(t)
    return out


def compose(text: str, hashtags: list[str], platform: str) -> str:
    """Tekst + hashtagi (bez duplikatów już obecnych w tekście), przycięte do limitów."""
    text = (text or "").strip()
    present = {m.lower() for m in HASHTAG.findall(text)}
    tags = [t for t in normalize_tags(hashtags) if t[1:].lower() not in present]
    lim = LIMITS[platform]
    if lim.max_hashtags is not None:
        room = max(0, lim.max_hashtags - len(present))
        tags = tags[:room]
    if platform == "tiktok":
        tags = tags[:8]  # na TikToku lepiej działa kilka trafnych tagów
    caption = text + ("\n\n" + " ".join(tags) if tags else "")
    if len(caption) > lim.max_chars:
        caption = caption[: lim.max_chars - 1].rstrip() + "…"
    return caption


def validate(caption: str, platform: str) -> list[str]:
    """Zwraca listę problemów (pusta = OK)."""
    lim = LIMITS[platform]
    issues = []
    if len(caption) > lim.max_chars:
        issues.append(f"{platform}: opis ma {len(caption)} znaków (limit {lim.max_chars})")
    if lim.max_hashtags is not None:
        n = len(HASHTAG.findall(caption))
        if n > lim.max_hashtags:
            issues.append(f"{platform}: {n} hashtagów (limit {lim.max_hashtags})")
    if lim.max_mentions is not None:
        n = len(MENTION.findall(caption))
        if n > lim.max_mentions:
            issues.append(f"{platform}: {n} oznaczeń @ (limit {lim.max_mentions})")
    return issues


def first_line(caption: str, limit: int) -> str:
    line = (caption or "").strip().split("\n", 1)[0]
    line = HASHTAG.sub("", line).strip()
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"
