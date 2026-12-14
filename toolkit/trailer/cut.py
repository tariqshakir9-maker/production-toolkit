"""The cutter: turns a plan (brain.py) into a finished video, its sound mix and an editor's timeline.

Picture: every event is made as its own short clip with an exact number of frames (film pieces cut from
the film at the exact frame, title cards drawn by cards.py, black), then all are joined and encoded once.
Sound: mixed here at 48 kHz from the film's own sound and the music: lines brought to one speaking level,
the music dipping under them, hard stops and slams, then made as loud as streaming trailers with a
two-pass loudness pass. The tall phone cut keeps the most of the picture: a 3:4 window that follows where
the action is, over a soft, darkened copy of the same shot.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import cards as _cards
from . import score as _score
from . import sfx as _sfx
from . import timeline as _tl

SR = 48000
SPEECH_DB = -17.0      # every line is brought to this speaking level (loud half of 0.1 s blocks)
LOUDNESS = -15.0       # finished mix, LUFS
PEAK = -2.0            # finished mix, true peak in dBFS (the limiter holds peaks at -2.5, oversampled, for the AAC encoder)


class Stopped(RuntimeError):
    pass


def _nw() -> dict:
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def _run(cmd: list, stop=None, **kw) -> subprocess.CompletedProcess:
    if stop is not None and stop.is_set():
        raise Stopped()
    out = subprocess.run(cmd, capture_output=True, **_nw(), **kw)
    if out.returncode != 0:
        err = out.stderr.decode(errors="replace") if isinstance(out.stderr, bytes) else str(out.stderr)
        lines = [x for x in err.splitlines() if x.strip()]
        raise RuntimeError(f"ffmpeg failed: {lines[-1] if lines else 'unknown error'}")
    return out


def _finished(out: Path, suffix: str, make) -> Path:
    """Write a delivery file through a ".part" file beside it, renamed only once whole; a failed or stopped
    write leaves nothing behind (a ProRes master runs to gigabytes)."""
    tmp = out.with_name(out.stem + ".part" + suffix)
    try:
        make(tmp)
        os.replace(tmp, out)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return out


def rate(fps: float) -> str:
    """ffmpeg's exact rate for a frame rate (23.976 is 24000/1001, not 23.976)."""
    for nominal in (24, 30, 60, 48, 120):
        if abs(fps - nominal * 1000 / 1001) < 0.005:
            return f"{nominal * 1000}/1001"
    if abs(fps - round(fps)) < 0.005:
        return str(int(round(fps)))
    f = Fraction(fps).limit_denominator(1001)
    return f"{f.numerator}/{f.denominator}"


def timebase(fps: float) -> tuple[int, bool]:
    """(integer timebase, ntsc) for the editor's timeline."""
    for nominal in (24, 30, 60, 48):
        if abs(fps - nominal * 1000 / 1001) < 0.005:
            return nominal, True
    return int(round(fps)), False


ENC = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-an"]


# ------------------------------------------------------------------ picture
def _focus(film: str, src: int, n: int, fps: float) -> float:
    """Where the action is across a piece of picture, 0 (left) to 1 (right), for the tall crop."""
    w, h = 96, 40
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{src / fps:.6f}", "-i", film, "-frames:v", str(max(2, n)),
           "-vf", f"setpts=PTS-STARTPTS,scale={w}:{h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        raw = subprocess.run(cmd, capture_output=True, timeout=60, **_nw()).stdout
    except Exception:
        return 0.5
    k = len(raw) // (w * h)
    if k < 2:
        return 0.5
    f = np.frombuffer(raw[:k * w * h], dtype=np.uint8).reshape(k, h, w).astype(np.float32)
    move = np.abs(np.diff(f, axis=0)).mean(axis=(0, 1))          # per column
    detail = f.std(axis=1).mean(axis=0)
    wgt = move / (move.mean() + 1e-6) + 0.5 * detail / (detail.mean() + 1e-6)
    wgt = np.convolve(wgt, np.ones(9) / 9, mode="same")
    x = float((wgt * np.arange(w)).sum() / (wgt.sum() + 1e-6)) / (w - 1)
    return 0.5 + 0.7 * (x - 0.5)                                 # lean towards the middle


def _push(push: tuple[float, int, int] | None) -> str:
    """A slow push in, smooth to a fraction of a pixel: `push` = (how much closer by the piece's last frame,
    the first frame read counted from the piece's own first frame, the piece's length with its handles)."""
    if not push or push[0] <= 0:
        return ""
    z, k0, n = push
    d = f"(1-1/(1+{z:.5f}*(in+{int(k0)})/{max(1, int(n) - 1)}))/2"
    return (f"perspective=x0='W*{d}':y0='H*{d}':x1='W-W*{d}':y1='H*{d}':x2='W*{d}':y2='H-H*{d}':"
            f"x3='W-W*{d}':y3='H-H*{d}':interpolation=cubic:eval=frame,")


