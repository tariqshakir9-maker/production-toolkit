"""Clearline: the app window (Windows and Mac).

The same family as Scriptline's window (toolkit/gui.py): a midnight window with a navigation rail
(Upscale, Results, Settings), a band of light behind the page title, the app's own title bar on
Windows, its own pop-ups, buttons, switches and scroll bar. Nothing here looks like a stock control.

The Upscale page is the one-click flow (see DESIGN.md): drop a clip, Clearline reads it at once
(brain.think) and says in plain English what it found and what it will do, a before/after of one
frame appears, and one big button makes it 4K. Jobs run in their own process so Cancel really stops
them. The results card teaches the app ("Looks great" / "Not quite").
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

APP_NAME = "Clearline"
MAC = sys.platform == "darwin"
WINDOWS = sys.platform.startswith("win")
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".mxf", ".mkv", ".avi", ".webm", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts",
             ".wmv", ".flv", ".3gp", ".dv", ".vob", ".y4m", ".gif"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp", ".exr", ".dpx", ".heic"}
MEDIA_TYPES = [("Video or picture", " ".join("*" + e for e in sorted(VIDEO_EXT | IMAGE_EXT))),
               ("All files", "*.*")]

SIZES = [("4k", "4K"), ("1080p", "1080p"), ("2x", "2×"), ("4x", "4×")]
SIZE_NAMES = {"4k": "4K UHD", "1080p": "HD 1080p", "2x": "2× larger", "4x": "4× larger"}
DELIVER_NAMES = {"prores": "ProRes 422 HQ", "h264": "H.264", "h265": "H.265 10-bit", "png": "PNG", "tiff": "TIFF"}
VIDEO_DELIVER = [("prores", "ProRes"), ("h264", "H.264"), ("h265", "H.265")]
IMAGE_DELIVER = [("png", "PNG"), ("tiff", "TIFF")]
DEFAULT_PLAN = {"size": "4k", "quality": "fast", "model": "natural", "ai_strength": 1.0, "denoise": 0,
                "deblock": False, "deflicker": False, "deinterlace": False, "deband": False, "grain": 0,
                "steady": True, "deliver": "prores", "engine": "local", "cloud_model": ""}
MODEL_NAMES = {"natural": "Natural", "smooth": "Smooth"}
# shown in Settings (the natural model's licence, CC BY 4.0, asks for its maker to be named)
MODEL_CREDITS = ("AI models: Natural is 2xNomosUni by Philip Hofmann (CC BY 4.0), Smooth is Real-ESRGAN by "
                 "Xintao Wang and others (BSD); Clearline adds its own colour lock to both. "
                 "Shimmer is calmed with OpenCV (Apache 2.0).")
PASS_NAMES = {"fast": "one", "best": "two"}

# The job's log lines start with these phrases (engine.run), so the window can tick its steps.
STEPS = [("Read the clip", "reading the clip"), ("Clean up", "cleaning up"), ("AI upscale", "upscaling"),
         ("Finish and deliver", "finishing")]

# "Not quite": what the person can say was off, and what Clearline changes for it.
NOT_QUITE = [
    ("plastic", "Too smooth / plastic", "The natural model, less clean-up, a little film grain"),
    ("noisy", "Too sharp / noisy", "More noise clean-up, a gentler AI"),
    ("blocky", "Still blocky", "Fix compression blocks and use the smooth model, which cleans harder"),
    ("flicker", "Flickers", "Steady the flicker between frames"),
    ("banding", "Bands in skies / walls", "Smooth the colour banding and add fine grain so it stays away"),
    ("colour", "Colours look off", "Keep more of the original picture and deliver in ProRes"),
]

THINKING = ["Looking at frames across the clip", "Measuring noise and compression", "Checking for flicker",
            "Judging detail and sharpness", "Comparing with clips it has seen", "Choosing the settings"]


# ------------------------------------------------------------------ plain helpers (no window needed)
def app_version() -> str:
    try:
        from ._version import __version__  # written by the release build
        return str(__version__).lstrip("v")
    except Exception:
        return "dev"


def button_text(size: str) -> str:
    """The big button's words: they follow the chosen size."""
    return {"4k": "Make it 4K", "1080p": "Make it 1080p", "2x": "Upscale 2×", "4x": "Upscale 4×"}.get(size, "Make it 4K")


def _target_size(width: int, height: int, size: str) -> tuple[int, int]:
    """The delivery size, by the same rule as engine.target_size (used if the engine can't be loaded):
    fit the box keeping the shape (a portrait picture uses the box on its side), even numbers rounded up,
    never smaller than the source."""
    import math

    def even_up(x: float) -> int:
        return max(2, int(math.ceil(x / 2 - 1e-9)) * 2)
    if size in ("2x", "4x"):
        k = 2.0 if size == "2x" else 4.0
    else:
        bw, bh = (3840, 2160) if size != "1080p" else (1920, 1080)
        if height > width:
            bw, bh = bh, bw
        k = max(1.0, min(bw / max(1, width), bh / max(1, height)))
    return even_up(width * k), even_up(height * k)


def target_size(media: dict, plan: dict) -> tuple[int, int]:
    try:
        from . import engine
        return tuple(engine.target_size(engine.Media(**_media_fields(media)), engine.Plan.from_dict(plan)))  # type: ignore[return-value]
    except Exception:
        return _target_size(int(media.get("width") or 0), int(media.get("height") or 0), plan.get("size", "4k"))


def _media_fields(media: dict) -> dict:
    keys = ("path", "kind", "width", "height", "fps", "frames", "duration", "has_audio", "codec")
    return {k: media.get(k) for k in keys}


def deliver_name(media: dict | None, plan: dict) -> str:
    d = plan.get("deliver", "prores")
    if media and media.get("kind") == "image" and d not in ("png", "tiff"):
        d = "png"
    if media and media.get("kind") == "video" and d in ("png", "tiff"):
        d = "prores"
    return DELIVER_NAMES.get(d, d.upper())


def target_line(media: dict | None, plan: dict) -> tuple[str, str]:
    """('4K UHD', '3840 × 2160 · ProRes 422 HQ'): the size's name, then the exact size and format."""
    size = plan.get("size", "4k")
    head = SIZE_NAMES.get(size, size)
    if not media or not media.get("width"):
        box = {"4k": "3840 × 2160", "1080p": "1920 × 1080"}.get(size, "")
        return head, " · ".join(x for x in (box, deliver_name(media, plan)) if x)
    w, h = target_size(media, plan)
    return head, f"{w} × {h} · {deliver_name(media, plan)}"


def duration_text(seconds: float) -> str:
    """'About 6 min', 'About 40 s', 'About 1 h 10 min'."""
    s = max(1, int(round(seconds or 0)))
    if s < 60:
        return f"About {max(5, int(round(s / 5.0)) * 5) if s > 7 else s} s"
    from .brain import round_minutes   # the same rounding as the reasons beside it, so the two always agree
    m = round_minutes(seconds)
    if m < 60:
        return f"About {m} min"
    return f"About {m // 60} h {m % 60} min" if m % 60 else f"About {m // 60} h"


def clock_text(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def spec_line(media: dict | None) -> str:
    """'1280 × 534 · 24 fps · 4.0 s · H.264 · sound' (what the clip is, in one line)."""
    if not media:
        return ""
    bits = [f"{media.get('width', 0)} × {media.get('height', 0)}"]
    if media.get("kind") == "video":
        fps = float(media.get("fps") or 0)
        if fps:
            bits.append(f"{fps:.3f}".rstrip("0").rstrip(".") + " fps")
        dur = float(media.get("duration") or 0)
        if dur:
            bits.append(f"{dur:.1f} s" if dur < 60 else f"{int(dur // 60)} min {int(dur % 60):02d} s")
    codec = (media.get("codec") or "").lower()
    names = {"h264": "H.264", "hevc": "H.265", "h265": "H.265", "prores": "ProRes", "vp9": "VP9", "av1": "AV1",
             "mpeg2video": "MPEG-2", "mjpeg": "Motion JPEG", "png": "PNG", "jpeg": "JPEG", "tiff": "TIFF",
             "webp": "WebP", "dnxhd": "DNxHD", "mpeg4": "MPEG-4"}
    if codec:
        bits.append(names.get(codec, codec.upper()))
    if media.get("kind") == "video":
        bits.append("sound" if media.get("has_audio") else "no sound")
    return " · ".join(bits)


def size_text(n: float) -> str:
    n = float(n or 0)
    for unit in ("bytes", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:,.0f} {unit}" if unit in ("bytes", "KB") else f"{n:,.1f} {unit}"
        n /= 1000
    return f"{n:.1f} TB"


def default_results_folder() -> Path:
    """Movies/Clearline on a Mac, Documents/Clearline on Windows (and elsewhere)."""
    home = Path.home()
    return home / ("Movies" if MAC else "Documents") / APP_NAME


def plan_changes(old: dict, new: dict) -> list[str]:
    """What differs between two plans, in plain words ('AI strength 100% → 80%')."""
    names = {"size": "Size", "quality": "AI passes", "model": "Model", "ai_strength": "AI strength",
             "denoise": "Noise clean-up", "deblock": "Fix blocks", "deflicker": "Steady flicker",
             "deinterlace": "Remove interlacing", "deband": "Smooth banding", "steady": "Calm shimmer",
             "grain": "Grain", "deliver": "Delivery", "engine": "Engine", "cloud_model": "Cloud model"}
    words = {"denoise": ["off", "light", "strong"], "grain": ["off", "fine", "filmic"]}

    def say(k, v):
        if k == "ai_strength":
            return f"{round(float(v) * 100)}%"
        if k in words:
            return words[k][max(0, min(2, int(v)))]
        if isinstance(v, bool):
            return "on" if v else "off"
        if k == "deliver":
            return DELIVER_NAMES.get(v, v)
        if k == "size":
            return SIZE_NAMES.get(v, v)
        if k == "engine":
            return {"local": "this computer", "cloud": "fal.ai"}.get(v, v)
        if k == "model":
            return MODEL_NAMES.get(v, str(v))
        if k == "quality":
            return PASS_NAMES.get(v, str(v))
        return str(v)
    out = []
    for k in names:
        a, b = old.get(k, DEFAULT_PLAN.get(k)), new.get(k, DEFAULT_PLAN.get(k))
        if k == "ai_strength":
            if abs(float(a) - float(b)) < 0.005:
                continue
        elif a == b:
            continue
        out.append(f"{names[k]} {say(k, a)} → {say(k, b)}")
    return out


def not_quite_plan(plan: dict, issues, kind: str = "video") -> dict:
    """The plan to try after the person said what was off (keys of NOT_QUITE)."""
    p = {**DEFAULT_PLAN, **plan}
    issues = set(issues or ())
    if "plastic" in issues:
        if p["model"] == "smooth":
            p["model"] = "natural"            # the smooth model is the usual cause
        else:
            p["ai_strength"] = round(max(0.3, float(p["ai_strength"]) - 0.2), 2)
        p["denoise"] = max(0, int(p["denoise"]) - 1)
        p["grain"] = min(2, max(1, int(p["grain"]) + 1))
    if "noisy" in issues:
        p["denoise"] = min(2, int(p["denoise"]) + 1)
        p["ai_strength"] = round(max(0.3, float(p["ai_strength"]) - 0.1), 2)
        p["grain"] = max(0, int(p["grain"]) - 1)
    if "blocky" in issues:
        p["deblock"] = True
        p["model"] = "smooth"
        p["denoise"] = max(1, int(p["denoise"]))
    if "banding" in issues:
        p["deband"] = True
        p["grain"] = max(1, int(p["grain"]))
    if "flicker" in issues and kind == "video":
        p["deflicker"] = True
    if "colour" in issues:
        p["ai_strength"] = round(max(0.3, float(p["ai_strength"]) - 0.1), 2)
        if kind == "video" and p["deliver"] in ("h264", "h265"):
            p["deliver"] = "prores"
    return p


def step_index(msg: str) -> int | None:
    """Which step a log line starts (0-3), 4 for 'Done.', None for any other line."""
    low = msg.strip().lower()
    if low.startswith("done."):
        return len(STEPS)
    for i, (_, key) in enumerate(STEPS):
        if low.startswith(key):
            return i
    return None


def friendly_error(e: BaseException) -> str:
    """What went wrong, in words someone who isn't technical can act on."""
    text = str(e) or e.__class__.__name__
    low, kind = text.lower(), e.__class__.__name__
    if isinstance(e, PermissionError):
        return ("Clearline could not write the finished file: the results folder is read-only, or the file is open "
                "in another program. Close it (or choose another results folder in Settings) and try again.")
    if isinstance(e, MemoryError) or "out of memory" in low or "bad_alloc" in low or "failed to allocate" in low:
        return ("This computer ran out of memory for a picture this big. Choose one AI pass (Adjust), or a "
                "smaller size, and try again.")
    if "no space left" in low or "disk full" in low or getattr(e, "errno", None) == 28:
        return "The disk is full. Free some space (4K files are large) or choose another results folder."
    if isinstance(e, FileNotFoundError) and "ffmpeg" in low:
        return "The video tools are missing. Reinstall Clearline."
    if isinstance(e, FileNotFoundError):
        return f"A file could not be found: {getattr(e, 'filename', None) or text}"
    if kind in ("ConnectError", "ConnectionError", "APIConnectionError", "TimeoutException") or (
            "connection" in low and ("refused" in low or "reset" in low)):
        return "Couldn't reach fal.ai. Check the internet connection, or switch the engine to this computer."
    if "invalid data found" in low or "could not open" in low and "video" in low:
        return "This file can't be read as a video or picture. Export it again (MP4, MOV or PNG work best)."
    return text


def remove_partial(out_dir, stem: str, since: float) -> list[str]:
    """Delete what a stopped job left half-written in out_dir (its files made since `since`)."""
    gone = []
    d = Path(out_dir)
    if not d.is_dir():
        return gone
    for f in d.iterdir():
        try:
            if (f.is_file() and f.name.lstrip(".").startswith(f"{stem} - Clearline")
                    and f.stat().st_mtime >= since - 2):
                f.unlink()
                gone.append(f.name)
        except OSError:
            pass
    return gone


def stop_process(proc) -> None:
    """Stop a job's process and everything it started (its ffmpeg helpers too), at once."""
    if proc is None:
        return
    try:
        if WINDOWS:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=0x08000000, check=False)  # CREATE_NO_WINDOW
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)  # the job made itself the head of its own group
    except Exception:
        pass
    try:
        if proc.is_alive():
            proc.terminate()
        proc.join(timeout=5)
    except Exception:
        pass


def open_path(path: str) -> None:
    """Open a file or folder with the computer's own program for it."""
    if WINDOWS:
        os.startfile(path)  # noqa: S606 (the person's own file)
    elif MAC:
        subprocess.run(["open", path], check=False)
    else:
        subprocess.run(["xdg-open", path], check=False)


def show_in_folder(path: str) -> None:
    """Open the folder with the file picked out in it."""
    p = Path(path)
    try:
        if WINDOWS:
            subprocess.run(["explorer", "/select,", str(p)], check=False)
        elif MAC:
            subprocess.run(["open", "-R", str(p)], check=False)
        else:
            open_path(str(p.parent))
    except OSError:
        open_path(str(p.parent))


def grab_frame(path: str, at: float | None = None):
    """One frame of a video (the middle when `at` is None) or the picture itself, as a Pillow RGB image."""
    from PIL import Image

    p = Path(path)
    if p.suffix.lower() in IMAGE_EXT:
        img = Image.open(p)
        img.load()
        return img.convert("RGB")
    import av
    with av.open(str(p)) as c:
        s = c.streams.video[0]
        dur = (c.duration / 1e6) if c.duration else float((s.duration or 0) * (s.time_base or 0))
        t = dur / 2 if at is None else max(0.0, at)
        if t > 0.2 and s.time_base:
            try:
                c.seek(int(t / s.time_base), stream=s, any_frame=False, backward=True)
            except Exception:
                pass
        first = None
        for frame in c.decode(s):
            first = first or frame
            if frame.time is None or frame.time >= t - 0.02:
                return frame.to_image().convert("RGB")
        if first is not None:
            return first.to_image().convert("RGB")
    raise ValueError(f"No picture found in {p.name}")


# ------------------------------------------------------------------ the job, in its own process
def _child(path: str, plan: dict, out_dir: str, env: dict, q, findings: dict | None = None) -> None:
    """Runs one upscale in its own process and reports back through the queue."""
    if not WINDOWS:
        try:  # its own process group, so Cancel can stop the ffmpeg helpers with it (stop_process)
            os.setpgrp()
        except Exception:
            pass
    for k, v in (env or {}).items():
        if v:
            os.environ[k] = v
    try:
        from . import engine
        p = engine.Plan.from_dict(plan)

        def log(m: str) -> None:
            q.put(("log", str(m)))

        def progress(part: float, detail: str = "") -> None:
            q.put(("progress", float(part), str(detail)))
        if p.engine == "cloud":
            from . import cloud
            r = cloud.upscale(path, p, out_dir, log, progress, None)
        else:
            r = engine.run(path, p, out_dir, log=log, progress=progress, cancel=None, findings=findings)
        q.put(("done", r))
    except BaseException as e:  # reported in the window
        q.put(("error", friendly_error(e), traceback.format_exc()))


