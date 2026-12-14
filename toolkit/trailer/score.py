"""Cutline's own score, for a film with no steady music in it (and no track from the user).

A cut with no music under it falls flat, however good the pictures. Rather than leave it silent, Cutline writes
a theatrical trailer score for the cut itself, played by a real recorded orchestra (toolkit/trailer/orchestra:
string section, French horns, brass, trombones, choir, grand piano, timpani, taiko, bass drum and cymbals, every
note free to use, see its LICENSE.txt) with a little synthesised weight beneath it, the hybrid sound of modern
trailers. It is written in three acts and a title, the way trailer music is:

  the world      a soft grand piano alone, then low strings on a slow minor progression, a soft timpani on the
                 chord changes, a dark synth bed far beneath
  the trouble    the strings start to drive (short notes on every eighth), high strings tremble and swell, the
                 horns take the tune, timpani on the bars and taiko joining, a cymbal swelling into...
  the rush       everything: sixteenths in the strings, the brass on the tune, trombones and bass drum hitting a
                 3-3-2 rhythm, the choir high above, taiko on every beat; the last two bars climb to the dominant
                 and the music stops dead where the cut goes to black
  the title      the whole orchestra on the home chord with timpani, bass drum and cymbal, ringing out in the hall

Everything sits on the cut's own grid (the beat the cut was laid on), so the drums land with the pictures and the
chords change on the bars. The progression is chosen by the film's title, so two films do not share a score. It
comes back as stereo float32 at 48 kHz, peaking at 0 dBFS, the length of the whole cut; the mixer sets its level.
"""
from __future__ import annotations

import json
import subprocess
import zlib
from pathlib import Path

import numpy as np

from . import sfx

SR = sfx.SR
ROOT = 73.42                     # D: the key of the score, and so the key the sound design is tuned to
KEY = "D minor"
ORCHESTRA = Path(__file__).with_name("orchestra")

# each chord: its bass, the bass an octave up, the middle of the chord and the top of it (MIDI notes; 60 is middle C)
CHORDS = {
    "Dm": (38, 50, (50, 53, 57), (69, 74, 77)),
    "Bb": (34, 46, (50, 53, 58), (70, 74, 77)),
    "F": (41, 53, (48, 53, 57), (69, 72, 77)),
    "C": (36, 48, (48, 52, 55), (67, 72, 76)),
    "Gm": (43, 55, (50, 55, 58), (70, 74, 79)),
    "A": (33, 45, (49, 52, 57), (69, 73, 76)),
}
PROGRESSIONS = (("Dm", "Bb", "F", "C"), ("Dm", "Bb", "Gm", "A"), ("Dm", "Gm", "Bb", "A"), ("Dm", "F", "Bb", "C"))
CLIMB = ("Bb", "A")              # the last two bars before the stop: up to the dominant, left hanging over the black
TUNE = {                         # the horns' and the brass's line over each chord: (beat of the bar, beats long, note)
    "Dm": ((0, 3, 62), (3, 1, 57)),
    "Bb": ((0, 4, 58),),
    "F": ((0, 2, 60), (2, 2, 65)),
    "C": ((0, 4, 64),),
    "Gm": ((0, 2, 62), (2, 2, 67)),
    "A": ((0, 2, 64), (2, 2, 61)),
}
OSTINATO = (0, 0, 12, 0, 0, 7, 0, 12)     # the strings' driving figure over a bar of eighths (semitones over the bass)
ARPEGGIO = (0, 1, 2, 1)                    # the piano's figure over the top of each chord, a note a beat
ACCENTS = (0.0, 1.5, 3.0)                  # 3-3-2: where the trombones and the bass drum hit in a bar (beats)

