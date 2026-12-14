"""A stand-in for the real engine (make.py), with exactly the same interface.

It pretends to make trailers: a few seconds per stage, progress notes that read like the real thing, and
thumbnails of "the moments it chose" (frames taken from the film when ffmpeg can, otherwise cinematic
stills it draws itself). It then writes posters, short placeholder videos, timeline zips and a report, so
the window can be shown, tested and photographed before the real engine exists. The window uses it when
CUTLINE_DEMO=1 is set, or when toolkit.trailer.make cannot be imported.

CUTLINE_DEMO_SECONDS sets the seconds each stage takes (default 3).
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

STAGES = [("listen", "Listening to the film"), ("watch", "Watching every shot"), ("music", "Finding the music"),
          ("choose", "Choosing the moments"), ("cut", "Cutting the trailers"), ("check", "Checking every cut")]
CUTS = {"teaser": ("Teaser", 31.0, (1920, 1080)), "trailer": ("Trailer", 74.2, (1920, 1080)),
        "phone": ("Phone", 29.6, (1080, 1920))}
NOTES = {
    "listen": ["Reading the soundtrack", "Heard 214 lines of dialogue", "Marked the lines that carry the story",
               "Found 6 lines that work as a hook"],
    "watch": ["Looking at every shot", "Found 612 shots", "Scored each shot for faces, light and movement",
              "Kept the 140 strongest shots"],
    "music": ["Listening for the score", "The cue at 1:12:40 builds best (118 beats a minute)",
              "Found the beat and the big hits"],
    "choose": ["Building the story: setup, turn, climax", "Picked 23 moments", "Placed the hook line first",
               "Saved the best shot for the end"],
    "cut": ["Cutting the teaser to the beat", "Cutting the trailer to the beat", "Reframing the phone cut to 9:16",
            "Setting the title cards"],
    "check": ["Checking loudness", "Checking for black frames and flash frames", "Checking title cards stay on screen",
              "Every cut checked"],
}
PICKS = {"listen": 0, "watch": 3, "music": 1, "choose": 6, "cut": 3, "check": 0}  # thumbnails sent per stage


class Stopped(Exception):
    """The person pressed Cancel."""


def engine_name() -> str:
    return "Claude" if os.environ.get("ANTHROPIC_API_KEY") else "on its own"


def guess_title(film: str) -> str:
    """A tidy title from a file name: 'the.long.night.2024.1080p.BluRay.x264.mkv' -> 'The Long Night'."""
    stem = Path(film).stem
    stem = re.sub(r"[._]+", " ", stem)
    stem = re.split(r"\b(?:19|20)\d\d\b|\b\d{3,4}p\b|\b(?:bluray|blu ray|web ?rip|web ?dl|hdtv|dvdrip|x26[45]|h ?26[45]|"
                    r"hevc|prores|final|master|export|v\d+|draft|uhd|4k|hdr)\b", stem, flags=re.I)[0]
    stem = re.sub(r"[\[\(][^\]\)]*[\]\)]", " ", stem)
    stem = re.sub(r"[\[\]\(\)\{\}]", " ", stem)
    words = [w for w in re.sub(r"[-–]+", " ", stem).split() if w]
    if words and all(w.isupper() for w in words if w.isalpha()):
        words = [w.lower() for w in words]
    small = {"a", "an", "the", "and", "or", "of", "in", "on", "at", "to", "for", "by", "with"}
    out = [w.capitalize() if (i == 0 or w.lower() not in small) and not (w.isupper() and len(w) > 1)
           else (w if w.isupper() else w.lower()) for i, w in enumerate(words)]
    return " ".join(out) or "Untitled"


def feedback(folder: str, kind: str, liked: bool, note: str | None = None) -> None:
    """Keeps the person's verdict on one cut next to the results."""
    path = Path(folder) / "feedback.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        items = []
    items.append({"kind": kind, "liked": bool(liked), "note": note or "", "when": time.strftime("%Y-%m-%d %H:%M")})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items, indent=1), encoding="utf-8")


