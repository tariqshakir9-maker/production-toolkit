"""Subtitles must stay in sync on awkward files: sound that starts late, a picture that starts
late, and a frame rate that varies. Each test builds a tiny clip with ffmpeg and measures it."""
import shutil
import subprocess

import numpy as np
import pytest

from toolkit import media

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")


def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    d = tmp_path_factory.mktemp("sync")
    # picture: a hard cut at 3.0 s; sound: silence with a beep from 2.0 to 2.2 s
    ff("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=30:duration=3",
       "-f", "lavfi", "-i", "smptebars=size=320x180:rate=30:duration=4",
       "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-pix_fmt", "yuv420p", d / "v.mp4")
    ff("-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000:duration=7",
       "-af", "volume=enable='not(between(t,2,2.2))':volume=0", d / "a.wav")
    ff("-i", d / "v.mp4", "-i", d / "a.wav", "-c:v", "copy", "-c:a", "aac", d / "plain.mp4")
    ff("-i", d / "v.mp4", "-itsoffset", "1.0", "-i", d / "a.wav", "-map", "0:v", "-map", "1:a",
       "-c:v", "copy", "-c:a", "aac", d / "late_sound.mp4")
    ff("-itsoffset", "1.0", "-i", d / "v.mp4", "-i", d / "a.wav", "-map", "0:v", "-map", "1:a",
       "-c:v", "copy", "-c:a", "aac", d / "late_picture.mp4")
    ff("-i", d / "plain.mp4", "-vf", "select='lt(n,30)+not(mod(n,3))'", "-fps_mode", "vfr",
       "-pix_fmt", "yuv420p", "-c:a", "copy", d / "variable.mp4")
    return d


def beep(path) -> float:
    a = media.load_audio(path)
    return float(np.where(np.abs(a) > 0.05)[0][0]) / media.SAMPLE_RATE


def test_plain_file_is_unchanged(clips):
    assert abs(beep(clips / "plain.mp4") - 2.0) < 0.05
    clock = media.picture_clock(clips / "plain.mp4")
    assert clock["start"] == 0 and not clock["variable"] and clock["fps"] is None
    assert media.detect_shots(clips / "plain.mp4") == [3.0]


def test_sound_that_starts_late_is_not_heard_early(clips):
    # the sound track starts 1 s into the file, so the beep plays at 3 s, not 2 s
    assert abs(beep(clips / "late_sound.mp4") - 3.0) < 0.05


def test_picture_that_starts_late_moves_the_shot_changes(clips):
    clock = media.picture_clock(clips / "late_picture.mp4")
    assert abs(clock["start"] - 1.0) < 0.01
    assert media.detect_shots(clips / "late_picture.mp4", clock) == [4.0]
    assert abs(beep(clips / "late_picture.mp4") - 2.0) < 0.05


def test_variable_frame_rate_keeps_the_real_time_of_a_cut(clips):
    clock = media.picture_clock(clips / "variable.mp4")
    assert clock["variable"] and clock["fps"] in media.STANDARD_RATES
    assert media.detect_shots(clips / "variable.mp4", clock) == [3.0]


def test_a_file_with_no_picture_has_a_plain_clock(clips):
    clock = media.picture_clock(clips / "a.wav")
    assert clock == {"start": 0.0, "times": None, "variable": False, "fps": None}


def test_long_film_is_heard_in_pieces_cut_in_the_quiet(monkeypatch):
    import sys
    import types

    import numpy as np

    sr = media.SAMPLE_RATE
    rng = np.random.default_rng(1)
    audio = (rng.standard_normal(26 * 60 * sr) * 0.1).astype(np.float32)      # 26 minutes of steady sound
    quiet = [(9 * 60 + 47, 9 * 60 + 49), (19 * 60 + 40, 19 * 60 + 42)]       # two short silences
    for a, b in quiet:
        audio[a * sr:b * sr] = 0
    cuts = media.pieces(audio)
    assert cuts[0] == 0 and cuts[-1] == len(audio) and len(cuts) == 4
    assert quiet[0][0] < cuts[1] / sr < quiet[0][1]
    assert all(b - a <= 12.5 * 60 * sr for a, b in zip(cuts, cuts[1:]))
    assert media.pieces(audio[:12 * 60 * sr]) == [0, 12 * 60 * sr]            # a short film is heard whole

    given = []

    class Model:
        def __init__(self, *a, **k):
            pass

        def transcribe(self, sound, language=None, **k):
            given.append((len(sound), language))
            word = types.SimpleNamespace(word=" hello", start=1.0, end=1.5, probability=0.9)
            seg = types.SimpleNamespace(words=[word], end=len(sound) / sr)
            return iter([seg]), types.SimpleNamespace(language="es")

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=Model))
    seen = []
    words, language, _ = media.transcribe(audio, heard=lambda done, total: seen.append(round(done / total, 2)))
    assert language == "es" and [g[1] for g in given] == [None, "es", "es"]   # the first piece settles the language
    assert sum(g[0] for g in given) == len(audio)
    assert [w.start for w in words] == [round(c / sr + 1.0, 3) for c in cuts[:-1]]   # times are the film's own
    assert seen[-1] == 1.0 and seen == sorted(seen)
