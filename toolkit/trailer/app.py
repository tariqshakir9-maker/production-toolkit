"""Cutline: the window. Drop a film, press one button, get a teaser, a trailer and a phone cut.

One borderless window drawn entirely by the app (no Windows title bar, no stock widgets): a single
canvas carries the backdrop, the app's own title bar and the three screens.

  Home      the film (dropped or chosen), its title, the music and which cuts to make, and one button.
  Working   the six stages, the moments the engine picks filling a film strip, the time it is taking.
  Done      a tile per cut (play, folder, timeline for the editor, Good / Not quite), the checks, and a
            place to drop the editor's polished timeline so Cutline learns from it.

The engine (make.run) runs in its own process, so the window never freezes and Cancel really stops it.
Pop-ups are the app's own (never tkinter.messagebox). Pictures come from look.py.
"""
from __future__ import annotations

import itertools
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from .look import NAME as APP_NAME

WINDOWS = sys.platform.startswith("win")
MAC = sys.platform == "darwin"
FILM_EXT = {".mp4", ".mov", ".mkv", ".mxf", ".avi", ".m4v", ".webm", ".wmv", ".mts", ".m2ts", ".mpg", ".mpeg",
            ".ts", ".flv", ".3gp", ".ogv", ".dv"}
MUSIC_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".ogg", ".opus", ".wma"}
TIMELINE_EXT = {".xml", ".fcpxml", ".edl", ".zip", ".otio", ".aaf", ".fcpxmld"}
FILM_TYPES = [("Films", " ".join("*" + e for e in sorted(FILM_EXT))), ("All files", "*.*")]
MUSIC_TYPES = [("Music", " ".join("*" + e for e in sorted(MUSIC_EXT))), ("All files", "*.*")]
TIMELINE_TYPES = [("Editor's timeline", " ".join("*" + e for e in sorted(TIMELINE_EXT))), ("All files", "*.*")]
CUTS = [("teaser", "Teaser", "30 s"), ("trailer", "Trailer", "75 s"), ("phone", "Phone", "9:16 · 30 s")]
STAGE_WEIGHTS = {"listen": 0.16, "watch": 0.30, "music": 0.10, "choose": 0.14, "cut": 0.22, "check": 0.08}
NOT_QUITE = ["Too slow", "Too fast", "Too choppy", "Wrong lines", "Wrong moments", "Music", "Titles",
             "Gives too much away", "Too dark"]


# ------------------------------------------------------------------ helpers (no window needed)

def home() -> Path:
    """Cutline's own folder for settings, poster frames and the error log."""
    base = Path(os.environ.get("APPDATA") or (Path.home() / "Library" / "Application Support" if MAC
                                              else Path.home() / ".config"))
    return Path(os.environ.get("CUTLINE_HOME") or base / APP_NAME)


def load_settings() -> dict:
    try:
        return json.loads((home() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        (home()).mkdir(parents=True, exist_ok=True)
        (home() / "settings.json").write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


def videos_folder() -> Path:
    """The user's Videos folder (Movies on a Mac), wherever Windows keeps it."""
    if WINDOWS:
        try:
            import ctypes
            import uuid
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
            u = uuid.UUID("18989B1D-99B5-455B-841C-AB7C74E4DDFC")   # FOLDERID_Videos
            g = GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8)(*u.bytes[8:]))
            out = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) == 0:
                path = Path(out.value)
                ctypes.windll.ole32.CoTaskMemFree(out)
                return path
        except Exception:
            pass
        return Path.home() / "Videos"
    if MAC:
        return Path.home() / "Movies"
    try:
        out = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=3).stdout.strip()
        if out and Path(out) != Path.home():
            return Path(out)
    except Exception:
        pass
    return Path.home() / "Videos"


def default_outdir() -> Path:
    return videos_folder() / APP_NAME


def pick_engine():
    """(the engine module, why it is the stand-in or ''). The stand-in (_demo) is used when CUTLINE_DEMO=1
    is set or the real engine (make.py) cannot be imported."""
    if os.environ.get("CUTLINE_DEMO") == "1":
        from . import _demo
        return _demo, "CUTLINE_DEMO=1 is set"
    try:
        from . import make
        return make, ""
    except Exception as e:   # a missing or half-written engine must never stop the window
        from . import _demo
        return _demo, f"{type(e).__name__}: {e}"


def setup_bundled_tools() -> None:
    """In the packaged app ffmpeg sits in a folder next to the program; on a Mac without it, imageio-ffmpeg's."""
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent if getattr(sys, "frozen", False)
                        else Path(__file__).resolve().parent.parent.parent))
    for d in (base / "ffmpeg", Path(sys.executable).parent / "ffmpeg"):
        if (d / "ffmpeg.exe").is_file() or (d / "ffmpeg").is_file():
            if str(d) not in os.environ.get("PATH", ""):
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            return
    if not shutil.which("ffmpeg"):
        try:
            import imageio_ffmpeg
            exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
            link = home() / "bin" / ("ffmpeg.exe" if WINDOWS else "ffmpeg")
            link.parent.mkdir(parents=True, exist_ok=True)
            if not link.exists():
                shutil.copy2(exe, link)
            os.environ["PATH"] = str(link.parent) + os.pathsep + os.environ.get("PATH", "")
        except Exception:
            pass


def app_version() -> str:
    try:
        from .._version import __version__   # written by the build
        v = str(__version__)
        for prefix in ("cutline-v", "v"):
            if v.startswith(prefix):
                v = v[len(prefix):]
        return v
    except ImportError:
        return "dev"


def probe(film: str) -> dict:
    """Length (seconds), picture size and file size of a film; None for what could not be read."""
    p = Path(film)
    info: dict = {"seconds": None, "width": None, "height": None, "bytes": p.stat().st_size if p.is_file() else 0}
    if shutil.which("ffprobe"):
        try:
            out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                  "stream=width,height:format=duration", "-of", "json", str(p)],
                                 capture_output=True, text=True, timeout=30)
            data = json.loads(out.stdout or "{}")
            s = (data.get("streams") or [{}])[0]
            info.update(width=s.get("width"), height=s.get("height"))
            d = (data.get("format") or {}).get("duration")
            info["seconds"] = float(d) if d not in (None, "N/A") else None
            return info
        except Exception:
            pass
    try:
        import av
        with av.open(str(p)) as c:
            if c.duration:
                info["seconds"] = float(c.duration) / 1e6
            if c.streams.video:
                v = c.streams.video[0]
                info.update(width=v.codec_context.width, height=v.codec_context.height)
    except Exception:
        pass
    return info


def poster_frame(film: str, seconds: float | None, out: Path) -> Path | None:
    """A good still from the film for the Home screen: of three tries, the one with the most in it."""
    ff = shutil.which("ffmpeg")
    if not ff:
        return None
    from PIL import Image, ImageStat

    out.parent.mkdir(parents=True, exist_ok=True)
    best, best_score = None, -1.0
    spots = [seconds * f for f in (0.31, 0.47, 0.62)] if seconds and seconds > 4 else [1.0, 0.0]
    for i, at in enumerate(spots):
        cand = out.with_name(f"{out.stem}_{i}.jpg")
        r = subprocess.run([ff, "-v", "error", "-y", "-ss", f"{max(0.0, at):.2f}", "-i", film, "-frames:v", "1",
                            "-vf", "scale=960:-2", "-q:v", "3", str(cand)], capture_output=True, timeout=60)
        if r.returncode != 0 or not cand.is_file():
            continue
        try:
            st = ImageStat.Stat(Image.open(cand).convert("L"))
            score = st.stddev[0] + (0 if st.mean[0] > 18 else -100)
        except Exception:
            continue
        if score > best_score:
            best, best_score = cand, score
    if best is None:
        return None
    shutil.copy2(best, out)
    for i in range(len(spots)):
        out.with_name(f"{out.stem}_{i}.jpg").unlink(missing_ok=True)
    return out


def fmt_length(seconds: float | None) -> str:
    """A film's length the way people say it: '1 h 52 min', '24 min', '45 s'."""
    if not seconds or seconds <= 0:
        return ""
    s = int(round(seconds))
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60:02d} min"
    if s >= 60:
        return f"{s // 60} min" if s >= 600 else f"{s // 60} min {s % 60} s"
    return f"{s} s"


def fmt_cut(seconds: float | None) -> str:
    """A trailer's running time as on a video player: '1:14', '0:31'."""
    s = int(round(seconds or 0))
    return f"{s // 60}:{s % 60:02d}"


def fmt_clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


def fmt_size(n: float | None) -> str:
    if not n:
        return ""
    for unit, k in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= k:
            return f"{n / k:.1f} {unit}"
    return f"{int(n)} bytes"


def overall(stages: list, key: str, fraction: float) -> float:
    """How far along the whole run is (0-1), from the stage it is in and how far into that stage."""
    keys = [k for k, _ in stages]
    weights = [STAGE_WEIGHTS.get(k, 1 / max(1, len(keys))) for k in keys]
    total = sum(weights) or 1.0
    if key not in keys:
        return 0.0
    i = keys.index(key)
    return max(0.0, min(1.0, (sum(weights[:i]) + weights[i] * max(0.0, min(1.0, fraction))) / total))


class Estimate:
    """A calm guess of the time left: it waits until there is something to go on, smooths the raw guess,
    counts down smoothly between updates and speaks in round numbers."""

    def __init__(self) -> None:
        self.left: float | None = None
        self.at = 0.0

    def update(self, done: float, elapsed: float, now: float | None = None) -> str:
        now = time.time() if now is None else now
        if done < 0.04 or elapsed < 6:
            return "Getting a feel for the film…"
        raw = elapsed * (1 - done) / max(done, 1e-6)
        if self.left is None:
            self.left = raw
        else:
            self.left = max(0.0, self.left - (now - self.at))
            self.left = self.left * 0.85 + raw * 0.15
        self.at = now
        return self.say(self.left)

    @staticmethod
    def say(left: float) -> str:
        if left < 20:
            return "Almost there"
        if left < 50:
            return "Less than a minute left"
        if left < 100:
            return "About a minute left"
        m = int(round(left / 60))
        if m < 60:
            return f"About {m} min left"
        return f"About {m // 60} h {m % 60:02d} min left"


def friendly_error(e: BaseException) -> str:
    """What went wrong, in words someone who isn't technical can act on."""
    text = str(e) or e.__class__.__name__
    low, kind = text.lower(), e.__class__.__name__
    if kind == "NeedsInternet":
        return text
    if isinstance(e, MemoryError):
        return "The computer ran out of memory. Close other programs and try again."
    if isinstance(e, OSError) and getattr(e, "errno", None) == 28 or "no space left" in low:
        return "The disk is full. Free some space, or choose another folder for the trailers in Settings."
    if isinstance(e, PermissionError):
        return ("Cutline couldn't write to the trailers folder: a file there may be open in another program, or "
                "the folder is read-only. Close it, or choose another folder in Settings.")
    if kind == "AuthenticationError" or "invalid x-api-key" in low or "authentication_error" in low:
        return "Claude refused the key. Connect Claude again in Settings, or carry on without it."
    if "credit balance is too low" in low:
        return "Your Claude account is out of API credit. Add credit at platform.claude.com, or disconnect Claude in Settings."
    if kind in ("RateLimitError", "OverloadedError", "InternalServerError") or "overloaded" in low:
        return "Claude is busy right now. Wait a minute and press Make trailers again."
    if kind in ("APIConnectionError", "ConnectError") or ("connection" in low and "refused" in low):
        return "Couldn't reach Claude. Check the internet connection, or disconnect Claude in Settings."
    if isinstance(e, FileNotFoundError) and ("ffmpeg" in low or "ffprobe" in low):
        return f"The video tools are missing. Reinstall {APP_NAME}."
    if isinstance(e, FileNotFoundError):
        return f"A file could not be found: {getattr(e, 'filename', None) or text}"
    if "moov atom" in low or "invalid data found" in low or "could not read" in low and "video" in low:
        return ("This film can't be read. It may be damaged, still copying, or in a format the video tools don't "
                "know. Export it again as an MP4 and drop that.")
    if "no video" in low or "has no picture" in low:
        return "This file has no picture. Drop the film itself, not a sound file."
    return text[:400]


def fit_geometry(saved: str | None, sw: int, sh: int, w: int = 1180, h: int = 760) -> str:
    """The window's last size and place if it still fits on the screen; otherwise centred at w x h."""
    import re
    m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", saved or "")
    if m:
        sw_, sh_, x, y = int(m[1]), int(m[2]), int(m[3]), int(m[4])
        if 0 <= x < sw - 100 and 0 <= y < sh - 100 and sw_ <= sw and sh_ <= sh:
            return saved  # type: ignore[return-value]
    w, h = min(w, sw - 40), min(h, sh - 80)
    return f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}"


def open_path(path: str) -> None:
    """Open a file or folder with whatever the computer uses for it (a video plays in the usual player)."""
    if WINDOWS:
        os.startfile(path)  # noqa: S606 (the user's own trailer)
    elif MAC:
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def reveal(path: str) -> None:
    """Show a file in its folder, selected where the system can do that."""
    p = Path(path)
    if WINDOWS and p.exists():
        subprocess.Popen(["explorer", "/select,", str(p)])
    elif MAC and p.exists():
        subprocess.Popen(["open", "-R", str(p)])
    else:
        open_path(str(p if p.is_dir() else p.parent))


def _child(film: str, out_dir: str, opts: dict, env: dict, q, stop) -> None:
    """Runs make.run in its own process and reports back through the queue:
    ('progress', stage, fraction, note, image), then ('done', result), ('stopped',) or ('error', message, details)."""
    for k, v in env.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
    setup_bundled_tools()
    eng, why = pick_engine()
    if why and os.environ.get("CUTLINE_DEMO") != "1":
        q.put(("note", f"Using the stand-in engine ({why})"))

    def progress(stage, fraction=0.0, note="", image=None):
        try:
            q.put(("progress", str(stage), float(fraction or 0.0), str(note or ""), str(image) if image else None))
        except Exception:
            pass
    try:
        result = eng.run(film, out_dir, title=opts.get("title"), music=opts.get("music"),
                         cuts=tuple(opts.get("cuts") or ("teaser", "trailer", "phone")), progress=progress, stop=stop,
                         credit=opts.get("credit") or None, cards=opts.get("cards") or None,
                         **({"masters": True} if opts.get("masters") else {}))
        q.put(("stopped",) if stop.is_set() else ("done", result))
    except BaseException as e:  # reported in the window
        if stop.is_set():
            q.put(("stopped",))
        else:
            q.put(("error", friendly_error(e), traceback.format_exc()))


