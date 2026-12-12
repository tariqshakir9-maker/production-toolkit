"""The thinking tool: looks at a clip, decides what it needs, and learns from every job.

All of it runs on this computer, in a few seconds, with no AI service:

1. analyze() samples about a dozen frames (in short runs of neighbouring frames, so flicker
   can be seen) and measures noise, compression blocks, flicker, sharpness, colour banding,
   interlacing and deep shadow, and weighs up how likely the clip is to come from an AI model.
2. suggest() turns those numbers into a Plan: first plain rules, then the shipped starter
   knowledge (clearline/lessons/starter.json), then what this person taught it (Memory).
3. Memory keeps every finished job with a verdict ("Looks great" = kept, "Not quite" + new
   settings = changed, or redo). For a new clip it finds the most similar past clips and,
   once at least two of them agree, uses their settings. It also learns how fast this
   computer really is, so "About 6 minutes" becomes true for this machine.

Each detector was checked on made-up test pictures (clean gradients with noise added,
JPEG at quality 10, frames with alternating brightness, blurred frames, interlaced
combing): see tests/test_clearline_brain.py.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import struct
import time
from pathlib import Path

import numpy as np

from .engine import (DELIVER_NAMES, MODELS, ONE_PASS_UP_TO, Media, Plan, _cleanup_words, is_image,
                     likely_provider, measured_speed, probe, route, target_size, to_rgb)

STARTER = Path(__file__).resolve().parent / "lessons" / "starter.json"
MAX_CASES = 500
SIMILAR = 0.32             # feature distance under which two clips count as alike
MIN_AGREE = 2              # past clips that must agree before memory overrides a rule
HALF_LIFE_DAYS = 120       # older lessons count for less
BEST_LIMIT_S = 5 * 60      # add the second AI pass by itself only when the whole job stays under this
SECOND_PASS_FROM = 3.5     # ...and the picture has to grow at least this many times (below, it adds nothing)
CROP = (1280, 720)         # full-resolution area measured for noise, blocks, combing, banding

# Sizes that AI video and image generators produce (either way round).
AI_VIDEO_SIZES = {(1280, 720), (1920, 1080), (848, 480), (854, 480), (832, 480), (960, 544), (1280, 768),
                  (1360, 752), (1366, 768), (1584, 672), (1024, 576), (720, 720), (1080, 1080), (960, 960),
                  (1248, 704)}
AI_IMAGE_SIZES = {(1024, 1024), (1344, 768), (1536, 1024), (1792, 1024), (2048, 2048), (1456, 816),
                  (1216, 832), (1152, 896), (1536, 1536), (2048, 1152), (1024, 768)}
CAMERA_TAGS = ("make", "model", "com.apple.quicktime.make", "com.apple.quicktime.model",
               "com.android.manufacturer", "com.android.model", "location", "com.apple.quicktime.location.iso6709")
GENERATOR_WORDS = (b"OpenAI", b"Sora", b"Veo", b"Google AI", b"Runway", b"Kling", b"Luma", b"Pika", b"Hailuo",
                   b"MiniMax", b"Midjourney", b"DALL", b"Firefly", b"Stable Diffusion", b"ComfyUI", b"Imagen",
                   b"trainedAlgorithmicMedia")


# ================================================================ measuring

def _frame_qp(frame) -> float | None:
    """How hard the encoder squeezed this frame: its quantiser, on H.264's scale of 0 (untouched) to 51
    (wrecked). H.264 and VP9 decoders hand it over with each frame; other formats give None."""
    try:
        from av.sidedata.sidedata import Type
        sd = frame.side_data.get(Type.VIDEO_ENC_PARAMS)
        if sd is None:
            return None
        b = bytes(sd)
        # AVVideoEncParams: blocks, where they start, their size, the codec, the frame's quantiser
        blocks, start, size, codec, qp = struct.unpack_from("<I4xQQii", b, 0)
        if codec not in (0, 1):                      # 0 = VP9, 1 = H.264
            return None
        if blocks and size >= 20 and start + blocks * size <= len(b):   # each block adds its own change
            delta = np.frombuffer(b, "<i4", count=blocks * (size // 4), offset=start).reshape(blocks, size // 4)[:, 4]
            qp += float(delta.mean())
        return float(qp) * (51 / 255 if codec == 0 else 1.0)
    except Exception:
        return None


def _sample(path: str, media: Media, bursts: int = 4, run: int = 5,
            qps: list | None = None) -> list[list[np.ndarray]]:
    """Grey frames (full resolution) in `bursts` short runs of `run` neighbouring frames spread over the clip.
    `qps` collects the encoder's quantiser of each frame taken, where the format tells (see _frame_qp)."""
    if media.kind == "image":
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            g = np.asarray(to_rgb(ImageOps.exif_transpose(im)).convert("L"))
        return [[g]]
    import av
    total = max(1, media.frames)
    run = min(run, total)
    starts = sorted({int(round((i + 0.5) * total / bursts - run / 2)) for i in range(bursts)})
    starts = [min(max(0, s), total - run) for s in starts]
    wanted = {s + k: n for n, s in enumerate(starts) for k in range(run)}
    out: list[list[np.ndarray]] = [[] for _ in starts]
    def take(frame, n: int) -> None:
        out[n].append(frame.to_ndarray(format="gray"))
        q = _frame_qp(frame) if qps is not None else None
        if q is not None:
            qps.append(q)

    with av.open(path) as c:
        v = c.streams.video[0]
        v.thread_type = "AUTO"
        if qps is not None:
            try:
                v.codec_context.options = {"export_side_data": "venc_params"}
            except Exception:
                pass
        if total <= 400:  # short clip: read straight through
            for i, frame in enumerate(c.decode(v)):
                if i in wanted:
                    take(frame, wanted[i])
                if i >= max(wanted):
                    break
        else:
            rate = float(v.average_rate or v.guessed_rate or 24)
            for n, s in enumerate(starts):
                t = s / rate
                try:
                    c.seek(int(t / v.time_base) + (v.start_time or 0), stream=v, backward=True)
                except Exception:
                    continue
                for frame in c.decode(v):
                    if frame.time is not None and frame.time < t - 0.5 / rate:
                        continue
                    take(frame, n)
                    if len(out[n]) >= run:
                        break
    return [b for b in out if b]


