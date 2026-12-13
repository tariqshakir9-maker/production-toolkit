"""The music under the cut: the user's own track, or the film's own score found by ear (beats.py).

Either way the result is a beat grid in the music's own seconds and the beat the body of the trailer starts
on (a downbeat, so the music "slams in" on a bar), plus how many beats of real music follow it.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

from . import beats as _beats

SR = 16000


def _no_window() -> dict:
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def load(path: str | Path, sr: int = SR) -> np.ndarray:
    """Mono float32 sound of any file ffmpeg can read."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, **_no_window())
    if out.returncode != 0 or not out.stdout:
        raise RuntimeError(f"could not read the sound of {Path(path).name}")
    return np.frombuffer(out.stdout, dtype=np.float32)


def _level(y: np.ndarray, sr: int, t0: float, t1: float) -> float:
    a, b = max(0, int(t0 * sr)), min(len(y), int(t1 * sr))
    if b <= a:
        return -100.0
    return float(20 * np.log10(np.sqrt(np.mean(y[a:b].astype(np.float64) ** 2)) + 1e-9))


def _entry(y: np.ndarray, sr: int, t0: float, t1: float, rise_db: float = 6.0) -> float | None:
    """Where music comes in with a hit inside [t0, t1]: the biggest jump in loudness (20 ms blocks)."""
    t0 = max(0.0, t0)
    a, b = max(0, int(t0 * sr)), min(len(y), int(t1 * sr))
    blk = int(0.02 * sr)
    if b - a < blk * 40:
        return None
    seg = y[a:b - (b - a) % blk].astype(np.float64).reshape(-1, blk)
    db = 10 * np.log10(np.mean(seg ** 2, axis=1) + 1e-12)
    w = 15                                               # 0.3 s either side
    best, at = -1e9, None
    for i in range(w, len(db) - w):
        rise = float(np.mean(db[i:i + w]) - np.mean(db[i - w:i]))
        if rise > best:
            best, at = rise, i
    if at is None or best < rise_db:
        return None
    # the hit itself: the first block of the jump that is within 3 dB of the loud side
    loud = float(np.mean(db[at:at + w]))
    for i in range(max(0, at - 5), at + 5):
        if db[i] >= loud - 3.0:
            at = i
            break
    return t0 + at * blk / sr


def _grid(source: str, kind: str, tr: dict, start: float, end: float, duration: float) -> dict | None:
    start = max(0.0, start)
    bts = [b for b in tr.get("beats", []) if b >= max(0.0, start - 0.05)]
    downs = [d for d in tr.get("downbeats", []) if d >= max(0.0, start - 0.05)]
    if len(bts) < 8 or not downs:
        return None
    k0 = min(range(len(bts)), key=lambda i: abs(bts[i] - downs[0]))
    usable = sum(1 for b in bts[k0:] if b <= end) - 1
    return {"source": source, "kind": kind, "bpm": float(tr["bpm"]), "beats": bts, "downbeats": downs,
            "start_index": k0, "usable_beats": max(0, usable), "start": bts[k0], "end": end,
            "duration": duration, "per_bar": 4}


def from_track(path: str | Path) -> dict | None:
    """A track the user chose: skip a quiet intro, start on a strong downbeat."""
    y = load(path)
    dur = len(y) / SR
    tr = _beats.track(y, SR)
    if not tr.get("beats"):
        return None
    whole = _level(y, SR, 0, dur)
    start = 0.0
    for d in tr.get("downbeats", []):
        if d > dur * 0.6:
            break
        if _level(y, SR, d, d + 8.0) >= whole - 3.0:   # the music has properly started
            start = d
            break
    return _grid(str(path), "track", tr, start, dur, dur)


