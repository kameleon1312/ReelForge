"""Dzielenie mowy na napisy i czasy słów (rysowanie napisów: `typo.SubtitleTrack`)."""

from __future__ import annotations

from .storyboard import SubtitleCue, Word


def cue_words(cue: SubtitleCue) -> list[Word]:
    """Czasy słów: z transkrypcji, a gdy ich brak - rozłożone proporcjonalnie do długości."""
    if cue.words:
        return [w for w in cue.words if w.text.strip()]
    tokens = cue.text.split()
    if not tokens:
        return []
    span = cue.end - cue.start
    weights = [max(2, len(t)) for t in tokens]
    total = sum(weights)
    out, t = [], cue.start
    for tok, wgt in zip(tokens, weights):
        d = span * wgt / total
        out.append(Word(text=tok, start=t, end=t + d))
        t += d
    return out


def group_words(words: list[Word], max_words: int = 4, max_chars: int = 26, max_gap: float = 0.6) -> list[SubtitleCue]:
    """Grupuje słowa z transkrypcji w krótkie napisy (czytelne na rolce)."""
    cues: list[SubtitleCue] = []
    cur: list[Word] = []

    def flush() -> None:
        if cur:
            text = " ".join(w.text.strip() for w in cur).strip()
            if text:
                end = max(cur[-1].end, cur[0].start + 0.3)
                cues.append(SubtitleCue(text=text[:120], start=round(cur[0].start, 3), end=round(end, 3), words=list(cur)))
            cur.clear()

    for w in words:
        if not w.text.strip():
            continue
        if cur:
            chars = sum(len(x.text) + 1 for x in cur) + len(w.text)
            gap = w.start - cur[-1].end
            if len(cur) >= max_words or chars > max_chars or gap > max_gap:
                flush()
        cur.append(w)
        if w.text.rstrip()[-1:] in ".!?…":
            flush()
    flush()
    # bez nakładania i "dziur" krótszych niż 0,15 s (płynne przejścia)
    for a, b in zip(cues, cues[1:]):
        if b.start - a.end < 0.15:
            a.end = max(a.start + 0.1, b.start)
    return cues