# ------------------------------------------------------------------ the window

_ids = itertools.count()


def _hint(app, entry, text: str, var=None) -> None:
    """Grey words inside an empty typing box (they stay while it is empty, even with the cursor in it)."""
    lab = app.tk.Label(entry, text=text, bg=app.look.FIELD, fg="#5d6278", font=app.F["field"], bd=0, padx=0, pady=0)

    def sync(*_):
        # Read the variable when there is one: Tk runs this before the box itself has the new words.
        if (var.get() if var is not None else entry.get()):
            lab.place_forget()
        else:
            lab.place(x=app.px(3), rely=0.5, anchor="w")
    entry.bind("<KeyRelease>", sync, add="+")
    lab.bind("<Button-1>", lambda e: entry.focus_set())
    if var is not None:
        var.trace_add("write", sync)
    sync()


class Hot:
    """A picture on a canvas that reacts to the mouse: it redraws itself for normal / hover / down and calls
    `command` when clicked. draw(w, h, state) returns the Pillow picture for a state."""

    def __init__(self, app, draw, command=None, canvas=None, tags=("scr",)):
        self.app, self.draw, self.command = app, draw, command
        self.c = canvas or app.canvas
        self.tag = f"hot{next(_ids)}"
        self.item = self.c.create_image(-4000, -4000, anchor="nw", tags=(self.tag,) + tuple(tags))
        self.box, self.state, self.enabled, self.version = (0, 0, 0, 0), "normal", True, 0
        self.pics: dict = {}
        self.on_state = None   # called with the new state (hover, normal...) when it changes
        self.c.tag_bind(self.tag, "<Enter>", self._enter)
        self.c.tag_bind(self.tag, "<Leave>", self._leave)
        self.c.tag_bind(self.tag, "<ButtonPress-1>", self._press)
        self.c.tag_bind(self.tag, "<ButtonRelease-1>", self._release)

    def place(self, x, y, w, h) -> None:
        self.box = (int(x), int(y), max(1, int(w)), max(1, int(h)))
        self.paint()

    def paint(self) -> None:
        from PIL import ImageTk
        x, y, w, h = self.box
        if w < 4 or h < 4:
            return
        key = (w, h, self.state, self.version)
        if key not in self.pics:
            if len(self.pics) > 8:
                self.pics.clear()
            self.pics[key] = ImageTk.PhotoImage(self.draw(w, h, self.state))
        self.c.itemconfigure(self.item, image=self.pics[key])
        self.c.coords(self.item, x, y)

    def refresh(self) -> None:
        """Draw again (what it shows has changed)."""
        self.version += 1
        self.pics.clear()
        self.paint()

    def hide(self) -> None:
        self.c.coords(self.item, -4000, -4000)

    def inside(self) -> bool:
        x, y, w, h = self.box
        px_ = self.c.winfo_pointerx() - self.c.winfo_rootx()
        py_ = self.c.winfo_pointery() - self.c.winfo_rooty()
        return x <= px_ < x + w and y <= py_ < y + h

    def set_state(self, state: str) -> None:
        if state != self.state:
            self.state = state
            self.paint()
            if self.on_state:
                self.on_state(state)

    def _enter(self, _=None) -> None:
        if not self.enabled:
            return
        self.app.over_hot = True
        self.c.configure(cursor="hand2")
        self.set_state("hover")

    def _leave(self, _=None) -> None:
        if self.inside() and self.enabled:
            return
        self.app.over_hot = False
        self.c.configure(cursor="")
        self.set_state("normal")

    def _press(self, _=None) -> None:
        if self.enabled:
            self.set_state("down")

    def _release(self, _=None) -> None:
        if not self.enabled:
            return
        inside = self.inside()
        self.set_state("hover" if inside else "normal")
        if inside and self.command:
            self.command()


def group_checks(items: list[dict]) -> list[dict]:
    """The run's checks gathered by what was checked ("Teaser: Loudness", "Trailer: Loudness" -> "Loudness"),
    each with one line to show: what failed, or what passed."""
    groups: dict[str, dict] = {}
    for it in items:
        name = it.get("name", "")
        cut, sep, what = name.partition(": ")
        if not sep:
            cut, what = "", name
        g = groups.setdefault(what, {"name": what, "ok": True, "cuts": [], "notes": [], "bad": []})
        g["cuts"].append(cut)
        g["notes"].append(it.get("note", ""))
        if not it.get("ok"):
            g["ok"] = False
            g["bad"].append(f"{cut}: {it.get('note', '')}" if cut else it.get("note", ""))
    out = []
    for g in groups.values():
        if g["bad"]:
            note = "; ".join(g["bad"])
        elif len(set(g["notes"])) == 1 or not any(g["cuts"]):
            note = g["notes"][0]
        else:
            cuts = [c.lower() for c in g["cuts"]]
            note = "Passed on the " + (", the ".join(cuts[:-1]) + " and the " + cuts[-1] if len(cuts) > 1 else cuts[0]) + "."
        out.append({"name": g["name"], "ok": g["ok"], "note": note})
    return out