def _crop(g: np.ndarray) -> np.ndarray:
    """The middle of the frame at full resolution, starting on the 8-pixel block grid."""
    h, w = g.shape
    cw, ch = min(w, CROP[0]), min(h, CROP[1])
    x0, y0 = ((w - cw) // 2) // 16 * 16, ((h - ch) // 2) // 16 * 16
    return g[y0:y0 + ch, x0:x0 + cw].astype(np.float32)


def _box3(g: np.ndarray) -> np.ndarray:
    p = np.pad(g, 1, mode="edge")
    return sum(p[dy:dy + g.shape[0], dx:dx + g.shape[1]] for dy in range(3) for dx in range(3)) / 9


def noise_sigma(g: np.ndarray) -> float:
    """Standard deviation of the noise in grey levels (0-255), measured in the flattest areas.

    Immerkaer's mask cancels smooth changes of brightness and leaves the noise; the median of its
    size over the flattest 40% of the picture (judged on a slightly blurred copy, so the noise
    itself does not choose the areas) is robust against edges and texture."""
    g = g.astype(np.float32)
    if min(g.shape) < 8:
        return 0.0
    r = (g[:-2, :-2] - 2 * g[:-2, 1:-1] + g[:-2, 2:] - 2 * g[1:-1, :-2] + 4 * g[1:-1, 1:-1] - 2 * g[1:-1, 2:]
         + g[2:, :-2] - 2 * g[2:, 1:-1] + g[2:, 2:])
    b = _box3(g)
    mag = np.abs(b[1:-1, 2:] - b[1:-1, :-2]) + np.abs(b[2:, 1:-1] - b[:-2, 1:-1])
    inner = g[1:-1, 1:-1]
    usable = (inner > 10) & (inner < 245)          # clipped black/white hides noise
    if usable.mean() < 0.05:
        usable = np.ones_like(usable)
    mask = usable & (mag <= np.percentile(mag[usable], 40))
    if not mask.any():
        return 0.0
    return float(np.median(np.abs(r[mask])) / 0.6745 / 6)


def blockiness_ratio(g: np.ndarray) -> float:
    """How much stronger brightness steps are on the 8-pixel block grid than between it (1.0 = no blocks)."""
    g = g.astype(np.float32)
    vals = []
    for d in (np.abs(np.diff(g, axis=1)), np.abs(np.diff(g, axis=0)).T):
        if d.shape[1] < 16:
            continue
        d = np.minimum(d, 24)                       # real edges are not block edges
        n = d.shape[1] // 8 * 8
        cols = d[:, :n].reshape(d.shape[0], -1, 8).mean(axis=(0, 1))
        inside = np.delete(cols, 7).mean()
        vals.append(cols[7] / (inside + 0.15))
    return float(np.mean(vals)) if vals else 1.0


def _lap(g: np.ndarray) -> np.ndarray:
    return 4 * g[1:-1, 1:-1] - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]


def sharpness_ratio(g: np.ndarray, sigma: float = 0.0) -> float:
    """How steep the picture's strong edges are: the brightness step across 2 pixels compared with the
    step across 6 pixels, at the centre of each strong edge. A crisp edge does all its change within a
    pixel or two (near 1.0); a soft, blurred or upscaled one spreads it out (0.5 or less). Only strong
    edges count, so noise and the rounding of smooth gradients do not fool it."""
    g = g.astype(np.float32)
    vals = []
    for a in (g, g.T):
        if a.shape[1] < 12:
            continue
        n1 = np.abs(a[:, 4:-2] - a[:, 2:-4])          # across x-1 .. x+1
        n3 = np.abs(a[:, 6:] - a[:, :-6])              # across x-3 .. x+3
        peak = (n1[:, 1:-1] > n1[:, :-2]) & (n1[:, 1:-1] >= n1[:, 2:])
        strong = (n3[:, 1:-1] >= max(30.0, 6 * sigma)) & (n1[:, 1:-1] * 5 >= n3[:, 1:-1])
        sel = peak & strong
        if sel.sum() >= 30:
            vals.append(np.median(n1[:, 1:-1][sel] / n3[:, 1:-1][sel]))
    return float(np.mean(vals)) if vals else 0.7


def banding_score(g: np.ndarray) -> float:
    """Colour banding: smooth slopes (skies, walls) made of long flat steps, so the steps show as bands."""
    gi = np.asarray(g, dtype=np.int16)
    scores = []
    for a in (gi, gi.T):
        if a.shape[1] < 40:
            continue
        d = np.abs(np.diff(a, axis=1))
        n, win = d.shape[1], 8
        span = np.abs(a[:, 2 * win:] - a[:, :-2 * win])          # change over 16 pixels
        dmax = d[:, :n - 2 * win + 1].copy()
        for k in range(1, 2 * win):
            np.maximum(dmax, d[:, k:n - 2 * win + 1 + k], out=dmax)
        dmax = dmax[:, :span.shape[1]]
        gentle = (span >= 1) & (span <= 48) & (dmax <= 16) & (dmax * 2 >= span)
        share = float(gentle.mean())
        if share < 0.01:
            scores.append(0.0)
            continue
        dc = d[:, win:win + span.shape[1]][gentle]
        z = float((dc == 0).mean())                    # how much of the slope is flat
        steps = dc[dc > 0]
        if not steps.size:
            scores.append(0.0)
            continue
        s = float(steps.mean())                        # how tall each step is
        run = 1 / max(1e-3, 1 - z)                     # how wide each band is, in pixels
        level = _clip01((z - 0.6) / 0.3) * _clip01((s - 1) * 0.35 + (run - 10) / 40)
        scores.append(_clip01(share / 0.05) * level)
    return float(max(scores)) if scores else 0.0


