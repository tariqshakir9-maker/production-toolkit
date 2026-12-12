"""Beat tracking and finding steady music in a film soundtrack (toolkit/trailer/beats.py).

Synthetic sounds stand in for music, noise and speech; the last tests use the film Tears of Steel when its
sound is on this computer (in /tmp/trailer, as the trailer work left it) and are skipped otherwise.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest

from toolkit.trailer import beats

SR = 16000
MIX = Path("/tmp/trailer/src/mix.aif")           # Tears of Steel, the film's own stereo mix (48 kHz, 734 s)
BED = Path("/tmp/trailer/bed_beats.json")        # librosa's beats for its closing music (absolute seconds)


# ---------------------------------------------------------------- made-up sounds

def _hit(kind: str, sr: int, rng: np.random.Generator) -> np.ndarray:
    """One drum-like sound: a bright click, a kick (low thump falling in pitch) or a snare (noisy crack)."""
    if kind == "click":
        t = np.arange(int(0.03 * sr)) / sr
        return (np.sin(2 * np.pi * 1500 * t) + 0.5 * rng.standard_normal(len(t))) * np.exp(-t / 0.006)
    if kind == "kick":
        t = np.arange(int(0.25 * sr)) / sr
        return np.sin(2 * np.pi * np.cumsum(50 + 100 * np.exp(-t / 0.03)) / sr) * np.exp(-t / 0.12)
    if kind == "snare":
        t = np.arange(int(0.15 * sr)) / sr
        return (0.6 * rng.standard_normal(len(t)) + 0.4 * np.sin(2 * np.pi * 190 * t)) * np.exp(-t / 0.05)
    t = np.arange(int(0.05 * sr)) / sr                                           # hi-hat
    return 0.3 * np.diff(np.concatenate([[0.0], rng.standard_normal(len(t))])) * np.exp(-t / 0.015)


def _place(y: np.ndarray, sr: int, times, sound: np.ndarray, gain: float = 1.0) -> None:
    for t in times:
        i = int(round(t * sr))
        if 0 <= i < len(y):
            n = min(len(sound), len(y) - i)
            y[i:i + n] += gain * sound[:n]


def _drums(seconds: float, bpm: float, sr: int = SR, *, kind: str = "click", start: float = 0.0,
           noise: float = 0.02, accent: int | None = None, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """(sound, true beat times): one hit per beat over a little noise; `accent` makes beat n of 4 louder.
    kind "rock" is kick on 1 and 3, snare on 2 and 4, hi-hat on every half beat."""
    rng = np.random.default_rng(seed)
    y = noise * rng.standard_normal(int(seconds * sr))
    times = np.arange(start, seconds, 60.0 / bpm)
    if kind == "rock":
        _place(y, sr, times[0::2], _hit("kick", sr, rng))
        _place(y, sr, times[1::2], _hit("snare", sr, rng), 0.8)
        _place(y, sr, np.arange(start, seconds, 30.0 / bpm), _hit("hat", sr, rng), 0.6)
    else:
        sound = _hit(kind, sr, rng)
        for n, t in enumerate(times):
            _place(y, sr, [t], sound, 2.5 if accent is not None and n % 4 == accent else 1.0)
    return y.astype(np.float32), times


def _speech_like(seconds: float, sr: int = SR, seed: int = 1) -> np.ndarray:
    """Bursts of filtered noise at syllable rates, irregular in length and spacing, with pauses between
    phrases: what dialogue looks like to an onset detector."""
    rng = np.random.default_rng(seed)
    y = np.zeros(int(seconds * sr))
    t = 0.0
    while t < seconds - 0.5:
        n, i = int(rng.uniform(0.08, 0.28) * sr), int(t * sr)
        width = int(rng.integers(2, 12))
        burst = np.convolve(rng.standard_normal(n), np.ones(width) / width, mode="same")
        y[i:i + n] += rng.uniform(0.2, 1.0) * burst * np.sin(np.pi * np.arange(n) / n) ** 0.7
        t += n / sr + rng.uniform(0.02, 0.15) + (rng.uniform(0.3, 1.0) if rng.random() < 0.12 else 0.0)
    return (0.3 * y).astype(np.float32)


def _pink(seconds: float, sr: int = SR, seed: int = 2) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    spectrum = np.fft.rfft(rng.standard_normal(n))
    spectrum /= np.sqrt(np.maximum(np.arange(len(spectrum)), 1))
    y = np.fft.irfft(spectrum, n)
    return (0.1 * y / y.std()).astype(np.float32)


def _nearest(found, truth) -> np.ndarray:
    """How far each found time is from the nearest true one, in seconds."""
    found, truth = np.asarray(found, dtype=float), np.asarray(truth, dtype=float)
    return np.abs(found[:, None] - truth[None, :]).min(axis=1)


# ---------------------------------------------------------------- the beat tracker

def test_click_track_at_120_bpm():
    y, truth = _drums(40, 120, start=0.37)
    found = beats.track(y, SR)
    assert abs(found["bpm"] - 120.0) / 120.0 < 0.01
    assert found["confidence"] > 0.7
    assert len(found["beats"]) >= len(truth) - 2
    assert _nearest(found["beats"], truth).max() < 0.015            # every beat within 15 ms
    assert set(found["downbeats"]) <= set(found["beats"])


@pytest.mark.parametrize("bpm", [90.0, 150.0])
@pytest.mark.parametrize("kind", ["kick", "rock"])
def test_tempo_has_no_octave_error(bpm, kind):
    y, truth = _drums(30, bpm, kind=kind, start=0.21, seed=int(bpm))
    found = beats.track(y, SR)
    assert abs(found["bpm"] - bpm) / bpm < 0.01
    assert np.median(_nearest(found["beats"], truth)) < 0.015
    env, fps = beats.onset_envelope(y, SR, hop=160)
    bpm_found, confidence = beats.estimate_tempo(env, fps)
    assert abs(bpm_found - bpm) / bpm < 0.01 and confidence > 0.5


def test_any_sample_rate_stereo_and_whole_numbers():
    y, truth = _drums(20, 128, sr=44100, kind="rock", start=0.1, seed=4)
    stereo = np.stack([y, 0.5 * y], axis=1)                          # (samples, 2), as soundfile reads it
    as_int = (np.clip(stereo, -1, 1) * 32767).astype(np.int16)
    for sound in (stereo, stereo.T, as_int):
        found = beats.track(sound, 44100)
        assert abs(found["bpm"] - 128.0) < 0.5
        assert np.median(_nearest(found["beats"], truth)) < 0.015


def test_forced_tempo_and_envelope_shape():
    y, truth = _drums(20, 100, kind="kick", start=0.4)
    env, fps = beats.onset_envelope(y, SR)                         # default hop of 512 samples
    assert fps == pytest.approx(SR / 512) and len(env) == 1 + len(y) // 512
    assert env.min() >= 0.0 and env.std() == pytest.approx(1.0)
    found = beats.track(y, SR, bpm=100.0)
    assert found["bpm"] == 100.0 and np.median(_nearest(found["beats"], truth)) < 0.015


def test_silence_and_too_little_sound():
    for sound in (np.zeros(10 * SR, np.float32), np.zeros(0, np.float32), np.ones(SR // 2, np.float32)):
        assert beats.track(sound, SR) == {"bpm": 0.0, "beats": [], "confidence": 0.0, "downbeats": []}
        assert beats.steady_music(sound, SR) == []
    assert beats.estimate_tempo(np.zeros(1000), 100.0)[1] == 0.0
    assert beats.bars([0.5, 1.0], np.ones(300), 100.0) == []


@pytest.mark.parametrize("accent", [0, 1, 2, 3])
def test_downbeats_follow_the_accented_beat(accent):
    y, truth = _drums(30, 110, kind="click", start=0.31, accent=accent, seed=accent)
    found = beats.track(y, SR)
    assert len(found["downbeats"]) >= 10
    assert _nearest(found["downbeats"], truth[accent::4]).max() < 0.02


@pytest.mark.parametrize("one", [1, 3])
def test_downbeats_follow_the_kick_drum(one):
    """Kick on the first beat, equally loud clicks on the others: only the bass tells where the bar starts."""
    rng = np.random.default_rng(one)
    y = 0.01 * rng.standard_normal(30 * SR)
    times = np.arange(0.4, 30, 0.6)
    for n, t in enumerate(times):
        _place(y, SR, [t], _hit("kick" if n % 4 == one else "click", SR, rng), 1.0 if n % 4 == one else 0.8)
    found = beats.track(y.astype(np.float32), SR)
    assert _nearest(found["downbeats"], times[one::4]).max() < 0.02


def test_matches_librosa_on_a_drum_track():
    """librosa (if installed) finds the same beats, a steady 20-40 ms later (it puts a beat part-way into the
    hit), and calls this 120 BPM track 117.45 BPM (its tempo steps are that coarse)."""
    librosa = pytest.importorskip("librosa")
    y, truth = _drums(30, 120, sr=22050, kind="rock", start=0.37, seed=7)
    ours = np.array(beats.track(y, 22050)["beats"])
    _tempo, theirs = librosa.beat.beat_track(y=y, sr=22050, units="time")
    shift = np.median([theirs[np.argmin(np.abs(theirs - t))] - t for t in ours])
    assert abs(shift) < 0.06
    assert np.mean(_nearest(ours + shift, theirs) < 0.03) > 0.9
    assert np.median(_nearest(ours, truth)) < np.median(_nearest(theirs, truth))


# ---------------------------------------------------------------- finding music in a soundtrack

def test_noise_and_speech_are_not_music():
    rng = np.random.default_rng(5)
    sounds = [(0.1 * rng.standard_normal(90 * SR)).astype(np.float32), _pink(90)]
    sounds += [_speech_like(90, seed=seed) for seed in range(3)]
    for sound in sounds:
        assert beats.steady_music(sound, SR) == []
        assert beats.estimate_tempo(*beats.onset_envelope(sound, SR, hop=160))[1] < 0.2
        assert beats.track(sound, SR)["confidence"] < 0.2


def test_music_inside_three_minutes_of_noise_and_silence():
    rng = np.random.default_rng(6)
    film = (0.05 * rng.standard_normal(180 * SR)).astype(np.float32)
    film[40 * SR:70 * SR] = _speech_like(30, seed=8)                 # talking
    film[70 * SR:85 * SR] = 0.0                                      # dead silence
    music, truth = _drums(40, 120, kind="kick", noise=0.0, seed=3)
    film[100 * SR:140 * SR] += 0.5 * music
    found = beats.steady_music(film, SR)
    assert len(found) == 1
    stretch = found[0]
    assert abs(stretch["start"] - 100.0) < 2.0 and abs(stretch["end"] - 140.0) < 2.0
    assert abs(stretch["bpm"] - 120.0) < 1.0 and stretch["steadiness"] > 0.5
    assert stretch["loudness_db"] < 0.0
    assert _nearest(stretch["beats"], truth + 100.0).max() < 0.015
    assert set(stretch["downbeats"]) <= set(stretch["beats"])


def test_tempo_change_makes_two_stretches():
    first, truth_a = _drums(30, 100, kind="rock", seed=1)
    second, truth_b = _drums(30, 130, kind="rock", seed=2)
    found = beats.steady_music(np.concatenate([first, second]), SR)
    assert len(found) == 2
    slow, fast = sorted(found, key=lambda s: s["start"])
    assert abs(slow["bpm"] - 100.0) < 1.0 and abs(fast["bpm"] - 130.0) < 1.3
    assert abs(slow["end"] - 30.0) < 2.0 and abs(fast["start"] - 30.0) < 2.0
    assert slow["start"] < 2.0 and fast["end"] > 58.0
    assert _nearest(fast["beats"], truth_b + 30.0).max() < 0.02          # no beat of the old tempo left in


def test_one_huge_hit_does_not_break_the_music():
    """A gunshot over the music (or sound starting after dead silence) must not split it or bend the beat."""
    y, truth = _drums(40, 120, kind="click", noise=0.01, accent=2, seed=9)
    rng = np.random.default_rng(9)
    _place(y, SR, [20.23], 20.0 * rng.standard_normal(int(0.05 * SR)))         # between two beats
    _place(y, SR, [truth[40]], 20.0 * rng.standard_normal(int(0.05 * SR)))     # on a beat that is not the first
    found = beats.steady_music(y, SR)
    assert len(found) == 1 and found[0]["end"] - found[0]["start"] > 36.0
    assert _nearest(found[0]["beats"], truth).max() < 0.015
    assert _nearest(found[0]["downbeats"], truth[2::4]).max() < 0.015
    assert _nearest(beats.track(y, SR)["downbeats"], truth[2::4]).max() < 0.015
    music, truth = _drums(40, 120, kind="kick", noise=0.02, seed=3)
    found = beats.steady_music(np.concatenate([np.zeros(10 * SR, np.float32), music]), SR)
    assert len(found) == 1 and abs(found[0]["start"] - 10.0) < 0.1
    assert found[0]["steadiness"] > 0.85                              # 0.71 if the first onset is left huge


def test_whole_film_length_is_quick():
    rng = np.random.default_rng(10)
    film = (0.05 * rng.standard_normal(300 * SR)).astype(np.float32)
    started = time.perf_counter()
    assert beats.steady_music(film, SR) == []
    assert time.perf_counter() - started < 10.0                      # about 0.6 s here; a 2-hour film ~12 s


# ---------------------------------------------------------------- real film: Tears of Steel

def _read(start: float | None = None, seconds: float | None = None) -> tuple[np.ndarray, int]:
    soundfile = pytest.importorskip("soundfile")
    with soundfile.SoundFile(str(MIX)) as f:
        sr = f.samplerate
        if start is not None:
            f.seek(int(start * sr))
        return f.read(-1 if seconds is None else int(seconds * sr), dtype="float32"), sr


@pytest.mark.skipif(not (MIX.exists() and BED.exists()), reason="Tears of Steel sound not on this computer")
def test_tears_of_steel_closing_music_beats():
    """The closing music (from 568 s) has no steady pulse until about 588 s (no band of it repeats at any
    tempo), then a steady 120.0 BPM beat.

    librosa's own tempo for it, 117.45, is the nearest of its coarse tempo steps (one step is 23 ms of beat
    length); a straight line through librosa's own beats from 590 to 620 s gives 120.0, as we do. Our beats
    land about 40 ms before librosa's, by design (see test_matches_librosa_on_a_drum_track), so beats are
    compared after taking that steady difference away, over the part with a beat.
    """
    y, sr = _read(566.0, 56.0)
    found = beats.track(y, sr)
    assert 116.5 <= found["bpm"] <= 120.5
    ours = np.array(found["beats"]) + 566.0
    theirs = np.array(json.loads(BED.read_text())["beats"])
    steady = ours[(ours >= 588.0) & (ours <= 621.0)]
    assert len(steady) >= 60
    gaps = np.array([theirs[np.argmin(np.abs(theirs - t))] - t for t in steady])
    shift = float(np.median(gaps))
    assert 0.0 <= shift <= 0.06
    assert np.mean(np.abs(gaps - shift) <= 0.03) >= 0.9
    line = np.polyfit(np.round((steady - steady[0]) / 0.5), steady, 1)
    assert abs(60.0 / line[0] - 120.0) < 0.2                          # the beats keep a steady 120


@pytest.mark.skipif(not MIX.exists(), reason="Tears of Steel sound not on this computer")
def test_tears_of_steel_whole_film_finds_the_closing_music(capsys):
    y, sr = _read()
    mono = y.mean(axis=1)
    del y
    film = mono[:len(mono) // 3 * 3].reshape(-1, 3).mean(axis=1)    # 48 kHz to 16 kHz, simply
    started = time.perf_counter()
    found = beats.steady_music(film, 16000)
    took = time.perf_counter() - started
    with capsys.disabled():
        print(f"\nsteady_music on the whole film ({len(film) / 16000:.0f} s): {took:.1f} s")
        for s in found:
            print(f"  {s['start']:7.2f}-{s['end']:7.2f} s  {s['bpm']:6.2f} BPM  steadiness {s['steadiness']:.2f}"
                  f"  {s['loudness_db']:6.1f} dB  {len(s['beats'])} beats")
    assert took < 30.0
    best = [s for s in found[:2] if s["start"] < 615.0 and s["end"] > 570.0]
    assert best, found
    assert abs(best[0]["bpm"] - 120.0) < 1.0
    assert all(s["end"] - s["start"] >= 20.0 for s in found)
