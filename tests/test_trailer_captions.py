"""Captions on a copy of the phone cut: a few words at a time, on the words as they are said."""
from __future__ import annotations

from toolkit.trailer import brain, captions


def _plan_and_study():
    words = [("It's", 10.0, 10.3), ("not", 10.3, 10.5), ("my", 10.5, 10.7), ("fault,", 10.7, 11.1),
             ("you", 11.3, 11.5), ("know.", 11.5, 11.9), ("Run!", 30.0, 30.4)]
    st = {"words": [{"text": " " + t, "start": a, "end": b} for t, a, b in words]}
    plan = {"fps": 24.0, "size": [1080, 1920], "events": [
        {"type": "black", "rec": 0, "frames": 12},
        {"type": "film", "role": "cold", "sound": True, "line": "It's not my fault, you know.", "rec": 12,
         "frames": 60, "src": 238, "a0": 9.9, "a1": 12.1},
        {"type": "film", "role": "rush", "rec": 72, "frames": 12, "src": 900},
    ]}
    return plan, st


def test_captions_follow_the_words_in_the_cut():
    plan, st = _plan_and_study()
    caps = captions.chunks(plan, st)
    assert [c["words"] for c in caps] == [["It's", "not", "my", "fault,"], ["you", "know."]]
    shift = 12 / 24 - 238 / 24                     # film time -> time in the cut
    assert abs(caps[0]["t0"] - (10.0 + shift - 0.05)) < 1e-3
    assert caps[-1]["t1"] <= (12 + 60) / 24 + 1e-6               # never past the piece
    assert all(c["t1"] > c["t0"] for c in caps)


def test_a_caption_never_ends_on_a_small_word():
    plan, st = _plan_and_study()
    st["words"] = [{"text": f" {w}", "start": 10 + 0.3 * i, "end": 10.25 + 0.3 * i}
                   for i, w in enumerate("We should take the long road home tonight".split())]
    for c in captions.chunks(plan, st)[:-1]:
        assert c["words"][-1].lower() not in brain.STIFF_END


def test_captions_are_drawn_bold_and_fit_the_frame():
    plan, st = _plan_and_study()
    img = captions.draw(["Remember", "the", "lesson"], (1080, 1920))
    assert img.mode == "RGBA" and img.width < 0.9 * 1080 and img.getbbox() is not None
    assert captions.inside_frame(plan, st)