def _comb_share(a: np.ndarray) -> float:
    """Share of pixels where two neighbouring lines stick out in opposite directions from the lines
    around them: the comb teeth that interlacing makes on movement."""
    up = a[1:-1] - a[:-2]
    dn = a[1:-1] - a[2:]
    ext = np.where((up * dn > 0) & (np.minimum(np.abs(up), np.abs(dn)) > 10), np.sign(up), 0)
    teeth = (ext[:-1] * ext[1:]) < 0
    return float(teeth.mean())


def comb_ratio(g: np.ndarray) -> float:
    """Interlacing: comb teeth along the lines compared with the same pattern along the columns (a
    progressive picture has about as few of either; combing gives many more along the lines)."""
    g = g.astype(np.float32)
    if min(g.shape) < 8:
        return 0.0
    rows, cols = _comb_share(g), _comb_share(g.T)
    if rows < 0.001:
        return 0.0
    return float(rows / (cols + 0.0005))


def flicker_scores(runs: list[list[np.ndarray]]) -> tuple[float, float]:
    """(brightness flicker in % of brightness, detail shimmer as a share) from runs of neighbouring frames.
    Second differences cancel steady fades and camera moves, so only frame-to-frame jumps remain."""
    lum, det = [], []
    for run in runs:
        if len(run) < 3:
            continue
        small = [f[::4, ::4].astype(np.float32) for f in run]
        m = np.array([s.mean() for s in small])
        e = np.array([np.abs(_lap(s)).mean() if min(s.shape) > 4 else 0.0 for s in small])
        for i in range(1, len(run) - 1):
            lum.append(abs(m[i] - (m[i - 1] + m[i + 1]) / 2) / max(20.0, m[i]) * 100)
            det.append(abs(e[i] - (e[i - 1] + e[i + 1]) / 2) / max(0.5, e[i]))
    if not lum:
        return 0.0, 0.0
    return float(np.median(lum)), float(np.median(det))


def _clip01(x: float) -> float:
    return float(min(1.0, max(0.0, x)))


def _file_clues(path: str, media: Media) -> dict:
    """Metadata clues: camera tags, AI generator signatures (C2PA content credentials), image prompts."""
    clues = {"camera": False, "generator": False, "c2pa": False, "prompt": False}
    try:
        if media.kind == "image":
            from PIL import Image
            with Image.open(path) as im:
                exif = im.getexif()
                if exif.get(0x010F) or exif.get(0x0110):          # Make / Model
                    clues["camera"] = True
                text = " ".join(f"{k} {v}" for k, v in (im.info or {}).items() if isinstance(v, str))
                if any(k in (im.info or {}) for k in ("parameters", "prompt", "workflow", "Dream")):
                    clues["prompt"] = True
                if any(w.decode() in text for w in GENERATOR_WORDS):
                    clues["generator"] = True
        else:
            import av
            with av.open(path) as c:
                tags = {k.lower(): v for k, v in dict(c.metadata).items()}
                for s in c.streams:
                    tags.update({k.lower(): v for k, v in dict(s.metadata).items()})
                if any(t in tags for t in CAMERA_TAGS):
                    clues["camera"] = True
                if any(w.decode().lower() in " ".join(map(str, tags.values())).lower() for w in GENERATOR_WORDS):
                    clues["generator"] = True
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            head = f.read(4 << 20)
            if size > 8 << 20:
                f.seek(-(4 << 20), os.SEEK_END)
            tail = f.read(4 << 20) if size > 4 << 20 else b""
        blob = head + tail
        if b"c2pa" in blob or b"C2PA" in blob:
            clues["c2pa"] = True
            if any(w in blob for w in GENERATOR_WORDS):
                clues["generator"] = True
    except Exception:
        pass
    return clues


def _ai_likelihood(media: Media, f: dict, clues: dict) -> tuple[float, list[str]]:
    """How likely the clip is to come from an AI model, from weak clues added up (never a certainty)."""
    why, z = [], -1.5
    size = (media.width, media.height)
    aspect = max(size) / max(1, min(size))
    if not any(abs(aspect - a) < 0.02 * a for a in (16 / 9, 1.0, 4 / 3, 3 / 2, 1.6, 7 / 4, 21 / 9)):
        z -= 0.5                                    # generators make standard shapes, not e.g. 2.39 scope
    if media.kind == "video":
        if size in AI_VIDEO_SIZES or size[::-1] in AI_VIDEO_SIZES:
            z += 1.0; why.append("a size AI video models make")
        if abs(media.fps - 16) < 0.1:
            z += 1.0; why.append("16 fps")
        elif abs(media.fps - 24) < 0.1:
            z += 0.3
        elif media.fps >= 48:
            z -= 0.8
        if 3.5 <= media.duration <= 10.5:
            z += 0.5; why.append(f"{media.duration:.0f} s long")
        elif media.duration <= 21:
            z += 0.3
        elif media.duration > 60:
            z -= 1.5
        if not media.has_audio:
            z += 0.2
        if 0.1 <= f["flicker"] <= 0.7:
            z += 0.3; why.append("slight flicker")
        if f["interlaced"]:
            z -= 2.0
    else:
        if size in AI_IMAGE_SIZES or size[::-1] in AI_IMAGE_SIZES:
            z += 1.0; why.append("a size AI image models make")
    if f["noise"] < 0.08:
        z += 0.5; why.append("very clean picture")
    elif f["noise"] > 0.35:
        z -= 0.8
    if f["sharpness"] < 0.45:
        z += 0.3; why.append("soft detail")
    if clues["camera"]:
        z -= 2.5
    if clues["prompt"]:
        z += 3.0; why.insert(0, "the file holds the prompt it was made from")
    if clues["generator"]:
        z += 2.5; why.insert(0, "the file names an AI generator")
    elif clues["c2pa"]:
        z += 0.5
    return min(0.97, max(0.02, 1 / (1 + math.exp(-z)))), why