# instrument: (release in seconds or None to let it ring, reverb send, pan from -1 left to 1 right, onset lead used)
VOICES = {
    "strings": (0.45, 0.40, 0.0, False),
    "tremolo": (0.40, 0.40, -0.25, False),
    "spiccato": (None, 0.22, 0.12, True),
    "horns": (0.35, 0.50, -0.4, False),
    "brass": (0.30, 0.38, 0.15, False),
    "trombones": (0.10, 0.32, 0.35, True),
    "choir": (0.70, 0.60, 0.0, False),
    "piano": (None, 0.60, 0.0, True),
    "timpani": (None, 0.35, -0.12, True),
    "taiko": (None, 0.28, 0.0, True),
    "bassdrum": (None, 0.38, 0.05, True),
    "cymbal": (None, 0.32, 0.3, True),
    "revcymbal": (None, 0.25, -0.2, False),
}
HALL = 0.9                       # how loud the hall is against what goes into it
SYNTH = {"drone": 0.018, "pulse": 0.022, "ticks": 0.007, "drums": 0.028}    # the synthesised layers (RMS over the body)


def _times(plan: dict) -> dict | None:
    """When each act starts, in seconds of the cut."""
    fps = float(plan["fps"])
    body = [e for e in plan["events"] if e.get("beat") is not None]
    if not body or not plan.get("body_beats"):
        return None
    t0 = body[0]["rec"] / fps
    period = 60.0 / float(plan.get("bpm") or 120.0)
    stop = t0 + int(plan["body_beats"]) * period
    fast = next((e for e in body if e.get("role") in ("rush", "shout")), None)
    spoken = next((e for e in body if e.get("role") == "bite"), None)
    title = next((e for e in plan["events"] if e["type"] == "card" and e.get("kind") == "title"), None)
    return {"t0": t0, "period": period, "stop": stop,
            "fast": fast["rec"] / fps if fast else t0 + 0.65 * (stop - t0),
            "mid": spoken["rec"] / fps if spoken else t0 + 0.35 * (stop - t0),
            "title": title["rec"] / fps if title else None, "end": plan["total"] / fps}


# ------------------------------------------------------------------ the music, as notes
def _bars(a: int, b: int) -> list[tuple[int, int]]:
    """Bars of four beats from beat a to beat b; a last shorter bar if it does not divide."""
    return [(s, min(4, b - s)) for s in range(a, b, 4)]


def _sections(tm: dict, beats: int) -> tuple[int, int]:
    """The beats where the trouble and the rush start: the rush where the cut's fast part starts; the trouble at the
    first spoken bite, or a third of the way in, on a bar line."""
    p, t0 = tm["period"], tm["t0"]
    fast = max(0, min(beats, int(round((tm["fast"] - t0) / p))))
    mid = int(round((tm["mid"] - t0) / p))
    mid = 4 * int(round(mid / 4)) if mid % 4 else mid
    return max(0, min(fast, mid)), fast