class App:
    """The Cutline window."""

    def __init__(self) -> None:
        if WINDOWS:
            try:   # sharp text on high-resolution screens
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass
        import tkinter as tk
        from tkinter import font as tkfont

        from PIL import ImageTk

        from .. import chrome
        from . import look
        self.tk, self.ImageTk, self.look, self.chrome = tk, ImageTk, look, chrome
        setup_bundled_tools()
        self.settings = load_settings()
        self.eng, self.demo_reason = pick_engine()
        self.stages = list(getattr(self.eng, "STAGES", None) or __import__("toolkit.trailer._demo", fromlist=["x"]).STAGES)
        try:   # files can be dragged onto the window
            from tkinterdnd2 import TkinterDnD
            root = TkinterDnD.Tk()
        except Exception:
            root = tk.Tk()
        self.root = root
        root.title(APP_NAME)
        self.S = float(os.environ.get("CUTLINE_SCALE") or max(1.0, root.winfo_fpixels("1i") / 96))
        root.tk.call("tk", "scaling", self.S * 96 / 72)
        root.minsize(self.px(1000), self.px(660))
        root.geometry(os.environ.get("CUTLINE_SIZE") or fit_geometry(self.settings.get("geometry"), root.winfo_screenwidth(),
                                                                     root.winfo_screenheight(), self.px(1180), self.px(760)))
        root.configure(bg=look.NIGHT)
        self.splash = None
        if os.environ.get("CUTLINE_SPLASH", "1") != "0":
            try:
                root.withdraw()
                self.splash = _Splash(self)
            except Exception:
                self.splash = None
                root.deiconify()
        self.own_frame = chrome.wanted() and (chrome.frameless(root, show=self.splash is None) or not chrome.WINDOWS)
        self.frame = chrome.Frame(root)
        have = set(tkfont.families())
        pick = lambda *names: next((n for n in names if n in have), "TkDefaultFont")  # noqa: E731
        ui = pick("Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Noto Sans", "DejaVu Sans")
        semi = ("Segoe UI Semibold", "normal") if "Segoe UI Semibold" in have else (ui, "bold")
        px = self.px
        self.F = {"body": (ui, -px(14)), "small": (ui, -px(12.5)), "tiny": (ui, -px(11.5)),
                  "h3": (semi[0], -px(15), semi[1]), "h2": (semi[0], -px(18), semi[1]),
                  "clock": (semi[0], -px(30), semi[1]), "field": (ui, -px(15))}
        self.fonts = {k: tkfont.Font(font=v) for k, v in self.F.items()}
        self.canvas = tk.Canvas(root, bg=look.NIGHT, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.keep: dict = {}
        self.over_hot = False
        self.zone = ""
        self.BAR = px(52)
        self.screen = None
        self.relayout_job = None
        self.back_cache: dict = {}
        self.run: dict = {}
        self.toast_job = None
        if self.splash:
            self.splash.step(0.35)
        self.icon_img = ImageTk.PhotoImage(look.logo(256))
        root.iconphoto(True, self.icon_img)
        from .. import keystore
        self.keystore = keystore
        self.key = keystore.load_key(self.settings)
        self._apply_key()
        self.canvas.create_image(0, 0, anchor="nw", tags=("back",))
        self._build_bar()
        if self.splash:
            self.splash.step(0.6)
        self.home = HomeScreen(self)
        self.working = WorkingScreen(self)
        self.done = DoneScreen(self)
        self.canvas.bind("<Configure>", self._configured)
        self.canvas.bind("<Motion>", self._motion, add="+")
        self._bind_frame()
        self._bind_drop()
        mod = "Command" if MAC else "Control"
        root.bind_all(f"<{mod}-o>", lambda e: self.home.choose_film() if self.screen is self.home else None)
        root.bind_all(f"<{mod}-Return>", lambda e: self.home.make() if self.screen is self.home else None)
        root.bind_all("<Escape>", lambda e: self.working.cancel() if self.screen is self.working and
                      not root.grab_current() else None)
        root.protocol("WM_DELETE_WINDOW", self.close)
        if MAC:
            try:
                root.createcommand("tk::mac::Quit", self.close)
            except Exception:
                pass
        self.show(self.home, animate=False)
        root.after(80, self._pump)
        root.after(1500, self._warm_backdrops)
        if self.splash:
            self.splash.step(0.85)

    # -------------------------------------------------------------- basics
    def px(self, n: float) -> int:
        return round(n * self.S)

    def cached(self, key, make):
        """A picture drawn once and kept (the stage markers, labels and so on are drawn again and again)."""
        cache = self.keep.setdefault("_cache", {})
        if key not in cache:
            if len(cache) > 160:
                cache.clear()
            cache[key] = make()
        return cache[key]

    def photo(self, key: str, img):
        self.keep[key] = self.ImageTk.PhotoImage(img)
        return self.keep[key]

    def size(self) -> tuple[int, int]:
        return self.canvas.winfo_width(), self.canvas.winfo_height()

    def ready(self) -> bool:
        """True once the window has its real size (before that there is nothing to lay out)."""
        w, h = self.size()
        return w >= self.px(600) and h >= self.px(400)

    def text(self, x, y, text, font="body", fill=None, anchor="nw", width=None, tags=("scr",), canvas=None):
        c = canvas or self.canvas
        kw = {"width": width} if width else {}
        return c.create_text(x, y, text=text, font=self.F[font], fill=fill or self.look.SOFT, anchor=anchor,
                             tags=tags, state="disabled", **kw)

    def image(self, x, y, key, img, anchor="nw", tags=("scr",), canvas=None):
        c = canvas or self.canvas
        return c.create_image(x, y, image=self.photo(key, img), anchor=anchor, tags=tags, state="disabled")

    def cut_text(self, text: str, font: str, width: int) -> str:
        f = self.fonts[font]
        if f.measure(text) <= width:
            return text
        while len(text) > 2 and f.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def engine_label(self) -> str:
        if self.demo_reason:
            return "Preview engine (demo)"
        try:
            name = self.eng.engine_name()
        except Exception:
            name = "on its own"
        return "Thinking with Claude" if name.lower().startswith("claude") else f"Thinking {name}"

    def _apply_key(self) -> None:
        if self.key:
            os.environ["ANTHROPIC_API_KEY"] = self.key
        else:
            os.environ.pop("ANTHROPIC_API_KEY", None)

    # -------------------------------------------------------------- backdrop, title bar, frame
    def backdrop(self, mood: str) -> None:
        w, h = self.size()
        k = (w, h, mood)
        if k not in self.back_cache:
            if len(self.back_cache) > 6:
                self.back_cache.clear()
            self.back_cache[k] = self.look.backdrop(w, h, self.S, mood, line_y=self.BAR)
        self.keep["back"] = self.ImageTk.PhotoImage(self.back_cache[k])
        self.canvas.itemconfigure("back", image=self.keep["back"])
        self.canvas.tag_lower("back")

    def _warm_backdrops(self) -> None:
        """Draw the other screens' backdrops in the background, so moving between screens is instant."""
        w, h = self.size()

        def work():
            for mood in ("work", "done"):
                if (w, h, mood) not in self.back_cache:
                    try:
                        self.back_cache[(w, h, mood)] = self.look.backdrop(w, h, self.S, mood, line_y=self.BAR)
                    except Exception:
                        pass
        threading.Thread(target=work, daemon=True).start()

    def _build_bar(self) -> None:
        look, px = self.look, self.px
        self.image(px(20), self.BAR // 2, "logo", look.logo(px(26)), anchor="w", tags=("bar",))
        self.image(px(56), self.BAR // 2, "word", look.wordmark(17, self.S), anchor="w", tags=("bar",))
        self.bar_buttons: list[Hot] = []
        kinds = [("gear", self.settings_dialog)]
        if self.own_frame:
            kinds += [("min", lambda: self.chrome.minimise(self.root)), ("max", self.frame.toggle), ("close", self.close)]
        for kind, cmd in kinds:
            def draw(w, h, state, kind=kind):
                from PIL import Image
                img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                if state in ("hover", "down"):
                    img = look.hover_back(w, h, self.S, red=kind == "close")
                g = look.glyph(kind, px(16) if kind == "gear" else px(18),
                               "#ffffff" if state in ("hover", "down") else "#a9adc2")
                img.alpha_composite(g, ((w - g.width) // 2, (h - g.height) // 2))
                return img
            self.bar_buttons.append(Hot(self, draw, cmd, tags=("bar",)))

    def _place_bar(self, w: int) -> None:
        bw, bh = self.px(44), self.px(34)
        x = w - self.px(10) - bw * len(self.bar_buttons) - self.px(2) * (len(self.bar_buttons) - 1)
        for b in self.bar_buttons:
            b.place(x, (self.BAR - bh) // 2, bw, bh)
            x += bw + self.px(2)
        self.canvas.tag_raise("bar")

    def _motion(self, e) -> None:
        """Remember what part of the window the mouse is on: the title bar (drag to move) or an edge (resize)."""
        w, h = self.size()
        edge = self.px(6)
        zone = ""
        if self.own_frame and not self.frame.maximised and not self.over_hot:
            right, bottom, left = e.x >= w - edge, e.y >= h - edge, e.x < edge
            zone = ("corner" if right and bottom else "right" if right else "bottom" if bottom else
                    "left" if left else "")
        if not zone and e.y < self.BAR and not self.over_hot:
            zone = "bar"
        if zone != self.zone:
            self.zone = zone
            cur = {"corner": ("size_nw_se", "bottom_right_corner"), "right": ("size_we", "sb_h_double_arrow"),
                   "left": ("size_we", "sb_h_double_arrow"), "bottom": ("size_ns", "sb_v_double_arrow")}.get(zone)
            if not self.over_hot:
                self.canvas.configure(cursor=(cur[0] if WINDOWS else cur[1]) if cur else "")

    def _bind_frame(self) -> None:
        if not self.own_frame:
            return
        ch, c = self.chrome, self.canvas
        free = lambda part: (lambda: self.zone == part and not self.frame.maximised)  # noqa: E731
        ch.bind_drag(c, self.root, ch.CAPTION, enabled=free("bar"))
        ch.bind_drag(c, self.root, ch.RIGHT, enabled=free("right"))
        ch.bind_drag(c, self.root, ch.BOTTOM, enabled=free("bottom"))
        ch.bind_drag(c, self.root, ch.BOTTOMRIGHT, enabled=free("corner"))
        ch.bind_drag(c, self.root, ch.LEFT, enabled=free("left"))
        c.bind("<Double-Button-1>", lambda e: self.frame.toggle() if e.y < self.BAR and not self.over_hot else None,
               add="+")

    def _configured(self, _=None) -> None:
        if self.relayout_job:
            self.root.after_cancel(self.relayout_job)
        self.relayout_job = self.root.after(40, self.relayout)

    def relayout(self) -> None:
        self.relayout_job = None
        if not self.ready():
            return
        w, h = self.size()
        self.backdrop(self.screen.mood if self.screen else "home")
        self._place_bar(w)
        if self.screen:
            self.screen.layout(w, h)
        self.canvas.tag_raise("bar")
        self.canvas.tag_raise("toast")

    def show(self, screen, animate: bool = True) -> None:
        """Move to another screen: the new one rises gently into place."""
        if self.screen:
            self.screen.teardown()
        self.canvas.delete("scr")
        self.over_hot = False
        self.canvas.configure(cursor="")
        self.screen = screen
        screen.build()
        if not self.ready():   # laid out when the window gets its size
            return
        w, h = self.size()
        self.backdrop(screen.mood)
        self._place_bar(w)
        screen.layout(w, h)
        self.canvas.tag_raise("bar")
        if animate:
            lift = self.px(16)
            self.canvas.move("scr", 0, lift)
            self._rise(lift, 0)

    def _rise(self, lift: int, i: int, n: int = 9) -> None:
        u0, u1 = i / n, (i + 1) / n
        ease = lambda u: 1 - (1 - u) ** 3  # noqa: E731
        step = round(lift * (ease(u1) - ease(u0)))
        self.canvas.move("scr", 0, -step)
        if i + 1 < n:
            self.root.after(14, self._rise, lift, i + 1, n)
        else:
            self.relayout()

    # -------------------------------------------------------------- drag and drop
    def _bind_drop(self) -> None:
        if not hasattr(self.root, "drop_target_register"):
            return
        try:
            from tkinterdnd2 import DND_FILES
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<DropEnter>>", lambda e: (self.screen.drag(True), e.action)[1])
            self.root.dnd_bind("<<DropLeave>>", lambda e: (self.screen.drag(False), e.action)[1])
            self.root.dnd_bind("<<Drop>>", self._dropped)
        except Exception:
            pass

    def _dropped(self, event):
        self.screen.drag(False)
        files = [f for f in self.root.tk.splitlist(event.data) if f]
        if files:
            self.screen.dropped(files)
        return event.action

    def shade(self, change: int, win=None) -> None:
        """Dim the window while one of its pop-ups is open (a click on the dim brings the pop-up forward)."""
        self.shades = max(0, getattr(self, "shades", 0) + change)
        c = self.canvas
        if self.shades and not c.find_withtag("shade"):
            from PIL import Image
            w, h = self.size()
            self.keep["shade"] = self.ImageTk.PhotoImage(Image.new("RGBA", (max(1, w), max(1, h)), (3, 4, 8, 150)))
            c.create_image(0, 0, anchor="nw", image=self.keep["shade"], tags=("shade",))
            c.tag_bind("shade", "<Button-1>", lambda e: self.chrome.activate(win) if win is not None else None)
        if self.shades:
            c.tag_raise("shade")
        else:
            c.delete("shade")

    # -------------------------------------------------------------- toast
    def toast(self, message: str, tone: str = "good", ms: int = 2800) -> None:
        """A small message that rises at the foot of the window for a moment."""
        c, px = self.canvas, self.px
        c.delete("toast")
        w, h = self.size()
        tw = self.fonts["body"].measure(message) + px(56)
        th = px(42)
        x, y = (w - tw) // 2, h - px(28) - th // 2
        self.image(x, y, "toast", self.look.toast(tw, th, self.S, tone), tags=("toast",))
        self.text(x + px(36), y + th // 2, message, "body", self.look.INK,
                  anchor="w", tags=("toast",))
        c.move("toast", 0, px(14))
        for i in range(7):
            self.root.after(16 * i, lambda: c.move("toast", 0, -px(2)))
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast_job = self.root.after(ms, lambda: c.delete("toast"))

    # -------------------------------------------------------------- the engine in its own process
    def start(self, film: str, title: str, music: str | None, cuts: tuple) -> None:
        import multiprocessing as mp
        out = Path(self.settings.get("outdir") or default_outdir())
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self.error(f"Cutline can't use the folder for trailers ({out}). Choose another one in Settings.",
                       traceback.format_exception_only(type(e), e)[-1])
            return
        ctx = mp.get_context("spawn")
        q, stop = ctx.Queue(), ctx.Event()
        env = {"ANTHROPIC_API_KEY": self.key, "TOOLKIT_ENGINE": "claude" if self.key else ""}
        opts = {"title": title, "music": music, "cuts": list(cuts),
                "credit": str(self.settings.get("credit") or "").strip() or None,
                "cards": card_words(self.settings, film) or None, "masters": bool(self.settings.get("masters"))}
        # not a daemon: the engine may start helpers of its own; the window stops it when it closes
        proc = ctx.Process(target=_child, args=(film, str(out), opts, env, q, stop), daemon=False)
        self.run = {"proc": proc, "q": q, "stop": stop, "t0": time.time(), "film": film, "title": title,
                    "music": music, "cuts": cuts, "lines": [], "over": False}
        self.working.reset(title)
        self.show(self.working)
        proc.start()

    def _pump(self) -> None:
        r = self.run
        q = r.get("q")
        if q is not None and not r.get("over"):
            try:
                for _ in range(200):
                    msg = q.get_nowait()
                    kind = msg[0]
                    if kind == "progress":
                        r["lines"].append(time.strftime("%H:%M:%S  ") + f"[{msg[1]}] {msg[2]:.0%}  {msg[3]}")
                        self.working.progress(*msg[1:])
                    elif kind == "note":
                        r["lines"].append(msg[1])
                    elif kind == "done":
                        self._finish(msg[1])
                        break
                    elif kind == "error":
                        self._failed(msg[1], msg[2])
                        break
                    elif kind == "stopped":
                        r["over"] = True
                        break
            except queue.Empty:
                pass
            except (EOFError, OSError):
                pass
            proc = r.get("proc")
            if not r.get("over") and proc is not None and not proc.is_alive() and q.empty():
                code = proc.exitcode
                if code not in (0, None):
                    self._failed("The engine stopped unexpectedly. Try again; if it happens again, send the error "
                                 "details to support.", f"The engine's process ended with exit code {code}.")
        self.root.after(80, self._pump)

    def _end_process(self, grace: float = 4.0) -> None:
        proc = self.run.get("proc")
        stop = self.run.get("stop")
        if stop is not None:
            stop.set()
        if proc is None:
            return

        def finish():
            try:
                if proc.is_alive():
                    proc.terminate()
                proc.join(2)
            except Exception:
                pass
        if grace <= 0:
            finish()
        else:
            self.root.after(int(grace * 1000), finish)

    def _finish(self, result: dict) -> None:
        r = self.run
        r["over"] = True
        r["seconds"] = time.time() - r["t0"]
        self._end_process(grace=3)
        self._write_log(result)
        self.working.complete()
        self.root.after(650, lambda: (self.done.load(result, r), self.show(self.done), self._notify()))

    def _failed(self, message: str, details: str) -> None:
        r = self.run
        r["over"] = True
        self._end_process(grace=1)
        try:
            home().mkdir(parents=True, exist_ok=True)
            (home() / "last_error.txt").write_text(details + "\n\n" + "\n".join(r.get("lines", [])), encoding="utf-8")
        except OSError:
            pass
        self.working.fail()
        self.root.after(300, lambda: (self.error(message, details), self.show(self.home)))

    def cancel_run(self) -> None:
        self.run["over"] = True
        self._end_process(grace=4)
        self.show(self.home)
        self.toast("Stopped. Nothing was kept from that run.", "warn")

    def _write_log(self, result: dict) -> None:
        try:
            p = Path(result["folder"]) / "working files" / "Activity log.txt"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("\n".join(self.run.get("lines", [])) + "\n", encoding="utf-8")
        except (OSError, KeyError, TypeError):
            pass

    def _notify(self) -> None:
        try:
            self.root.bell()
            if WINDOWS and not self.chrome.is_active(self.root):
                import ctypes
                ctypes.windll.user32.FlashWindow(ctypes.windll.user32.GetParent(self.root.winfo_id()), True)
        except Exception:
            pass

    def busy(self) -> bool:
        return bool(self.run.get("proc")) and not self.run.get("over")

    def close(self) -> None:
        if self.busy() and not self.ask("Stop making the trailers and close Cutline?",
                                        "Nothing from this run is kept.", "Stop and close", "Keep going"):
            return
        if self.run.get("proc") is not None:
            self._end_process(grace=0)
        self.settings["geometry"] = self.frame.geometry() if self.own_frame else self.root.geometry()
        self.settings["zoomed"] = self.frame.maximised if self.own_frame else False
        save_settings(self.settings)
        self.root.destroy()

    # -------------------------------------------------------------- the app's own pop-ups
    def ask(self, title: str, message: str = "", yes: str = "Yes", no: str = "No", tone: str = "normal") -> bool:
        """A question with two buttons, in the app's own style. Enter = yes, Esc = no."""
        answer = {"yes": False}
        d = Dialog(self, title, width=self.px(470), tone=tone)
        if message:
            d.text(message)
        d.space(self.px(10))

        def done(v: bool):
            answer["yes"] = v
            d.close()
        d.buttons([(no, "glass", lambda: done(False))] if no else [] + [], end=[(yes, "hot", lambda: done(True))])
        d.win.bind("<Return>", lambda e: done(True))
        d.show(modal=True)
        return answer["yes"]

    def tell(self, title: str, message: str = "", tone: str = "normal") -> None:
        self.ask(title, message, "OK", "", tone)

    def error(self, message: str, details: str = "") -> None:
        """Something went wrong: plain English up top, the technical part tucked under Details."""
        d = Dialog(self, "That didn't work", width=self.px(520), tone="bad")
        d.text(message, fill=self.look.SOFT)
        if details:
            d.space(self.px(6))
            d.details(details)
        d.space(self.px(10))

        def copy():
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(details or message)
                self.toast("Copied the details", "info")
            except Exception:
                pass
        d.buttons([("Copy details", "glass", copy)] if details else [], end=[("OK", "hot", d.close)])
        d.win.bind("<Return>", lambda e: d.close())
        d.show(modal=False)

    def settings_dialog(self, note: str = "", ok: bool | None = None) -> None:
        look, px = self.look, self.px
        two = self.root.winfo_screenwidth() >= px(960)     # side by side, so it fits a laptop's screen
        d = Dialog(self, "Settings", width=px(900) if two else px(540))
        d.space(px(8))

        def about():
            d.space(px(22))
            d.label("About")
            version = app_version()
            d.text(f"{APP_NAME} {'(development copy)' if version == 'dev' else version}. Makes trailers on your "
                   "computer and never uploads your film. With Claude connected, it sends Claude text about the film "
                   "to get sharper picks.", fill=look.DIM, font="small")
        if two:
            d.columns(2)
        d.label("Thinking")
        connected = bool(self.key)
        if self.demo_reason:
            head, colour = "Preview engine (demo)", "#ffb02e"
            why = ("The real engine isn't in this copy yet, so Cutline shows what it will do with a stand-in. "
                   f"({self.demo_reason[:110]})")
        elif connected:
            where = (("your Mac's Keychain" if MAC else "Windows Credential Manager")
                     if self.keystore.secure_store_available() else "this computer")
            head, colour = "Claude is connected", "#3ecf8e"
            why = f"Claude helps choose the moments and lines, using the API credit on your Claude account. The key is kept in {where}."
        else:
            head, colour = "Cutline is thinking on its own", "#9aa0b4"
            why = ("It needs no account. Connect Claude for sharper picks: it uses the API credit on your Claude "
                   "account, and you only do it once.")
        d.status_line(head, colour)
        d.space(px(2))
        d.text(why, font="small", fill=look.DIM)
        d.space(px(12))
        row_y = d.reserve(px(42))
        msg_y = d.reserve(px(4))
        msg = self.text(d.left, msg_y + px(6), note, "small", "#3ecf8e" if ok else "#ff8a8a" if ok is False else look.DIM,
                        width=d.right - d.left, tags=("dlg",), canvas=d.c)
        d.space(px(30) if note or not connected else px(10))

        def say(text: str, good: bool | None = None):
            if d.alive():
                d.c.itemconfigure(msg, text=text, fill="#3ecf8e" if good else "#ff8a8a" if good is False else look.DIM)

        def again(text: str, good: bool | None):
            d.close()
            self.settings_dialog(text, good)

        def paste():
            try:
                k = self.root.clipboard_get().strip()
            except Exception:
                k = ""
            if not self.keystore.looks_like_key(k):
                say("Copy the key on your Claude key page first (it starts with sk-ant-), then press this again.", False)
                return
            say("Checking the key with Claude…")

            def check():
                try:
                    import anthropic
                    anthropic.Anthropic(api_key=k).models.list(limit=1)
                    good, err = True, ""
                except ImportError:
                    good, err = True, ""
                except Exception as e:
                    good, err = False, friendly_error(e)
                self.root.after(0, lambda: done(good, err))

            def done(good: bool, err: str):
                if not good:
                    say(err, False)
                    return
                self.key = k
                self.keystore.save_key(self.settings, k)
                save_settings(self.settings)
                self._apply_key()
                self.screen.engine_changed()
                if d.alive():
                    again("Connected. Cutline thinks with Claude from the next film.", True)
            threading.Thread(target=check, daemon=True).start()

        def disconnect():
            self.key = ""
            self.keystore.save_key(self.settings, "")
            save_settings(self.settings)
            self._apply_key()
            self.screen.engine_changed()
            again("Disconnected. The key was removed from this computer.", None)
        if connected:
            d.button("Disconnect", "glass", disconnect, px(150), row_y)
        else:
            d.button("Get my key", "glass", lambda: __import__("webbrowser").open(
                "https://platform.claude.com/keys/api-keys"), px(150), row_y)
            d.button("Paste key and connect", "hot", paste, px(230), row_y, x=d.left + px(162))
        d.space(px(8))
        d.label("Save trailers in")
        out_text = d.text(self.cut_text(str(self.settings.get("outdir") or default_outdir()), "body",
                                        d.right - d.left), fill=look.INK, font="body")
        d.space(px(8))
        out_y = d.reserve(px(42))

        def change():
            from tkinter import filedialog
            p = filedialog.askdirectory(parent=d.win, title="Where should the trailers go?",
                                        initialdir=str(self.settings.get("outdir") or default_outdir()))
            if p:
                self.settings["outdir"] = p
                save_settings(self.settings)
                d.c.itemconfigure(out_text, text=self.cut_text(p, "body", col_w))
        col_w = d.right - d.left
        d.button("Change…", "glass", change, px(130), out_y)
        if two:                 # About closes the left column; the right one holds what shapes the trailers
            about()
            d.column(1)
        else:
            d.space(px(22))
        d.label("Last card of the trailer")
        d.text("Optional: a credit, or a line such as \u201cIn cinemas this spring\u201d. Left empty, the trailer "
               "ends on the title.", fill=look.DIM, font="small")
        d.space(px(10))
        credit = d.entry("For example: A film by Sam Lee", str(self.settings.get("credit") or ""))

        def keep_credit(_=None):
            self.settings["credit"] = credit.get().strip()[:120]
            save_settings(self.settings)
        credit.bind("<KeyRelease>", keep_credit, add="+")
        credit.bind("<FocusOut>", keep_credit, add="+")
        d.space(px(22))
        d.label("Delivery masters")
        d.text("For distributors and Apple TV: the trailer and teaser also as Apple ProRes 422 HQ files, with and "
               "without the title cards (the textless version). Large files, about 1 GB a minute.",
               fill=look.DIM, font="small")
        d.space(px(10))
        mast_y = d.reserve(px(42))
        mast = {"on": bool(self.settings.get("masters"))}
        glow = px(9)

        def flip():
            mast["on"] = not mast["on"]
            self.settings["masters"] = mast["on"]
            save_settings(self.settings)
            mast_btn.refresh()
        mast_btn = Hot(self, lambda w_, h_, st: look.button(
            w_, h_, "On: make them" if mast["on"] else "Off", self.S, st, "hot" if mast["on"] else "glass", size=14,
            icon="check" if mast["on"] else None, pad=glow), flip, canvas=d.c, tags=("dlg",))
        mast_btn.place(d.left - glow, mast_y - glow, px(170) + 2 * glow, px(42) + 2 * glow)
        film = self.home.film
        if film:            # words for this film's title cards (a tagline), kept with the film
            d.space(px(22))
            d.label("Title card words")
            d.text(f"Optional, for {self.cut_text(Path(film).name, 'small', px(300))}: your own words for the cards, "
                   "such as \u201cOne village / one llama\u201d (a / splits them over two cards). Left empty, Cutline "
                   "takes them from the film's own lines.", fill=look.DIM, font="small")
            d.space(px(10))
            words = d.entry("For example: The world has changed / so must we", card_words(self.settings, film))

            def keep_words(_=None):
                mine = dict(self.settings.get("card_words") or {})
                mine[film] = words.get().strip()[:120]
                self.settings["card_words"] = {k: v for k, v in mine.items() if v}
                save_settings(self.settings)
            words.bind("<KeyRelease>", keep_words, add="+")
            words.bind("<FocusOut>", keep_words, add="+")
        if two:
            d.end_columns()
        else:
            about()
        d.space(px(14))
        d.buttons([], end=[("Done", "hot", d.close)])
        d.show(modal=False)

    def checks_dialog(self, checks: dict) -> None:
        look, px = self.look, self.px
        items = checks.get("items") or []
        ok = checks.get("passed", all(i.get("ok") for i in items))
        groups = group_checks(items)
        two = len(groups) > 6                      # a real run checks every cut many ways: two columns, one row each
        width = px(820) if two else px(520)
        d = Dialog(self, "Every cut was checked" if ok else "Worth a look", width=width, tone="good" if ok else "warn")
        if two:
            n = len(items)
            d.text(f"{n} checks on {len({i.get('name', '').partition(': ')[0] for i in items})} cuts, "
                   "grouped by what was checked." if ok else "Most checks passed. These need a look:",
                   fill=look.DIM, font="small")
            d.space(px(10))
        col_w = (d.width - 2 * d.pad - px(24)) // 2 if two else d.width - 2 * d.pad
        row_h = px(58)
        rows = (len(groups) + 1) // 2 if two else len(groups)
        top = d.y
        for k, g in enumerate(groups):
            col, row = (k % 2, k // 2) if two else (0, k)
            x = d.pad + col * (col_w + px(24))
            if two:
                y = top + row * row_h
            else:
                y = d.reserve(px(4))
            medal = look.stage_medal("check", px(34), "done" if g["ok"] else "fail", self.S)
            self.image(x - px(6), y, f"chk{next(_ids)}", medal, tags=("dlg",), canvas=d.c)
            if two:
                self.text(x + px(36), y, self.cut_text(g["name"], "h3", col_w - px(40)), "h3", look.INK,
                          tags=("dlg",), canvas=d.c)
                self.text(x + px(36), y + px(22), self.cut_text(g["note"], "small", col_w - px(40)), "small",
                          look.DIM if g["ok"] else look.WARN, tags=("dlg",), canvas=d.c)
            else:
                d.text(g["name"], font="h3", fill=look.INK, x=x + px(36))
                d.text(g["note"], font="small", fill=look.DIM if g["ok"] else look.WARN, x=x + px(36))
                d.space(px(8))
        if two:
            d.y = top + rows * row_h
            for it in items:     # what failed, in full, under the grid
                if not it.get("ok"):
                    d.text(f"{it.get('name', '')}: {it.get('note', '')}", font="small", fill=look.WARN)
        d.space(px(6))
        d.buttons([], end=[("OK", "hot", d.close)])
        d.show(modal=False)

    def not_quite_dialog(self, cut: dict, then) -> None:
        look, px = self.look, self.px
        d = Dialog(self, f"What wasn't right with the {cut.get('label', 'cut').lower()}?", width=px(540))
        d.text("Cutline remembers this and leans the other way on the next film.", fill=look.DIM, font="small")
        d.space(px(12))
        picked: set[str] = set()
        chips: dict = {}
        gap, ch = px(8), px(38)
        room = d.width - 2 * d.pad
        rows: list[list[tuple[str, int]]] = [[]]
        for name in NOT_QUITE:
            cw = self.fonts["small"].measure(name) + px(40)
            used = sum(w_ for _, w_ in rows[-1]) + gap * len(rows[-1])
            if rows[-1] and used + cw > room:
                rows.append([])
            rows[-1].append((name, cw))
        for row in rows:
            y = d.reserve(ch + gap)
            spare = (room - sum(w_ for _, w_ in row) - gap * (len(row) - 1)) // max(1, len(row))
            x = d.pad
            for name, cw in row:
                cw += spare

                def draw(w, h, state, name=name):
                    return look.button(w, h, name, self.S, state, "hot" if name in picked else "glass", size=12.5,
                                       pad=0, radius=99)

                def flip(name=name):
                    picked.symmetric_difference_update({name})
                    chips[name].refresh()
                chips[name] = Hot(self, draw, flip, canvas=d.c, tags=("dlg",))
                chips[name].place(x, y, cw, ch)
                x += cw + gap
        d.space(px(8))
        entry = d.entry("Anything else? (optional)")
        d.space(px(16))

        def send():
            note = "; ".join([n for n in NOT_QUITE if n in picked] + ([entry.get().strip()] if entry.get().strip() else []))
            d.close()
            then(note or None)
        d.buttons([("Cancel", "glass", d.close)], end=[("Send", "hot", send)])
        d.win.bind("<Return>", lambda e: send())
        d.show(modal=False)
        entry.focus_set()


class Dialog:
    """One of the app's own pop-ups: a borderless dark card with the brand hairline, centred on the window.
    Content is stacked top to bottom (text, labels, rows, buttons); show() sizes it to fit."""

    def __init__(self, app: App, title: str, width: int = 480, tone: str = "normal"):
        tk = app.tk
        self.app, self.width, self.tone = app, int(width), tone
        self.pad = app.px(30)
        self.left, self.right = self.pad, self.width - self.pad     # the column being filled (all of it unless split)
        self.win = tk.Toplevel(app.root, bg="#0c0d14")
        self.win.withdraw()
        self.win.title(title)
        self.win.resizable(False, False)
        if app.own_frame:
            app.chrome.frameless_dialog(self.win)
        else:
            self.win.transient(app.root)
        self.c = tk.Canvas(self.win, width=self.width, height=200, bg="#0c0d14", highlightthickness=0, bd=0)
        self.c.pack(fill="both", expand=True)
        self.c.create_image(0, 0, anchor="nw", tags=("dback",))
        self.y = app.px(26)
        t = app.text(self.pad, self.y, title, "h2", "#f4f4f8", width=self.width - 2 * self.pad - app.px(40),
                     tags=("dlg",), canvas=self.c)
        self.y = self.c.bbox(t)[3] + app.px(12)
        self.over = False
        close = Hot(app, lambda w, h, st: self._close_pic(w, h, st), self.close, canvas=self.c, tags=("dlg",))
        close.place(self.width - app.px(46), app.px(14), app.px(32), app.px(32))
        self.win.bind("<Escape>", lambda e: self.close())
        app.chrome.bind_drag(self.c, self.win, enabled=lambda: not app.over_hot)

    def _close_pic(self, w, h, state):
        from PIL import Image
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        if state in ("hover", "down"):
            img = self.app.look.hover_back(w, h, self.app.S)
        g = self.app.look.glyph("close", self.app.px(16), "#ffffff" if state != "normal" else "#9aa0b4")
        img.alpha_composite(g, ((w - g.width) // 2, (h - g.height) // 2))
        return img

    def alive(self) -> bool:
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def text(self, text: str, font: str = "body", fill: str | None = None, x: int | None = None):
        x = self.left if x is None else x
        t = self.app.text(x, self.y, text, font, fill or self.app.look.SOFT, width=self.right - x,
                          tags=("dlg",), canvas=self.c)
        self.c.itemconfigure(t, state="normal")
        box = self.c.bbox(t)
        self.y = (box[3] if box and text else self.y) + self.app.px(4)
        return t

    def label(self, text: str) -> None:
        img = self.app.look.eyebrow(text, self.app.S, colours=("#8f94aa", "#8f94aa"), size=11)
        self.app.image(self.left, self.y, f"lab{next(_ids)}", img, tags=("dlg",), canvas=self.c)
        self.y += img.height + self.app.px(10)

    def status_line(self, text: str, colour: str) -> None:
        """A line of text with a coloured dot before it."""
        px = self.app.px
        y = self.y + px(10)
        self.c.create_oval(self.left, y - px(4), self.left + px(8), y + px(4), width=0, fill=colour, tags=("dlg",))
        self.app.text(self.left + px(18), y, text, "h3", "#f4f4f8", anchor="w", tags=("dlg",), canvas=self.c)
        self.y += px(24)

    def space(self, n: int) -> None:
        self.y += n

    def reserve(self, h: int) -> int:
        y = self.y
        self.y += h
        return y

    def columns(self, n: int = 2) -> None:
        """Fill the dialog in n columns side by side from here: column(k) moves to the next one, end_columns()
        goes on below the longest."""
        gap = self.app.px(44)
        self._cols = {"top": self.y, "bottoms": [], "gap": gap, "w": (self.width - 2 * self.pad - gap * (n - 1)) // n}
        self.column(0)

    def column(self, k: int) -> None:
        c = self._cols
        if k:
            c["bottoms"].append(self.y)
        self.left = self.pad + k * (c["w"] + c["gap"])
        self.right = self.left + c["w"]
        self.y = c["top"]

    def end_columns(self) -> None:
        c = self._cols
        c["bottoms"].append(self.y)
        self.y = max(c["bottoms"])
        self.left, self.right = self.pad, self.width - self.pad

    def button(self, text: str, kind: str, command, w: int, y: int, x: int | None = None, h: int | None = None) -> Hot:
        """A button whose visible face is w x h at (x, y); a glowing one gets room for its glow around that."""
        app = self.app
        h = h or app.px(42)
        pad = app.px(9) if kind == "hot" else 0
        b = Hot(app, lambda w_, h_, st: app.look.button(w_, h_, text, app.S, st, kind, size=14, pad=pad), command,
                canvas=self.c, tags=("dlg",))
        xx = self.left if x is None else x
        b.place(xx - pad, y - pad, w + 2 * pad, h + 2 * pad)
        return b

    def buttons(self, start: list, end: list) -> None:
        """A row of buttons: `start` on the left, `end` on the right (the main one last)."""
        app = self.app
        y = self.reserve(app.px(50))
        x = self.pad
        for text, kind, cmd in start:
            w = app.fonts["h3"].measure(text) + app.px(44)
            self.button(text, kind, cmd, w, y, x=x)
            x += w + app.px(8)
        x = self.width - self.pad
        for text, kind, cmd in reversed(end):
            w = max(app.px(110), app.fonts["h3"].measure(text) + app.px(52))
            x -= w
            self.button(text, kind, cmd, w, y, x=x)
            x -= app.px(10)

    def entry(self, placeholder: str = "", value: str = ""):
        app, tk = self.app, self.app.tk
        h = app.px(48)
        y = self.reserve(h)
        w = self.right - self.left
        holder = {}

        def paint(focus: bool):
            holder["pic"] = app.ImageTk.PhotoImage(app.look.field(w + app.px(8), h + app.px(8), app.S, focus))
            self.c.itemconfigure(back, image=holder["pic"])
        back = self.c.create_image(self.left - app.px(4), y - app.px(4), anchor="nw", tags=("dlg",))
        e = tk.Entry(self.c, bg=app.look.FIELD, fg="#f4f4f8", insertbackground="#f4f4f8", relief="flat", bd=0,
                     highlightthickness=0, font=app.F["field"], disabledbackground=app.look.FIELD)
        self.c.create_window(self.left + app.px(14), y + h // 2, anchor="w", window=e, width=w - app.px(28),
                             tags=("dlg",))
        e.bind("<FocusIn>", lambda ev: paint(True))
        e.bind("<FocusOut>", lambda ev: paint(False))
        if value:
            e.insert(0, value)
        if placeholder:
            _hint(app, e, placeholder)
        paint(False)
        self.keep_entry = holder
        return e

    def details(self, text: str) -> None:
        """'Show details': a line that unfolds the technical text in a quiet box."""
        app, tk = self.app, self.app.tk
        px = app.px
        y = self.reserve(px(26))
        link = app.text(self.pad, y, "Show details  ›", "small", "#9aa0b4", tags=("dlg",), canvas=self.c)
        self.c.itemconfigure(link, state="normal")
        box = tk.Text(self.c, height=8, wrap="word", bg="#07080c", fg="#b9bccb", relief="flat", bd=0,
                      highlightthickness=1, highlightbackground="#2c2f42", font=("Consolas" if WINDOWS else "DejaVu Sans Mono",
                                                                                  -px(11)), padx=px(10), pady=px(8))
        box.insert("1.0", text.strip())
        box.configure(state="disabled")
        holder = {"open": False, "item": None}
        start_y = self.y

        def toggle(_=None):
            holder["open"] = not holder["open"]
            self.c.itemconfigure(link, text="Hide details  ⌄" if holder["open"] else "Show details  ›")
            dy = px(160)
            if holder["open"]:
                holder["item"] = self.c.create_window(self.pad, start_y, anchor="nw", window=box,
                                                      width=self.width - 2 * self.pad, height=dy - px(12), tags=("dlg",))
                self.c.move("below", 0, dy)
                self._resize(self.height + dy)
            else:
                if holder["item"]:
                    self.c.delete(holder["item"])
                self.c.move("below", 0, -dy)
                self._resize(self.height - dy)
        self.c.tag_bind(link, "<Button-1>", toggle)
        self.c.tag_bind(link, "<Enter>", lambda e: (self.c.itemconfigure(link, fill="#f4f4f8"), self.c.configure(cursor="hand2")))
        self.c.tag_bind(link, "<Leave>", lambda e: (self.c.itemconfigure(link, fill="#9aa0b4"), self.c.configure(cursor="")))
        self.below_from = max(self.c.find_all() or (0,))

    def _resize(self, h: int) -> None:
        self.height = h
        self.c.configure(height=h)
        self._paint_back()
        self.win.geometry(f"{self.width}x{h}")

    def _paint_back(self) -> None:
        self.back = self.app.ImageTk.PhotoImage(self.app.look.dialog_back(self.width, self.height, self.app.S, self.tone))
        self.c.itemconfigure("dback", image=self.back)
        self.c.tag_lower("dback")

    def show(self, modal: bool = True) -> None:
        app = self.app
        if getattr(self, "below_from", None) is not None:   # what comes after the details line moves when it opens
            for item in self.c.find_all():
                if item > self.below_from:
                    self.c.addtag_withtag("below", item)
        self.height = self.y + app.px(16)
        self.c.configure(height=self.height)
        self._paint_back()
        root = app.root
        root.update_idletasks()
        x = root.winfo_rootx() + (root.winfo_width() - self.width) // 2
        y = root.winfo_rooty() + max(app.px(40), (root.winfo_height() - self.height) // 3)
        self.win.geometry(f"{self.width}x{self.height}+{max(0, x)}+{max(0, y)}")
        try:
            self.win.attributes("-alpha", 0.0)
        except Exception:
            pass
        app.shade(+1, self.win)
        self.shaded = True
        self.win.bind("<Destroy>", self._gone, add="+")
        self.win.deiconify()
        self.win.lift()
        app.chrome.move_to(self.win, max(0, x), max(0, y))
        _fade(self.win, 0.0, 1.0, 140)
        app.chrome.round_corners(self.win)
        app.chrome.activate(self.win)
        app.over_hot = False
        if os.environ.get("CUTLINE_TOUR"):
            print(f"CUTLINE_TOUR dialog x={self.win.winfo_rootx()} y={self.win.winfo_rooty()} w={self.width} "
                  f"h={self.height}", flush=True)
        try:
            self.win.grab_set()
        except Exception:
            pass
        if modal:
            root.wait_window(self.win)

    def _gone(self, e) -> None:
        if e.widget is self.win and getattr(self, "shaded", False):
            self.shaded = False
            self.app.shade(-1)

    def close(self) -> None:
        try:
            self.win.grab_release()
            self.win.destroy()
        except Exception:
            pass
        self.app.over_hot = False


def _fade(win, a0: float, a1: float, ms: int = 160) -> None:
    """Fade a window in (where the system can; otherwise it simply appears)."""
    steps = max(1, ms // 16)

    def go(i=0):
        try:
            if not win.winfo_exists():
                return
            win.attributes("-alpha", a0 + (a1 - a0) * (i / steps))
        except Exception:
            return
        if i < steps:
            win.after(16, go, i + 1)
    go()


# ------------------------------------------------------------------ the screens

class Screen:
    mood = "home"

    def __init__(self, app: App):
        self.app = app

    def build(self) -> None: ...
    def layout(self, w: int, h: int) -> None: ...
    def teardown(self) -> None: ...
    def drag(self, on: bool) -> None: ...

    def dropped(self, files: list[str]) -> None:
        self.app.toast("Wait for this film to finish first.", "warn")

    def engine_changed(self) -> None:
        self.footer_engine()

    def margins(self, w: int) -> tuple[int, int, float]:
        """Left margin, content width and how much bigger type gets on a big window."""
        px = self.app.px
        m = max(px(48), (w - px(1400)) // 2)
        return m, w - 2 * m, max(1.0, min(1.25, w / px(1180)))

    def footer(self, w: int, h: int) -> None:
        """The quiet line at the foot of every screen: privacy on the left, the engine on the right."""
        app, px, look = self.app, self.app.px, self.app.look
        m, cw, _ = self.margins(w)
        c = app.canvas
        c.delete("foot")
        y = h - px(24)
        app.image(m, y, "lock", look.glyph("lock", px(12), "#6f748a"), anchor="w", tags=("scr", "foot"))
        app.text(m + px(20), y, "Works on your computer. Nothing is uploaded.", "tiny", "#7d8297", anchor="w",
                 tags=("scr", "foot"))
        self.foot_y, self.foot_right = y, w - m
        self.footer_engine()

    def footer_engine(self) -> None:
        app, px = self.app, self.app.px
        c = app.canvas
        c.delete("foot_eng")
        if not hasattr(self, "foot_y"):
            return
        label = app.engine_label()
        colour = "#ffb02e" if app.demo_reason else "#3ecf8e" if app.key else "#9aa0b4"
        t = app.text(self.foot_right, self.foot_y, label, "tiny", "#9aa0b4", anchor="e", tags=("scr", "foot", "foot_eng"))
        x0 = c.bbox(t)[0] - px(14)
        c.create_oval(x0, self.foot_y - px(3.5), x0 + px(7), self.foot_y + px(3.5), fill=colour, width=0,
                      tags=("scr", "foot", "foot_eng"))


def card_words(settings: dict, film: str | None) -> str:
    """The user's own title card words for this film (set in Settings), or ""."""
    return str((settings.get("card_words") or {}).get(film or "", "") or "").strip()


class HomeScreen(Screen):
    mood = "home"

    def __init__(self, app: App):
        super().__init__(app)
        tk = app.tk
        self.film: str | None = None
        self.info: dict = {}
        self.poster = None
        self.reading = False
        self.music_mode = "film"
        self.music: str | None = None
        saved = app.settings.get("cuts")
        self.cuts = set(saved) if isinstance(saved, list) and saved else {k for k, _, _ in CUTS}
        self.title_var = tk.StringVar()
        self.title_entry = tk.Entry(app.canvas, textvariable=self.title_var, bg=app.look.FIELD, fg="#f4f4f8",
                                    insertbackground="#f4f4f8", relief="flat", bd=0, highlightthickness=0,
                                    font=app.F["field"], disabledbackground=app.look.FIELD, insertwidth=app.px(2))
        self.title_entry.bind("<FocusIn>", lambda e: self._field(True))
        self.title_entry.bind("<FocusOut>", lambda e: self._field(False))
        self.title_entry.bind("<Return>", lambda e: self.make())
        _hint(app, self.title_entry, "The title on the cards", self.title_var)
        self.hot_zone = False
        self.phase = 0.0
        self.marching = False

    # ---- building
    def build(self) -> None:
        app, look = self.app, self.app.look
        self.zone = Hot(app, self._draw_zone, self.choose_film)
        self.zone.on_state = self._zone_hover
        self.change = Hot(app, lambda w, h, st: look.button(w, h, "Change film", app.S, st, "glass", size=12.5,
                                                              pad=app.px(2)), self.choose_film)
        self.options = [Hot(app, lambda w, h, st, k=k: self._draw_option(w, h, st, k), lambda k=k: self.set_music(k))
                        for k in ("film", "own")]
        self.chips = {k: Hot(app, lambda w, h, st, k=k: self._draw_chip(w, h, st, k), lambda k=k: self.flip(k))
                      for k, _, _ in CUTS}
        self.go = Hot(app, lambda w, h, st: look.button(w, h, "Make trailers", app.S * self.T, st, "hot", size=17,
                                                          icon="spark", pad=app.px(12)), self.make)
        self.T = 1.0
        self.entry_item = app.canvas.create_window(-4000, -4000, anchor="w", window=self.title_entry, tags=("scr",))

    def teardown(self) -> None:
        self.marching = False
        self.app.canvas.delete("home")

    def _field(self, focus: bool) -> None:
        if hasattr(self, "field_box"):
            x, y, w, h = self.field_box
            self.app.canvas.delete("field")
            self.app.image(x, y, "field", self.app.look.field(w, h, self.app.S, focus), tags=("scr", "home", "field"))
            self.app.canvas.tag_lower("field", self.entry_item)

    def _zone_state(self, st: str) -> str:
        if self.reading:
            return "busy"
        if self.poster is not None:
            return "full-hot" if (st != "normal" or self.hot_zone) else "full"
        return "hot" if (st != "normal" or self.hot_zone) else "idle"

    def _draw_zone(self, w, h, st):
        return self.app.look.drop_zone(w, h, self.app.S, self._zone_state(st), self.phase, self.poster)

    def _draw_option(self, w, h, st, k):
        look, app = self.app.look, self.app
        if k == "film":
            return look.option(w, h, "The film's own score", "Cutline finds the strongest music in the film",
                               app.S * self.T, self.music_mode == "film", st != "normal", pad=app.px(4))
        sub = Path(self.music).name if self.music else "A song or score file: MP3, WAV, M4A…"
        return look.option(w, h, "My own track", sub, app.S * self.T, self.music_mode == "own", st != "normal",
                           pad=app.px(4))

    def _draw_chip(self, w, h, st, k):
        label, sub = next((lbl, s) for kk, lbl, s in CUTS if kk == k)
        return self.app.look.chip(w, h, label, sub, self.app.S * self.T, k in self.cuts, st != "normal",
                                  pad=self.app.px(4))

    # ---- layout
    def layout(self, w: int, h: int) -> None:
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("home")
        m, cw, T = self.margins(w)
        self.T = T
        gap = px(44)
        lw = int((cw - gap) * (0.57 if cw >= px(1040) else 0.535))
        rw = cw - gap - lw
        lx, rx = m, m + lw + gap
        top, bottom = app.BAR + px(26), h - px(54)
        eb = look.eyebrow("Trailers from your film", app.S * T)
        hl = look.headline("Every film has\na trailer in it.", 46 * T, app.S, hot="a trailer in it.", max_width=lw)
        sub_text = ("Drop a finished film. Cutline watches every shot, listens to every line, finds the music and "
                    "cuts a teaser, a trailer and a phone cut, with title cards.")
        sub_font = self.app.fonts["body"]
        lines = max(1, -(-sub_font.measure(sub_text) // max(1, lw - px(40))))
        sub_h = lines * sub_font.metrics("linespace")
        fixed = eb.height + px(14) + hl.height + px(14) + sub_h + px(26)
        zone_h = max(px(220), min(int(lw * 9 / 16), bottom - top - fixed))
        panel_min = int(px(500) * T)
        total = max(fixed + zone_h, panel_min)
        y0 = top + max(0, (bottom - top - total) // 2)
        y = y0
        app.image(lx, y, "eb", eb, tags=("scr", "home"))
        y += eb.height + px(14)
        app.image(lx - px(2), y, "hl", hl, tags=("scr", "home"))
        y += hl.height + px(14)
        app.text(lx, y, sub_text, "body", look.SOFT, width=lw - px(40), tags=("scr", "home"))
        y += sub_h + px(26)
        self.zone_box = (lx, y, lw, zone_h)
        self.zone.place(*self.zone_box)
        self._zone_contents()
        # the panel on the right: title, music, cuts and the button
        py0, py1 = y0, max(y0 + panel_min, y + zone_h)
        app.image(rx, py0, "panel", look.panel(rw, py1 - py0, app.S), tags=("scr", "home", "panel"))
        c.tag_lower("panel", self.zone.item)
        c.tag_raise("panel", "back")
        p = int(px(26) * min(T, 1.15))
        ix, iw = rx + p, rw - 2 * p
        yy = py0 + p
        lab = lambda t: look.eyebrow(t, app.S, colours=("#8f94aa", "#8f94aa"), size=11)  # noqa: E731
        fh, oh, chh, bh = int(px(48) * T), int(px(62) * T), int(px(68) * T), int(px(80) * T)
        get = ("Each cut comes as a video, a poster frame and a timeline for Premiere or Resolve. "
               "The phone cut also comes captioned and as a 4:5 feed post.")
        gh = -(-self.app.fonts["small"].measure(get) // max(1, iw)) * self.app.fonts["small"].metrics("linespace")
        lab_h = lab("Title").height + px(8)
        natural = (2 * p + 3 * lab_h + fh + int(px(22) * T) + 2 * (oh + px(8)) + int(px(14) * T) + chh
                   + px(30) + gh + bh - px(12))
        extra = int(max(0, min((py1 - py0 - natural) / 3, px(34) * T)))   # a tall panel: air between sections
        for name, text in (("lab_t", "Title"),):
            img = lab(text)
            app.image(ix, yy, name, img, tags=("scr", "home"))
            yy += img.height + px(8)
        self.field_box = (ix - px(4), yy - px(4), iw + px(8), fh + px(8))
        self._field(app.root.focus_get() is self.title_entry)
        c.coords(self.entry_item, ix + px(14), yy + fh // 2)
        c.itemconfigure(self.entry_item, width=iw - px(28))
        c.tag_raise(self.entry_item)
        yy += fh + int(px(22) * T) + extra
        img = lab("Music")
        app.image(ix, yy, "lab_m", img, tags=("scr", "home"))
        yy += img.height + px(8)
        for o in self.options:
            o.place(ix - px(4), yy - px(4), iw + px(8), oh + px(8))
            yy += oh + px(8)
        yy += int(px(14) * T) + extra
        img = lab("Cuts")
        app.image(ix, yy, "lab_c", img, tags=("scr", "home"))
        yy += img.height + px(8)
        cgap = px(10)
        chw = (iw - 2 * cgap) // 3
        for i, (k, _, _) in enumerate(CUTS):
            self.chips[k].place(ix + i * (chw + cgap) - px(4), yy - px(4), chw + px(8), chh + px(8))
        yy += chh
        by = max(yy + px(18), py1 - p - bh + px(12))
        if by + px(12) - px(14) - gh > yy + px(14):
            app.text(ix, by + px(12) - px(14), get, "small", look.DIM, anchor="sw", width=iw, tags=("scr", "home"))
        self.go.place(ix - px(12), by, iw + px(24), bh)
        self.footer(w, h)

    def _zone_contents(self) -> None:
        """What sits on the drop area: the invitation, 'reading…', or the film's name and length."""
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("zone")
        x, y, w, h = self.zone_box
        T = self.T
        tags = ("scr", "home", "zone")
        if self.reading:
            app.text(x + w // 2, y + h // 2 - px(10), "Reading the film…", "h2", look.INK,
                     anchor="center", tags=tags)
            app.text(x + w // 2, y + h // 2 + px(18), app.cut_text(Path(self.film or "").name, "small", w - px(60)),
                     "small", look.DIM, anchor="center", tags=tags)
            self.change.hide()
        elif self.poster is not None or self.film:
            name = self.title_var.get().strip() or Path(self.film or "").stem
            bits = [b for b in (fmt_length(self.info.get("seconds")),
                                f"{self.info['width']}×{self.info['height']}" if self.info.get("width") else "",
                                fmt_size(self.info.get("bytes"))) if b]
            if self.poster is None:   # no picture could be taken: say what we know in the middle
                app.image(x + w // 2, y + h // 2 - px(30), "medal", look.medallion(int(px(76) * T), app.S, "film"),
                          anchor="center", tags=tags)
                app.text(x + w // 2, y + h // 2 + px(22), app.cut_text(Path(self.film or "").name, "h2", w - px(60)),
                         "h2", "#f4f4f8", anchor="center", tags=tags)
                app.text(x + w // 2, y + h // 2 + px(48), "  ·  ".join(bits) or "Ready", "small", look.DIM,
                         anchor="center", tags=tags)
            else:
                app.text(x + px(24), y + h - px(50), app.cut_text(Path(self.film or name).name, "h2", w - px(48)), "h2",
                         "#f4f4f8", anchor="w", tags=tags)
                app.text(x + px(24), y + h - px(25), "  ·  ".join(bits), "small", "#c9cbdb", anchor="w", tags=tags)
            self.change.place(x + w - px(14) - px(124), y + px(14), px(124), px(36))
        else:
            mh = int(px(84) * T)
            app.image(x + w // 2, y + h // 2 - px(26) * T, "medal",
                      look.medallion(mh, app.S, "drop", lit=self.hot_zone or self.zone.state != "normal"),
                      anchor="center", tags=tags)
            app.text(x + w // 2, y + h // 2 + px(34) * T, "Drop your film here", "h2", "#f4f4f8", anchor="center",
                     tags=tags)
            app.text(x + w // 2, y + h // 2 + px(60) * T, "or click to choose  ·  MP4, MOV, MKV, MXF and more",
                     "small", look.DIM, anchor="center", tags=tags)
            self.change.hide()
        c.tag_raise("zone", self.zone.item)
        c.tag_raise(self.change.item)

    def _zone_hover(self, state: str) -> None:
        if state in ("hover", "normal") and hasattr(self, "zone_box"):
            self._zone_contents()
            if state == "hover" and not self.marching:
                self.marching = True
                self._march()

    def drag(self, on: bool) -> None:
        self.hot_zone = on
        self.zone.refresh()
        self._zone_contents()
        if on and not self.marching:
            self.marching = True
            self._march()

    def _march(self) -> None:
        if not self.marching or self.app.screen is not self:
            self.marching = False
            return
        if not (self.hot_zone or self.zone.state != "normal") or self.poster is not None or self.reading:
            self.marching = False
            return
        self.phase = (self.phase + 0.12) % 1.0
        self.zone.refresh()
        self.app.root.after(60, self._march)

    def dropped(self, files: list[str]) -> None:
        films = [f for f in files if Path(f).suffix.lower() in FILM_EXT]
        tracks = [f for f in files if Path(f).suffix.lower() in MUSIC_EXT]
        if films:
            self.set_film(films[0])
        if tracks:
            self.music, self.music_mode = tracks[0], "own"
            for o in self.options:
                o.refresh()
            self.app.toast(f"Music: {Path(tracks[0]).name}", "info")
        if not films and not tracks:
            self.app.toast("That isn't a film. Drop a video file: MP4, MOV, MKV, MXF…", "warn")

    # ---- actions
    def choose_film(self) -> None:
        from tkinter import filedialog
        p = filedialog.askopenfilename(parent=self.app.root, title="Choose the film", filetypes=FILM_TYPES,
                                       initialdir=self.app.settings.get("last_dir") or str(Path.home()))
        if p:
            self.set_film(p)

    def set_film(self, path: str) -> None:
        app = self.app
        self.film, self.poster, self.info, self.reading = path, None, {}, True
        app.settings["last_dir"] = str(Path(path).parent)
        try:
            guess = app.eng.guess_title(path)
        except Exception:
            guess = Path(path).stem
        self.title_var.set(guess)
        self.zone.refresh()
        self._zone_contents()
        got: dict = {}

        def work():
            try:
                info = probe(path)
                import hashlib
                key = hashlib.sha1(f"{path}|{info.get('bytes')}".encode()).hexdigest()[:16]
                pf = poster_frame(path, info.get("seconds"), home() / "posters" / f"{key}.jpg")
                got.update(info=info, poster=str(pf) if pf else None)
            except Exception as e:
                got.update(info={"bytes": Path(path).stat().st_size if Path(path).exists() else 0}, poster=None,
                           error=str(e))
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if not got:
                app.root.after(120, wait)
                return
            if self.film != path:
                return
            self.reading = False
            self.info = got.get("info") or {}
            if got.get("poster"):
                from PIL import Image
                try:
                    self.poster = Image.open(got["poster"]).convert("RGB")
                except Exception:
                    self.poster = None
            if app.screen is self:
                self.zone.refresh()
                self._zone_contents()
            if os.environ.get("CUTLINE_TOUR"):
                print("CUTLINE_TOUR film-ready", flush=True)
        wait()

    def set_music(self, mode: str) -> None:
        if mode == "own":
            from tkinter import filedialog
            p = filedialog.askopenfilename(parent=self.app.root, title="Choose your music", filetypes=MUSIC_TYPES,
                                           initialdir=self.app.settings.get("last_dir") or str(Path.home()))
            if p:
                self.music = p
            if not self.music:
                return
        self.music_mode = mode
        for o in self.options:
            o.refresh()

    def flip(self, k: str) -> None:
        if k in self.cuts and len(self.cuts) == 1:
            self.app.toast("Keep at least one cut.", "warn")
            return
        self.cuts.symmetric_difference_update({k})
        self.app.settings["cuts"] = [kk for kk, _, _ in CUTS if kk in self.cuts]
        self.chips[k].refresh()

    def make(self) -> None:
        app = self.app
        if app.busy():
            return
        if not self.film or not Path(self.film).is_file():
            self.choose_film()
            return
        if self.reading:
            app.toast("One moment: still reading the film.", "info")
            return
        title = self.title_var.get().strip() or app.eng.guess_title(self.film)
        cuts = tuple(k for k, _, _ in CUTS if k in self.cuts)
        save_settings(app.settings)
        app.start(self.film, title, self.music if self.music_mode == "own" else None, cuts)

    def reset(self) -> None:
        """Ready for the next film (the choices stay as they were)."""
        self.film, self.poster, self.info, self.reading = None, None, {}, False
        self.title_var.set("")


class WorkingScreen(Screen):
    mood = "work"

    def reset(self, title: str) -> None:
        self.title = title
        keys = [k for k, _ in self.app.stages]
        self.status = {k: "todo" for k in keys}
        self.took: dict = {}
        self.current = keys[0] if keys else ""
        self.started = {self.current: time.time()}
        self.fraction, self.note = 0.0, "Starting…"
        self.frames: list = []
        self.monitor_now = self.monitor_before = None
        self.fade_t, self.slide = 1.0, 1.0
        self.est = Estimate()
        self.est_text = "Getting a feel for the film…"
        self.t0 = time.time()
        self.ticking = False

    def build(self) -> None:
        app, look = self.app, self.app.look
        if not hasattr(self, "status"):
            self.reset("")
        self.cancel_btn = Hot(app, lambda w, h, st: look.button(w, h, "Cancel", app.S, st, "glass", size=13.5,
                                                                  pad=app.px(2)), self.cancel)
        if not self.ticking:
            self.ticking = True
            app.root.after(1000, self._tick)

    def teardown(self) -> None:
        self.app.canvas.delete("work")

    def layout(self, w: int, h: int) -> None:
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("work")
        m, cw, T = self.margins(w)
        self.T = T
        tags = ("scr", "work")
        y = app.BAR + int(px(30) * T)
        eb = look.eyebrow("Making your trailers", app.S * T)
        app.image(m, y, "w_eb", eb, tags=tags)
        clock_w = px(240)
        hl = look.headline(self.title or "Your film", 34 * T, app.S, max_width=cw - clock_w)
        app.image(m - px(1), y + eb.height + px(10), "w_hl", hl, tags=tags)
        self.clock = app.text(w - m, y - px(4), fmt_clock(time.time() - self.t0), "clock", "#f4f4f8", anchor="ne",
                              tags=tags)
        self.est_item = app.text(w - m, y + px(40) * T, self.est_text, "small", look.DIM, anchor="ne", tags=tags)
        y += eb.height + px(10) + hl.height + int(px(18) * T)
        self.total_box = (m, y, cw, max(3, px(3)))
        self._paint_total()
        y += int(px(30) * T)
        gap = int(px(48) * T)
        lw = int(cw * 0.40)
        rx, rw = m + lw + gap, cw - lw - gap
        bottom = h - px(56)
        # stages
        row_h = int(px(62) * T)
        row_gap = px(6)
        room = bottom - y - int(px(16) * T) - px(46)
        row_h = max(px(44), min(row_h, room // len(app.stages) - row_gap))   # a short window: slimmer rows
        strip_h = int(px(86) * T)
        cap_h = px(34)
        avail_h = bottom - y
        spare_rows = avail_h - len(app.stages) * (row_h + row_gap) - int(px(16) * T) - px(46)
        row_gap += int(max(0, min(spare_rows / 10, px(14))))
        stages_h = len(app.stages) * (row_h + row_gap) + int(px(16) * T) + px(46)
        mon_w = min(rw, int((avail_h - strip_h - cap_h - px(10) - px(28)) * 16 / 9) + px(28))
        mon_h = int((mon_w - px(28)) * 9 / 16) + px(28)
        right_h = mon_h - px(10) + cap_h - px(10) + strip_h
        y += int(max(0, avail_h - max(stages_h, right_h)) * 0.35)
        self.rows = {}
        for i, (k, label) in enumerate(app.stages):
            self.rows[k] = (m, y + i * (row_h + row_gap), lw, row_h, label)
        self.pill_box = None
        self._paint_rows()
        stages_bottom = y + len(app.stages) * (row_h + row_gap)
        self.cancel_btn.place(m, min(bottom - px(46), stages_bottom + int(px(16) * T)), px(132), px(46))
        # the monitor and the film strip
        mx = rx + (rw - mon_w) // 2
        self.mon_box = (mx, y - px(14), mon_w, mon_h)
        self._paint_monitor()
        cy = y - px(14) + mon_h + px(4)
        app.image(rx, cy, "w_cap", look.eyebrow("The moments it chose", app.S, colours=("#8f94aa", "#8f94aa"), size=11),
                  tags=tags)
        self.count_item = app.text(rx + rw, cy - px(2), self._count_text(), "tiny", look.DIM, anchor="ne", tags=tags)
        self.strip_box = (rx, cy + cap_h - px(10), rw, strip_h)
        self._paint_strip()
        self.footer(w, h)

    def _count_text(self) -> str:
        n = len(self.frames)
        return "" if not n else f"{n} so far"

    def _paint_total(self) -> None:
        if not hasattr(self, "total_box"):
            return
        app = self.app
        x, y, w, h = self.total_box
        app.canvas.delete("w_total")
        done = overall(app.stages, self.current, self.fraction) if self.current else 0.0
        app.image(x, y, "w_total", app.look.meter(w, h, done), tags=("scr", "work", "w_total"))

    def _paint_rows(self) -> None:
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("rows")
        tags = ("scr", "work", "rows")
        T = self.T
        for k, (x, y, w, h, label) in self.rows.items():
            st = self.status.get(k, "todo")
            if k == self.current and st == "run":
                app.image(x, y, "pill", app.cached(("pill", w, h), lambda: look.stage_pill(w, h, app.S)), tags=tags)
            ms = int(px(48) * T)
            app.image(x + px(10), y + h // 2, f"medal_{k}",
                      app.cached(("medal", k, ms, st), lambda: look.stage_medal(k, ms, st, app.S)), anchor="w", tags=tags)
            tx = x + px(10) + ms + px(10)
            colour = {"run": "#ffffff", "done": "#e6e7ef", "fail": "#ff8a8a"}.get(st, "#7d8297")
            if st == "run":
                app.text(tx, y + h * 0.30, label, "h3", colour, anchor="w", tags=tags)
                app.text(x + w - px(16), y + h * 0.30, f"{int(self.fraction * 100)}%", "tiny", "#c9cbdb", anchor="e",
                         tags=tags)
                app.text(tx, y + h * 0.62, app.cut_text(self.note, "small", w - (tx - x) - px(20)), "small", "#c9cbdb",
                         anchor="w", tags=tags)
                bw = w - (tx - x) - px(16)
                app.image(tx, y + h - px(9), "rowbar", look.meter(bw, max(2, px(3)), self.fraction), tags=tags)
            elif st == "done":
                app.text(tx, y + h * 0.36, label, "h3", colour, anchor="w", tags=tags)
                took = self.took.get(k)
                app.text(tx, y + h * 0.68, f"Done in {fmt_cut(took)}" if took else "Done", "small", "#3ecf8e", anchor="w",
                         tags=tags)
            else:
                app.text(tx, y + h // 2, label, "h3", colour, anchor="w", tags=tags)

    def _paint_monitor(self) -> None:
        app, look, px = self.app, self.app.look, self.app.px
        if not hasattr(self, "mon_box"):
            return
        x, y, w, h = self.mon_box
        app.canvas.delete("mon")
        tags = ("scr", "work", "mon")
        app.image(x, y, "mon", look.monitor(w, h, app.S, self.monitor_now, self.monitor_before, self.fade_t, pad=px(14)),
                  tags=tags)
        if self.monitor_now is None:
            app.text(x + w // 2, y + h // 2, "The moments it picks appear here", "small", "#6f748a", anchor="center",
                     tags=tags)

    def _paint_strip(self) -> None:
        app = self.app
        if not hasattr(self, "strip_box"):
            return
        x, y, w, h = self.strip_box
        app.canvas.delete("strip")
        app.image(x, y, "strip", app.look.film_strip(w, h, app.S, self.frames, self.slide), tags=("scr", "work", "strip"))

    # ---- updates from the engine
    def progress(self, stage: str, fraction: float, note: str, image: str | None) -> None:
        keys = [k for k, _ in self.app.stages]
        if stage in keys:
            i = keys.index(stage)
            if stage != self.current and (not self.current or i > keys.index(self.current)):
                now = time.time()
                for k in keys[:i]:
                    if self.status[k] != "done":
                        self.status[k] = "done"
                        self.took.setdefault(k, now - self.started.get(k, now))
                self.current = stage
                self.started[stage] = now
            self.status[stage] = "run"
            self.fraction = max(0.0, min(1.0, fraction))
        if note:
            self.note = note
        if image:
            self._add_frame(image)
        if self.app.screen is self and not getattr(self, "repaint_job", None):
            # many updates can arrive in a second: the rows are drawn at most about ten times a second
            self.repaint_job = self.app.root.after(90, self._repaint)

    def _repaint(self) -> None:
        self.repaint_job = None
        if self.app.screen is self:
            self._paint_rows()
            self._paint_total()

    def _add_frame(self, path: str) -> None:
        from PIL import Image
        try:
            img = Image.open(path).convert("RGB")
            img.thumbnail((640, 360))
        except Exception:
            return
        self.frames.append(img)
        self.frames = self.frames[-40:]
        self.monitor_before, self.monitor_now = self.monitor_now, img
        if self.app.screen is not self:
            return
        try:
            self.app.canvas.itemconfigure(self.count_item, text=self._count_text())
        except Exception:
            pass
        self._animate(0)

    def _animate(self, i: int, n: int = 8) -> None:
        if self.app.screen is not self:
            return
        u = (i + 1) / n
        self.fade_t = self.slide = 1 - (1 - u) ** 2
        self._paint_monitor()
        self._paint_strip()
        if i + 1 < n:
            self.app.root.after(28, self._animate, i + 1, n)

    def complete(self) -> None:
        now = time.time()
        for k in self.status:
            if self.status[k] != "done":
                self.status[k] = "done"
                self.took.setdefault(k, now - self.started.get(k, now))
        self.fraction = 1.0
        if self.app.screen is self:
            self._paint_rows()
            self._paint_total()
            self.app.canvas.itemconfigure(self.est_item, text="Done")

    def fail(self) -> None:
        if self.current:
            self.status[self.current] = "fail"
        if self.app.screen is self:
            self._paint_rows()

    def _tick(self) -> None:
        app = self.app
        if not app.busy():
            self.ticking = False
            return
        elapsed = time.time() - self.t0
        done = overall(app.stages, self.current, self.fraction) if self.current else 0.0
        self.est_text = self.est.update(done, elapsed)
        if app.screen is self:
            try:
                app.canvas.itemconfigure(self.clock, text=fmt_clock(elapsed))
                app.canvas.itemconfigure(self.est_item, text=self.est_text)
            except Exception:
                pass
        app.root.after(1000, self._tick)

    def cancel(self) -> None:
        if self.app.busy() and self.app.ask("Stop making the trailers?", "Nothing from this run is kept.",
                                            "Stop", "Keep going", tone="warn"):
            self.app.cancel_run()

    def dropped(self, files: list[str]) -> None:
        self.app.toast("Cutline is busy with this film. Drop the next one when it's done.", "warn")


class DoneScreen(Screen):
    mood = "done"

    def load(self, result: dict, run: dict) -> None:
        self.result = result or {}
        self.run = run
        self.votes: dict = {}
        self.learned = ""
        self.learning = False
        self.posters = {}
        from PIL import Image
        for cut in self.result.get("cuts", []):
            try:
                self.posters[cut["kind"]] = Image.open(cut["poster"]).convert("RGB")
            except Exception:
                self.posters[cut["kind"]] = None

    def build(self) -> None:
        app, look = self.app, self.app.look
        if not hasattr(self, "result"):
            self.load({}, {})
        S = app.S
        self.short = False
        self.tiles, self.actions = {}, {}
        for cut in self.result.get("cuts", []):
            k = cut["kind"]
            self.tiles[k] = Hot(app, lambda w, h, st, cut=cut: look.tile(
                w, h, S, self.posters.get(cut["kind"]), cut.get("height", 0) > cut.get("width", 1), st != "normal",
                badge=fmt_cut(cut.get("seconds")), tag="9:16" if cut.get("height", 0) > cut.get("width", 1) else ""),
                lambda cut=cut: self.play(cut))
            acts = {
                "play": Hot(app, lambda w, h, st: look.button(w, h, "Play", S, st, "hot", size=13, icon="play",
                                                                pad=app.px(6)), lambda cut=cut: self.play(cut)),
                "folder": Hot(app, lambda w, h, st: look.button(w, h, "Folder" if self.short else "Show in folder",
                                                                  S, st, "glass", size=13,
                                                                  icon="folder", pad=app.px(2)), lambda cut=cut: self.folder(cut)),
                "timeline": Hot(app, lambda w, h, st: look.button(w, h, "Timeline", S, st, "glass", size=13,
                                                                    icon="timeline", pad=app.px(2)), lambda cut=cut: self.timeline(cut)),
                "good": Hot(app, lambda w, h, st, k=k: look.button(w, h, "Good", S, st, self._vote_kind(k, True),
                                                                     size=12.5, icon="check", pad=app.px(2),
                                                                     colours=look.GREEN), lambda cut=cut: self.vote(cut, True)),
                "bad": Hot(app, lambda w, h, st, k=k: look.button(w, h, "Not quite", S, st, self._vote_kind(k, False),
                                                                    size=12.5, icon="pencil", pad=app.px(2)),
                           lambda cut=cut: self.vote(cut, False)),
            }
            self.actions[k] = acts
        checks = self.result.get("checks") or {}
        ok = checks.get("passed", True)
        n = len(checks.get("items") or [])
        bad = sum(1 for i in checks.get("items") or [] if not i.get("ok"))
        label = (f"All {n} checks passed" if n else "Checked") if ok else (f"{bad} thing{'s' if bad != 1 else ''} to look at")
        self.checks_btn = Hot(app, lambda w, h, st: look.button(w, h, label, S, st, "glass", size=13,
                                                                  icon="check" if ok else "alert", pad=app.px(2),
                                                                  icon_colour="#3ecf8e" if ok else "#ffb02e"),
                              lambda: app.checks_dialog(checks))
        self.checks_label = label
        self.open_btn = Hot(app, lambda w, h, st: look.button(w, h, "Open folder", S, st, "glass", size=13, icon="folder",
                                                                pad=app.px(2)),
                            lambda: open_path(self.result.get("folder", "")) if self.result.get("folder") else None)
        self.teach = Hot(app, lambda w, h, st: look.drop_zone(w, h, S, "hot" if st != "normal" or getattr(self, "hot", False)
                                                              else ("busy" if self.learning or self.learned else "idle"),
                                                              0.0, None, radius=16), self.choose_timeline)
        self.again = Hot(app, lambda w, h, st: look.button(w, h, "Make another", S, st, "hot", size=15, icon="plus",
                                                             pad=app.px(10)), self.another)

    def _vote_kind(self, k: str, good: bool) -> str:
        v = self.votes.get(k)
        return "hot" if v is not None and v == good else "glass"

    def teardown(self) -> None:
        self.app.canvas.delete("done")

    def layout(self, w: int, h: int) -> None:
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("done")
        m, cw, T = self.margins(w)
        tags = ("scr", "done")
        y = app.BAR + int(px(30) * T)
        eb = look.eyebrow("Ready", app.S * T, colours=look.GREEN)
        app.image(m, y, "d_eb", eb, tags=tags)
        title = self.result.get("title") or self.run.get("title") or "Your trailers"
        right_w = px(420)
        hl = look.headline(title, 34 * T, app.S, max_width=cw - right_w)
        app.image(m - px(1), y + eb.height + px(10), "d_hl", hl, tags=tags)
        n = len(self.result.get("cuts", []))
        secs = self.run.get("seconds") or 0
        music = "cut to your own track" if self.run.get("music") else "cut to the film's own score"
        took = f"made in {int(secs // 60)} min {int(secs % 60)} s" if secs >= 60 else f"made in {max(1, int(secs))} s"
        sub = f"{n} cut{'s' if n != 1 else ''} ready  ·  {music}  ·  {took}"
        sy = y + eb.height + px(10) + hl.height + px(8)
        app.text(m, sy, sub, "body", look.SOFT, tags=tags)
        # the checks and the folder, top right
        cbw = app.fonts["h3"].measure(self.checks_label) + px(64)
        self.checks_btn.place(w - m - cbw, y + px(6), cbw, px(42))
        obw = px(150)
        self.open_btn.place(w - m - cbw - px(10) - obw, y + px(6), obw, px(42))
        # tiles
        ty = sy + px(24) + int(px(22) * T)
        gap = int(px(24) * T)
        cuts = self.result.get("cuts", [])
        count = max(1, len(cuts))
        tw = min((cw - gap * (count - 1)) // count, int(px(470) * T))
        x0 = m + (cw - (tw * count + gap * (count - 1))) // 2 if count < 3 else m
        ph = int(tw * 9 / 16)
        foot_top = h - px(54)
        under = px(30) + px(50) + px(44)
        teach_h = int(px(84) * T)
        if ty + ph + px(14) + under + px(22) + teach_h > foot_top:   # a short window: smaller tiles
            ph = max(px(120), foot_top - ty - px(14) - under - px(22) - teach_h)
            tw = min(tw, int(ph * 16 / 9))
        spare = foot_top - (ty + ph + px(14) + under + px(26) + teach_h + px(6))
        ty += int(max(0, spare) * 0.22)
        for i, cut in enumerate(cuts):
            k = cut["kind"]
            x = x0 + i * (tw + gap)
            self.tiles[k].place(x, ty, tw, ph)
            yy = ty + ph + px(14)
            app.text(x + px(2), yy, cut.get("label", k.title()), "h3", "#f4f4f8", tags=tags)
            meta = f"{fmt_cut(cut.get('seconds'))}  ·  {cut.get('width', '?')}×{cut.get('height', '?')}"
            app.text(x + tw - px(2), yy + px(2), meta, "small", look.DIM, anchor="ne", tags=tags)
            yy += px(30)
            a = self.actions[k]
            bh = px(42)
            measure = app.fonts["small"].measure
            widths = [measure(t) + px(52) for t in ("Play", "Show in folder", "Timeline")]
            self.short = sum(widths) + 2 * px(8) > tw          # a narrow tile: "Folder" and tighter buttons
            if self.short:
                widths = [measure(t) + px(44) for t in ("Play", "Folder", "Timeline")]
                if sum(widths) + 2 * px(8) > tw:
                    k = (tw - 2 * px(8)) / sum(widths)
                    widths = [int(wd * k) for wd in widths]
            extra = max(0, tw - sum(widths) - 2 * px(8))
            widths = [wd + extra // 3 for wd in widths]
            bx = x
            for name, wd in zip(("play", "folder", "timeline"), widths):
                if name == "play":
                    a[name].place(bx - px(4), yy - px(4), wd + px(8), bh + px(8))
                else:
                    a[name].place(bx, yy, wd, bh)
                bx += wd + px(8)
            yy += bh + px(8)
            fw = (tw - px(8)) // 2
            a["good"].place(x, yy, fw, px(36))
            a["bad"].place(x + fw + px(8), yy, fw, px(36))
        # teach it, and make another
        below = ty + ph + px(14) + under + px(26)
        tby = below + int(max(0, foot_top - teach_h - px(6) - below) * 0.4)
        tby = min(tby, foot_top - teach_h)
        aw = px(230)
        zw = cw - aw - px(20)
        self.teach_box = (m, tby, zw, teach_h)
        self.teach.place(*self.teach_box)
        self._teach_contents()
        self.again.place(m + zw + px(20) - px(10), tby + (teach_h - px(76)) // 2, aw + px(20), px(76))
        self.footer(w, h)

    def _teach_contents(self) -> None:
        app, look, px, c = self.app, self.app.look, self.app.px, self.app.canvas
        c.delete("teachtxt")
        x, y, w, h = self.teach_box
        tags = ("scr", "done", "teachtxt")
        ms = px(52)
        if self.learned:
            app.image(x + px(18), y + h // 2, "t_medal", look.stage_medal("check", ms, "done", app.S), anchor="w", tags=tags)
            app.text(x + px(18) + ms + px(10), y + h // 2, self.learned, "small", "#e6e7ef", anchor="w",
                     width=w - ms - px(60), tags=tags)
        else:
            app.image(x + px(18), y + h // 2, "t_medal", look.medallion(ms, app.S, "timeline", lit=self.learning),
                      anchor="w", tags=tags)
            tx = x + px(18) + ms + px(12)
            head = "Reading your editor's timeline…" if self.learning else "Teach it: drop your editor's polished timeline here"
            app.text(tx, y + h // 2 - px(11), app.cut_text(head, "h3", w - (tx - x) - px(16)), "h3", "#f4f4f8", anchor="w",
                     tags=tags)
            app.text(tx, y + h // 2 + px(13), app.cut_text("Premiere or Resolve XML, an EDL, or its zip. Cutline learns "
                                                            "your taste for the next film.", "small", w - (tx - x) - px(16)),
                     "small", look.DIM, anchor="w", tags=tags)
        c.tag_raise("teachtxt", self.teach.item)

    # ---- actions
    def play(self, cut: dict) -> None:
        p = cut.get("video", "")
        if p and Path(p).is_file() and Path(p).stat().st_size > 0:
            try:
                open_path(p)
            except Exception as e:
                self.app.error("The video couldn't be opened. Is a video player installed?", str(e))
        else:
            self.app.tell("This cut has no video yet", "The preview engine only makes placeholders.")

    def folder(self, cut: dict) -> None:
        try:
            reveal(cut.get("video") or self.result.get("folder", ""))
        except Exception as e:
            self.app.error("The folder couldn't be opened.", str(e))

    def timeline(self, cut: dict) -> None:
        p = cut.get("timeline") or ""
        try:
            reveal(p if p and Path(p).exists() else self.result.get("folder", ""))
            self.app.toast("Import the XML into Premiere or Resolve to polish the cut.", "info", 3600)
        except Exception as e:
            self.app.error("The folder couldn't be opened.", str(e))

    def vote(self, cut: dict, good: bool) -> None:
        if good:
            self._send(cut, True, None)
        else:
            self.app.not_quite_dialog(cut, lambda note: self._send(cut, False, note))

    def _send(self, cut: dict, good: bool, note: str | None) -> None:
        k = cut["kind"]
        self.votes[k] = good
        a = self.actions.get(k, {})
        for name in ("good", "bad"):
            if name in a:
                a[name].refresh()
        folder = self.result.get("folder", "")
        eng = self.app.eng

        def work():
            try:
                eng.feedback(folder, k, good, note)
            except Exception:
                traceback.print_exc()
        threading.Thread(target=work, daemon=True).start()
        self.app.toast("Thanks. Cutline will lean this way next time." if good else
                       "Noted. Cutline will do it differently next time.", "good" if good else "info")

    def choose_timeline(self) -> None:
        if self.learning:
            return
        from tkinter import filedialog
        p = filedialog.askopenfilename(parent=self.app.root, title="Choose your editor's polished timeline",
                                       filetypes=TIMELINE_TYPES, initialdir=self.result.get("folder") or str(Path.home()))
        if p:
            self.learn(p)

    def learn(self, path: str) -> None:
        app = self.app
        self.learning, self.learned = True, ""
        self.teach.refresh()
        self._teach_contents()
        got: dict = {}
        folder = self.result.get("folder", "")

        def work():
            try:
                got["text"] = str(app.eng.learn_from_timeline(folder, path))
            except Exception as e:
                got["error"] = (friendly_error(e), traceback.format_exc())
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if not got:
                app.root.after(150, wait)
                return
            self.learning = False
            if "error" in got:
                app.error("Cutline couldn't read that timeline. Export it from your editor as XML (Premiere: File, "
                          "Export, Final Cut Pro XML; Resolve: File, Export Timeline) and drop that.", got["error"][1])
            else:
                self.learned = got["text"]
                app.toast("Learned from your editor's cut.", "good")
            if app.screen is self:
                self.teach.refresh()
                self._teach_contents()
            if os.environ.get("CUTLINE_TOUR"):
                print("CUTLINE_TOUR learned", flush=True)
        wait()

    def drag(self, on: bool) -> None:
        self.hot = on
        if hasattr(self, "teach"):
            self.teach.refresh()

    def dropped(self, files: list[str]) -> None:
        tl = [f for f in files if Path(f).suffix.lower() in TIMELINE_EXT]
        films = [f for f in files if Path(f).suffix.lower() in FILM_EXT]
        if tl:
            self.learn(tl[0])
        elif films:
            self.app.home.reset()
            self.app.show(self.app.home)
            self.app.home.set_film(films[0])
        else:
            self.app.toast("Drop your editor's timeline (XML or EDL) to teach Cutline.", "warn")

    def another(self) -> None:
        self.app.home.reset()
        self.app.show(self.app.home)


class _Splash:
    """The opening card: up while the window is built, then it fades away over the window."""

    def __init__(self, app: App):
        tk, look = app.tk, app.look
        self.app, self.t0, self.part = app, time.time(), 0.0
        s = app.S
        w, h = round(640 * s), round(380 * s)
        root = app.root
        self.box = ((root.winfo_screenwidth() - w) // 2, (root.winfo_screenheight() - h) // 2 - round(20 * s), w, h)
        top = self.top = tk.Toplevel(root, bg=look.NIGHT)
        top.overrideredirect(True)
        try:
            top.attributes("-topmost", True)
        except Exception:
            pass
        top.geometry(f"{w}x{h}+{self.box[0]}+{self.box[1]}")
        c = self.canvas = tk.Canvas(top, width=w, height=h, highlightthickness=0, bd=0, bg=look.NIGHT)
        c.pack()
        self.pic = app.ImageTk.PhotoImage(look.splash(w, h, app_version(), s))
        c.create_image(0, 0, anchor="nw", image=self.pic)
        self.bw, self.bh = round(220 * s), max(3, round(3 * s))
        self.bar = c.create_image((w - self.bw) // 2, h - round(52 * s), anchor="nw")
        app.chrome.round_corners(top)
        self.step(0.1)
        if os.environ.get("CUTLINE_TOUR"):
            print(f"CUTLINE_TOUR splash x={self.box[0]} y={self.box[1]} w={w} h={h}", flush=True)

    def step(self, part: float) -> None:
        self.part = part
        self.fill = self.app.ImageTk.PhotoImage(self.app.look.meter(self.bw, self.bh, part))
        self.canvas.itemconfigure(self.bar, image=self.fill)
        try:
            self.top.update()
        except Exception:
            pass

    def finish(self, then) -> None:
        hold = float(os.environ.get("CUTLINE_SPLASH_MS", 1300)) / 1000
        t1 = time.time()
        span = max(0.5, hold - (t1 - self.t0))
        first = self.part

        def run():
            u = min(1.0, (time.time() - t1) / span)
            self.step(first + (1 - first) * u * u * (3 - 2 * u))
            if u < 1:
                self.app.root.after(16, run)
                return
            then()
            self.fade(1.0)
        self.app.root.after(16, run)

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
        self.app.root.after(16, self.fade, a - 0.09)


# ------------------------------------------------------------------ the guided tour (for the preview pictures)

def _tour(app: App) -> None:
    """CUTLINE_TOUR=1: walks through every screen and pop-up by itself, printing 'CUTLINE_TOUR <name> x= y= w= h='
    when each is ready to be photographed (the Windows preview takes the pictures). CUTLINE_SHOTS=<folder> makes
    the app save the pictures itself. CUTLINE_TOUR_FILM is the film to use (otherwise a sample is made)."""
    root = app.root
    hold = int(os.environ.get("CUTLINE_TOUR_HOLD", "2500"))
    shots = os.environ.get("CUTLINE_SHOTS")
    steps: list = []

    def mark(name: str, dialog=None) -> None:
        # only the drawing still waiting: a full update() would also run the screen's own timers and could
        # keep going until the film is finished
        root.update_idletasks()
        # always the whole window (a pop-up sits inside it, over the dimmed screen)
        print(f"CUTLINE_TOUR {name} x={root.winfo_rootx()} y={root.winfo_rooty()} w={root.winfo_width()} "
              f"h={root.winfo_height()}", flush=True)
        if shots:
            try:
                from PIL import ImageGrab
                Path(shots).mkdir(parents=True, exist_ok=True)
                rx, ry, rw, rh = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
                ImageGrab.grab((rx, ry, rx + rw, ry + rh)).save(Path(shots) / f"{name}.png")
            except Exception as e:
                print("CUTLINE_TOUR could not save the picture:", e, flush=True)

    def later(ms: int, fn) -> None:
        steps.append((ms, fn))

    def wait_for(test, then, every: int = 200, limit: float = 120.0, t0: list | None = None) -> None:
        t0 = t0 or [time.time()]
        if test() or time.time() - t0[0] > limit:
            then()
        else:
            root.after(every, wait_for, test, then, every, limit, t0)

    film = os.environ.get("CUTLINE_TOUR_FILM")
    if not film or not Path(film).is_file():
        from . import _demo
        film = str(home() / "tour" / "The Long Night.mp4")
        if not Path(film).is_file():
            try:
                _demo.make_sample_film(film, 40)
            except Exception as e:
                print("CUTLINE_TOUR no sample film:", e, flush=True)

    def dialogs():
        return [w for w in root.winfo_children() if isinstance(w, app.tk.Toplevel) and w.winfo_viewable()]

    def close_dialogs():
        for w in dialogs():
            try:
                w.grab_release()
                w.destroy()
            except Exception:
                pass

    def step_home_empty():
        mark("home_empty")
        root.after(hold, step_film)

    def step_film():
        app.home.set_film(film)
        wait_for(lambda: not app.home.reading, lambda: root.after(600, step_home))

    def step_home():
        app.home.go.set_state("hover")
        mark("home")
        root.after(hold, step_make)

    def step_make():
        app.home.go.set_state("normal")
        app.home.make()
        wait_for(lambda: app.working.current and [k for k, _ in app.stages].index(app.working.current) >= 3
                 and app.working.fraction > 0.4, step_working, limit=180)

    def step_working():
        mark("working")
        root.after(hold, step_cancel)

    def step_cancel():
        d_holder = {}

        def open_it():
            # the same pop-up Cancel shows, without waiting for an answer
            d = Dialog(app, "Stop making the trailers?", width=app.px(470), tone="warn")
            d.text("Nothing from this run is kept.")
            d.space(app.px(10))
            d.buttons([("Keep going", "glass", d.close)], end=[("Stop", "hot", d.close)])
            d_holder["d"] = d
            d.show(modal=False)
            root.after(500, lambda: (mark("cancel", d), root.after(hold, lambda: (close_dialogs(), wait_done()))))
        open_it()

    def wait_done():
        wait_for(lambda: app.screen is app.done, lambda: root.after(1200, step_done), limit=240)

    def step_done():
        mark("done")
        root.after(hold, step_tile_hover)

    def step_tile_hover():
        tiles = list(app.done.tiles.values())
        if tiles:
            tiles[min(1, len(tiles) - 1)].set_state("hover")
        mark("done_hover")
        root.after(hold, step_notquite)

    def step_notquite():
        for t in app.done.tiles.values():
            t.set_state("normal")
        cuts = app.done.result.get("cuts") or [{"kind": "trailer", "label": "Trailer"}]
        app.not_quite_dialog(cuts[min(1, len(cuts) - 1)], lambda note: None)
        root.after(700, lambda: (mark("notquite"), root.after(hold, lambda: (close_dialogs(), step_checks()))))

    def step_checks():
        app.checks_dialog(app.done.result.get("checks") or {})
        root.after(700, lambda: (mark("checks"), root.after(hold, lambda: (close_dialogs(), step_settings()))))

    def step_settings():
        app.settings_dialog()
        root.after(700, lambda: (mark("settings"), root.after(hold, lambda: (close_dialogs(), step_teach()))))

    def step_teach():
        tl = home() / "tour" / "Polished trailer.xml"
        tl.parent.mkdir(parents=True, exist_ok=True)
        tl.write_text("<xmeml><sequence>" + "<clipitem/>" * 22 + "</sequence></xmeml>", encoding="utf-8")
        app.done.learn(str(tl))
        wait_for(lambda: not app.done.learning, lambda: root.after(900, lambda: (mark("teach"), root.after(hold, step_error))))

    def step_error():
        app.error("This film can't be read. It may be damaged, still copying, or in a format the video tools don't "
                  "know. Export it again as an MP4 and drop that.",
                  "Traceback (most recent call last):\n  File \"make.py\", line 88, in run\n    shots = study.shots(film)\n"
                  "RuntimeError: moov atom not found")
        root.after(700, lambda: (mark("error"), root.after(hold, lambda: (close_dialogs(), finish()))))

    def finish():
        print("CUTLINE_TOUR end", flush=True)
        if os.environ.get("CUTLINE_TOUR_QUIT", "1") != "0":
            root.after(300, app.close)

    print("CUTLINE_TOUR started", flush=True)
    try:   # the mouse rests on the quiet footer, so nothing lights up by accident
        root.event_generate("<Motion>", warp=True, x=root.winfo_width() // 2, y=root.winfo_height() - 3)
    except Exception:
        pass
    root.after(1200, step_home_empty)


def main() -> None:
    app = App()
    root = app.root

    def shown():
        if app.settings.get("zoomed") and app.own_frame and not os.environ.get("CUTLINE_SIZE"):
            root.after(150, app.frame.toggle)
        if os.environ.get("CUTLINE_TOUR"):
            _tour(app)
    if app.splash:
        def reveal_():
            try:
                root.attributes("-alpha", 0.0)
            except Exception:
                pass
            if app.own_frame and app.chrome.WINDOWS:
                app.chrome.reveal(root)
            else:
                root.deiconify()
            _fade(root, 0.0, 1.0, 220)
            shown()
        app.splash.finish(reveal_)
    else:
        shown()
    root.mainloop()