def analyze(path: str | Path, media: Media | None = None) -> dict:
    """Measure the clip or picture. Numbers are 0..1 (higher = more of it) unless stated."""
    path = str(path)
    media = media or probe(path)
    qps: list[float] = []
    runs = _sample(path, media, qps=qps)
    if not runs:
        raise RuntimeError("Could not read any frames from the clip.")
    singles = [r[min(1, len(r) - 1)] for r in runs] + [r[-1] for r in runs if len(r) >= 4]
    crops = [_crop(g) for g in singles]
    sig = float(np.median([noise_sigma(c) for c in crops]))
    blk = float(np.median([blockiness_ratio(c) for c in crops]))
    shp = float(np.median([sharpness_ratio(c, sig) for c in crops]))
    band = float(np.median([banding_score(c) for c in crops]))
    combs = [comb_ratio(c) for c in crops]
    comb = float(np.percentile(combs, 75))
    lum, det = flicker_scores(runs) if media.kind == "video" else (0.0, 0.0)
    dark = float(np.mean([(g[::4, ::4] <= 20).mean() for g in singles]))
    # Compression shows as a block grid (MPEG-2, JPEG, old web video), or, where the format smooths its
    # own block edges (H.264, VP9), in how hard the encoder says it squeezed: fine up to 26, wrecked by 38.
    qp = float(np.median(qps)) if qps else None
    squeeze = _clip01((qp - 26) / 12) if qp is not None else 0.0
    f = {
        "noise": _clip01((sig - 0.7) / 5.5),
        "blockiness": max(_clip01((blk - 1.08) / 0.6), squeeze),
        # detail that comes and goes between frames is flicker, unless hard compression explains it
        "flicker": max(_clip01((lum - 0.2) / 2.0), 0.7 * _clip01((det - 0.03) / 0.15) * (1 - squeeze)),
        "sharpness": _clip01((shp - 0.45) / 0.45),
        "banding": _clip01(band * 2.5),
        "interlaced": bool(media.kind == "video" and min(media.width, media.height) <= 1080 and comb > 2.2),
        "dark": _clip01(dark),
    }
    clues = _file_clues(path, media)
    f["ai_generated"], ai_why = _ai_likelihood(media, f, clues)
    f["camera"] = clues["camera"]
    f["raw"] = {"noise_sigma": round(sig, 2), "block_ratio": round(blk, 3), "sharp_ratio": round(shp, 3),
                "comb_ratio": round(comb, 3), "flicker_pct": round(lum, 3), "shimmer": round(det, 3),
                "encoder_qp": None if qp is None else round(qp, 1),
                "frames_measured": sum(len(r) for r in runs)}
    f = {k: (round(v, 3) if isinstance(v, float) else v) for k, v in f.items()}
    f["ai_clues"] = ai_why
    f["media"] = media.__dict__.copy()
    f["notes"] = _notes(media, f, clues)
    return f


def _notes(media: Media, f: dict, clues: dict) -> list[str]:
    notes = []
    ai = f["ai_generated"]
    what = "video" if media.kind == "video" else "image"
    if ai >= 0.65:
        notes.append(f"Probably made by an AI {what} model" + (f" ({', '.join(f['ai_clues'][:3])})" if f["ai_clues"] else ""))
    elif ai >= 0.5:
        notes.append(f"Might have been made by an AI {what} model")
    elif clues["camera"]:
        notes.append("Filmed on a camera or phone (the file says so)" if media.kind == "video"
                     else "Taken on a camera or phone (the file says so)")
    if f["noise"] >= 0.55:
        notes.append("Heavy noise or grain")
    elif f["noise"] >= 0.25:
        notes.append("Some noise, mostly visible in flat areas")
    elif f["noise"] < 0.08 and f["blockiness"] < 0.35:      # compression wipes noise away: no praise for that
        notes.append("Very clean picture, almost no noise")
    if f["blockiness"] >= 0.7:
        notes.append("Heavily compressed: blocks and smeared detail")
    elif f["blockiness"] >= 0.35:
        notes.append("Visible compression")
    elif f["blockiness"] >= 0.2:
        notes.append("Slight compression")
    if media.kind == "video":
        if f["flicker"] >= 0.3:
            notes.append("Brightness or detail flickers from frame to frame")
        elif f["flicker"] >= 0.12:
            notes.append("Slight flicker")
    if f["sharpness"] < 0.4:
        notes.append("Soft detail" + (", typical of AI video models" if ai >= 0.5 and media.kind == "video" else ""))
    elif f["sharpness"] > 0.75:
        notes.append("Crisp detail")
    if f["banding"] >= 0.4:
        notes.append("Colour banding in smooth areas such as skies and walls")
    if f["interlaced"]:
        notes.append("Interlaced (comb lines on movement, as on old TV and tape)")
    if f["dark"] >= 0.3:
        notes.append("Lots of deep shadow")
    return notes


# ================================================================ memory

