"""Cutline's own score, for a film with no steady music in it (and no track from the user).

A cut with no music under it falls flat, however good the pictures. Rather than leave it silent, Cutline
writes a modern trailer pulse for the cut itself, the kind heard under countless trailers, built from
nothing (so there is nothing to license):

  drone      a low chord of detuned saws that opens up (its filter rises) from the first shot to the stop
  ostinato   staccato low notes on every eighth, sixteenths in the fast part, brighter as it goes
  ticks      a clock-like tick on the eighths, sixteenths in the fast part
  drums      low taiko-like hits: one a bar at first, then two, then every beat in the fast part, and a
             roll in the last bar before the music stops dead
  tail       a dark minor chord under the title, dying away

Everything follows the cut's own grid (the steady pulse the cut was laid on) and its acts, so the drums
land with the pictures, and it stops dead where the cut goes to black. It comes back as stereo float32
at 48 kHz, peaking at about 0 dBFS, the length of the whole cut; the mixer sets its level.
"""
from __future__ import annotations

import numpy as np

from . import sfx

SR = sfx.SR
ROOT = 73.42                     # D: low and dark, and the key the sound design is tuned to
MINOR_THIRD, FIFTH = 2 ** (3 / 12), 2 ** (7 / 12)
PATTERN = (0, 0, 12, 0, 0, 7, 0, 12)       # the ostinato's notes over one bar of eighths (semitones)
LEVELS = {"drone": 0.045, "ostinato": 0.10, "ticks": 0.022, "drums": 0.11}   # loudness of each layer (RMS)


def _times(plan: dict) -> dict | None:
    """When each act starts, in seconds of the cut."""
    fps = float(plan["fps"])
    body = [e for e in plan["events"] if e.get("beat") is not None]
    if not body or not plan.get("body_beats"):
        return None
    t0 = body[0]["rec"] / fps
    period = 60.0 / float(plan.get("bpm") or 120.0)
    stop = t0 + int(plan["body_beats"]) * period
    fast = next((e for e in body if e.get("role") in ("rush", "shout")), None)
    spoken = next((e for e in body if e.get("role") == "bite"), None)
    title = next((e for e in plan["events"] if e["type"] == "card" and e.get("kind") == "title"), None)
    return {"t0": t0, "period": period, "stop": stop,
            "fast": fast["rec"] / fps if fast else t0 + 0.65 * (stop - t0),
            "mid": spoken["rec"] / fps if spoken else t0 + 0.35 * (stop - t0),
            "title": title["rec"] / fps if title else None, "end": plan["total"] / fps}


def _place(out: np.ndarray, x: np.ndarray, at: float, gain: float = 1.0) -> None:
    i = int(round(at * SR))
    if i >= len(out) or i + len(x) <= 0:
        return
    if i < 0:
        x, i = x[-i:], 0
    n = min(len(x), len(out) - i)
    out[i:i + n] += gain * x[:n]


_NOTES: dict = {}


def _note(freq: float, seconds: float, bright: float) -> np.ndarray:
    """One staccato low note: two detuned saws, a quick pluck, darker when `bright` is low."""
    key = (round(freq, 2), seconds, round(bright, 1))
    if key not in _NOTES:
        if len(_NOTES) > 256:
            _NOTES.clear()
        _NOTES[key] = _make_note(freq, seconds, round(bright, 1))
    return _NOTES[key]


def _make_note(freq: float, seconds: float, bright: float) -> np.ndarray:
    t = sfx._t(seconds)
    x = sfx._saw(2 * np.pi * freq * t) + sfx._saw(2 * np.pi * freq * 1.004 * t + 1.3)
    x *= np.exp(-t / 0.075) * np.minimum(1.0, t / 0.004)
    return sfx._stft_filter(x, sfx._lowpass(500.0 + 1300.0 * bright, 0.6), 1024)


def _tick(seed: int) -> np.ndarray:
    if ("tick", seed) in _NOTES:
        return _NOTES[("tick", seed)]
    n = sfx._rng(seed).standard_normal(int(0.05 * SR))
    n *= np.exp(-sfx._t(0.05) / 0.009)
    _NOTES[("tick", seed)] = sfx._stft_filter(n, sfx._highpass(6500.0), 512)
    return _NOTES[("tick", seed)]


def _drum(seed: int, weight: float = 1.0) -> np.ndarray:
    """A low taiko-like hit: a skin that drops in pitch, a thud of filtered noise."""
    secs = 0.9
    t = sfx._t(secs)
    skin = np.sin(sfx._sweep(118.0, 52.0, secs, 0.12)) * np.exp(-t / (0.22 * weight))
    thud = sfx._stft_filter(sfx._rng(seed).standard_normal(len(t)) * np.exp(-t / 0.05), sfx._lowpass(420.0), 1024)
    return skin + 0.5 * thud


def _drone(seconds: float, t_open: float) -> np.ndarray:
    """The low chord under the body, its filter opening from dark to bright over `t_open` seconds."""
    t = sfx._t(seconds)
    x = np.zeros(len(t))
    for ratio, level in ((0.5, 0.8), (1.0, 1.0), (FIFTH, 0.55), (2.0, 0.35)):
        for k, detune in enumerate((-0.0018, 0.0, 0.0021)):
            x += level * sfx._saw(2 * np.pi * ROOT * ratio * (1 + detune) * t + k * 2.1)
    x *= np.minimum(1.0, t / 1.5)
    return sfx._stft_filter(x, sfx._lowpass(lambda tt: 220.0 + 1500.0 * np.clip(tt / max(t_open, 1.0), 0, 1) ** 1.6,
                                            0.3), 4096)