def learn_from_timeline(folder: str, edited_timeline_path: str) -> str:
    """Pretends to compare an editor's polished timeline with the cut it made, and says what it learned."""
    p = Path(edited_timeline_path)
    text = ""
    try:
        if p.suffix.lower() == ".zip":
            with zipfile.ZipFile(p) as z:
                text = " ".join(z.read(n).decode("utf-8", "replace") for n in z.namelist()[:4])
        else:
            text = p.read_text(encoding="utf-8", errors="replace")
    except (OSError, zipfile.BadZipFile):
        pass
    clips = len(re.findall(r"<clipitem|<asset-clip|<clip\b|^\d{3,}\s", text, flags=re.M)) or 18
    time.sleep(0.8)
    return (f"Learned from your editor's cut ({clips} clips): you held the quiet shots longer and moved the "
            f"first title earlier. The next trailers will do the same.")


def _seconds() -> float:
    try:
        return max(0.0, float(os.environ.get("CUTLINE_DEMO_SECONDS", "3")))
    except ValueError:
        return 3.0


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]+', " ", name).strip().rstrip(".") or "Untitled"


def _ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _duration(film: str) -> float | None:
    if shutil.which("ffprobe"):
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", film],
                             capture_output=True, text=True)
        try:
            return float(out.stdout.strip())
        except ValueError:
            return None
    try:
        import av
        with av.open(film) as c:
            return float(c.duration) / 1e6 if c.duration else None
    except Exception:
        return None


def _grab(film: str, at: float, out: Path, width: int = 480) -> bool:
    ff = _ffmpeg()
    if not ff:
        return False
    r = subprocess.run([ff, "-v", "error", "-y", "-ss", f"{at:.2f}", "-i", film, "-frames:v", "1", "-vf",
                        f"scale={width}:-2", "-q:v", "4", str(out)], capture_output=True)
    return r.returncode == 0 and out.is_file() and out.stat().st_size > 0


# ------------------------------------------------------------------ drawn stills

def _sky(w, h, top, bottom):
    from PIL import Image
    a = Image.new("RGB", (w, h), top)
    b = Image.new("RGB", (w, h), bottom)
    return Image.composite(b, a, Image.linear_gradient("L").resize((w, h)))


def _glow(img, x, y, r, colour, strength=1.0):
    from PIL import Image, ImageDraw, ImageFilter
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).ellipse((x - r, y - r, x + r, y + r), fill=int(255 * strength))
    m = m.filter(ImageFilter.GaussianBlur(r * 0.6))
    return Image.composite(Image.new("RGB", img.size, colour), img, m)


def _figure(d, cx: float, top: float, tall: float, colour: str) -> None:
    """A standing person seen against the light: head, shoulders, a coat, two legs."""
    head = tall * 0.12
    d.ellipse((cx - head * 0.42, top, cx + head * 0.42, top + head), fill=colour)
    sh = top + head * 1.05
    d.polygon([(cx - tall * 0.03, top + head * 0.9), (cx + tall * 0.03, top + head * 0.9), (cx + tall * 0.13, sh + tall * 0.04),
               (cx + tall * 0.12, top + tall * 0.58), (cx - tall * 0.12, top + tall * 0.58), (cx - tall * 0.13, sh + tall * 0.04)],
              fill=colour)
    d.polygon([(cx - tall * 0.11, top + tall * 0.56), (cx - tall * 0.01, top + tall * 0.56), (cx - tall * 0.02, top + tall),
               (cx - tall * 0.09, top + tall)], fill=colour)
    d.polygon([(cx + tall * 0.01, top + tall * 0.56), (cx + tall * 0.11, top + tall * 0.56), (cx + tall * 0.09, top + tall),
               (cx + tall * 0.02, top + tall)], fill=colour)


