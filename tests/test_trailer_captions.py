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


def test_long_lines_break_where_a_reader_pauses():
    def split(text):
        ws = [{"text": " " + t, "start": 0.3 * i, "end": 0.3 * i + 0.25} for i, t in enumerate(text.split())]
        return [" ".join(w["text"].strip() for w in g) for g in captions._split(ws)]
    assert split("I've been alone for as long as I can remember") == ["I've been alone", "for as long",
                                                                       "as I can remember"]
    assert split("We should take the long road home tonight") == ["We should take", "the long road", "home tonight"]
    assert all(len(c) <= captions.CHARS_PER for c in split("There's no way out of here we're trapped in my memories"))


def test_shown_words_drop_full_stops_but_keep_questions():
    plan, st = _plan_and_study()
    a = captions.draw(["Run."], (1080, 1920)).width
    b = captions.draw(["Run"], (1080, 1920)).width
    c = captions.draw(["Run?"], (1080, 1920)).width
    assert a == b and c > b


def test_every_cut_gets_a_subtitle_file(tmp_path):
    plan, st = _plan_and_study()
    out = captions.write_srt(plan, st, tmp_path / "Film - Trailer.srt")
    text = out.read_text(encoding="utf-8")
    blocks = text.strip().split("\n\n")
    assert blocks[0].splitlines()[0] == "1"
    assert "-->" in blocks[0].splitlines()[1]
    assert "It's not my fault, you know." in text                 # a sentence at a time, not four words
    assert all(len(line) <= captions.LINE for b in blocks for line in b.splitlines()[2:])


def test_a_long_subtitle_breaks_into_two_lines_where_it_reads_well():
    top, bottom = captions._two_lines("I've been alone for as long as I can remember").split("\n")
    assert top in ("I've been alone", "I've been alone for as long")           # never "... alone for as"
    assert len(bottom) <= captions.LINE
    assert captions._two_lines("Why don't you just admit that you're freaked out by my robot hand?").count("\n") == 1
    assert captions._two_lines("Get him, Scales!") == "Get him, Scales!"


def test_nothing_said_means_no_subtitle_file(tmp_path):
    plan, st = _plan_and_study()
    st["words"] = []
    assert captions.write_srt(plan, st, tmp_path / "x.srt") is None


def test_subtitle_lines_never_run_past_42_letters():
    """A long sentence with a long word across its middle is split into subtitles that each break into lines
    of 42 letters or fewer (never one word over an 80-letter line)."""
    text = "My father told me never to come back to this house, unquestionably the worst night."
    ws = text.split()
    words = [{"text": w, "start": i * 0.3, "end": i * 0.3 + 0.25} for i, w in enumerate(ws)]
    plan = {"fps": 24, "events": [{"type": "film", "sound": True, "line": text, "src": 0, "rec": 0, "frames": 240,
                                   "a0": 0, "a1": 9}]}
    cues = captions.chunks(plan, {"words": words}, sidecar=True)
    assert " ".join(w for c in cues for w in c["words"]) == text
    for c in cues:
        lines = captions._two_lines(" ".join(c["words"])).split("\n")
        assert len(lines) <= 2 and all(len(x) <= 42 for x in lines), lines
    # and a line no break can keep to 42 is broken as evenly as it can be, not after its first word
    assert captions._two_lines("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb cc").split(
        "\n")[0].startswith("aaaa") and "\n" in captions._two_lines("a " + "b" * 50)
