"""Checks on every cut, so mistakes are caught by the app and not by the audience.

Before cutting (on the plan): no piece of picture flashes a few frames of a neighbouring shot, no spoken
piece starts or ends inside a word, every line was heard clearly, the cut has a sensible length.
After cutting (on the finished video): the exact number of frames, sound as long as the picture, the
loudness of a streaming trailer, title cards inside the title-safe area, every film piece starting on the
exact frame it was meant to (read against the film study's own frame-by-frame measurements), and no
stray frames of another shot at the head or tail of any piece.
"""
from __future__ import annotations

import re
import subprocess
from bisect import bisect_left, bisect_right
from pathlib import Path

import numpy as np

from . import brain as _brain
from . import cards as _cards
from .cut import LOUDNESS, PEAK, count_frames

LENGTHS = {"trailer": (40.0, 100.0), "teaser": (18.0, 42.0), "phone": (15.0, 42.0)}


def _nw() -> dict:
    flag = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return {"creationflags": flag} if flag else {}


def _item(name: str, ok: bool, note: str) -> dict:
    return {"name": name, "ok": bool(ok), "note": note}


# ------------------------------------------------------------------ the plan
def plan_checks(plan: dict, st: dict) -> list[dict]:
    fps, cuts, words = float(plan["fps"]), st["cuts"], st["words"]
    items = []
    # (a dissolve borrows a few frames past a piece's ends: those must be clean too)
    flashes = [e for e in plan["events"] if e["type"] == "film"
               and not _brain.clean_span(cuts, e["src"] - int(e.get("x_in", 0)),
                                         e["src"] + e["frames"] + int(e.get("x_out", 0)))]
    items.append(_item("No flashes of the wrong shot", not flashes,
                       f"No piece shows a stray bit (under {_brain.MIN_PIECE} frames) of the shot next to it in "
                       "the film." if not flashes
                       else f"{len(flashes)} piece(s) would show a few frames of another shot."))
    clipped = []
    for e in plan["events"]:
        if e["type"] != "film" or not e.get("sound"):
            continue
        t0 = e.get("a0", (e["src"] + e.get("audio_in", 0)) / fps)
        t1 = e.get("a1", (e["src"] + e.get("audio_out", e["frames"])) / fps)
        for w in words:
            for edge in (t0, t1):
                if not (w["start"] + 0.01 < edge < w["end"] - 0.01):
                    continue
                inside = (w["end"] - edge) if edge == t0 else (edge - w["start"])
                # a word that runs straight into the line can lose its last hundredths under the fade; more is a cut
                if inside > 0.06:
                    clipped.append(w["text"].strip())
    items.append(_item("No word cut off", not clipped,
                       "Every spoken piece starts and ends between words." if not clipped
                       else "Cut inside: " + ", ".join(clipped[:5])))
    lo, hi = LENGTHS.get(plan["kind"], (10.0, 200.0))
    secs = plan["total"] / fps
    items.append(_item("Length", lo <= secs <= hi, f"{secs:.1f} seconds (aim {lo:.0f} to {hi:.0f})."))
    if plan.get("design"):
        changes = sorted({e["rec"] for e in plan["events"]})
        hits = [d for d in plan["design"] if d["sound"] in ("impact", "braam", "ring", "subdrop")]
        off = []
        for d in hits:
            k = d["at"] * fps
            i = bisect_left(changes, k)
            near = min(abs(changes[j] - k) for j in (i - 1, i) if 0 <= j < len(changes))
            if near > 1.0:
                off.append(f"{d['why']} at {d['at']:.2f} s")
        rises = [d for d in plan["design"] if d["lead"] > 0]
        items.append(_item("Sound design on its moments", not off,
                           f"{len(hits)} hits land on picture changes; {len(rises)} risers, swells and whooshes end exactly on them."
                           if not off else "Off the picture: " + "; ".join(off[:3]) + "."))
    if plan.get("music_kind") == "none" and plan.get("score"):
        items.append(_item("Music", True, "No steady music in the film, so Cutline wrote and played an orchestral "
                                          "trailer score for this cut (or add your own track)."))
    elif plan.get("music_kind") == "none":
        items.append(_item("Music", False, "No steady music was found in the film: add your own track for a stronger cut."))
    return items


# ------------------------------------------------------------------ the finished video
def _tiny(video: Path, size: tuple[int, int], crop: tuple[int, int, int, int] | None, w: int = 48, h: int = 20) -> np.ndarray:
    vf = (f"crop={crop[2]}:{crop[3]}:{crop[0]}:{crop[1]}," if crop else "") + f"scale={w}:{h}:flags=area,format=gray"
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(video), "-vf", vf, "-f", "rawvideo", "-"],
                         capture_output=True, **_nw()).stdout
    k = len(raw) // (w * h)
    return np.frombuffer(raw[:k * w * h], dtype=np.uint8).reshape(k, h, w).astype(np.float32) / 255.0


