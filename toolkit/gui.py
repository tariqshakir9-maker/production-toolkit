"""Scriptline: the app window (Windows and Mac).

A dark editing-suite window (tkinter with the Sun Valley theme): a navigation rail
on the left (Subtitles, Scripts, Settings), the job's options in the middle, and a
run panel on the right with the Start button, progress and activity log.
Everything runs on this computer; only the optional Claude steps go over the internet.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import traceback
import webbrowser
from pathlib import Path
from typing import Callable

from .learning import app_home

APP_NAME = "Scriptline"
SETTINGS = app_home() / "settings.json"
VIDEO_TYPES = [("Video or audio", "*.mov *.mp4 *.mxf *.mkv *.avi *.m4v *.wav *.mp3 *.m4a *.aac *.flac"),
               ("All files", "*.*")]
SCRIPT_TYPES = [("Screenplay", "*.pdf *.fdx *.fountain *.spmd *.txt"), ("All files", "*.*")]


def setup_bundled_tools() -> None:
    """In the packaged app, ffmpeg/ffprobe sit in a folder next to the program."""
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent if getattr(sys, "frozen", False)
                        else Path(__file__).resolve().parent.parent))
    for d in (base / "ffmpeg", Path(sys.executable).parent / "ffmpeg"):
        if (d / "ffmpeg.exe").is_file() or (d / "ffmpeg").is_file():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            break


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(data: dict) -> None:
    try:
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


def open_folder(path: str) -> None:
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606 (opening the user's own results folder)
    elif sys.platform == "darwin":
        subprocess.run(["open", path], check=False)
    else:
        subprocess.run(["xdg-open", path], check=False)


def lessons_known() -> int:
    try:
        from .learning import Lessons
        return Lessons.load().count()
    except Exception:  # never let the memory stop the window from opening
        return 0


def app_version() -> str:
    try:
        from ._version import __version__  # written by the Windows build
        return __version__.lstrip("v")
    except ImportError:
        return "dev"


def _fit_geometry(saved: str | None, root) -> str:
    """The window's last size and place, if it still fits on the screen; otherwise a centred default."""
    import re
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    m = re.fullmatch(r"(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)", saved or "")
    if m:
        w, h, x, y = int(m[1]), int(m[2]), int(m[3]), int(m[4])
        if 0 <= x < sw - 100 and 0 <= y < sh - 100 and w <= sw and h <= sh:
            return saved
    w, h = min(1280, sw - 40), min(820, sh - 80)
    return f"{max(w, 1140)}x{max(h, 720)}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}"


MAC = sys.platform == "darwin"


def _ui_fonts(tkfont) -> tuple[str, str, str]:
    have = set(tkfont.families())
    pick = lambda *names: next((n for n in names if n in have), "TkDefaultFont")  # noqa: E731
    return (pick("Segoe UI Variable Text", "Segoe UI", "Inter", "SF Pro Text", "Helvetica Neue", "Noto Sans",
                 "DejaVu Sans"),
            pick("Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "Inter", "SF Pro Display",
                 "Helvetica Neue", "Noto Sans", "DejaVu Sans"),
            pick("Cascadia Mono", "Consolas", "SF Mono", "Menlo", "DejaVu Sans Mono", "Courier New"))


def _windows_polish(root) -> None:
    """Dark title bar on Windows 10/11 and on a Mac (cosmetic; ignored elsewhere)."""
    if MAC:
        try:  # the Mac's own title bar in its dark look, whatever the Mac is set to
            root.tk.call("::tk::unsupported::MacWindowStyle", "appearance", root._w, "darkaqua")
        except Exception:
            pass
        return
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        root.update()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), ctypes.sizeof(on)) == 0:
                break
    except Exception:
        pass


