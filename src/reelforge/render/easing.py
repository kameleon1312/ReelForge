"""Krzywe ruchu. Żaden ruch w filmie nie jest liniowy - to one odróżniają montaż od pokazu slajdów."""

from __future__ import annotations

import math


def clamp(x: float, a: float = 0.0, b: float = 1.0) -> float:
    return a if x < a else b if x > b else x


def smooth(t: float) -> float:
    t = clamp(t)
    return t * t * (3 - 2 * t)


def smoother(t: float) -> float:
    t = clamp(t)
    return t * t * t * (t * (6 * t - 15) + 10)


def out_cubic(t: float) -> float:
    return 1 - (1 - clamp(t)) ** 3


def in_cubic(t: float) -> float:
    return clamp(t) ** 3


def out_expo(t: float) -> float:
    t = clamp(t)
    return 1.0 if t >= 1 else (1 - 2 ** (-10 * t)) / (1 - 2 ** -10)


def in_expo(t: float) -> float:
    return 1 - out_expo(1 - t)


def in_out_expo(t: float) -> float:
    """Klasyczna krzywa montażowa: powolny start, błyskawiczny środek, miękkie lądowanie."""
    t = clamp(t)
    return in_expo(t * 2) / 2 if t < 0.5 else 0.5 + out_expo(t * 2 - 1) / 2


def in_out_cubic(t: float) -> float:
    t = clamp(t)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def out_back(t: float, s: float = 1.9) -> float:
    t = clamp(t) - 1
    return 1 + (s + 1) * t ** 3 + s * t ** 2


def spring(t: float, damping: float = 6.5, freq: float = 11.0) -> float:
    """Sprężyna: przestrzelenie i wygaszenie wokół wartości docelowej."""
    t = clamp(t)
    if t >= 1:
        return 1.0
    return 1 - math.exp(-damping * t) * math.cos(freq * t) * (1 - t ** 4)


def out_bounce(t: float) -> float:
    t = clamp(t)
    n, d = 7.5625, 2.75
    if t < 1 / d:
        return n * t * t
    if t < 2 / d:
        t -= 1.5 / d
        return n * t * t + 0.75
    if t < 2.5 / d:
        t -= 2.25 / d
        return n * t * t + 0.9375
    t -= 2.625 / d
    return n * t * t + 0.984375