def _film_filter(size: tuple[int, int], src_size: tuple[int, int], focus: float = 0.5, tag: str = "",
                 push: tuple[float, int, int] | None = None) -> str:
    W, H = size
    sw, sh = src_size
    if W >= H:   # landscape: the whole picture, letterboxed
        return (f"scale=w={W}:h={H}:force_original_aspect_ratio=decrease:flags=lanczos,{_push(push)}"
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:black,setsar=1")
    # tall: a 3:4 window that follows the action over a soft darkened copy of the shot
    fg_h = int(round(W * 4 / 3 / 2)) * 2
    cw = min(sw, int(round(sh * 3 / 4 / 2)) * 2)
    cx = int(round(max(0, min(sw - cw, focus * sw - cw / 2))))
    bw = int(round(sh * W / H / 2)) * 2
    bx = int(round(max(0, min(sw - bw, focus * sw - bw / 2))))
    y = (H - fg_h) // 2
    t = tag
    return (f"split=2[{t}a][{t}b];[{t}a]crop={min(sw, bw)}:{sh}:{bx}:0,scale={W}:{H}:flags=bilinear,"
            f"gblur=sigma=28,eq=brightness=-0.16:saturation=0.8[{t}bg];"
            f"[{t}b]crop={cw}:{sh}:{cx}:0,scale={W}:{fg_h}:flags=lanczos[{t}fg];[{t}bg][{t}fg]overlay=0:{y},"
            f"{_push(push)}setsar=1")


def _hash(*parts) -> str:
    return hashlib.sha1(json.dumps(parts, default=str).encode("utf-8")).hexdigest()[:16]


def _handles(e: dict) -> tuple[int, int]:
    return int(e.get("x_in", 0) or 0), int(e.get("x_out", 0) or 0)


def _card_clip(e: dict, plan: dict, work: Path, stop) -> Path:
    """A title card drawn whole, with the frames its dissolves borrow (cards are drawn, so they always have them)."""
    W, H = plan["size"]
    xi, xo = _handles(e)
    n = e["frames"] + xi + xo
    key = _hash("card", e["kind"], e["text"], e.get("sub"), n, plan["fps"], W, H)
    out = work / f"card_{key}.mp4"
    if out.is_file() and count_frames(out) == n:
        return out
    tmp = out.with_name(out.stem + ".part.mp4")
    _cards.write_card(tmp, e["kind"], e["text"], n, fps=plan["fps"], size=(W, H), sub=e.get("sub"))
    os.replace(tmp, out)
    return out


def _source(e: dict, k0: int, k1: int, plan: dict, film: str, src_size: tuple[int, int], cards: dict, label: str,
            tag: str) -> tuple[list[str], str]:
    """Frames [k0, k1) of one piece's picture (counted from the first frame its dissolve borrows), as ffmpeg
    input arguments and a filter chain from input `label` to output `[tag]`."""
    fps, (W, H) = plan["fps"], plan["size"]
    r = rate(fps)
    n = k1 - k0
    if e["type"] == "black":
        return (["-f", "lavfi", "-i", f"color=c=black:s={W}x{H}:r={r}"],
                f"[{label}]trim=end_frame={n},setpts=PTS-STARTPTS,format=yuv420p[{tag}]")
    if e["type"] == "card":
        return (["-i", str(cards[id(e)])],
                f"[{label}]trim=start_frame={k0}:end_frame={k1},setpts=PTS-STARTPTS,format=yuv420p[{tag}]")
    xi, xo = _handles(e)
    start = (e["src"] - xi + k0) / fps
    push = (float(e["push"]), k0, e["frames"] + xi + xo) if e.get("push") else None
    vf = _film_filter((W, H), src_size, e.get("focus", 0.5), tag=tag + "_", push=push)
    return (["-ss", f"{start:.6f}", "-i", film],
            f"[{label}]{vf},trim=end_frame={n},setpts=PTS-STARTPTS,format=yuv420p[{tag}]")


def _segments(plan: dict) -> list[tuple]:
    """The finished picture as a run of segments: ("body", i) for the part of piece i shown on its own, and
    ("mix", i) for the dissolve from piece i into piece i + 1. Their lengths add up to the cut exactly."""
    ev = plan["events"]
    out = []
    for i, e in enumerate(ev):
        xi, xo = _handles(e)
        if e["frames"] - xi - xo > 0:
            out.append(("body", i, e["frames"] - xi - xo))
        if xo and i + 1 < len(ev):
            out.append(("mix", i, 2 * xo))
    return out


def _fade_filter(e: dict, body_len: int, fps: float) -> str:
    """Fades to or from black inside a piece (beside a black gap), on its own part only."""
    parts = []
    fi, fo = int(e.get("fade_in", 0) or 0), int(e.get("fade_out", 0) or 0)
    if fi:
        parts.append(f"fade=t=in:st=0:d={min(fi, body_len) / fps:.4f}")
    if fo:
        parts.append(f"fade=t=out:st={max(0, body_len - fo) / fps:.4f}:d={min(fo, body_len) / fps:.4f}")
    return ",".join(parts)


def _segment(seg: tuple, plan: dict, film: str, src_size: tuple[int, int], cards: dict, work: Path, stop) -> Path:
    kind, i, n = seg
    ev, fps = plan["events"], plan["fps"]
    r = rate(fps)
    e = ev[i]
    xi, xo = _handles(e)
    if kind == "body":
        args, graph = _source(e, 2 * xi, xi + e["frames"] - xo, plan, film, src_size, cards, "0:v", "s")
        fade = _fade_filter(e, n, fps)
        if fade:
            graph = graph[:-len("[s]")] + "," + fade + "[s]"
    else:   # a dissolve, centred on the cut: the end of piece i melts into the start of piece i + 1
        b = ev[i + 1]
        h = xo
        a_args, a_graph = _source(e, xi + e["frames"] - h, xi + e["frames"] + h, plan, film, src_size, cards,
                                  "0:v", "s")
        b_args, b_graph = _source(b, 0, 2 * h, plan, film, src_size, cards, "0:v", "s")
        key = _hash("mix", a_args, a_graph, b_args, b_graph, n, plan["size"],
                    os.path.getsize(film) if os.path.isfile(film) else 0)
        out = work / f"mix_{key}.mp4"
        if out.is_file() and count_frames(out) == n:
            return out
        # both sides are read as plain frames and mixed here, frame by frame, with exact weights
        W, H = plan["size"]
        size = W * H * 3 // 2
        sides = []
        for args, graph in ((a_args, a_graph), (b_args, b_graph)):
            raw = _run(["ffmpeg", "-nostdin", "-v", "error"] + args + ["-filter_complex", graph, "-map", "[s]",
                                                                      "-frames:v", str(n), "-f", "rawvideo",
                                                                      "-pix_fmt", "yuv420p", "-"], stop).stdout
            if len(raw) < n * size:
                raise RuntimeError(f"a dissolve could read only {len(raw) // size} of its {n} frames")
            sides.append(np.frombuffer(raw[:n * size], dtype=np.uint8).reshape(n, size))
        w = ((np.arange(n, dtype=np.float32) + 0.5) / n)[:, None]
        mixed = np.clip(np.rint(sides[0] * (1.0 - w) + sides[1] * w), 0, 255).astype(np.uint8)
        tmp = out.with_name(out.stem + ".part.mp4")
        _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}",
              "-r", r, "-i", "-", "-frames:v", str(n), "-r", r] + ENC + [str(tmp)], stop, input=mixed.tobytes())
        os.replace(tmp, out)
        return out
    key = _hash(kind, args, graph, n, plan["size"], os.path.getsize(film) if os.path.isfile(film) else 0)
    out = work / f"{kind}_{key}.mp4"
    if out.is_file() and count_frames(out) == n:
        return out
    tmp = out.with_name(out.stem + ".part.mp4")
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + args + ["-filter_complex", graph, "-map", "[s]",
                                                              "-frames:v", str(n), "-r", r] + ENC + [str(tmp)], stop)
    os.replace(tmp, out)
    return out


