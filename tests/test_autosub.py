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


def test_free_spans_are_the_pauses_between_subtitles():
    subs = subs_of(ev(2_000, 4_000), ev(4_500, 6_000), ev(30_000, 32_000))
    spans = autosub.free_spans(subs, 40.0, FPS)
    assert spans[0] == (0.0, 1.917)                       # before the first line, less 2 frames
    assert all(1.0 <= b - a <= 10.0 for a, b in spans)
    assert not any(a < 6.0 and b > 4.0 for a, b in spans[1:])  # the half-second pause holds no cue
    assert spans[-1][1] == 40.0 and sum(b - a for a, b in spans) > 30


def test_sdh_cues_describe_sounds_and_music_without_repeating():
    S = lambda label, t, p, peak=None: SoundEvent(label, t, t + 10.0, p, peak)
    sounds = [S("Music", 0.0, 0.8), S("Scary music", 0.0, 0.4),       # tense music starts
              S("Music", 10.0, 0.8), S("Scary music", 10.0, 0.4),     # ...and carries on: no new cue
              S("Music", 20.0, 0.7), S("Gunshot, gunfire", 20.0, 0.5, 26.0),   # a shot over the music
              S("Music", 30.0, 0.7), S("Fusillade", 30.0, 0.6, 31.0),          # more gunfire: same thing, no cue
              S("Fusillade", 60.0, 0.6, 61.0),                         # still going half a minute on: said again
              S("Whale vocalization", 50.0, 0.9), S("Vehicle", 50.0, 0.2),  # not trusted / not sure enough
              S("Music", 100.0, 0.9), S("Sad music", 100.0, 0.5)]      # the mood changed a minute on
    cues = autosub.sdh_cues(sounds, None, FPS)
    assert [c["cue"] for c in cues] == ["tense music playing", "gunshot", "gunfire", "sad music playing"]
    assert cues[1]["start"] == 25.75 and cues[1]["end"] == 27.25      # at the loudest moment of the pause
    assert all(c["end"] - c["start"] >= 1.0 for c in cues)


def test_music_is_described_again_after_it_stopped():
    S = lambda label, t, p: SoundEvent(label, t, t + 8.0, p, t)
    sounds = [S("Music", 0.0, 0.8), S("Music", 10.0, 0.1), S("Music", 20.0, 0.8), S("Piano", 20.0, 0.5)]
    assert [c["cue"] for c in autosub.sdh_cues(sounds, None, FPS)] == ["music playing", "piano music playing"]


def test_sound_cues_never_sit_over_dialogue():
    subs = subs_of(ev(0, 4_000), ev(20_000, 22_000))
    spans = autosub.free_spans(subs, 30.0, FPS)
    sounds = [SoundEvent("Explosion", a, b, 0.6, a + 0.1) for a, b in spans]
    cues = autosub.sdh_cues(sounds, subs, FPS)
    assert [c["cue"] for c in cues] == ["explosion"]                   # said once, not in every pause
    autosub.add_cues(subs, cues, FPS)
    events = sorted(subs, key=lambda e: e.start)
    assert all(a.end < b.start for a, b in zip(events, events[1:]))


def test_sound_features_are_at_the_level_the_model_learned():
    import numpy as np
    from toolkit import media
    tone = (0.1 * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000)).astype(np.float32)
    f = media._kaldi_fbank(tone)
    assert f.shape == (98, 128)
    # with samples between -1 and 1 the log energies sit around the model's stored mean (-4.27);
    # fed at 16-bit size they were about 20 higher and the model went deaf to everything but speech
    assert -16 < float(f.mean()) < 2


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
