"""Film study: watch and listen to the whole film once, and write down what a trailer editor needs.

The picture is decoded a single time, tiny (64 x 36 pixels, every frame), and that one pass gives
frame-accurate cuts, dissolves and fades, how much moves in every frame, and how bright and colourful
it is. Decoding a feature film is the slow part, so the film is split into a few stretches that
ffmpeg decodes side by side; the stretches overlap a little and are checked against each other, so
the result is exactly what one straight decode would give (if they ever disagree, the film is simply
decoded again in one go).

The sound is decoded once (16 kHz mono) for Whisper, which writes down every word with its time,
and for a loudness reading every tenth of a second. Spoken lines are rated by how clearly they stand
above the music and effects around them, because a trailer lifts lines from the film's own mix.

Picture and sound run at the same time, so the study takes about as long as the slower of the two,
and the result is kept in the work folder so a second run is instant.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Callable

import numpy as np

from toolkit import media

STUDY_VERSION = 1            # bump when anything below changes what a study contains
PICTURE_VERSION = 2          # bump when only the watching changes (the listening is kept)

TINY_W, TINY_H = 64, 36      # every frame is looked at this small: plenty to see cuts and movement
CHUNK = 240                  # frames handled at a time while the picture streams in
MIN_SEGMENT_FRAMES = 3000    # a stretch decoded on its own is at least this long (shorter films: one stretch)
OVERLAP = 40                 # frames each stretch repeats from the one before, to check they line up

# Cut detector (tuned on a 12-minute film against PySceneDetect and by eye, frame by frame).
CUT_FLOOR = 0.08             # least change between two frames that can be a cut
CUT_RATIO = 2.5              # ... and it must be this many times the change in the frames around it
CUT_SIDE_RATIO = 5.0         # or this many times the change on one side (the other side may be busy:
CUT_SIDE_FLOOR = 0.15        #   muzzle flashes or lights right after a cut), if the change is this big
SAME_SHARE = 0.45            # a "cut" that leaves this share of the lit picture unchanged is an overlay
FADE_ALIKE = 0.95            # a "cut" between frames this alike in pattern is a fade or light change
RETURN_SHARE = 0.6           # a flash or flicker: the picture soon looks like before the jump again
MIN_SHOT = 6                 # frames; two cuts closer than this are one cut (the clearer one is kept)
SOFT_MIN = 0.05              # least overall change (mean luma, 0-1) for a dissolve or fade

DARK = 0.12                  # mean brightness (0-1) below which a shot counts as dark
LINE_GAP = 0.7               # seconds of silence that end a spoken line
BLOCK = 0.1                  # seconds per loudness reading
QUIET_DB = -100.0            # loudness reported for digital silence

ProgressFn = Callable[[str, float, str], Any]


class Stopped(RuntimeError):
    """The person pressed Stop: the study was abandoned on purpose."""


# ------------------------------------------------------------------------------------- helpers
def _no_window() -> dict:
    """On Windows, keep ffmpeg from flashing a console window."""
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def _stopped(stop) -> bool:
    return bool(stop is not None and stop.is_set())


class _Progress:
    """Calls the app's progress function now and then (not hundreds of times a second)."""

    def __init__(self, fn: ProgressFn | None, stage: str):
        self.fn, self.stage, self.last = fn, stage, 0.0
        self.lock = threading.Lock()

    def __call__(self, fraction: float, note: str, force: bool = False) -> None:
        if self.fn is None:
            return
        now = time.monotonic()
        with self.lock:
            if not force and now - self.last < 0.25:
                return
            self.last = now
        try:
            self.fn(self.stage, float(min(max(fraction, 0.0), 1.0)), note)
        except Exception:   # a broken progress bar must never stop the study
            pass


def _ratio(text: str | None) -> float:
    try:
        num, _, den = str(text).partition("/")
        value = float(num) / float(den or 1)
        return value if math.isfinite(value) and value > 0 else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def _num(value, kind=float):
    """A number from ffprobe, which writes "N/A" for what it does not know."""
    try:
        x = kind(float(value))
        return x if math.isfinite(x) else kind(0)
    except (TypeError, ValueError):
        return kind(0)


def _probe(film: Path) -> dict:
    """What the film is: frame rate (exact), picture size, length, how many frames, sound or not."""
    if shutil.which("ffprobe"):
        out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format",
                              str(film)], capture_output=True, text=True, **_no_window())
        if out.returncode != 0:
            msg = [x for x in out.stderr.splitlines() if x.strip()]
            raise RuntimeError(f"could not read {film.name}" + (f" ({msg[-1].strip()})" if msg else ""))
        data = json.loads(out.stdout or "{}")
        streams = data.get("streams", [])
        video = [s for s in streams if s.get("codec_type") == "video"
                 and not (s.get("disposition") or {}).get("attached_pic")]
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        fmt_dur = _num((data.get("format") or {}).get("duration"))
        if not video:
            return {"video": None, "audio": bool(audio), "duration": fmt_dur}
        v = video[0]
        r, avg = _ratio(v.get("r_frame_rate")), _ratio(v.get("avg_frame_rate"))
        # r_frame_rate can be a timebase guess (1000/1) on variable-rate files: trust the average then
        rate_text, fps = (v.get("r_frame_rate"), r)
        if not r or (avg and r > avg * 1.5) or r > 240:
            rate_text, fps = (v.get("avg_frame_rate"), avg)
        if not fps:
            rate_text, fps = "24/1", 24.0
        w, h = _num(v.get("width"), int), _num(v.get("height"), int)
        rot = _num((v.get("tags") or {}).get("rotate"), int)
        for sd in v.get("side_data_list") or []:
            if "rotation" in sd:
                rot = _num(sd["rotation"], int)
        if abs(rot) % 180 == 90:
            w, h = h, w
        dur = _num(v.get("duration")) or fmt_dur
        frames = _num(v.get("nb_frames"), int)
        if frames <= 0 or (dur and abs(frames - dur * fps) > max(5.0, 0.02 * dur * fps)):
            frames = int(round(dur * fps)) if dur else 0
        return {"video": {"index": _num(v.get("index"), int), "fps": fps, "rate": str(rate_text), "width": w,
                          "height": h, "frames": frames, "duration": dur},
                "audio": bool(audio), "duration": fmt_dur or dur}
    import av   # the Mac app has no ffprobe; PyAV is already there for media.py

    with av.open(str(film)) as c:
        audio = bool(c.streams.audio)
        dur = float(c.duration / 1_000_000) if c.duration else 0.0
        vids = [s for s in c.streams.video if not (getattr(s, "disposition", 0) and "attached_pic"
                                                    in str(getattr(s, "disposition", "")).lower())]
        if not vids:
            return {"video": None, "audio": audio, "duration": dur}
        v = vids[0]
        rate = v.base_rate or v.average_rate or v.guessed_rate
        fps = float(rate) if rate else 24.0
        rate_text = f"{rate.numerator}/{rate.denominator}" if rate else "24/1"
        vdur = float(v.duration * v.time_base) if v.duration and v.time_base else dur
        frames = int(v.frames or 0) or int(round(vdur * fps))
        return {"video": {"index": int(v.index), "fps": fps, "rate": rate_text, "width": int(v.width or 0),
                          "height": int(v.height or 0), "frames": frames, "duration": vdur},
                "audio": audio, "duration": dur or vdur}