def _tail(seconds: float) -> np.ndarray:
    t = sfx._t(seconds)
    x = np.zeros(len(t))
    for ratio, level in ((0.5, 0.9), (1.0, 1.0), (MINOR_THIRD, 0.5), (FIFTH, 0.6), (2.0, 0.3)):
        for k, detune in enumerate((-0.002, 0.0015)):
            x += level * sfx._saw(2 * np.pi * ROOT * ratio * (1 + detune) * t + k)
    x *= np.minimum(1.0, t / 0.01) * np.exp(-t / max(1.0, seconds / 2.2))
    return sfx._stft_filter(x, sfx._lowpass(lambda tt: 1400.0 * np.exp(-tt / 2.5) + 260.0, 0.2), 4096)


def render(plan: dict, total: int) -> np.ndarray | None:
    """The score for this cut, `total` samples long (n x 2 float32), or None when the cut has no body."""
    tm = _times(plan)
    if tm is None:
        return None
    t0, p, stop, fast, mid = tm["t0"], tm["period"], tm["stop"], tm["fast"], tm["mid"]
    drone, ost, ticks, drums = (np.zeros(total) for _ in range(4))
    # the drone, which stops dead with the cut
    dr = _drone(stop - t0 + 1.0, stop - t0)[: int((stop - t0) * SR)]
    k = min(len(dr), int(0.012 * SR))
    if k:
        dr[-k:] *= np.linspace(1, 0, k)              # cut to length first, then faded: no click at the stop
    _place(drone, dr, t0)
    # the ostinato and the ticks, on the grid
    eighths = int(round((stop - t0) / (p / 2)))
    for i in range(eighths):
        at = t0 + i * p / 2
        prog = (at - t0) / max(1e-3, stop - t0)
        in_fast = at >= fast - 1e-6
        semis = PATTERN[i % len(PATTERN)]
        level = (0.45 + 0.55 * prog) * (1.2 if i % 2 == 0 else 0.8)
        _place(ost, _note(ROOT * 2 ** (semis / 12), 0.3, prog), at, level)
        if in_fast:                                  # sixteenths in the fast part
            _place(ost, _note(ROOT * 2 ** (semis / 12), 0.2, prog), at + p / 4, level * 0.7)
        if at >= t0 + 2 * p:
            _place(ticks, _tick(i % 5), at, (0.6 + 0.4 * prog) * (1.0 if i % 2 == 0 else 0.6))
            if in_fast:
                _place(ticks, _tick((i + 2) % 5), at + p / 4, 0.5)
    # the drums: one a bar from the spoken middle, two a bar nearer the fast part, every beat in it, a roll
    beats = int(round((stop - t0) / p))
    for b in range(beats):
        at = t0 + b * p
        if at < mid - 1e-6:
            hit = b % 8 == 0
        elif at < fast - 1e-6:
            hit = b % 4 == 0 or (at > (mid + fast) / 2 and b % 4 == 2)
        else:
            hit = True
        if hit:
            _place(drums, _drum(b % 3, 1.2 if b % 4 == 0 else 0.8), at, 1.0 if b % 4 == 0 else 0.7)
    roll_from = stop - 4 * p
    if roll_from > fast:
        k = 0
        while roll_from + k * p / 4 < stop - 1e-6:
            at = roll_from + k * p / 4
            _place(drums, _drum(k % 3, 0.5), at, 0.35 + 0.45 * k / 16)
            k += 1
    # each layer set to its own level (by its loudness over the body), so the pulse and the drums carry it
    # and the drone sits under them
    a0, a1 = int(t0 * SR), max(int(t0 * SR) + 1, int(stop * SR))
    for x, level in ((drone, LEVELS["drone"]), (ost, LEVELS["ostinato"]), (ticks, LEVELS["ticks"]),
                     (drums, LEVELS["drums"])):
        rms = float(np.sqrt(np.mean(x[a0:a1] ** 2)))
        if rms > 0:
            x *= level / rms
    body = drone + ost
    perc = ticks + drums
    end = int(stop * SR)                             # nothing rings past the stop: it goes dead with the picture
    ramp = np.linspace(1.0, 0.0, max(1, min(end, int(0.008 * SR))))   # in 8 ms, not in one sample (a click)

    def dead(x: np.ndarray) -> None:
        x[..., end - len(ramp):end] *= ramp
        x[..., end:] = 0.0

    dead(body)
    dead(perc)
    wet = sfx._verb(body, 2.4, 0.35, 21)[:, :total] + sfx._verb(perc, 1.6, 0.25, 22)[:, :total]
    dead(wet)
    if tm["title"] is not None and tm["end"] > tm["title"]:
        tail = sfx._verb(_tail(tm["end"] - tm["title"]), 3.2, 0.5, 23)
        out = np.zeros((2, total))
        out[:, :wet.shape[1]] = wet
        i = int(tm["title"] * SR)
        n = min(tail.shape[1], total - i)
        if n > 0:
            out[:, i:i + n] += 0.55 * tail[:, :n] * float(np.max(np.abs(wet)) or 1.0) / (float(np.max(np.abs(tail))) or 1.0)
        wet = out
    peak = float(np.max(np.abs(wet))) or 1.0
    return (wet / peak).T.astype(np.float32)