def from_film(film: str | Path, st: dict, y: np.ndarray | None = None, skip: int = 0) -> dict | None:
    """The film's own score: the best stretch of steady, beat-driven music, widened while it carries on."""
    y = load(film) if y is None else y
    dur = len(y) / SR
    found = _beats.steady_music(y, SR, min_seconds=16.0)
    if not found:
        return None
    words = st.get("words") or []

    def speech(t0: float, t1: float) -> bool:
        return any(w["start"] < t1 and w["end"] > t0 for w in words)

    def other_tempo(t0: float, t1: float, bpm: float) -> bool:
        """A clear pulse at a different tempo here (a new piece of music, not this one carrying on)."""
        seg = y[int(t0 * SR):int(t1 * SR)]
        if len(seg) < SR * 3:
            return False
        env, fr = _beats.onset_envelope(seg, SR)
        tb, conf = _beats.estimate_tempo(env, fr)
        if conf < 0.3:
            return False
        ratio = tb / bpm
        return all(abs(ratio - r) / r > 0.035 for r in (0.5, 1.0, 2.0, 2.0 / 3.0, 1.5))

    if skip and len(found) > 1:              # the user didn't like the music last time: try the next piece
        found = found[skip % len(found):] + found[:skip % len(found)]
    best = None
    for s in found[:4]:
        a, b = float(s["start"]), float(s["end"])
        bpm, period = float(s["bpm"]), 60.0 / float(s["bpm"])
        ref = _level(y, SR, a, b)
        # widen in 2 s steps while the music carries on (similar level, nobody talking, no other tempo):
        # often a cue builds for a while before its beat is steady enough to find, and the grid holds through it
        steps = 0
        while (steps < 15 and a - 2.0 > 0 and not speech(a - 2.0, a) and _level(y, SR, a - 2.0, a) > ref - 9.0
               and not other_tempo(a - 4.0, a, bpm)):
            a -= 2.0
            steps += 1
        steps = 0
        while (steps < 15 and b + 2.0 < dur and not speech(b, b + 2.0) and _level(y, SR, b, b + 2.0) > ref - 9.0
               and not other_tempo(b, b + 4.0, bpm)):
            b += 2.0
            steps += 1
        hit = _entry(y, SR, a - 4.0, a + 0.5)        # a cue often starts with a hit just before the steady part
        if hit is not None and hit < a and not speech(hit, a):
            a = max(0.0, hit - 0.02)
        core = [float(x) for x in s["beats"]]
        if len(core) < 8:
            continue
        before = []
        t = core[0] - period
        while t >= a - 1e-6:
            before.append(t)
            t -= period
        after = []
        t = core[-1] + period
        while t <= b + 1e-6:
            after.append(t)
            t += period
        grid_beats = before[::-1] + core + after
        downs = [float(d) for d in s["downbeats"]]
        phase = min(range(len(grid_beats)), key=lambda i: abs(grid_beats[i] - downs[0])) if downs else 0
        downs_grid = grid_beats[phase % 4::4]
        if hit is not None and downs_grid:              # start exactly on the hit when it falls on a downbeat
            near = min(range(len(grid_beats)), key=lambda i: abs(grid_beats[i] - hit))
            if abs(grid_beats[near] - hit) <= 0.15 and grid_beats[near] in downs_grid:
                grid_beats[near] = hit
                downs_grid = grid_beats[phase % 4::4]
        tr = {"bpm": bpm, "beats": grid_beats, "downbeats": downs_grid}
        g = _grid(str(film), "film", tr, a, b, dur)
        if g is None:
            continue
        # singing (or talking) all through the music fights the lines laid over it, so music with words
        # in it only wins when there is nothing else
        sung = sum(max(0.0, min(b, w["end"]) - max(a, w["start"])) for w in words) / max(1.0, b - a)
        g["sung"] = round(min(1.0, sung), 2)
        score = (g["usable_beats"] * float(s.get("steadiness", 0.5)) * (1.0 if s is found[0] else 0.8)
                 * max(0.15, 1.0 - 0.85 * g["sung"]))
        if best is None or score > best[0]:
            best = (score, g)
    return best[1] if best else None


def none(fps: float = 24.0, bpm: float = 120.0) -> dict:
    """No music: a plain grid at 120 beats a minute so the cut still keeps a steady pulse."""
    p = 60.0 / bpm
    bts = [i * p for i in range(400)]
    return {"source": "", "kind": "none", "bpm": bpm, "beats": bts, "downbeats": bts[::4], "start_index": 0,
            "usable_beats": 399, "start": 0.0, "end": bts[-1], "duration": bts[-1], "per_bar": 4}