def _features(findings: dict) -> dict:
    m = findings.get("media") or {}
    w, h = m.get("width") or 1280, m.get("height") or 720
    short = max(1, min(w, h))
    image = m.get("kind") == "image"
    return {
        "noise": float(findings.get("noise", 0)), "blockiness": float(findings.get("blockiness", 0)),
        "flicker": float(findings.get("flicker", 0)), "sharpness": float(findings.get("sharpness", 0.5)),
        "banding": float(findings.get("banding", 0)), "ai_generated": float(findings.get("ai_generated", 0)),
        "resolution": _clip01((math.log2(short) - math.log2(360)) / (math.log2(2160) - math.log2(360))),
        "fps": 0.0 if image else _clip01(((m.get("fps") or 24) - 12) / 48),
        "image": 1.0 if image else 0.0,
    }


WEIGHTS = {"noise": 1.0, "blockiness": 1.0, "flicker": 0.8, "sharpness": 1.0, "banding": 0.6,
           "ai_generated": 1.2, "resolution": 1.0, "fps": 0.5, "image": 3.0}
LEARNED_FIELDS = ("denoise", "deblock", "deflicker", "grain", "ai_strength", "quality", "model", "deinterlace",
                  "deband", "steady")


def distance(a: dict, b: dict) -> float:
    """How different two clips are, from their measured features (0 = alike)."""
    s = sum(WEIGHTS[k] * (a.get(k, 0) - b.get(k, 0)) ** 2 for k in WEIGHTS)
    return math.sqrt(s / sum(WEIGHTS.values()) * 3)


class Memory:
    """What this computer's Clearline has learned: past jobs with verdicts, and real speeds."""

    def __init__(self, path: str | Path | None = None):
        if path is None:
            from .home import app_home
            path = app_home() / "memory.json"
        self.path = Path(path)
        self.data = self._load()

    def _fresh(self) -> dict:
        return {"version": 1, "cases": [], "speeds": {}, "last_provider": ""}

    def _load(self) -> dict:
        if not self.path.exists():
            return self._fresh()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("cases", []), list):
                raise ValueError("not a memory file")
            fresh = self._fresh()
            fresh.update(data)
            if not isinstance(fresh["speeds"], dict):
                fresh["speeds"] = {}
            fresh["cases"] = [c for c in fresh["cases"] if isinstance(c, dict) and "f" in c and "plan" in c]
            return fresh
        except (OSError, ValueError, TypeError):
            try:  # damaged: keep a copy to look at, and start again
                shutil.copy(self.path, self.path.with_suffix(".json.bak"))
            except OSError:
                pass
            return self._fresh()

    def save(self) -> None:
        self.data["cases"] = self.data["cases"][-MAX_CASES:]
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.data), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # -- verdicts
    def remember(self, findings: dict, plan: Plan | dict, verdict: str) -> None:
        """verdict: "kept" (looked great), "changed" (plan is what the person changed it to), "redo"."""
        if verdict not in ("kept", "changed", "redo"):
            raise ValueError(f"unknown verdict {verdict!r}")
        p = plan.to_dict() if isinstance(plan, Plan) else Plan.from_dict(plan).to_dict()
        kind = (findings.get("media") or {}).get("kind", "video")
        self.data["cases"].append({"t": time.time(), "f": _features(findings), "plan": p, "verdict": verdict,
                                   "kind": kind})
        self.save()

    def count(self) -> int:
        return len(self.data["cases"])

    def suggest_adjustments(self, findings: dict) -> tuple[dict, int]:
        """Settings the most similar past clips agree on: ({field: value}, how many similar clips)."""
        me = _features(findings)
        now = time.time()
        near = []
        for c in self.data["cases"]:
            d = distance(me, c["f"])
            if d < SIMILAR:
                w = 0.5 ** ((now - c.get("t", now)) / 86400 / HALF_LIFE_DAYS) * (1 - 0.5 * d / SIMILAR)
                near.append((c, w * (-0.5 if c["verdict"] == "redo" else 1.0)))
        good = [(c, w) for c, w in near if w > 0]
        out: dict = {}
        for field in LEARNED_FIELDS:
            votes: dict = {}             # value -> [agreeing clips, weight for, weight against, values]
            for c, w in near:
                v = c["plan"].get(field)
                if v is None:
                    continue
                key = round(float(v) * 10) / 10 if field == "ai_strength" else v
                vote = votes.setdefault(key, [0, 0.0, 0.0, []])
                if w > 0:
                    vote[0] += 1
                    vote[1] += w
                    vote[3].append(v)
                else:
                    vote[2] -= w
            total = sum(v[1] + v[2] for v in votes.values())
            for key, (n, pro, con, vals) in votes.items():
                if n >= MIN_AGREE and total > 0 and (pro - con) / total >= 0.6:
                    out[field] = round(sum(vals) / len(vals) * 20) / 20 if field == "ai_strength" else key
        out.update(self._habits((findings.get("media") or {}).get("kind", "video")))
        return out, len(good)

    def _habits(self, kind: str) -> dict:
        """Delivery format and size the person picked for the last three jobs of this kind, if all the same."""
        recent = [c for c in self.data["cases"] if c.get("kind") == kind and c["verdict"] != "redo"][-3:]
        out = {}
        if len(recent) == 3:
            for field in ("deliver", "size"):
                vals = {c["plan"].get(field) for c in recent}
                if len(vals) == 1 and None not in vals:
                    out[field] = vals.pop()
        return out

    # -- speed
    @staticmethod
    def _key(provider: str, model: str) -> str:
        return f"{provider}|{model}"

    def record_speed(self, provider: str, model: str, megapixels_in_per_s: float) -> None:
        """Running average of how many megapixels of source the AI model gets through a second on this
        computer, the whole job counted (reading and writing included)."""
        if not megapixels_in_per_s or megapixels_in_per_s <= 0 or not math.isfinite(megapixels_in_per_s):
            return
        key = self._key(provider, model)
        old = self.data["speeds"].get(key) or {"mpxs": 0.0, "n": 0}
        n = min(int(old.get("n", 0)) + 1, 8)        # the last few jobs count most
        avg = float(old.get("mpxs", 0.0))
        avg = megapixels_in_per_s if n == 1 else avg + (megapixels_in_per_s - avg) / n
        self.data["speeds"][key] = {"mpxs": round(avg, 4), "n": n}
        self.data["last_provider"] = provider
        self.save()

    def speed(self, provider: str, model: str) -> float | None:
        s = self.data["speeds"].get(self._key(provider, model))
        if s and s.get("mpxs"):
            return float(s["mpxs"])
        for other, cost in MODEL_COST.items():   # the other model on the same device is a fair guide
            s = self.data["speeds"].get(self._key(provider, other))
            if other != model and s and s.get("mpxs"):
                return float(s["mpxs"]) * cost / MODEL_COST.get(model, 1.0)
        return None