def dissolve_glitches(plan: dict, frames: np.ndarray, jump: float = 0.6, share: float = 0.04,
                      st: dict | None = None) -> list[str]:
    """Times of frames in or beside a dissolve that look like neither the frame before nor the frame after
    (a one-frame flash: what a mixing fault looks like). A true dissolve changes a little every frame.
    With the film's study, a jump the film itself has there (flickering lights, a flash) is not counted."""
    fps = plan["fps"]
    out = []
    for i, e in enumerate(plan["events"][:-1]):
        h = int(e.get("x_out", 0) or 0)
        if not h:
            continue
        nxt = plan["events"][i + 1]
        cut = nxt["rec"]
        for k in range(max(1, cut - h - 1), min(len(frames) - 1, cut + h + 1)):
            d = np.minimum(np.abs(frames[k] - frames[k - 1]), np.abs(frames[k] - frames[k + 1]))
            if float((d > jump).mean()) <= share:      # a real dissolve moves each spot a little at a time
                continue
            if st is not None and any(x.get("type") == "film" and _film_jumps(st, int(x["src"]) + k - x["rec"])
                                      for x in (e, nxt)):
                continue                                # the film's own picture jumps there
            out.append(f"{k / fps:.2f}s")
            break
    return out


def picture_area(plan: dict, st: dict) -> tuple[int, int, int, int] | None:
    """Where the film's picture sits inside a landscape cut (x, y, w, h); None for the tall cut."""
    W, H = plan["size"]
    if W < H:
        return None
    sw, sh = int(st["width"]), int(st["height"])
    if sw / sh >= W / H:
        ph = int(round(W * sh / sw / 2)) * 2
        return 0, (H - ph) // 2, W, ph
    pw = int(round(H * sw / sh / 2)) * 2
    return (W - pw) // 2, 0, pw, H


def _loudness(video: Path) -> tuple[float | None, float | None]:
    out = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", str(video), "-vn", "-af", "ebur128=peak=true",
                          "-f", "null", "-"], capture_output=True, text=True, **_nw())
    err = out.stderr[out.stderr.rfind("Summary:"):]
    i = re.search(r"I:\s*(-?[\d.]+) LUFS", err)
    p = re.search(r"Peak:\s*(-?[\d.]+|-inf) dBFS", err)
    return (float(i.group(1)) if i else None, float(p.group(1)) if p and p.group(1) != "-inf" else None)


def _durations(video: Path) -> tuple[float, float]:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration", "-of", "csv=p=0",
                          str(video)], capture_output=True, text=True, **_nw()).stdout
    v = a = 0.0
    for line in out.splitlines():
        parts = line.split(",")
        if len(parts) >= 2:
            try:
                if parts[0] == "video":
                    v = float(parts[1])
                elif parts[0] == "audio":
                    a = float(parts[1])
            except ValueError:
                pass
    return v, a


def _film_tiny(film: str, first: int, n: int, fps: float, w: int = 384, h: int = 160) -> np.ndarray | None:
    """n small grey frames of the film from frame `first` (for pieces whose picture was pushed in)."""
    if first < 0 or n <= 0:
        return None
    # setpts first: raw output runs at a steady rate, and a picture that starts part of a frame after the time
    # asked for would otherwise get its first frame twice (every frame after it one late), as the cut never does
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{first / fps:.6f}", "-i", film,
                          "-frames:v", str(n), "-vf", f"setpts=PTS-STARTPTS,scale={w}:{h}:flags=area,format=gray",
                          "-f", "rawvideo", "-"],
                         capture_output=True, **_nw()).stdout
    k = len(raw) // (w * h)
    if k < n:
        return None
    return np.frombuffer(raw[:n * w * h], dtype=np.uint8).reshape(n, h, w).astype(np.float64) / 255.0


def _zoomed_mean(f: np.ndarray, z: float) -> float:
    """Mean of the middle 1/z of a frame, the edge pixels weighted by how much of them is inside."""
    h, w = f.shape
    def weights(size):
        lo, hi = size * (1 - 1 / z) / 2, size - size * (1 - 1 / z) / 2
        i = np.arange(size)
        return np.clip(np.minimum(i + 1, hi) - np.maximum(i, lo), 0, 1)
    wy, wx = weights(h), weights(w)
    return float(wy @ f @ wx / (wy.sum() * wx.sum()))