def count_frames(path: Path) -> int:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                          "stream=nb_read_packets", "-of", "csv=p=0", str(path)], capture_output=True, text=True, **_nw())
    try:
        return int(out.stdout.strip().split(",")[0])
    except ValueError:
        return -1


def picture(plan: dict, film: str, src_size: tuple[int, int], work: Path, progress=None,
            stop=None) -> tuple[list[Path], list[Path | None]]:
    """The finished picture as segments (each checked for its exact frame count) to join in order, and for
    each piece its drawn title card (with handles) where it is one, for the editor's timeline."""
    work.mkdir(parents=True, exist_ok=True)
    W, H = plan["size"]
    events = plan["events"]
    if W < H:
        for e in events:
            if e["type"] == "film":
                xi, xo = _handles(e)
                e["focus"] = round(_focus(film, e["src"] - xi, e["frames"] + xi + xo, plan["fps"]), 3)
    workers = max(1, min(4, (os.cpu_count() or 2) // 2))
    cards: dict[int, Path] = {}
    card_events = [e for e in events if e["type"] == "card"]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for e, path in zip(card_events, pool.map(lambda e: _card_clip(e, plan, work, stop), card_events)):
            cards[id(e)] = path
    segs = _segments(plan)
    done = 0
    paths: list[Path] = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for path in pool.map(lambda sg: _segment(sg, plan, film, src_size, cards, work, stop), segs):
            paths.append(path)
            done += 1
            if progress:
                progress(done / len(segs))
    for sg, path in zip(segs, paths):
        got = count_frames(path)
        if got != sg[2]:
            raise RuntimeError(f"a piece of picture came out {got} frames long instead of {sg[2]}")
    if sum(sg[2] for sg in segs) != plan["total"]:
        raise RuntimeError("the pieces of picture do not add up to the length of the cut")
    return paths, [cards.get(id(e)) for e in events]


# ------------------------------------------------------------------ sound
def audio(path: str, start: float, seconds: float) -> np.ndarray:
    """Stereo 48 kHz float32 samples of any file from `start` for `seconds` (silence where there is none)."""
    n = int(round(seconds * SR))
    if n <= 0 or not path:
        return np.zeros((max(0, n), 2), dtype=np.float32)
    pre = 0
    if start < 0:
        pre, seconds, start = int(round(-start * SR)), seconds + start, 0.0
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.6f}", "-t", f"{max(0.0, seconds) + 0.05:.6f}",
           "-i", path, "-vn", "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, **_nw()).stdout
    x = np.frombuffer(raw[: len(raw) // 8 * 8], dtype=np.float32).reshape(-1, 2)
    out = np.zeros((n, 2), dtype=np.float32)
    m = min(n - pre, len(x))
    if m > 0:
        out[pre:pre + m] = x[:m]
    return out


def speech_level(x: np.ndarray) -> float:
    """Loudness of the loud half of a clip: the talking, not the gaps between words."""
    mono = x.mean(axis=1) if x.ndim == 2 else x
    w = SR // 10
    if len(mono) < w:
        return float(20 * np.log10(np.sqrt(np.mean(mono ** 2)) + 1e-9))
    r = np.sqrt(np.mean(mono[: len(mono) // w * w].reshape(-1, w) ** 2, axis=1))
    top = np.sort(r)[len(r) // 2:]
    return float(20 * np.log10(np.sqrt(np.mean(top ** 2)) + 1e-9))


def _ramp(x: np.ndarray, fade_in: float, fade_out: float, shape: float = 1.0) -> np.ndarray:
    a, b = int(fade_in * SR), int(fade_out * SR)
    if a > 0:
        x[:a] *= (np.linspace(0, 1, a, dtype=np.float32) ** shape)[:, None]
    if b > 0:
        x[-b:] *= (np.linspace(1, 0, b, dtype=np.float32) ** shape)[:, None]
    return x


def duck_db(clean_db: float) -> float:
    """How far the music dips under a line: deeper when the line carries its own music or noise."""
    return -13.0 - 1.5 * max(0.0, min(8.0, 8.0 - clean_db))


_ROOTS: dict = {}


def _music_root(music: dict) -> float:
    """The key of the music under the cuts (the same for every cut of a film), for tuning the braams."""
    key = (music.get("source"), round(float(music.get("start", 0.0)), 2))
    if key not in _ROOTS:
        start = float(music.get("start", 0.0))
        seconds = max(4.0, min(60.0, float(music.get("end", start + 30.0)) - start))
        _ROOTS[key] = _sfx.key_root(audio(music["source"], start, seconds))[0]
    return _ROOTS[key]


def _speech_spans(plan: dict) -> list[tuple[float, float]]:
    """Where words are heard in the cut, in seconds of the cut."""
    fps = plan["fps"]
    out = []
    for e in plan["events"]:
        if e["type"] == "film" and e.get("sound") and e.get("speech"):
            off = e["rec"] / fps - e["src"] / fps
            out.append((e["speech"][0] + off, e["speech"][1] + off))
    return out


def _gate(n: int, spans, level: float, pad: float = 0.08, ramp: float = 0.06) -> np.ndarray:
    """A gain line that sits at `level` inside the spans (padded) and 1 outside, with short ramps."""
    g = np.ones(n, dtype=np.float32)
    r = max(1, int(ramp * SR))
    for a, b in spans:
        i, j = max(0, int((a - pad) * SR)), min(n, int((b + pad) * SR))
        if j <= i:
            continue
        g[i:j] = np.minimum(g[i:j], level)
        lo = max(0, i - r)
        g[lo:i] = np.minimum(g[lo:i], np.linspace(1, level, i - lo, dtype=np.float32))
        hi = min(n, j + r)
        g[j:hi] = np.minimum(g[j:hi], np.linspace(level, 1, hi - j, dtype=np.float32))
    return g


def _arc(plan: dict, n: int) -> np.ndarray:
    """The music's shape over the cut, as trailers build: quieter under the first act, climbing to the fast
    part, fullest in it; the title a little up again. Linear gains, one per sample."""
    fps = plan["fps"]
    g = np.ones(n, dtype=np.float32)
    body = [e for e in plan["events"] if e.get("beat") is not None]
    if not body:
        return g
    t0 = body[0]["rec"] / fps
    t_end = (body[-1]["rec"] + body[-1]["frames"]) / fps
    fast = next((e for e in body if e.get("role") in ("rush", "shout")), None)
    if fast is None:
        return g
    t_fast = fast["rec"] / fps
    a, b, c = int(t0 * SR), int(t_fast * SR), min(n, int(t_end * SR))
    if b > a:
        g[a:b] = 10 ** (np.linspace(ARC_START_DB, 0.0, b - a, dtype=np.float32) / 20)
    g[b:c] = 10 ** (ARC_FAST_DB / 20)
    g[c:] = 10 ** (ARC_TITLE_DB / 20)
    return g


def _sidechain(n: int, hits: list[float], depth_db: float = -4.0) -> np.ndarray:
    """The music makes room for each big hit: down fast, back up over a third of a second."""
    g = np.ones(n, dtype=np.float32)
    d = 10 ** (depth_db / 20)
    att, hold, rel = int(0.008 * SR), int(0.08 * SR), int(0.35 * SR)
    shape = np.concatenate([np.linspace(1, d, att), np.full(hold, d), d + (1 - d) * (1 - np.exp(-np.linspace(0, 4, rel)))])
    for t in hits:
        i = int(t * SR) - att
        if i >= n:
            continue
        lo = max(0, i)
        seg = shape[lo - i: lo - i + (n - lo)]
        g[lo:lo + len(seg)] = np.minimum(g[lo:lo + len(seg)], seg.astype(np.float32))
    return g


COLD_DB = -2.0           # the opening scene sits a little under the rest, so the trailer has somewhere to go
SCORE_DB = -1.0          # Cutline's own score (its loud half) against where a film's score would sit
ARC_START_DB = -4.0      # the music under the first act, against where it is in the climb's last moment
ARC_FAST_DB = 1.5        # the fast part
ARC_TITLE_DB = 1.0       # the music back under the title
DESIGN_UNDER_WORDS = 10 ** (-11.0 / 20)    # the sound design tucks this far under every word


def mix(plan: dict, film: str, music: dict, bed_db: float = -18.0, stop=None, design: bool = True,
        stems: dict | None = None) -> tuple[np.ndarray, list[dict]]:
    """The cut's sound before mastering, and a note of each line's level and gain. With `design`, the trailer
    sound design (sfx.py) is laid in, the music takes the trailer's shape and makes room for the big hits;
    `stems`, when given, gets the design track itself ("design") for the editor's timeline."""
    fps = plan["fps"]
    total = int(round(plan["total"] / fps * SR))
    out = np.zeros((total + SR, 2), dtype=np.float32)
    report = []
    duck = np.ones(len(out), dtype=np.float32)
    for e in plan["events"]:
        if stop is not None and stop.is_set():
            raise Stopped()
        if e["type"] != "film" or not e.get("sound"):
            continue
        t_src = e.get("a0", (e["src"] + e.get("audio_in", 0)) / fps)
        secs = e.get("a1", (e["src"] + e.get("audio_out", e["frames"])) / fps) - t_src
        x = audio(film, t_src, secs)
        lvl = speech_level(x)
        gain = max(-12.0, min(10.0, SPEECH_DB - lvl + (COLD_DB if design and e["role"] == "cold" else 0.0)))
        e["gain_db"] = round(gain, 1)
        # the sound eases in and out with the picture's dissolves and fades (never into a word, see below)
        fi = max(0.05, 2 * e.get("x_in", 0) / fps, e.get("fade_in", 0) / fps, e.get("dip_in", 0) / fps)
        fo = max(0.08, 2 * e.get("x_out", 0) / fps, e.get("fade_out", 0) / fps, e.get("dip_out", 0) / fps)
        if e.get("speech"):             # fades end before the first word and start after the last one
            fi = min(fi, max(0.01, e["speech"][0] - t_src))
            fo = min(fo, max(0.01, t_src + secs - e["speech"][1]))
        x = _ramp(x * np.float32(10 ** (gain / 20)), min(fi, secs / 3), min(fo, secs / 3))
        at = int(round((e["rec"] / fps + t_src - e["src"] / fps) * SR))
        out[at:at + len(x)] += x[: max(0, len(out) - at)]
        report.append({"line": e.get("line", ""), "at": round(at / SR, 2), "level_db": round(lvl, 1),
                       "gain_db": round(gain, 1), "role": e["role"]})
        if e["role"] in ("bite", "shout"):
            d = 10 ** (duck_db(e.get("clean_db", 8.0)) / 20)
            a, z, r = int((at / SR - 0.12) * SR), at + len(x) - int(0.05 * SR), int(0.2 * SR)
            a = max(0, a)
            duck[a:a + r] = np.minimum(duck[a:a + r], np.linspace(1, d, len(duck[a:a + r]), dtype=np.float32))
            duck[a + r:z] = np.minimum(duck[a + r:z], d)
            duck[z:z + r] = np.minimum(duck[z:z + r], np.linspace(d, 1, len(duck[z:z + r]), dtype=np.float32))
    if plan.get("music") and music.get("kind") != "none" and music.get("source"):
        segs = []
        for m in plan["music"]:
            x = audio(music["source"], m["src"], m["frames"] / fps)
            segs.append((m, x))
        ref = next((speech_level(x) for m, x in segs if m["role"] == "bed" and len(x)), None)
        if ref is None and segs:
            ref = speech_level(segs[0][1])
        gain = 10 ** ((bed_db - (ref if ref is not None else bed_db)) / 20)
        root = _music_root(music)
        placed = _sfx.design(plan) if design else []
        shape = _arc(plan, len(out)) if design else np.ones(len(out), dtype=np.float32)
        big = [s["at"] for s in placed if s["sound"] in ("impact", "braam") and s["db"] >= -7.0]
        shape *= _sidechain(len(out), big)
        for m, x in segs:
            x = _ramp(x * np.float32(gain), m.get("fade_in", 0.004), m.get("fade_out", 0.07),
                      1.6 if m["role"] == "tail" else 2.0)
            at = int(round(m["at"] / fps * SR))
            seg = out[at:at + len(x)]
            seg += x[: len(seg)] * (duck[at:at + len(seg)] * shape[at:at + len(seg)])[:, None]
    else:
        root = 49.0
        placed = _sfx.design(plan) if design else []
        x = _score.render(plan, len(out)) if design and music.get("kind") == "none" else None
        if x is not None:      # no music in the film: Cutline's own score, ducked like a film's (it builds by itself)
            root = _score.ROOT
            body = [e for e in plan["events"] if e.get("beat") is not None]
            a = int(body[0]["rec"] / fps * SR) if body else 0
            b = int((body[-1]["rec"] + body[-1]["frames"]) / fps * SR) if body else len(x)
            ref = speech_level(x[a:max(a + SR, b)])
            shape = _sidechain(len(out), [s["at"] for s in placed if s["sound"] in ("impact", "braam") and s["db"] >= -7.0])
            x = x * np.float32(10 ** ((bed_db + SCORE_DB - ref) / 20)) * (duck * shape)[:, None]
            out += x
            plan["score"] = f"Cutline orchestra in {_score.KEY}"
            if stems is not None:
                stems["score"] = x[:total]
    if design and placed:
        fx, placed = _sfx.bus(plan, root, len(out))
        fx *= _gate(len(out), _speech_spans(plan), DESIGN_UNDER_WORDS)[:, None]
        out += fx
        plan["design"] = placed
        plan["design_root"] = _sfx.note_name(root)
        if stems is not None:
            stems["design"] = fx[:total]
    return out[:total], report


def _measure(inp: list[str], stop=None) -> tuple[float, float]:
    """Integrated loudness (LUFS) and true peak (dBTP) of a sound."""
    out = _run(["ffmpeg", "-nostdin", "-hide_banner"] + inp + ["-af", f"loudnorm=I={LOUDNESS}:TP={PEAK}:LRA=14:"
                                                               "print_format=json", "-f", "null", "-"], stop)
    err = out.stderr.decode(errors="replace")
    m = json.loads(err[err.rindex("{"): err.rindex("}") + 1])

    def num(x):
        try:
            v = float(x)
        except (TypeError, ValueError):
            return -99.0
        return v if math.isfinite(v) else -99.0
    return num(m.get("input_i")), num(m.get("input_tp"))


LIMIT_DB = -2.5      # the limiter's ceiling, worked out at four times the sample rate so peaks between samples count


def master(raw: np.ndarray, work: Path, stop=None) -> Path:
    """Loudness to the target with one clean gain change and a peak limiter, measured again after and set right
    (a limiter that works hard takes some loudness with it, so the gain is raised by what it took)."""
    work.mkdir(parents=True, exist_ok=True)
    src = work / "sound_raw.f32"
    src.write_bytes(np.ascontiguousarray(raw, dtype=np.float32).tobytes())
    inp = ["-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", str(src)]
    wav = work / "sound.wav"
    level, _ = _measure(inp, stop)
    gain = 0.0 if level <= -70 else max(-30.0, min(30.0, LOUDNESS - level))
    ceiling = 10 ** (LIMIT_DB / 20)
    for _ in range(4):
        chain = (f"volume={gain:.2f}dB,aresample={SR * 4},"
                 f"alimiter=limit={ceiling:.4f}:attack=5:release=80:level=false,aresample={SR}")
        _run(["ffmpeg", "-nostdin", "-v", "error", "-y"] + inp + ["-af", chain, "-ar", str(SR), "-c:a", "pcm_s24le",
                                                                  str(wav)], stop)
        got, _ = _measure(["-i", str(wav)], stop)
        if got <= -70 or abs(LOUDNESS - got) <= 0.3:
            break
        gain = max(-30.0, min(36.0, gain + (LOUDNESS - got)))
    src.unlink(missing_ok=True)
    return wav


# ------------------------------------------------------------------ finishing
def join(clips: list[Path], sound: Path, out: Path, fps: float, stop=None) -> Path:
    lst = clips[0].parent / "list.txt"
    lst.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    r = rate(fps)
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(sound),
          "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
          "-r", r, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
          "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", str(out)], stop)
    return out


def textless(plan: dict) -> dict:
    """The same cut with every title card left out (black in its place, dissolves into it become fades): the
    textless version distributors ask for, so the cards can be set again in another language."""
    out = copy.deepcopy(plan)
    for e in out["events"]:
        if e["type"] == "card":
            e["type"] = "black"
            e["was_card"] = True
    return out


def feed(video: Path, out: Path, fps: float, stop=None) -> Path:
    """The tall cut as a 4:5 post for Instagram and Facebook feeds (1080 x 1350): the middle of the 9:16
    frame, where the picture, the cards and the captions sit; the soft fill above and below is left out."""
    return _finished(out, ".mp4", lambda tmp: _run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video), "-vf",
         "crop=iw:trunc(iw*5/8)*2:0:(ih-trunc(iw*5/8)*2)/2,scale=1080:1350:flags=lanczos,setsar=1",
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p", "-r", rate(fps),
         "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "copy",
         "-movflags", "+faststart", str(tmp)], stop))


def master_mov(clips: list[Path], sound: Path, out: Path, fps: float, stop=None) -> Path:
    """A delivery master: Apple ProRes 422 HQ, 10-bit 4:2:2, with the mix as 24-bit 48 kHz stereo PCM in a
    QuickTime file (what Apple TV and most distributors ask a trailer to be delivered as)."""
    lst = clips[0].parent / "list_master.txt"
    lst.write_text("".join(f"file '{c.name}'\n" for c in clips), encoding="utf-8")
    r = rate(fps)
    return _finished(out, ".mov", lambda tmp: _run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(lst), "-i", str(sound),
         "-map", "0:v:0", "-map", "1:a:0", "-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0",
         "-pix_fmt", "yuv422p10le", "-r", r, "-colorspace", "bt709", "-color_primaries", "bt709",
         "-color_trc", "bt709", "-c:a", "pcm_s24le", "-ar", str(SR), "-ac", "2", str(tmp)], stop))