def compose(tm: dict, beats: int, seed: int = 0) -> tuple[list[dict], list[dict]]:
    """The score as notes: (body notes, title notes). Each note: instrument, MIDI key, velocity, start (s), held for
    (s; None lets it ring), gain, and a swell (gain at its start and at its end) if it changes over the note."""
    p, t0 = tm["period"], tm["t0"]
    prog = PROGRESSIONS[seed % len(PROGRESSIONS)]
    mid, fast = _sections(tm, beats)
    rng = np.random.default_rng(seed)
    notes: list[dict] = []

    def add(inst, key, at, dur=None, gain=1.0, vel=100, swell=None, out=notes):
        out.append({"inst": inst, "key": int(key), "vel": int(vel), "at": float(at), "dur": dur, "gain": float(gain),
                    "swell": swell})

    def at(beat: float) -> float:
        return t0 + beat * p

    # which chord each bar is on: two bars a chord in the first act at a quick tempo, one a chord after; the rush
    # ends on the climb (VI then V), the dominant left hanging over the black
    bars = [(s, n, 0) for s, n in _bars(0, mid)] + [(s, n, 1) for s, n in _bars(mid, fast)] + \
           [(s, n, 2) for s, n in _bars(fast, beats)]
    slow = p * 4 < 3.0
    chords, k, held = [], 0, 0
    for s, n, act in bars:
        chords.append(prog[k % len(prog)])
        held += 1
        if act > 0 or not slow or held >= 2:
            k, held = k + 1, 0
    rush = [i for i, b in enumerate(bars) if b[2] == 2]
    last = rush[-len(CLIMB):]
    for i, name in zip(last, CLIMB[len(CLIMB) - len(last):]):
        chords[i] = name

    first_strings = 1 if mid >= 12 else 0       # the piano is alone for the first bar when there is room
    prev = None
    for i, ((s, n, act), name) in enumerate(zip(bars, chords)):
        bass, low, mid3, top3 = CHORDS[name]
        start, length = at(s), n * p
        change = (name, act) != prev
        prog_in_act = 0.0
        if act == 1 and fast > mid:
            prog_in_act = (s - mid) / max(1, fast - mid)
        elif act == 2 and beats > fast:
            prog_in_act = (s - fast) / max(1, beats - fast)
        # how long this chord lasts from here (strings and choir hold across bars of the same chord)
        j = i
        while j + 1 < len(bars) and chords[j + 1] == name and bars[j + 1][2] == act:
            j += 1
        chord_len = at(bars[j][0] + bars[j][1]) - start

        # ---- long strings: low bass and the middle of the chord from the second bar of the world; the top
        # (violins) in the rush
        if change and i >= first_strings:
            g = (0.18, 0.22, 0.25)[act] * (0.75 if i == first_strings and act == 0 else 1.0)
            sw = (0.0, 1.0) if i == first_strings and act == 0 else None
            for key in mid3:
                add("strings", key, start - 0.06, chord_len + 0.06, g, swell=sw)
            add("strings", bass, start - 0.06, chord_len + 0.06, g * 1.25, swell=sw)
            if act >= 1:
                add("strings", low, start - 0.06, chord_len + 0.06, g, swell=sw)
            if act == 2:
                for key in top3:
                    add("strings", key, start - 0.06, chord_len + 0.06, 0.2)

        # ---- the world: the piano's figure over the top of the chord, a low octave on each change
        if act == 0 or (act == 1 and prog_in_act < 0.5):
            pg = 0.5 if act == 0 else 0.32
            for b in range(n):
                key = top3[ARPEGGIO[(s + b) % 4]]
                add("piano", key, at(s + b), None, pg * (0.9 + 0.2 * rng.random()), vel=56)
            if change:
                add("piano", bass, start, None, pg * 1.1, vel=90)
                if name == "Dm":
                    add("piano", 26, start, None, pg * 0.8, vel=90)
        # a soft timpani on each chord change after the first in the world; a full one on every bar later
        if act == 0 and change and i > 0:
            add("timpani", bass, start, None, 0.35, vel=70)
        elif act >= 1 and change:
            add("timpani", bass, start, None, 0.55 + 0.2 * act, vel=124)

        # ---- the trouble: tremolo swelling over each chord, the strings driving, the horns on the tune
        if act == 1:
            if change:
                for key in top3:
                    add("tremolo", key, start - 0.04, chord_len + 0.04, 0.28, swell=(0.25, 1.0))
            for key_t in TUNE[name]:
                b0, bl, key = key_t
                if b0 < n:
                    add("horns", key, at(s + b0), min(bl, n - b0) * p, 0.27 + 0.1 * prog_in_act, vel=80)
        if act >= 1:
            soft = act == 1 and prog_in_act < 0.4
            vel = 72 if soft else 116
            base = (1.2 if soft else 0.6 + 0.15 * prog_in_act) if act == 1 else 0.72
            for e in range(2 * n):
                semis = OSTINATO[e % len(OSTINATO)]
                acc = 1.15 if e % 2 == 0 else 0.85
                add("spiccato", bass + semis, at(s + e / 2), None, base * acc * (0.94 + 0.12 * rng.random()), vel=vel)
                if act == 2:          # sixteenths in the rush, and the violins on the top of the chord an octave up
                    add("spiccato", bass + semis + 12, at(s + e / 2 + 0.25), None, base * 0.6, vel=vel)
                    add("spiccato", top3[ARPEGGIO[e % 4]], at(s + e / 2), None, 0.3 * acc, vel=vel)

        # ---- drums: taiko on the bars and halves in the second half of the trouble, every beat in the rush
        if act == 1 and prog_in_act >= 0.5:
            for b in (0, 2):
                if b < n:
                    add("taiko", 55 if b == 0 else 60, at(s + b), None, 0.75 if b == 0 else 0.55, vel=127 if b == 0 else 96)
        if act == 2:
            for b in range(n):
                add("taiko", 52 if b % 2 == 0 else 60, at(s + b), None, 0.9 if b % 2 == 0 else 0.65,
                    vel=127 if b % 2 == 0 else 96)
            for a in ACCENTS:
                if a < n:
                    add("bassdrum", 35, at(s + a), None, 0.6 if a == 0 else 0.45, vel=127)
                    add("trombones", low, at(s + a), p * (0.75 if a < 3 else 0.6), 0.6 if a == 0 else 0.5, vel=124)
            for key_t in TUNE[name]:
                b0, bl, key = key_t
                if b0 < n:
                    add("brass", key, at(s + b0), min(bl, n - b0) * p, 0.68, vel=124)
                    add("horns", key, at(s + b0), min(bl, n - b0) * p, 0.3, vel=80)
            if change:
                for key in top3:
                    add("choir", key, start - 0.05, chord_len + 0.05, 0.19)
                for key in mid3:
                    add("choir", key, start - 0.05, chord_len + 0.05, 0.1)
            if change and (i == rush[0] or (i - rush[0]) % 2 == 0):
                add("cymbal", 49, start, None, 0.32, vel=124)
        prev = (name, act)

    # ---- into the rush and into the stop: a reversed cymbal sucking in, a timpani roll climbing
    end_body = at(beats)
    for target, room in ((at(fast), fast - mid), (end_body, beats - fast)):
        if room >= 4 and target > t0 + 2 * p:
            add("revcymbal", 60, target - 3.0, None, 0.5, vel=110)
            roll = min(2 * p, 1.2)
            m = int(roll / (p / 4))
            for r in range(m):
                add("timpani", 38, target - roll + r * p / 4, None, 0.18 + 0.5 * (r / max(1, m - 1)) ** 1.5, vel=124)
                if target == end_body:              # the taiko join the last climb, sixteenths, louder and louder
                    add("taiko", 60, target - roll + r * p / 4, None, 0.25 + 0.55 * (r / max(1, m - 1)) ** 1.5,
                        vel=127 if r % 2 == 0 else 96)

    # ---- the title: the whole orchestra on the home chord
    title: list[dict] = []
    if tm["title"] is not None and tm["end"] > tm["title"]:
        t, length = tm["title"], tm["end"] - tm["title"]
        hold = max(0.5, 0.55 * length)
        for key in (38, 50, 57, 62, 69, 74):
            add("strings", key, t, hold, 0.3, out=title)
        for key in (50, 53, 57):
            add("brass", key, t, hold * 0.8, 0.45, vel=124, out=title)
        add("trombones", 50, t, hold * 0.8, 0.6, vel=124, out=title)
        add("horns", 62, t, hold * 0.8, 0.4, vel=80, out=title)
        for key in (62, 69, 74, 77):
            add("choir", key, t, hold, 0.28, out=title)
        add("timpani", 38, t, None, 0.9, vel=124, out=title)
        add("bassdrum", 35, t, None, 0.8, vel=127, out=title)
        add("cymbal", 57, t, None, 0.4, vel=124, out=title)
        add("piano", 26, t, None, 0.6, vel=90, out=title)
        add("piano", 38, t, None, 0.5, vel=90, out=title)
    return notes, title