def selftest(media: str, out: str, log_file: str) -> int:
    """Headless check of the packaged app: `Clearline.exe --selftest <media> <outdir> <log>`.
    Reads the file, thinks, upscales it with a fast 1080p plan, checks the output, then runs the same job
    through the child-process path the window uses."""
    Path(out).mkdir(parents=True, exist_ok=True)
    with open(log_file, "w", encoding="utf-8") as fh:
        def log(m: str) -> None:
            fh.write(str(m) + "\n")
            fh.flush()
            try:
                print(m, flush=True)
            except Exception:
                pass
        try:
            # the window is made of pictures drawn with the app's own fonts: prove they load in the packaged
            # app before anything else (a font library that clashes with another part shows up here)
            from . import look
            card_pic = look.splash(560, 340, "selftest", 1.0)
            log(f"Look: opening card {card_pic.size[0]}x{card_pic.size[1]}, wordmark {look.wordmark(1.0, size=46).size}")
            from . import brain, engine
            m = engine.probe(media)
            log(f"Probe: {m.kind} {m.width}x{m.height} {m.fps:g} fps {m.duration:.2f} s, {m.frames} frames, "
                f"codec {m.codec}, sound {m.has_audio}")
            log(f"ffmpeg: {engine.ffmpeg_exe()}")
            t0 = time.time()
            r = brain.think(media)
            log(f"Think ({time.time() - t0:.1f} s): {r['summary']}")
            for line in r.get("reasons", []):
                log(f"  - {line}")
            log(f"  confidence {r.get('confidence', 0):.2f}, learned from {r.get('learned_from', 0)}, "
                f"estimate {r.get('estimate_s', 0):.0f} s")
            plan = r["plan"] if not isinstance(r["plan"], dict) else engine.Plan.from_dict(r["plan"])
            plan.size, plan.quality, plan.engine = "1080p", "fast", "local"
            plan.deliver = "png" if m.kind == "image" else "h264"
            log(f"Lessons known: {brain.Memory().count()}")
            if m.kind == "video" and m.frames > 30:
                # one second of the clip is enough to prove the whole path (and keeps the build check short)
                piece = str(Path(out) / ("selftest piece" + Path(media).suffix))
                subprocess.run([engine.ffmpeg_exe(), "-nostdin", "-v", "error", "-y", "-i", media, "-t", "1",
                                "-c", "copy", piece], check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
                media, m = piece, engine.probe(piece)
                log(f"Piece for the run: {m.frames} frames, sound {m.has_audio}")
            res = engine.run(media, plan, out, log=log, progress=lambda part, detail="": None)
            for note in engine.get_upscaler(plan.model).notes:
                log(f"Device: {note}")
            if res.get("seconds"):
                log(f"Speed: {res['frames'] / res['seconds']:.2f} frames a second to {res['width']}x{res['height']} "
                    f"on the {res.get('provider')}")
            outp = Path(res["output"])
            got = engine.probe(str(outp))
            want = engine.target_size(m, plan)
            log(f"Output: {outp.name} {got.width}x{got.height} ({size_text(outp.stat().st_size)}), "
                f"{res.get('seconds', 0):.1f} s on {res.get('provider')}")
            ok = outp.stat().st_size > 0 and (got.width, got.height) == tuple(want)
            if not ok:
                raise RuntimeError(f"output is {got.width}x{got.height}, expected {want}")
            if m.kind == "video" and m.frames > 1 and res.get("passes"):
                # every clip the model enlarges has its shimmer calmed: a build without that part is not
                # the app that was tested
                from . import steady
                if not res.get("steady"):
                    raise RuntimeError("shimmer was not calmed (is OpenCV in this build? "
                                       f"available: {steady.available()})")
                log(f"Calm shimmer: on (OpenCV {steady.version()}, about "
                    f"{steady.frame_seconds(3840, 2160):.2f} s for a 4K frame on this processor)")
            seen: list = []
            before, after = engine.preview(media, plan, first=lambda b, a: seen.append(a.size))
            log(f"Preview: {before.size} / {after.size}" + (", shown first on its own" if seen else ""))
            # the window runs jobs in a second process: check that works in the packaged app too
            import multiprocessing as mp
            ctx = mp.get_context("spawn")
            qq = ctx.Queue()
            proc = ctx.Process(target=_child, args=(media, plan.to_dict(), str(Path(out) / "window"), {}, qq),
                               daemon=True)
            proc.start()
            msg: tuple = ("log", "")
            parts = 0
            while msg[0] in ("log", "progress"):
                msg = qq.get(timeout=900)
                if msg[0] == "log":
                    log("  [window job] " + msg[1])
                elif msg[0] == "progress":
                    parts += 1
            proc.join(30)
            if msg[0] != "done":
                raise RuntimeError("window job failed: " + str(msg[1:]))
            if not Path(msg[1]["output"]).is_file():
                raise RuntimeError("the window job wrote no file")
            log(f"Window job in its own process: OK ({parts} progress updates)")
            log("SELFTEST OK")
            return 0
        except Exception:
            log(traceback.format_exc())
            log("SELFTEST FAILED")
            return 1


def leave(code: int = 0) -> None:
    """End the app's process at once, after the window has closed. A preview or a read can still be at
    work inside the model on another thread; an ordinary exit takes the model's parts away from under
    it, and the app then ends with a crash report instead of quietly (seen when a window closed in the
    middle of a preview). Everything worth keeping was dealt with when the window closed: the settings
    are saved, a running job is stopped and its half-made file removed."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:
            pass
    os._exit(code)


# ------------------------------------------------------------------ the window
def main() -> None:
    if WINDOWS:
        try:  # sharp text on high-resolution screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    import tkinter as tk
    from tkinter import filedialog, ttk
    from tkinter import font as tkfont

    from PIL import Image, ImageTk

    from toolkit import art
    from toolkit import brand as B
    from toolkit import chrome
    from toolkit.gui import _fit_geometry, _ui_fonts, _windows_polish

    from . import home, keys
    from . import look as L

    settings = home.load_settings()
    env = os.environ.get
    shooting = bool(env("CLEARLINE_GUI_SHOT"))

    try:  # drag and drop of files onto the window
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    root.title(APP_NAME)
    if MAC:  # a Mac counts in points (72 to the inch): draw everything the size it is on Windows
        root.tk.call("tk", "scaling", 96 / 72)
    root.minsize(1140, 720)
    root.geometry(env("CLEARLINE_GUI_SIZE") or _fit_geometry(settings.get("geometry"), root))
    S = max(1.0, root.winfo_fpixels("1i") / 96)

    def px(n: float) -> int:
        return round(n * S)
    keep: dict = {}  # pictures the window shows (Tk forgets a picture nobody holds on to)
    want_splash = env("CLEARLINE_GUI_SPLASH", "0" if shooting and not env("CLEARLINE_GUI_SPLASH_SHOT") else "1") != "0"
    splash = None
    if want_splash:
        try:
            root.withdraw()
            splash = _Splash(root, S)
        except Exception:  # never let the opening card stop the app from opening
            splash = None
            root.deiconify()
    own_frame = chrome.wanted() and (chrome.frameless(root, show=splash is None) or not chrome.WINDOWS)
    frame = chrome.Frame(root)
    style = ttk.Style()
    try:  # Sun Valley recoloured to the family's midnight and accent (the same copy Scriptline makes)
        tcl = B.themed_sv_ttk(home.app_home())
        if tcl is None:
            raise ImportError
        style.tk.call("source", str(tcl))
        root._sv_ttk_loaded = True  # type: ignore[attr-defined]
        style.theme_use("sun-valley-dark")
    except Exception:
        try:
            import sv_ttk
            sv_ttk.set_theme("dark")
        except Exception:
            pass
    BG = style.lookup("TFrame", "background") or B.BG
    root.configure(bg=BG)
    ui, display, mono = _ui_fonts(tkfont)
    F = {"body": (ui, 10), "small": (ui, 9), "bold": (ui, 10, "bold"), "h1": (display, 24, "bold"),
         "h2": (display, 12, "bold"), "nav": (ui, 11), "navb": (ui, 11, "bold"), "mono": (mono, 9),
         "big": (display, 13, "bold"), "huge": (display, 22, "bold"), "lead": (ui, 11), "caps": (ui, 8, "bold"),
         "num": (display, 30, "bold")}
    style.configure("H2.TLabel", font=F["h2"])
    keep["icon"] = ImageTk.PhotoImage(L.logo(256))
    root.iconphoto(True, keep["icon"])
    if splash:
        splash.step(0.3)
    measure = {k: tkfont.Font(font=F[k]) for k in ("small", "body", "big", "bold", "lead")}

    def cut(text: str, room: int, font: str = "small") -> str:
        f = measure[font]
        if f.measure(text) <= room:
            return text
        while len(text) > 4 and f.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…"

    def fade(win, a0: float, a1: float, ms: int = 180, then=None) -> None:
        steps = max(1, ms // 16)

        def go_(i=0):
            try:
                if not win.winfo_exists():
                    return
                win.attributes("-alpha", a0 + (a1 - a0) * (i / steps))
            except Exception:
                i = steps
            if i < steps:
                win.after(16, go_, i + 1)
            elif then:
                then()
        go_()

    def label(parent, text: str = "", font: str = "body", fg: str = B.INK, **kw) -> tk.Label:
        return tk.Label(parent, **{"text": text, "bg": BG, "fg": fg, "font": F[font], "bd": 0, "anchor": "w",
                                   "justify": "left", **kw})

    def wrapping(parent, text: str = "", font: str = "small", fg: str = B.MUTE, **kw) -> tk.Label:
        """A label that wraps to whatever width its panel has."""
        lab = label(parent, text, font, fg, **kw)
        lab.bind("<Configure>", lambda e: lab.configure(wraplength=max(120, e.width - 4)))
        return lab

    def caps(parent, text: str, fg: str = "#8d93ab") -> tk.Label:
        spaced = "   ".join("\u2009".join(word) for word in text.upper().split())  # letter-spaced small capitals
        return label(parent, spaced, "caps", fg)

    # ------------------------------------------------------------ drawn controls
    class ArtButton(tk.Canvas):
        """The glowing gradient button (glass=True: the quiet frosted one). text=, command= as usual."""

        def __init__(self, parent, text: str = "", command=None, height: int = 46, fit: bool = False,
                     glass: bool = False, size: int | None = None, bg: str | None = None, min_w: int = 120):
            self.pad, self.text, self.command, self.mode, self.pics = px(9 if not glass else 4), text, command, "normal", {}
            self.glass, self.enabled, self.bgc = glass, True, bg or BG
            self.tall = px(height) + 2 * self.pad
            self.size = size or (15 if height >= 44 else 13 if height >= 34 else 11)
            wide = px(min_w)
            if fit:
                wide = int(B._font(round(self.size * S), bold=True).getlength(text)) + 2 * self.pad + px(34)
            super().__init__(parent, width=wide, height=self.tall, bg=self.bgc, highlightthickness=0, bd=0,
                             cursor="hand2")
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Configure>", lambda e: self.paint())
            self.bind("<Enter>", lambda e: self.show("hover"))
            self.bind("<Leave>", lambda e: self.show("normal"))
            self.bind("<ButtonPress-1>", lambda e: self.show("down"))
            self.bind("<ButtonRelease-1>", self.release)

        def show(self, mode: str) -> None:
            self.mode = mode
            self.paint()

        def release(self, e) -> None:
            inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
            self.show("hover" if inside else "normal")
            if inside and self.command and self.enabled:
                self.command()

        def enable(self, on: bool) -> None:
            self.enabled = on
            self.configure(cursor="hand2" if on else "")
            self.paint()

        def paint(self) -> None:
            w = self.winfo_width()
            if w < 40:
                return
            mode = self.mode if self.enabled else "off"
            k = (w, self.text, mode)
            if k not in self.pics:
                if len(self.pics) > 24:
                    self.pics.clear()
                self.pics[k] = ImageTk.PhotoImage(art.button(w, self.tall, self.text, self.bgc, mode, self.pad, S,
                                                             size=self.size, glass=self.glass))
            self.itemconfigure(self.item, image=self.pics[k])

        def configure(self, cnf=None, **kw):
            if "text" in kw:
                self.text = kw.pop("text")
            if "command" in kw:
                self.command = kw.pop("command")
            out = super().configure(cnf, **kw) if (cnf or kw) else None
            if hasattr(self, "item"):
                self.paint()
            return out
        config = configure

    class Seg(tk.Canvas):
        """A row of choices in a rounded groove (values, labels). on_change(value)."""

        def __init__(self, parent, choices, value, on_change=None, height: int = 32, width: int = 260):
            self.choices, self.value, self.on_change, self.hover, self.pic = list(choices), value, on_change, -1, None
            super().__init__(parent, width=px(width), height=px(height), bg=BG, highlightthickness=0, bd=0,
                             cursor="hand2")
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Configure>", lambda e: self.paint())
            self.bind("<Motion>", self.move)
            self.bind("<Leave>", lambda e: self.move(None))
            self.bind("<ButtonRelease-1>", self.click)

        def at(self, x: int) -> int:
            return max(0, min(len(self.choices) - 1, int(x / max(1, self.winfo_width()) * len(self.choices))))

        def move(self, e) -> None:
            h = -1 if e is None else self.at(e.x)
            if h != self.hover:
                self.hover = h
                self.paint()

        def click(self, e) -> None:
            v = self.choices[self.at(e.x)][0]
            if v != self.value:
                self.set(v)
                if self.on_change:
                    self.on_change(v)

        def set(self, value, choices=None) -> None:
            if choices is not None:
                self.choices = list(choices)
            self.value = value
            self.paint()

        def paint(self) -> None:
            w, h = self.winfo_width(), int(self["height"])
            if w < 40:
                return
            idx = next((i for i, (v, _) in enumerate(self.choices) if v == self.value), -1)
            self.pic = ImageTk.PhotoImage(L.segmented(w, h, [t for _, t in self.choices], idx, self.hover, BG, S))
            self.itemconfigure(self.item, image=self.pic)

    class Switch(tk.Canvas):
        def __init__(self, parent, value: bool, on_change=None):
            self.value, self.on_change, self.hot = value, on_change, False
            super().__init__(parent, width=px(38), height=px(22), bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Enter>", lambda e: self.heat(True))
            self.bind("<Leave>", lambda e: self.heat(False))
            self.bind("<ButtonRelease-1>", lambda e: self.flip())
            self.paint()

        def heat(self, on: bool) -> None:
            self.hot = on
            self.paint()

        def flip(self) -> None:
            self.set(not self.value)
            if self.on_change:
                self.on_change(self.value)

        def set(self, v: bool) -> None:
            self.value = bool(v)
            self.paint()

        def paint(self) -> None:
            self.pic = ImageTk.PhotoImage(L.switch(self.value, S, BG, self.hot))
            self.itemconfigure(self.item, image=self.pic)

    class Slider(tk.Canvas):
        def __init__(self, parent, value: float, lo: float, hi: float, on_change=None, on_done=None):
            self.value, self.lo, self.hi, self.on_change, self.on_done, self.hot = value, lo, hi, on_change, on_done, False
            super().__init__(parent, width=px(200), height=px(26), bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Configure>", lambda e: self.paint())
            self.bind("<Enter>", lambda e: self.heat(True))
            self.bind("<Leave>", lambda e: self.heat(False))
            self.bind("<ButtonPress-1>", self.drag)
            self.bind("<B1-Motion>", self.drag)
            self.bind("<ButtonRelease-1>", lambda e: self.on_done and self.on_done(self.value))

        def heat(self, on: bool) -> None:
            self.hot = on
            self.paint()

        def drag(self, e) -> None:
            w = max(1, self.winfo_width())
            r = int(self["height"]) * 0.3
            part = max(0.0, min(1.0, (e.x - r) / max(1, w - 2 * r)))
            v = round(self.lo + part * (self.hi - self.lo), 2)
            if v != self.value:
                self.value = v
                self.paint()
                if self.on_change:
                    self.on_change(v)

        def set(self, v: float) -> None:
            self.value = float(v)
            self.paint()

        def paint(self) -> None:
            w = self.winfo_width()
            if w < 40:
                return
            part = (self.value - self.lo) / max(1e-6, self.hi - self.lo)
            self.pic = ImageTk.PhotoImage(L.slider(w, int(self["height"]), part, BG, S, self.hot))
            self.itemconfigure(self.item, image=self.pic)

    class Slim(tk.Canvas):
        """The app's own scroll bar: a thin rounded thumb that brightens under the mouse."""

        def __init__(self, parent, command):
            super().__init__(parent, width=px(8), bg=BG, highlightthickness=0, bd=0)
            self.command, self.span, self.grab_at, self.hot = command, (0.0, 1.0), None, False
            self.bind("<Configure>", lambda e: self.paint())
            self.bind("<Enter>", lambda e: self.glow(True))
            self.bind("<Leave>", lambda e: self.glow(False))
            self.bind("<ButtonPress-1>", self.press)
            self.bind("<B1-Motion>", self.pull)
            self.bind("<ButtonRelease-1>", lambda e: setattr(self, "grab_at", None))

        def set(self, first, last) -> None:
            self.span = (float(first), float(last))
            self.paint()

        def glow(self, on: bool) -> None:
            self.hot = on
            self.paint()

        def paint(self) -> None:
            h, w = self.winfo_height(), self.winfo_width()
            self.delete("all")
            y0, y1 = self.span[0] * h, max(self.span[1] * h, self.span[0] * h + px(28))
            r = w // 2
            colour = B.ACCENT if self.hot or self.grab_at is not None else "#3a3e55"
            self.create_oval(0, y0, w - 1, y0 + 2 * r, fill=colour, outline=colour)
            self.create_oval(0, y1 - 2 * r, w - 1, y1, fill=colour, outline=colour)
            self.create_rectangle(0, y0 + r, w - 1, y1 - r, fill=colour, outline=colour)

        def press(self, e) -> None:
            h = max(1, self.winfo_height())
            if not self.span[0] * h <= e.y <= self.span[1] * h:
                self.command("moveto", max(0.0, e.y / h - (self.span[1] - self.span[0]) / 2))
            self.grab_at = e.y / h - self.span[0]

        def pull(self, e) -> None:
            if self.grab_at is not None:
                self.command("moveto", max(0.0, e.y / max(1, self.winfo_height()) - self.grab_at))

    class Film(tk.Canvas):
        """The progress picture: a filmstrip whose frames fill with light (set(part), shimmer while busy)."""

        def __init__(self, parent):
            super().__init__(parent, height=px(38), bg=BG, highlightthickness=0, bd=0)
            self.part, self.phase, self.job, self.done = 0.0, 0.0, None, False
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Configure>", lambda e: self.paint())

        def set(self, part: float, done: bool = False) -> None:
            self.part, self.done = max(0.0, min(1.0, part)), done
            self.paint()

        def start(self) -> None:
            self.stop()
            self.tick()

        def tick(self) -> None:
            self.phase = (self.phase + 0.06) % 1.0
            self.paint()
            self.job = self.after(60, self.tick)

        def stop(self) -> None:
            if self.job:
                self.after_cancel(self.job)
                self.job = None

        def paint(self) -> None:
            w = self.winfo_width()
            if w >= 40:
                self.pic = ImageTk.PhotoImage(L.filmstrip(w, int(self["height"]), self.part, self.phase, BG, S,
                                                          self.done))
                self.itemconfigure(self.item, image=self.pic)

    class Chips(tk.Canvas):
        """A tidy flowing row of small tags (text, tone). Wraps to the width it is given."""

        def __init__(self, parent, items=()):
            super().__init__(parent, height=px(26), bg=BG, highlightthickness=0, bd=0)
            self.items, self.pics, self.laid_w = list(items), [], 0
            self.bind("<Configure>", lambda e: self.lay())

        def set(self, items) -> None:
            self.items, self.laid_w = list(items), 0
            self.lay()

        def lay(self) -> None:
            w = self.winfo_width()
            if w < 60 or w == self.laid_w and self.pics:
                return
            self.laid_w = w
            self.delete("all")
            self.pics = []
            x = y = 0
            gap, row_h = px(6), px(24)
            for text, tone in self.items:
                pic = L.chip(text, S, tone, BG, mark="•")
                if x and x + pic.width > w:
                    x, y = 0, y + row_h + gap
                self.pics.append(ImageTk.PhotoImage(pic))
                self.create_image(x, y, anchor="nw", image=self.pics[-1])
                x += pic.width + gap
            want = (y + row_h) if self.items else 1
            if int(self["height"]) != want:
                self.configure(height=want)

    class Gauges(tk.Canvas):
        """What Clearline measured, as four small meters: noise, blocks, flicker, detail."""

        def __init__(self, parent):
            super().__init__(parent, height=px(42), bg=BG, highlightthickness=0, bd=0)
            self.values: list = []
            self.bind("<Configure>", lambda e: self.paint())

        def set(self, values) -> None:
            self.values = list(values)
            self.paint()

        def paint(self) -> None:
            w = self.winfo_width()
            self.delete("all")
            if w < 100 or not self.values:
                return
            n = len(self.values)
            gap = px(14)
            need = max(measure["small"].measure(name) + measure["bold"].measure(word)
                       for name, _v, word in self.values) + px(10)
            cols = n if (w - gap * (n - 1)) / n >= need else 2       # a narrow window: two rows of two
            cell = (w - gap * (cols - 1)) / cols
            row_h = px(42)
            want = row_h * -(-n // cols)
            if int(self["height"]) != want:
                self.configure(height=want)
            self.pics = []
            for i, (name, v, word) in enumerate(self.values):
                x, y = (i % cols) * (cell + gap), (i // cols) * row_h
                self.create_text(x, y + px(6), anchor="w", text=name, fill="#9aa0b4", font=F["small"])
                self.create_text(x + cell, y + px(6), anchor="e", text=word, fill=B.INK, font=F["bold"])
                pic = ImageTk.PhotoImage(art.filled(max(20, int(cell)), px(5), BG, max(0.03, min(1.0, v))))
                self.pics.append(pic)
                self.create_image(x, y + px(22), anchor="nw", image=pic)

    def hairline(parent) -> tk.Canvas:
        c = tk.Canvas(parent, height=max(2, px(3)), bg=BG, highlightthickness=0, bd=0)

        def paint(e):
            c.pic = ImageTk.PhotoImage(art.ramp(max(2, e.width), max(2, px(3)), art.HOT + (B.VIOLET, L.CYAN)))  # type: ignore[attr-defined]
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=c.pic)  # type: ignore[attr-defined]
        c.bind("<Configure>", paint)
        return c

    def card(parent, title: str = "", hint: str = "", pad=(20, 16)) -> ttk.Frame:
        outer = ttk.Frame(parent, style="Card.TFrame", padding=pad)
        if title:
            ttk.Label(outer, text=title, style="H2.TLabel").pack(anchor="w")
        if hint:
            wrapping(outer, hint).pack(fill="x", anchor="w", pady=(2, 0))
        body = tk.Frame(outer, bg=BG)
        body.pack(fill="both", expand=True, pady=(12 if title or hint else 0, 0))
        outer.body = body  # type: ignore[attr-defined]
        return outer

    def link(parent, text: str, command, fg: str = B.ACCENT, font: str = "bold") -> tk.Label:
        lab = label(parent, text, font, fg, cursor="hand2")
        lab.bind("<Enter>", lambda e: lab.configure(fg=B.ACCENT_2))
        lab.bind("<Leave>", lambda e: lab.configure(fg=fg))
        lab.bind("<Button-1>", lambda e: command())
        return lab

    def icon_label(parent, kind: str, size: int = 16, colour: str = B.MUTE) -> tk.Label:
        k = f"ic_{kind}_{size}_{colour}"
        if k not in keep:
            keep[k] = ImageTk.PhotoImage(L.icon(kind, px(size), colour))
        return tk.Label(parent, image=keep[k], bg=BG, bd=0)

    # ------------------------------------------------------------ the app's own pop-ups
    def glyph(parent, kind: str, command, bg: str, hot: str = "#2a2c32", w: int = 46, h: int = 34) -> tk.Canvas:
        c = tk.Canvas(parent, width=w, height=h, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        cx, cy = w // 2, h // 2

        def paint(colour: str, back: str):
            c.configure(bg=back)
            c.delete("all")
            if kind == "min":
                c.create_line(cx - 5, cy, cx + 6, cy, fill=colour)
            elif kind == "max":
                c.create_rectangle(cx - 5, cy - 5, cx + 5, cy + 5, outline=colour)
            else:
                c.create_line(cx - 5, cy - 5, cx + 6, cy + 6, fill=colour)
                c.create_line(cx - 5, cy + 5, cx + 6, cy - 6, fill=colour)
        paint("#9aa0a8", bg)
        c.bind("<Enter>", lambda e: paint("#ffffff", hot))
        c.bind("<Leave>", lambda e: paint("#9aa0a8", bg))
        c.bind("<ButtonRelease-1>", lambda e: command())
        return c

    def dialog(title: str, width: int = 460):
        """A small window in the app's own style, centred on the main window. Returns it and its body."""
        w = tk.Toplevel(root, bg=B.CARD_EDGE)
        w.withdraw()
        w.title(title)
        w.resizable(False, False)
        if own_frame:
            chrome.frameless_dialog(w)
        else:
            w.transient(root)
        shell = tk.Frame(w, bg=BG)
        shell.pack(fill="both", expand=True, padx=1, pady=1)
        hairline(shell).pack(fill="x")
        head = tk.Frame(shell, bg=BG)
        head.pack(fill="x")
        name = label(head, title, "h2")
        name.pack(side="left", padx=(24, 0), pady=(16, 0))
        if own_frame:
            glyph(head, "close", w.destroy, BG).pack(side="right", padx=(0, 4), pady=(4, 0))
            for part in (head, name):
                chrome.bind_drag(part, w)
        body = tk.Frame(shell, bg=BG)
        body.pack(fill="both", expand=True, padx=24, pady=(10, 22))
        tk.Frame(body, bg=BG, width=px(width) - 48, height=0).pack(anchor="w")  # holds the pop-up's width
        w.bind("<Escape>", lambda e: w.destroy())

        def place():
            w.update_idletasks()
            x = root.winfo_rootx() + (root.winfo_width() - w.winfo_reqwidth()) // 2
            y = root.winfo_rooty() + (root.winfo_height() - w.winfo_reqheight()) // 3
            w.geometry(f"+{max(0, x)}+{max(0, y)}")
            try:
                w.attributes("-alpha", 0.0)
            except Exception:
                pass
            if own_frame and chrome.WINDOWS:  # the window behind dims while the pop-up is up
                try:
                    shade = tk.Toplevel(root, bg="#000000")
                    shade.overrideredirect(True)
                    shade.attributes("-alpha", 0.0)
                    shade.geometry(f"{root.winfo_width()}x{root.winfo_height()}+{root.winfo_rootx()}+{root.winfo_rooty()}")
                    chrome.round_corners(shade, not frame.maximised)
                    shade.bind("<Button-1>", lambda e: chrome.activate(w))
                    w.bind("<Destroy>", lambda e: shade.destroy() if e.widget is w else None, add="+")
                    fade(shade, 0.0, 0.5, 140)
                except Exception:
                    pass
            w.deiconify()
            w.lift()
            w.update_idletasks()
            x = root.winfo_rootx() + (root.winfo_width() - max(w.winfo_width(), w.winfo_reqwidth())) // 2
            y = root.winfo_rooty() + (root.winfo_height() - max(w.winfo_height(), w.winfo_reqheight())) // 3
            chrome.move_to(w, max(0, x), max(0, y))
            fade(w, 0.0, 1.0, 140)
            if own_frame:
                chrome.round_corners(w)
            else:
                _windows_polish(w)
            chrome.activate(w)
        w.place_now = place  # type: ignore[attr-defined]
        return w, body

    def ask(message: str, yes: str = "Yes", no: str = "No", title: str = APP_NAME) -> bool:
        answer = {"yes": False}
        w, body = dialog(title)
        label(body, message, "body", "#c9ccd8", wraplength=px(400)).pack(anchor="w")
        row = tk.Frame(body, bg=BG)
        row.pack(anchor="e", pady=(20, 0))

        def done(value: bool):
            answer["yes"] = value
            w.destroy()
        ok = ArtButton(row, text=yes, command=lambda: done(True), height=34, fit=True)
        ok.pack(side="right")
        if no:
            ArtButton(row, text=no, command=lambda: done(False), height=34, fit=True, glass=True).pack(
                side="right", padx=(0, 6))
        w.bind("<Return>", lambda e: done(True))
        w.place_now()
        ok.focus_set()
        try:
            w.grab_set()
        except tk.TclError:
            pass
        root.wait_window(w)
        return answer["yes"]

    def tell(message: str, title: str = APP_NAME) -> None:
        ask(message, yes="OK", no="", title=title)

    # ------------------------------------------------------------ layout: rail | title band, content | run panel
    RW, HH, PW = px(236), px(108), px(340)
    root.columnconfigure(1, weight=1)
    root.rowconfigure(1, weight=1)
    rail = tk.Canvas(root, width=RW, bg=B.SIDEBAR, highlightthickness=0, bd=0)
    rail.grid(row=0, column=0, rowspan=2, sticky="nsw")
    hero = tk.Canvas(root, height=HH, bg=BG, highlightthickness=0, bd=0)
    hero.grid(row=0, column=1, columnspan=2, sticky="ew")
    content = tk.Frame(root, bg=BG, padx=px(28), pady=0)
    content.grid(row=1, column=1, sticky="nsew")
    content.columnconfigure(0, weight=1)
    content.rowconfigure(0, weight=1)
    run = tk.Frame(root, bg=BG, width=PW)
    run.grid(row=1, column=2, sticky="nse", padx=(px(4), px(24)), pady=(0, px(22)))
    run.grid_propagate(False)
    quit_app = {"do": root.destroy}
    hero.create_image(0, 0, anchor="nw", tags="bg")
    title_id = hero.create_text(px(28), px(30), anchor="nw", fill=B.INK, font=F["h1"])
    sub_id = hero.create_text(px(30), px(74), anchor="nw", fill="#c9cbdb", font=F["body"])
    clear = px(150) if own_frame else 0

    def paint_hero(_=None):
        w = hero.winfo_width()
        if w < 50:
            return
        hero.coords("wb", w, 0)
        if keep.get("hero_w") != w:
            keep["hero_w"] = w
            keep["hero"] = ImageTk.PhotoImage(L.hero(w, HH, S, clear))
            hero.itemconfigure("bg", image=keep["hero"])
    hero.bind("<Configure>", paint_hero)
    if own_frame:
        wb = tk.Frame(hero, bg=BG)
        glyph(wb, "min", lambda: chrome.minimise(root), BG).pack(side="left")
        glyph(wb, "max", frame.toggle, BG).pack(side="left")
        glyph(wb, "close", lambda: quit_app["do"](), BG, hot="#e5484d").pack(side="left")
        hero.create_window(0, 0, anchor="ne", window=wb, tags="wb")
        chrome.bind_drag(hero, root, enabled=lambda: not frame.maximised)
        hero.bind("<Double-Button-1>", lambda e: frame.toggle())
        win_cursors = chrome.WINDOWS
        for code, cursor, other, where in (
                (chrome.RIGHT, "size_we", "sb_h_double_arrow", dict(relx=1, rely=0, anchor="ne", relheight=1, width=4, y=40)),
                (chrome.BOTTOM, "size_ns", "sb_v_double_arrow", dict(relx=0, rely=1, anchor="sw", relwidth=1, height=4, x=RW)),
                (chrome.BOTTOMRIGHT, "size_nw_se", "bottom_right_corner", dict(relx=1, rely=1, anchor="se", width=14, height=14))):
            edge = tk.Frame(root, bg=BG, cursor=cursor if win_cursors else other)
            edge.place(**where)
            chrome.bind_drag(edge, root, code, enabled=lambda: not frame.maximised)

    # the pages scroll when the window is too short for them
    view = tk.Canvas(content, bg=BG, highlightthickness=0, bd=0)
    view.grid(row=0, column=0, sticky="nsew", pady=(px(4), px(22)))
    vbar = Slim(content, view.yview)
    view.configure(yscrollcommand=vbar.set)
    stack = tk.Frame(view, bg=BG)
    win_id = view.create_window(0, 0, window=stack, anchor="nw")
    stack.columnconfigure(0, weight=1)

    def fit(_=None):
        view.itemconfigure(win_id, width=view.winfo_width())
        view.configure(scrollregion=(0, 0, view.winfo_width(), stack.winfo_reqheight()))
        if stack.winfo_reqheight() > view.winfo_height() + 2:
            vbar.grid(row=0, column=1, sticky="ns", padx=(6, 0), pady=(px(4), px(22)))
        else:
            vbar.grid_remove()
            view.yview_moveto(0)
    view.bind("<Configure>", fit)
    stack.bind("<Configure>", fit)

    def wheel(e):
        if vbar.winfo_ismapped():
            step = (-e.delta if MAC else int(-e.delta / 120)) if e.delta else (1 if e.num == 5 else -1)
            view.yview_scroll(step, "units")
    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        view.bind_all(seq, lambda e: wheel(e) if str(e.widget).startswith(str(content)) else None)
    pages: dict[str, tk.Frame] = {}
    for name in ("upscale", "results", "settings"):
        f = tk.Frame(stack, bg=BG)
        f.grid(row=0, column=0, sticky="nsew")
        f.columnconfigure(0, weight=1)
        pages[name] = f
    TITLES = {"upscale": ("Upscale", "Drop a clip or a picture. Clearline reads it, cleans it up and makes it 4K."),
              "results": ("Results", "Everything Clearline has finished, with its before and after."),
              "settings": ("Settings", "Engine, delivery, results folder and what Clearline has learned.")}

    # ------------------------------------------------------------ state
    if not settings.get("outdir"):
        settings["outdir"] = str(default_results_folder())
    st: dict = {"files": [], "path": None, "media": None, "read": None, "suggested": None, "plan": None,
                "think_gen": 0, "prev_gen": 0, "proc": None, "q": None, "t0": 0.0, "lines": [], "last": None,
                "batch": 0, "done_in_batch": 0, "auto": False, "adjust": False, "thinking": False,
                "teach_plan": None, "taught": None, "step": -1}

    def base_plan(kind: str = "video") -> dict:
        p = dict(DEFAULT_PLAN)
        p["size"] = settings.get("size", "4k")
        p["deliver"] = settings.get("deliver_image", "png") if kind == "image" else settings.get("deliver", "prores")
        p["engine"] = settings.get("engine", "local")
        p["cloud_model"] = settings.get("cloud_model_" + kind, "")
        return p

    def memory():
        from . import brain
        return brain.Memory()

    # ============================================================ Upscale page
    up = pages["upscale"]
    # ---- the empty state: a big drop area and how it works
    empty = tk.Frame(up, bg=BG)
    empty.grid(row=0, column=0, sticky="nsew")
    empty.columnconfigure(0, weight=1)
    zone = tk.Canvas(empty, height=px(280), bg=BG, highlightthickness=0, bd=0, cursor="hand2")
    zone.grid(row=0, column=0, sticky="ew")
    zst = {"hot": False, "phase": 0.0}
    keep["zone_badge"] = ImageTk.PhotoImage(L.badge("upscale", px(84), (B.VIOLET, B.PINK, B.ACCENT_2), pad=px(10)))
    zone.create_image(0, 0, anchor="nw", tags="box")
    zone.create_image(0, 0, anchor="center", tags="badge", image=keep["zone_badge"])
    zone.create_text(0, 0, anchor="center", fill=B.INK, font=F["huge"], tags="t1", text="Drop a video or picture")
    zone.create_text(0, 0, anchor="center", fill="#a9aec2", font=F["body"], tags="t2",
                     text="")
    zone.create_text(0, 0, anchor="center", fill="#6f7590", font=F["small"], tags="t3",
                     text=f"{'⌘' if MAC else 'Ctrl'}+O to open  ·  {'⌘' if MAC else 'Ctrl'}+Enter to start")

    def paint_zone(_=None):
        w, h = zone.winfo_width(), int(zone["height"])
        if w < 200:
            return
        colour = B.ACCENT if zst["hot"] else "#3d4160"
        keep["zone"] = ImageTk.PhotoImage(art.dashed_box(w, h, BG, colour, S, zst["phase"], lit=zst["hot"]))
        zone.itemconfigure("box", image=keep["zone"])
        cy = h // 2 - px(34)
        zone.coords("badge", w // 2, cy)
        zone.coords("t1", w // 2, cy + px(72))
        zone.coords("t2", w // 2, cy + px(104))
        zone.coords("t3", w // 2, cy + px(128))
        zone.itemconfigure("t2", text=cut("or click to choose one  ·  drop several to queue them", w - px(40), "body"))
        zone.itemconfigure("t3", text=cut("MOV, MP4, MXF, ProRes, AVI, PNG, TIFF, JPEG   ·   "
                                          f"{'⌘' if MAC else 'Ctrl'}+O to open", w - px(40)))

    def march():
        if zst["hot"] and zone.winfo_exists():
            zst["phase"] += 0.14
            paint_zone()
            zone.after(70, march)

    def heat(on: bool):
        if on != zst["hot"]:
            zst["hot"] = on
            paint_zone()
            if on:
                zone.after(70, march)
    zone.bind("<Configure>", paint_zone)
    zone.bind("<Enter>", lambda e: heat(True))
    zone.bind("<Leave>", lambda e: heat(False))
    zone.bind("<Button-1>", lambda e: choose_files())

    how = card(empty, pad=(22, 18))
    how.grid(row=1, column=0, sticky="ew", pady=(px(14), 0))
    how.body.columnconfigure(1, weight=1)
    for i, (kind, head_, text) in enumerate((
            ("plus", "Drop it in", "A clip from an AI video model, an old tape transfer, phone footage or a still."),
            ("spark", "Clearline reads it", "It measures noise, compression blocks, flicker and detail, and tells "
                                            "you in plain English what it will do."),
            ("upscale", "One click to 4K", "Cleaned up, upscaled with AI on this computer, delivered as ProRes "
                                           "ready for the edit."))):
        keep[f"how_{i}"] = ImageTk.PhotoImage(L.badge(kind, px(38), (B.VIOLET, B.PINK, B.ACCENT_2) if i == 1 else None,
                                                      pad=px(4)))
        tk.Label(how.body, image=keep[f"how_{i}"], bg=BG, bd=0).grid(row=i, column=0, rowspan=2, sticky="nw",
                                                                     padx=(0, px(14)), pady=(0 if i == 0 else px(12), 0))
        label(how.body, f"{i + 1}.  {head_}", "bold").grid(row=i, column=1, sticky="nw",
                                                         pady=(px(1) if i == 0 else px(13), 0))
        wrapping(how.body, text).grid(row=i, column=1, sticky="new", pady=(px(21) if i == 0 else px(33), 0))
    learned_strip = wrapping(empty, "", "small", "#7d839c")
    learned_strip.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))

    # ---- a file is in: the clip and Clearline's read
    loaded = tk.Frame(up, bg=BG)
    loaded.grid(row=0, column=0, sticky="nsew")
    loaded.columnconfigure(0, weight=1)
    clip = card(loaded, pad=(20, 16))
    clip.grid(row=0, column=0, sticky="ew")
    head = tk.Frame(clip.body, bg=BG)
    head.pack(fill="x")
    head.columnconfigure(1, weight=1)
    keep["clip_badge"] = ImageTk.PhotoImage(L.badge("film", px(50), pad=px(5)))
    keep["pic_badge"] = ImageTk.PhotoImage(L.badge("picture", px(50), pad=px(5)))
    clip_badge = tk.Label(head, image=keep["clip_badge"], bg=BG, bd=0)
    clip_badge.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, px(12)))
    clip_name = label(head, "", "big")
    clip_name.grid(row=0, column=1, sticky="ew")
    clip_spec = label(head, "", "small", B.MUTE)
    clip_spec.grid(row=1, column=1, sticky="ew")
    head_btns = tk.Frame(head, bg=BG)
    head_btns.grid(row=0, column=2, rowspan=2, sticky="e")
    ArtButton(head_btns, text="Change", command=lambda: choose_files(), height=28, fit=True,
              glass=True, size=10).pack(side="right")
    tk.Frame(clip.body, bg="#23263a", height=1).pack(fill="x", pady=(px(14), px(12)))
    read_top = tk.Frame(clip.body, bg=BG)
    read_top.pack(fill="x")
    keep["spark"] = ImageTk.PhotoImage(L.icon("spark", px(14), L.CYAN))
    tk.Label(read_top, image=keep["spark"], bg=BG, bd=0).pack(side="left")
    caps(read_top, "Clearline's read", L.CYAN).pack(side="left", padx=(px(7), 0))
    read_note = label(read_top, "", "small", "#7d839c")
    read_note.pack(side="right")
    # thinking: the wave and what it is looking at
    thinking = tk.Frame(clip.body, bg=BG)
    wave = tk.Canvas(thinking, height=px(30), width=px(220), bg=BG, highlightthickness=0, bd=0)
    wave.pack(anchor="w", pady=(px(10), px(4)))
    wave.create_image(0, 0, anchor="nw", tags="w")
    think_line = label(thinking, "", "lead", B.INK)
    think_line.pack(anchor="w")
    think_sub = label(thinking, "A few seconds, all on this computer.", "small", B.MUTE)
    think_sub.pack(anchor="w", pady=(px(2), 0))
    # the read itself
    reading = tk.Frame(clip.body, bg=BG)
    summary = wrapping(reading, "", "big", B.INK)
    summary.pack(fill="x", pady=(px(8), px(12)))
    gauges = Gauges(reading)
    gauges.pack(fill="x", pady=(0, px(10)))
    reasons = tk.Frame(reading, bg=BG)
    reasons.pack(fill="x")
    notes = Chips(reading)
    notes.pack(fill="x", pady=(px(10), 0))
    adjust_row = tk.Frame(reading, bg=BG)
    adjust_row.pack(fill="x", pady=(px(12), 0))
    adjust_link = link(adjust_row, "Adjust  ▾", lambda: toggle_adjust())
    adjust_link.pack(side="left")
    changed_note = label(adjust_row, "", "small", B.ACCENT_2)
    changed_note.pack(side="left", padx=(px(12), 0))
    reset_link = link(adjust_row, "Back to Clearline's choice", lambda: reset_plan(), fg="#8d93ab", font="small")

    # ---- Adjust: the few settings that matter
    adj = card(loaded, "Adjust", "Clearline chose these for this clip. Change any of them; the preview follows.")
    adj.body.columnconfigure(0, weight=1, uniform="adj")
    adj.body.columnconfigure(1, weight=1, uniform="adj")
    ctl: dict = {}

    def opt_row(r: int, c: int, title: str, widget_maker, hint: str = "") -> None:
        box = tk.Frame(adj.body, bg=BG)
        box.grid(row=r, column=c, sticky="new", padx=(0 if c == 0 else px(10), px(10) if c == 0 else 0),
                 pady=(0, px(14)))
        top = tk.Frame(box, bg=BG)
        top.pack(fill="x")
        caps(top, title).pack(side="left")
        if hint:
            ctl[title + "_hint"] = label(top, hint, "small", "#7d839c")
            ctl[title + "_hint"].pack(side="right")
        w = widget_maker(box)
        w.pack(fill="x", pady=(px(6), 0))

    def changed(field: str, value) -> None:
        if st["plan"] is None:
            return
        st["plan"][field] = value
        plan_changed()

    opt_row(0, 0, "Size", lambda p: ctl.setdefault("size", Seg(p, SIZES, "4k", lambda v: changed("size", v))))
    opt_row(0, 1, "AI passes", lambda p: ctl.setdefault("quality", Seg(
        p, [("fast", "One"), ("best", "Two")], "fast", lambda v: changed("quality", v))),
        "two = crisper, 5× slower")
    opt_row(1, 0, "Model", lambda p: ctl.setdefault("model", Seg(
        p, [("natural", "Natural"), ("smooth", "Smooth")], "natural", lambda v: changed("model", v))),
        "smooth = rough footage")

    def strength_maker(p):
        s = Slider(p, 1.0, 0.3, 1.0, on_change=lambda v: ctl["AI strength_hint"].configure(text=f"{round(v * 100)}%"),
                   on_done=lambda v: changed("ai_strength", v))
        ctl["strength"] = s
        return s
    opt_row(1, 1, "AI strength", strength_maker, "100%")
    opt_row(2, 0, "Noise clean-up", lambda p: ctl.setdefault("denoise", Seg(
        p, [(0, "Off"), (1, "Light"), (2, "Strong")], 0, lambda v: changed("denoise", v))))
    opt_row(2, 1, "Film grain", lambda p: ctl.setdefault("grain", Seg(
        p, [(0, "Off"), (1, "Fine"), (2, "Filmic")], 0, lambda v: changed("grain", v))))

    def switches(p):
        f = tk.Frame(p, bg=BG)
        for key, text in (("deblock", "Fix compression blocks"), ("deband", "Smooth colour banding"),
                          ("steady", "Calm shimmer"), ("deflicker", "Steady flicker"),
                          ("deinterlace", "Remove interlacing")):
            r = tk.Frame(f, bg=BG)
            r.pack(fill="x", pady=(0, px(6)))
            ctl[key] = Switch(r, False, lambda v, k=key: changed(k, v))
            ctl[key].pack(side="left")
            ctl[key + "_label"] = label(r, text, "body", "#d6d9e6")
            ctl[key + "_label"].pack(side="left", padx=(px(10), 0))
        return f
    opt_row(3, 0, "Repairs", switches)
    opt_row(3, 1, "Deliver as", lambda p: ctl.setdefault("deliver", Seg(
        p, VIDEO_DELIVER, "prores", lambda v: changed("deliver", v))))

    def engine_maker(p):
        f = tk.Frame(p, bg=BG)
        ctl["engine"] = Seg(f, [("local", "This computer"), ("cloud", "fal.ai cloud")], "local",
                            lambda v: set_engine(v))
        ctl["engine"].pack(fill="x")
        ctl["engine_note"] = wrapping(f, "", "small", B.MUTE)
        ctl["engine_note"].pack(fill="x", pady=(px(6), 0))
        return f
    opt_row(4, 0, "Engine", engine_maker)

    def cloud_model_maker(p):
        f = tk.Frame(p, bg=BG)
        ctl["cloud_model"] = Seg(f, [("", "Recommended")], "", lambda v: changed("cloud_model", v))
        ctl["cloud_model"].pack(fill="x")
        ctl["cloud_note"] = wrapping(f, "", "small", B.MUTE)
        ctl["cloud_note"].pack(fill="x", pady=(px(6), 0))
        return f
    opt_row(4, 1, "Cloud model", cloud_model_maker)
    ctl["cloud_row"] = ctl["cloud_model"].master.master

    # ---- before / after
    cmp_card = card(loaded, pad=(20, 16))
    cmp_card.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))
    cmp_head = tk.Frame(cmp_card.body, bg=BG)
    cmp_head.pack(fill="x", pady=(0, px(10)))
    keep["cmp_ic"] = ImageTk.PhotoImage(L.icon("compare", px(14), "#c9cde0"))
    tk.Label(cmp_head, image=keep["cmp_ic"], bg=BG, bd=0).pack(side="left")
    cmp_title = caps(cmp_head, "Before / after", "#c9cde0")
    cmp_title.pack(side="left", padx=(px(7), 0))
    zoom = Seg(cmp_head, [("fit", "Fit"), ("100", "100%")], "fit", lambda v: compare.zoom(v), height=26, width=120)
    zoom.pack(side="right")
    cmp_note = label(cmp_head, "", "small", "#7d839c")
    cmp_note.pack(side="right", padx=(0, px(12)))

    class Compare(tk.Canvas):
        """One frame before and after, with a divider to drag. Shows a scanning sweep while Clearline reads."""

        def __init__(self, parent, bg_=BG):
            super().__init__(parent, height=px(300), bg=bg_, highlightthickness=0, bd=0, cursor="sb_h_double_arrow")
            self.bgc = bg_
            self.before = self.after_ = self.thumb = None
            self.mode, self.split, self.centre = "fit", 0.5, (0.5, 0.45)
            self.scanning, self.scan_x, self.scan_job, self.busy, self.anim = False, 0.0, None, False, None
            self.prep_key, self.parts, self.drag_mode, self.last_xy = None, {}, None, (0, 0)
            self.aspect = 16 / 9
            for t in ("after", "before", "grid", "sweep", "div", "tb", "ta", "hud", "busy"):
                self.create_image(-5000, -5000, anchor="nw", tags=t)
            self.create_text(0, 0, anchor="sw", tags="hudtext", fill="#d8f6ff", font=F["mono"])
            self.bind("<Configure>", lambda e: self.layout())
            self.bind("<ButtonPress-1>", self.press)
            self.bind("<B1-Motion>", self.motion)
            self.bind("<ButtonRelease-1>", lambda e: setattr(self, "drag_mode", None))

        # -- what to show
        def show_scan(self, thumb) -> None:
            self.before = self.after_ = None
            self.thumb = thumb
            if thumb is not None:
                self.aspect = thumb.width / max(1, thumb.height)
            self.scanning = True
            self.prep_key = None
            self.layout()
            if self.scan_job is None:
                self.scan()

        def show_pair(self, before, after, intro: bool = True) -> None:
            self.stop_scan()
            self.before, self.after_ = before, after
            self.aspect = before.width / max(1, before.height)
            self.prep_key = None
            self.layout()
            if intro:
                self.split = 0.92
                self.slide_to(0.5)

        def clear(self) -> None:
            self.stop_scan()
            self.before = self.after_ = self.thumb = None
            self.prep_key = None
            for t in ("after", "before", "grid", "sweep", "div", "tb", "ta", "hud", "busy"):
                self.coords(t, -5000, -5000)
            self.itemconfigure("hudtext", text="")

        def set_busy(self, on: bool) -> None:
            self.busy = on
            self.place_busy()

        # -- layout and drawing
        def box(self) -> tuple[int, int]:
            w = self.winfo_width()
            h = int(max(px(220), min(px(560), w / max(0.5, self.aspect))))
            return w, h

        def layout(self) -> None:
            w, h = self.box()
            if w < 100:
                return
            if abs(int(self["height"]) - h) > 1:
                self.configure(height=h)
            self.render()

        def fitted(self, pic, w, h):
            """The picture scaled to fill the box exactly (the box already has the picture's shape)."""
            return L.fit_cover(pic, w, h)

        def render(self) -> None:
            w, h = self.box()
            if w < 100:
                return
            if self.scanning and self.thumb is not None:
                key = ("scan", w, h, id(self.thumb))
                if key != self.prep_key:
                    self.prep_key = key
                    from PIL import ImageEnhance
                    base = self.fitted(self.thumb, w, h)
                    dim = ImageEnhance.Brightness(ImageEnhance.Color(base).enhance(0.35)).enhance(0.55)
                    self.parts = {"after": ImageTk.PhotoImage(L.rounded(dim, px(10), self.bgc)),
                                  "grid": ImageTk.PhotoImage(L.scan_grid(w, h, S)),
                                  "sweep": ImageTk.PhotoImage(L.sweep(px(150), h, S))}
                    self.itemconfigure("after", image=self.parts["after"])
                    self.coords("after", 0, 0)
                    self.itemconfigure("grid", image=self.parts["grid"])
                    self.coords("grid", 0, 0)
                    self.itemconfigure("sweep", image=self.parts["sweep"])
                    self.coords("before", -5000, 0)
                    self.coords("div", -5000, 0)
                    self.coords("tb", -5000, 0)
                    self.coords("ta", -5000, 0)
                return
            if self.before is None:
                return
            key = ("pair", w, h, self.mode, self.centre if self.mode == "100" else None, id(self.before), id(self.after_))
            if key != self.prep_key:
                self.prep_key = key
                if self.mode == "fit":
                    b, a = self.fitted(self.before, w, h), self.fitted(self.after_, w, h)
                else:  # real pixels: a window-sized piece of the full-size pictures
                    bw, bh = self.after_.size
                    cw, ch = min(w, bw), min(h, bh)
                    x0 = int(max(0, min(bw - cw, self.centre[0] * bw - cw / 2)))
                    y0 = int(max(0, min(bh - ch, self.centre[1] * bh - ch / 2)))
                    a = self.after_.crop((x0, y0, x0 + cw, y0 + ch))
                    b = self.before.resize(self.after_.size, Image.LANCZOS) if self.before.size != self.after_.size else self.before
                    b = b.crop((x0, y0, x0 + cw, y0 + ch))
                    if (cw, ch) != (w, h):
                        a, b = self.fitted(a, w, h), self.fitted(b, w, h)
                self.full = {"b": L.rounded(b, px(10), self.bgc), "a": L.rounded(a, px(10), self.bgc)}
                self.parts = {"after": ImageTk.PhotoImage(self.full["a"]),
                              "div": ImageTk.PhotoImage(L.divider(h, S)),
                              "tb": ImageTk.PhotoImage(L.tag("BEFORE", S)),
                              "ta": ImageTk.PhotoImage(L.tag("AFTER", S, hot=True))}
                for t in ("after", "div", "tb", "ta"):
                    self.itemconfigure(t, image=self.parts[t])
                self.coords("after", 0, 0)
                for t in ("grid", "sweep"):
                    self.coords(t, -5000, 0)
                self.itemconfigure("hudtext", text="")
            self.draw_split()
            self.place_busy()

        def draw_split(self) -> None:
            if self.before is None or not hasattr(self, "full"):
                return
            w, h = self.full["b"].size
            x = max(1, min(w - 1, int(self.split * w)))
            self.parts["before"] = ImageTk.PhotoImage(self.full["b"].crop((0, 0, x, h)))
            self.itemconfigure("before", image=self.parts["before"])
            self.coords("before", 0, 0)
            dw = self.parts["div"].width()
            self.coords("div", x - dw // 2, 0)
            m = px(12)
            self.coords("tb", m, m)
            self.coords("ta", w - m - self.parts["ta"].width(), m)
            self.tag_raise("div")

        def place_busy(self) -> None:
            if self.busy and self.before is not None:
                if "busy" not in self.parts or self.parts.get("busy_on") is None:
                    self.parts["busy"] = ImageTk.PhotoImage(L.tag("UPDATING", S, hot=True))
                    self.parts["busy_on"] = True
                    self.itemconfigure("busy", image=self.parts["busy"])
                w, h = self.box()
                self.coords("busy", (w - self.parts["busy"].width()) // 2, h - px(12) - self.parts["busy"].height())
                self.tag_raise("busy")
            else:
                self.coords("busy", -5000, -5000)

        # -- the reading sweep
        def scan(self) -> None:
            if not self.scanning:
                self.scan_job = None
                return
            w, h = self.box()
            self.scan_x = (self.scan_x + max(4, w / 90)) % (w + px(150))
            self.coords("sweep", self.scan_x - px(150), 0)
            n = int(self.scan_x / max(1, w + px(150)) * 12) + 1
            self.itemconfigure("hudtext", text=f"READING  ·  FRAME {min(12, n):02d} / 12")
            self.coords("hudtext", px(40), h - px(18))
            self.tag_raise("hudtext")
            self.scan_job = self.after(30, self.scan)

        def stop_scan(self) -> None:
            self.scanning = False
            if self.scan_job:
                self.after_cancel(self.scan_job)
                self.scan_job = None
            self.coords("sweep", -5000, 0)
            self.coords("grid", -5000, 0)
            self.itemconfigure("hudtext", text="")

        # -- the divider and zoom
        def slide_to(self, target: float, i: int = 1, n: int = 24) -> None:
            if self.anim:
                self.after_cancel(self.anim)
            start = self.split

            def step(i=i):
                u = i / n
                self.split = start + (target - start) * (1 - (1 - u) ** 3)
                self.draw_split()
                self.anim = self.after(16, step, i + 1) if i < n else None
            step()

        def zoom(self, mode: str) -> None:
            self.mode = mode
            self.configure(cursor="sb_h_double_arrow" if mode == "fit" else "fleur")
            self.prep_key = None
            self.render()

        def press(self, e) -> None:
            if self.before is None:
                return
            if self.anim:
                self.after_cancel(self.anim)
                self.anim = None
            w = max(1, self.winfo_width())
            near = abs(e.x - self.split * w) < px(26)
            self.drag_mode = "split" if self.mode == "fit" or near else "pan"
            self.last_xy = (e.x, e.y)
            if self.drag_mode == "split":
                self.split = max(0.0, min(1.0, e.x / w))
                self.draw_split()

        def motion(self, e) -> None:
            if self.before is None or not self.drag_mode:
                return
            w = max(1, self.winfo_width())
            if self.drag_mode == "split":
                self.split = max(0.0, min(1.0, e.x / w))
                self.draw_split()
                return
            bw, bh = self.after_.size
            dx, dy = e.x - self.last_xy[0], e.y - self.last_xy[1]
            self.last_xy = (e.x, e.y)
            self.centre = (max(0.0, min(1.0, self.centre[0] - dx / bw)), max(0.0, min(1.0, self.centre[1] - dy / bh)))
            self.render()

    compare = Compare(cmp_card.body)
    compare.pack(fill="x")
    cmp_foot = label(cmp_card.body, "", "small", "#7d839c")
    cmp_foot.pack(fill="x", pady=(px(10), 0))

    # ============================================================ run panel (right)
    run.columnconfigure(0, weight=1)
    run.rowconfigure(3, weight=1)
    rc = card(run, pad=(20, 18))
    rc.grid(row=0, column=0, sticky="ew")
    caps(rc.body, "Delivers").pack(anchor="w")
    tgt_head = label(rc.body, "4K UHD", "huge")
    tgt_head.pack(anchor="w", pady=(px(2), 0))
    tgt_line = label(rc.body, "3840 × 2160 · ProRes 422 HQ", "body", "#c9cde0")
    tgt_line.pack(anchor="w")
    est_row = tk.Frame(rc.body, bg=BG)
    est_row.pack(fill="x", pady=(px(12), px(2)))
    est_icon = icon_label(est_row, "chip", 16, L.CYAN)
    est_icon.pack(side="left")
    est_text = label(est_row, "Clearline reads the clip first", "body", B.INK)
    est_text.pack(side="left", padx=(px(8), 0))
    est_sub = wrapping(rc.body, "", "small", B.MUTE)
    est_sub.pack(fill="x")
    start = ArtButton(rc.body, text="Make it 4K", height=50)
    start.pack(fill="x", pady=(px(14), 0))
    # the running job: filmstrip, numbers, steps, cancel
    prog = tk.Frame(rc.body, bg=BG)
    prog_top = tk.Frame(prog, bg=BG)
    prog_top.pack(fill="x", pady=(px(16), px(6)))
    prog_title = label(prog_top, "Working", "bold")
    prog_title.pack(side="left")
    clock = label(prog_top, "00:00", "mono", B.MUTE)
    clock.pack(side="right")
    film = Film(prog)
    film.pack(fill="x")
    prog_detail = label(prog, "", "small", "#c9cde0")
    prog_detail.pack(fill="x", pady=(px(6), px(8)))
    steps_box = tk.Frame(prog, bg=BG)
    steps_box.pack(fill="x")
    cancel = ArtButton(prog, text="Cancel", height=32, glass=True, size=11)
    cancel.pack(fill="x", pady=(px(10), 0))

    # results of the last job
    res = card(run, pad=(20, 16))
    res_head = tk.Frame(res.body, bg=BG)
    res_head.pack(fill="x")
    keep["ok"] = ImageTk.PhotoImage(art.badge("check", px(38), L.GOOD2, pad=px(5)))
    res_badge = tk.Label(res_head, image=keep["ok"], bg=BG, bd=0)
    res_badge.pack(side="left")
    res_titles = tk.Frame(res_head, bg=BG)
    res_titles.pack(side="left", fill="x", expand=True, padx=(px(10), 0))
    res_title = label(res_titles, "Done", "big")
    res_title.pack(anchor="w")
    res_name = label(res_titles, "", "small", "#c9cde0")
    res_name.pack(anchor="w")
    res_meta = tk.Frame(res.body, bg=BG)
    res_meta.pack(fill="x", pady=(px(10), px(10)))
    res_btns = tk.Frame(res.body, bg=BG)
    res_btns.pack(fill="x")
    for i in range(3):
        res_btns.columnconfigure(i, weight=1, uniform="rb")
    rb_open = ArtButton(res_btns, text="Open", height=30, glass=True, size=11, min_w=60)
    rb_open.grid(row=0, column=0, sticky="ew")
    rb_folder = ArtButton(res_btns, text="Folder", height=30, glass=True, size=11, min_w=60)
    rb_folder.grid(row=0, column=1, sticky="ew")
    rb_compare = ArtButton(res_btns, text="Compare", height=30, glass=True, size=11, min_w=60)
    rb_compare.grid(row=0, column=2, sticky="ew")
    teach = tk.Frame(res.body, bg=BG)
    teach.pack(fill="x", pady=(px(14), 0))
    tk.Frame(teach, bg="#23263a", height=1).pack(fill="x", pady=(0, px(10)))
    teach_q = label(teach, "How does it look?  Your answer teaches Clearline.", "small", B.MUTE)
    teach_q.pack(anchor="w")
    teach_row = tk.Frame(teach, bg=BG)
    teach_row.pack(fill="x", pady=(px(6), 0))
    teach_row.columnconfigure(0, weight=1, uniform="t")
    teach_row.columnconfigure(1, weight=1, uniform="t")
    tb_good = ArtButton(teach_row, text="Looks great", height=34, size=12, min_w=60)
    tb_good.grid(row=0, column=0, sticky="ew")
    tb_bad = ArtButton(teach_row, text="Not quite", height=34, size=12, glass=True, min_w=60)
    tb_bad.grid(row=0, column=1, sticky="ew")
    teach_done = wrapping(teach, "", "small", B.GOOD)

    act = tk.Frame(run, bg=BG)
    act.grid(row=2, column=0, sticky="ew", pady=(px(16), px(6)))
    ttk.Label(act, text="Activity", style="H2.TLabel").pack(side="left")
    logwrap = tk.Frame(run, bg=B.LOG_BG, highlightthickness=1, highlightbackground=B.CARD_EDGE)
    logwrap.grid(row=3, column=0, sticky="nsew")
    logbox = tk.Text(logwrap, wrap="word", state="disabled", bg=B.LOG_BG, fg="#d6d9de", font=F["mono"],
                     relief="flat", padx=12, pady=10, width=36, height=4, highlightthickness=0, spacing1=2,
                     spacing3=2)
    logbox.pack(fill="both", expand=True)
    logbox.tag_configure("time", foreground="#5d636b")
    logbox.tag_configure("good", foreground=B.GOOD)
    logbox.tag_configure("bad", foreground="#ff6b6b")
    logbox.tag_configure("head", foreground=B.ACCENT_2)
    logbox.tag_configure("cool", foreground=L.CYAN)

    def write_log(msg: str, tag: str = "") -> None:
        low = msg.lower()
        tag = tag or ("bad" if "went wrong" in low or "cancelled" in low or "stopped" in low else
                      "good" if low.startswith(("done", "finished")) else
                      "head" if low.startswith(("starting", "next in")) else "")
        st["lines"].append(time.strftime("%H:%M:%S  ") + msg)
        logbox.configure(state="normal")
        logbox.insert("end", time.strftime("%H:%M  "), "time")
        logbox.insert("end", msg + "\n", tag)
        logbox.see("end")
        logbox.configure(state="disabled")

    if splash:
        splash.step(0.5)

    # ============================================================ Results page
    rp = pages["results"]
    rp_cmp = card(rp, pad=(20, 16))
    rp_head = tk.Frame(rp_cmp.body, bg=BG)
    rp_head.pack(fill="x", pady=(0, px(10)))
    rp_title = label(rp_head, "", "big")
    rp_title.pack(side="left")
    rp_zoom = Seg(rp_head, [("fit", "Fit"), ("100", "100%")], "fit", lambda v: rp_compare.zoom(v), height=26, width=120)
    rp_zoom.pack(side="right")
    rp_compare = Compare(rp_cmp.body)
    rp_compare.pack(fill="x")
    rp_sub = label(rp_cmp.body, "", "small", "#7d839c")
    rp_sub.pack(fill="x", pady=(px(10), 0))
    rp_list = tk.Frame(rp, bg=BG)
    rp_list.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
    rp_list.columnconfigure(0, weight=1)
    rp_empty = card(rp, pad=(24, 22))
    keep["res_badge"] = ImageTk.PhotoImage(L.badge("results", px(56), (B.VIOLET, B.PINK, B.ACCENT_2), pad=px(6)))
    tk.Label(rp_empty.body, image=keep["res_badge"], bg=BG, bd=0).pack(anchor="w")
    label(rp_empty.body, "Nothing finished yet", "big").pack(anchor="w", pady=(px(10), 0))
    wrapping(rp_empty.body, "Every clip Clearline finishes appears here with a thumbnail and its before and after, "
                            "so you can compare and find the files again.").pack(fill="x", pady=(px(4), 0))
    ArtButton(rp_empty.body, text="Upscale a clip", height=36, fit=True, command=lambda: go("upscale")).pack(
        anchor="w", pady=(px(14), 0))

    def results_dir() -> Path:
        d = home.app_home() / "results"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def render_results(select: str | None = None) -> None:
        for w in rp_list.winfo_children():
            w.destroy()
        items = [r for r in settings.get("recent", []) if isinstance(r, dict)][:20]
        if not items:
            rp_cmp.grid_remove()
            rp_list.grid_remove()
            rp_empty.grid(row=0, column=0, sticky="ew")
            return
        rp_empty.grid_remove()
        rp_list.grid()
        chosen = next((r for r in items if r.get("id") == select), items[0])
        show_result_compare(chosen)
        for i, r in enumerate(items):
            c = card(rp_list, pad=(14, 12))
            c.grid(row=i, column=0, sticky="ew", pady=(0, px(8)))
            row = c.body
            row.columnconfigure(1, weight=1)
            th = tk.Canvas(row, width=px(144), height=px(81), bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            th.grid(row=0, column=0, rowspan=3, sticky="w", padx=(0, px(14)))
            tp = Path(r.get("thumb", ""))
            if tp.is_file():
                try:
                    pic = L.rounded(L.fit_cover(Image.open(tp).convert("RGB"), px(144), px(81)), px(8), BG,
                                    ring=r.get("id") == chosen.get("id"))
                    keep["thumb_" + r["id"]] = ImageTk.PhotoImage(pic)
                    th.create_image(0, 0, anchor="nw", image=keep["thumb_" + r["id"]])
                except Exception:
                    pass
            th.bind("<Button-1>", lambda e, rid=r["id"]: render_results(rid))
            label(row, r.get("name", ""), "big").grid(row=0, column=1, sticky="w")
            label(row, f"{r.get('size_name', '')}  ·  {r.get('width', 0)} × {r.get('height', 0)}  ·  "
                       f"{r.get('deliver', '')}", "small", "#c9cde0").grid(row=1, column=1, sticky="w")
            verdict = {"kept": ("  ·  Looks great", B.GOOD), "redo": ("  ·  Not quite", B.ACCENT_2)}.get(
                r.get("verdict", ""), ("", B.MUTE))
            meta = tk.Frame(row, bg=BG)
            meta.grid(row=2, column=1, sticky="w")
            label(meta, f"{r.get('when', '')}  ·  {clock_text(r.get('seconds', 0))} on the {r.get('device') or 'computer'}",
                  "small", B.MUTE).pack(side="left")
            if verdict[0]:
                label(meta, verdict[0], "small", verdict[1]).pack(side="left")
            btns = tk.Frame(row, bg=BG)
            btns.grid(row=0, column=2, rowspan=3, sticky="e")
            out = r.get("output", "")
            ArtButton(btns, text="Compare", height=28, glass=True, size=10, fit=True,
                      command=lambda rid=r["id"]: render_results(rid)).pack(side="left")
            ArtButton(btns, text="Open", height=28, glass=True, size=10, fit=True,
                      command=lambda o=out: open_path(o) if Path(o).exists() else tell(
                          "That file is no longer where Clearline left it.")).pack(side="left")
            ArtButton(btns, text="Folder", height=28, glass=True, size=10, fit=True,
                      command=lambda o=out: show_in_folder(o) if Path(o).exists() else tell(
                          "That file is no longer where Clearline left it.")).pack(side="left")

    def show_result_compare(r: dict, tries: int = 0) -> None:
        rp_cmp.grid(row=0, column=0, sticky="ew")
        rp_title.configure(text=r.get("name", ""))
        rp_sub.configure(text=f"{r.get('source_spec', '')}   →   {r.get('width', 0)} × {r.get('height', 0)}  ·  "
                              f"{r.get('deliver', '')}.  Drag the line to compare; 100% shows real pixels.")
        b, a = Path(r.get("before", "")), Path(r.get("after", ""))
        if b.is_file() and a.is_file():
            try:
                rp_compare.show_pair(Image.open(b).convert("RGB"), Image.open(a).convert("RGB"), intro=False)
                rp_compare.split = 0.5
                rp_compare.draw_split()
                return
            except Exception:
                pass
        if r.get("id") == (st.get("last") or {}).get("id") and tries < 40:  # still being saved: look again soon
            root.after(500, lambda: show_result_compare(r, tries + 1) if rp_title.cget("text") == r.get("name") else None)
        rp_compare.clear()

    # ============================================================ Settings page
    sp = pages["settings"]
    sp.columnconfigure(0, weight=1, uniform="s")
    sp.columnconfigure(1, weight=1, uniform="s")
    fal_key = tk.StringVar(value=keys.load_key(settings))
    eng_card = card(sp, "Upscaling engine", "Where the AI upscaling runs. Clearline picks the fastest part of this "
                                            "computer by itself.")
    eng_card.grid(row=0, column=0, sticky="nsew", padx=(0, px(6)), pady=(0, px(12)))
    engine_var = tk.StringVar(value=settings.get("engine", "local"))

    class Tile(tk.Canvas):
        """A big choice: a glowing outline when chosen."""

        def __init__(self, parent, value, title, text, kind):
            super().__init__(parent, height=px(84), bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            self.value, self.title, self.text, self.kind, self.hot = value, title, text, kind, False
            self.bind("<Configure>", lambda e: self.paint())
            self.bind("<Enter>", lambda e: self.heat(True))
            self.bind("<Leave>", lambda e: self.heat(False))
            self.bind("<ButtonRelease-1>", lambda e: set_engine(self.value, from_settings=True))

        def heat(self, on):
            self.hot = on
            self.paint()

        def paint(self):
            from PIL import ImageDraw
            w, h = self.winfo_width(), int(self["height"])
            if w < 80:
                return
            on = engine_var.get() == self.value
            k = 2
            img = Image.new("RGB", (w * k, h * k), BG)
            if on:
                img = art.glow(w * k, h * k, "#141625", [(0, h * k / 2, w * k * 0.9, B.VIOLET, 0.30),
                                                          (w * k, 0, w * k * 0.6, B.PINK, 0.12)], grain=0)
                m = Image.new("L", img.size, 0)
                ImageDraw.Draw(m).rounded_rectangle((0, 0, w * k - 1, h * k - 1), 12 * k, fill=255)
                base = Image.new("RGB", img.size, BG)
                base.paste(img, (0, 0), m)
                img = base
                edge = art.ramp(w * k, h * k, art.HOT + (B.VIOLET,))
                ring = Image.new("L", img.size, 0)
                ImageDraw.Draw(ring).rounded_rectangle((0, 0, w * k - 1, h * k - 1), 12 * k, outline=255, width=2 * k)
                img.paste(edge, (0, 0), ring)
            else:
                ImageDraw.Draw(img).rounded_rectangle((0, 0, w * k - 1, h * k - 1), 12 * k, fill="#12131c",
                                                      outline=B.ACCENT if self.hot else "#2a2d3d", width=k)
            self.pic = ImageTk.PhotoImage(img.resize((w, h), Image.LANCZOS))
            self.delete("all")
            self.create_image(0, 0, anchor="nw", image=self.pic)
            k2 = f"tile_{self.kind}"
            if k2 not in keep:
                keep[k2] = ImageTk.PhotoImage(L.icon(self.kind, px(24), "#ffffff"))
            self.create_image(px(18), h // 2, anchor="w", image=keep[k2])
            self.create_text(px(56), h // 2 - px(12), anchor="w", text=self.title, fill=B.INK, font=F["big"])
            self.create_text(px(56), h // 2 + px(11), anchor="w", text=cut(self.text, w - px(70)), fill=B.MUTE,
                             font=F["small"])
            if on:
                self.create_text(w - px(16), px(14), anchor="ne", text="✓", fill=B.GOOD, font=F["bold"])
    tiles = [Tile(eng_card.body, "local", "On this computer", "Free and private. Nothing leaves this computer.", "chip"),
             Tile(eng_card.body, "cloud", "fal.ai cloud", "Topaz and SeedVR2, paid per clip.",
                  "cloud")]
    for t in tiles:
        t.pack(fill="x", pady=(0, px(8)))
    device_note = wrapping(eng_card.body, "", "small", B.MUTE)
    device_note.pack(fill="x", pady=(px(2), 0))

    key_card = card(sp, "Connect fal.ai", "Only for the cloud engine. Uses the credit on your own fal.ai account; "
                                          "done once, Clearline remembers it.")
    key_card.grid(row=0, column=1, sticky="nsew", padx=(px(6), 0), pady=(0, px(12)))
    conn = label(key_card.body, "", "bold")
    conn.pack(anchor="w")
    key_row = tk.Frame(key_card.body, bg=BG)
    key_row.pack(fill="x", pady=(px(12), 0))
    key_msg = wrapping(key_card.body, "", "small", B.MUTE)
    key_msg.pack(fill="x", pady=(px(8), 0))

    def check_in_background(fn, then) -> None:
        key_msg.configure(text="Checking with fal.ai...", fg=B.MUTE)
        box: dict = {}

        def work():
            try:
                box["r"] = fn()
            except Exception as e:
                box["r"] = (False, friendly_error(e)[:200])
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if "r" not in box:
                root.after(150, wait)
                return
            ok, msg = box["r"]
            key_msg.configure(text=("✓  " if ok else "✕  ") + msg, fg=B.GOOD if ok else "#ff6b6b")
            then(ok)
        wait()

    def connect(k: str) -> None:
        k = (k or "").strip()
        if not k:
            key_msg.configure(text="✕  Nothing copied yet. Copy the key on the fal.ai key page first.", fg="#ff6b6b")
            return

        def test():
            from . import cloud
            return cloud.test_key(k)

        def after(ok):
            if ok:
                keys.save_key(k, settings)
                fal_key.set(k)
                home.save_settings(settings)
                show_connection()
        check_in_background(test, after)

    def paste_key() -> None:
        try:
            k = root.clipboard_get()
        except tk.TclError:
            k = ""
        connect(k)

    def disconnect() -> None:
        keys.save_key("", settings)
        fal_key.set("")
        if engine_var.get() == "cloud":
            set_engine("local", from_settings=True)
        home.save_settings(settings)
        key_msg.configure(text="Disconnected. The key was removed from this computer.", fg=B.MUTE)
        show_connection()

    def keys_url() -> str:
        try:
            from . import cloud
            return cloud.KEYS_URL
        except Exception:
            return "https://fal.ai/dashboard/keys"
    import webbrowser
    kb_get = ArtButton(key_row, text="Get my key", height=30, glass=True, size=11, fit=True,
                       command=lambda: webbrowser.open(keys_url()))
    kb_get.pack(side="left")
    kb_paste = ArtButton(key_row, text="Paste key", height=30, size=11, fit=True, command=paste_key)
    kb_paste.pack(side="left", padx=(px(4), 0))
    kb_test = ArtButton(key_row, text="Test", height=30, glass=True, size=11, fit=True,
                        command=lambda: connect(fal_key.get()))
    kb_disc = ArtButton(key_row, text="Disconnect", height=30, glass=True, size=11, fit=True, command=disconnect)

    def show_connection() -> None:
        if fal_key.get().strip():
            where = (("your Mac's Keychain" if MAC else "Windows Credential Manager")
                     if keys.secure_store_available() else "this computer")
            conn.configure(text=f"✓  Connected  ·  key kept in {where}", fg=B.GOOD)
            kb_test.pack(side="left", padx=(px(4), 0))
            kb_disc.pack(side="left", padx=(px(4), 0))
        else:
            conn.configure(text="Not connected", fg=B.MUTE)
            kb_test.pack_forget()
            kb_disc.pack_forget()

    dl_card = card(sp, "Delivery", "What every new clip is made into. Adjust changes it for one clip.")
    dl_card.grid(row=1, column=0, sticky="nsew", padx=(0, px(6)), pady=(0, px(12)))

    def saved(key_: str, v) -> None:
        settings[key_] = v
        home.save_settings(settings)
        if st["plan"] is not None and st["media"] is not None and not st["adjust"]:
            kind = st["media"].get("kind", "video")
            if key_ == "size" or (key_ == "deliver" and kind == "video") or (key_ == "deliver_image" and kind == "image"):
                st["plan"]["size" if key_ == "size" else "deliver"] = v
                plan_changed(user=False)
    for title, key_, choices, default in (("Size", "size", SIZES, "4k"),
                                          ("Video files", "deliver", VIDEO_DELIVER, "prores"),
                                          ("Pictures", "deliver_image", IMAGE_DELIVER, "png")):
        caps(dl_card.body, title).pack(anchor="w", pady=(px(4), px(6)))
        Seg(dl_card.body, choices, settings.get(key_, default), lambda v, k=key_: saved(k, v)).pack(
            fill="x", pady=(0, px(10)))
    wrapping(dl_card.body, "ProRes 422 HQ is what edit suites and streaming deliveries expect. H.264 and H.265 make "
                           "smaller files to share.").pack(fill="x")

    fo_card = card(sp, "Results folder", "Each clip gets its own folder in here, with a short report.")
    fo_card.grid(row=1, column=1, sticky="nsew", padx=(px(6), 0), pady=(0, px(12)))
    fo_path = wrapping(fo_card.body, settings["outdir"], "body", B.INK)
    fo_path.pack(fill="x")
    fo_btns = tk.Frame(fo_card.body, bg=BG)
    fo_btns.pack(fill="x", pady=(px(12), 0))

    def change_folder() -> None:
        p = filedialog.askdirectory(title="Where should Clearline put the finished files?",
                                    initialdir=settings.get("outdir"))
        if p:
            settings["outdir"] = p
            fo_path.configure(text=p)
            home.save_settings(settings)

    def open_folder_now() -> None:
        p = Path(settings["outdir"])
        p.mkdir(parents=True, exist_ok=True)
        open_path(str(p))
    ArtButton(fo_btns, text="Change...", height=30, glass=True, size=11, fit=True, command=change_folder).pack(side="left")
    ArtButton(fo_btns, text="Open", height=30, glass=True, size=11, fit=True, command=open_folder_now).pack(
        side="left", padx=(px(4), 0))

    le_card = card(sp, "What Clearline has learned")
    le_card.grid(row=2, column=0, columnspan=2, sticky="ew")
    le_card.body.columnconfigure(1, weight=1)
    le_num = label(le_card.body, "0", "num", B.INK)
    le_num.grid(row=0, column=0, rowspan=2, sticky="w", padx=(0, px(16)))
    le_head = label(le_card.body, "lessons", "big")
    le_head.grid(row=0, column=1, sticky="sw")
    le_text = wrapping(le_card.body, "", "small", B.MUTE)
    le_text.grid(row=1, column=1, sticky="new")
    le_speed = wrapping(le_card.body, "", "body", "#c9cde0")
    le_speed.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(px(12), 0))
    le_reset = ArtButton(le_card.body, text="Forget what it learned", height=30, glass=True, size=11, fit=True)
    le_reset.grid(row=0, column=2, rowspan=2, sticky="e")

    def lessons_count() -> int:
        try:
            return int(memory().count())
        except Exception:
            return 0

    def refresh_learned() -> None:
        n = lessons_count()
        le_num.configure(text=str(n))
        le_head.configure(text="lesson learned" if n == 1 else "lessons learned")
        le_text.configure(text="Every 'Looks great', every 'Not quite' and every change you make with Adjust "
                               "teaches Clearline. Once two similar clips agree, it chooses that way by itself. "
                               "Its time estimates come from this computer's real speed.")
        speed = ""
        dev = settings.get("device")
        if dev:
            try:
                p = st["plan"] or base_plan()
                v = memory().speed(dev, p.get("model", "natural"))
                if v:
                    speed = f"Speed on this computer: {v:.2f} megapixels of source a second on the {dev}."
            except Exception:
                speed = ""
        le_speed.configure(text=speed or "Speed on this computer: measured on the first job.")
        rail.itemconfigure("les", text=f"{n} lesson{'s' if n != 1 else ''} learned")
        learned_strip.configure(text=f"Clearline has learned {n} lesson{'s' if n != 1 else ''} from you so far." if n
                                else "Clearline learns from every clip you finish: the more you use it, the better its first choice.")

    def reset_memory() -> None:
        if not ask("Forget everything Clearline has learned on this computer? It goes back to its starter knowledge.",
                   "Forget it", "Keep it"):
            return
        try:
            mem = memory()
            if hasattr(mem, "reset"):
                mem.reset()
            else:
                (home.app_home() / "memory.json").unlink(missing_ok=True)
        except Exception as e:
            tell(friendly_error(e))
        refresh_learned()
        write_log("Clearline forgot what it had learned.")
    le_reset.configure(command=reset_memory)

    if splash:
        splash.step(0.7)

    # ============================================================ navigation rail
    current = tk.StringVar(value=settings.get("page") if settings.get("page") in pages else "upscale")
    NAV = [("upscale", "Upscale", "Clean up and make it 4K"), ("results", "Results", "Finished, before and after"),
           ("settings", "Settings", "Engine and delivery")]
    NAV_Y, NAV_H, NAV_GAP = px(96), px(58), px(6)
    nav_y = {name: NAV_Y + i * (NAV_H + NAV_GAP) for i, (name, _, _) in enumerate(NAV)}
    over = {"nav": None, "foot": False, "x": 99}
    keep["mark"] = ImageTk.PhotoImage(L.logo(px(44)))
    keep["word"] = ImageTk.PhotoImage(L.wordmark(S, 22))
    keep["pill"] = ImageTk.PhotoImage(art.nav_pill(RW - px(20), NAV_H, S))
    keep["pill_soft"] = ImageTk.PhotoImage(art.nav_pill(RW - px(20), NAV_H, S, strong=False))
    rail.create_image(0, 0, anchor="nw", tags="bg")
    rail.create_image(px(20), px(22), anchor="nw", image=keep["mark"])
    rail.create_image(px(76), px(38), anchor="w", image=keep["word"])
    rail.create_text(px(77), px(59), anchor="w", text="Upscale  ·  Restore", fill="#a9adc2", font=F["small"])
    rail.create_image(px(10), -500, anchor="nw", image=keep["pill_soft"], tags="hover")
    rail.create_image(px(10), nav_y[current.get()], anchor="nw", image=keep["pill"], tags="pill")
    for name, t, sub in NAV:
        for tone, colour in (("on", "#ffffff"), ("off", B.MUTE)):
            keep[f"nav_{name}_{tone}"] = ImageTk.PhotoImage(L.icon(name, px(22), colour))
        rail.create_image(px(28), nav_y[name] + NAV_H // 2, anchor="w", tags="ic_" + name)
        rail.create_text(px(64), nav_y[name] + px(19), anchor="w", text=t, font=F["nav"], tags="t1_" + name)
        rail.create_text(px(64), nav_y[name] + px(40), anchor="w", text=sub, fill=B.MUTE, font=F["small"])
    rail.create_oval(0, 0, 0, 0, width=0, tags="dot")
    rail.create_text(0, 0, anchor="w", fill=B.INK, font=F["small"], tags="eng")
    rail.create_text(0, 0, anchor="w", fill=B.MUTE, font=F["small"], tags="les")
    rail.create_text(0, 0, anchor="w", fill="#6b7086", font=F["small"], text=f"Version {app_version()}", tags="ver")

    def paint_rail(_=None):
        h = rail.winfo_height()
        if h < 50:
            return
        if keep.get("rail_h") != h:
            keep["rail_h"] = h
            keep["rail"] = ImageTk.PhotoImage(L.rail(RW, h, S))
            rail.itemconfigure("bg", image=keep["rail"])
        rail.coords("dot", px(24), h - px(84), px(32), h - px(76))
        rail.coords("eng", px(40), h - px(80))
        rail.coords("les", px(24), h - px(58))
        rail.coords("ver", px(24), h - px(32))
    rail.bind("<Configure>", paint_rail)

    def paint_nav(slide: bool = True):
        for name in nav_y:
            on = name == current.get()
            rail.itemconfigure("ic_" + name, image=keep[f"nav_{name}_{'on' if on else 'off'}"])
            rail.itemconfigure("t1_" + name, fill="#ffffff" if on else "#c9cbdb", font=F["navb"] if on else F["nav"])
        rail.coords("hover", px(10), -500)
        y0, y1 = rail.coords("pill")[1], nav_y[current.get()]

        def glide(i=1, n=7):
            u = i / n
            rail.coords("pill", px(10), y0 + (y1 - y0) * u * u * (3 - 2 * u))
            if i < n:
                rail.after(14, glide, i + 1)
        if slide and y0 != y1:
            glide()
        else:
            rail.coords("pill", px(10), y1)

    def go(name: str):
        if name not in pages:
            return
        current.set(name)
        for n, f in pages.items():
            if n == name:
                f.grid()
            else:
                f.grid_remove()
        if name == "upscale":
            run.grid()
        else:
            run.grid_remove()
        if name == "results":
            render_results()
        if name == "settings":
            refresh_learned()
        view.yview_moveto(0)
        hero.itemconfigure(title_id, text=TITLES[name][0])
        hero.itemconfigure(sub_id, text=TITLES[name][1])
        settings["page"] = name
        paint_nav()

    def rail_at(e):
        over["x"] = e.x
        over["nav"] = next((n for n, y in nav_y.items() if y <= e.y < y + NAV_H and px(10) <= e.x <= RW - px(10)), None)
        over["foot"] = px(46) < rail.winfo_height() - e.y < px(96)
        edge = own_frame and e.x < 5 and not frame.maximised
        rail.configure(cursor=("size_we" if chrome.WINDOWS else "sb_h_double_arrow") if edge else
                       "hand2" if over["nav"] or over["foot"] else "")
        hot = over["nav"] if over["nav"] != current.get() else None
        rail.coords("hover", px(10), nav_y[hot] if hot else -500)

    def rail_click(e):
        rail_at(e)
        if over["nav"]:
            go(over["nav"])
        elif over["foot"]:
            go("settings")
    rail.bind("<Motion>", rail_at)
    rail.bind("<Leave>", lambda e: (over.update(nav=None, foot=False), rail.coords("hover", px(10), -500)))
    rail.bind("<Button-1>", rail_click)
    if own_frame:
        def free() -> bool:
            return not frame.maximised and not over["nav"] and not over["foot"]
        chrome.bind_drag(rail, root, enabled=lambda: free() and over["x"] >= 5)
        chrome.bind_drag(rail, root, chrome.LEFT, enabled=lambda: free() and over["x"] < 5)
        rail.bind("<Double-Button-1>", lambda e: frame.toggle() if free() else None)

    def refresh_engine_status() -> None:
        e = engine_var.get()
        if e == "cloud":
            ok = bool(fal_key.get().strip())
            rail.itemconfigure("eng", text="Engine: fal.ai cloud" + ("" if ok else " (no key)"))
            rail.itemconfigure("dot", fill=B.GOOD if ok else B.WARN)
        else:
            dev = settings.get("device")
            rail.itemconfigure("eng", text=f"Runs on the {dev.split(' (')[0]}" if dev else "Engine: this computer")
            rail.itemconfigure("dot", fill=B.GOOD)
        for t in tiles:
            t.paint()
        dev = settings.get("device")
        device_note.configure(text=(f"Last job ran on the {dev}. " if dev else
                                    "On Windows it uses the graphics card (DirectML), on a Mac the Apple chip "
                                    "(Core ML), otherwise the processor. ") + MODEL_CREDITS)

    # ============================================================ the flow
    def cloud_models(kind: str) -> list[dict]:
        try:
            from . import cloud
            return [m for m in cloud.MODELS if m.get("kind") == kind]
        except Exception:
            return []

    def set_engine(v: str, from_settings: bool = False) -> None:
        if v == "cloud" and not fal_key.get().strip():
            if not ask("The cloud engine needs a fal.ai key (a one-time step). Open Settings to connect fal.ai?",
                       "Connect fal.ai", "Not now"):
                ctl["engine"].set(engine_var.get())
                return
            go("settings")
            return
        if from_settings:
            engine_var.set(v)
            settings["engine"] = v
            home.save_settings(settings)
            refresh_engine_status()
        if st["plan"] is not None:
            st["plan"]["engine"] = v
            plan_changed(user=not from_settings)
        refresh_engine_status()

    def show_clip_head() -> None:
        m, p = st["media"], st["path"]
        if not p:
            return
        room = head.winfo_width() - px(62) - head_btns.winfo_reqwidth() - px(16)
        more = len(st["files"])
        clip_name.configure(text=cut(Path(p).name + (f"   + {more} more" if more else ""), max(80, room), "big"))
        clip_spec.configure(text=cut(spec_line(m) if m else "Opening...", max(80, room)))
        clip_badge.configure(image=keep["pic_badge"] if m and m.get("kind") == "image" else keep["clip_badge"])
    # bound here, not where the card is built: a Mac lays the window out earlier, before this function exists
    head.bind("<Configure>", lambda e: show_clip_head())

    def show_empty(on: bool) -> None:
        if on:
            loaded.grid_remove()
            empty.grid()
        else:
            empty.grid_remove()
            loaded.grid()

    def think_anim(i: int = 0) -> None:
        if not st["thinking"]:
            return
        keep["wave"] = ImageTk.PhotoImage(L.thinking_wave(px(220), px(30), (i % 60) / 60, S))
        wave.itemconfigure("w", image=keep["wave"])
        if i % 26 == 0:
            think_line.configure(text=THINKING[(i // 26) % len(THINKING)] + "...")
        root.after(40, think_anim, i + 1)

    def load_file(path: str, more: list | None = None) -> None:
        """A file came in: show it, read it in the background, then show the read and the before/after."""
        if st["proc"] is not None:
            tell("A clip is being made. Wait for it to finish, or press Cancel.")
            return
        if more is not None:
            st["files"] = [f for f in more if Path(f).is_file()]
        st.update(path=path, media=None, read=None, suggested=None, plan=None, adjust_used=False)
        st["think_gen"] += 1
        gen = st["think_gen"]
        show_empty(False)
        go("upscale")
        show_clip_head()
        res.grid_remove()
        reading.pack_forget()
        thinking.pack(fill="x")
        read_note.configure(text="")
        st["thinking"] = True
        think_anim()
        compare.clear()
        compare.configure(height=px(300))
        cmp_note.configure(text="")
        cmp_foot.configure(text="Clearline is reading the clip.")
        start.enable(False)
        start.configure(text="Reading the clip...")
        est_text.configure(text="Clearline is reading the clip")
        est_sub.configure(text="")
        write_log(f"Reading {Path(path).name}", "cool")
        box: dict = {}

        def work():
            try:
                from . import engine
                m = engine.probe(path)
                try:
                    box["thumb"] = grab_frame(path)
                except Exception:
                    box["thumb"] = None
                box["media"] = dict(m.__dict__)  # last: the window shows both together
                if env("CLEARLINE_GUI_STATE") == "thinking":
                    return  # pictures of the thinking state: keep thinking
                from . import brain
                r = brain.think(path)
                plan = r["plan"]
                r = dict(r)
                r["plan"] = plan.to_dict() if hasattr(plan, "to_dict") else dict(plan)
                box["read"] = r
            except Exception as e:
                box["error"] = (friendly_error(e), traceback.format_exc())
        threading.Thread(target=work, daemon=True).start()

        def wait(shown_media: bool = False):
            if gen != st["think_gen"]:
                return
            if "media" in box and not shown_media:
                st["media"] = box["media"]
                show_clip_head()
                if box.get("thumb") is not None:
                    compare.show_scan(box["thumb"])
                show_target()
                shown_media = True
            if "read" in box:
                got_read(box["read"])
                return
            if "error" in box:
                st["thinking"] = False
                thinking.pack_forget()
                compare.clear()
                (home.app_home() / "last_error.txt").write_text(box["error"][1], encoding="utf-8")
                write_log(f"Something went wrong: {box['error'][0]}")
                cmp_foot.configure(text="")
                start.configure(text="Choose another file")
                tell(f"Clearline couldn't read {Path(path).name}.\n\n{box['error'][0]}")
                show_empty(True)
                st["path"] = None
                return
            root.after(80, wait, shown_media)
        wait()

    def got_read(r: dict) -> None:
        st["thinking"] = False
        kind = (st["media"] or {}).get("kind", "video")
        plan = {**base_plan(kind), **r["plan"]}
        # the person's delivery defaults win over the suggestion for size and format
        plan["size"] = settings.get("size", plan.get("size", "4k"))
        plan["deliver"] = (settings.get("deliver_image", "png") if kind == "image"
                           else settings.get("deliver", plan.get("deliver", "prores")))
        plan["engine"] = engine_var.get() if (engine_var.get() != "cloud" or fal_key.get().strip()) else "local"
        st["read"], st["suggested"], st["plan"] = r, dict(plan), dict(plan)
        st["media"] = r.get("findings", {}).get("media") or st["media"]
        thinking.pack_forget()
        reading.pack(fill="x")
        # the first line says what it found; the reasons below say what it will do and why
        summary.configure(text=r.get("summary", "").split("\n")[0])
        f = r.get("findings", {})

        def word(v, lo="low", mid="some", hi="high"):
            return lo if v < 0.25 else mid if v < 0.6 else hi
        gauges.set([("Noise", float(f.get("noise", 0)), word(float(f.get("noise", 0)))),
                    ("Compression", float(f.get("blockiness", 0)), word(float(f.get("blockiness", 0)))),
                    ("Banding", float(f.get("banding", 0)), word(float(f.get("banding", 0)))) if kind == "image" else
                    ("Flicker", float(f.get("flicker", 0)), word(float(f.get("flicker", 0)))),
                    ("Detail", float(f.get("sharpness", 0)), word(float(f.get("sharpness", 0)), "soft", "fair", "sharp"))])
        for w in reasons.winfo_children():
            w.destroy()
        for line in r.get("reasons", [])[:6]:
            row = tk.Frame(reasons, bg=BG)
            row.pack(fill="x", pady=(0, px(4)))
            if "dot" not in keep:
                keep["dot"] = ImageTk.PhotoImage(L.dot(px(7), BG))
            tk.Label(row, image=keep["dot"], bg=BG, bd=0, width=px(16), anchor="w").pack(side="left", anchor="n",
                                                                                      pady=(px(7), 0))
            wrapping(row, line, "body", "#d6d9e6").pack(side="left", fill="x", expand=True)
        chips = [(n, "cool") for n in (f.get("notes") or [])[:6]]
        if f.get("ai_generated", 0) >= 0.5:
            chips.insert(0, ("Likely AI-made", "hot"))
        if f.get("interlaced"):
            chips.append(("Interlaced", "hot"))
        notes.set(chips)
        st["chips"] = bool(chips)
        place_chips()
        conf, n = float(r.get("confidence", 0)), int(r.get("learned_from", 0))
        read_note.configure(text=f"{round(conf * 100)}% sure  ·  " + (
            f"learned from {n} similar clip{'s' if n != 1 else ''}" if n else "from its starter knowledge"))
        sync_controls()
        show_target()
        request_preview(0)
        write_log(r.get("summary", "").replace("\n", " "), "cool")
        start.enable(True)
        if st.get("auto") or env("CLEARLINE_GUI_DEMO"):
            st["auto"] = False
            root.after(300, on_start)
        if env("CLEARLINE_GUI_STATE") == "results" and st.get("fake_result"):
            pass

    def place_chips(_=None) -> None:
        """The observations as chips, when there is room (on a small window the meters say enough)."""
        if st.get("chips") and reading.winfo_width() >= px(600):
            if not notes.winfo_manager():
                notes.pack(fill="x", pady=(px(10), 0), before=adjust_row)
        else:
            notes.pack_forget()
    reading.bind("<Configure>", place_chips, add="+")

    def sync_controls() -> None:
        p, m = st["plan"], st["media"] or {}
        if p is None:
            return
        kind = m.get("kind", "video")
        ctl["size"].set(p["size"])
        ctl["quality"].set(p["quality"])
        ctl["model"].set(p["model"])
        ctl["strength"].set(float(p["ai_strength"]))
        ctl["AI strength_hint"].configure(text=f"{round(float(p['ai_strength']) * 100)}%")
        ctl["denoise"].set(int(p["denoise"]))
        ctl["grain"].set(int(p["grain"]))
        ctl["deblock"].set(bool(p["deblock"]))
        ctl["deflicker"].set(bool(p["deflicker"]))
        ctl["deliver"].set(p["deliver"] if kind == "video" else (p["deliver"] if p["deliver"] in ("png", "tiff") else "png"),
                           VIDEO_DELIVER if kind == "video" else IMAGE_DELIVER)
        ctl["deinterlace"].set(bool(p.get("deinterlace", False)))
        ctl["deband"].set(bool(p.get("deband", False)))
        ctl["steady"].set(bool(p.get("steady", True)))
        for k in ("steady", "deflicker", "deinterlace"):
            # for moving pictures only; calming shimmer is this computer's own step (the cloud has its own)
            live = kind == "video" and not (k == "steady" and p.get("engine") == "cloud")
            ctl[k + "_label"].configure(fg="#d6d9e6" if live else "#5d636b")
        ctl["engine"].set(p.get("engine", "local"))
        models = cloud_models(kind)
        if p.get("engine") == "cloud" and models:
            short = [(m_["id"], m_["name"].split(" (")[0].replace("Topaz ", "")) for m_ in models[:3]]
            if p.get("cloud_model") not in [c for c, _ in short]:
                rec = next((m_ for m_ in models if m_.get("recommended")), models[0])
                p["cloud_model"] = rec["id"]
                if p["cloud_model"] not in [c for c, _ in short]:
                    short = [(rec["id"], rec["name"].split(" (")[0])] + short[:2]
            ctl["cloud_model"].set(p["cloud_model"], short)
            chosen = next((m_ for m_ in models if m_["id"] == p["cloud_model"]), models[0])
            ctl["cloud_note"].configure(text=f"{chosen.get('what', '')}  {chosen.get('price_note', '')}".strip())
            ctl["cloud_row"].grid()
        else:
            ctl["cloud_row"].grid_remove()
        diff = plan_changes(st["suggested"] or p, p)
        changed_note.configure(text=(f"{len(diff)} change{'s' if len(diff) != 1 else ''} from Clearline's choice"
                                     if diff else ""))
        if diff:
            reset_link.pack(side="right")
        else:
            reset_link.pack_forget()

    def show_target() -> None:
        m, p = st["media"], st["plan"] or base_plan((st["media"] or {}).get("kind", "video"))
        h1, h2 = target_line(m, p)
        tgt_head.configure(text=h1)
        tgt_line.configure(text=h2)
        if st["proc"] is None and st["plan"] is not None:
            start.configure(text=button_text(p.get("size", "4k")))
        if m is None or st["plan"] is None:
            return
        try:
            from . import brain, engine
            media = engine.Media(**_media_fields(m))
            plan = engine.Plan.from_dict(p)
            if p.get("engine") == "cloud":
                from . import cloud
                model = cloud.choose_model(media, plan)
                usd = cloud.estimate_cost(media, model["id"], plan)
                est_icon.configure(image=icon_img("cloud"))
                est_text.configure(text=f"About ${usd:,.2f} on fal.ai")
                est_sub.configure(text=f"{model['name']}. The clip is sent to fal.ai and the result comes back here.")
            else:
                secs = brain.estimate(media, plan, memory())
                dev = settings.get("device")
                est_icon.configure(image=icon_img("chip"))
                est_text.configure(text=f"{duration_text(secs)} on this computer")
                est_sub.configure(text=(f"Free. Runs on the {dev}." if dev else
                                        "Free, and nothing leaves this computer."))
        except Exception:
            est_text.configure(text="Ready when you are")
            est_sub.configure(text="")

    def icon_img(kind: str):
        k = f"est_{kind}"
        if k not in keep:
            keep[k] = ImageTk.PhotoImage(L.icon(kind, px(16), L.CYAN))
        return keep[k]

    def plan_changed(user: bool = True) -> None:
        if user:
            st["adjust_used"] = True
        sync_controls()
        show_target()
        request_preview()

    def reset_plan() -> None:
        if st["suggested"] is None:
            return
        st["plan"] = dict(st["suggested"])
        st["adjust_used"] = False
        plan_changed(user=False)

    def toggle_adjust() -> None:
        st["adjust"] = not st["adjust"]
        if st["adjust"]:
            adj.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
            adjust_link.configure(text="Adjust  ▴")
        else:
            adj.grid_remove()
            adjust_link.configure(text="Adjust  ▾")

    def request_preview(delay: int = 450) -> None:
        """Make the before/after again for the current plan (after a short pause, so quick changes coalesce)."""
        if st["path"] is None or st["plan"] is None:
            return
        st["prev_gen"] += 1
        gen = st["prev_gen"]
        if st.get("prev_stop") is not None:
            st["prev_stop"].set()              # a preview still being made is for an older plan: let it go
        stop = st["prev_stop"] = threading.Event()
        compare.set_busy(compare.before is not None)
        cmp_note.configure(text="")

        def later():
            if gen != st["prev_gen"]:
                return
            if compare.before is None:
                cmp_foot.configure(text="Making the preview: one frame, the full treatment...")
            box: dict = {}
            path, plan = st["path"], dict(st["plan"])

            def work():
                try:
                    from . import engine
                    p = engine.Plan.from_dict({**plan, "engine": "local"})
                    box["pair"] = engine.preview(path, p, first=lambda b, a: box.__setitem__("first", (b, a)),
                                                 cancel=stop)
                except Exception as e:
                    box["error"] = friendly_error(e)
            threading.Thread(target=work, daemon=True).start()

            def show(pair, last: bool) -> None:
                b, a = pair
                first = compare.before is None
                compare.set_busy(not last)
                compare.show_pair(b, a, intro=first)
                if not first:
                    compare.draw_split()
                cmp_note.configure(text=f"{a.width} × {a.height}")
                if not last:
                    cmp_foot.configure(text="Calming shimmer: reading the frames beside this one...")
                    return
                cmp_foot.configure(text="Drag the line to compare. 100% shows real pixels; drag to look around."
                                   + ("  The cloud result will differ: this preview is made on this computer."
                                      if plan.get("engine") == "cloud" else ""))

            def wait():
                if gen != st["prev_gen"]:
                    return
                if "pair" in box:
                    show(box["pair"], True)
                    return
                if "first" in box and not box.get("first_shown"):
                    # the frame made on its own, straight away; the one calmed by its neighbours follows
                    box["first_shown"] = True
                    show(box["first"], False)
                if "error" in box:
                    compare.set_busy(False)
                    cmp_foot.configure(text=f"No preview: {box['error']}")
                    return
                root.after(100, wait)
            wait()
        root.after(delay, later)

    # ---------------- the job
    def set_running(on: bool) -> None:
        if on:
            start.pack_forget()
            prog.pack(fill="x")
            film.set(0)
            film.start()
            res.grid_remove()
        else:
            film.stop()
            prog.pack_forget()
            start.pack(fill="x", pady=(px(14), 0))

    MARK = {"todo": ("○", "#5d6380"), "run": ("●", B.ACCENT), "done": ("✓", B.GOOD), "fail": ("✕", "#ff6b6b")}

    def draw_steps(states: list[str]) -> None:
        for w in steps_box.winfo_children():
            w.destroy()
        st["pulse"] = None
        for (text, _), s in zip(STEPS, states):
            row = tk.Frame(steps_box, bg=BG)
            row.pack(fill="x", pady=1)
            sym, colour = MARK[s]
            mk = label(row, sym, "bold", colour, width=2, anchor="center")
            mk.pack(side="left")
            if s == "run":
                st["pulse"] = mk
            label(row, text, "bold" if s == "run" else "body", B.INK if s in ("run", "done") else "#7d839c").pack(
                side="left", padx=(px(4), 0))

    def pulse():
        mk = st.get("pulse")
        try:
            if mk is not None and mk.winfo_exists():
                st["beat"] = (st.get("beat", 0) + 1) % 3
                mk.configure(fg=(B.ACCENT_2, B.ACCENT, B.PINK)[st["beat"]])
        except Exception:
            pass
        root.after(380, pulse)
    root.after(380, pulse)

    def step_states(active: int, failed: bool = False) -> list[str]:
        out = []
        for i in range(len(STEPS)):
            out.append("done" if i < active else ("fail" if failed else "run") if i == active else "todo")
        return out

    def tick():
        if st["proc"] is None:
            return
        clock.configure(text=clock_text(time.time() - st["t0"]))
        root.after(1000, tick)

    def out_dir_for(path: str) -> Path:
        return Path(settings.get("outdir") or default_results_folder()) / Path(path).stem

    def on_start() -> None:
        if st["proc"] is not None:
            return
        if st["path"] is None:
            choose_files()
            return
        if st["plan"] is None:
            return  # still reading
        plan = dict(st["plan"])
        if plan.get("engine") == "cloud" and not fal_key.get().strip():
            tell("The cloud engine needs a fal.ai key. Connect it in Settings, or switch the engine to this computer.")
            return
        try:
            out = out_dir_for(st["path"])
            out.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            tell(friendly_error(e))
            return
        if st.get("adjust_used") and st["read"] is not None:
            teach_memory(plan, "changed")  # the person knows this kind of clip: remember it
            st["adjust_used"] = False
        launch(st["path"], plan, str(out))

    def launch(path: str, plan: dict, out: str) -> None:
        import multiprocessing as mp
        home.save_settings(settings)
        ctx = mp.get_context("spawn")
        qq = ctx.Queue()
        env_ = {"FAL_KEY": fal_key.get().strip()} if plan.get("engine") == "cloud" else {}
        findings = (st["read"] or {}).get("findings") if st["path"] == path else None
        proc = ctx.Process(target=_child, args=(path, plan, out, env_, qq, findings), daemon=True)
        st.update(proc=proc, q=qq, t0=time.time(), lines=[], step=-1, job={"path": path, "plan": plan, "out": out,
                                                                           "media": st["media"], "read": st["read"]})
        name = Path(path).name
        prog_title.configure(text=cut((f"{st['done_in_batch'] + 1} of {st['batch']}:  " if st["batch"] > 1 else "")
                                      + "Making " + name, PW - px(110), "bold"))
        prog_detail.configure(text="Starting...")
        draw_steps(step_states(0))
        set_running(True)
        write_log(f"Starting: {name}  →  {' · '.join(target_line(st['media'], plan))}", "head")
        proc.start()
        tick()

    def pump():
        qq = st["q"]
        if qq is not None:
            last_prog = None
            try:
                while True:
                    kind, *val = qq.get_nowait()
                    if kind == "log":
                        msg = val[0]
                        write_log(msg)
                        i = step_index(msg)
                        if i is not None and i > st["step"]:
                            st["step"] = i
                            draw_steps(step_states(i))
                    elif kind == "progress":
                        last_prog = val
                    elif kind == "done":
                        st["q"] = None
                        finish(val[0])
                        break
                    elif kind == "error":
                        st["q"] = None
                        try:
                            (home.app_home() / "last_error.txt").write_text(val[1], encoding="utf-8")
                        except OSError:
                            pass
                        write_log(f"Something went wrong: {val[0]}")
                        finish(None, val[0])
                        break
            except queue.Empty:
                pass
            except (EOFError, OSError):
                pass
            if last_prog is not None and st["q"] is not None:
                part, detail = last_prog
                film.set(part)
                prog_detail.configure(text=cut(detail[:1].upper() + detail[1:], PW - px(50)))
                if st["step"] < 2 and part > 0 and "model" not in detail:
                    st["step"] = 2
                    draw_steps(step_states(2))
            proc = st["proc"]
            if st["q"] is not None and proc is not None and not proc.is_alive() and proc.exitcode not in (0, None):
                st["q"] = None
                write_log("Something went wrong: the job stopped unexpectedly.")
                finish(None, "The job stopped unexpectedly. Try again; if it happens again, choose a smaller size under Adjust.")
        root.after(120, pump)

    def on_cancel() -> None:
        proc = st["proc"]
        if proc is None:
            return
        if not ask("Stop making this clip? The half-made file is deleted.", "Stop it", "Keep going"):
            return
        if st["proc"] is not proc:
            return
        stop_process(proc)
        st["q"] = None
        st["files"] = []
        job = st.get("job") or {}
        clean_up(job, st["t0"])
        write_log("Cancelled. The half-made file is deleted.")
        finish(None, "Cancelled")

    def clean_up(job: dict, since: float, tries: int = 0) -> None:
        """Delete what the stopped job left (again a few times: a file still open can't go at once)."""
        out, stem = job.get("out", ""), Path(job.get("path", "x")).stem
        remove_partial(out, stem, since)
        left = [f for f in (Path(out).iterdir() if out and Path(out).is_dir() else [])
                if f.name.lstrip(".").startswith(f"{stem} - Clearline") and f.stat().st_mtime >= since - 2]
        if left and tries < 20:
            root.after(500, clean_up, job, since, tries + 1)
    cancel.configure(command=on_cancel)

    def finish(result: dict | None, error: str = "") -> None:
        proc = st["proc"]
        st["proc"] = None
        if proc is not None:
            proc.join(timeout=1)
        secs = time.time() - st["t0"]
        clock.configure(text=clock_text(secs))
        set_running(False)
        show_target()
        if error:
            st["batch"], st["done_in_batch"], st["files"] = 0, 0, []
            if error != "Cancelled":
                tell(f"Clearline stopped.\n\n{error}")
            return
        job = st.get("job") or {}
        st["last"] = {**job, "result": result, "secs": secs}
        st["taught"] = None
        if result.get("provider"):
            settings["device"] = str(result["provider"])
        show_result(result, secs)
        record_result(result, secs)
        write_log(f"Finished in {clock_text(secs)}: {Path(result['output']).name}", "good")
        try:
            log_path = Path(result.get("folder") or job.get("out")) / "Clearline activity.txt"
            log_path.write_text("\n".join(st["lines"]) + "\n", encoding="utf-8")
        except OSError:
            pass
        refresh_engine_status()
        refresh_learned()
        notify_done()
        st["done_in_batch"] += 1
        if st["files"]:
            nxt = st["files"].pop(0)
            write_log(f"Next in the queue: {Path(nxt).name}", "head")
            st["auto"] = True
            root.after(500, lambda: load_file(nxt))
        else:
            st["batch"], st["done_in_batch"] = 0, 0

    def notify_done():
        try:
            root.bell()
            if WINDOWS and root.focus_displayof() is None:
                import ctypes
                ctypes.windll.user32.FlashWindow(ctypes.windll.user32.GetParent(root.winfo_id()), True)
        except Exception:
            pass

    def show_result(r: dict, secs: float) -> None:
        res.grid(row=1, column=0, sticky="ew", pady=(px(12), 0))
        outp = Path(r.get("output", ""))
        res_title.configure(text=f"Done  ·  {r.get('width', 0)} × {r.get('height', 0)}")
        res_name.configure(text=cut(outp.name, PW - px(110)))
        for w in res_meta.winfo_children():
            w.destroy()
        try:
            size = outp.stat().st_size
        except OSError:
            size = int(r.get("bytes") or 0)
        rows = [("Size", size_text(size) if size else "–"), ("Took", clock_text(secs) + (f"  ·  {r.get('frames')} frames"
                                                                         if (r.get("frames") or 0) > 1 else "")),
                ("Made on", {"processor": "this computer's processor"}.get(str(r.get("provider")),
                                                                         str(r.get("provider") or "this computer")))]
        for i, (k, v) in enumerate(rows):
            label(res_meta, k, "small", "#7d839c").grid(row=i, column=0, sticky="w", padx=(0, px(14)))
            label(res_meta, cut(v, PW - px(130)), "small", "#d6d9e6").grid(row=i, column=1, sticky="w")
        rb_open.configure(command=lambda: open_path(str(outp)) if outp.exists() else tell("The file has moved."))
        rb_folder.configure(command=lambda: show_in_folder(str(outp)) if outp.exists() else tell("The file has moved."))
        rb_compare.configure(command=lambda: compare_output())
        teach_done.pack_forget()
        teach_q.pack(anchor="w")
        teach_row.pack(fill="x", pady=(px(6), 0))

    def record_result(r: dict, secs: float) -> None:
        """Keep the job on the Results page, with a thumbnail and a before/after pair (made in the background)."""
        job = st.get("last") or {}
        rid = time.strftime("%Y%m%d-%H%M%S")
        d = results_dir() / rid
        entry = {"id": rid, "name": Path(job.get("path", "")).name, "source": job.get("path", ""),
                 "output": r.get("output", ""), "folder": r.get("folder", ""), "width": r.get("width", 0),
                 "height": r.get("height", 0), "seconds": round(secs, 1), "device": r.get("provider", ""),
                 "deliver": deliver_name(job.get("media"), job.get("plan") or {}),
                 "size_name": SIZE_NAMES.get((job.get("plan") or {}).get("size", "4k"), ""),
                 "source_spec": spec_line(job.get("media")), "when": time.strftime("%d %b, %H:%M"),
                 "thumb": str(d / "thumb.jpg"), "before": str(d / "before.jpg"), "after": str(d / "after.jpg"),
                 "verdict": ""}
        settings["recent"] = [entry] + [e for e in settings.get("recent", []) if isinstance(e, dict)][:29]
        st["last"]["id"] = rid
        home.save_settings(settings)

        def work():
            try:
                d.mkdir(parents=True, exist_ok=True)
                after = grab_frame(r["output"])
                before = grab_frame(job["path"]).resize(after.size, Image.LANCZOS)
                limit = 2560
                if after.width > limit:  # enough for 100% detail on a big screen, small on disk
                    k = limit / after.width
                    after = after.resize((limit, round(after.height * k)), Image.LANCZOS)
                    before = before.resize(after.size, Image.LANCZOS)
                after.save(d / "after.jpg", quality=92)
                before.save(d / "before.jpg", quality=92)
                L.fit_cover(after, 384, 216).save(d / "thumb.jpg", quality=88)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def compare_output() -> None:
        last = st.get("last") or {}
        rid = last.get("id")
        go("results")
        render_results(rid)

    # ---------------- teaching
    def teach_memory(plan: dict, verdict: str, toast_it: bool = True, read: dict | None = None) -> bool:
        read = read or (st.get("last") or {}).get("read") or st["read"]
        if not read:
            return False
        try:
            from . import engine
            memory().remember(read.get("findings", {}), engine.Plan.from_dict(plan), verdict)
        except Exception as e:
            write_log(f"Couldn't remember that: {friendly_error(e)}")
            return False
        write_log({"kept": "Learned: settings like these suit clips like this.",
                   "changed": "Learned from your settings for clips like this.",
                   "redo": "Learned: those settings weren't right for this clip."}[verdict], "cool")
        if toast_it:
            show_toast()
        refresh_learned()
        return True

    def set_verdict(v: str) -> None:
        last = st.get("last") or {}
        for e in settings.get("recent", []):
            if isinstance(e, dict) and e.get("id") == last.get("id"):
                e["verdict"] = v
        home.save_settings(settings)

    def looks_great() -> None:
        last = st.get("last") or {}
        if not last or st.get("taught"):
            return
        if teach_memory(last["plan"], "kept"):
            st["taught"] = "kept"
            set_verdict("kept")
            teach_row.pack_forget()
            teach_q.pack_forget()
            teach_done.configure(text="✓  Thanks. Clearline will choose like this for similar clips.", fg=B.GOOD)
            teach_done.pack(fill="x", anchor="w")
    tb_good.configure(command=looks_great)

    def not_quite() -> None:
        last = st.get("last") or {}
        if not last:
            return
        kind = (last.get("media") or {}).get("kind", "video")
        old = dict(last["plan"])
        picked: set = set()
        w, body = dialog("Not quite", 500)
        label(body, "What was off?", "h1").pack(anchor="w")
        wrapping(body, "Pick what you saw. Clearline changes the settings for it, and remembers, so similar clips "
                       "start better next time.", "body", B.MUTE).pack(fill="x", pady=(px(4), px(14)))
        grid = tk.Frame(body, bg=BG)
        grid.pack(fill="x")
        chips_: dict = {}

        def paint_chip(key_: str, hover: bool = False) -> None:
            c = chips_[key_]
            text = next(t for k, t, _ in NOT_QUITE if k == key_)
            c.pic = ImageTk.PhotoImage(L.chip(text, S, "choice", BG, size=11, on=key_ in picked, hover=hover))
            c.configure(width=c.pic.width(), height=c.pic.height())
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=c.pic)

        def flip(key_: str) -> None:
            picked.symmetric_difference_update({key_})
            paint_chip(key_, True)
            show_plan()
        for i, (key_, text, why) in enumerate(NOT_QUITE):
            if key_ == "flicker" and kind != "video":
                continue
            c = tk.Canvas(grid, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
            chips_[key_] = c
            c.grid(row=i // 2, column=i % 2, sticky="w", padx=(0, px(8)), pady=(0, px(8)))
            c.bind("<Enter>", lambda e, k=key_: paint_chip(k, True))
            c.bind("<Leave>", lambda e, k=key_: paint_chip(k, False))
            c.bind("<ButtonRelease-1>", lambda e, k=key_: flip(k))
            paint_chip(key_)
        tk.Frame(body, bg="#23263a", height=1).pack(fill="x", pady=(px(8), px(12)))
        caps(body, "What will change", L.CYAN).pack(anchor="w")
        what = wrapping(body, "", "body", "#d6d9e6")
        what.pack(fill="x", pady=(px(4), 0))
        btns = tk.Frame(body, bg=BG)
        btns.pack(fill="x", pady=(px(18), 0))
        new_plan: dict = {}

        def show_plan() -> None:
            new_plan.clear()
            new_plan.update(not_quite_plan(old, picked, kind))
            diff = plan_changes(old, new_plan)
            if not picked:
                what.configure(text="Pick one or more of the above.", fg=B.MUTE)
            else:
                why = "; ".join(w_ for k, _, w_ in NOT_QUITE if k in picked)
                what.configure(text=(why + ".\n" + "\n".join("•  " + d for d in diff)) if diff else
                               why + ". (These settings are already at their limit; try another engine or model.)",
                               fg="#d6d9e6")
            go_btn.enable(bool(picked))
            keep_btn.enable(bool(picked))

        def apply(run_again: bool) -> None:
            if not picked:
                return
            teach_memory(old, "redo", toast_it=False, read=last.get("read"))
            teach_memory(new_plan, "changed", read=last.get("read"))
            set_verdict("redo")
            st["taught"] = "redo"
            teach_row.pack_forget()
            teach_q.pack_forget()
            teach_done.configure(text="✓  Remembered. " + ("Making it again with the new settings."
                                                         if run_again else "The new settings are ready below."),
                                 fg=L.CYAN)
            teach_done.pack(fill="x", anchor="w")
            w.destroy()
            if st["path"] == last.get("path") and st["plan"] is not None:
                st["plan"] = dict(new_plan)
                st["adjust_used"] = False
                plan_changed(user=False)
            if run_again and st["proc"] is None:
                if st["path"] != last.get("path"):
                    tell("Load that clip again to make it with the new settings.")
                    return
                launch(last["path"], dict(new_plan), last["out"])
        go_btn = ArtButton(btns, text="Run again with this", height=36, fit=True, command=lambda: apply(True))
        go_btn.pack(side="right")
        keep_btn = ArtButton(btns, text="Just remember", height=36, fit=True, glass=True, command=lambda: apply(False))
        keep_btn.pack(side="right", padx=(0, px(6)))
        show_plan()
        w.place_now()
        try:
            w.grab_set()
        except tk.TclError:
            pass
        st["dialog"] = w
    tb_bad.configure(command=not_quite)

    toast_c = tk.Canvas(root, bg=BG, highlightthickness=0, bd=0)

    def show_toast(title: str = "Clearline learned something",
                   text: str = "Clips like this will start with better settings.") -> None:
        tw, th = px(400), px(92)
        pic = L.toast(tw, th, title, text, S)
        base = Image.new("RGBA", pic.size, BG)
        keep["toast"] = ImageTk.PhotoImage(Image.alpha_composite(base, pic).convert("RGB"))
        toast_c.configure(width=tw, height=th)
        toast_c.delete("all")
        toast_c.create_image(0, 0, anchor="nw", image=keep["toast"])
        x = RW + (root.winfo_width() - RW - (PW if current.get() == "upscale" else 0)) // 2
        steps = 10

        def rise(i=0):
            y = root.winfo_height() - px(8) + (th - px(8)) * (1 - (i / steps) ** 0.6) - th
            toast_c.place(x=x, y=int(y), anchor="n")
            toast_c.tk.call("raise", toast_c._w)
            if i < steps:
                root.after(16, rise, i + 1)
        rise()
        if not shooting:  # pictures of the window keep it up
            st["toast_job"] = root.after(3800, hide_toast)

    def hide_toast(i: int = 0) -> None:
        toast_c.place_forget()

    # ---------------- choosing and dropping files
    def media_ok(f: str) -> bool:
        return Path(f).suffix.lower() in VIDEO_EXT | IMAGE_EXT

    def take_files(files: list[str]) -> None:
        ok = [f for f in files if media_ok(f) and Path(f).is_file()]
        bad = [f for f in files if f not in ok]
        for f in bad:
            write_log(f"Can't use {Path(f).name}: drop a video or a picture.")
        if not ok:
            return
        st["batch"] = len(ok) if len(ok) > 1 else 0
        st["done_in_batch"] = 0
        load_file(ok[0], ok[1:])
        if len(ok) > 1:
            write_log(f"{len(ok)} files queued: press {button_text(settings.get('size', '4k'))} and they are made one "
                      "after another.", "head")

    def choose_files() -> None:
        if st["proc"] is not None:
            tell("A clip is being made. Wait for it to finish, or press Cancel.")
            return
        ps = filedialog.askopenfilenames(title="Choose a video or picture (several are made one after another)",
                                         filetypes=MEDIA_TYPES)
        if ps:
            take_files(list(ps))

    if hasattr(root, "drop_target_register"):
        try:
            from tkinterdnd2 import DND_FILES

            def lit(event, on: bool):
                if current.get() == "upscale" and st["path"] is None:
                    heat(on)
                return event.action
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<DropEnter>>", lambda e: lit(e, True))
            root.dnd_bind("<<DropLeave>>", lambda e: lit(e, False))
            root.dnd_bind("<<Drop>>", lambda e: (lit(e, False), take_files(list(root.tk.splitlist(e.data))),
                                                 e.action)[2])
        except Exception:
            pass

    # ---------------- keyboard and closing
    mod = "Command" if MAC else "Control"
    root.bind_all(f"<{mod}-o>", lambda e: choose_files())
    root.bind_all(f"<{mod}-Return>", lambda e: on_start())
    for n_, page_ in enumerate(("upscale", "results", "settings"), 1):
        root.bind_all(f"<{mod}-Key-{n_}>", lambda e, p=page_: go(p))
    start.configure(command=on_start)

    def on_close():
        if st["proc"] is not None:
            if not ask("A clip is still being made. Stop it and close Clearline? The half-made file is deleted.",
                       "Stop and close", "Keep it running"):
                return
            stop_process(st["proc"])
            job = st.get("job") or {}
            remove_partial(job.get("out", ""), Path(job.get("path", "x")).stem, st["t0"])
        settings.update(geometry=frame.geometry() if own_frame or root.state() == "normal" else settings.get("geometry"),
                        zoomed=frame.maximised if own_frame else root.state() == "zoomed")
        home.save_settings(settings)
        if st.get("prev_stop") is not None:
            st["prev_stop"].set()              # a preview still being made has nobody left to show it to
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    quit_app["do"] = on_close
    if MAC:  # Quit in the menu bar or the Dock closes the app the same careful way
        try:
            root.createcommand("tk::mac::Quit", on_close)
            root.createcommand("tk::mac::ReopenApplication", lambda: (root.deiconify(), root.lift()))
        except Exception:
            pass
    shown_jobs: list = []

    def when_shown(ms: int, job) -> None:
        shown_jobs.append((ms, job))
    if settings.get("zoomed") and not env("CLEARLINE_GUI_SIZE"):
        if own_frame:
            when_shown(200, frame.toggle)
        elif WINDOWS or MAC:
            root.state("zoomed")

    # ---------------- first paint
    write_log("Ready. Drop a clip to begin.")
    show_connection()
    refresh_engine_status()
    refresh_learned()
    show_empty(True)
    show_target()
    start.enable(True)
    start.configure(text=button_text(settings.get("size", "4k")))
    est_text.configure(text="Drop a clip to begin")
    est_sub.configure(text="Clearline reads it first and tells you what it will do.")
    go(current.get() if not env("CLEARLINE_GUI_PAGE") else "upscale")
    root.after(120, pump)
    _windows_polish(root)

    # ---------------- preview hooks (used by the build to take pictures on real Windows and Mac)
    def demo_job() -> tuple[dict, dict, float]:
        """The clip on show (or a made-up one), its plan and how long the job would take: the pictures agree with the read."""
        m = st["media"] or {"kind": "video", "width": 1280, "height": 720, "fps": 24, "duration": 8, "frames": 192,
                            "has_audio": True, "codec": "h264", "path": st["path"] or "clip.mp4"}
        plan = st["plan"] or base_plan(m.get("kind", "video"))
        return m, plan, float((st["read"] or {}).get("estimate_s") or 372.0)

    def demo_device() -> str:
        from . import engine
        return settings.get("device") or (engine.measured_speed("natural") or (engine.likely_provider(),))[0]

    def fake_result() -> None:
        """CLEARLINE_GUI_STATE=results: a results card from a made-up job (no upscaling)."""
        m, plan, secs = demo_job()
        w, h = target_size(m, plan)
        name = Path(st["path"] or "Clip.mp4").stem
        out = out_dir_for(st["path"] or "Clip.mp4") / f"{name} - Clearline {w}x{h}.mov"
        r = {"folder": str(out.parent), "output": str(out), "width": w, "height": h,
             "frames": m.get("frames", 1), "seconds": secs, "provider": demo_device(),
             "plan": plan, "bytes": int(0.444 * w * h * max(1, m.get("frames", 1)))}     # ProRes 422 HQ, near enough
        st["last"] = {"path": st["path"] or "Clip.mp4", "plan": plan, "out": str(out.parent), "media": m,
                      "read": st["read"], "result": r, "secs": secs}
        st["taught"] = None
        show_result(r, secs)
        write_log(f"Finished in {clock_text(secs)}: " + out.name, "good")

    def fake_running() -> None:
        """CLEARLINE_GUI_STATE=running: the progress panel part way through (no upscaling)."""
        from . import engine
        m, plan, secs = demo_job()
        frames, part = max(1, int(m.get("frames") or 1)), 0.46
        st["proc"] = "fake"
        st["t0"] = time.time() - secs * part
        prog_title.configure(text=cut("Making " + Path(st["path"] or "Clip.mp4").name, PW - px(110), "bold"))
        set_running(True)
        draw_steps(step_states(2))
        film.set(part)
        prog_detail.configure(text=f"Frame {round(frames * part)} of {frames}, {engine._hms(secs * (1 - part))} left")
        clock.configure(text=clock_text(secs * part))
        clean = ", ".join(engine._cleanup_words(engine.Plan.from_dict(plan))) or "nothing needed"
        for line in ("Starting: " + Path(st["path"] or "Clip.mp4").name,
                     f"Reading the clip: {m.get('width')}x{m.get('height')}, {m.get('fps', 24):g} fps, {frames} frames",
                     f"Cleaning up: {clean}.", f"Upscaling with the AI on the {demo_device()}..."):
            write_log(line, "head" if line.startswith("Starting") else "")
    state_hook = env("CLEARLINE_GUI_STATE", "")
    file_hook = env("CLEARLINE_GUI_FILE") or env("CLEARLINE_GUI_DEMO")
    if file_hook:
        files = [f for f in file_hook.split(os.pathsep) if f]
        when_shown(200, lambda: take_files(files))
    if env("CLEARLINE_GUI_PAGE"):
        when_shown(250, lambda: go(env("CLEARLINE_GUI_PAGE", "upscale")))
    def when_read(then, tries: int = 0):
        """Do `then` once the hook's file has been read and its before/after is up (or at once without a file)."""
        if (st["read"] is not None or not file_hook or tries > 600) and (compare.before is not None or tries > 300
                                                                         or not file_hook):
            then()
        else:
            root.after(100, when_read, then, tries + 1)
    if env("CLEARLINE_GUI_DIALOG") == "notquite":
        when_shown(400, lambda: when_read(lambda: (fake_result(), root.after(300, not_quite))))
    elif env("CLEARLINE_GUI_TEACH") == "great":  # press Looks great on the (made-up) result
        when_shown(400, lambda: when_read(lambda: (fake_result(), root.after(400, looks_great))))
    elif state_hook == "results":
        when_shown(400, lambda: when_read(fake_result))
    if state_hook == "running":
        when_shown(400, lambda: when_read(fake_running))
    if env("CLEARLINE_GUI_ZOOM") == "100":  # the before/after at real pixels
        when_shown(450, lambda: when_read(lambda: (zoom.set("100"), compare.zoom("100"))))
    if env("CLEARLINE_GUI_ADJUST"):
        when_shown(300, toggle_adjust)
    if env("CLEARLINE_GUI_TOAST"):
        when_shown(500, show_toast)
    if shooting:
        def shot():
            from PIL import ImageGrab
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            pic = ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height()))
            d = st.get("dialog")
            if d is not None and d.winfo_exists():  # the pop-up is a window of its own: lay it on top
                d.update()
                dx, dy = d.winfo_rootx(), d.winfo_rooty()
                pop = ImageGrab.grab((dx, dy, dx + d.winfo_width(), dy + d.winfo_height()))
                from PIL import ImageEnhance
                pic = ImageEnhance.Brightness(pic).enhance(0.5)
                pic.paste(pop, (dx - x, dy - y))
            pic.save(env("CLEARLINE_GUI_SHOT"))
            proc = st["proc"]
            if proc is not None and proc != "fake":
                stop_process(proc)
                job = st.get("job") or {}
                time.sleep(0.5)
                remove_partial(job.get("out", ""), Path(job.get("path", "x")).stem, st["t0"])
            if st.get("prev_stop") is not None:
                st["prev_stop"].set()
            root.destroy()
        when_shown(int(env("CLEARLINE_GUI_SHOT_MS", "1500")), shot)

    def shown():
        for ms, job in shown_jobs:
            root.after(ms, job)
    if splash:
        def reveal():
            try:
                root.attributes("-alpha", 0.0)
            except Exception:
                pass
            if own_frame and chrome.WINDOWS:
                chrome.reveal(root)
            else:
                root.deiconify()
            fade(root, 0.0, 1.0, 220)
            shown()
        splash.finish(reveal)
    else:
        shown()
    root.mainloop()


class _Splash:
    """The opening card: up while the window is being built, then it fades away over the window."""

    def __init__(self, root, s: float):
        import tkinter as tk

        from PIL import ImageTk

        from toolkit import chrome

        from . import look as L
        self.root, self.t0, self.part, self.s = root, time.time(), 0.0, s
        w, h = round(640 * s), round(380 * s)
        self.box = ((root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 2 - round(20 * s), w, h)
        top = self.top = tk.Toplevel(root, bg="#07080d")
        top.overrideredirect(True)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.geometry(f"{w}x{h}+{self.box[0]}+{self.box[1]}")
        c = self.canvas = tk.Canvas(top, width=w, height=h, highlightthickness=0, bd=0, bg="#07080d")
        c.pack()
        self.pic = ImageTk.PhotoImage(L.splash(w, h, app_version(), s))
        c.create_image(0, 0, anchor="nw", image=self.pic)
        self.bw, self.bh = round(240 * s), max(3, round(4 * s))
        self.bar = c.create_image((w - self.bw) // 2, h - round(64 * s), anchor="nw")
        self.fill = None
        chrome.round_corners(top)
        self.step(0.1)

    def step(self, part: float) -> None:
        from PIL import ImageTk

        from toolkit import art
        from toolkit import brand as B

        from . import look as L
        self.part = part
        self.fill = ImageTk.PhotoImage(art.filled(self.bw, self.bh, None, part)
                                       if part < 1 else art.ramp(self.bw, self.bh, (B.PINK, B.VIOLET, L.CYAN)))
        self.canvas.itemconfigure(self.bar, image=self.fill)
        try:
            self.top.update()
        except Exception:
            pass

    def finish(self, then) -> None:
        hold = float(os.environ.get("CLEARLINE_GUI_SPLASH_MS", 1400)) / 1000
        t1 = time.time()
        span = max(0.55, hold - (t1 - self.t0))
        first = self.part

        def run():
            u = min(1.0, (time.time() - t1) / span)
            self.step(first + (1 - first) * u * u * (3 - 2 * u) * 0.999)
            if u < 1:
                self.root.after(16, run)
                return
            shot = os.environ.get("CLEARLINE_GUI_SPLASH_SHOT")
            if shot:
                from PIL import ImageGrab
                x, y, w, h = self.box
                ImageGrab.grab((x, y, x + w, y + h)).save(shot)
            then()
            self.fade(1.0)

        self.root.after(16, run)

    def fade(self, a: float) -> None:
        try:
            if a <= 0:
                self.top.destroy()
                return
            self.top.attributes("-alpha", a)
        except Exception:
            try:
                self.top.destroy()
            except Exception:
                pass
            return
        self.root.after(16, self.fade, a - 0.09)