def _poster_score(rgb) -> float:
    """How well a frame works as a poster: lit, colourful, crisp (not caught mid-blur), not murky or blown out."""
    import numpy as np
    a = rgb.astype(np.float32) / 255.0
    luma = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    m, contrast = float(luma.mean()), float(luma.std())
    colour = float((a.max(axis=2) - a.min(axis=2)).mean())
    crisp = float(np.abs(np.diff(luma, axis=0)).mean() + np.abs(np.diff(luma, axis=1)).mean())
    score = min(contrast / 0.22, 1.0) + 0.8 * min(colour / 0.35, 1.0) + 0.8 * min(crisp / 0.06, 1.0)
    score -= 2.0 * max(0.0, 0.2 - m) / 0.2 + max(0.0, m - 0.75) / 0.25
    return score


def _frame_at(video: Path, t: float, w: int = 160):
    import numpy as np
    try:
        raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v",
                              "1", "-vf", f"scale={w}:-2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                             capture_output=True, timeout=60, **_nw()).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if not raw or len(raw) % (w * 3):
        return None
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, w, 3)


def poster(video: Path, plan: dict, out: Path, avoid: set | None = None) -> Path:
    """A poster frame: the best-looking moment among the cut's big shots and spoken pieces (lit, colourful,
    crisp), preferring one the other cuts' posters have not used (`avoid` holds their film frames and gains
    this one); the title card if no shot will do."""
    fps = plan["fps"]
    shots = [e for e in plan["events"] if e["type"] == "film" and e.get("role") in ("big", "cold", "bite", "button")]
    best, best_score = None, -1e9
    for e in shots[:14]:
        mid = e["frames"] // 2
        rgb = _frame_at(video, (e["rec"] + mid) / fps)
        if rgb is None:
            continue
        score = _poster_score(rgb) + (0.25 if e.get("role") == "big" else 0.0)
        if avoid and any(abs(int(e["src"]) + mid - a) < 2 * fps for a in avoid):
            score -= 0.6
        if score > best_score:
            best, best_score = e, score
    pick = best or next((e for e in plan["events"] if e["type"] == "card" and e["kind"] == "title"), None)
    t = (pick["rec"] + pick["frames"] // 2) / fps if pick else 1.0
    if best is not None and avoid is not None:
        avoid.add(int(best["src"]) + best["frames"] // 2)
    W, H = plan["size"]
    scale = "scale=640:-2" if W >= H else "scale=-2:640"
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
          "-vf", scale, "-q:v", "3", str(out)])
    return out