# ------------------------------------------------------------------ the orchestra
def _slots(path: Path, wanted: list[int], slot: int) -> dict[int, np.ndarray]:
    """The notes in the given slots of one instrument's file, each read on its own (a seek, not the whole file)."""
    try:
        import av
    except ImportError:                                  # no PyAV: read the whole file with ffmpeg instead
        whole = _decode(path)
        return {s: np.array(whole[s * slot:(s + 1) * slot], dtype=np.float32) for s in wanted}
    got = {}
    try:
        with av.open(str(path)) as c:
            st = c.streams.audio[0]
            tb = float(st.time_base)
            for s in sorted(set(wanted)):
                a, b = s * slot, (s + 1) * slot
                out = np.zeros((slot, 2), dtype=np.float32)
                c.seek(int(max(0, a - int(0.12 * SR)) / SR / tb), stream=st, backward=True, any_frame=False)
                for fr in c.decode(st):
                    start = int(round(fr.pts * tb * SR))
                    if start >= b:
                        break
                    x = fr.to_ndarray().astype(np.float32, copy=False)
                    if x.ndim == 1:
                        x = x[None, :]
                    if x.shape[0] == 1:
                        x = np.repeat(x, 2, axis=0)
                    lo, hi = max(a, start), min(b, start + x.shape[1])
                    if hi > lo:
                        out[lo - a:hi - a] = x[:2, lo - start:hi - start].T
                got[s] = out
    except (OSError, ValueError, av.error.FFmpegError) as e:
        raise RuntimeError(f"Cutline's orchestra could not be read ({path.name}: {e}); reinstalling Cutline puts it back")
    return got