# --------------------------------------------------------------------------- picture features
_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


class _Tracker:
    """Turns the stream of tiny frames into numbers per frame, keeping only a few frames of history.

    For frame i it records: brightness, colourfulness, movement, the change from each of the 7 frames
    before (luma difference plus colour-histogram difference: the cut score and the flash test), the
    share of the lit picture that did not change (overlays are not cuts), and, over a short and a long
    window, the numbers that tell a dissolve or fade from movement.
    """

    LAGS = 7

    def __init__(self, fps: float):
        self.ws = max(4, int(round(fps / 3)) // 2 * 2)        # about a third of a second, even
        self.wl = max(self.ws + 4, int(round(fps)) // 2 * 2)  # about a second, even
        self.keep = max(self.LAGS, self.wl)
        self.hist_y: np.ndarray | None = None    # last frames' luma (k, H*W), 0-1
        self.hist_c: np.ndarray | None = None    # last frames' colour histograms (k, 64)
        self.hist_b: np.ndarray | None = None    # last frames' 4x4 block means (k, 144), 0-255
        self.parts: dict[str, list[np.ndarray]] = {}
        self.count = 0
        self.head: np.ndarray | None = None      # first frames as decoded, to check stretches line up
        self.tail: deque = deque()
        self.tail_frames = 0

    def _put(self, name: str, values: np.ndarray) -> None:
        self.parts.setdefault(name, []).append(np.asarray(values, dtype=np.float32))

    def add(self, raw: np.ndarray) -> None:
        """raw: (n, H, W, 3) uint8 frames in order."""
        n = len(raw)
        if n == 0:
            return
        if self.head is None or len(self.head) < OVERLAP:
            need = OVERLAP - (0 if self.head is None else len(self.head))
            self.head = raw[:need].copy() if self.head is None else np.concatenate([self.head, raw[:need]])
        self.tail.append(raw[-OVERLAP:].copy())
        self.tail_frames += min(n, OVERLAP)
        while self.tail_frames - len(self.tail[0]) >= OVERLAP:
            self.tail_frames -= len(self.tail.popleft())

        f = raw.astype(np.float32)
        y = (f @ _LUMA).reshape(n, -1) / 255.0                                   # (n, 2304)
        r, g, b = raw[..., 0], raw[..., 1], raw[..., 2]   # (a max over the last axis is slow in numpy)
        mx = np.maximum(np.maximum(r, g), b).astype(np.float32)
        mn = np.minimum(np.minimum(r, g), b).astype(np.float32)
        sat = np.where(mx > 24, (mx - mn) / np.maximum(mx, 1), 0).reshape(n, -1).mean(1)
        q = (raw >> 6).astype(np.int32)
        idx = (q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]).reshape(n, -1) + (np.arange(n) * 64)[:, None]
        col = np.bincount(idx.ravel(), minlength=64 * n).reshape(n, 64).astype(np.float32) / y.shape[1]
        blocks = (y.reshape(n, TINY_H // 4, 4, TINY_W // 4, 4).mean(axis=(2, 4)) * 255).reshape(n, -1)

        k0 = 0 if self.hist_y is None else len(self.hist_y)
        Y = y if self.hist_y is None else np.concatenate([self.hist_y, y])
        C = col if self.hist_c is None else np.concatenate([self.hist_c, col])
        B = blocks if self.hist_b is None else np.concatenate([self.hist_b, blocks])

        mean = y.mean(1)
        self._put("bright", mean)
        self._put("sat", sat)
        self._put("ystd", y.std(1))
        self._put("black", (y < 0.1).mean(1))

        def lagged(k: int, fn) -> np.ndarray:
            """fn(rows, rows k frames earlier) for every frame of this chunk that has a frame k before it."""
            out = np.zeros(n, dtype=np.float32)
            first = max(k0, k)                   # first row of Y with a row k before it
            if first < k0 + n:
                out[first - k0:] = fn(slice(first, k0 + n), slice(first - k, k0 + n - k))
            return out

        def mad(a, b):
            d = Y[a] - Y[b]
            np.abs(d, out=d)
            return d.mean(1)

        def colour(a, b):
            return 0.25 * np.abs(C[a] - C[b]).sum(1)

        l1 = lagged(1, mad)
        self._put("l1", l1)
        self._put("d1", l1 + lagged(1, colour))
        for k in range(2, self.LAGS + 1):
            self._put(f"d{k}", lagged(k, lambda a, b: mad(a, b) + colour(a, b)))

        def motion(a, b):
            d = Y[a] - Y[b]
            d -= d.mean(1, keepdims=True)    # a fade or light change is not movement
            np.abs(d, out=d)
            return d.mean(1)
        self._put("motion", lagged(1, motion))

        def same(a, b):
            lit = np.maximum(B[a], B[b]) > 20
            still = (np.abs(B[a] - B[b]) < 5) & lit
            return still.sum(1) / np.maximum(lit.sum(1), 1)
        self._put("same", lagged(1, same))

        dev = Y - Y.mean(1, keepdims=True)
        spread = np.sqrt((dev ** 2).mean(1))

        def corr(a, b):
            """How alike two frames' patterns are, whatever their brightness (1 = same picture)."""
            sa, sb = spread[a], spread[b]
            c = (dev[a] * dev[b]).mean(1) / np.maximum(sa * sb, 1e-6)
            flat_a, flat_b = sa < 0.01, sb < 0.01
            return np.where(flat_a | flat_b, np.where(flat_a & flat_b, 1.0, 0.0), c)

        self._put("c1", lagged(1, corr))
        for tag, w in (("s", self.ws), ("l", self.wl)):
            h = w // 2

            def mid(a: slice, b: slice) -> slice:
                return slice(a.start - h, a.stop - h)

            self._put("D" + tag, lagged(w, mad))
            self._put("L" + tag, lagged(w, lambda a, b: np.abs(Y[mid(a, b)] - 0.5 * (Y[a] + Y[b])).mean(1)))
            self._put("C" + tag, lagged(w, corr))

        self.count += n
        self.hist_y, self.hist_c, self.hist_b = Y[-self.keep:], C[-self.keep:], B[-self.keep:]

    def arrays(self) -> dict[str, np.ndarray]:
        return {k: (np.concatenate(v) if v else np.zeros(0, np.float32)) for k, v in self.parts.items()}

    def tail_raw(self) -> np.ndarray | None:
        if not self.tail:
            return None
        return np.concatenate(list(self.tail))[-OVERLAP:]


# ------------------------------------------------------------------------------- decoding
def _on_grid(fps: float) -> str:
    """A filter that moves the picture back by the part of a frame its first frame sits after the time asked
    for. Some files start their picture half a frame after their sound; turning such a picture into steady
    frames then rounds every frame up or down by chance, and the study would sit a frame away from what
    `-ss i / fps` (and so the cut) shows. Moved onto whole frames, every frame lands where `-ss` puts it."""
    r = f"{float(fps):.9f}"
    return f"setpts=PTS-(STARTPTS*TB*{r}-floor(STARTPTS*TB*{r}+0.0001))/({r}*TB),"


class _Decoder:
    """One ffmpeg process streaming tiny frames of one stretch of the film."""

    def __init__(self, film: Path, info: dict, first: int, count: int | None, threads: int = 0):
        v = info["video"]
        self.frame_bytes = TINY_W * TINY_H * 3
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-threads", str(int(threads))]
        if first > 0:
            # -ss gives the frame nearest the time asked for, so asking for its exact time is safe
            cmd += ["-ss", f"{first / v['fps']:.6f}"]
        cmd += ["-i", str(film), "-map", f"0:{v['index']}", "-an", "-sn", "-dn",
                "-vf", _on_grid(v["fps"]) + f"scale={TINY_W}:{TINY_H}:flags=area", "-pix_fmt", "rgb24", "-r", v["rate"]]
        if count is not None:
            cmd += ["-frames:v", str(int(count))]
        cmd += ["-f", "rawvideo", "-"]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, bufsize=0, **_no_window())
        self.errors: deque = deque(maxlen=20)
        self._drain = threading.Thread(target=self._read_errors, daemon=True)
        self._drain.start()

    def _read_errors(self) -> None:
        for line in iter(self.proc.stderr.readline, b""):
            if line.strip():
                self.errors.append(line.decode(errors="replace").strip())

    def read(self, frames: int) -> np.ndarray:
        """Up to `frames` frames; fewer (or none) at the end of the stretch."""
        want = frames * self.frame_bytes
        buf = bytearray()
        while len(buf) < want:
            got = self.proc.stdout.read(want - len(buf))
            if not got:
                break
            buf += got
        whole = len(buf) // self.frame_bytes
        return np.frombuffer(bytes(buf[:whole * self.frame_bytes]), np.uint8).reshape(whole, TINY_H, TINY_W, 3)

    def kill(self) -> None:
        try:
            if self.proc.poll() is None:
                self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            pass

    def finish(self) -> int:
        try:
            code = self.proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            self.kill()
            code = -1
        self._drain.join(timeout=2)
        return code


def _decode_stretch(film: Path, info: dict, first: int, count: int | None, threads: int, stop,
                    tick: Callable[[int], None], procs: list, lock: threading.Lock) -> tuple[_Tracker, list[str], int]:
    tracker = _Tracker(info["video"]["fps"])
    dec = _Decoder(film, info, first, count, threads)
    with lock:
        procs.append(dec)
    try:
        while True:
            if _stopped(stop):
                raise Stopped("stopped")
            raw = dec.read(CHUNK)
            if len(raw) == 0:
                break
            tracker.add(raw)
            tick(len(raw))
            if len(raw) < CHUNK:
                break
        code = dec.finish()
    finally:
        dec.kill()
    return tracker, list(dec.errors), code


def _decode(film: Path, info: dict, stop, progress: _Progress, stretches: int | None = None) -> dict[str, np.ndarray]:
    """All per-frame numbers for the film, decoded in a few stretches at once when it is long enough."""
    v = info["video"]
    expected = max(1, v["frames"])
    if stretches is None:
        stretches = max(1, min(os.cpu_count() or 2, 8, expected // MIN_SEGMENT_FRAMES))
    bounds = [round(expected * k / stretches) for k in range(stretches)] + [None]
    # with one stretch per core, one decoding thread each wastes the least time on coordination
    per_decoder = 0 if stretches == 1 else max(1, (os.cpu_count() or 2) // stretches)
    done = [0]
    count_lock, proc_lock = threading.Lock(), threading.Lock()
    procs: list[_Decoder] = []

    def tick(n: int) -> None:
        with count_lock:
            done[0] += n
            seen = done[0]
        minutes = seen / v["fps"] / 60
        progress(min(0.99, seen / (expected + OVERLAP * (stretches - 1))),
                 f"Watching the picture ({minutes:.0f} of {expected / v['fps'] / 60:.0f} minutes)")

    results: list[Any] = [None] * stretches

    def run(k: int) -> None:
        first = bounds[k]
        start = max(0, first - OVERLAP) if k else 0
        count = None if bounds[k + 1] is None else bounds[k + 1] - start
        try:
            results[k] = (start, count) + _decode_stretch(film, info, start, count, per_decoder, stop, tick,
                                                          procs, proc_lock)
        except BaseException as e:   # handed to the caller below
            results[k] = e

    workers = [threading.Thread(target=run, args=(k,), daemon=True) for k in range(stretches)]
    for t in workers:
        t.start()
    try:
        while any(t.is_alive() for t in workers):
            if _stopped(stop) or any(isinstance(r, BaseException) for r in results):
                break
            time.sleep(0.05)
    finally:
        if _stopped(stop) or any(isinstance(r, BaseException) for r in results):
            with proc_lock:
                for p in procs:
                    p.kill()
        for t in workers:
            t.join()
    if _stopped(stop):
        raise Stopped("stopped")
    for r in results:
        if isinstance(r, BaseException):
            raise r

    # One stretch: done. Several: check each one starts exactly where the one before it was.
    if stretches == 1:
        start, count, tracker, errors, code = results[0]
        if tracker.count == 0 or (code != 0 and tracker.count < expected // 2):
            raise RuntimeError(f"could not decode the picture of {film.name}"
                               + (f" ({errors[-1]})" if errors else ""))
        return tracker.arrays()
    lined_up = True
    for k in range(1, stretches):
        p_count, p_tr, c_tr = results[k - 1][1], results[k - 1][2], results[k][2]
        if p_tr.count != p_count or c_tr.head is None or len(c_tr.head) < OVERLAP or c_tr.count < OVERLAP + 1:
            lined_up = False
            break
        tail = p_tr.tail_raw()
        if tail is None or len(tail) < OVERLAP:
            lined_up = False
            break
        if float(np.abs(tail.astype(np.int16) - c_tr.head.astype(np.int16)).mean()) > 0.5:
            lined_up = False
            break
    if not lined_up:   # rare (odd timestamps): decode the whole film in one go instead
        progress(0.0, "Watching the picture again in one go", force=True)
        done[0] = 0
        return _decode(film, info, stop, progress, stretches=1)
    parts = []
    for k, result in enumerate(results):
        skip = 0 if k == 0 else OVERLAP          # the overlap was only there for the check
        parts.append({name: a[skip:] for name, a in result[2].arrays().items()})
    return {name: np.concatenate([p[name] for p in parts]) for name in parts[0]}


# -------------------------------------------------------------------------- cuts and dissolves
def _neighbours(s: np.ndarray, offsets: tuple[int, ...]) -> np.ndarray:
    """Mean of s at the given offsets from each frame (edges repeat the end value)."""
    n = len(s)
    pad = max(abs(o) for o in offsets)
    p = np.pad(s, (pad, pad), mode="edge")
    return sum(p[pad + o: pad + o + n] for o in offsets) / len(offsets)


def _return_distance(F: dict[str, np.ndarray], i: int, n: int) -> float:
    """How different the frames after a jump stay from the frames before it (a low quarter of the
    pairs): a real cut keeps them apart; a flash, flicker or muzzle flash soon looks like before."""
    vals = []
    for a in range(i - 4, i):
        for b in range(i, i + 4):
            k = b - a
            if a >= 0 and b < n and 2 <= k <= _Tracker.LAGS:
                vals.append(F[f"d{k}"][b])
    return float(np.percentile(vals, 25)) if vals else math.inf


def _find_cuts(F: dict[str, np.ndarray]) -> list[int]:
    """Frames where a new shot starts.

    A cut is a change between two frames that is large, much larger than the change in the frames
    around it (as PySceneDetect's adaptive detector does), but not a flash or flicker (the picture
    comes back), and not an overlay or a light coming on (most of the picture stays the same).
    Missing a cut is worse than an extra one (a missed cut shows a flash of the wrong shot in the
    trailer), so the rules lean towards finding cuts.
    """
    s = F["d1"].astype(np.float64)
    n = len(s)
    if n < 2:
        return []
    eps = 0.004
    around = s / (_neighbours(s, (-2, -1, 1, 2)) + eps)
    before = s / (_neighbours(s, (-2, -1)) + eps)
    after = s / (_neighbours(s, (1, 2)) + eps)
    cand = np.where((s >= CUT_FLOOR) & ((around >= CUT_RATIO) |
                                       ((np.maximum(before, after) >= CUT_SIDE_RATIO) & (s >= CUT_SIDE_FLOOR))))[0]
    kept: list[tuple[int, float]] = []
    for i in cand:
        i = int(i)
        if i < 1 or F["same"][i] > SAME_SHARE:
            continue
        if F["c1"][i] >= FADE_ALIKE:
            continue    # the same picture, darker or lighter: a step of a fade (flat graphics jump bins)
        back = _return_distance(F, i, n)
        if back < RETURN_SHARE * s[i]:
            continue
        if kept and i - kept[-1][0] < MIN_SHOT:
            if back > kept[-1][1]:     # keep the one that separates the pictures best
                kept[-1] = (i, back)
            continue
        kept.append((i, back))
    return [i for i, _ in kept]


def _windows(fps: float) -> tuple[int, int]:
    """The short and long windows (in frames) used to recognise dissolves and fades."""
    t = _Tracker(fps)
    return t.ws, t.wl


def _find_soft(F: dict[str, np.ndarray], cuts: list[int], fps: float) -> list[list[int]]:
    """Dissolves and fades: [first frame, last frame] of each gradual change from one picture to another.

    Over a window of frames a dissolve changes every pixel steadily from one picture to the other:
    the frame in the middle is the average of the two ends, the two ends are different pictures (or
    one end is black or white: a fade), no single step makes most of the change, and the small steps
    add up to about the whole change (movement goes back and forth, so its steps add up to far more).
    """
    l1 = F["l1"].astype(np.float64)
    n = len(l1)
    if n < 8:
        return []
    hard = np.zeros(n, dtype=np.int64)
    for c in cuts:
        if 0 <= c < n:
            hard[c] = 1
    seen = np.concatenate([[0], np.cumsum(hard)])      # seen[y + 1] - seen[x + 1]: cuts in frames x+1..y
    mu, sd = F["bright"], F["ystd"]
    blank = (sd < 0.03) & ((mu < 0.08) | (mu > 0.92))
    noise = float(np.percentile(l1[1:], 5)) if n > 20 else 0.0   # grain and compression flicker
    steps = np.maximum(l1 - noise, 0.0)
    cs = np.concatenate([[0.0], np.cumsum(steps)])
    found: dict[str, list[list[int]]] = {}
    for tag, w in zip("sl", _windows(fps)):
        marks = np.zeros(n + 1, dtype=np.int64)
        if n > w + 1:
            D, L, C = (F[k + tag].astype(np.float64) for k in "DLC")
            i = np.arange(w, n)
            a = i - w
            total = cs[i + 1] - cs[a + 1]
            biggest = np.lib.stride_tricks.sliding_window_view(l1, w)[1:].max(axis=1)
            ok = (((seen[i + 1] - seen[a + 1]) == 0) & (D[i] >= SOFT_MIN) & (L[i] <= 0.3 * D[i])
                  & (D[i] >= 0.5 * total) & (biggest <= 0.5 * D[i]) & ((C[i] <= 0.6) | (blank[i] != blank[a])))
            for x, y in zip(a[ok], i[ok]):
                marks[x] += 1
                marks[y + 1] -= 1
        found[tag] = _runs(np.cumsum(marks[:n]) > 0)
    # The long window finds long dissolves and fades but overshoots their ends by up to a third of a
    # window (a window half over the change still looks steady enough): trim that off.
    trim = _windows(fps)[1] // 4
    out = [list(r) for r in found["s"]]
    out += [[x + trim, y - trim] for x, y in found["l"] if y - x > 2 * trim + 3]
    out.sort()
    merged: list[list[int]] = []
    for r in out:
        if merged and r[0] - merged[-1][1] <= 2:
            merged[-1][1] = max(merged[-1][1], r[1])
        else:
            merged.append(list(r))
    return [r for r in merged if r[1] - r[0] >= 3]


def _runs(inside: np.ndarray) -> list[list[int]]:
    """[first, last] of every run of True."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], inside.astype(np.int8), [0]])))
    return [[int(x), int(y) - 1] for x, y in zip(edges[::2], edges[1::2])]


def _picture(F: dict[str, np.ndarray], info: dict) -> dict:
    v = info["video"]
    n = len(F["d1"])
    cuts = _find_cuts(F)
    soft = _find_soft(F, cuts, v["fps"])
    motion = F["motion"].astype(np.float32).copy()
    if n:
        motion[0] = motion[1] if n > 1 else 0.0
    for c in cuts:   # the jump at a cut is not movement: use the movement just after it
        motion[c] = motion[c + 1] if c + 1 < n else motion[c - 1]
    return {"fps": float(v["fps"]), "frames": int(n), "width": int(v["width"]), "height": int(v["height"]),
            "cuts": [int(c) for c in cuts], "soft": soft,
            "motion": np.clip(motion, 0, 1).astype(np.float32),
            "bright": np.clip(F["bright"], 0, 1).astype(np.float32),
            "sat": np.clip(F["sat"], 0, 1).astype(np.float32),
            "black": np.clip(F["black"], 0, 1).astype(np.float32)}


def _watch(film: Path, info: dict, progress: ProgressFn | None, stop) -> dict:
    if not info.get("video"):
        raise RuntimeError(f"{film.name} has no picture")
    prog = _Progress(progress, "watch")
    prog(0.0, "Watching the picture", force=True)
    result = _picture(_decode(film, info, stop, prog), info)
    prog(1.0, f"Watched the picture: {len(result['cuts']) + 1} shots", force=True)
    return result


def watch(film, progress=None, stop=None) -> dict:
    """{"fps": float, "frames": int, "width": int, "height": int,
        "cuts": [frame numbers where a new shot starts, ascending, without 0],
        "soft": [[start_frame, end_frame], ...] dissolves/fades (gradual transitions),
        "motion": float32 array, one per frame: change from the previous frame 0..1 (camera and subject
                  movement, NOT counting the cut frame itself),
        "bright": float32 array, mean luma 0..1 per frame,
        "sat": float32 array, mean saturation 0..1 per frame,
        "black": float32 array, share of near-black pixels per frame (an extra, for spotting credits)}

    Frame i is the picture ffmpeg gives for `-ss i / fps`. Motion is the mean change in brightness
    of each pixel from the frame before (0-1, after taking out an overall fade or light change):
    about 0.002 for a still shot, 0.02 for steady movement, 0.1 for violent action.
    """
    film = Path(film)
    if not film.is_file():
        raise FileNotFoundError(f"cannot find {film}")
    return _watch(film, _probe(film), progress, stop)


# ------------------------------------------------------------------------------------- sound
def _levels(audio: np.ndarray) -> np.ndarray:
    """Loudness (dB below full scale) of every tenth of a second."""
    size = int(round(media.SAMPLE_RATE * BLOCK))
    n = int(math.ceil(len(audio) / size)) if len(audio) else 0
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    x = np.zeros(n * size, dtype=np.float64)
    x[:len(audio)] = audio
    rms = np.sqrt((x.reshape(n, size) ** 2).mean(axis=1))
    return np.maximum(20 * np.log10(np.maximum(rms, 1e-12)), QUIET_DB).astype(np.float32)


def _word(w) -> dict:
    get = (lambda k: w[k]) if isinstance(w, dict) else (lambda k: getattr(w, k))
    return {"text": str(get("text")), "start": float(get("start")), "end": float(get("end")),
            "prob": float(get("prob"))}


_END = re.compile(r"[.?!…]['\"”’)\]]*$")
_GOES_ON = re.compile(r"[,;:–—-]$")


def _tidy(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _lines(words: list[dict], level: np.ndarray) -> list[dict]:
    """Group words into spoken lines and rate how clearly each stands above the sound around it."""
    groups: list[list[dict]] = []
    for w in words:
        if groups:
            prev = groups[-1][-1]["text"].strip()
            gap = w["start"] - groups[-1][-1]["end"]
            # a sentence end, or a pause; but a pause after a comma is part of the line ("Now, ... you
            # love her.") unless it is very long
            if _END.search(prev) or (gap > LINE_GAP and (not _GOES_ON.search(prev) or gap > 2.0)):
                groups.append([])
        else:
            groups.append([])
        groups[-1].append(w)
    nb = len(level)
    spoken = np.zeros(nb, dtype=bool)
    for w in words:
        a, b = int(math.floor(w["start"] / BLOCK)), int(math.ceil(w["end"] / BLOCK))
        spoken[max(0, a):max(0, min(nb, max(b, a + 1)))] = True
    out = []
    for g in groups:
        text = _tidy("".join(w["text"] if w["text"][:1].isspace() else " " + w["text"] for w in g))
        if not text:
            continue
        start, end = g[0]["start"], max(w["end"] for w in g)
        a = max(0, min(nb, int(math.floor(start / BLOCK))))
        b = max(a + 1, min(nb, int(math.ceil(end / BLOCK)))) if nb else 0
        inside = level[a:b] if nb else np.zeros(0, np.float32)
        if len(inside):
            loud = np.sort(inside)[::-1][:max(1, (len(inside) + 1) // 2)]
            speech_db = float(loud.mean())
            near = np.r_[max(0, a - int(round(1.5 / BLOCK))):a, b:min(nb, b + int(round(1.5 / BLOCK)))]
            near = near[~spoken[near]] if len(near) else near
            if len(near):
                back_db = float(np.median(level[near]))
            else:
                gaps = inside[~spoken[a:b]]
                pool = gaps if len(gaps) else inside
                back_db = float(np.median(np.sort(pool)[:max(1, (len(pool) + 1) // 2)]))
        else:
            speech_db, back_db = QUIET_DB, QUIET_DB
        bare = text.rstrip("'\"”’)] ")
        out.append({"start": round(start, 3), "end": round(end, 3), "text": text,
                    "prob": round(float(np.mean([w["prob"] for w in g])), 3), "n_words": len(g),
                    "clean_db": round(speech_db - back_db, 1), "level_db": round(speech_db, 1),
                    "question": bare.endswith("?"), "exclaim": bare.endswith("!")})
    return out


LISTEN_PACE = 0.25   # rough seconds of Whisper work per second of sound (4 cores), for the progress bar
MODEL_MB = {"large-v3-turbo": 1620}   # what the listening model weighs, for the first-download note


class NeedsInternet(RuntimeError):
    """The listening model is not on this computer yet and could not be downloaded."""


def _hub_folder(name: str) -> Path | None:
    try:
        from faster_whisper.utils import _MODELS
        from huggingface_hub import constants
        repo = name if "/" in name else _MODELS.get(name, name)
        return Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--"))
    except Exception:
        return None


def _folder_mb(folder: Path | None) -> int:
    if folder is None or not folder.is_dir():
        return 0
    total = 0
    for f in folder.rglob("*"):
        try:
            if f.is_file() and not f.is_symlink():
                total += f.stat().st_size
        except OSError:
            pass
    return int(total / 1e6)


def fetch_model(model: str | None, prog: "_Progress", stop) -> str:
    """The listening model's folder on this computer. The first time, it is downloaded (about 1.6 GB)
    while the note counts the megabytes, instead of the bar sitting still on "Listening". Every later
    run is handed the folder itself, so it never touches the network and works offline."""
    name = str(model or media.DEFAULT_ASR_MODEL)
    if Path(name).is_dir():
        return name
    from faster_whisper.utils import download_model
    try:
        return download_model(name, local_files_only=True)
    except Exception:
        pass   # not here yet
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["path"] = download_model(name)
        except BaseException as e:   # handed back below
            box["error"] = e

    worker = threading.Thread(target=work, daemon=True, name="study-model")
    worker.start()
    folder, total = _hub_folder(name), MODEL_MB.get(name)
    prog(0.0, "Getting the listening model (first time only)", force=True)
    got = 0
    while worker.is_alive():
        worker.join(0.5)
        if _stopped(stop):
            raise Stopped("stopped")
        got = max(got, _folder_mb(folder))     # never counts back while the finished file is moved into place
        if total:
            prog(0.05 * min(1.0, got / total), f"Getting the listening model (first time only): "
                                               f"{min(got, total):,} of {total:,} MB")
        else:
            prog(0.0, f"Getting the listening model (first time only): {got:,} MB")
    if "error" in box:
        raise NeedsInternet("Cutline needs the internet once, to download its listening model (about 1.6 GB). "
                            "Connect to the internet and press Make trailers again.") from box["error"]
    return box["path"]


def _listen(film: Path, info: dict | None, progress: ProgressFn | None, stop, language: str | None,
            model: str | None) -> dict:
    prog = _Progress(progress, "listen")
    if info is not None and not info.get("audio"):
        prog(1.0, "The film has no sound", force=True)
        return {"language": language or "", "words": [], "lines": [], "level": np.zeros(0, np.float32)}
    model = fetch_model(model, prog, stop)
    if _stopped(stop):
        raise Stopped("stopped")
    prog(0.05, "Reading the sound", force=True)
    audio = media.load_audio(film)
    if _stopped(stop):
        raise Stopped("stopped")
    level = _levels(audio)
    seconds = len(audio) / media.SAMPLE_RATE
    box: dict[str, Any] = {"heard": 0.0}

    def got_to(t: float) -> None:
        box["heard"] = max(box["heard"], t)

    def work() -> None:
        try:
            box["out"] = media.transcribe(audio, language=language, model=model, heard=got_to)
        except BaseException as e:   # handed back below
            box["error"] = e

    worker = threading.Thread(target=work, daemon=True, name="study-whisper")
    worker.start()
    began = time.monotonic()
    expect = max(5.0, seconds * LISTEN_PACE)
    while worker.is_alive():
        worker.join(0.2)
        if _stopped(stop):
            # Whisper cannot be interrupted half way: it finishes in the background and is thrown away
            raise Stopped("stopped")
        if box["heard"] > 0:                          # how far Whisper has got through the sound
            part = min(0.99, box["heard"] / max(1.0, seconds))
            note = (f"Listening to the dialogue ({int(box['heard'] // 60)} of {max(1, round(seconds / 60))} "
                    "minutes)")
        else:                                         # nothing said yet (a long opening): estimate
            part = (time.monotonic() - began) / expect
            part = part if part < 0.9 else 0.9 + 0.09 * (1 - math.exp(-(part - 0.9) / 0.3))
            note = "Listening to the dialogue"
        prog(0.05 + 0.9 * part, note)
    if "error" in box:
        raise box["error"]
    raw_words, lang, _dropped = box["out"]
    raw = [_word(w) for w in raw_words]
    lines = _lines(raw, level)
    words = [dict(w, text=w["text"].strip()) for w in raw]
    prog(1.0, f"Listened: {len(lines)} spoken lines", force=True)
    return {"language": lang or language or "", "words": words, "lines": lines, "level": level}


def listen(film, progress=None, stop=None, language=None, model=None) -> dict:
    """{"language": "en", "words": [{"text","start","end","prob"}...] (media.transcribe),
        "lines": [{"start","end","text","prob","n_words","clean_db","level_db","question": bool,"exclaim": bool}],
        "level": float32 array: loudness in dB of the film's sound every 0.1 s}

    clean_db is how far (dB) a line's speech stands above the sound just around it: lines with a
    high value can be lifted from the film's mix without music or effects underneath.
    """
    film = Path(film)
    if not film.is_file():
        raise FileNotFoundError(f"cannot find {film}")
    try:
        info = _probe(film)
    except Exception:
        info = None   # let load_audio say what is wrong
    return _listen(film, info, progress, stop, language, model)


# ------------------------------------------------------------------------------------- study
class _Either:
    """Stops when either of two stop signals is set."""

    def __init__(self, *events):
        self.events = [e for e in events if e is not None]

    def is_set(self) -> bool:
        return any(e.is_set() for e in self.events)


_ARRAYS_WATCH = ("motion", "bright", "sat", "black")
_LISTS_WATCH = ("fps", "frames", "width", "height", "cuts", "soft")


def _load(work: Path) -> tuple[dict, dict] | None:
    try:
        meta = json.loads((work / "study.json").read_text(encoding="utf-8"))
        with np.load(work / "study.npz") as z:
            arrays = {k: z[k].astype(np.float32) for k in z.files}
        if meta.get("version") != STUDY_VERSION:
            return None
        return meta, arrays
    except Exception:
        return None


def _save(work: Path, meta: dict, arrays: dict[str, np.ndarray]) -> None:
    """Write both files whole or not at all, so a crash never leaves a half-written study behind."""
    work.mkdir(parents=True, exist_ok=True)
    tmp_npz, tmp_json = work / "study.npz.tmp", work / "study.json.tmp"
    with open(tmp_npz, "wb") as fh:
        np.savez(fh, **{k: np.asarray(v, dtype=np.float32) for k, v in arrays.items()})
    tmp_json.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_npz, work / "study.npz")
    os.replace(tmp_json, work / "study.json")


def study(film, work_dir, progress=None, stop=None, language=None) -> dict:
    """Both of the above, run in parallel, cached in work_dir (study.json for lists + study.npz for
    arrays, keyed by the film's size and modification time and STUDY_VERSION) so a second run is
    instant. Returns {"film": str, "duration": seconds, **watch, **listen, "shots": shots(...)}.

    The picture and the sound are kept separately in the cache: a different language only listens
    again, and if one half fails or is stopped, the half that finished is kept for next time.
    """
    film, work = Path(film), Path(work_dir)
    if not film.is_file():
        raise FileNotFoundError(f"cannot find {film}")
    stat = film.stat()
    base = {"size": int(stat.st_size), "mtime": int(stat.st_mtime_ns), "version": STUDY_VERSION}
    watch_key = dict(base, picture=PICTURE_VERSION)
    listen_key = dict(base, language=(language or "auto").lower(), model=str(media.DEFAULT_ASR_MODEL))
    cached = _load(work)
    meta: dict = {"version": STUDY_VERSION, "film": str(film), "watch_key": None, "listen_key": None,
                  "watch": None, "listen": None}
    arrays: dict[str, np.ndarray] = {}
    if cached:
        old, old_arrays = cached
        if old.get("watch_key") == watch_key and old.get("watch") and all(k in old_arrays for k in _ARRAYS_WATCH):
            meta["watch_key"], meta["watch"] = watch_key, old["watch"]
            arrays.update({k: old_arrays[k] for k in _ARRAYS_WATCH})
        if old.get("listen_key") == listen_key and old.get("listen") and "level" in old_arrays:
            meta["listen_key"], meta["listen"] = listen_key, old["listen"]
            arrays["level"] = old_arrays["level"]
    need_watch, need_listen = meta["watch"] is None, meta["listen"] is None
    if not need_watch:
        _Progress(progress, "watch")(1.0, "Watched before: using the saved study", force=True)
    if not need_listen:
        _Progress(progress, "listen")(1.0, "Listened before: using the saved study", force=True)
    info = _probe(film) if (need_watch or need_listen) else None
    if need_watch and not (info or {}).get("video"):
        raise RuntimeError(f"{film.name} has no picture")

    results: dict[str, Any] = {}
    # If the picture cannot be read the study cannot finish, so listening stops too; if listening
    # fails (say, no internet for the first Whisper download), the picture is finished and kept.
    halt = threading.Event()
    either = _Either(stop, halt)

    def run_watch() -> None:
        try:
            results["watch"] = _watch(film, info, progress, stop)
        except BaseException as e:   # handed back below
            results["watch_error"] = e
            halt.set()

    worker = None
    if need_watch:
        worker = threading.Thread(target=run_watch, daemon=True, name="study-watch")
        worker.start()
    if need_listen:
        try:
            results["listen"] = _listen(film, info, progress, either, language, None)
        except BaseException as e:   # handed back below
            results["listen_error"] = e
    if worker is not None:
        while worker.is_alive():
            worker.join(0.2)

    if "watch" in results:
        w = results["watch"]
        meta["watch_key"], meta["watch"] = watch_key, {k: w[k] for k in _LISTS_WATCH}
        arrays.update({k: w[k] for k in _ARRAYS_WATCH})
    if "listen" in results:
        lr = results["listen"]
        meta["listen_key"], meta["listen"] = listen_key, {"language": lr["language"], "words": lr["words"],
                                                          "lines": lr["lines"]}
        arrays["level"] = lr["level"]
    if "watch" in results or "listen" in results:
        try:
            _save(work, meta, arrays)
        except OSError:
            pass   # a study that cannot be cached is still a good study
    if _stopped(stop):
        raise Stopped("stopped")
    errors = [results[k] for k in ("watch_error", "listen_error") if k in results]
    if errors:
        raise next((e for e in errors if not isinstance(e, Stopped)), errors[0])

    st: dict[str, Any] = {"film": str(film)}
    st.update(meta["watch"])
    st.update({k: arrays[k] for k in _ARRAYS_WATCH})
    st.update(meta["listen"])
    st["level"] = arrays["level"]
    st["duration"] = round(st["frames"] / st["fps"], 3) if st["frames"] and st["fps"] else \
        round(len(st["level"]) * BLOCK, 3)
    st["shots"] = shots(st)
    return st


# ------------------------------------------------------------------------------------- shots
def _speech_mask(st: dict) -> np.ndarray:
    n, fps = int(st["frames"]), float(st["fps"])
    mask = np.zeros(n, dtype=bool)
    for w in st.get("words") or []:
        a, b = int(math.floor(w["start"] * fps)), int(math.ceil(w["end"] * fps))
        mask[max(0, a):max(0, min(n, b))] = True
    return mask


def _boundaries(st: dict) -> list[int]:
    """Where shots start: every cut, and the middle of every dissolve or fade not right next to a cut."""
    n = int(st["frames"])
    cuts = sorted(int(c) for c in st.get("cuts") or [] if 0 < int(c) < n)
    marks = list(cuts)
    for a, b in st.get("soft") or []:
        mid = (int(a) + int(b) + 1) // 2
        if 0 < mid < n and all(abs(mid - c) >= MIN_SHOT for c in marks):
            marks.append(mid)
    return [0] + sorted(set(marks))


CREDITS_ZONE = 0.25      # end credits are looked for in the last quarter of the film ...
CREDITS_MINUTES = 20.0   # ... but never further back than this from the end
TITLES_ZONE = 0.15       # title cards are looked for in the first part of the film


def shots(st: dict) -> list[dict]:
    """Per shot: {"index","start","end" (frames, end exclusive),"seconds","motion_mean","motion_peak",
    "bright","sat","dark": bool,"speech": fraction of the shot with words,"credits": bool (looks like
    end credits or titles: dark, low motion, near the end, little speech)}

    motion_peak is the strongest quarter of a second of movement in the shot. A dissolve or fade
    also ends a shot (at its middle), so a shot never holds two different pictures.
    """
    n, fps = int(st["frames"]), float(st["fps"])
    if n <= 0:
        return []
    motion = np.asarray(st["motion"], dtype=np.float64)
    bright = np.asarray(st["bright"], dtype=np.float64)
    sat = np.asarray(st["sat"], dtype=np.float64)
    black = np.asarray(st["black"], dtype=np.float64) if st.get("black") is not None else None
    talk = _speech_mask(st)
    starts = _boundaries(st)
    ends = starts[1:] + [n]
    blackness: dict[int, float] = {}
    span = max(1, int(round(fps / 4)))
    out = []
    for k, (a, b) in enumerate(zip(starts, ends)):
        inner = motion[a + 1:b] if b - a > 1 else motion[a:b]
        if len(inner) >= span:
            peak = float(np.convolve(inner, np.ones(span) / span, mode="valid").max())
        else:
            peak = float(inner.mean()) if len(inner) else 0.0
        mean_b = float(bright[a:b].mean())
        blackness[k] = float(black[a:b].mean()) if black is not None else float(mean_b < DARK)
        out.append({"index": k, "start": int(a), "end": int(b), "seconds": round((b - a) / fps, 3),
                    "motion_mean": round(float(inner.mean()) if len(inner) else 0.0, 4),
                    "motion_peak": round(peak, 4), "bright": round(mean_b, 4),
                    "sat": round(float(sat[a:b].mean()), 4), "dark": mean_b < DARK,
                    "speech": round(float(talk[a:b].mean()), 3), "credits": False})
    _mark_credits(out, [blackness[k] for k in range(len(out))], n, fps)
    return out


def _credit_like(s: dict, black: float) -> bool:
    """End credits: lettering or graphics on black (or a dark picture), nobody speaking, and no more
    movement than animated credits have."""
    return s["speech"] < 0.1 and s["motion_mean"] < 0.15 and (black >= 0.3 or s["bright"] < DARK)


def _title_like(s: dict, black: float) -> bool:
    """A title card: a still, almost entirely black picture (a voice may run over it)."""
    return black >= 0.85 and s["motion_mean"] < 0.01


def _mark_credits(out: list[dict], black: list[float], n: int, fps: float) -> None:
    """Credits come as one block near the end (sometimes with a scene after them), title cards near
    the start; a lone dark quiet shot in the middle of the film is just a dark shot."""
    zone = max(n * (1 - CREDITS_ZONE), n - CREDITS_MINUTES * 60 * fps)
    like = [_credit_like(s, b) and s["end"] > zone for s, b in zip(out, black)]
    seconds = lambda j, k: sum(out[x]["seconds"] for x in range(j, k + 1))   # noqa: E731
    best: tuple[int, int] | None = None
    k = len(out) - 1
    while k >= 0 and out[k]["end"] > zone:
        if not like[k]:
            k -= 1
            continue
        j = k
        # extend backwards; a short shot nobody speaks in may sit between credit shots (a logo, a flash)
        while j - 1 >= 0 and out[j - 1]["end"] > zone and (
                like[j - 1] or (out[j - 1]["speech"] < 0.05 and out[j - 1]["seconds"] <= 4.0
                                and j - 2 >= 0 and like[j - 2])):
            j -= 1
        if best is None or seconds(j, k) > seconds(*best):
            best = (j, k)
        k = j - 1
    if best is not None and seconds(*best) >= 10.0:   # a few dark seconds are a dark moment, not credits
        for x in range(best[0], best[1] + 1):
            out[x]["credits"] = True
    for s, b in zip(out, black):
        if s["start"] < n * TITLES_ZONE and _title_like(s, b):
            s["credits"] = True


# ------------------------------------------------------------------------- picking and trimming
SPIKE_FLOOR = 0.05       # a one-frame jump in movement at least this big ...
SPIKE_RATIO = 2.5        # ... and this many times the movement around it may be a cut nobody found


def _spikes(motion: np.ndarray) -> np.ndarray:
    """Frames whose change from the frame before is suspiciously larger than in the frames around."""
    m = np.asarray(motion, dtype=np.float64)
    n = len(m)
    if n < 3:
        return np.zeros(n, dtype=bool)
    p = np.pad(m, (4, 4), mode="edge")
    win = np.lib.stride_tricks.sliding_window_view(p, 9)
    around = np.median(np.delete(win, 4, axis=1), axis=1)
    return (m > SPIKE_FLOOR) & (m > SPIKE_RATIO * around)


def lively_window(st: dict, start: int, end: int, length: int, margin: int = 2) -> int | None:
    """Start frame of the `length`-frame window inside shot [start, end) with the most motion, keeping
    `margin` frames away from the shot's edges and never containing a cut or a suspicious motion spike
    (a cut the detector might have missed); None if the shot is too short."""
    motion = np.asarray(st["motion"], dtype=np.float64)
    n = len(motion)
    start, end, length, margin = int(start), min(int(end), n), int(length), max(0, int(margin))
    lo, hi = start + margin, end - margin - length
    if length <= 0 or hi < lo:
        return None
    jump = np.zeros(n, dtype=bool)               # jump[i]: the change into frame i looks wrong
    a0, b0 = max(0, start - 8), min(n, end + 8)
    jump[a0:b0] = _spikes(motion[a0:b0])
    for c in st.get("cuts") or []:
        if 0 <= int(c) < n:
            jump[int(c)] = True
    mixed = np.zeros(n, dtype=bool)              # frames inside a dissolve or fade
    for a, b in st.get("soft") or []:
        mixed[max(0, int(a)):min(n, int(b) + 1)] = True
    cj = np.concatenate([[0], np.cumsum(jump)])
    cm = np.concatenate([[0], np.cumsum(mixed)])
    cs = np.concatenate([[0.0], np.cumsum(motion)])
    x = np.arange(lo, hi + 1)
    y = x + length                               # window shows frames x .. y-1
    clean = ((cj[y] - cj[x + 1]) == 0) & ((cm[y] - cm[x]) == 0)
    if not clean.any():
        return None
    score = np.where(clean, cs[y] - cs[x + 1], -np.inf)
    return int(x[int(np.argmax(score))])


PAUSE = 0.05   # seconds between two words that count as a pause


def safe_out(st: dict, t: float, search: float = 0.6) -> float:
    """Nearest time at or after t where no word is being spoken (for clean audio out-points).

    Inside a word, this is the end of the speech if a pause comes within `search` seconds, otherwise
    the end of the word being spoken (the gap between two words)."""
    words = sorted((float(w["start"]), float(w["end"])) for w in st.get("words") or [])
    t = float(t)
    covering = [e for s, e in words if s < t < e]
    if not covering:
        return t
    first_end = max(covering)
    end = first_end
    for s, e in words:
        if e <= end:
            continue
        if s - end >= PAUSE:
            break
        if s <= end + PAUSE:
            end = max(end, e)
    return round(end if end - t <= search + 1e-9 else first_end, 3)


def frame_at(film, frame: int, fps: float, size=(320, 180)) -> bytes:
    """A small JPEG of one frame (for the app's filmstrip and for checks), letterboxed to `size`.

    Frame numbers are the ones watch() uses: frame i is the picture at time i / fps."""
    w, h = int(size[0]), int(size[1])
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=area,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,format=yuvj444p")   # 4:4:4: any size works
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0, int(frame)) / float(fps):.6f}", "-i", str(film),
           "-map", "0:V:0", "-an", "-sn", "-frames:v", "1", "-vf", vf, "-c:v", "mjpeg", "-q:v", "3",
           "-f", "image2pipe", "-"]
    out = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, **_no_window())
    if out.returncode != 0 or not out.stdout:
        msg = [x for x in out.stderr.decode(errors="replace").splitlines() if x.strip()]
        raise RuntimeError(f"could not show frame {frame} of {Path(film).name}" + (f" ({msg[-1]})" if msg else ""))
    return out.stdout


# --------------------------------------------------------------------------- words on the picture
TEXT_WIDTH = 640          # frames are read this wide to look for lettering
TEXT_RULES = ((40, 150), (80, 40), (100, 40))   # (stroke contrast, letters on clear shared lines) that mean lettering


def text_marks(gray: np.ndarray, contrast: float = 40.0) -> int:
    """How many letter-like marks in a grey picture (0-255, about 640 wide) sit in rows with others like them,
    with clear space just above and below: thin strokes at least `contrast` brighter than around them, of
    similar height on a shared baseline, close together, on a line of their own. Credits over the picture
    score in the hundreds; landscapes and faces stay near zero, and textures made of small highlights (grass,
    roof tiles, cobbles) have no clear space around their rows, so they stay low."""
    try:
        import cv2
    except Exception:          # without OpenCV the picture is not read for lettering
        return 0
    g = np.ascontiguousarray(gray, dtype=np.float32)
    top = cv2.morphologyEx(g, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)))
    n, _, stats, _ = cv2.connectedComponentsWithStats((top > contrast).astype(np.uint8), connectivity=8)
    comps = np.array([(x, y, w, h) for x, y, w, h, a in stats[1:]
                      if 3 <= h <= 24 and 1 <= w <= 30 and 4 <= a <= 0.9 * w * h + 1], dtype=np.float64)
    if len(comps) < 3:
        return 0
    x, y, w, h = comps.T
    base = y + h
    same_line = np.abs(base[:, None] - base[None, :]) <= 2
    same_size = np.abs(h[:, None] - h[None, :]) <= np.maximum(2.0, 0.35 * h[:, None])
    dx = np.abs(x[:, None] - x[None, :])
    near = (dx > 0) & (dx <= 2.5 * np.maximum(h[:, None], 6.0))
    lined = np.sum(same_line & same_size & near, axis=1) >= 2
    bw = top > contrast
    rows = bw.shape[0]
    clear = 0
    for i in np.flatnonzero(lined):
        x0, y0, ww, hh = int(x[i]), int(y[i]), int(w[i]), int(h[i])
        above = bw[max(0, y0 - hh // 2 - 2):max(0, y0 - 1), max(0, x0 - 2):x0 + ww + 2]
        below = bw[min(rows, y0 + hh + 1):min(rows, y0 + hh + hh // 2 + 2), max(0, x0 - 2):x0 + ww + 2]
        clear += (above.sum() + below.sum()) < 0.08 * max(1, above.size + below.size)
    return int(clear)


def lettered(gray: np.ndarray) -> bool:
    """True when a grey picture carries lettering (see text_marks and TEXT_RULES)."""
    return any(text_marks(gray, c) >= n for c, n in TEXT_RULES)


def has_text(film, seconds: float) -> bool:
    """True when the picture at this time carries lettering (credits over the picture, the film's own title):
    a trailer shows the film, and puts its own words on its own cards."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, float(seconds)):.3f}", "-i", str(film),
           "-map", "0:V:0", "-an", "-sn", "-frames:v", "1", "-vf", f"scale={TEXT_WIDTH}:-2:flags=area",
           "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=60, **_no_window())
    except (OSError, subprocess.TimeoutExpired):
        return False
    if out.returncode != 0 or len(out.stdout) < TEXT_WIDTH * 2:
        return False
    rows = len(out.stdout) // TEXT_WIDTH
    gray = np.frombuffer(out.stdout[:rows * TEXT_WIDTH], np.uint8).reshape(rows, TEXT_WIDTH)
    return lettered(gray)