# ================================================================ planning

DEFAULT_SPEED = {"processor": 0.33}      # megapixels of source a second through the natural model (4 cores)
MODEL_COST = {"natural": 1.0, "smooth": 2.6}   # work for one megapixel of source, natural = 1
GPU_FACTOR = 10
OVERHEAD_S = 5.0
FINISH_S_PER_MP = 0.02                   # reading, final size and writing, for each megapixel delivered
MEASURED_SHARE = 0.9                     # a whole job runs a little under the speed of one timed tile


def default_speed(provider: str, model: str) -> float:
    s = DEFAULT_SPEED["processor"] * (1 if provider == "processor" else GPU_FACTOR)
    return s / MODEL_COST.get(model, 1.0)


def speed_for(model: str, memory: "Memory") -> tuple[str, float, str]:
    """(device, megapixels of source a second, how we know) for a model on this computer. Best first:
    learned from finished jobs, timed on a test tile when the model was started, or a guess."""
    timed = measured_speed(model)
    provider = timed[0] if timed else (memory.data.get("last_provider") or likely_provider())
    learned = memory.speed(provider, model)
    if learned:
        return provider, learned, "learned"
    if timed:
        return provider, timed[1] * MEASURED_SHARE, "measured"
    for other, cost in MODEL_COST.items():       # the other model was timed: the same device, known ratio
        t = measured_speed(other) if other != model else None
        if t:
            return t[0], t[1] * MEASURED_SHARE * cost / MODEL_COST.get(model, 1.0), "measured"
    return provider, default_speed(provider, model), "guess"


def estimate(media: Media, plan: Plan, memory: Memory | None = None) -> float:
    """Seconds the job should take on this computer (learned speed when there is one)."""
    memory = memory or Memory()
    if plan.engine == "cloud":
        return max(60.0, media.frames * 0.3)
    r = route(media, plan)
    tw, th = target_size(media, plan)
    finish = media.frames * tw * th / 1e6 * FINISH_S_PER_MP
    if not r.passes:
        return OVERHEAD_S + finish * 2
    work = media.frames * media.width * media.height / 1e6 * r.work
    provider, speed, how = speed_for(r.model, memory)
    ai = work / max(speed, 1e-3)
    if how == "learned":                       # a finished job's speed already has everything in it
        return OVERHEAD_S + ai
    calm = _steady_seconds(media, plan, r)
    # on the processor the two share its cores; beside a graphics device the calming runs at the same time
    return OVERHEAD_S + finish + (ai + calm if provider == "processor" else max(ai, calm))


def steadies(media: Media, plan: Plan) -> bool:
    """Whether this job calms shimmer: a video the model on this computer enlarges, with the step
    switched on and the part that does it there (the same rule as engine._steadier)."""
    if media.kind != "video" or not plan.steady or media.frames < 2 or plan.engine == "cloud":
        return False
    if not route(media, plan).passes:
        return False
    from . import steady
    return steady.available()


def _steady_seconds(media: Media, plan: Plan, r) -> float:
    if not steadies(media, plan):
        return 0.0
    from . import steady
    return media.frames * steady.frame_seconds(media.width * r.factor, media.height * r.factor)   # the model's frames


def round_minutes(seconds: float) -> int:
    """Whole minutes as every estimate in the app words them: halves go up, and from an hour on only every
    five minutes counts. (One rule for the reasons and for the window's card, so the two never disagree.)"""
    s = max(0.0, float(seconds or 0))
    m = int(s / 60 + 0.5)
    return m if m < 60 else int(s / 300 + 0.5) * 5


def friendly_time(seconds: float) -> str:
    """'Under a minute', 'About 6 minutes', 'About 1 hour 20 minutes'."""
    s = max(0.0, seconds)
    if s < 45:
        return "Under a minute"
    if s < 90:
        return "About a minute"
    m = round_minutes(s)
    if m < 60:
        return f"About {m} minutes"
    h, m = divmod(m, 60)
    return f"About {h} hour{'s' if h > 1 else ''}" + (f" {m} minutes" if m else "")


def _load_starter() -> list[dict]:
    try:
        rules = json.loads(STARTER.read_text(encoding="utf-8")).get("rules", [])
        return [r for r in rules if isinstance(r, dict)]
    except (OSError, ValueError, AttributeError):
        return []


def _matches(when: dict, facts: dict) -> bool:
    for key, want in when.items():
        have = facts.get(key)
        if have is None:
            return False
        if isinstance(want, list) and len(want) == 2:
            if not (want[0] <= float(have) <= want[1]):
                return False
        elif have != want:
            return False
    return True