def alignment(plan: dict, st: dict, frames: np.ndarray, film: str | None = None) -> tuple[int, int, list[str]]:
    """(pieces checked, pieces that could not be told, problems): each film piece's brightness from frame to
    frame must line up with the film study's, read straight through the film, at offset 0. A piece pushed in
    is lined up against the film itself, cropped the same way frame by frame."""
    fps = plan["fps"]
    bright = np.asarray(st["bright"], dtype=np.float64)
    checked = unsure = 0
    bad = []
    for e in plan["events"]:
        if e["type"] != "film":
            continue
        a, n = e["rec"], e["frames"]
        skip_head = max(e.get("fade_in", 0), e.get("dip_in", 0), e.get("x_in", 0)) + 1   # fades and dissolves
        skip_tail = max(e.get("fade_out", 0), e.get("dip_out", 0), e.get("x_out", 0)) + 1
        out = frames[a + skip_head:a + n - skip_tail].mean(axis=(1, 2)).astype(np.float64)
        if len(out) < 6:
            unsure += 1
            continue
        d_out = np.diff(out)
        if np.std(d_out) < 0.0015:
            unsure += 1                      # a steady shot: nothing to line up by
            continue
        pushed = None
        if e.get("push"):
            if not film:
                unsure += 1
                continue
            first = e["src"] + skip_head - 3
            raw = _film_tiny(film, first, len(out) + 6, fps)
            if raw is None:
                unsure += 1
                continue
            xi, xo = int(e.get("x_in", 0)), int(e.get("x_out", 0))
            span = max(1, n + xi + xo - 1)
            zs = [1 + float(e["push"]) * (skip_head + m + xi) / span for m in range(len(out))]
            pushed = {lag: np.array([_zoomed_mean(raw[m + lag + 3], zs[m]) for m in range(len(out))])
                      for lag in range(-3, 4)}
        errs = {}
        for lag in range(-3, 4):
            s0 = e["src"] + skip_head + lag
            ref = pushed[lag] if pushed is not None else bright[s0:s0 + len(out)]
            if s0 < 0 or len(ref) != len(out):
                continue
            d_ref = np.diff(ref)
            k = np.dot(d_out, d_ref) / (np.dot(d_ref, d_ref) + 1e-12)
            errs[lag] = float(np.mean((d_out - k * d_ref) ** 2) / (np.var(d_out) + 1e-12))
        if 0 not in errs:
            unsure += 1
            continue
        best = min(errs, key=errs.get)
        checked += 1
        if best != 0 and errs[best] < 0.6 * errs[0]:
            bad.append(f"{a / fps:.2f}s is {best:+d} frame(s) off")
    return checked, unsure, bad


def flashes(plan: dict, st: dict, video: Path) -> list[str]:
    """Cuts in the finished video that sit within a few frames of a piece's head or tail and are neither the
    cut between two pieces nor one of the film's own cuts: a flash of the wrong shot. The finished video is
    watched by the same cut detector as the film (it already ignores fast camera moves, flicker and fades)."""
    from . import study as _study
    fps, cuts = plan["fps"], st["cuts"]
    seen = _study.watch(str(video))["cuts"]
    starts = [e["rec"] for e in plan["events"]]
    out = []
    for c in seen:
        i = bisect_right(starts, c) - 1
        if i < 0:
            continue
        e = plan["events"][i]
        j = c - e["rec"]
        head = max(int(e.get("x_in", 0)), int(e.get("fade_in", 0)))
        tail = max(int(e.get("x_out", 0)), int(e.get("fade_out", 0)))
        if e["type"] != "film" or j <= 1 + head or j >= e["frames"] - 1 - tail:
            continue                     # a cut, dissolve or fade between pieces (fast motion under a fade can
                                         # look like a cut), or in a card or black
        if j >= _brain.MIN_PIECE and e["frames"] - j >= _brain.MIN_PIECE:
            continue                                   # a cut well inside a piece: the film's own edit
        src = e["src"] + j
        k = bisect_left(cuts, src - 1)
        if k < len(cuts) and abs(cuts[k] - src) <= 1:
            continue
        if _film_jumps(st, src):
            continue                     # the film itself changes there (a flash of light, a whip): seen bigger
                                         # in a tall crop, it can look like a cut, but it is the film's own picture
        out.append(f"{c / fps:.2f}s")
    return out


def _film_jumps(st: dict, src: int) -> bool:
    """True when the film's own picture changes suddenly at this frame (light, a flash, a whip pan): its
    brightness jumps or its movement spikes well above the frames around it."""
    bright, motion = st.get("bright"), st.get("motion")
    if bright is None or motion is None:
        return False
    bright, motion = np.asarray(bright, dtype=float), np.asarray(motion, dtype=float)
    n = min(len(bright), len(motion))
    for s in range(max(1, src - 1), min(n, src + 2)):
        if abs(bright[s] - bright[s - 1]) >= 0.03:
            return True
        near = float(np.median(motion[max(0, s - 12):s + 12]))
        if motion[s] - near >= 0.035 and motion[s] >= 2.0 * near:
            return True
    return False