def _decode(path: Path) -> np.ndarray:
    from .cut import _nw
    out = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-ac", "2", "-ar", str(SR),
                          "-f", "f32le", "-"], capture_output=True, **_nw())
    if out.returncode != 0 or not out.stdout:
        raise RuntimeError(f"Cutline's orchestra could not be read ({path.name}); reinstalling Cutline puts it back")
    return np.frombuffer(out.stdout[: len(out.stdout) // 8 * 8], dtype=np.float32).reshape(-1, 2)


def _index() -> dict:
    path = ORCHESTRA / "orchestra.json"
    if not path.is_file():
        raise RuntimeError("Cutline's orchestra is missing; reinstalling Cutline puts it back")
    return json.loads(path.read_text(encoding="utf-8"))


def _shift(x: np.ndarray, semitones: float) -> np.ndarray:
    """A note played higher or lower by reading it faster or slower (only for a note the orchestra lacks)."""
    if not semitones:
        return x
    r = 2 ** (semitones / 12)
    pos = np.arange(0, len(x) - 1, r)
    return np.stack([np.interp(pos, np.arange(len(x)), x[:, c]) for c in range(2)], axis=1).astype(np.float32)


def _onset(x: np.ndarray) -> int:
    """Where a note's attack is heard (20 dB under its loudest moment early on), so it can be placed on the beat."""
    m = np.abs(x[: int(0.4 * SR)]).max(axis=1)
    if not len(m) or m.max() <= 0:
        return 0
    return int(min(np.argmax(m >= 0.1 * m.max()), int(0.08 * SR)))


def _bank(notes: list[dict]) -> dict:
    """The recorded notes the score uses: {instrument: {(key, velocity): (stereo samples, onset)}}. A note the
    orchestra lacks is the nearest one it has, played higher or lower."""
    index = _index()
    bank: dict = {}
    for inst in sorted({n["inst"] for n in notes}):
        info = index["instruments"][inst]
        slot = int(round(info["slot"] * SR))
        have = [tuple(n) for n in info["notes"]]
        keys = {k for k, _ in have}
        pick = {}
        for key, vel in {(n["key"], n["vel"]) for n in notes if n["inst"] == inst}:
            kk = min(keys, key=lambda k: (abs(k - key), k))
            vv = min({v for k, v in have if k == kk}, key=lambda v: abs(v - vel))
            pick[(key, vel)] = (have.index((kk, vv)), key - kk)
        raw = _slots(ORCHESTRA / info["file"], [i for i, _ in pick.values()], slot)
        bank[inst] = {}
        for want, (i, shift) in pick.items():
            seg = raw[i]
            loud = np.flatnonzero(np.abs(seg).max(axis=1) > 1e-4)
            seg = _shift(np.array(seg[: (loud[-1] + 1) if len(loud) else 0], dtype=np.float32), shift)
            bank[inst][want] = (seg, _onset(seg))
    return bank


def _loop(x: np.ndarray, n: int) -> np.ndarray:
    """A long note held longer than its recording: its steady middle again and again, crossfaded."""
    a, b, c = int(2.0 * SR), len(x) - int(0.2 * SR), int(0.4 * SR)
    if b - a <= 2 * c:
        return np.concatenate([x, np.zeros((n - len(x), 2), np.float32)])
    out = x[:b]
    w = np.sin(np.linspace(0, np.pi / 2, c, dtype=np.float32))[:, None]
    while len(out) < n:
        out = np.concatenate([out[:-c], out[-c:] * w[::-1] + x[a:a + c] * w, x[a + c:b]])
    return out[:n]


def _held(x: np.ndarray, seconds: float, release: float) -> np.ndarray:
    """A long note held `seconds`, then let go over `release` seconds."""
    n, r = int(seconds * SR), max(1, int(release * SR))
    y = _loop(x, n + r) if n + r > len(x) else x[:n + r].copy()
    if len(y) > n:
        tail = np.exp(-np.linspace(0, 5.0, len(y) - n, dtype=np.float32))
        tail[-min(len(tail), int(0.004 * SR)):] *= np.linspace(1, 0, min(len(tail), int(0.004 * SR)), dtype=np.float32)
        y[n:] *= tail[:, None]
    return y


def _pan(pan: float) -> np.ndarray:
    a = (pan + 1) * np.pi / 4
    return np.array([np.cos(a), np.sin(a)], dtype=np.float32) * np.float32(np.sqrt(2))


def _play(notes: list[dict], bank: dict, dry: np.ndarray, send: np.ndarray, offset: float = 0.0) -> None:
    """Every note into the dry mix and the hall's send."""
    for inst in sorted({n["inst"] for n in notes}):
        release, sendlevel, pan, lead = VOICES[inst]
        lr = _pan(pan)
        for n in (n for n in notes if n["inst"] == inst):
            x, onset = bank[inst][(n["key"], n["vel"])]
            if n["dur"] is not None and release is not None:
                x = _held(x, n["dur"], release)
            if not len(x):
                continue
            g = np.float32(n["gain"])
            if n["swell"] is not None and n["dur"]:
                k = min(len(x), int(n["dur"] * SR))
                env = np.full(len(x), n["swell"][1], dtype=np.float32)
                env[:k] = np.linspace(n["swell"][0], n["swell"][1], k, dtype=np.float32)
                y = x * (env * g)[:, None]
            else:
                y = x * g
            y = y * lr
            i = int(round((n["at"] - offset) * SR)) - (onset if lead else 0)
            if i < 0:
                y, i = y[-i:], 0
            m = min(len(y), len(dry) - i)
            if m <= 0:
                continue
            dry[i:i + m] += y[:m]
            send[i:i + m] += y[:m] * np.float32(sendlevel)


def _convolve(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    """x convolved with h in blocks (a two-minute cut against a three-second hall without a huge transform)."""
    m = len(h)
    size = 1 << (2 * m - 1).bit_length()
    step = size - m + 1
    hf = np.fft.rfft(h, size)
    out = np.zeros(len(x) + m - 1, dtype=np.float32)
    for i in range(0, len(x), step):
        seg = x[i:i + step]
        y = np.fft.irfft(np.fft.rfft(seg, size) * hf, size)[: len(seg) + m - 1]
        out[i:i + len(y)] += y.astype(np.float32)
    return out


def _hall(send: np.ndarray, seconds: float = 3.2, seed: int = 31) -> np.ndarray:
    """A concert hall behind the orchestra: each side mostly its own, a little of the other, 20 ms late."""
    ir = sfx._room(seconds, seed, dark=1.25)
    pre = int(0.02 * SR)
    left = _convolve(0.75 * send[:, 0] + 0.25 * send[:, 1], ir[0])
    right = _convolve(0.25 * send[:, 0] + 0.75 * send[:, 1], ir[1])
    wet = np.zeros((len(send), 2), dtype=np.float32)
    wet[pre:, 0] = left[: len(send) - pre]
    wet[pre:, 1] = right[: len(send) - pre]
    return wet * np.float32(HALL)


# ------------------------------------------------------------------ the synthesised weight beneath
_NOTES: dict = {}


def _note(freq: float, seconds: float, bright: float) -> np.ndarray:
    """One staccato low synth note: two detuned saws, a quick pluck, darker when `bright` is low."""
    key = (round(freq, 2), seconds, round(bright, 1))
    if key not in _NOTES:
        if len(_NOTES) > 256:
            _NOTES.clear()
        t = sfx._t(seconds)
        x = sfx._saw(2 * np.pi * freq * t) + sfx._saw(2 * np.pi * freq * 1.004 * t + 1.3)
        x *= np.exp(-t / 0.075) * np.minimum(1.0, t / 0.004)
        _NOTES[key] = sfx._stft_filter(x, sfx._lowpass(500.0 + 1300.0 * round(bright, 1), 0.6), 1024)
    return _NOTES[key]


def _tick(seed: int) -> np.ndarray:
    if ("tick", seed) not in _NOTES:
        n = sfx._rng(seed).standard_normal(int(0.05 * SR)) * np.exp(-sfx._t(0.05) / 0.009)
        _NOTES[("tick", seed)] = sfx._stft_filter(n, sfx._highpass(6500.0), 512)
    return _NOTES[("tick", seed)]


def _drum(seed: int, weight: float = 1.0) -> np.ndarray:
    """A low synth hit under the taiko: a skin that drops in pitch, a thud of filtered noise."""
    secs = 0.9
    t = sfx._t(secs)
    skin = np.sin(sfx._sweep(118.0, 52.0, secs, 0.12)) * np.exp(-t / (0.22 * weight))
    thud = sfx._stft_filter(sfx._rng(seed).standard_normal(len(t)) * np.exp(-t / 0.05), sfx._lowpass(420.0), 1024)
    return skin + 0.5 * thud


def _drone(seconds: float, t_open: float) -> np.ndarray:
    """A low chord of detuned saws under the body, its filter opening from dark to bright over `t_open` seconds."""
    t = sfx._t(seconds)
    x = np.zeros(len(t))
    for ratio, level in ((0.5, 0.8), (1.0, 1.0), (2 ** (7 / 12), 0.55), (2.0, 0.35)):
        for k, detune in enumerate((-0.0018, 0.0, 0.0021)):
            x += level * sfx._saw(2 * np.pi * ROOT * ratio * (1 + detune) * t + k * 2.1)
    x *= np.minimum(1.0, t / 1.5)
    return sfx._stft_filter(x, sfx._lowpass(lambda tt: 160.0 + 900.0 * np.clip(tt / max(t_open, 1.0), 0, 1) ** 1.6,
                                            0.3), 4096)


def _place(out: np.ndarray, x: np.ndarray, at: float, gain: float = 1.0) -> None:
    i = int(round(at * SR))
    if i >= len(out) or i + len(x) <= 0:
        return
    if i < 0:
        x, i = x[-i:], 0
    n = min(len(x), len(out) - i)
    out[i:i + n] += gain * x[:n]


def _synth(tm: dict, beats: int, total: int) -> np.ndarray:
    """The hybrid layers: a dark drone opening up, a saw pulse doubling the strings, a clock in the trouble, and a
    low synth hit under every taiko in the rush (mono)."""
    t0, p, stop = tm["t0"], tm["period"], tm["stop"]
    mid, fast = _sections(tm, beats)
    t_mid, t_fast = t0 + mid * p, t0 + fast * p
    layers = {k: np.zeros(total, dtype=np.float64) for k in SYNTH}
    dr = _drone(stop - t0 + 1.0, stop - t0)[: int((stop - t0) * SR)]
    _place(layers["drone"], dr, t0)
    for i in range(int(round((stop - t_mid) / (p / 2)))):
        at = t_mid + i * p / 2
        prog = (at - t_mid) / max(1e-3, stop - t_mid)
        semis = OSTINATO[i % len(OSTINATO)]
        _place(layers["pulse"], _note(ROOT * 2 ** (semis / 12), 0.3, prog), at, (0.5 + 0.5 * prog) * (1.2 if i % 2 == 0 else 0.8))
        if at < t_fast:
            _place(layers["ticks"], _tick(i % 5), at, 1.0 if i % 2 == 0 else 0.6)
    for b in range(int(round((stop - t_fast) / p))):
        _place(layers["drums"], _drum(b % 3, 1.2 if b % 2 == 0 else 0.8), t_fast + b * p, 1.0 if b % 2 == 0 else 0.7)
    roll = stop - 4 * p
    if roll > t_fast:
        for k in range(16):
            _place(layers["drums"], _drum(k % 3, 0.5), roll + k * p / 4, 0.35 + 0.45 * k / 16)
    a0, a1 = int(t0 * SR), max(int(t0 * SR) + 1, int(stop * SR))
    out = np.zeros(total, dtype=np.float64)
    for name, x in layers.items():
        rms = float(np.sqrt(np.mean(x[a0:a1] ** 2)))
        if rms > 0:
            out += x * (SYNTH[name] / rms)
    return out.astype(np.float32)


# ------------------------------------------------------------------ the whole score
def seed_for(plan: dict) -> int:
    """The film's own number, from its title (or its length when it has none): the same film always gets the same
    score, and two films seldom share one."""
    title = next((e.get("text") or "" for e in plan["events"] if e["type"] == "card" and e.get("kind") == "title"), "")
    return zlib.crc32((title or str(plan.get("total"))).strip().lower().encode("utf-8"))


def render(plan: dict, total: int) -> np.ndarray | None:
    """The score for this cut, `total` samples long (n x 2 float32), or None when the cut has no body."""
    tm = _times(plan)
    if tm is None:
        return None
    beats = int(plan["body_beats"])
    body, title = compose(tm, beats, seed_for(plan))
    bank = _bank(body + title)
    dry = np.zeros((total, 2), dtype=np.float32)
    send = np.zeros((total, 2), dtype=np.float32)
    _play(body, bank, dry, send)
    syn = _synth(tm, beats, total)
    dry += syn[:, None]
    send += 0.25 * syn[:, None]
    out = dry + _hall(send)
    end = min(total, int(round(tm["stop"] * SR)))      # nothing rings past the stop: it goes dead with the picture
    ramp = np.linspace(1.0, 0.0, max(1, min(end, int(0.008 * SR))), dtype=np.float32)   # in 8 ms, not one sample
    out[end - len(ramp):end] *= ramp[:, None]
    out[end:] = 0.0
    if title and tm["title"] is not None:
        a = int(round(tm["title"] * SR))
        n = total - a
        if n > 0:
            tdry = np.zeros((n, 2), dtype=np.float32)
            tsend = np.zeros((n, 2), dtype=np.float32)
            _play(title, bank, tdry, tsend, offset=tm["title"])
            tail = tdry + _hall(tsend, 4.0, 33)
            t = np.arange(n, dtype=np.float32) / SR
            env = np.exp(-t / max(0.8, n / SR / 2.6))          # it rings out over the title and dies by the end
            f = min(n, int(0.3 * SR))
            env[-f:] *= np.linspace(1, 0, f, dtype=np.float32) ** 2
            out[a:] += tail * env[:, None]
    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak).astype(np.float32)
