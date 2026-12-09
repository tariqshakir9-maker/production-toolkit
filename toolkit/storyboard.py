"""Storyboards, animatics, previs clips and trailer assembly.

Pipeline:
  1. `shotlist`  script -> shotlist.json (one entry per panel, with an image prompt).
                 Claude reviews and improves the prompts and camera notes here.
  2. `board`     shotlist.json -> panel images + storyboard.html
                 Uses fal.ai when FAL_KEY is set (https://fal.ai, pay per image).
                 Without a key it draws labelled placeholder panels so the
                 whole pipeline can still be checked end to end.
  3. `animatic`  panels -> animatic.mp4 timed to the script's page count (ffmpeg).
  4. `previs`    panels -> short moving clips with a fal.ai image-to-video model.
  5. `assemble`  any images/clips (+ music) -> one cut, e.g. a teaser or pitch trailer.

Models are set with environment variables so they can be swapped as fal.ai
adds better ones, without changing code:
  FAL_IMAGE_MODEL  default "fal-ai/flux/dev"
  FAL_VIDEO_MODEL  no default: pick one from https://fal.ai/models (image-to-video)
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from .breakdown import _title, break_down
from .screenplay import load

DEFAULT_STYLE = ("cinematic film storyboard panel, graphite pencil sketch with grey wash, "
                 "clear staging, widescreen 16:9 composition, no text, no captions")
SECONDS_PER_EIGHTH = 7.5  # one page ≈ one minute of screen time
SHOT_TYPES = ["WIDE establishing shot", "MEDIUM shot", "CLOSE-UP", "OVER-THE-SHOULDER shot",
              "INSERT close-up", "LOW ANGLE shot"]


def _beats(action: str, limit: int) -> list[str]:
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", action) if len(s.strip()) > 3]
    sentences = [s for s in sentences if not re.fullmatch(r"\(.*\)", s)]
    merged: list[str] = []
    for s in sentences:  # fold very short beats ("Pitch dark.") into the next one
        if merged and len(merged[-1]) < 30:
            merged[-1] += " " + s
        else:
            merged.append(s)
    sentences = merged
    if len(sentences) <= limit:
        return sentences
    step = len(sentences) / limit
    return [sentences[int(i * step)] for i in range(limit)]


def make_shotlist(script_path: str, out_path: str, panels_per_scene: int = 4, style: str = DEFAULT_STYLE) -> Path:
    sp = load(script_path)
    bd = {b.number: b for b in break_down(sp)}
    shots = []
    for sc in sp.scenes:
        b = bd[sc.number]
        beats = _beats(sc.action_text, max(1, panels_per_scene - 1))
        setting = f"{_title(sc.location)}, {'interior' if sc.int_ext == 'INT' else 'exterior'}, {sc.day_night.lower()}"
        panels = [f"Establishing view of {_title(sc.location)}"] + beats
        seconds = b.eighths * SECONDS_PER_EIGHTH / len(panels)
        for i, beat in enumerate(panels):
            shot_type = SHOT_TYPES[0] if i == 0 else SHOT_TYPES[1 + (i - 1) % (len(SHOT_TYPES) - 1)]
            shots.append({
                "id": f"{sc.number}.{i + 1}",
                "scene": sc.number,
                "heading": sc.heading,
                "shot": shot_type,
                "action": beat,
                "cast": b.elements.get("cast", []),
                "seconds": round(seconds, 2),
                "prompt": f"{style}. {shot_type}. {setting}. {beat}",
            })
    out = Path(out_path)
    if out.suffix.lower() != ".json":  # a folder was given
        out = out / "shotlist.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"title": sp.title, "style": style, "shots": shots}, indent=2), encoding="utf-8")
    return out


# ------------------------------------------------------------------ images
def _have_fal() -> bool:
    return bool(os.environ.get("FAL_KEY"))


def _download(url: str, dest: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as r, dest.open("wb") as f:
        shutil.copyfileobj(r, f)


def _placeholder(shot: dict, dest: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1280, 720), (238, 236, 230))
    d = ImageDraw.Draw(img)
    d.rectangle([20, 20, 1259, 699], outline=(60, 60, 60), width=4)
    try:
        big = ImageFont.truetype("DejaVuSans-Bold.ttf", 44)
        small = ImageFont.truetype("DejaVuSans.ttf", 30)
    except OSError:
        big = small = ImageFont.load_default()
    d.text((60, 50), f"Panel {shot['id']} · {shot['shot']}", fill=(20, 20, 20), font=big)
    d.text((60, 120), shot["heading"], fill=(90, 90, 90), font=small)
    y = 220
    words, line = shot["action"].split(), ""
    for w in words:
        if len(line) + len(w) > 60:
            d.text((60, y), line, fill=(30, 30, 30), font=small)
            y, line = y + 44, ""
        line += w + " "
    d.text((60, y), line, fill=(30, 30, 30), font=small)
    d.text((60, 640), "PLACEHOLDER: add FAL_KEY to generate artwork", fill=(160, 40, 40), font=small)
    img.save(dest)


def generate_image(prompt: str, dest: Path, model: str | None = None) -> Path:
    import fal_client

    model = model or os.environ.get("FAL_IMAGE_MODEL", "fal-ai/flux/dev")
    result = fal_client.subscribe(model, arguments={"prompt": prompt, "image_size": "landscape_16_9",
                                                    "num_images": 1})
    url = (result.get("images") or [{}])[0].get("url") or result.get("image", {}).get("url")
    if not url:
        raise RuntimeError(f"fal.ai returned no image: {result}")
    tmp = dest.with_suffix(".download")
    _download(url, tmp)
    from PIL import Image  # models return JPEG/WebP/PNG; store every panel as real PNG

    with Image.open(tmp) as im:
        im.convert("RGB").save(dest, "PNG")
    tmp.unlink()
    return dest


def board(shotlist_path: str, out_dir: str | None = None, only_missing: bool = True) -> Path:
    data = json.loads(Path(shotlist_path).read_text(encoding="utf-8"))
    out = Path(out_dir or Path(shotlist_path).parent)
    panels = out / "panels"
    panels.mkdir(parents=True, exist_ok=True)
    use_fal = _have_fal()
    todo = sum(1 for s in data["shots"]
               if not (only_missing and (panels / f"panel_{s['id'].replace('.', '_')}.png").exists()
                       and not (use_fal and (panels / f"panel_{s['id'].replace('.', '_')}.placeholder").exists())))
    print(f"{todo} panel(s) to {'generate on fal.ai (paid)' if use_fal else 'draw as placeholders (free)'}.")
    for shot in data["shots"]:
        dest = panels / f"panel_{shot['id'].replace('.', '_')}.png"
        shot["image"] = f"panels/{dest.name}"
        placeholder_marker = dest.with_suffix(".placeholder")
        if only_missing and dest.exists() and not (use_fal and placeholder_marker.exists()):
            continue
        if use_fal:
            generate_image(shot["prompt"], dest)
            placeholder_marker.unlink(missing_ok=True)
        else:
            _placeholder(shot, dest)
            placeholder_marker.touch()
    Path(shotlist_path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    e = html.escape
    cards = "".join(
        f'<figure><img src="{e(s["image"])}" alt="Panel {e(s["id"])}"><figcaption><b>{e(s["id"])} · '
        f'{e(s["shot"])}</b> ({s["seconds"]}s)<br>{e(s["action"])}</figcaption></figure>'
        for s in data["shots"])
    page = out / "storyboard.html"
    page.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Storyboard: {e(data['title'])}</title>
<style>body{{font:15px/1.45 system-ui,sans-serif;margin:24px;background:#f4f3ef;color:#111}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:18px}}
figure{{margin:0;background:#fff;border:1px solid #ccc;padding:8px}} img{{width:100%;display:block}}
figcaption{{margin-top:6px}}</style></head><body><h1>Storyboard: {e(data['title'])}</h1>
<div class="grid">{cards}</div></body></html>""", encoding="utf-8")
    return page