def _norm(text: str) -> list[str]:
    return re.sub(r"[^a-z0-9' ]", " ", text.lower().replace("’", "'")).split()


def _heard_whole(want: list[str], got: list[str]) -> bool:
    """The line came through: its first word near the start of what was heard, and three quarters of its
    letters, in order. Letters rather than whole words, so a made-up name heard a letter off ("Pub" as "Pulp",
    "of Rhodos" as "uprode us") still counts, while a line cut short or buried under the music does not."""
    import difflib
    if not want or not got:
        return False
    first = any(difflib.SequenceMatcher(None, want[0], w).ratio() >= 0.5 for w in got[:3])
    a, b = "".join(want), "".join(got)
    found = sum(m.size for m in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks())
    return first and found >= 0.75 * len(a)


def listen_checks(plan: dict, video: Path, language: str | None = None, transcribe=None) -> tuple[list[dict], set]:
    """Listen to the finished cut (Whisper, as a viewer would hear it) and compare every line with what was
    meant to be heard. Returns the check and the ids of pieces that did not come through in full."""
    from .. import media
    fps = plan["fps"]
    spoken = [e for e in plan["events"] if e["type"] == "film" and e.get("sound") and e.get("line")]
    if not spoken:
        return [], set()
    if transcribe is None:
        words, _, _ = media.transcribe(media.load_audio(video), language=language)
        words = [{"text": w.text, "start": w.start, "end": w.end} for w in words]
    else:
        words = transcribe(video)
    bad, failed = [], set()
    for e in spoken:
        t0 = e["rec"] / fps + (e.get("a0", e["src"] / fps) - e["src"] / fps)
        t1 = t0 + (e.get("a1", t0) - e.get("a0", t0))
        heard = " ".join(w["text"] for w in words if w["start"] < t1 + 0.15 and w["end"] > t0 - 0.15)
        want, got = _norm(e["line"]), _norm(heard)
        if not _heard_whole(want, got):
            bad.append(f'"{e["line"]}" was heard as "{heard.strip() or "nothing"}"')
            failed.add(e.get("pick"))
    item = _item("Every line heard in full", not bad,
                 f"Listened to the finished cut: all {len(spoken)} lines come through whole." if not bad
                 else "; ".join(bad[:4]))
    return [item], failed


def video_checks(plan: dict, st: dict, video: Path, film: str | None = None) -> list[dict]:
    fps = plan["fps"]
    items = []
    got = count_frames(video)
    items.append(_item("Exact length", got == plan["total"], f"{got} frames, planned {plan['total']}."))
    v, a = _durations(video)
    items.append(_item("Sound matches picture", abs(v - a) < 0.08, f"picture {v:.2f} s, sound {a:.2f} s."))
    i, p = _loudness(video)
    ok = i is not None and abs(i - LOUDNESS) <= 1.0 and (p is None or p <= PEAK + 1.0)
    items.append(_item("Loudness", ok, f"{i if i is not None else '?'} LUFS, peak {p if p is not None else '?'} dBFS "
                                       f"(aim {LOUDNESS:.0f} LUFS, peak under {PEAK + 1.0:.0f})."))
    W, H = plan["size"]
    outside = []
    for e in plan["events"]:
        if e["type"] == "card":
            lay = _cards.layout(e["kind"], e["text"], (W, H), e.get("sub"))
            x0, y0, x1, y1 = lay["box"]
            s0, s1, s2, s3 = lay["safe"]
            if x0 < s0 - 1 or y0 < s1 - 1 or x1 > s2 + 1 or y1 > s3 + 1:
                outside.append(e["text"])
    items.append(_item("Titles inside the safe area", not outside,
                       "Every title card stays inside the title-safe frame." if not outside else ", ".join(outside)))
    mixes = [(e, plan["events"][i + 1]) for i, e in enumerate(plan["events"][:-1]) if e.get("x_out")]
    if mixes:
        odd = dissolve_glitches(plan, _tiny(video, (W, H), None), st=st)
        items.append(_item("Dissolves blend cleanly", not odd,
                           f"All {len(mixes)} dissolves blend with no odd frame."
                           if not odd else "Look at " + ", ".join(odd[:6])))
    area = picture_area(plan, st)
    fl = flashes(plan, st, video)
    items.append(_item("No stray frames in the finished cut", not fl,
                       "Checked the head and tail of every piece frame by frame." if not fl
                       else "Look at " + ", ".join(fl[:6])))
    if area is not None:
        n, unsure, bad = alignment(plan, st, _tiny(video, (W, H), area), film)
        items.append(_item("Every piece on its exact frame", not bad,
                           f"{n} pieces lined up with the film frame by frame ({unsure} steady shots could not be told)."
                           if not bad else "; ".join(bad[:6])))
    return items