def main() -> None:
    if sys.platform.startswith("win"):
        try:  # sharp text on high-resolution screens
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    import tkinter as tk
    from tkinter import filedialog, ttk
    from tkinter import font as tkfont

    from . import art
    from . import brand as B
    from . import chrome
    from .subtitles import LANGUAGE_RULES

    setup_bundled_tools()
    langs = {v["name"]: k for k, v in LANGUAGE_RULES.items()}
    settings = load_settings()

    try:  # drag and drop of files onto the window
        from tkinterdnd2 import TkinterDnD
        root = TkinterDnD.Tk()
    except Exception:
        root = tk.Tk()
    root.title(APP_NAME)
    if MAC:  # a Mac counts in points (72 to the inch): draw everything the size it is on Windows
        root.tk.call("tk", "scaling", 96 / 72)
    root.minsize(1140, 720)
    root.geometry(os.environ.get("TOOLKIT_GUI_SIZE") or _fit_geometry(settings.get("geometry"), root))
    S = max(1.0, root.winfo_fpixels("1i") / 96)  # how much bigger than normal this screen draws things

    def px(n: float) -> int:
        return round(n * S)
    keep: dict = {}  # pictures the window is showing (Tk forgets a picture nobody holds on to)
    # The opening card covers the moment the window is being built; previews and tests can skip it.
    want_splash = os.environ.get("TOOLKIT_GUI_SPLASH", "0" if os.environ.get("TOOLKIT_GUI_SHOT") else "1") != "0"
    splash = None
    if want_splash:
        try:
            root.withdraw()
            splash = _Splash(root, S)
        except Exception:  # never let the opening card stop the app from opening
            splash = None
            root.deiconify()
    # The app draws its own frame (no Windows title bar); elsewhere the normal frame stays.
    own_frame = chrome.wanted() and (chrome.frameless(root, show=splash is None) or not chrome.WINDOWS)
    frame = chrome.Frame(root)
    style = ttk.Style()
    try:  # Sun Valley (Windows 11 look) recoloured to the brand accent
        tcl = B.themed_sv_ttk(SETTINGS.parent)
        if tcl is None:
            raise ImportError
        style.tk.call("source", str(tcl))
        root._sv_ttk_loaded = True  # type: ignore[attr-defined]
        style.theme_use("sun-valley-dark")
    except Exception:
        try:
            import sv_ttk
            sv_ttk.set_theme("dark")
        except Exception:  # the window still works with the plain theme
            pass
    BG = style.lookup("TFrame", "background") or B.BG
    root.configure(bg=BG)
    ui, display, mono = _ui_fonts(tkfont)
    F = {"body": (ui, 10), "small": (ui, 9), "bold": (ui, 10, "bold"), "h1": (display, 24, "bold"),
         "h2": (display, 12, "bold"), "brand": (display, 13, "bold"), "nav": (ui, 11), "navb": (ui, 11, "bold"),
         "mono": (mono, 9), "big": (display, 12, "bold")}
    for name in ("TLabel", "TCheckbutton", "TRadiobutton", "TButton", "TEntry", "TCombobox", "TSpinbox"):
        style.configure(name, font=F["body"])
    style.configure("Mute.TLabel", foreground=B.MUTE, font=F["small"])
    style.configure("H2.TLabel", font=F["h2"])
    style.configure("H1.TLabel", font=F["h1"])
    style.configure("File.TLabel", font=F["big"])

    def mute_label(parent, **kw) -> tk.Label:
        return tk.Label(parent, **{"bg": BG, "fg": B.MUTE, "font": F["small"], "bd": 0, "anchor": "w", **kw})
    style.configure("Big.Accent.TButton", font=(display, 12, "bold"), padding=(20, 10))
    from PIL import ImageTk
    icon_img = ImageTk.PhotoImage(B.logo(256))
    root.iconphoto(True, icon_img)
    if splash:
        splash.step(0.3)

    def fade(win, a0: float, a1: float, ms: int = 180, then=None) -> None:
        """Fade a window in or out (where the system can; otherwise it simply appears)."""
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

    class ArtButton(tk.Canvas):
        """The app's glowing gradient button (text= and command= work like a normal button's)."""

        def __init__(self, parent, text: str = "", command=None, height: int = 46, fit: bool = False):
            self.pad, self.text, self.command, self.mode, self.pics = px(9), text, command, "normal", {}
            self.tall = px(height) + 2 * self.pad
            self.size = 15 if height >= 44 else 13
            wide = px(120)  # only a minimum: the button fills its panel, unless it is made to fit its words
            if fit:
                wide = int(B._font(round(self.size * S), bold=True).getlength(text)) + 2 * self.pad + px(34)
            super().__init__(parent, width=wide, height=self.tall, bg=BG, highlightthickness=0, bd=0,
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
            if inside and self.command:
                self.command()

        def paint(self) -> None:
            w = self.winfo_width()
            if w < 40:
                return
            k = (w, self.text, self.mode)
            if k not in self.pics:
                if len(self.pics) > 24:
                    self.pics.clear()
                self.pics[k] = ImageTk.PhotoImage(art.button(w, self.tall, self.text, BG, self.mode, self.pad, S,
                                                             size=self.size))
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

    class Streak(tk.Canvas):
        """The line of light that runs while a job is working (start() and stop())."""

        def __init__(self, parent):
            self.tall, self.job, self.x, self.pics = max(4, px(5)), None, 0, {}
            super().__init__(parent, width=px(120), height=self.tall, bg=BG, highlightthickness=0, bd=0)
            self.groove = self.create_image(0, 0, anchor="nw")
            self.head = self.create_image(-2000, 0, anchor="nw")
            self.bind("<Configure>", self.size)

        def size(self, _=None) -> None:
            w = self.winfo_width()
            if w < 20:
                return
            self.pics = {"t": ImageTk.PhotoImage(art.track(w, self.tall, BG)),
                         "c": ImageTk.PhotoImage(art.comet(max(60, w // 3), self.tall))}
            self.itemconfigure(self.groove, image=self.pics["t"])
            self.itemconfigure(self.head, image=self.pics["c"])

        def start(self, *_) -> None:
            self.stop()
            self.x = -max(60, self.winfo_width() // 3)
            self.run()

        def run(self) -> None:
            w = max(1, self.winfo_width())
            self.x += max(3, w // 60)
            if self.x > w:
                self.x = -max(60, w // 3)
            self.coords(self.head, self.x, 0)
            self.job = self.after(16, self.run)

        def stop(self) -> None:
            if self.job:
                self.after_cancel(self.job)
                self.job = None

    class Meter(tk.Canvas):
        """A thin progress line filled with the brand colours (set(0..1))."""

        def __init__(self, parent, height: int = 6):
            super().__init__(parent, height=px(height), bg=BG, highlightthickness=0, bd=0)
            self.part, self.pic = 0.0, None
            self.item = self.create_image(0, 0, anchor="nw")
            self.bind("<Configure>", lambda e: self.paint())

        def set(self, part: float) -> None:
            if abs(part - self.part) >= 0.002 or part in (0.0, 1.0):
                self.part = part
                self.paint()

        def paint(self) -> None:
            w = self.winfo_width()
            if w >= 20:
                self.pic = ImageTk.PhotoImage(art.filled(w, int(self["height"]), BG, self.part))
                self.itemconfigure(self.item, image=self.pic)

    def hairline(parent) -> tk.Canvas:
        """A thin line of the brand gradient (the top edge of the app's own pop-ups)."""
        c = tk.Canvas(parent, height=max(2, px(3)), bg=BG, highlightthickness=0, bd=0)

        def paint(e):
            c.pic = ImageTk.PhotoImage(art.ramp(max(2, e.width), max(2, px(3)), art.HOT + (B.VIOLET,)))  # type: ignore[attr-defined]
            c.delete("all")
            c.create_image(0, 0, anchor="nw", image=c.pic)  # type: ignore[attr-defined]
        c.bind("<Configure>", paint)
        return c

    def note(parent, text: str, **pack) -> ttk.Label:
        """A grey explanation that wraps to whatever width its panel has."""
        lab = mute_label(parent, text=text, justify="left")
        lab.pack(fill="x", anchor="w", **pack)
        lab.bind("<Configure>", lambda e: lab.configure(wraplength=max(120, e.width - 4)))
        return lab

    def card(parent, title: str, hint: str = "") -> ttk.Frame:
        outer = ttk.Frame(parent, style="Card.TFrame", padding=(18, 14))
        ttk.Label(outer, text=title, style="H2.TLabel").pack(anchor="w")
        if hint:
            note(outer, hint, pady=(2, 0))
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True, pady=(10, 0))
        outer.body = body  # type: ignore[attr-defined]
        return outer

    def link(parent, text: str, url: str) -> tk.Label:
        lab = tk.Label(parent, text=text, bg=BG, fg=B.ACCENT, activeforeground=B.ACCENT_2, cursor="hand2",
                       font=F["body"] + ("underline",), bd=0)
        lab.bind("<Button-1>", lambda e: webbrowser.open(url))
        return lab

    # ------------------------------------------------------------ the app's own dialogs
    def glyph(parent, kind: str, command, bg: str, hot: str = "#2a2c32", w: int = 46, h: int = 34) -> tk.Canvas:
        """A window button drawn by the app: 'min', 'max' or 'close'."""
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

    def dialog(title: str, width: int = 460) -> tuple[tk.Toplevel, tk.Frame]:
        """A small window in the app's own style, centred on the main window. Returns it and its body."""
        w = tk.Toplevel(root, bg=B.CARD_EDGE)
        w.withdraw()  # built and placed first, shown by place_now()
        w.title(title)
        w.resizable(False, False)
        if own_frame:
            chrome.frameless_dialog(w)
        else:
            w.transient(root)
        shell = tk.Frame(w, bg=BG)
        shell.pack(fill="both", expand=True, padx=1, pady=1)  # the 1 px edge is the window's outline
        hairline(shell).pack(fill="x")
        head = tk.Frame(shell, bg=BG)
        head.pack(fill="x")
        name = tk.Label(head, text=title, bg=BG, fg=B.INK, font=F["h2"], anchor="w")
        name.pack(side="left", padx=(24, 0), pady=(16, 0))
        if own_frame:
            glyph(head, "close", w.destroy, BG).pack(side="right", padx=(0, 4), pady=(4, 0))
            for part in (head, name):
                chrome.bind_drag(part, w)
        body = tk.Frame(shell, bg=BG)
        body.pack(fill="both", expand=True, padx=24, pady=(10, 22))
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
            if own_frame and chrome.WINDOWS:  # the window behind goes dim while the pop-up is up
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
        """A question with two buttons, in the app's own style. Enter = yes, Esc = no."""
        answer = {"yes": False}
        w, body = dialog(title)
        tk.Label(body, text=message, bg=BG, fg="#c9ccd1", font=F["body"], justify="left",
                 wraplength=400).pack(anchor="w")
        row = tk.Frame(body, bg=BG)
        row.pack(anchor="e", pady=(20, 0))

        def done(value: bool):
            answer["yes"] = value
            w.destroy()
        if no:
            ttk.Button(row, text=no, command=lambda: done(False)).pack(side="right", padx=(4, 0))
        ok = ArtButton(row, text=yes, command=lambda: done(True), height=34, fit=True)
        ok.pack(side="right")
        w.bind("<Return>", lambda e: done(True))
        w.place_now()
        ok.focus_set()
        w.grab_set()
        root.wait_window(w)
        return answer["yes"]

    def tell(message: str, title: str = APP_NAME) -> None:
        ask(message, yes="OK", no="", title=title)

    # ------------------------------------------------------------ layout: rail | title band, content | run panel
    RW, HH = px(236), px(108)
    root.columnconfigure(1, weight=1)
    root.rowconfigure(1, weight=1)
    rail = tk.Canvas(root, width=RW, bg=B.SIDEBAR, highlightthickness=0, bd=0)
    rail.grid(row=0, column=0, rowspan=2, sticky="nsw")
    hero = tk.Canvas(root, height=HH, bg=BG, highlightthickness=0, bd=0)  # light behind the page title
    hero.grid(row=0, column=1, columnspan=2, sticky="ew")
    content = ttk.Frame(root, padding=(28, 4, 18, 22))
    content.grid(row=1, column=1, sticky="nsew")
    content.columnconfigure(0, weight=1)
    content.rowconfigure(1, weight=1)
    run = ttk.Frame(root, padding=(10, 4, 24, 22))
    run.grid(row=1, column=2, sticky="nse")
    quit_app = {"do": root.destroy}  # replaced below by the careful close (asks if a job is running)
    hero.create_image(0, 0, anchor="nw", tags="bg")
    title_id = hero.create_text(px(28), px(30), anchor="nw", fill=B.INK, font=F["h1"])
    sub_id = hero.create_text(px(30), px(74), anchor="nw", fill="#c9cbdb", font=F["body"])
    clear = px(150) if own_frame else 0  # the top right stays plain for the window's own buttons

    def paint_hero(_=None):
        w = hero.winfo_width()
        if w < 50:
            return
        hero.coords("wb", w, 0)
        if keep.get("hero_w") != w:
            keep["hero_w"] = w
            keep["hero"] = ImageTk.PhotoImage(art.hero(w, HH, S, clear))
            hero.itemconfigure("bg", image=keep["hero"])
    hero.bind("<Configure>", paint_hero)
    if own_frame:
        # the band is also the app's own title bar: drag it to move the window, double-click to fill the screen
        wb = tk.Frame(hero, bg=BG)
        glyph(wb, "min", lambda: chrome.minimise(root), BG).pack(side="left")
        glyph(wb, "max", frame.toggle, BG).pack(side="left")
        glyph(wb, "close", lambda: quit_app["do"](), BG, hot="#e5484d").pack(side="left")
        hero.create_window(0, 0, anchor="ne", window=wb, tags="wb")
        chrome.bind_drag(hero, root, enabled=lambda: not frame.maximised)
        hero.bind("<Double-Button-1>", lambda e: frame.toggle())
        # edges and a corner to resize by (the left edge is handled by the rail itself)
        win_cursors = chrome.WINDOWS  # these cursor names exist on Windows only
        for code, cursor, other, where in (
                (chrome.RIGHT, "size_we", "sb_h_double_arrow", dict(relx=1, rely=0, anchor="ne", relheight=1, width=4, y=40)),
                (chrome.BOTTOM, "size_ns", "sb_v_double_arrow", dict(relx=0, rely=1, anchor="sw", relwidth=1, height=4, x=RW)),
                (chrome.BOTTOMRIGHT, "size_nw_se", "bottom_right_corner", dict(relx=1, rely=1, anchor="se", width=14, height=14))):
            edge = tk.Frame(root, bg=BG, cursor=cursor if win_cursors else other)
            edge.place(**where)
            chrome.bind_drag(edge, root, code, enabled=lambda: not frame.maximised)

    # pages
    # the pages scroll when the window is too short for them (small laptop screens)
    view = tk.Canvas(content, bg=BG, highlightthickness=0, bd=0)
    view.grid(row=1, column=0, sticky="nsew")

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
            if not self.span[0] * h <= e.y <= self.span[1] * h:  # a click on the groove jumps there
                self.command("moveto", max(0.0, e.y / h - (self.span[1] - self.span[0]) / 2))
            self.grab_at = e.y / h - self.span[0]

        def pull(self, e) -> None:
            if self.grab_at is not None:
                self.command("moveto", max(0.0, e.y / max(1, self.winfo_height()) - self.grab_at))
    vbar = Slim(content, view.yview)
    view.configure(yscrollcommand=vbar.set)
    stack = ttk.Frame(view)
    win = view.create_window(0, 0, window=stack, anchor="nw")
    stack.columnconfigure(0, weight=1)
    stack.rowconfigure(0, weight=1)

    def fit(_=None):
        view.itemconfigure(win, width=view.winfo_width())
        view.configure(scrollregion=(0, 0, view.winfo_width(), stack.winfo_reqheight()))
        if stack.winfo_reqheight() > view.winfo_height() + 2:
            vbar.grid(row=1, column=1, sticky="ns", padx=(6, 0))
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
    pages: dict[str, ttk.Frame] = {}
    for name in ("subtitles", "scripts", "settings"):
        f = ttk.Frame(stack)
        f.grid(row=0, column=0, sticky="nsew")
        f.columnconfigure(0, weight=1, uniform="c")
        f.columnconfigure(1, weight=1, uniform="c")
        pages[name] = f
    TITLES = {"subtitles": ("Subtitles", "From the video to timed, checked subtitles in every delivery format."),
              "scripts": ("Scripts", "Breakdown, stripboard, shooting schedule, Day Out of Days and coverage."),
              "settings": ("Settings", "Thinking engine, free AI, Claude key, results folder and what the app has learned.")}

    # ---------------- Subtitles page
    video = tk.StringVar()
    spoken = tk.StringVar(value=settings.get("spoken", "Detect automatically"))
    sdh = tk.BooleanVar(value=settings.get("sdh", False))
    kids = tk.BooleanVar(value=False)

    more: dict[str, list[str]] = {"video": [], "script": []}  # extra files queued after the first

    zones: dict[str, object] = {}  # what -> a function that lights its drop area up or down
    fonts_ = {name_: tkfont.Font(font=F[name_]) for name_ in ("small", "big")}  # to measure words with
    for kind_, colours_ in (("video", art.HOT), ("script", art.HOT), ("done", ("#3ecf8e", "#12b3a0"))):
        keep["badge_" + kind_] = ImageTk.PhotoImage(art.badge({"video": "film", "script": "page", "done": "check"}[kind_],
                                                              px(68), colours_, pad=px(8)))

    def file_card(parent, title, var, kinds, what, hint):
        """The drop area: a dashed box that lights up under the mouse (or a dragged file) and shows the file."""
        tall = px(116)
        c = tk.Canvas(parent, height=tall, bg=BG, highlightthickness=0, bd=0, cursor="hand2")
        st = {"hot": False, "phase": 0.0}
        c.create_image(0, 0, anchor="nw", tags="box")
        c.create_image(px(22), tall // 2, anchor="w", tags="badge")
        c.create_text(px(104), tall // 2 - px(13), anchor="w", fill=B.INK, font=F["big"], tags="name")
        c.create_text(px(105), tall // 2 + px(13), anchor="w", fill=B.MUTE, font=F["small"], tags="where")

        def choose(_=None):
            ps = filedialog.askopenfilenames(title=f"Choose the {what} (several are done one after another)",
                                             filetypes=kinds)
            if ps:
                more[what][:] = list(ps[1:])
                var.set(ps[0])
        c.create_window(0, tall // 2, anchor="e", window=ttk.Button(c, text=f"Choose {what}...", command=choose),
                        tags="btn")

        def paint(_=None):
            w = c.winfo_width()
            if w < 120:
                return
            p = Path(var.get())
            has = p.is_file()
            colour = B.ACCENT if st["hot"] else B.GOOD if has else "#3d4160"
            keep["zone_" + what] = ImageTk.PhotoImage(art.dashed_box(w, tall, BG, colour, S, st["phase"],
                                                                     lit=st["hot"], solid=has and not st["hot"]))
            c.itemconfigure("box", image=keep["zone_" + what])
            c.itemconfigure("badge", image=keep["badge_done" if has else "badge_" + what])
            c.coords("btn", w - px(22), tall // 2)
            room = w - px(104) - px(190)  # the width left for words before the button

            def cut(t: str, font=None) -> str:
                f = fonts_[font or "small"]
                if f.measure(t) <= room:
                    return t
                while len(t) > 4 and f.measure(t + "…") > room:
                    t = t[:-1]
                return t.rstrip() + "…"
            if has:
                size = p.stat().st_size
                extra = len(more[what])
                c.itemconfigure("name", text=cut(p.name + (f"   + {extra} more" if extra else ""), "big"))
                c.itemconfigure("where", text=cut(
                    f"{extra + 1} {what}s will be done one after another, with the same settings." if extra else
                    f"{p.parent}  ·  {size / 1e6:,.1f} MB" if size > 1e6 else str(p.parent)))
            else:
                c.itemconfigure("name", text=f"Drop a {what} here")
                c.itemconfigure("where", text=cut(hint))

        def march():
            if st["hot"] and c.winfo_exists():
                st["phase"] += 0.14
                paint()
                c.after(70, march)

        def heat(on: bool):
            if on != st["hot"]:
                st["hot"] = on
                paint()
                if on:
                    c.after(70, march)

        def left(_):
            x, y = c.winfo_pointerx() - c.winfo_rootx(), c.winfo_pointery() - c.winfo_rooty()
            if not (0 <= x < c.winfo_width() and 0 <= y < c.winfo_height()):  # not just onto the button inside
                heat(False)
        c.bind("<Configure>", paint)
        c.bind("<Enter>", lambda e: heat(True))
        c.bind("<Leave>", left)
        c.bind("<Button-1>", choose)
        var.trace_add("write", lambda *_: paint())
        zones[what] = heat
        return c

    file_card(pages["subtitles"], "Video", video, VIDEO_TYPES, "video",
              "MOV, MP4, MXF and most other video or audio files.").grid(row=0, column=0, columnspan=2,
                                                                          sticky="ew", pady=(0, 12))
    c = card(pages["subtitles"], "Language")
    c.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12))
    ttk.Label(c.body, text="Spoken in the video").pack(anchor="w")
    ttk.Combobox(c.body, textvariable=spoken, state="readonly",
                 values=["Detect automatically"] + sorted(langs)).pack(anchor="w", fill="x", pady=(4, 10))
    ttk.Checkbutton(c.body, text="Also make SDH", variable=sdh).pack(anchor="w")
    note(c.body, "A version for deaf and hard of hearing viewers, with sound cues.", padx=(28, 0), pady=(0, 6))
    ttk.Checkbutton(c.body, text="Children's content", variable=kids).pack(anchor="w")
    note(c.body, "Uses the slower reading speeds for kids.", padx=(28, 0))
    c = card(pages["subtitles"], "Character names", "Optional. Names are spelled exactly like this, "
                                                     "one per line or separated by commas.")
    c.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
    cast = tk.Text(c.body, height=4, wrap="word", font=F["body"], bg=B.LOG_BG, fg=B.INK, insertbackground=B.INK,
                   relief="flat", highlightthickness=1, highlightbackground=B.CARD_EDGE,
                   highlightcolor=B.ACCENT, padx=8, pady=6, width=20)
    cast.pack(fill="both", expand=True)
    c = card(pages["subtitles"], "Translate into", "Each translation is fitted to the same timing and checked "
                                                    "again. Needs Claude or the free AI.")
    c.grid(row=2, column=0, columnspan=2, sticky="ew")
    tvars: dict[str, tk.BooleanVar] = {}
    boxes = []
    for nm in sorted(langs):
        v = tk.BooleanVar(value=langs[nm] in settings.get("targets", []))
        tvars[langs[nm]] = v
        boxes.append(ttk.Checkbutton(c.body, text=nm, variable=v))
    tbody, laid = c.body, {"cols": 0}

    def lay_out(e=None):
        cols = 3 if tbody.winfo_width() > 600 else 2
        if cols == laid["cols"]:
            return
        laid["cols"] = cols
        per_col = -(-len(boxes) // cols)
        for i, b in enumerate(boxes):
            b.grid(row=i % per_col, column=i // per_col, sticky="w", padx=(0, 18), pady=1)
        for col in range(3):
            tbody.columnconfigure(col, weight=1 if col < cols else 0)
    tbody.bind("<Configure>", lay_out)
    lay_out()

    if splash:
        splash.step(0.5)
    # ---------------- Scripts page
    script = tk.StringVar()
    do_bd = tk.BooleanVar(value=settings.get("do_breakdown", True))
    do_cov = tk.BooleanVar(value=settings.get("do_coverage", True))
    ppd = tk.StringVar(value=f"{float(settings.get('pages_per_day', 5)):g}")
    lpd = tk.StringVar(value=str(settings.get("locations_per_day", 3)))
    file_card(pages["scripts"], "Script", script, SCRIPT_TYPES, "script",
              "PDF, Final Draft (.fdx), Fountain or a text file.").grid(row=0, column=0, columnspan=2,
                                                                         sticky="ew", pady=(0, 12))
    c = card(pages["scripts"], "What to make")
    c.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12))
    ttk.Checkbutton(c.body, text="Breakdown and schedule", variable=do_bd).pack(anchor="w")
    note(c.body, "Breakdown sheets, stripboard, shooting schedule and Day Out of Days, in Excel and a "
                 "printable page.", padx=(28, 0), pady=(0, 10))
    ttk.Checkbutton(c.body, text="Coverage", variable=do_cov).pack(anchor="w")
    note(c.body, "Logline, synopsis, comments, grades and a pass, consider or recommend verdict.", padx=(28, 0))
    c = card(pages["scripts"], "Schedule")
    c.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
    g = ttk.Frame(c.body)
    g.pack(anchor="w")
    for r, (label, var, top, step) in enumerate((("Pages per shoot day", ppd, 15, 0.5),
                                                  ("Locations per day, at most", lpd, 8, 1))):
        ttk.Label(g, text=label).grid(row=2 * r, column=0, sticky="w", pady=(0 if r == 0 else 10, 4))
        ttk.Spinbox(g, from_=1, to=top, increment=step, width=8, textvariable=var).grid(row=2 * r + 1, column=0,
                                                                                         sticky="w")
    note(c.body, "TV drama usually shoots 5 to 8 pages a day, feature films 2 to 4. Use the client's number "
                 "if they gave one.", pady=(10, 0))
    c = card(pages["scripts"], "Teach the app",
             "Fixed the Breakdown tab of a results Excel file? Choose that results folder and the app "
             "learns from your changes for next time.")
    c.grid(row=2, column=0, columnspan=2, sticky="ew")
    teach_btn = ttk.Button(c.body, text="Teach from my corrections...")
    teach_btn.pack(anchor="w")

    # ---------------- Settings page
    from . import keystore
    key = tk.StringVar(value=keystore.load_key(settings))
    save_settings(settings)  # a key from an older version is now in the safe store, not the file
    outdir = tk.StringVar(value=settings.get("outdir") or str(Path.home() / "Documents" / APP_NAME))
    ENGINES = [("claude", "Claude", "Best results. Connect Claude once (on the right); a script or an episode "
                                    "usually costs well under a few dollars of API credit."),
               ("local", "Free AI on this computer", "No account and no cost, and nothing leaves this computer. "
                                                     "Slower and less sharp than Claude; fastest with a graphics "
                                                     "card."),
               ("none", "None", "Machine drafts plus the lessons the app has learned.")]
    # with no Claude key the free AI is the engine, so everything works without an account
    engine = tk.StringVar(value=settings.get("engine") or ("claude" if key.get() else "local"))
    c = engine_card = card(pages["settings"], "Thinking engine",
                           "Who reviews the subtitles, translates, checks the breakdown and writes the coverage.")
    c.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12), rowspan=2)
    for val, label, desc in ENGINES:
        ttk.Radiobutton(c.body, text=label, value=val, variable=engine).pack(anchor="w", pady=(6, 0))
        note(c.body, desc, padx=(28, 0))
        if val == "local":
            ai_slot = ttk.Frame(c.body)
            ai_slot.pack(fill="x", padx=(28, 0), pady=(8, 2))

    # ---------------- the free AI: one press sets it up (engine + model download), with progress
    ai: dict = {"state": "unknown", "running": False, "stage": "", "part": 0.0, "detail": "", "error": "",
                "gb": 0.0, "model": "", "watch": []}
    STAGES = {"engine": "Downloading the engine", "start": "Starting the free AI",
              "model": "Downloading the model", "done": "Ready"}

    def ai_changed() -> None:
        for fn in list(ai["watch"]):
            try:
                fn()
            except tk.TclError:   # that window has been closed
                ai["watch"].remove(fn)

    def ai_line() -> str:
        """What the free AI is doing, in a few words."""
        if ai["running"]:
            pct = f" {int(ai['part'] * 100)}%" if ai["stage"] in ("engine", "model") else ""
            return f"{STAGES.get(ai['stage'], 'Starting')}...{pct}   {ai['detail']}".rstrip()
        if ai["error"]:
            return ai["error"]
        if ai["state"] == "ready":
            return "✓  Ready on this computer"
        if ai["state"] == "unknown":
            return "Checking..."
        return f"Not set up yet: a one-time download of about {ai['gb']:g} GB."

    def ai_check(then=None) -> None:
        """Look (off the window's thread) at whether the free AI is here; then update whoever shows it."""
        fake = os.environ.get("TOOLKIT_GUI_AI")   # for pictures of each state: ready, offer or a percentage
        if fake:
            ai.update(state="ready" if fake == "ready" else "no-engine", gb=3.4, model="qwen3.5:4b-q4_K_M")
            if fake.isdigit():
                ai.update(running=True, stage="model", part=int(fake) / 100,
                          detail=f"{3.3 * int(fake) / 100:.1f} of 3.3 GB")
            ai_changed()
            return

        def work():
            from . import local_ai
            try:
                got = {"state": local_ai.status(), "gb": local_ai.download_gb(), "model": local_ai.model()}
            except Exception:
                got = {"state": "no-engine", "gb": 3.4, "model": ""}
            ai["checked"] = got
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if "checked" not in ai:
                root.after(150, wait)
                return
            ai.update(ai.pop("checked"))
            ai_changed()
            if then:
                then()
        wait()

    def ai_setup(then=None) -> None:
        """Download and start the free AI in the background; the app stays usable meanwhile."""
        if ai["running"]:
            return
        ai.update(running=True, stage="", part=0.0, detail="", error="", result=None)
        ai_changed()

        def work():
            from . import local_ai
            try:
                local_ai.setup(lambda stage, part, detail: ai.update(stage=stage, part=part, detail=detail))
                ai["result"] = ""
            except Exception as e:
                ai["result"] = friendly_error(e)[:220] or "The free AI could not be set up."
        threading.Thread(target=work, daemon=True).start()

        def watch():
            if ai.get("result") is None:
                ai_changed()
                root.after(250, watch)
                return
            ai.update(running=False, error=ai["result"], state="unknown" if ai["result"] else "ready")
            if not ai["result"]:
                engine.set("local")
                settings["engine"] = "local"
                save_settings(settings)
                write_log("The free AI is ready on this computer.")
            ai_check(then)
        watch()

    def ai_remove() -> None:
        if not ask("Remove the free AI from this computer? This frees the disk space; you can set it up again "
                   "any time.", "Remove it", "Keep it"):
            return

        def work():
            from . import local_ai
            try:
                local_ai.start()
            except Exception:
                pass
            local_ai.remove()
            ai["removed"] = True
        ai.update(state="unknown")
        ai_changed()
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if not ai.pop("removed", False):
                root.after(200, wait)
                return
            ai_check()
        wait()

    ai_lbl = tk.Label(ai_slot, bg=BG, fg=B.MUTE, font=F["small"], anchor="w", justify="left", wraplength=px(300))
    ai_lbl.pack(fill="x", anchor="w")
    ai_lbl.bind("<Configure>", lambda e: ai_lbl.configure(wraplength=max(120, e.width - 4)))
    ai_meter = Meter(ai_slot)
    ai_btns = ttk.Frame(ai_slot)
    ai_btns.pack(anchor="w", pady=(8, 0))
    ai_go = ttk.Button(ai_btns, text="Set up free AI", style="Accent.TButton", command=ai_setup)
    ai_del = ttk.Button(ai_btns, text="Remove", command=ai_remove)

    def ai_show() -> None:
        ai_lbl.configure(text=ai_line(), fg="#ff6b6b" if ai["error"] and not ai["running"] else
                         B.GOOD if ai["state"] == "ready" and not ai["running"] else B.MUTE)
        if ai["running"]:
            ai_meter.set(ai["part"])
            ai_meter.pack(fill="x", pady=(8, 0), before=ai_btns)
        else:
            ai_meter.pack_forget()
        ai_go.pack_forget()
        ai_del.pack_forget()
        if not ai["running"]:
            if ai["state"] == "ready":
                ai_del.pack(side="left")
            elif ai["state"] != "unknown":
                ai_go.configure(text="Try again" if ai["error"] else "Set up free AI")
                ai_go.pack(side="left")
        refresh_status()
    ai["watch"].append(ai_show)
    note(c.body, "The free AI is Qwen 3.5, an open model, run by the open-source Ollama engine.", padx=(28, 0),
         pady=(10, 0))
    c = key_card = card(pages["settings"], "Connect Claude",
                        "Uses the API credit on your Claude account. Done once; the app remembers it.")
    c.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
    conn_lbl = tk.Label(c.body, bg=BG, fg=B.INK, font=F["bold"], anchor="w", justify="left")
    conn_lbl.pack(anchor="w", pady=(0, 8))
    ttk.Entry(c.body, textvariable=key, show="•").pack(fill="x")
    c = card(pages["settings"], "Results folder")
    c.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
    ttk.Entry(c.body, textvariable=outdir).pack(fill="x")

    def browse_out():
        p = filedialog.askdirectory(title="Where should the results go?")
        if p:
            outdir.set(p)
    ttk.Button(c.body, text="Change...", command=browse_out).pack(anchor="w", pady=(8, 0))
    c = card(pages["settings"], "What the app has learned")
    c.grid(row=2, column=0, columnspan=2, sticky="ew")
    learned_lbl = ttk.Label(c.body, style="File.TLabel")
    learned_lbl.pack(anchor="w")
    note(c.body, "Every Claude review and every correction you teach it becomes a lesson. A lesson is used by "
                 "itself, with any engine, once it has been seen twice.", pady=(2, 0))

    # ---------------- navigation rail
    current = tk.StringVar(value=settings.get("page", "subtitles") if settings.get("page") in pages
                           else "subtitles")
    NAV = [("subtitles", "Subtitles", "Video to delivery"), ("scripts", "Scripts", "Breakdown and coverage"),
           ("settings", "Settings", "Engine and folders")]

    NAV_Y, NAV_H, NAV_GAP = px(96), px(58), px(6)
    nav_y = {name: NAV_Y + i * (NAV_H + NAV_GAP) for i, (name, _, _) in enumerate(NAV)}
    over = {"nav": None, "foot": False, "x": 99}  # what the mouse is on, in the rail
    keep["mark"] = ImageTk.PhotoImage(B.logo(px(44)))
    keep["word"] = ImageTk.PhotoImage(art.wordmark(S, 22))
    keep["pill"] = ImageTk.PhotoImage(art.nav_pill(RW - px(20), NAV_H, S))
    keep["pill_soft"] = ImageTk.PhotoImage(art.nav_pill(RW - px(20), NAV_H, S, strong=False))
    rail.create_image(0, 0, anchor="nw", tags="bg")
    rail.create_image(px(20), px(22), anchor="nw", image=keep["mark"])
    rail.create_image(px(76), px(38), anchor="w", image=keep["word"])
    rail.create_text(px(77), px(59), anchor="w", text="Subtitles  ·  Scripts", fill="#a9adc2", font=F["small"])
    rail.create_image(px(10), -500, anchor="nw", image=keep["pill_soft"], tags="hover")
    rail.create_image(px(10), nav_y[current.get()], anchor="nw", image=keep["pill"], tags="pill")
    for name, t, sub in NAV:
        for tone, colour in (("on", "#ffffff"), ("off", B.MUTE)):
            keep[f"ic_{name}_{tone}"] = ImageTk.PhotoImage(art.icon(name, px(22), colour))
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
            keep["rail"] = ImageTk.PhotoImage(art.rail(RW, h, S))
            rail.itemconfigure("bg", image=keep["rail"])
        rail.coords("dot", px(24), h - px(84), px(32), h - px(76))
        rail.coords("eng", px(40), h - px(80))
        rail.coords("les", px(24), h - px(58))
        rail.coords("ver", px(24), h - px(32))
    rail.bind("<Configure>", paint_rail)

    def paint_nav(slide: bool = True):
        for name in nav_y:
            on = name == current.get()
            rail.itemconfigure("ic_" + name, image=keep[f"ic_{name}_{'on' if on else 'off'}"])
            rail.itemconfigure("t1_" + name, fill="#ffffff" if on else "#c9cbdb", font=F["navb"] if on else F["nav"])
        rail.coords("hover", px(10), -500)
        y0, y1 = rail.coords("pill")[1], nav_y[current.get()]

        def glide(i=1, n=7):  # the highlight slides to the chosen page
            u = i / n
            rail.coords("pill", px(10), y0 + (y1 - y0) * u * u * (3 - 2 * u))
            if i < n:
                rail.after(14, glide, i + 1)
        if slide and y0 != y1:
            glide()
        else:
            rail.coords("pill", px(10), y1)

    def go(name: str):
        current.set(name)
        for n, f in pages.items():
            if n == name:
                f.grid()
            else:
                f.grid_remove()
        view.yview_moveto(0)
        hero.itemconfigure(title_id, text=TITLES[name][0])
        hero.itemconfigure(sub_id, text=TITLES[name][1])
        start.configure(text=("Start subtitles" if name == "subtitles" else
                              "Start script job" if name == "scripts" else "Save settings"))
        settings["page"] = name
        paint_nav()
        refresh_status()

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

    def refresh_status(*_):
        e = engine.get()
        label = {"claude": "Engine: Claude", "local": "Engine: free AI", "none": "Engine: none"}[e]
        ok = (e == "claude" and key.get().strip()) or (e == "local" and ai["state"] == "ready")
        colour = B.GOOD if ok else (B.WARN if e in ("claude", "local") else B.MUTE)
        if e == "claude" and not key.get().strip():
            label += " (no key)"
        if ai["running"]:
            label = f"Free AI: downloading {int(ai['part'] * 100)}%"
            colour = B.ACCENT_2
        elif e == "local" and ai["state"] not in ("ready", "unknown"):
            label += " (not set up)"
        rail.itemconfigure("eng", text=label)
        rail.itemconfigure("dot", fill=colour)
        n = lessons_known()
        rail.itemconfigure("les", text=f"{n} lesson{'s' if n != 1 else ''} learned")
        learned_lbl.configure(text=f"{n} trusted lesson{'s' if n != 1 else ''}")
    engine.trace_add("write", refresh_status)
    key.trace_add("write", refresh_status)

    # ---------------- recent jobs (bottom of the Subtitles and Scripts pages)
    recent_boxes: dict[str, ttk.Frame] = {}
    for kind, row in (("subtitles", 3), ("scripts", 3)):
        c = card(pages[kind], "Recent jobs")
        c.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        recent_boxes[kind] = c.body

    def render_recent():
        for kind, box in recent_boxes.items():
            for w in box.winfo_children():
                w.destroy()
            items = [r for r in settings.get("recent", []) if r.get("kind") == kind][:5]
            if not items:
                mute_label(box, text="Finished jobs appear here, with a shortcut to their files.").pack(anchor="w")
            for r in items:
                line = ttk.Frame(box)
                line.pack(fill="x", pady=3)
                ttk.Button(line, text="Open", width=7,
                           command=lambda f=r["folder"]: open_folder(f) if Path(f).exists() else None
                           ).pack(side="right")
                ttk.Label(line, text=r["name"], font=F["bold"]).pack(side="left")
                mute_label(line, text=f"   {r['headline']}  ·  {r['when']}").pack(side="left")

    if splash:
        splash.step(0.7)
    # ---------------- run panel
    run.columnconfigure(0, weight=1)
    run.rowconfigure(4, weight=1)
    rc = ttk.Frame(run, style="Card.TFrame", padding=(18, 16))
    rc.grid(row=0, column=0, sticky="ew")
    mute_label(rc, text="Results go to").pack(anchor="w")
    out_lbl = ttk.Label(rc, textvariable=outdir, wraplength=280, justify="left")
    out_lbl.pack(anchor="w", pady=(2, 12))
    start = ArtButton(rc, text="Start")
    start.pack(fill="x")
    cancel = ttk.Button(rc, text="Cancel")
    bar = Streak(rc)
    status = mute_label(rc, text="Drop a video or script anywhere on this window, or choose one.",
                        justify="left", wraplength=280)
    status.pack(anchor="w", pady=(4, 0))

    # steps of the running job
    steps_card = ttk.Frame(run, style="Card.TFrame", padding=(18, 14))
    steps_head = ttk.Frame(steps_card)
    steps_head.pack(fill="x")
    steps_title = ttk.Label(steps_head, text="Progress", style="H2.TLabel")
    steps_title.pack(side="left")
    clock = mute_label(steps_head, text="00:00", font=F["mono"])
    clock.pack(side="right")
    steps_box = ttk.Frame(steps_card)
    steps_box.pack(fill="x", pady=(8, 0))

    # results of the last job
    res_card = ttk.Frame(run, style="Card.TFrame", padding=(18, 14))
    ttk.Label(res_card, text="Results", style="H2.TLabel").pack(anchor="w")
    res_head = tk.Label(res_card, bg=BG, fg=B.INK, font=(display, 18, "bold"), anchor="w", justify="left",
                        compound="left")
    keep["ok"] = ImageTk.PhotoImage(art.badge("check", px(40), ("#3ecf8e", "#12b3a0"), pad=px(5)))
    res_head.pack(anchor="w", pady=(6, 0))
    res_text = mute_label(res_card, text="", justify="left", wraplength=290)
    res_text.pack(anchor="w", pady=(2, 8))
    res_btns = ttk.Frame(res_card)
    res_btns.pack(fill="x")

    ttk.Label(run, text="Activity", style="H2.TLabel").grid(row=3, column=0, sticky="w", pady=(16, 6))
    logwrap = tk.Frame(run, bg=B.LOG_BG, highlightthickness=1, highlightbackground=B.CARD_EDGE)
    logwrap.grid(row=4, column=0, sticky="nsew")
    logbox = tk.Text(logwrap, wrap="word", state="disabled", bg=B.LOG_BG, fg="#d6d9de", font=F["mono"],
                     relief="flat", padx=12, pady=10, width=38, height=6, highlightthickness=0, spacing1=2,
                     spacing3=2)
    logbox.pack(fill="both", expand=True)
    logbox.tag_configure("time", foreground="#5d636b")
    logbox.tag_configure("good", foreground=B.GOOD)
    logbox.tag_configure("bad", foreground="#ff6b6b")
    logbox.tag_configure("head", foreground=B.ACCENT_2)

    def write_log(msg: str) -> None:
        import time
        low = msg.lower()
        tag = ("bad" if "went wrong" in low or "fail" in low or "cancelled" in low else
               "good" if low.startswith(("done", "your files")) or "pass" in msg else
               "head" if low.startswith("starting") else "")
        state["lines"].append(time.strftime("%H:%M:%S  ") + msg)
        logbox.configure(state="normal")
        logbox.insert("end", time.strftime("%H:%M  "), "time")
        logbox.insert("end", msg + "\n", tag)
        logbox.see("end")
        logbox.configure(state="disabled")

    # ---------------- step tracker
    state: dict = {"proc": None, "q": None, "t0": 0.0, "steps": [], "active": -1, "kind": "", "name": "",
                   "queue": [], "lines": [], "batch": 0, "done_in_batch": 0}
    MARK = {"todo": ("○", B.MUTE), "run": ("●", B.ACCENT), "done": ("✓", B.GOOD), "fail": ("✕", "#ff6b6b"),
            "skip": ("–", B.MUTE)}

    def plan(kind: str, a: dict) -> list[tuple[str, list[str]]]:
        eng = engine.get() != "none"
        get_ai = ([("Get the free AI ready", ["getting the free ai ready"])]
                  if engine.get() == "local" and ai["state"] != "ready" else [])
        if kind == "subtitles":
            p = get_ai + [("Listen and find shot changes", ["listening to the soundtrack"])]
            if eng:
                p.append(("Review every line", ["reviewing every line"]))
            p.append(("Check against streaming rules", ["checking every subtitle"]))
            if a.get("sdh"):
                p.append(("SDH version and sound cues", ["deaf and hard of hearing"]))
            if a.get("targets") and eng:
                p.append(("Translate and check", ["translating into"]))
            return p + [("Write the delivery files", ["done."])]
        if kind == "scripts":
            p = get_ai + [("Read the script", ["reading the script"])]
            if a.get("bd"):
                p.append(("Break down every scene", ["breaking down every scene"]))
                if eng:
                    p.append(("Check against the script", ["checking the breakdown"]))
                p.append(("Schedule and Day Out of Days", ["draft schedule"]))
            if a.get("cov"):
                p.append(("Coverage", ["coverage:"]))
            return p + [("Excel, pages and read-me", ["done."])]
        return [("Learn from your corrections", ["starting"]), ("Save the lessons", ["learned from"])]

    def draw_steps():
        for w in steps_box.winfo_children():
            w.destroy()
        for label, st in state["steps"]:
            row = ttk.Frame(steps_box)
            row.pack(fill="x", pady=2)
            sym, colr = MARK[st]
            mark = tk.Label(row, text=sym, fg=colr, bg=BG, font=F["bold"], width=2)
            mark.pack(side="left")
            if st == "run":
                state["pulse"] = mark
            ttk.Label(row, text=label, font=F["bold"] if st == "run" else F["body"],
                      foreground=B.INK if st in ("run", "done") else B.MUTE).pack(side="left", padx=(4, 0))

    def pulse():  # the running step's dot breathes between the brand colours
        mark = state.get("pulse")
        try:
            if mark is not None and mark.winfo_exists():
                state["beat"] = (state.get("beat", 0) + 1) % 3
                mark.configure(fg=(B.ACCENT_2, B.ACCENT, B.PINK)[state["beat"]])
        except Exception:
            pass
        root.after(380, pulse)
    root.after(380, pulse)

    def advance(msg: str):
        """Move the step list on when the job's log reaches the next step."""
        low = msg.lower()
        for i, (label, keys) in enumerate(state["plan"]):
            if i > state["active"] and any(k in low for k in keys):
                for j in range(i):
                    if state["steps"][j][1] in ("todo", "run"):
                        state["steps"][j] = (state["steps"][j][0], "done")
                state["steps"][i] = (label, "done" if low.startswith("done") else "run")
                state["active"] = i
                draw_steps()
                break

    def tick():
        import time
        if state["proc"] is None:
            return
        sec = int(time.time() - state["t0"])
        clock.configure(text=f"{sec // 60:02d}:{sec % 60:02d}")
        root.after(1000, tick)

    # ---------------- results
    def file_button(text: str, path: Path | str, accent: bool = False):
        path = Path(path)
        if path.exists() and accent:
            ArtButton(res_btns, text=text, command=lambda: open_folder(str(path)), height=38).pack(fill="x")
        elif path.exists():
            ttk.Button(res_btns, text=text, command=lambda: open_folder(str(path))).pack(fill="x", pady=2)

    def show_results(kind: str, s: dict | None, error: str = "") -> str:
        for w in res_btns.winfo_children():
            w.destroy()
        res_card.grid(row=2, column=0, sticky="ew", pady=(12, 0))
        res_head.configure(image="" if error or (s or {}).get("error") else keep["ok"])
        if error.startswith("Cancelled"):
            res_head.configure(text="Cancelled", fg=B.WARN)
            res_text.configure(text=error)
            return "cancelled"
        if error:
            res_head.configure(text="Stopped", fg="#ff6b6b")
            res_text.configure(text=error)
            file_button("Error details", SETTINGS.parent / "last_error.txt")
            return "stopped"
        folder = Path(s["folder"])
        if kind == "scripts":
            verdict = ""
            cov_md = folder / "Coverage.md"
            if cov_md.is_file():
                from . import coverage
                verdict = coverage.parse(cov_md.read_text(encoding="utf-8"))["script"]
            res_head.configure(text=verdict or s.get("title", "Done"),
                               fg={"RECOMMEND": B.GOOD, "CONSIDER": B.ACCENT_2, "PASS": "#ff6b6b"}.get(verdict, B.INK))
            bits = [f"{s.get('scenes', 0)} scenes, {s.get('pages', '?')} pages"]
            if s.get("shoot_days"):
                bits.append(f"{s['shoot_days']} shoot days, {s.get('cast', 0)} cast")
            if s.get("lessons_applied"):
                bits.append(f"{s['lessons_applied']} learned fixes applied")
            if s.get("coverage_missing"):
                bits.append("the coverage is not complete: read it first")
            res_text.configure(text=" · ".join(bits))
            file_button("Open the Excel workbook", folder / "Breakdown and schedule.xlsx", accent=True)
            file_button("Breakdown and schedule page", folder / "Breakdown and schedule.html")
            file_button("Coverage", folder / "Coverage.html")
            file_button("Script numbers", folder / "Script numbers.html")
            file_button("Open folder", folder)
            return (f"{verdict.title()} · " if verdict else "") + f"{s.get('scenes', 0)} scenes"
        if kind == "subtitles" and s.get("error"):
            res_head.configure(text="No speech found", fg=B.WARN)
            res_text.configure(text="The video seems to have no dialogue track. Check it plays with sound.")
            file_button("Open folder", folder)
            return "no speech found"
        if kind == "subtitles":
            left = s.get("problems", 0)
            res_head.configure(text="All files pass" if not left else f"{left} line(s) to check",
                               fg=B.GOOD if not left else B.WARN)
            langs_done = ", ".join(s.get("languages", {})) or "none"
            res_text.configure(text=f"Languages: {langs_done}" +
                               ("" if s.get("reviewed") else " · machine draft, not reviewed"))
            file_button("Open folder", folder, accent=True)
            file_button("Read me first", folder / "READ ME FIRST.txt")
            return ("All pass" if not left else f"{left} to check") + f" · {langs_done}"
        res_head.configure(text=f"Learned {s.get('taught', 0)}", fg=B.GOOD)
        res_text.configure(text="corrections from your edited breakdown. They apply once seen twice.")
        return f"taught {s.get('taught', 0)}"

    # ---------------- running a job in its own process (so Cancel really stops it)
    def set_running(on: bool):
        if on:
            start.pack_forget()
            cancel.pack(fill="x", before=status)
            bar.pack(fill="x", pady=(14, 8), before=status)
            bar.start()
            res_card.grid_remove()
            steps_card.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        else:
            bar.stop()
            bar.pack_forget()
            cancel.pack_forget()
            start.pack(fill="x", before=status)

    def launch(kind: str, a: dict, name: str):
        import multiprocessing as mp
        import time
        save_settings(settings)
        env = {"TOOLKIT_ENGINE": engine.get(), "ANTHROPIC_API_KEY": key.get().strip()}
        ctx = mp.get_context("spawn")
        qq = ctx.Queue()
        proc = ctx.Process(target=_child, args=(kind, a, env, qq), daemon=True)
        state.update(proc=proc, q=qq, t0=time.time(), kind=kind, name=name, active=-1, plan=plan(kind, a),
                     lines=[])
        state["steps"] = [(label, "todo") for label, _ in state["plan"]]
        label = name if len(name) < 30 else name[:28] + "..."
        if state["batch"] > 1:
            label = f"{state['done_in_batch'] + 1} of {state['batch']}: " + label
        steps_title.configure(text=label)
        draw_steps()
        set_running(True)
        status.configure(text="Working. You can keep using the computer.")
        write_log(f"Starting: {name}")
        proc.start()
        tick()

    def finish(result: dict | None, error: str = ""):
        import time
        kind, proc = state["kind"], state["proc"]
        if engine.get() == "local" and ai["state"] != "ready":
            ai_check()   # the job may just have set the free AI up
        state["proc"] = None
        if proc is not None:
            proc.join(timeout=1)
        if error:
            if not any(st == "run" for _, st in state["steps"]):  # failed before the first step began
                k = next((i for i, (_, st) in enumerate(state["steps"]) if st == "todo"), None)
                if k is not None:
                    state["steps"][k] = (state["steps"][k][0], "run")
            state["steps"] = [(lbl, "fail" if st == "run" else st) for lbl, st in state["steps"]]
        else:
            state["steps"] = [(lbl, "done" if st in ("run", "todo") else st) for lbl, st in state["steps"]]
        draw_steps()
        sec = int(time.time() - state["t0"])
        clock.configure(text=f"{sec // 60:02d}:{sec % 60:02d}")
        set_running(False)
        if not error:
            steps_card.grid_remove()  # every step is ticked; the results card takes its place
        headline = show_results(kind, result, error)
        root.after(120, lambda: logbox.see("end"))
        if state["batch"] > 1 and not state["queue"]:
            res_text.configure(text=res_text.cget("text") + f"\n\nAll {state['batch']} done; each one is under "
                                                           "Recent jobs.")
        status.configure(text=(f"Finished in {sec // 60} min {sec % 60} s." if sec >= 60 else
                               f"Finished in {max(sec, 1)} s.") if not error else "Stopped.")
        if result and kind != "teach":
            rec = [r for r in settings.get("recent", []) if r.get("folder") != result["folder"]]
            rec.insert(0, {"kind": kind, "name": state["name"], "folder": result["folder"], "headline": headline,
                           "when": time.strftime("%d %b, %H:%M")})
            settings["recent"] = rec[:12]
            save_settings(settings)
            render_recent()
        if result and result.get("folder"):
            try:
                log_path = Path(result["folder"]) / "working files" / "Activity log.txt"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_path.write_text("\n".join(state["lines"]) + "\n", encoding="utf-8")
            except OSError:
                pass
        refresh_status()
        state["done_in_batch"] += 1
        if state["queue"] and not error.startswith("Cancelled"):
            nk, na, nn = state["queue"].pop(0)
            write_log(f"Next in the queue ({len(state['queue']) + 1} left).")
            root.after(400, lambda: launch(nk, na, nn))
            return
        state["queue"] = []
        notify_done()

    def notify_done():
        try:
            root.bell()
            if sys.platform.startswith("win") and root.focus_displayof() is None:
                import ctypes
                ctypes.windll.user32.FlashWindow(ctypes.windll.user32.GetParent(root.winfo_id()), True)
        except Exception:
            pass

    def pump():
        qq = state["q"]
        if qq is not None:
            try:
                while True:
                    kind, *val = qq.get_nowait()
                    if kind == "log":
                        write_log(val[0])
                        advance(val[0])
                        if val[0].strip() and not val[0].startswith("  "):
                            status.configure(text=val[0] if len(val[0]) < 80 else val[0][:78] + "...")
                    elif kind == "done":
                        state["q"] = None
                        finish(val[0])
                        break
                    elif kind == "error":
                        state["q"] = None
                        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
                        (SETTINGS.parent / "last_error.txt").write_text(val[1], encoding="utf-8")
                        write_log(f"Something went wrong: {val[0]}")
                        finish(None, val[0])
                        break
            except queue.Empty:
                pass
            except (EOFError, OSError):
                pass
            proc = state["proc"]
            if state["q"] is not None and proc is not None and not proc.is_alive() and proc.exitcode not in (0,
                                                                                                          None):
                state["q"] = None
                write_log("Something went wrong: the job stopped unexpectedly.")
                finish(None, "The job stopped unexpectedly. Try again, or send last_error.txt to Claude.")
        root.after(150, pump)

    def on_cancel():
        proc = state["proc"]
        if proc is not None and ask("Stop this job? Files already written are kept.", "Stop the job", "Keep going"):
            proc.terminate()
            state["q"] = None
            state["queue"] = []
            write_log("Cancelled.")
            finish(None, "Cancelled. Files already written are kept.")

    def number(var: tk.StringVar, default: float) -> float:
        try:
            return max(0.5, float(var.get().replace(",", ".")))
        except ValueError:
            return default

    def busy() -> bool:
        if state["proc"] is not None:
            tell("A job is running. Wait for it to finish, or press Cancel.")
            return True
        return False

    def start_batch(kind: str, jobs: list[tuple[dict, str]]):
        state.update(batch=len(jobs), done_in_batch=0, queue=[(kind, a, n) for a, n in jobs[1:]])
        launch(kind, *jobs[0])

    def on_start():
        if busy():
            return
        api_key = key.get().strip()
        settings.update(outdir=outdir.get(), engine=engine.get())
        keystore.save_key(settings, api_key)
        page = current.get()
        if page == "settings":
            save_settings(settings)
            refresh_status()
            write_log("Settings saved.")
            status.configure(text="Settings saved.")
            return
        if engine.get() == "claude" and not api_key:
            tell("Connect Claude first (Settings, Get my key, then Paste key; you only do this once), or "
                 "choose another engine.")
            go("settings")
            return
        if engine.get() == "local" and ai["running"]:
            tell("The free AI is still downloading. Press Start again when it is ready (the bottom left corner "
                 "shows how far it is), or choose None as the engine in Settings for this job.")
            return
        if engine.get() == "local" and ai["state"] != "ready":
            if not ask(f"The free AI is not on this computer yet. It is a one-time download of about "
                       f"{ai['gb'] or 3.4:g} GB; the job starts with it and carries on by itself.",
                       "Download and start", "Not now"):
                return
        if page == "subtitles":
            if not Path(video.get()).is_file():
                tell("Choose a video file first, or drop one on the window.")
                return
            targets = [c for c, v in tvars.items() if v.get()]
            if targets and engine.get() == "none":
                if not ask("Translation needs Claude or the free AI. Continue without translations?",
                           "Continue", "Go back"):
                    return
                targets = []
            a = {"video": video.get(), "outdir": outdir.get(), "targets": targets, "sdh": sdh.get(),
                 "kids": kids.get(), "cast": cast.get("1.0", "end").strip(),
                 "spoken": None if spoken.get() == "Detect automatically" else langs[spoken.get()]}
            settings.update(spoken=spoken.get(), sdh=sdh.get(), targets=targets)
            files = [video.get()] + [f for f in more["video"] if Path(f).is_file()]
            start_batch("subtitles", [({**a, "video": f}, Path(f).name) for f in files])
        else:
            if not Path(script.get()).is_file():
                tell("Choose a script file first, or drop one on the window.")
                return
            if not (do_bd.get() or do_cov.get()):
                tell("Tick the breakdown, the coverage or both.")
                return
            a = {"script": script.get(), "outdir": outdir.get(), "ppd": number(ppd, 5),
                 "lpd": int(number(lpd, 3)), "bd": do_bd.get(), "cov": do_cov.get()}
            settings.update(do_breakdown=a["bd"], do_coverage=a["cov"], pages_per_day=a["ppd"],
                            locations_per_day=a["lpd"])
            files = [script.get()] + [f for f in more["script"] if Path(f).is_file()]
            start_batch("scripts", [({**a, "script": f}, Path(f).name) for f in files])

    def on_teach():
        if busy():
            return
        folder = filedialog.askdirectory(title="Choose the results folder you corrected")
        if folder:
            start_batch("teach", [({"folder": folder}, "Learning from " + Path(folder).name)])

    # ---------------- settings: test buttons
    def check_in_background(fn, lbl, then=None):
        lbl.configure(text="Checking...", fg=B.MUTE)

        def run_check():
            try:
                ok, msg = fn()
            except Exception as e:  # shown next to the button
                ok, msg = False, friendly_error(e)[:160]
            root.after(0, lambda: lbl.configure(text=("✓ " if ok else "✕ ") + msg,
                                                fg=B.GOOD if ok else "#ff6b6b"))
            if then is not None:
                root.after(0, lambda: then(ok))
        threading.Thread(target=run_check, daemon=True).start()

    def test_key(k: str | None = None):
        k = (k if k is not None else key.get()).strip()
        if not k:
            return False, "Paste a key first."
        if not keystore.looks_like_key(k):
            return False, "That isn't a Claude API key (they start with sk-ant-). Copy it again."
        import anthropic
        anthropic.Anthropic(api_key=k).models.list(limit=1)
        return True, "Connected. Claude is ready."

    KEY_PAGE = "https://platform.claude.com/keys/api-keys"

    def connect(k: str, lbl, done=None):
        """Check a key; if Claude accepts it, keep it safely and switch the engine to Claude."""
        k = k.strip()

        def after(ok: bool):
            if ok:
                key.set(k)
                keystore.save_key(settings, k)
                engine.set("claude")
                settings["engine"] = "claude"
                save_settings(settings)
                refresh_status()
                if done:
                    done()
        check_in_background(lambda: test_key(k), lbl, after)

    def paste_key(lbl, done=None):
        try:
            k = root.clipboard_get()
        except tk.TclError:
            k = ""
        if not k.strip():
            lbl.configure(text="✕ Nothing copied yet. Copy the key on the key page first.", fg="#ff6b6b")
            return
        connect(k, lbl, done)

    def disconnect():
        key.set("")
        keystore.save_key(settings, "")
        if engine.get() == "claude":
            engine.set("none")
        settings["engine"] = engine.get()
        save_settings(settings)
        key_msg.configure(text="Disconnected. The key was removed from this computer.", fg=B.MUTE)

    key_row = ttk.Frame(key_card.body)
    key_row.pack(fill="x", pady=(10, 0))
    key_msg = tk.Label(key_card.body, bg=BG, fg=B.MUTE, font=F["small"], anchor="w", justify="left",
                       wraplength=260)
    ttk.Button(key_row, text="Get my key", command=lambda: webbrowser.open(KEY_PAGE)).pack(side="left")
    ttk.Button(key_row, text="Paste key", style="Accent.TButton",
               command=lambda: paste_key(key_msg)).pack(side="left", padx=(8, 0))
    ttk.Button(key_row, text="Test", command=lambda: connect(key.get(), key_msg)).pack(side="left", padx=(8, 0))
    disc = ttk.Button(key_row, text="Disconnect", command=disconnect)
    key_msg.pack(anchor="w", pady=(6, 0))

    def show_connection(*_):
        if key.get().strip():
            where = (("your Mac's Keychain" if MAC else "Windows Credential Manager")
                     if keystore.secure_store_available() else "this computer")
            conn_lbl.configure(text=f"✓  Connected  ·  key kept in {where}", fg=B.GOOD)
            disc.pack(side="left", padx=(8, 0))
        else:
            conn_lbl.configure(text="Not connected", fg=B.MUTE)
            disc.pack_forget()
    key.trace_add("write", show_connection)
    show_connection()

    # ---------------- connecting Claude (a key, pasted once)
    def connect_dialog():
        win, w = dialog("Connect Claude", 520)
        tk.Label(w, text="Connect Claude (one time)", bg=BG, fg=B.INK, font=F["h1"]).pack(anchor="w")
        tk.Label(w, text="The app uses the API credit on your Claude account to review, translate and write "
                         "coverage. You do this once; the app keeps the key safely on this computer.",
                 bg=BG, fg=B.MUTE, font=F["body"], justify="left", wraplength=460).pack(anchor="w", pady=(6, 16))
        for n_, text_ in enumerate(("Press Get my key. Your browser opens your Claude key page.",
                                    "Sign in if asked, press Create key (if it asks how to connect, choose Continue with an API key), name it Scriptline, then Copy.",
                                    "Come back here and press Paste key and connect."), 1):
            rowf = tk.Frame(w, bg=BG)
            rowf.pack(anchor="w", pady=3)
            tk.Label(rowf, text=str(n_), bg=B.ACCENT, fg="#111", font=F["bold"], width=2).pack(side="left")
            tk.Label(rowf, text=text_, bg=BG, fg=B.INK, font=F["body"], justify="left",
                     wraplength=420).pack(side="left", padx=(10, 0))
        btns = tk.Frame(w, bg=BG)
        btns.pack(anchor="w", pady=(18, 0))
        msg = tk.Label(w, bg=BG, fg=B.MUTE, font=F["small"], justify="left", wraplength=460, anchor="w")
        ttk.Button(btns, text="Get my key", command=lambda: webbrowser.open(KEY_PAGE)).pack(side="left")
        ArtButton(btns, text="Paste key and connect", height=34, fit=True,
                  command=lambda: paste_key(msg, lambda: win.after(1200, win.destroy))).pack(side="left")
        ttk.Button(btns, text="Not now", command=win.destroy).pack(side="left")
        msg.pack(anchor="w", pady=(12, 0))
        win.place_now()
        win.grab_set()

    # ---------------- first start: choose the AI (free on this computer, or Claude)
    def welcome():
        settings["welcomed"] = settings["welcomed_ai"] = True
        save_settings(settings)
        win, w = dialog("Welcome to " + APP_NAME, 560)
        tk.Label(w, text="Choose your AI", bg=BG, fg=B.INK, font=F["h1"]).pack(anchor="w")
        tk.Label(w, text="It reviews the subtitles, translates, checks the breakdown and writes the coverage. "
                         "You can change it in Settings at any time.",
                 bg=BG, fg=B.MUTE, font=F["body"], justify="left", wraplength=500).pack(anchor="w", pady=(6, 14))

        def panel(title: str, tag: str, text: str) -> tk.Frame:
            box = tk.Frame(w, bg=BG, highlightthickness=1, highlightbackground=B.CARD_EDGE)
            box.pack(fill="x", pady=(0, 10))
            inner = tk.Frame(box, bg=BG)
            inner.pack(fill="x", padx=16, pady=14)
            top = tk.Frame(inner, bg=BG)
            top.pack(fill="x")
            tk.Label(top, text=title, bg=BG, fg=B.INK, font=F["h2"]).pack(side="left")
            tk.Label(top, text=tag, bg=BG, fg=B.ACCENT_2, font=F["small"]).pack(side="left", padx=(10, 0), pady=(3, 0))
            tk.Label(inner, text=text, bg=BG, fg=B.MUTE, font=F["body"], justify="left",
                     wraplength=468).pack(anchor="w", pady=(4, 10))
            return inner

        free = panel("Free AI on this computer", "NO ACCOUNT NEEDED",
                     "Free and private: it runs on this computer and nothing is sent anywhere. Slower and less "
                     "sharp than Claude, and fastest with a graphics card.")
        size = tk.Label(free, bg=BG, fg=B.MUTE, font=F["small"], anchor="w", justify="left", wraplength=468)
        meter = Meter(free)
        go_free = ArtButton(free, text="Set up free AI", height=34, fit=True,
                            command=lambda: ai_setup(lambda: win.after(1400, win.destroy)
                                                     if ai["state"] == "ready" and win.winfo_exists() else None))
        size.pack(fill="x", anchor="w")
        go_free.pack(anchor="w", pady=(6, 0))
        claude = panel("Claude", "BEST RESULTS",
                       "The sharpest reviews, translations and coverage. Uses the API credit on your Claude "
                       "account: you paste a key once.")

        def to_claude():
            win.destroy()
            connect_dialog()
        ttk.Button(claude, text="Connect Claude", command=to_claude).pack(anchor="w")
        foot = tk.Frame(w, bg=BG)
        foot.pack(fill="x", pady=(4, 0))
        later = ttk.Button(foot, text="Not now", command=win.destroy)
        later.pack(side="left")
        tk.Label(foot, text="While it downloads you can close this and keep working.", bg=BG, fg="#5d636b",
                 font=F["small"]).pack(side="left", padx=(12, 0))

        def show():
            size.configure(text=ai_line(), fg="#ff6b6b" if ai["error"] and not ai["running"] else
                           B.GOOD if ai["state"] == "ready" and not ai["running"] else B.MUTE)
            if ai["running"]:
                meter.set(ai["part"])
                meter.pack(fill="x", pady=(8, 2), after=size)
                go_free.pack_forget()
                later.configure(text="Close")
            else:
                meter.pack_forget()
                if ai["state"] == "ready":
                    go_free.pack_forget()
                    later.configure(text="Done")
                else:
                    go_free.configure(text="Try again" if ai["error"] else "Set up free AI")
                    go_free.pack(anchor="w", pady=(6, 0))
        ai["watch"].append(show)
        show()
        win.place_now()
        win.grab_set()
    shown_jobs: list = []  # (delay, what to do) once the window is on screen, after the opening card

    def when_shown(ms: int, job) -> None:
        shown_jobs.append((ms, job))
    if not key.get().strip() and not settings.get("welcomed_ai") and not os.environ.get("TOOLKIT_GUI_SHOT"):
        when_shown(600, welcome)   # also once for people who had the app before it had a free AI
    if os.environ.get("TOOLKIT_GUI_WELCOME"):
        when_shown(400, welcome)
    # ---------------- drag and drop files onto the window
    VIDEO_EXT = {e.strip("*") for e in VIDEO_TYPES[0][1].split()}
    SCRIPT_EXT = {e.strip("*") for e in SCRIPT_TYPES[0][1].split()}

    def dropped(event):
        got: dict[str, list[str]] = {"video": [], "script": []}
        for f in root.tk.splitlist(event.data):
            ext = Path(f).suffix.lower()
            if ext in VIDEO_EXT:
                got["video"].append(f)
            elif ext in SCRIPT_EXT:
                got["script"].append(f)
            else:
                write_log(f"Can't use {Path(f).name}: drop a video or a script.")
        for what, var, page in (("video", video, "subtitles"), ("script", script, "scripts")):
            if got[what]:
                more[what][:] = got[what][1:]
                var.set(got[what][0])
                go(page)
        return event.action
    if hasattr(root, "drop_target_register"):
        try:
            from tkinterdnd2 import DND_FILES
            def lit(event, on: bool):
                page = current.get()
                for what, heat in zones.items():
                    heat(on and page == ("subtitles" if what == "video" else "scripts"))  # type: ignore[operator]
                return event.action
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<DropEnter>>", lambda e: lit(e, True))
            root.dnd_bind("<<DropLeave>>", lambda e: lit(e, False))
            root.dnd_bind("<<Drop>>", lambda e: (lit(e, False), dropped(e))[1])
        except Exception:
            pass

    # ---------------- keyboard shortcuts and closing the window
    def shortcut_open(_=None):
        if current.get() == "settings":
            return
        what, var = ("video", video) if current.get() == "subtitles" else ("script", script)
        kinds = VIDEO_TYPES if what == "video" else SCRIPT_TYPES
        ps = filedialog.askopenfilenames(title=f"Choose the {what}", filetypes=kinds)
        if ps:
            more[what][:] = list(ps[1:])
            var.set(ps[0])
    mod = "Command" if MAC else "Control"   # a Mac's shortcuts use the Command key
    root.bind_all(f"<{mod}-o>", shortcut_open)
    root.bind_all(f"<{mod}-Return>", lambda e: on_start())
    for n_, page_ in enumerate(("subtitles", "scripts", "settings"), 1):
        root.bind_all(f"<{mod}-Key-{n_}>", lambda e, p=page_: go(p))

    def on_close():
        if state["proc"] is not None:
            if not ask("A job is still running. Stop it and close the app?", "Stop and close", "Keep it running"):
                return
            state["queue"] = []
            state["proc"].terminate()
        keystore.save_key(settings, key.get())
        settings.update(outdir=outdir.get(), engine=engine.get(),
                        geometry=frame.geometry() if own_frame or root.state() == "normal"
                        else settings.get("geometry"),
                        zoomed=frame.maximised if own_frame else root.state() == "zoomed")
        save_settings(settings)
        try:   # the free AI's engine was started by the app: it goes when the app goes
            from . import local_ai
            local_ai.stop()
        except Exception:
            pass
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", on_close)
    quit_app["do"] = on_close
    if MAC:  # Quit in the menu bar or the Dock closes the app the same careful way
        try:
            root.createcommand("tk::mac::Quit", on_close)
            root.createcommand("tk::mac::ReopenApplication", lambda: (root.deiconify(), root.lift()))
        except Exception:
            pass
    if settings.get("zoomed") and not os.environ.get("TOOLKIT_GUI_SIZE"):
        if own_frame:
            when_shown(200, frame.toggle)
        elif sys.platform.startswith("win") or MAC:
            root.state("zoomed")

    teach_btn.configure(command=on_teach)
    start.configure(command=on_start)
    cancel.configure(command=on_cancel)
    write_log("Ready.")
    ai_check()
    render_recent()
    go(current.get())
    root.after(150, pump)
    _windows_polish(root)
    if os.environ.get("TOOLKIT_GUI_TOUR"):  # the build checks the window frame with this: see gui-preview.yml
        def tour():
            def say(what: str):
                print(f"TOUR {what}: geometry={root.geometry()} maximised={frame.maximised} "
                      f"shown={root.winfo_viewable()}", flush=True)
            for ms, what, step in ((5000, "maximise", frame.toggle), (9000, "back to normal", frame.toggle),
                                   (10000, "minimise", lambda: chrome.minimise(root)),
                                   (13000, "restore", lambda: chrome.restore(root)),
                                   (16000, "question", lambda: print("TOUR answer:", ask(
                                       "Stop this job? Files already written are kept.", "Stop the job", "Keep going"),
                                       flush=True))):
                root.after(ms, lambda w=what, s=step: (say("before " + w), s()))
                root.after(ms + 900, lambda w=what: say("after " + w))

            def where_is_dialog():
                d = root.grab_current()
                print(f"TOUR dialog at {d.winfo_rootx()},{d.winfo_rooty()} size {d.winfo_width()}x{d.winfo_height()}; "
                      f"main window at {root.winfo_rootx()},{root.winfo_rooty()}; dialog has the keyboard: "
                      f"{chrome.is_active(d)}" if d else "TOUR no dialog", flush=True)

            def close_dialogs():
                for child in root.winfo_children():
                    if isinstance(child, tk.Toplevel):
                        child.destroy()
                say("dialogs closed")
            root.bind_all("<ButtonPress-1>", lambda e: print(
                f"TOUR mouse pressed at {e.x_root},{e.y_root} on {e.widget}", flush=True), add="+")
            root.after(17500, where_is_dialog)
            root.after(19500, close_dialogs)
            print("TOUR started", flush=True)  # the build script starts its clock on this
            root.after(24000, lambda: say("after being moved by the title bar"))
            root.after(28000, lambda: say("after being resized by the corner"))
        when_shown(0, tour)
    if os.environ.get("TOOLKIT_GUI_SHOT"):  # used to check the design: save a picture and close
        def shot():
            from PIL import ImageGrab
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(
                os.environ["TOOLKIT_GUI_SHOT"])
            proc = state["proc"]
            if proc is not None:
                proc.terminate()
            root.destroy()
        page = os.environ.get("TOOLKIT_GUI_PAGE")
        if page:
            root.after(300, lambda: go(page))
        demo = os.environ.get("TOOLKIT_GUI_DEMO")  # a script to run, to see progress and results
        if demo:
            def run_demo():
                files = demo.split(os.pathsep)
                what, var, page = (("video", video, "subtitles") if Path(files[0]).suffix.lower() in VIDEO_EXT
                                   else ("script", script, "scripts"))
                more[what][:] = files[1:]
                var.set(files[0])
                go(page)
                on_start()
            root.after(500, run_demo)
        root.after(int(os.environ.get("TOOLKIT_GUI_SHOT_MS", 1500)), shot)

    def shown():
        for ms, job in shown_jobs:
            root.after(ms, job)
    if splash:
        def reveal():  # the opening card is done: the window fades in under it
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
        import time
        import tkinter as tk

        from PIL import ImageTk

        from . import art, chrome
        self.root, self.t0, self.part = root, time.time(), 0.0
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
        self.pic = ImageTk.PhotoImage(art.splash(w, h, app_version(), s))
        c.create_image(0, 0, anchor="nw", image=self.pic)
        self.bw, self.bh = round(240 * s), max(3, round(4 * s))
        self.bar = c.create_image((w - self.bw) // 2, h - round(58 * s), anchor="nw")
        self.fill = None
        chrome.round_corners(top)
        self.step(0.1)
        if os.environ.get("TOOLKIT_GUI_TOUR"):
            print("TOUR splash", flush=True)

    def step(self, part: float) -> None:
        """Move the loading line on (called at milestones while the window is built)."""
        from PIL import ImageTk

        from . import art
        self.part = part
        self.fill = ImageTk.PhotoImage(art.filled(self.bw, self.bh, None, part))
        self.canvas.itemconfigure(self.bar, image=self.fill)
        try:
            self.top.update()
        except Exception:
            pass

    def finish(self, then) -> None:
        """Run the line to the end (the card stays up at least a moment), show the window, fade out."""
        import time
        hold = float(os.environ.get("TOOLKIT_GUI_SPLASH_MS", 1400)) / 1000
        t1 = time.time()
        span = max(0.55, hold - (t1 - self.t0))
        first = self.part

        def run():
            u = min(1.0, (time.time() - t1) / span)
            self.step(first + (1 - first) * u * u * (3 - 2 * u))
            if u < 1:
                self.root.after(16, run)
                return
            shot = os.environ.get("TOOLKIT_GUI_SPLASH_SHOT")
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


def _child(kind: str, a: dict, env: dict, q) -> None:
    """Runs one job in its own process and reports back through the queue."""
    for k, v in env.items():
        if v:
            os.environ[k] = v
        else:
            os.environ.pop(k, None)
    setup_bundled_tools()

    def log(m: str) -> None:
        q.put(("log", m))
    try:
        if kind == "subtitles":
            from .job import run_job
            s = run_job(a["video"], a["outdir"], a["spoken"], a["targets"], a["sdh"], a["kids"], a["cast"], log)
        elif kind == "scripts":
            from .script_job import run_script_job
            s = run_script_job(a["script"], a["outdir"], a["ppd"], a["lpd"], a["bd"], a["cov"], log)
        else:
            from .script_job import teach_from_folder
            log("Starting to learn from your corrections")
            s = {"folder": a["folder"], "taught": teach_from_folder(a["folder"], log)}
        log(f"Your files are in: {s['folder']}")
        q.put(("done", s))
    except Exception as e:  # reported in the window
        q.put(("error", friendly_error(e), traceback.format_exc()))


def friendly_error(e: Exception) -> str:
    """What went wrong, in words someone who isn't technical can act on."""
    text = str(e) or e.__class__.__name__
    low, kind = text.lower(), e.__class__.__name__
    if isinstance(e, PermissionError):
        return ("A file the app needs to write is open in another program (often Excel) or is read-only. "
                "Close it and press Start again.")
    if kind == "AuthenticationError" or "invalid x-api-key" in low or "authentication_error" in low:
        return "Claude refused the API key. Copy it again from your key page (Get my key), or create a new one."
    if "credit balance is too low" in low or "billing" in low and "anthropic" in low:
        return ("Your Claude API account is out of credit. Add credit (or claim your plan's monthly credit) at "
                "platform.claude.com, then press Start again.")
    if kind in ("RateLimitError", "OverloadedError", "InternalServerError") or "overloaded" in low:
        return "Claude is busy right now. Wait a minute and press Start again."
    if kind in ("APIConnectionError", "ConnectError", "ConnectionError") or "connection" in low and "refused" in low:
        return ("Couldn't reach the thinking engine. Check the internet connection, or set the free AI up "
                "again in Settings if you use it.")
    if isinstance(e, FileNotFoundError) and "ffmpeg" in low:
        return "The video tools are missing. Reinstall Scriptline."
    if isinstance(e, FileNotFoundError):
        return f"A file could not be found: {getattr(e, 'filename', None) or text}"
    if kind == "PdfReadError" or "pdf" in low and ("encrypt" in low or "password" in low):
        return "This PDF can't be read (it may be password protected). Export it again without a password."
    return text


def selftest(video: str, out: str, log_file: str) -> int:
    """Headless run used by the build check: `Scriptline.exe --selftest video out log.txt`."""
    setup_bundled_tools()
    with open(log_file, "w", encoding="utf-8") as fh:
        def log(m: str) -> None:
            fh.write(m + "\n")
            fh.flush()
        try:
            from .job import run_job
            s = run_job(video, out, "en", [], sdh=True, log=log)
            ok = bool(s["languages"]) and all(Path(p).stat().st_size > 0 for f in s["languages"].values()
                                              for p in f.values())
            log("SELFTEST " + ("OK" if ok else "FAILED"))
            return 0 if ok else 1
        except Exception:
            log(traceback.format_exc())
            log("SELFTEST FAILED")
            return 1


def selftest_script(script: str, out: str, log_file: str) -> int:
    """Headless check of the Scripts tab: `Scriptline.exe --selftest-script script out log.txt`."""
    with open(log_file, "w", encoding="utf-8") as fh:
        def log(m: str) -> None:
            fh.write(m + "\n")
            fh.flush()
        try:
            from .learning import Lessons
            from .script_job import run_script_job
            from . import keystore
            if sys.platform.startswith("win"):  # the key must land in Windows Credential Manager
                if not keystore.secure_store_available():
                    raise RuntimeError("Windows Credential Manager is not available to the app")
                import keyring
                keyring.set_password(keystore.SERVICE, "selftest", "sk-ant-selftest")
                ok_kr = keyring.get_password(keystore.SERVICE, "selftest") == "sk-ant-selftest"
                keyring.delete_password(keystore.SERVICE, "selftest")
                if not ok_kr:
                    raise RuntimeError("could not read back a test key from Credential Manager")
                log("Credential Manager: OK")
            if MAC:  # the Keychain is used when the Mac lets the app in; otherwise the key stays in settings
                try:
                    import keyring
                    keyring.set_password(keystore.SERVICE, "selftest", "sk-ant-selftest")
                    ok_kr = keyring.get_password(keystore.SERVICE, "selftest") == "sk-ant-selftest"
                    keyring.delete_password(keystore.SERVICE, "selftest")
                    log("Keychain: " + ("OK" if ok_kr else "could not read the test key back"))
                except Exception as e:
                    log(f"Keychain: not usable here ({type(e).__name__}: {e})")
            if sys.platform.startswith("win") or MAC:  # the packaged app can fetch and run the free AI's engine
                import urllib.request
                from . import local_ai
                os.environ["TOOLKIT_AI_DIR"] = str(Path(out).resolve() / "free ai")
                engine_dir = local_ai.install(gpu=None)
                size = sum(f.stat().st_size for f in engine_dir.rglob("*") if f.is_file()) / 1e6
                with urllib.request.urlopen(local_ai.start() + "/api/version", timeout=10) as r:
                    version = json.load(r).get("version")
                local_ai.stop()
                del os.environ["TOOLKIT_AI_DIR"]
                log(f"Free AI engine: OK (version {version}, {size:.0f} MB on disk, started and stopped)")
            lessons = Lessons.load()
            log(f"Shipped lessons found: {len(lessons.all['breakdown']['add'])} breakdown, "
                f"{len(lessons.all['subtitles'].get('en', {}))} subtitle")
            if not lessons.all["breakdown"]["add"]:
                raise RuntimeError("the shipped lessons are missing from the app")
            s = run_script_job(script, out, log=log)
            # the window runs jobs in a second process: check that works in the packaged app too
            import multiprocessing as mp
            ctx = mp.get_context("spawn")
            q = ctx.Queue()
            a = {"script": script, "outdir": str(Path(out) / "window"), "ppd": 5.0, "lpd": 3, "bd": True,
                 "cov": True}
            proc = ctx.Process(target=_child, args=("scripts", a, {"TOOLKIT_ENGINE": "none"}, q), daemon=True)
            proc.start()
            msg = ("log", "")
            while msg[0] == "log":
                msg = q.get(timeout=300)
                if msg[0] == "log":
                    log("  [window job] " + msg[1])
            proc.join(30)
            if msg[0] != "done":
                raise RuntimeError("window job failed: " + str(msg[1:]))
            log("Window job in its own process: OK")
            folder = Path(s["folder"])
            need = ["Breakdown and schedule.xlsx", "Breakdown and schedule.html", "READ ME FIRST.txt"]
            ok = s["scenes"] > 0 and all((folder / n).stat().st_size > 0 for n in need)
            log("SELFTEST " + ("OK" if ok else "FAILED"))
            return 0 if ok else 1
        except Exception:
            log(traceback.format_exc())
            log("SELFTEST FAILED")
            return 1
