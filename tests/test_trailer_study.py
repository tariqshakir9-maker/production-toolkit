"""Film study (toolkit/trailer/study.py): cuts, dissolves, motion, spoken lines and the cache.

Every clip here is made on the spot with ffmpeg's test sources, so the right answers are known to
the frame. Whisper is replaced by a stand-in that returns fixed words.
"""
from __future__ import annotations

import io
import json
import math
import os
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import pytest

from toolkit import media
from toolkit.trailer import study

FPS = 24
SIZE = "320x180"

# The test film, frame by frame (24 fps):
#   0- 47  moving test pattern
#  48- 95  colour bars (still), with a single white flash frame at 72
#  96-131  a zooming Mandelbrot picture, then a one-second dissolve (132-155) into
# 156-179  flat RGB bars, which fade to black (180-191: flat colours make a colour histogram jump)
# 192-203  black
# 204-251  moving test pattern, fading in from black (204-215)
# 252-281  HD colour bars (still)
CUTS = [48, 96, 252]
DISSOLVE = (132, 155)
FADE = (180, 215)
FRAMES = 282


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="module")
def film(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("study") / "film.mp4"
    src = lambda spec: ["-f", "lavfi", "-i", f"{spec}{':' if '=' in spec else '='}size={SIZE}:rate={FPS}"]  # noqa: E731
    norm = "format=yuv420p,settb=1/24,setsar=1"
    graph = ";".join([
        f"[0]trim=end_frame=48,setpts=PTS-STARTPTS,{norm}[s1]",
        "[1]split[b1][b2]",
        f"[b1]trim=end_frame=24,setpts=PTS-STARTPTS,{norm}[s2a]",
        f"[2]trim=end_frame=1,setpts=PTS-STARTPTS,{norm}[flash]",
        f"[b2]trim=end_frame=23,setpts=PTS-STARTPTS,{norm}[s2b]",
        f"[3]trim=end_frame=60,setpts=PTS-STARTPTS,{norm}[s3]",
        f"[4]trim=end_frame=60,setpts=PTS-STARTPTS,{norm}[s4]",
        "[s3][s4]xfade=transition=dissolve:duration=1:offset=1.5,fade=t=out:start_frame=84:nb_frames=12,"
        f"{norm}[s34]",
        f"[5]trim=end_frame=12,setpts=PTS-STARTPTS,{norm}[black]",
        f"[6]trim=end_frame=48,setpts=PTS-STARTPTS,fade=t=in:start_frame=0:nb_frames=12,{norm}[s5]",
        f"[7]trim=end_frame=30,setpts=PTS-STARTPTS,{norm}[s6]",
        "[s1][s2a][flash][s2b][s34][black][s5][s6]concat=n=8:v=1:a=0,format=yuv420p[v]",
    ])
    _ffmpeg(*src("testsrc2"), *src("smptebars"), *src("color=c=white"), *src("mandelbrot"),
            *src("rgbtestsrc"), *src("color=c=black"), *src("testsrc"), *src("smptehdbars"),
            "-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-qp", "8",
            "-r", str(FPS), str(out))
    return out


@pytest.fixture(scope="module")
def watched(film) -> dict:
    return study.watch(film)


# ----------------------------------------------------------------------------------- picture
def test_watch_shape(watched):
    st = watched
    assert st["fps"] == 24.0 and st["frames"] == FRAMES
    assert (st["width"], st["height"]) == (320, 180)
    for key in ("motion", "bright", "sat"):
        assert st[key].dtype == np.float32 and len(st[key]) == FRAMES
        assert float(st[key].min()) >= 0.0 and float(st[key].max()) <= 1.0
    assert st["cuts"] == sorted(st["cuts"]) and 0 not in st["cuts"]


def test_cuts_are_frame_exact(watched):
    """Every hard cut, to the frame; the white flash, the dissolve and the fades are not cuts."""
    assert watched["cuts"] == CUTS


def test_dissolve_and_fades_are_soft(watched):
    soft = watched["soft"]

    def covers(lo, hi, slack=4):
        return any(a <= lo + slack and b >= hi - slack for a, b in soft)

    assert covers(*DISSOLVE)
    assert covers(180, 191) and covers(204, 215)        # fade out, fade in
    assert not any(a < 120 for a, b in soft)            # nothing in the cut, flash or still parts
    assert all(not (a <= c <= b) for c in watched["cuts"] for a, b in soft)


def test_motion_brightness_colour(watched):
    m, br, sat = watched["motion"], watched["bright"], watched["sat"]
    assert np.delete(m[49:96], [72 - 49, 73 - 49]).max() < 0.01   # still bars do not move ...
    assert m[72] > 0.1 and m[73] > 0.1                  # ... but the flash shows (lively_window avoids it)
    assert m[1:47].mean() > m[50:70].mean()             # the moving pattern moves
    assert m[48] < 0.05 and m[96] < 0.1                 # the jump at a cut is not movement
    assert br[195:202].max() < 0.1 and br[60] > 0.3     # black is dark, bars are not
    assert sat[60] > 0.3 and sat[195] < 0.05            # bars are colourful, black is not


def test_stretches_line_up_exactly(film, monkeypatch, watched):
    """Decoding in overlapping stretches at once gives exactly what one straight decode gives."""
    info = study._probe(film)
    one = study._decode(film, info, None, study._Progress(None, "watch"), stretches=1)
    monkeypatch.setattr(study, "MIN_SEGMENT_FRAMES", 50)
    many = study._decode(film, info, None, study._Progress(None, "watch"), stretches=4)
    assert one.keys() == many.keys()
    for key in one:
        assert np.array_equal(one[key], many[key]), key
    assert study.watch(film)["cuts"] == watched["cuts"]


def test_stretches_that_disagree_fall_back(film, monkeypatch):
    """If the stretches ever fail to line up, the film is decoded again in one go."""
    info = study._probe(film)
    one = study._decode(film, info, None, study._Progress(None, "watch"), stretches=1)
    monkeypatch.setattr(study._Tracker, "tail_raw", lambda self: np.zeros((study.OVERLAP, 36, 64, 3), np.uint8))
    notes = []
    again = study._decode(film, info, None, study._Progress(lambda s, f, n: notes.append(n), "watch"),
                          stretches=3)
    for key in one:
        assert np.array_equal(one[key], again[key]), key
    assert any("again" in n for n in notes)


@pytest.mark.parametrize("late", [0.021, 0.026])
def test_a_picture_that_starts_late_keeps_its_frame_numbers(film, tmp_path, monkeypatch, late):
    """Some files start their picture a fraction of a frame after their sound. The study still finds every
    cut on the frame `-ss frame / fps` shows first (the frame the cut takes), in one stretch or in several."""
    moved = tmp_path / "late.mp4"
    _ffmpeg("-itsoffset", str(late), "-i", str(film), "-f", "lavfi", "-i", f"sine=f=300:duration={FRAMES / FPS}",
            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(moved))
    w = study.watch(moved)
    assert w["cuts"] == CUTS
    from toolkit.trailer import checks         # the check's own frames (for pushed-in pieces) agree as well
    tiny = checks._film_tiny(str(moved), 30, 120, FPS).mean(axis=(1, 2))
    errs = {lag: float(np.abs(np.diff(tiny) - np.diff(w["bright"][30 + lag:150 + lag])).mean()) for lag in (-1, 0, 1)}
    assert min(errs, key=errs.get) == 0, errs
    monkeypatch.setattr(study, "MIN_SEGMENT_FRAMES", 50)
    info = study._probe(moved)
    many = study._decode(moved, info, None, study._Progress(None, "watch"), stretches=3)
    one = study._decode(moved, info, None, study._Progress(None, "watch"), stretches=1)
    for key in one:
        assert np.array_equal(one[key], many[key]), key


def test_stop_kills_the_decoders(film):
    stop = threading.Event()
    stop.set()
    began = time.monotonic()
    with pytest.raises(study.Stopped):
        study.watch(film, stop=stop)
    assert time.monotonic() - began < 5


def test_progress_is_reported(film):
    seen = []
    study.watch(film, progress=lambda stage, f, note: seen.append((stage, f, note)))
    assert seen and all(s == "watch" and 0 <= f <= 1 and isinstance(n, str) for s, f, n in seen)
    assert seen[-1][1] == 1.0


def test_agrees_with_pyscenedetect(film, watched):
    """Every cut found here PySceneDetect finds too; what it finds beyond them is the white flash and
    the end of the fade to black, which are not cuts."""
    scenedetect = pytest.importorskip("scenedetect")
    scenes = scenedetect.detect(str(film), scenedetect.AdaptiveDetector(), show_progress=False)
    theirs = [int(getattr(s[0], "frame_num", None) or s[0].get_frames()) for s in scenes[1:]]
    assert all(any(abs(t - c) <= 1 for t in theirs) for c in watched["cuts"])
    extra = [t for t in theirs if not any(abs(t - c) <= 1 for c in watched["cuts"])]
    assert all(t in (72, 73) or FADE[0] <= t <= FADE[1] for t in extra)


def test_frame_at_is_the_same_frame(film, watched):
    """frame_at uses the same frame numbers as watch(): either side of a cut shows either shot."""
    from PIL import Image

    jpg = study.frame_at(film, 47, FPS)
    assert jpg[:2] == b"\xff\xd8"
    im = Image.open(io.BytesIO(jpg))
    assert im.size == (320, 180)
    small = Image.open(io.BytesIO(study.frame_at(film, 60, FPS, size=(64, 36))))
    assert small.size == (64, 36)
    assert Image.open(io.BytesIO(study.frame_at(film, 60, FPS, size=(64, 27)))).size == (64, 27)   # odd sizes too
    # the frame before the cut at 96 is the bars; the cut frame is the Mandelbrot picture
    before = np.asarray(Image.open(io.BytesIO(study.frame_at(film, 95, FPS, (64, 36)))).convert("L"), float)
    after = np.asarray(Image.open(io.BytesIO(study.frame_at(film, 96, FPS, (64, 36)))).convert("L"), float)
    bars = np.asarray(Image.open(io.BytesIO(study.frame_at(film, 94, FPS, (64, 36)))).convert("L"), float)
    assert np.abs(before - bars).mean() < 3 < np.abs(after - bars).mean()


def test_letterboxed_thumbnail(tmp_path):
    wide = tmp_path / "wide.mp4"
    _ffmpeg("-f", "lavfi", "-i", "color=c=white:size=480x200:rate=24:duration=1", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", str(wide))
    from PIL import Image

    im = Image.open(io.BytesIO(study.frame_at(wide, 3, 24, (320, 180)))).convert("L")
    assert im.size == (320, 180)
    assert im.getpixel((160, 2)) < 30 and im.getpixel((160, 90)) > 220   # black bars, white picture


# ------------------------------------------------------------------------------------- sound
SR = media.SAMPLE_RATE


def _write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def _w(text, start, end, prob=0.9):
    return media.Word(text, start, end, prob)


WORDS = [
    # over near-silence
    _w(" Are", 1.00, 1.20), _w(" you", 1.20, 1.40), _w(" ready?", 1.40, 1.90),
    _w(" Of", 2.00, 2.10), _w(" course", 2.10, 2.50),            # no full stop, but a long gap follows
    # over loud noise
    _w(" No!", 6.00, 6.40), _w(" You", 6.50, 6.70), _w(" broke", 6.70, 7.00), _w(" my", 7.00, 7.10),
    _w(" heart.", 7.10, 7.60),
]


@pytest.fixture()
def sound(tmp_path) -> Path:
    """10 s: quiet room tone for 5 s, then loud noise; a 'voice' (tone) wherever WORDS are."""
    rng = np.random.default_rng(1)
    t = np.arange(10 * SR) / SR
    x = rng.normal(0, 0.003, len(t))
    x[5 * SR:] = rng.normal(0, 0.12, 5 * SR)
    for w in WORDS:
        a, b = int(w.start * SR), int(w.end * SR)
        x[a:b] += 0.3 * np.sin(2 * np.pi * 220 * t[a:b])
    path = tmp_path / "sound.wav"
    _write_wav(path, x)
    return path


@pytest.fixture()
def fake_whisper(monkeypatch):
    calls = []

    def transcribe(audio, language=None, model=None, threads=0, vad=False, heard=None):
        calls.append({"seconds": len(audio) / SR, "language": language, "model": model})
        return list(WORDS), language or "en", []

    monkeypatch.setattr(media, "transcribe", transcribe)
    return calls


def test_listen_lines_and_clean_speech(sound, fake_whisper):
    out = study.listen(sound)
    assert out["language"] == "en" and len(out["words"]) == len(WORDS)
    assert out["words"][0] == {"text": "Are", "start": 1.0, "end": 1.2, "prob": 0.9}
    texts = [ln["text"] for ln in out["lines"]]
    assert texts == ["Are you ready?", "Of course", "No!", "You broke my heart."]
    ready, course, no, heart = out["lines"]
    assert ready["question"] and not ready["exclaim"] and no["exclaim"] and not heart["question"]
    assert (ready["start"], ready["end"], ready["n_words"]) == (1.0, 1.9, 3)
    assert ready["prob"] == pytest.approx(0.9)
    # the same voice is far clearer over the quiet room than over the loud noise
    assert ready["clean_db"] > 25 and heart["clean_db"] < 15
    assert ready["clean_db"] - heart["clean_db"] > 15
    assert abs(ready["level_db"] - heart["level_db"]) < 6
    level = out["level"]
    assert level.dtype == np.float32 and len(level) == 100
    assert level[10:19].mean() > level[30:40].mean() + 20      # voice louder than room tone


def test_listen_passes_language_and_model(sound, fake_whisper):
    study.listen(sound, language="pt-BR", model="small")
    assert fake_whisper[-1]["language"] == "pt-BR" and fake_whisper[-1]["model"] == "small"
    assert fake_whisper[-1]["seconds"] == pytest.approx(10.0, abs=0.01)


def test_listen_without_sound(film, fake_whisper):
    out = study.listen(film)          # the test film has no sound track
    assert out["words"] == [] and out["lines"] == [] and len(out["level"]) == 0
    assert fake_whisper == []


def test_listen_stop(sound, monkeypatch):
    gate = threading.Event()

    def slow(audio, language=None, model=None, threads=0, vad=False, heard=None):
        gate.wait(10)
        return [], "en", []

    monkeypatch.setattr(media, "transcribe", slow)
    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    began = time.monotonic()
    with pytest.raises(study.Stopped):
        study.listen(sound, stop=stop)
    assert time.monotonic() - began < 3
    gate.set()


def test_a_pause_after_a_comma_stays_in_the_line():
    words = [{"text": " Now,", "start": 0.0, "end": 0.4, "prob": 1.0},
             {"text": " you", "start": 1.5, "end": 1.7, "prob": 1.0},
             {"text": " love", "start": 1.7, "end": 1.9, "prob": 1.0},
             {"text": " her.", "start": 1.9, "end": 2.2, "prob": 1.0},
             {"text": " Tom,", "start": 3.0, "end": 3.3, "prob": 1.0},
             {"text": " go.", "start": 6.0, "end": 6.3, "prob": 1.0}]     # 2.7 s: too long to be one line
    lines = study._lines(words, np.full(80, -40.0, np.float32))
    assert [ln["text"] for ln in lines] == ["Now, you love her.", "Tom,", "go."]


def test_lines_split_on_long_gaps_only():
    words = [{"text": " so", "start": 0.0, "end": 0.2, "prob": 1.0},
             {"text": " then", "start": 0.6, "end": 0.8, "prob": 0.5},      # 0.4 s gap: same line
             {"text": "  we  ", "start": 1.6, "end": 1.8, "prob": 1.0}]     # 0.8 s gap: new line
    lines = study._lines(words, np.full(30, -40.0, np.float32))
    assert [ln["text"] for ln in lines] == ["so then", "we"]
    assert lines[0]["prob"] == 0.75 and lines[0]["clean_db"] == 0.0


# ------------------------------------------------------------------------------------- study
def test_study_runs_both_and_caches(film, tmp_path, fake_whisper, monkeypatch):
    # give the silent test film a sound track so both halves have work to do
    with_sound = tmp_path / "film.mov"
    _ffmpeg("-i", str(film), "-f", "lavfi", "-i", f"sine=f=300:sample_rate={SR}:duration={FRAMES / FPS}",
            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le", "-shortest", str(with_sound))
    work = tmp_path / "work"
    stages = set()
    st = study.study(with_sound, work, progress=lambda s, f, n: stages.add(s))
    assert stages == {"watch", "listen"}
    assert (work / "study.json").is_file() and (work / "study.npz").is_file()
    assert st["film"] == str(with_sound) and st["duration"] == pytest.approx(FRAMES / FPS, abs=0.01)
    assert st["cuts"] == CUTS and len(st["lines"]) == 4 and len(fake_whisper) == 1
    assert [s["start"] for s in st["shots"]][:4] == [0] + CUTS[:2] + [st["shots"][3]["start"]]
    assert isinstance(st["motion"], np.ndarray) and len(st["level"]) == math.ceil(FRAMES / FPS * 10)

    # second run: nothing decoded, nothing transcribed
    monkeypatch.setattr(study, "_decode", lambda *a, **k: pytest.fail("decoded again"))
    began = time.monotonic()
    done = []
    again = study.study(with_sound, work, progress=lambda s, f, n: done.append((s, f)))
    assert time.monotonic() - began < 1.0 and len(fake_whisper) == 1
    assert sorted(done) == [("listen", 1.0), ("watch", 1.0)]          # the app's bars still complete
    assert again["cuts"] == st["cuts"] and again["lines"] == st["lines"] and again["shots"] == st["shots"]
    assert np.array_equal(again["motion"], st["motion"]) and np.array_equal(again["level"], st["level"])

    # another language listens again but does not watch again
    study.study(with_sound, work, language="fr")
    assert len(fake_whisper) == 2 and fake_whisper[-1]["language"] == "fr"


def test_study_cache_follows_the_file(film, tmp_path, fake_whisper):
    copy = tmp_path / "copy.mp4"
    copy.write_bytes(film.read_bytes())
    work = tmp_path / "work"
    study.study(copy, work)
    meta = json.loads((work / "study.json").read_text(encoding="utf-8"))
    assert meta["version"] == study.STUDY_VERSION and meta["watch_key"]["size"] == copy.stat().st_size
    os.utime(copy, (time.time() + 60, time.time() + 60))     # the film was replaced
    calls = []
    real = study._decode
    study._decode = lambda *a, **k: calls.append(1) or real(*a, **k)
    try:
        study.study(copy, work)
    finally:
        study._decode = real
    assert calls == [1]


def test_study_keeps_the_half_that_finished(film, tmp_path, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError("no model")

    monkeypatch.setattr(media, "transcribe", broken)
    work = tmp_path / "work"
    copy = tmp_path / "f.mov"
    _ffmpeg("-i", str(film), "-f", "lavfi", "-i", f"sine=f=300:sample_rate={SR}:duration=2",
            "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "pcm_s16le", str(copy))
    with pytest.raises(RuntimeError, match="no model"):
        study.study(copy, work)
    meta = json.loads((work / "study.json").read_text(encoding="utf-8"))
    assert meta["watch"]["cuts"] == CUTS and meta["listen"] is None


def test_corrupt_cache_is_ignored(film, tmp_path, fake_whisper):
    work = tmp_path / "work"
    work.mkdir()
    (work / "study.json").write_text("{not json", encoding="utf-8")
    (work / "study.npz").write_bytes(b"junk")
    assert study.study(film, work)["cuts"] == CUTS


# ------------------------------------------------------------------------------------- shots
def _st(frames=2400, fps=24.0, cuts=(), soft=(), words=(), bright=0.4, motion=0.01):
    return {"fps": fps, "frames": frames, "cuts": list(cuts), "soft": [list(s) for s in soft],
            "motion": np.full(frames, motion, np.float32), "bright": np.full(frames, bright, np.float32),
            "sat": np.full(frames, 0.3, np.float32), "words": list(words)}


def test_shots_basics():
    st = _st(cuts=[240, 480], soft=[[1000, 1020]],
             words=[{"text": "hi", "start": 10.0, "end": 15.0, "prob": 1.0}])
    st["bright"][480:1010] = 0.05
    st["motion"][300:310] = 0.2
    sh = study.shots(st)
    assert [(s["start"], s["end"]) for s in sh] == [(0, 240), (240, 480), (480, 1010), (1010, 2400)]
    assert [s["index"] for s in sh] == [0, 1, 2, 3]
    assert sh[0]["seconds"] == 10.0 and sh[1]["speech"] == pytest.approx(5 / 10, abs=0.01)
    assert sh[2]["dark"] and not sh[1]["dark"]
    assert sh[1]["motion_peak"] == pytest.approx(0.2, abs=0.01) and sh[1]["motion_mean"] < 0.03
    assert not any(s["credits"] for s in sh)


def test_credits_at_the_end_only():
    """A ten-minute film: talk, a dark quiet night scene mid-film, the end credits (lettering on
    black, then a stretch of animated credits), a scene after the credits, and black at the end."""
    sec = lambda x: int(x * 24)   # noqa: E731
    st = _st(frames=sec(600), cuts=[sec(x) for x in (60, 200, 300, 500, 520, 524, 545, 560, 596)])
    st["black"] = np.zeros(sec(600), np.float32)
    st["words"] = [{"text": "x", "start": float(t), "end": float(t) + 2, "prob": 1.0} for t in range(0, 200, 3)]
    st["words"] += [{"text": "y", "start": float(t), "end": float(t) + 2, "prob": 1.0} for t in range(300, 500, 3)]
    st["words"] += [{"text": "z", "start": float(t), "end": float(t) + 2, "prob": 1.0} for t in range(546, 558, 3)]
    st["bright"][sec(200):sec(300)] = 0.05                      # night scene: dark, quiet, still
    st["black"][sec(200):sec(300)] = 0.6
    st["black"][sec(500):sec(545)] = 0.5                        # credits ...
    st["motion"][sec(520):sec(524)] = 0.12                      # ... with a burst of animated graphics
    st["black"][sec(520):sec(524)] = 0.2                        # (a brighter shot between credit shots)
    st["black"][sec(560):sec(600)] = 1.0                        # black after the last scene
    sh = study.shots(st)
    flagged = [(round(s["start"] / 24), round(s["end"] / 24)) for s in sh if s["credits"]]
    assert flagged == [(500, 520), (520, 524), (524, 545)]


def test_opening_titles_are_credits():
    st = _st(frames=24 * 600, cuts=[24 * 8, 24 * 60, 24 * 66],
             words=[{"text": "a", "start": 2.0, "end": 7.0, "prob": 1}, {"text": "b", "start": 70, "end": 590, "prob": 1}])
    st["black"] = np.zeros(24 * 600, np.float32)
    for a, b in ((0, 8), (60, 66)):                 # a voice over black, then the main title on black
        st["black"][24 * a:24 * b] = 0.97
        st["motion"][24 * a:24 * b] = 0.0005
    sh = study.shots(st)
    assert [s["credits"] for s in sh] == [True, False, True, False]


def test_credits_without_black_share():
    """Studies from elsewhere may lack the black share: brightness stands in for it."""
    st = _st(frames=24 * 600, cuts=[24 * 500], words=[{"text": "a", "start": 0.0, "end": 499.0, "prob": 1}])
    st["bright"][24 * 500:] = 0.05
    assert [s["credits"] for s in study.shots(st)] == [False, True]


# ------------------------------------------------------------------------------- picking clips
def test_lively_window_finds_the_action():
    st = _st(frames=400, cuts=[100, 300])
    st["motion"][150:200] = 0.03                     # the lively part of shot 100-300
    x = study.lively_window(st, 100, 300, 24)
    assert 149 <= x and x + 24 <= 201                # (motion[i] is the change into frame i)


def test_lively_window_avoids_spikes_cuts_soft_and_edges():
    st = _st(frames=400, cuts=[100, 300], soft=[[230, 250]])
    st["motion"][100:300] = np.linspace(0.005, 0.04, 200)       # livelier towards the end ...
    st["motion"][280] = 0.4                                      # ... but a hidden cut sits at 280
    x = study.lively_window(st, 100, 300, 20, margin=3)
    assert x is not None and 103 <= x
    shown = set(range(x, x + 20))
    assert not shown & set(range(230, 251))
    assert not (x < 280 < x + 20)                                # the spike's jump is never inside
    assert study.lively_window(st, 100, 120, 20) is None         # too short with the margins
    assert study.lively_window(st, 0, 100, 96, margin=2) == 2


def test_lively_window_none_when_everything_flashes():
    st = _st(frames=200)
    st["motion"][::6] = 0.5                                      # a strobe
    assert study.lively_window(st, 0, 200, 30) is None


def test_safe_out():
    st = {"words": [{"text": "a", "start": 1.0, "end": 1.5, "prob": 1}, {"text": "b", "start": 1.5, "end": 1.8, "prob": 1},
                    {"text": "c", "start": 2.5, "end": 3.0, "prob": 1}, {"text": "d", "start": 3.0, "end": 4.5, "prob": 1}]}
    assert study.safe_out(st, 0.5) == 0.5                        # nobody speaking
    assert study.safe_out(st, 2.0) == 2.0                        # in a pause
    assert study.safe_out(st, 1.2) == 1.8                        # runs on to the pause after "b"
    assert study.safe_out(st, 2.7) == 3.0                        # pause too far: end of the word
    assert study.safe_out(st, 2.7, search=2.0) == 4.5
    assert study.safe_out({"words": []}, 7.0) == 7.0


def test_a_broken_picture_stops_the_listening(tmp_path, sound, monkeypatch):
    """No point listening for minutes when the picture cannot be read: the error comes at once."""
    gate = threading.Event()

    def slow(audio, language=None, model=None, threads=0, vad=False, heard=None):
        gate.wait(20)
        return [], "en", []

    monkeypatch.setattr(media, "transcribe", slow)
    film = tmp_path / "f.mov"
    _ffmpeg("-f", "lavfi", "-i", f"testsrc2=size={SIZE}:rate={FPS}:duration=2", "-i", str(sound),
            "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-c:a", "pcm_s16le", "-shortest", str(film))

    def broken(*a, **k):
        time.sleep(0.3)
        raise RuntimeError("bad picture")

    monkeypatch.setattr(study, "_decode", broken)
    began = time.monotonic()
    with pytest.raises(RuntimeError, match="bad picture"):
        study.study(film, tmp_path / "work")
    assert time.monotonic() - began < 5
    gate.set()


def test_the_listening_model_downloads_once_with_the_megabytes_shown(tmp_path, monkeypatch):
    import faster_whisper.utils as fw
    folder = tmp_path / "models--x--model"
    calls, notes = [], []

    def download(name, local_files_only=False, **kw):
        calls.append(local_files_only)
        if local_files_only:
            raise FileNotFoundError("not on this computer yet")
        folder.mkdir(parents=True, exist_ok=True)
        for i in range(3):                       # arrives in pieces while the note counts
            (folder / f"part{i}").write_bytes(b"x" * 2_000_000)
            time.sleep(0.6)
        return str(folder)

    monkeypatch.setattr(fw, "download_model", download)
    monkeypatch.setattr(study, "_hub_folder", lambda name: folder)
    monkeypatch.setitem(study.MODEL_MB, "test-model", 6)
    prog = study._Progress(lambda stage, frac, note: notes.append((frac, note)), "listen")
    assert study.fetch_model("test-model", prog, None) == str(folder)
    assert calls == [True, False]
    assert notes[0][1] == "Getting the listening model (first time only)"
    assert any("of 6 MB" in n for _, n in notes) and all(f <= 0.05 for f, _ in notes)

    # next time it is already there: handed straight back, no download
    calls.clear()
    monkeypatch.setattr(fw, "download_model", lambda name, local_files_only=False, **kw:
                        calls.append(local_files_only) or str(folder))
    assert study.fetch_model("test-model", prog, None) == str(folder) and calls == [True]
    assert study.fetch_model(str(folder), prog, None) == str(folder)      # a folder is used as it is


def test_no_internet_for_the_first_download_says_what_to_do(monkeypatch):
    import faster_whisper.utils as fw
    from toolkit.trailer import app as A

    def offline(name, local_files_only=False, **kw):
        raise ConnectionError("Max retries exceeded with url: huggingface.co")

    monkeypatch.setattr(fw, "download_model", offline)
    with pytest.raises(study.NeedsInternet) as e:
        study.fetch_model("large-v3-turbo", study._Progress(None, "listen"), None)
    words = A.friendly_error(e.value)
    assert "needs the internet once" in words and "Make trailers again" in words


def _credits_picture(lines=14, size=(640, 360)):
    """Credits over a soft picture: a gradient with a few blurred shapes, white names in rows."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    from toolkit.trailer import cards
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    base = (60 + 80 * xx / w + 30 * np.sin(yy / 40.0)).astype(np.uint8)
    im = Image.fromarray(base).filter(ImageFilter.GaussianBlur(3))
    d = ImageDraw.Draw(im)
    font = ImageFont.truetype(cards.font_path(), 13)
    for i in range(lines):
        d.text((330, 20 + i * 23), ["Directed by", "Pablo Vazquez", "Story", "Sam Lee", "Music",
                                     "Jan Morgenstern", "Animation"][i % 7], fill=245, font=font)
    return np.asarray(im)


def _texture(kind: str, size=(640, 360), seed=3):
    """Grass (thin bright blades everywhere) or a cobbled wall (rows of small highlights)."""
    rng = np.random.default_rng(seed)
    w, h = size
    g = np.full((h, w), 90.0)
    if kind == "grass":
        for _ in range(2500):
            x, y, n = rng.integers(0, w), rng.integers(0, h), rng.integers(6, 22)
            g[y:y + n, x] = 200
    else:
        for r in range(0, h, 12):
            off = 8 if (r // 12) % 2 else 0
            for c in range(off, w, 16):
                g[r + 2:r + 9, c + 2:c + 13] = 150 + rng.integers(0, 60)
    return g.astype(np.uint8)


def test_lettering_over_the_picture_is_seen_and_textures_are_not():
    pytest.importorskip("cv2")
    assert study.lettered(_credits_picture())
    assert not study.lettered(_credits_picture(lines=0))
    assert not study.lettered(_texture("grass"))
    assert not study.lettered(_texture("cobbles"))


def test_listening_shows_how_far_it_has_got(sound, monkeypatch):
    """The bar follows Whisper through the sound (minutes heard of the film's), not a guess."""
    gate = threading.Event()

    def stepwise(audio, language=None, model=None, threads=0, vad=False, heard=None):
        heard(4.0)
        gate.wait(5)
        return list(WORDS), "en", []

    monkeypatch.setattr(media, "transcribe", stepwise)
    seen = []

    def progress(stage, frac, note):
        seen.append((frac, note))
        if frac > 0.3:
            gate.set()

    study.listen(sound, progress=progress)
    assert any("(0 of 1 minutes)" in n and 0.3 < f < 0.5 for f, n in seen), seen