def write_wav(x: np.ndarray, path: Path) -> Path:
    """Stereo float samples to a 24-bit 48 kHz WAV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-",
          "-c:a", "pcm_s24le", str(path)], input=np.ascontiguousarray(x, dtype=np.float32).tobytes())
    return path


def editor_timeline(plan: dict, film: str, st: dict, music: dict, clips: list[Path], folder: Path,
                    design: np.ndarray | None = None, score: np.ndarray | None = None) -> Path:
    """Final Cut XML, EDL and OTIO of the cut, with its title cards beside them, for Premiere or Resolve.
    `design`, the cut's sound design, goes on its own track as a WAV beside the timeline, and so does
    `score`, Cutline's own music when the film had none."""
    folder.mkdir(parents=True, exist_ok=True)
    cards_dir = folder / "cards"
    cards_dir.mkdir(exist_ok=True)
    fps = plan["fps"]
    tb, ntsc = timebase(fps)
    W, H = plan["size"]
    name = f"{plan['title']} - {plan['label']}"
    fit = "fit" if W >= H else "fill"
    film_abs = str(Path(film).resolve())
    video, film_sound, music_track = [], [], []
    for i, (e, clip) in enumerate(zip(plan["events"], clips)):
        if e["type"] == "black":
            continue
        if e["type"] == "card":
            dst = cards_dir / f"{i:02d} {e['kind']}.mp4"
            shutil.copyfile(clip, dst)
            xi, xo = _handles(e)
            video.append({"name": f"Card: {e['text']}"[:60], "kind": "card", "file": str(dst.resolve()),
                          "src_in": xi, "src_out": xi + e["frames"], "rec_in": e["rec"],
                          "media_frames": e["frames"] + xi + xo,
                          "media_width": W, "media_height": H, "fit": "fit", "x_in": xi, "x_out": xo})
            continue
        label = {"cold": "Cold open", "bite": "Line", "shout": "Line", "button": "Button", "big": "Shot",
                 "rush": "Rush"}.get(e["role"], "Shot")
        nm = f"{label}: {e['line']}" if e.get("line") else f"{label} {e['src'] / fps:.1f}s"
        video.append({"name": nm[:60], "kind": "film", "file": film_abs, "src_in": e["src"],
                      "src_out": e["src"] + e["frames"], "rec_in": e["rec"], "media_frames": int(st["frames"]),
                      "media_width": int(st["width"]), "media_height": int(st["height"]), "fit": fit,
                      "x_in": int(e.get("x_in", 0)), "x_out": int(e.get("x_out", 0))})
        if e.get("sound"):
            a_in, a_out = e.get("audio_in", 0), e.get("audio_out", e["frames"])
            a_in = max(a_in, -e["rec"], -e["src"])
            film_sound.append({"name": nm[:60], "kind": "film", "file": film_abs, "src_in": e["src"] + a_in,
                               "src_out": e["src"] + a_out, "rec_in": e["rec"] + a_in,
                               "media_frames": int(st["frames"]),
                               "gain_db": max(-60.0, min(6.0, float(e.get("gain_db", 0.0)))),
                               "fade_in": 1, "fade_out": 1})
    if plan.get("music") and music.get("source"):
        src_file = str(Path(music["source"]).resolve())
        media = int(math.floor(float(music.get("duration", 0)) * fps))
        for m in plan["music"]:
            s_in, rec_in, n = int(round(m["src"] * fps)), m["at"], m["frames"]
            if s_in < 0:                       # never before the start of the file
                rec_in, n, s_in = rec_in - s_in, n + s_in, 0
            if n <= 0:
                continue
            music_track.append({"name": "Music" if m["role"] == "bed" else "Music (title)", "kind": "film",
                                "file": src_file, "src_in": s_in, "src_out": min(media, s_in + n),
                                "rec_in": rec_in, "media_frames": media, "gain_db": -4.0})
    sound_tracks: list[list] = []         # J- and L-cuts can overlap by a few frames: spread over tracks
    for ev_ in sorted(film_sound, key=lambda x: x["rec_in"]):
        for trk in sound_tracks:
            last = trk[-1]
            if last["rec_in"] + last["src_out"] - last["src_in"] <= ev_["rec_in"]:
                trk.append(ev_)
                break
        else:
            sound_tracks.append([ev_])
    design_track = []
    for x, label in ((score, "Music (Cutline orchestra)"), (design, "Sound design")):
        if x is None or not len(x):
            continue
        wav = write_wav(x, folder / f"{'Music' if x is score else 'Sound design'}.wav")
        n = min(plan["total"], int(len(x) / SR * fps))
        if n > 0:
            trk = music_track if x is score else design_track
            trk.append({"name": label, "kind": "film", "file": str(wav.resolve()), "src_in": 0,
                        "src_out": n, "rec_in": 0, "media_frames": n, "gain_db": 0.0})
    tl = {"name": name, "fps": tb, "ntsc": ntsc, "width": W, "height": H, "duration": plan["total"],
          "video": video, "audio": [t for t in sound_tracks + [music_track, design_track] if t],
          "markers": [{"frame": m["at"], "name": "Music in" if m["role"] == "bed" else "Title"} for m in plan.get("music", [])]}
    base = folder / plan["label"]
    xml = _tl.write_fcp7_xml(tl, base.with_suffix(".xml"))
    _tl.write_edl(tl, base.with_suffix(".edl"))
    _tl.write_otio(tl, base.with_suffix(".otio"))
    (folder / "timeline.json").write_text(json.dumps(tl, indent=1), encoding="utf-8")
    (folder / "READ ME.txt").write_text(
        f"{name}\n\n"
        f"Import {plan['label']}.xml into Premiere Pro (File > Import) or DaVinci Resolve (File > Import > Timeline).\n"
        f"{plan['label']}.otio is the same cut for Resolve 18.5 or newer. {plan['label']}.edl is the picture as a\n"
        "CMX3600 EDL for Avid Media Composer and other systems (picture only, with the same cross dissolves).\n"
        "The hits, risers and braams are on their own track (Sound design.wav), made by Cutline, free to use.\n"
        "The slow push-ins on held shots are in the finished video only; add them back with Scale if you want them.\n"
        "The film is linked where it was when the cut was made; the title cards are in the cards folder.\n"
        "Drop your polished timeline back into Cutline (Teach it) and it learns from your changes.\n",
        encoding="utf-8")
    return xml