# ------------------------------------------------------------------ video (ffmpeg)
def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def _segment(src: Path, dest: Path, seconds: float | None, size: str = "1920:1080", fps: int = 24) -> None:
    """Normalise one image or clip to a same-format silent segment."""
    vf = (f"scale={size}:force_original_aspect_ratio=decrease,pad={size}:(ow-iw)/2:(oh-ih)/2:color=black,"
          f"fps={fps},format=yuv420p")
    if src.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
        _ffmpeg("-loop", "1", "-t", f"{seconds or 3:.3f}", "-i", str(src), "-vf", vf, "-an",
                "-c:v", "libx264", "-preset", "veryfast", str(dest))
    else:
        args = ["-i", str(src)] + (["-t", f"{seconds:.3f}"] if seconds else [])
        _ffmpeg(*args, "-vf", vf, "-an", "-c:v", "libx264", "-preset", "veryfast", str(dest))


def assemble(items: list[tuple[str, float | None]], out_path: str, audio: str | None = None) -> Path:
    """Cut images and clips together in order, optionally under a music/voice track."""
    out = Path(out_path)
    missing = [src for src, _ in items if not Path(src).is_file()]
    if missing:
        raise FileNotFoundError("cannot find " + ", ".join(missing))
    if audio and not Path(audio).is_file():
        raise FileNotFoundError(f"cannot find {audio}")
    with tempfile.TemporaryDirectory() as tmp:
        segs = []
        for i, (src, secs) in enumerate(items):
            seg = Path(tmp) / f"seg_{i:04d}.mp4"
            _segment(Path(src), seg, secs)
            segs.append(seg)
        listing = Path(tmp) / "list.txt"
        listing.write_text("".join(f"file '{s}'\n" for s in segs))
        joined = Path(tmp) / "joined.mp4"
        _ffmpeg("-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(joined))
        if audio:
            _ffmpeg("-i", str(joined), "-i", audio, "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-c:a", "aac", "-shortest", str(out))
        else:
            shutil.copy(joined, out)
    return out


def animatic(shotlist_path: str, out_path: str | None = None, audio: str | None = None) -> Path:
    data = json.loads(Path(shotlist_path).read_text(encoding="utf-8"))
    base = Path(shotlist_path).parent
    if not all("image" in s for s in data["shots"]):
        board(shotlist_path)
        data = json.loads(Path(shotlist_path).read_text(encoding="utf-8"))
    items = [(str(base / s.get("clip", s["image"])), max(1.0, s["seconds"])) for s in data["shots"]]
    return assemble(items, out_path or str(base / "animatic.mp4"), audio)


def previs(shotlist_path: str, model: str | None = None, ids: list[str] | None = None) -> list[Path]:
    """Turn panels into short moving shots with a fal.ai image-to-video model."""
    import fal_client

    if not _have_fal():
        raise RuntimeError("FAL_KEY is not set. Add your fal.ai key first (see README).")
    model = model or os.environ.get("FAL_VIDEO_MODEL")
    if not model:
        raise RuntimeError("Set FAL_VIDEO_MODEL to an image-to-video model id from https://fal.ai/models")
    p = Path(shotlist_path)
    data = json.loads(p.read_text(encoding="utf-8"))
    base = p.parent
    if not all("image" in s for s in data["shots"]):
        raise RuntimeError("Run `board` first: previs clips start from the storyboard panels.")
    (base / "clips").mkdir(exist_ok=True)
    made = []
    for s in data["shots"]:
        if ids and s["id"] not in ids:
            continue
        image_url = fal_client.upload_file(base / s["image"])
        result = fal_client.subscribe(model, arguments={"prompt": s["prompt"], "image_url": image_url})
        url = (result.get("video") or {}).get("url")
        if not url:
            raise RuntimeError(f"fal.ai returned no video for {s['id']}: {result}")
        dest = base / "clips" / f"clip_{s['id'].replace('.', '_')}.mp4"
        _download(url, dest)
        s["clip"] = f"clips/{dest.name}"
        made.append(dest)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return made
