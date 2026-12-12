"""Analiza rytmu muzyki (tempo i beaty) oraz dopasowanie cięć scen do beatu."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import ffmpeg
from .storyboard import Storyboard

RATE = 11025
HOP = 256
WIN = 1024


@dataclass
class BeatInfo:
    bpm: float
    beats: list[float]  # sekundy od początku analizowanego fragmentu
    strength: float  # 0-1: jak wyraźny jest rytm


def onset_envelope(samples: np.ndarray) -> np.ndarray:
    """Spektralny strumień (spectral flux) - skoki energii w paśmie, typowe dla uderzeń."""
    if samples.size < WIN * 2:
        return np.zeros(1)
    n = 1 + (samples.size - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    frames = samples[idx] * np.hanning(WIN)[None, :]
    mag = np.log1p(np.abs(np.fft.rfft(frames, axis=1)) * 10)
    flux = np.maximum(0.0, np.diff(mag, axis=0)).sum(axis=1)
    flux = np.concatenate([[0.0], flux])
    # usuwamy wolne zmiany głośności (lokalna średnia)
    k = max(1, int(0.5 * RATE / HOP))
    flux = flux - np.convolve(flux, np.ones(k) / k, mode="same")
    flux = np.maximum(flux, 0)
    peak = flux.max()
    return flux / peak if peak > 0 else flux


def estimate_tempo(env: np.ndarray, lo: float = 70, hi: float = 180) -> tuple[float, float]:
    fps = RATE / HOP
    if env.size < fps * 4:
        return 120.0, 0.0
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[e.size - 1:]
    if ac[0] <= 0:
        return 120.0, 0.0
    ac = ac / ac[0]
    lags = np.arange(ac.size)
    bpm = 60 * fps / np.maximum(lags, 1)
    mask = (bpm >= lo) & (bpm <= hi)
    # preferencja tempa ~115 BPM (typowe dla muzyki do rolek) przeciw błędom 2x
    weight = np.exp(-0.5 * (np.log2(np.maximum(bpm, 1) / 115) / 0.9) ** 2)
    score = np.where(mask, ac * weight, -np.inf)
    lag = int(np.argmax(score))
    lagf = float(lag)
    if 1 <= lag < ac.size - 1:  # interpolacja paraboliczna - tempo dokładniejsze niż 1 ramka
        a, b, c = ac[lag - 1], ac[lag], ac[lag + 1]
        den = a - 2 * b + c
        if den < 0:
            lagf = lag + 0.5 * (a - c) / den
    return float(60 * fps / lagf), float(max(0.0, min(1.0, ac[lag] * 2)))


# opóźnienie ramki analizy względem faktycznego uderzenia (okno "widzi" atak z wyprzedzeniem)
ONSET_OFFSET = (WIN - HOP) / RATE


def track_beats(env: np.ndarray, bpm: float) -> list[float]:
    """Siatka beatów: faza z całego utworu, potem każdy beat dociągany do lokalnego szczytu (śledzi wahania tempa)."""
    fps = RATE / HOP
    period = 60 * fps / bpm
    if env.size < period * 2:
        return []
    best_phase, best = 0.0, -1.0
    for ph in np.arange(0, period, 0.25):
        pos = np.round(np.arange(ph, env.size - 1, period)).astype(int)
        sc = env[pos].sum()
        if sc > best:
            best, best_phase = sc, float(ph)
    floor = float(np.percentile(env, 75)) if env.size else 0.0
    beats: list[float] = []
    p = best_phase
    win = max(1, int(round(period * 0.12)))
    while p < env.size - 1:
        i = int(round(p))
        lo, hi = max(0, i - win), min(env.size, i + win + 1)
        j = lo + int(np.argmax(env[lo:hi]))
        pos = float(j) if env[j] > floor else p  # brak wyraźnego uderzenia - zostaje rytm
        beats.append(round(pos / fps + ONSET_OFFSET, 3))
        p = pos + period
    step = period / fps
    while beats and beats[0] - step >= 0.0:  # beaty przed pierwszym wykrytym (początek utworu)
        beats.insert(0, round(beats[0] - step, 3))
    return beats


def analyze(path: Path | str, start: float = 0.0, duration: float | None = 120.0) -> BeatInfo:
    raw = ffmpeg.read_pcm(path, rate=RATE, start=start, duration=duration)
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    env = onset_envelope(samples)
    bpm, strength = estimate_tempo(env)
    return BeatInfo(bpm=round(bpm, 1), beats=track_beats(env, bpm), strength=round(strength, 2))


def snap_to_beats(sb: Storyboard, beats: list[float]) -> Storyboard:
    """Przesuwa cięcia między scenami na najbliższe beaty (czas trwania scen lekko się zmienia).

    Cięcie = środek przejścia (dla cięcia twardego - moment zmiany obrazu). Każde przejście
    może mieć inną długość; pilnujemy minimalnej długości sceny i kolejności.
    """
    n = len(sb.scenes)
    if n < 2 or len(beats) < 2:
        return sb
    tds = [0.0] + [sb.cut_duration(i) for i in range(1, n)] + [0.0]  # tds[i] = przejście do sceny i
    min_d = [max(0.8, tds[i] + tds[i + 1] + 0.25) for i in range(n)]
    cuts = sb.cut_times()
    starts0 = sb.scene_starts()
    beats_arr = np.array(beats)
    new_cuts: list[float] = []
    prev_start = 0.0
    for k, c in enumerate(cuts):
        i = k + 1  # scena zaczynająca się po tym cięciu
        # scena i-1 musi trwać co najmniej min_d: start_i + td_i >= start_{i-1} + min_d
        earliest = prev_start + min_d[i - 1] - tds[i] + tds[i] / 2
        cand = beats_arr[beats_arr >= earliest]
        cut = max(c, earliest) if cand.size == 0 else float(cand[np.argmin(np.abs(cand - c))])
        new_cuts.append(cut)
        prev_start = cut - tds[i] / 2
    starts = [0.0] + [new_cuts[k] - tds[k + 1] / 2 for k in range(n - 1)]
    data = sb.model_dump()
    new_d: list[float] = []
    for i in range(n):
        if i < n - 1:
            d = starts[i + 1] + tds[i + 1] - starts[i]
        else:
            d = sb.scenes[-1].duration
        new_d.append(round(max(min_d[i], min(30.0, d)), 3))
    for sc, d in zip(data["scenes"], new_d):
        sc["duration"] = d
        for tx in sc.get("texts", []):
            if tx["start"] >= d - 0.3:
                tx["start"] = round(max(0.0, d - 0.8), 3)
            if tx.get("end") is not None and tx["end"] > d:
                tx["end"] = None
            if tx.get("end") is not None and tx["end"] <= tx["start"]:
                tx["end"] = None
    shift_total = sum(new_d) - sum(tds[1:n])
    data["subtitles"] = [c for c in data.get("subtitles", []) if c["start"] < shift_total]
    # efekty dźwiękowe przesuwamy razem z cięciem, do którego należały
    if data.get("sfx"):
        old_marks = list(starts0) + list(cuts)
        new_marks = list(starts) + list(new_cuts)
        for cue in data["sfx"]:
            j = int(np.argmin([abs(cue["at"] - m) for m in old_marks]))
            if abs(cue["at"] - old_marks[j]) < 0.6:
                cue["at"] = round(max(0.0, cue["at"] + new_marks[j] - old_marks[j]), 3)
    return Storyboard.model_validate(data)