def _set(plan: Plan, why: dict, field: str, value, reason: str) -> None:
    if getattr(plan, field) != value:
        setattr(plan, field, value)
    why[field] = reason


def _rules(media: Media, f: dict, plan: Plan, why: dict) -> None:
    """The built-in rules: what each finding calls for."""
    video = media.kind == "video"
    if f["noise"] >= 0.55:
        _set(plan, why, "denoise", 2, "Strong noise clean-up: heavy noise would be sharpened into the picture")
    elif f["noise"] >= 0.25:
        _set(plan, why, "denoise", 1, "Light noise clean-up: some grain in the flat areas and shadows")
    if f["blockiness"] >= 0.35:
        _set(plan, why, "deblock", True, "Smooth the compression damage first, so the AI does not sharpen it")
    if video and f["flicker"] >= 0.3:
        _set(plan, why, "deflicker", True, "Steady the flicker between frames")
    if video and f["interlaced"]:
        _set(plan, why, "deinterlace", True, "Remove the interlacing comb lines before upscaling")
    if f["ai_generated"] >= 0.6 or (f["noise"] < 0.1 and f["sharpness"] < 0.45):
        if video:
            _set(plan, why, "grain", 1, "Fine film grain: hides the too-smooth 'plastic' look at 4K")
    if plan.denoise == 2 and video and plan.grain == 0:
        _set(plan, why, "grain", 1, "Fine film grain: puts back natural texture after the strong clean-up")
    if f["banding"] >= 0.4:
        _set(plan, why, "deband", True, "Smooth the colour banding in skies, walls and shadows")
    if f["noise"] >= 0.55 and f["blockiness"] >= 0.35:
        _set(plan, why, "model", "smooth", "The smooth model: this source is rough (heavy noise and compression), "
                                           "so cleaning comes before fine texture")


def _starter(media: Media, f: dict, plan: Plan, why: dict) -> list[str]:
    facts = dict(f)
    facts.update({"kind": media.kind, "short_side": min(media.width, media.height), "fps": media.fps,
                  "duration": media.duration, "camera": bool(f.get("camera"))})
    used = []
    for rule in _load_starter():
        if not _matches(rule.get("when", {}), facts):
            continue
        reason = rule.get("reason") or rule.get("name", "")
        for field, value in (rule.get("set") or {}).items():
            if hasattr(plan, field) and (media.kind == "video" or field not in ("deflicker", "deinterlace")):
                _set(plan, why, field, value, reason)
        for field, value in (rule.get("min") or {}).items():
            if hasattr(plan, field) and getattr(plan, field) < value:
                _set(plan, why, field, value, reason)
        used.append(rule.get("name", ""))
    return used


def _choose_quality(media: Media, plan: Plan, why: dict, memory: Memory) -> None:
    """One pass of the AI covers enlargements up to about 2.4 times; the rest is a plain resize. A second
    pass is added only where it shows (the picture has to grow 3.5 times or more) and the time allows."""
    plan.quality = "fast"
    r = route(media, plan)
    if not r.passes:
        why["quality"] = "Already at the finished size: cleaning up and finishing only, no AI upscale needed"
        return
    if r.model != "natural" or r.need < SECOND_PASS_FROM:
        return
    best = Plan.from_dict({**plan.to_dict(), "quality": "best"})
    t_best, t_fast = estimate(media, best, memory), estimate(media, plan, memory)
    if media.kind == "image" or t_best <= BEST_LIMIT_S:
        plan.quality = "best"
        why["quality"] = f"Two passes of the AI: the picture has to grow {r.need:.1f} times"
    else:
        why["quality"] = (f"One pass of the AI keeps it to {friendly_time(t_fast).lower()} (a second pass "
                          f"would take {friendly_time(t_best).lower()}; choose it under Adjust)")


FIELD_WORDS = {"denoise": {0: "no noise clean-up", 1: "light noise clean-up", 2: "strong noise clean-up"},
               "grain": {0: "no added grain", 1: "fine film grain", 2: "filmic grain"},
               "deblock": {True: "smooth compression blocks", False: "no deblocking"},
               "deflicker": {True: "steady the flicker", False: "no flicker fix"},
               "deinterlace": {True: "remove interlacing", False: "no deinterlacing"},
               "deband": {True: "smooth colour banding", False: "no banding fix"},
               "steady": {True: "calm shimmer", False: "no shimmer calming"},
               "quality": {"fast": "one AI pass", "best": "two AI passes"},
               "model": {"natural": "the natural model", "smooth": "the smooth model"}}


def _describe(field: str, value) -> str:
    if field == "ai_strength":
        return f"AI strength {value:.2f}"
    if field == "deliver":
        return f"deliver as {DELIVER_NAMES.get(value, value)}"
    if field == "size":
        return {"4k": "4K UHD", "1080p": "HD 1080p"}.get(value, f"{value} size")
    return FIELD_WORDS.get(field, {}).get(value, f"{field} {value}")


