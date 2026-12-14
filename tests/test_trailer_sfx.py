"""Trailer sound design: sounds made from nothing, tuned to the music, placed on the cut's own moments."""
from __future__ import annotations

import numpy as np
import pytest

from toolkit.trailer import cut, sfx

SR = sfx.SR


@pytest.mark.parametrize("name,seconds", [("impact", 2.4), ("braam", 3.0), ("riser", 2.0), ("whoosh", 0.8),
                                          ("swell", 1.0), ("subdrop", 1.5), ("ring", 2.5)])
def test_every_sound_renders_clean_stereo_at_its_length(name, seconds):
    x = sfx.render(name, seconds)
    assert x.shape == (int(round(seconds * SR)), 2) and x.dtype == np.float32
    assert np.isfinite(x).all()
    assert 0.98 <= np.abs(x).max() <= 1.0
    assert np.abs(x[-10:]).max() < 0.2 or name in ("riser", "swell")    # the rest fade to nothing


def _db(x):
    return 20 * np.log10(np.sqrt(np.mean(x.astype(np.float64) ** 2)) + 1e-12)


def test_a_riser_and_a_swell_climb_to_their_end():
    for name in ("riser", "swell"):
        x = sfx.render(name, 2.0)
        assert _db(x[-SR // 5:]) > _db(x[: SR // 2]) + 12


def test_an_impact_is_mostly_low_and_dies_away():
    x = sfx.impact(2.4).mean(axis=1)
    spec = np.abs(np.fft.rfft(x[: SR // 2]))
    f = np.fft.rfftfreq(SR // 2, 1 / SR)
    assert spec[f < 150].sum() > spec[f > 2000].sum()
    assert _db(x[: SR // 4]) > _db(x[-SR // 4:]) + 20


def test_the_braam_is_tuned_to_the_music():
    t = np.arange(SR * 3) / SR
    chord = sum(np.sin(2 * np.pi * f * t) for f in (220.0, 277.18, 329.63, 110.0, 440.0))   # A major
    root, name = sfx.key_root(np.stack([chord, chord], axis=1).astype(np.float32))
    assert name == "A" and abs(root - 55.0) < 0.5


def _plan():
    """A small trailer: opening line, music in, a shot, a card, a line, the fast part, stop, button, title."""
    fps = 24.0
    ev, rec = [], 0

    def add(e):
        nonlocal rec
        e["rec"] = rec
        ev.append(e)
        rec += e["frames"]
    add({"type": "black", "frames": 12})
    add({"type": "film", "role": "cold", "frames": 72, "src": 1000, "sound": True, "speech": [1000 / fps + 0.3, 1000 / fps + 2.6]})
    add({"type": "film", "role": "big", "frames": 48, "src": 2000, "beat": 0, "beats": 4})
    add({"type": "card", "kind": "line", "text": "Nothing to worry about", "frames": 48, "beat": 4, "beats": 4})
    add({"type": "film", "role": "bite", "frames": 60, "src": 3000, "sound": True, "beat": 8, "beats": 5,
         "speech": [3000 / fps + 0.2, 3000 / fps + 2.2]})
    for i in range(8):
        add({"type": "film", "role": "rush", "frames": 12 if i != 3 else 24, "src": 4000 + 50 * i, "beat": 13 + i,
             "beats": 1 if i != 3 else 2})
    add({"type": "black", "frames": 12})
    add({"type": "film", "role": "button", "frames": 48, "src": 6000, "sound": True, "speech": [6000 / fps + 0.1, 6000 / fps + 1.8]})
    add({"type": "black", "frames": 8})
    add({"type": "card", "kind": "title", "text": "Tears of Steel", "frames": 96})
    add({"type": "card", "kind": "credit", "text": "A film by someone", "frames": 96})
    add({"type": "black", "frames": 8})
    return {"fps": fps, "events": ev, "total": rec, "size": [1920, 1080], "music": []}


def test_design_puts_each_sound_on_its_moment():
    plan = _plan()
    fps = plan["fps"]
    placed = sfx.design(plan)
    by = {}
    for d in placed:
        by.setdefault(d["why"], []).append(d)
    ev = {(e.get("role") or e.get("kind") or e["type"]): e for e in plan["events"]}
    assert by["the music slams in"][-1]["at"] == pytest.approx(ev["big"]["rec"] / fps, abs=1e-3)
    assert by["a title card"][0]["at"] == pytest.approx(ev["line"]["rec"] / fps, abs=1e-3)
    rush0 = next(e for e in plan["events"] if e.get("role") == "rush")
    climb = by["the climb into the fast part"][0]
    assert climb["sound"] == "riser" and climb["at"] == pytest.approx(rush0["rec"] / fps, abs=1e-3)
    assert {d["sound"] for d in by["the title"]} == {"braam", "impact", "subdrop"}
    assert by["the title"][0]["at"] == pytest.approx(ev["title"]["rec"] / fps, abs=1e-3)
    assert by["the last card"][0]["sound"] == "ring"
    assert any(d["sound"] == "impact" for d in by["the music stops"])


def test_nothing_new_starts_on_a_word():
    plan = _plan()
    fps = plan["fps"]
    spans = [(e["rec"] / fps + e["speech"][0] - e["src"] / fps, e["rec"] / fps + e["speech"][1] - e["src"] / fps)
             for e in plan["events"] if e.get("speech")]
    for d in sfx.design(plan):
        if d["why"] in ("a title card", "a bar line in the fast part", "into a held shot"):
            start = d["at"] - d["lead"]
            assert not any(a < start < b for a, b in spans), d


def test_the_mix_carries_the_design_and_hands_it_to_the_timeline():
    plan = _plan()
    stems = {}
    out, _ = cut.mix(plan, "", {"kind": "none"}, stems=stems)
    assert out.shape[0] == int(round(plan["total"] / plan["fps"] * SR))
    title = next(e for e in plan["events"] if e.get("kind") == "title")
    t = int(title["rec"] / plan["fps"] * SR)
    assert _db(out[t:t + SR // 2]) > _db(out[t - SR // 2:t]) + 10       # the title lands on a hit
    assert stems["design"].shape == out.shape and plan["design"]
    plain, _ = cut.mix(_plan(), "", {"kind": "none"}, design=False)
    assert np.abs(plain).max() == 0.0                                    # no film sound here: silence without it


def test_the_design_tucks_under_words():
    plan = _plan()
    stems = {}
    cut.mix(plan, "", {"kind": "none"}, stems=stems)
    fx = stems["design"]
    stop = next(e for e in plan["events"] if e.get("role") == "button")
    fps = plan["fps"]
    a = stop["rec"] / fps + stop["speech"][0] - stop["src"] / fps
    # the hit as the music stops rings on into the button's words, but well under them
    gate = cut._gate(len(fx), [(a, a + 1.0)], cut.DESIGN_UNDER_WORDS)
    assert gate[int((a + 0.5) * SR)] == pytest.approx(cut.DESIGN_UNDER_WORDS, rel=1e-3)
