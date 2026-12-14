"""Cutline's own score for a film with no steady music: a trailer pulse written for the cut itself."""
from __future__ import annotations

import numpy as np

from toolkit.trailer import checks, cut, score, sfx

SR = sfx.SR


def _db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)) + 1e-12)


def _plan():
    """A cut with no music in its film: a shot and a card, a line, the fast part on a 120 grid, stop, title."""
    fps, ev, rec = 24.0, [], 0

    def add(e):
        nonlocal rec
        e["rec"] = rec
        ev.append(e)
        rec += e["frames"]
    add({"type": "black", "frames": 12})
    beat = 0
    for role, beats in [("big", 4), ("big", 4), ("card", 4), ("big", 4), ("bite", 6), ("big", 2)] + [("rush", 1)] * 16:
        e = {"type": "card", "kind": "line", "text": "Words"} if role == "card" else {"type": "film", "role": role, "src": 100}
        e.update(frames=12 * beats, beat=beat, beats=beats)
        add(e)
        beat += beats
    add({"type": "black", "frames": 12})
    add({"type": "card", "kind": "title", "text": "Title", "frames": 96})
    add({"type": "black", "frames": 8})
    return {"kind": "trailer", "fps": fps, "events": ev, "total": rec, "size": [1920, 1080], "music": [], "body_beats": beat,
            "bpm": 120.0, "music_kind": "none"}


def test_the_score_fills_the_body_stops_dead_and_returns_under_the_title():
    plan = _plan()
    total = int(round(plan["total"] / plan["fps"] * SR))
    x = score.render(plan, total)
    assert x.shape == (total, 2) and x.dtype == np.float32 and np.isfinite(x).all()
    t0 = 12 / 24
    stop = t0 + plan["body_beats"] * 0.5
    title = next(e for e in plan["events"] if e.get("kind") == "title")["rec"] / 24
    assert np.abs(x[: int(t0 * SR) - 10]).max() < 1e-6                      # nothing before the music comes in
    assert np.abs(x[int(stop * SR) + 10:int(title * SR) - 10]).max() < 1e-6    # dead silence at the stop
    assert _db(x[int(title * SR):int((title + 1) * SR)]) > -40                 # a chord under the title
    first = x[int(t0 * SR):int((t0 + 3) * SR)]
    last = x[int((stop - 3) * SR):int(stop * SR)]
    assert _db(last) > _db(first) + 4                                          # it builds


def test_the_drums_land_on_the_beat_in_the_fast_part():
    plan = _plan()
    total = int(round(plan["total"] / plan["fps"] * SR))
    x = score.render(plan, total).mean(axis=1)
    fast = next(e for e in plan["events"] if e.get("role") == "rush")["rec"] / 24
    hop = SR // 100
    env = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2)) for i in range(0, len(x) - hop, hop)])
    rise = np.diff(env, prepend=env[0])
    for k in range(4):
        beat = fast + k * 0.5
        near = rise[int(beat * 100) - 2:int(beat * 100) + 4].max()
        mid = rise[int((beat + 0.25) * 100) - 2:int((beat + 0.25) * 100) + 4].max()
        assert near > mid                                                     # the hit comes on the beat


def test_a_film_with_no_music_gets_the_score_in_the_mix_and_on_the_timeline():
    plan = _plan()
    stems = {}
    out, _ = cut.mix(plan, "", {"kind": "none"}, stems=stems)
    assert "score" in stems and stems["score"].shape == out.shape
    assert plan["score"].startswith("Cutline pulse")
    music = [it for it in checks.plan_checks(plan, {"cuts": [], "words": []}) if it["name"] == "Music"]
    assert music and music[0]["ok"]
    plain = _plan()
    cut.mix(plain, "", {"kind": "none"}, design=False)
    assert "score" not in plain                                               # only with the trailer sound
