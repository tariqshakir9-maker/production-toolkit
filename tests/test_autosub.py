"""Tests for the video-to-subtitles pipeline that need no video, model or network."""
import xml.etree.ElementTree as ET

import pysubs2
import pytest

from toolkit import autosub, subtitles as st
from toolkit.media import SoundEvent, Word, drop_hallucinations

FPS = 24.0


def words(spec):
    """'Hello@1.0 world.@1.3' -> Words of 0.25 s each."""
    out = []
    for item in spec.split():
        text, t = item.rsplit("@", 1)
        out.append(Word(" " + text, float(t), float(t) + 0.25, 0.9))
    return out


def ev(start, end, text="Hello there."):
    return pysubs2.SSAEvent(start=start, end=end, text=text)


def subs_of(*events):
    s = pysubs2.SSAFile()
    s.events = list(events)
    return s


def test_drop_hallucinations():
    w = words("Hello@1 there.@1.3 Thanks@20 for@20.3 watching!@20.6 You@30")
    kept, dropped = drop_hallucinations(w)
    assert autosub._join(kept) == "Hello there."
    assert len(dropped) == 2


def test_repair_moves_only_lone_words():
    w = words("Okay.@1 Shouldn't@1.5 you@50 go?@50.3")
    assert autosub.repair_word_times(w) == 1
    assert w[1].start > 49
    w = words("awesome@1 in@1.3 space@1.6 Get@20 going.@20.3")
    assert autosub.repair_word_times(w) == 0  # "space" ends unpunctuated speech; leave it


def test_segment_splits_on_long_pause_and_length():
    rules = st.rules_for("en")
    w = words("I@1 want@1.3 to@1.6 go@1.9 to@2.2 space@2.5 Two@20 minutes@20.3 left.@20.6")
    groups = autosub.segment(w, rules)
    assert [autosub._join(g) for g in groups] == ["I want to go to space", "Two minutes left."]
    long = words(" ".join(f"word{i}@{1 + i * 0.3:.1f}" for i in range(20)))
    for g in autosub.segment(long, rules):
        assert len(autosub._join(g)) <= rules["chars"] * 2


def test_build_events_meets_minimum_duration():
    rules = st.rules_for("en")
    subs = autosub.build_events([words("Go.@5")], rules, FPS)
    assert subs[0].end - subs[0].start >= st.MIN_DURATION_S * 1000 - 1


def test_snap_in_time_to_cut():
    subs = subs_of(ev(10_200, 12_000))  # 0.2 s after a cut at 10 s
    autosub.settle(subs, [10.0], FPS)
    assert subs[0].start == 10_000


def test_snap_in_time_before_cut():
    subs = subs_of(ev(9_800, 12_000))  # 0.2 s before a cut: go back to half a second before
    autosub.settle(subs, [10.0], FPS)
    assert subs[0].start == 9_500
    assert not [i for i in autosub.shot_issues(subs, [10.0], FPS) if i.severity == "error"]


def test_snap_out_time_before_cut():
    subs = subs_of(ev(5_000, 9_800))
    autosub.settle(subs, [10.0], FPS)
    assert subs[0].end == round((240 - 2) * 1000 / FPS)


def test_close_gaps():
    subs = subs_of(ev(1_000, 3_000), ev(3_250, 5_000), ev(5_000, 6_000))
    autosub.close_gaps(subs, FPS)
    for a, b in zip(subs.events, subs.events[1:]):
        gap = round(b.start * FPS / 1000) - round(a.end * FPS / 1000)
        assert gap == 2


def test_shot_issue_flagged():
    subs = subs_of(ev(9_917, 12_000))  # 2 frames before a cut
    issues = autosub.shot_issues(subs, [10.0], FPS)
    assert any(i.rule == "In-time just before a shot change" for i in issues)


def test_sdh_cues_one_per_stretch_and_not_over_dialogue():
    subs = subs_of(ev(0, 4_000), ev(20_000, 22_000))
    sounds = [SoundEvent("Music", t, t + 10.24, 0.8) for t in (0.0, 5.0, 10.0, 15.0)]
    sounds.append(SoundEvent("Explosion", 21.0, 24.0, 0.6))
    cues = autosub.sdh_cues(sounds, subs, FPS)
    assert [c["cue"] for c in cues] == ["music playing", "explosion"]
    for c in cues:
        for e in subs:
            assert c["end"] * 1000 <= e.start or c["start"] * 1000 >= e.end


def test_write_imsc(tmp_path):
    subs = subs_of(ev(1_000, 3_000, "Hello\\Nthere."), ev(4_000, 6_000, "{\\i1}Whisper{\\i0}"))
    path = autosub.write_imsc(subs, tmp_path / "x.ttml", "en", FPS)
    root = ET.parse(path).getroot()
    assert root.get("{http://www.w3.org/XML/1998/namespace}lang") == "en"
    ps = root.findall(".//{http://www.w3.org/ns/ttml}p")
    assert len(ps) == 2
    assert ps[0].find("{http://www.w3.org/ns/ttml}br") is not None
    ttconv = pytest.importorskip("ttconv.imsc.reader")
    assert ttconv.to_model(ET.parse(path)) is not None


def test_export_all_names(tmp_path):
    subs = subs_of(ev(1_000, 3_000))
    files = autosub.export_all(subs, tmp_path / "film.en", "en", FPS)
    assert sorted(p.name for p in files.values()) == ["film.en.itt", "film.en.scc", "film.en.srt", "film.en.ttml",
                                                       "film.en.vtt"]


def test_short_fragment_joined():
    rules = st.rules_for("en")
    w = words("Now,@1 you@2.6 love@2.9 her.@3.2")
    assert [autosub._join(g) for g in autosub.segment(w, rules)] == ["Now, you love her."]