def suggest(findings: dict, memory: Memory | None = None) -> dict:
    """Findings -> {"plan", "reasons", "learned_from", "confidence", "estimate_s"}."""
    memory = memory or Memory()
    media = Media(**findings["media"])
    plan = Plan(deliver="prores" if media.kind == "video" else "png")
    why: dict[str, str] = {}
    _rules(media, findings, plan, why)
    _starter(media, findings, plan, why)
    _choose_quality(media, plan, why, memory)
    overrides, n_similar = memory.suggest_adjustments(findings)
    learned = 0
    for field, value in overrides.items():
        if field == "deliver":
            ok = value in (("prores", "h264", "h265") if media.kind == "video" else ("png", "tiff"))
            if not ok:
                continue
        if field == "model" and value not in MODELS:
            continue
        if getattr(plan, field, None) != value:
            setattr(plan, field, value)
            habit = field in ("deliver", "size") and field not in LEARNED_FIELDS
            why[field] = (f"You usually choose {_describe(field, value)}" if habit else
                          f"Learned from {n_similar} similar clip{'s' if n_similar != 1 else ''} you finished: "
                          f"{_describe(field, value)}")
            learned += 1
    if steadies(media, plan):
        why["steady"] = ("Calms shimmer: each frame is made with the frames beside it, so fine detail holds "
                         "still instead of crawling")
    est = estimate(media, plan, memory)
    r = route(media, plan)
    if plan.engine != "cloud" and r.passes and r.need >= SECOND_PASS_FROM:
        why["stretch"] = (f"Growing {r.need:.1f} times is a lot: clean and natural, but not as crisp as footage "
                          "shot in 4K. The cloud engine can add more fine detail (Adjust)")
    order = ["deinterlace", "deflicker", "deblock", "denoise", "model", "quality", "ai_strength", "steady", "deband",
             "grain", "size", "deliver", "stretch"]
    reasons = list(dict.fromkeys(why[k] for k in order if k in why))
    if not any(k in why for k in ("denoise", "deblock", "deflicker", "deinterlace")):
        reasons.insert(0, "No clean-up needed: noise, compression and flicker are all low")
    conf = 0.55
    frames_seen = findings.get("raw", {}).get("frames_measured", 1)
    conf += 0.15 if media.kind == "image" or frames_seen >= 12 else 0.05
    conf += min(0.25, 0.08 * n_similar) if learned or n_similar else 0
    if 0.35 <= findings.get("ai_generated", 0) <= 0.65:
        conf -= 0.1
    return {"plan": plan, "reasons": reasons, "learned_from": n_similar if learned else 0,
            "confidence": round(min(0.95, max(0.3, conf)), 2), "estimate_s": round(est, 1)}


def _res_name(media: Media) -> str:
    short = min(media.width, media.height)
    for n, name in ((2160, "4K"), (1440, "1440p"), (1080, "1080p"), (720, "720p"), (576, "SD 576p"),
                    (480, "SD 480p")):
        if abs(short - n) <= n * 0.03:
            return name
    return f"{media.width}x{media.height}"


def summary(findings: dict, plan: Plan, est: float) -> str:
    media = Media(**findings["media"])
    head = [_res_name(media)]
    if media.kind == "video":
        head += [f"{media.fps:g} fps", (f"{media.duration:.0f} s" if media.duration < 90
                                        else f"{media.duration / 60:.0f} min")]
    else:
        head.append("still picture")
    ai = findings.get("ai_generated", 0)
    traits = []
    if findings.get("sharpness", 1) < 0.4:
        traits.append("soft detail")
    if media.kind == "video" and findings.get("flicker", 0) >= 0.12:
        traits.append("slight flicker" if findings["flicker"] < 0.3 else "flicker")
    if findings.get("noise", 0) >= 0.25:
        traits.append("noisy" if findings["noise"] < 0.55 else "heavy noise")
    if findings.get("blockiness", 0) >= 0.35:
        traits.append("compressed" if findings["blockiness"] < 0.7 else "heavily compressed")
    if findings.get("banding", 0) >= 0.4:
        traits.append("colour banding")
    if findings.get("interlaced"):
        traits.append("interlaced")
    what = "video" if media.kind == "video" else "image"
    if ai >= 0.65:
        head.append(f"probably made by an AI {what} model")
    elif findings.get("camera"):
        head.append("filmed on a camera or phone" if media.kind == "video" else "from a camera or phone")
    first = ", ".join(head) + (f" ({', '.join(traits)})" if traits else "") + "."
    tw, th = target_size(media, plan)
    steps = _cleanup_words(plan) if media.kind == "video" else [w for w in _cleanup_words(plan)
                                                                if w not in ("steady the flicker", "remove interlacing")]
    size = {"4k": "4K UHD", "1080p": "HD 1080p"}.get(plan.size, f"{tw}x{th}")
    if route(media, plan).passes:
        steps.append(f"AI upscale to {size}" + (" (smooth model)" if plan.model == "smooth" else ""))
    else:
        steps.append(f"no upscale needed (already {size})")
    if steadies(media, plan):
        steps.append("calm shimmer")
    if plan.deband:
        steps.append("smooth colour banding")
    if plan.grain:
        steps.append("fine film grain" if plan.grain == 1 else "filmic grain")
    steps.append(f"deliver as {DELIVER_NAMES.get(plan.deliver, plan.deliver)}")
    plan_line = "Plan: " + ", ".join(steps) + "."
    return f"{first}\n{plan_line} {friendly_time(est)} on this computer."


def think(path: str | Path, memory: Memory | None = None) -> dict:
    """Look at the clip and decide what to do: findings, plan, reasons, summary, time estimate."""
    memory = memory or Memory()
    media = probe(path)
    findings = analyze(path, media)
    measured_speed("natural", measure=True)   # start the model now: it times itself, so the estimate is real
    s = suggest(findings, memory)
    return {"findings": findings, "plan": s["plan"], "reasons": s["reasons"],
            "summary": summary(findings, s["plan"], s["estimate_s"]), "estimate_s": s["estimate_s"],
            "confidence": s["confidence"], "learned_from": s["learned_from"]}


def is_supported(path: str | Path) -> bool:
    """A picture or a video file Clearline can try (judged by the extension)."""
    return is_image(path) or Path(path).suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v",
                                                           ".mxf", ".mpg", ".mpeg", ".ts", ".m2ts", ".wmv",
                                                           ".flv", ".3gp", ".dv", ".gif"}