def _scene_dusk(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#2a1747", "#ff8a3d")
    img = _glow(img, w * rnd.uniform(0.3, 0.7), h * 0.62, h * 0.32, "#ffd08a", 0.9)
    d = ImageDraw.Draw(img)
    x = 0
    while x < w:
        bw = rnd.randint(int(w * 0.03), int(w * 0.08))
        bh = rnd.randint(int(h * 0.12), int(h * 0.45))
        d.rectangle((x, h - bh, x + bw, h), fill="#120c1c")
        for _ in range(rnd.randint(0, 6)):
            wx, wy = rnd.randint(x + 2, x + max(3, bw - 4)), rnd.randint(h - bh + 4, h - 6)
            d.rectangle((wx, wy, wx + max(1, w // 300), wy + max(1, h // 200)), fill="#ffcf7a")
        x += bw + rnd.randint(0, int(w * 0.01))
    return img


def _scene_road(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#05070f", "#13213a")
    d = ImageDraw.Draw(img)
    hz = int(h * 0.55)
    d.rectangle((0, hz, w, h), fill="#04050a")
    d.polygon([(w * 0.47, hz), (w * 0.53, hz), (w * 1.1, h), (-w * 0.1, h)], fill="#0e1424")
    for i in range(8):
        y0 = hz + (h - hz) * (i / 8) ** 1.6
        y1 = hz + (h - hz) * ((i + 0.5) / 8) ** 1.6
        d.polygon([(w * 0.5 - 1 - i * 0.6, y0), (w * 0.5 + 1 + i * 0.6, y0), (w * 0.5 + 2 + i, y1),
                   (w * 0.5 - 2 - i, y1)], fill="#c9b27a")
    cx = w * rnd.uniform(0.44, 0.56)
    for dx in (-1, 1):
        img = _glow(img, cx + dx * w * 0.045, hz + h * 0.12, h * 0.07, "#fff4dc", 1.0)
    img = _glow(img, w * 0.5, hz, h * 0.4, "#2a4a7a", 0.5)
    return img


def _scene_door(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#07080c", "#120d0a")
    dx = w * rnd.uniform(0.38, 0.58)
    dw, dh = w * 0.16, h * 0.64
    img = _glow(img, dx + dw / 2, h * 0.55, h * 0.55, "#7a4a22", 0.7)
    d = ImageDraw.Draw(img)
    d.rectangle((dx, h - dh - h * 0.08, dx + dw, h - h * 0.08), fill="#ffcf8f")
    d.polygon([(dx, h - h * 0.08), (dx + dw, h - h * 0.08), (dx + dw * 2.2, h), (dx - dw * 1.2, h)], fill="#5a3a20")
    _figure(d, dx + dw * 0.5, h - dh * 0.80 - h * 0.08, dh * 0.80, "#0a0806")
    return img


def _scene_sea(w, h, rnd):
    from PIL import ImageDraw
    hz = int(h * rnd.uniform(0.48, 0.58))
    img = _sky(w, h, "#0d3346", "#f2a263")
    d = ImageDraw.Draw(img)
    sea = _sky(w, h - hz, "#1d4f5c", "#06141c")
    img.paste(sea, (0, hz))
    sx = w * rnd.uniform(0.35, 0.65)
    img = _glow(img, sx, hz - h * 0.04, h * 0.1, "#fff1c9", 1.0)
    d = ImageDraw.Draw(img)
    for i in range(26):
        y = hz + 3 + i * (h - hz) / 26
        half = w * 0.01 + i * w * 0.004
        d.line((sx - half * rnd.uniform(0.4, 1), y, sx + half * rnd.uniform(0.4, 1), y), fill="#f7c58a", width=max(1, h // 300))
    return img


def _scene_forest(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#a9c4c9", "#2c4a4f")
    for layer, colour in enumerate(("#6f8f92", "#4b6b6f", "#2b4447", "#122224")):
        d = ImageDraw.Draw(img)
        base = h * (0.55 + layer * 0.13)
        x = -w * 0.05
        while x < w * 1.05:
            tw = w * rnd.uniform(0.03, 0.06) * (1 + layer * 0.4)
            th = h * rnd.uniform(0.25, 0.4) * (1 + layer * 0.3)
            d.polygon([(x, base), (x + tw / 2, base - th), (x + tw, base)], fill=colour)
            x += tw * rnd.uniform(0.5, 0.9)
        d.rectangle((0, base, w, h), fill=colour)
    return img


def _scene_moon(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#03050c", "#1a2340")
    mx, my, mr = w * rnd.uniform(0.6, 0.8), h * 0.32, h * 0.16
    img = _glow(img, mx, my, mr * 2.2, "#4a5f8f", 0.6)
    d = ImageDraw.Draw(img)
    d.ellipse((mx - mr, my - mr, mx + mr, my + mr), fill="#e9ecf2")
    d.polygon([(0, h * 0.72), (w * 0.35, h * 0.66), (w * 0.42, h * 0.70), (w * 0.44, h), (0, h)], fill="#04050a")
    _figure(d, w * 0.36, h * 0.575, h * 0.10, "#04050a")
    return img


def _scene_neon(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#08040f", "#14081c")
    d = ImageDraw.Draw(img)
    d.polygon([(0, 0), (w * 0.30, h * 0.15), (w * 0.30, h * 0.85), (0, h)], fill="#0e0a14")
    d.polygon([(w, 0), (w * 0.70, h * 0.15), (w * 0.70, h * 0.85), (w, h)], fill="#0e0a14")
    for i in range(5):
        colour = rnd.choice(("#ff2e7e", "#2ee6ff", "#ffb02e", "#7a4dff"))
        x = rnd.choice((w * rnd.uniform(0.05, 0.28), w * rnd.uniform(0.72, 0.95)))
        y = h * rnd.uniform(0.2, 0.6)
        img = _glow(img, x, y, h * 0.09, colour, 0.8)
        d = ImageDraw.Draw(img)
        d.rectangle((x - w * 0.004, y - h * 0.06, x + w * 0.004, y + h * 0.06), fill=colour)
        img = _glow(img, x, h * 0.93, h * 0.07, colour, 0.35)
    return img


def _scene_desert(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#f6c27a", "#f7e1b5")
    img = _glow(img, w * 0.5, h * 0.45, h * 0.14, "#ffffff", 0.9)
    d = ImageDraw.Draw(img)
    for i, colour in enumerate(("#d99a5b", "#c07c42", "#9c5a2b")):
        base = h * (0.55 + i * 0.12)
        pts = [(0, h)]
        for k in range(21):
            x = w * k / 20
            pts.append((x, base + math.sin(k * 0.7 + i * 2 + rnd.random()) * h * 0.04))
        pts.append((w, h))
        d.polygon(pts, fill=colour)
    cx = w * rnd.uniform(0.3, 0.7)
    d.rectangle((cx, h * 0.69, cx + w * 0.03, h * 0.705), fill="#2a1a10")
    return img


def _scene_fire(w, h, rnd):
    from PIL import ImageDraw
    img = _sky(w, h, "#050304", "#2a0d05")
    img = _glow(img, w * rnd.uniform(0.4, 0.6), h * 0.95, h * 0.55, "#ff7a1a", 0.9)
    img = _glow(img, w * 0.5, h * 0.85, h * 0.25, "#ffd27a", 0.8)
    d = ImageDraw.Draw(img)
    for _ in range(int(w / 6)):
        x, y = rnd.uniform(0, w), rnd.uniform(h * 0.2, h)
        r = rnd.uniform(0.5, 1.8) * w / 900
        d.ellipse((x - r, y - r, x + r, y + r), fill=rnd.choice(("#ffcf7a", "#ff9a3d", "#ffe6b0")))
    _figure(d, w * rnd.uniform(0.3, 0.7), h * 0.46, h * 0.56, "#060304")
    return img


SCENES = [_scene_dusk, _scene_door, _scene_road, _scene_sea, _scene_moon, _scene_neon, _scene_forest,
          _scene_fire, _scene_desert]


def still(w: int, h: int, n: int = 0, letterbox: bool = True):
    """A cinematic still (scene number n), with a film grade, vignette, grain and cinema bars."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    rnd = random.Random(1000 + n)
    img = SCENES[n % len(SCENES)](w, h, rnd).filter(ImageFilter.GaussianBlur(max(0.4, w / 1400)))
    v = Image.new("L", (w, h), 0)
    ImageDraw.Draw(v).ellipse((-w * 0.2, -h * 0.25, w * 1.2, h * 1.25), fill=255)
    v = v.filter(ImageFilter.GaussianBlur(min(w, h) * 0.18)).point(lambda x: int(90 + x * 165 / 255))
    img = ImageChops.multiply(img, Image.merge("RGB", (v, v, v)))
    img = ImageChops.add(img, Image.effect_noise((w, h), 6).convert("RGB"), 1, -128)
    if letterbox and w > h:
        bar = int((h - w / 2.39) / 2)
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, w, bar), fill="#000000")
        d.rectangle((0, h - bar, w, h), fill="#000000")
    return img


def poster(w: int, h: int, title: str, n: int = 0, frame=None, line: str = ""):
    """A poster frame for a cut: a moment from the film with the title set on it."""
    from PIL import Image, ImageDraw

    from . import look

    base = look.cover(frame, w, h) if frame is not None else still(w, h, n, letterbox=False)
    shade = Image.linear_gradient("L").resize((w, h)).point(lambda v: int(max(0, v - 90) * 1.25))
    base = Image.composite(Image.new("RGB", (w, h), "#000000"), base, shade)
    d = ImageDraw.Draw(base)
    size = int(min(w, h) * (0.10 if w > h else 0.085))
    f = look.font(size)
    words = title.upper()
    spaced = " ".join(words)
    while f.getlength(spaced) > w * 0.86 and size > 10:
        size -= 2
        f = look.font(size)
    tw = f.getlength(spaced)
    y = h * (0.70 if w > h else 0.74)
    d.text(((w - tw) / 2, y), spaced, font=f, fill="#f4f4f8")
    if line:
        f2 = look.font(max(9, size // 3), "regular")
        lw = f2.getlength(line)
        d.text(((w - lw) / 2, y + size * 1.35), line, font=f2, fill="#c3c6d4")
    return base


def make_sample_film(path: str, seconds: float = 40.0, size: tuple[int, int] = (960, 540),
                     voice: str | None = None) -> str:
    """A short test film from drawn stills (hard cuts between them) with a beat under it, made with ffmpeg.
    voice: an optional speech recording laid over the beat."""
    ff = _ffmpeg()
    if not ff:
        raise FileNotFoundError("ffmpeg is needed to make the sample film")
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.parent / (out.stem + "_frames")
    work.mkdir(exist_ok=True)
    shots = max(4, int(seconds // 5))
    each = seconds / shots
    lines = []
    for i in range(shots):
        p = work / f"shot{i:02d}.jpg"
        still(size[0], size[1], i).save(p, quality=90)
        lines += [f"file '{p.name}'", f"duration {each:.3f}"]
    lines.append(f"file 'shot{shots - 1:02d}.jpg'")
    (work / "list.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    beat = "aevalsrc='0.55*sin(2*PI*55*t)*exp(-9*mod(t,0.5))+0.12*sin(2*PI*220*t)*(0.6+0.4*sin(2*PI*0.25*t))':s=44100"
    cmd = [ff, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(work / "list.txt"),
           "-f", "lavfi", "-t", f"{seconds:.2f}", "-i", beat]
    if voice:
        cmd += ["-i", voice, "-filter_complex", "[1:a][2:a]amix=inputs=2:duration=first:weights=1 2[a]",
                "-map", "0:v", "-map", "[a]"]
    else:
        cmd += ["-map", "0:v", "-map", "1:a"]
    cmd += ["-vf", "fps=24,format=yuv420p", "-t", f"{seconds:.2f}", "-c:v", "libx264", "-preset", "veryfast",
            "-c:a", "aac", "-shortest", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    shutil.rmtree(work, ignore_errors=True)
    return str(out)


# ------------------------------------------------------------------ the pretend run

def run(film: str, out_dir: str, *, title: str | None = None, music: str | None = None,
        cuts: tuple = ("teaser", "trailer", "phone"), progress=None, stop=None, credit: str | None = None,
        cards: str | None = None, masters: bool = False) -> dict:
    """Pretends to make the trailers (same arguments and result as make.run)."""
    from PIL import Image

    title = (title or "").strip() or guess_title(film)
    cuts = tuple(c for c in cuts if c in CUTS) or ("trailer",)
    folder = Path(out_dir) / _safe(title)
    n = 2
    while folder.exists() and any(folder.iterdir()):
        folder = Path(out_dir) / f"{_safe(title)} ({n})"
        n += 1
    moments = folder / "working files" / "moments"
    moments.mkdir(parents=True, exist_ok=True)
    per = _seconds()
    length = _duration(film) if Path(film).is_file() else None
    frames: list = []
    rnd = random.Random(len(title))

    def say(stage: str, part: float, note: str, image: str | None = None) -> None:
        if progress:
            progress(stage, part, note, image)

    def moment(i: int) -> str:
        p = moments / f"moment{i:02d}.jpg"
        if length and _grab(film, length * (0.08 + 0.84 * rnd.random()), p):
            frames.append(Image.open(p).convert("RGB"))
            return str(p)
        img = still(480, 270, i + 3)
        img.save(p, quality=88)
        frames.append(img)
        return str(p)
    picked = 0
    for key, _label in STAGES:
        notes = NOTES[key]
        steps = 12
        sends = {round((j + 1) * steps / (PICKS[key] + 1)) for j in range(PICKS[key])}
        for i in range(steps):
            if stop is not None and stop.is_set():
                raise Stopped("Stopped by the person.")
            time.sleep(per / steps)
            image = None
            if i in sends:
                image = moment(picked)
                picked += 1
            if music and key == "music" and i == 0:
                note = f"Using your track: {Path(music).name}"
            else:
                note = notes[min(len(notes) - 1, i * len(notes) // steps)]
            say(key, (i + 1) / steps, note, image)
    out = []
    for i, kind in enumerate(cuts):
        label, secs, (w, h) = CUTS[kind]
        base = folder / f"{_safe(title)} - {label}"
        pic = poster(1280 if w > h else 720, 720 if w > h else 1280, title, i * 2 + 1,
                     frame=frames[(i * 3 + 2) % len(frames)] if frames else None,
                     line="COMING SOON" if kind != "phone" else "")
        pic.save(str(base) + ".jpg", quality=90)
        video = Path(str(base) + ".mp4")
        _video(pic, video)
        tl = Path(str(base) + " - timeline.zip")
        with zipfile.ZipFile(tl, "w") as z:
            z.writestr(f"{label}.xml", _xml(title, label, secs))
            z.writestr(f"{label}.edl", f"TITLE: {title} {label}\nFCM: NON-DROP FRAME\n001  AX  V  C  00:00:00:00 "
                                       f"00:00:04:00 00:00:00:00 00:00:04:00\n")
        out.append({"kind": kind, "label": label, "video": str(video), "poster": str(base) + ".jpg",
                    "seconds": secs, "width": w, "height": h, "timeline": str(tl)})
    # the same checks, worded the same way, as a real run makes for every cut
    items = []
    for kind in cuts:
        label, secs, (w, h) = CUTS[kind]
        frames_n = int(secs * 24)
        rows = [("No flashes of the wrong shot",
                 "No piece shows a stray bit (under 10 frames) of the shot next to it in the film."),
                ("No word cut off", "Every spoken piece starts and ends between words."),
                ("Length", f"{secs:.1f} seconds."),
                ("Exact length", f"{frames_n} frames, planned {frames_n}."),
                ("Sound matches picture", f"picture {secs:.2f} s, sound {secs:.2f} s."),
                ("Loudness", "-15.0 LUFS, peak -2.6 dBFS (aim -15 LUFS, peak under -1)."),
                ("Titles inside the safe area", "Every title card stays inside the title-safe frame."),
                ("No stray frames in the finished cut", "Checked the head and tail of every piece frame by frame."),
                ("Every line heard in full", "Listened to the finished cut: every line comes through whole."),
                ("Dissolves blend cleanly", "Every dissolve blends with no odd frame.")]
        if w > h:
            rows.insert(8, ("Every piece on its exact frame", "Every piece lined up with the film frame by frame."))
        items += [{"name": f"{label}: {n}", "ok": True, "note": note} for n, note in rows]
    if os.environ.get("CUTLINE_DEMO_WARN") and items:
        k = next(i for i, it in enumerate(items) if it["name"].endswith(": Loudness"))
        items[k] = dict(items[k], ok=False, note="-16.4 LUFS, peak -3.0 dBFS (aim -15 LUFS, peak under -1).")
    report = folder / "report.json"
    report.write_text(json.dumps({"title": title, "film": film, "music": music, "cuts": out, "checks": items},
                                 indent=1), encoding="utf-8")
    return {"folder": str(folder), "title": title, "cuts": out,
            "checks": {"passed": all(i["ok"] for i in items), "items": items}, "report": str(report)}


def _video(pic, video: Path) -> None:
    """A three-second clip of the poster (a stand-in for the real cut), or an empty file without ffmpeg."""
    ff = _ffmpeg()
    if ff:
        tmp = video.with_suffix(".frame.jpg")
        pic.save(tmp, quality=90)
        r = subprocess.run([ff, "-v", "error", "-y", "-loop", "1", "-i", str(tmp), "-f", "lavfi", "-i",
                            "anullsrc=r=48000:cl=stereo", "-t", "3", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p",
                            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(video)],
                           capture_output=True)
        tmp.unlink(missing_ok=True)
        if r.returncode == 0:
            return
    video.write_bytes(b"")


def _xml(title: str, label: str, secs: float) -> str:
    frames = int(secs * 24)
    return ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE xmeml>\n<xmeml version=\"5\"><sequence>"
            f"<name>{title} - {label}</name><duration>{frames}</duration><rate><timebase>24</timebase></rate>"
            "<media><video><track><clipitem><name>shot 1</name></clipitem></track></video></media>"
            "</sequence></xmeml>\n")
