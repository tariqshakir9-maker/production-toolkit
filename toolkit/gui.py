"""Production Toolkit: the Windows app window.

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

APP_NAME = "Production Toolkit"
SETTINGS = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "ProductionToolkit" / "settings.json"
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


def _ui_fonts(tkfont) -> tuple[str, str, str]:
    have = set(tkfont.families())
    pick = lambda *names: next((n for n in names if n in have), "TkDefaultFont")  # noqa: E731
    return (pick("Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"),
            pick("Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"),
            pick("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New"))


def _windows_polish(root) -> None:
    """Dark title bar on Windows 10/11 (cosmetic; ignored elsewhere)."""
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
    from tkinter import filedialog, messagebox, ttk
    from tkinter import font as tkfont

    from . import brand as B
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
    root.geometry(os.environ.get("TOOLKIT_GUI_SIZE", "1280x820"))
    root.minsize(1140, 720)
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
    F = {"body": (ui, 10), "small": (ui, 9), "bold": (ui, 10, "bold"), "h1": (display, 20, "bold"),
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
    try:
        from PIL import ImageTk
        icon_img = ImageTk.PhotoImage(B.logo(256))
        root.iconphoto(True, icon_img)
        mark_img = ImageTk.PhotoImage(B.logo(44))
    except Exception:
        icon_img = mark_img = None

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

    # ------------------------------------------------------------ layout: rail | content | run panel
    root.columnconfigure(1, weight=1)
    root.rowconfigure(0, weight=1)
    rail = tk.Frame(root, bg=B.SIDEBAR, width=236)
    rail.grid(row=0, column=0, sticky="nsw")
    rail.grid_propagate(False)
    content = ttk.Frame(root, padding=(28, 22, 18, 22))
    content.grid(row=0, column=1, sticky="nsew")
    content.columnconfigure(0, weight=1)
    content.rowconfigure(1, weight=1)
    run = ttk.Frame(root, padding=(10, 22, 24, 22))
    run.grid(row=0, column=2, sticky="nse")

    # brand
    top = tk.Frame(rail, bg=B.SIDEBAR)
    top.pack(fill="x", padx=18, pady=(22, 26))
    if mark_img:
        tk.Label(top, image=mark_img, bg=B.SIDEBAR).pack(side="left")
    words = tk.Frame(top, bg=B.SIDEBAR)
    words.pack(side="left", padx=(10, 0))
    tk.Label(words, text="Production", font=F["brand"], fg=B.INK, bg=B.SIDEBAR).pack(anchor="w")
    tk.Label(words, text="Toolkit", font=F["brand"], fg=B.ACCENT, bg=B.SIDEBAR).pack(anchor="w")

    # pages
    header = ttk.Frame(content)
    header.grid(row=0, column=0, sticky="ew", pady=(0, 16))
    title_lbl = ttk.Label(header, style="H1.TLabel")
    title_lbl.pack(anchor="w")
    sub_lbl = mute_label(header, font=F["body"])
    sub_lbl.pack(anchor="w", pady=(2, 0))
    # the pages scroll when the window is too short for them (small laptop screens)
    view = tk.Canvas(content, bg=BG, highlightthickness=0, bd=0)
    view.grid(row=1, column=0, sticky="nsew")
    vbar = ttk.Scrollbar(content, orient="vertical", command=view.yview)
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
            view.yview_scroll(int(-e.delta / 120) if e.delta else (1 if e.num == 5 else -1), "units")
    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        view.bind_all(seq, lambda e: wheel(e) if str(e.widget).startswith(str(content)) else None)
    pages: dict[str, ttk.Frame] = {}
    for name in ("subtitles", "scripts", "settings"):
        f = ttk.Frame(stack)
        f.grid(row=0, column=0, sticky="nsew")
        f.columnconfigure(0, weight=1, uniform="c")
        f.columnconfigure(1, weight=1, uniform="c")
        pages[name] = f
    TITLES = {"subtitles": ("Subtitles", "From the video to timed, checked subtitles in SRT, WebVTT and TTML."),
              "scripts": ("Scripts", "Breakdown, stripboard, shooting schedule, Day Out of Days and coverage."),
              "settings": ("Settings", "Thinking engine, Claude key, results folder and what the app has learned.")}

    # ---------------- Subtitles page
    video = tk.StringVar()
    spoken = tk.StringVar(value=settings.get("spoken", "Detect automatically"))
    sdh = tk.BooleanVar(value=settings.get("sdh", False))
    kids = tk.BooleanVar(value=False)

    def file_card(parent, title, var, kinds, what, hint):
        c = card(parent, title)
        row = ttk.Frame(c.body)
        row.pack(fill="x")
        name = ttk.Label(row, text=f"Choose or drop a {what}", style="File.TLabel")
        name.pack(side="left", anchor="w")
        where = mute_label(c.body, text=hint)
        where.pack(anchor="w", pady=(2, 0))

        def choose():
            p = filedialog.askopenfilename(title=f"Choose the {what}", filetypes=kinds)
            if p:
                var.set(p)

        def shown(*_):
            p = Path(var.get())
            if p.is_file():
                size = p.stat().st_size
                name.configure(text="✓  " + p.name)
                where.configure(text=f"{p.parent}  ·  {size / 1e6:,.1f} MB" if size > 1e6 else str(p.parent))
        var.trace_add("write", shown)
        ttk.Button(row, text=f"Choose {what}...", command=choose).pack(side="right")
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
                                                    "again. Needs Claude or the local model.")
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
    key = tk.StringVar(value=settings.get("api_key", ""))
    outdir = tk.StringVar(value=settings.get("outdir") or str(Path.home() / "Documents" / "Production Toolkit"))
    ENGINES = [("claude", "Claude", "Best results. Needs a Claude API key; a script or an episode usually "
                                    "costs well under a few dollars."),
               ("local", "Local model on this computer", "Free and offline, using the Ollama program. Weaker "
                                                         "than Claude and slow without a graphics card."),
               ("none", "None", "Machine drafts plus the lessons the app has learned.")]
    engine = tk.StringVar(value=settings.get("engine") or ("claude" if key.get() else "none"))
    c = engine_card = card(pages["settings"], "Thinking engine",
                           "Who reviews the subtitles, translates, checks the breakdown and writes the coverage.")
    c.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12), rowspan=2)
    for val, label, desc in ENGINES:
        ttk.Radiobutton(c.body, text=label, value=val, variable=engine).pack(anchor="w", pady=(6, 0))
        note(c.body, desc, padx=(28, 0))
    link(c.body, "Get Ollama (free)", "https://ollama.com/download").pack(anchor="w", padx=(28, 0), pady=(8, 0))
    c = key_card = card(pages["settings"], "Claude API key")
    c.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 12))
    ttk.Entry(c.body, textvariable=key, show="•").pack(fill="x")
    link(c.body, "Get a key at console.anthropic.com",
         "https://console.anthropic.com/settings/keys").pack(anchor="w", pady=(8, 0))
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
    nav_items: dict[str, tuple] = {}
    current = tk.StringVar(value=settings.get("page", "subtitles") if settings.get("page") in pages
                           else "subtitles")
    NAV = [("subtitles", "Subtitles", "Video to delivery"), ("scripts", "Scripts", "Breakdown and coverage"),
           ("settings", "Settings", "Engine and folders")]

    def paint_nav():
        for name, (row, bar, t1, t2) in nav_items.items():
            on = name == current.get()
            bgc = "#1b1d21" if on else B.SIDEBAR
            for w in (row, t1, t2):
                w.configure(bg=bgc)
            bar.configure(bg=B.ACCENT if on else bgc)
            t1.configure(fg=B.INK if on else "#c9ccd1", font=F["navb"] if on else F["nav"])

    def go(name: str):
        current.set(name)
        for n, f in pages.items():
            if n == name:
                f.grid()
            else:
                f.grid_remove()
        view.yview_moveto(0)
        title_lbl.configure(text=TITLES[name][0])
        sub_lbl.configure(text=TITLES[name][1])
        start.configure(text=("Start subtitles" if name == "subtitles" else
                                                     "Start script job" if name == "scripts" else "Save settings"))
        settings["page"] = name
        paint_nav()
        refresh_status()

    for name, t, sub in NAV:
        row = tk.Frame(rail, bg=B.SIDEBAR, cursor="hand2")
        row.pack(fill="x", padx=10, pady=2)
        bar = tk.Frame(row, width=4, bg=B.SIDEBAR)
        bar.pack(side="left", fill="y")
        t1 = tk.Label(row, text=t, bg=B.SIDEBAR, fg=B.INK, font=F["nav"], anchor="w")
        t1.pack(anchor="w", padx=(14, 8), pady=(8, 0))
        t2 = tk.Label(row, text=sub, bg=B.SIDEBAR, fg=B.MUTE, font=F["small"], anchor="w")
        t2.pack(anchor="w", padx=(14, 8), pady=(0, 8))
        nav_items[name] = (row, bar, t1, t2)
        for w in (row, t1, t2):
            w.bind("<Button-1>", lambda e, n=name: go(n))

    foot = tk.Frame(rail, bg=B.SIDEBAR)
    foot.pack(side="bottom", fill="x", padx=24, pady=22)
    eng_line = tk.Frame(foot, bg=B.SIDEBAR)
    eng_line.pack(anchor="w")
    dot = tk.Canvas(eng_line, width=10, height=10, bg=B.SIDEBAR, highlightthickness=0)
    dot.pack(side="left", pady=(2, 0))
    eng_lbl = tk.Label(eng_line, bg=B.SIDEBAR, fg=B.INK, font=F["small"])
    eng_lbl.pack(side="left", padx=(6, 0))
    les_lbl = tk.Label(foot, bg=B.SIDEBAR, fg=B.MUTE, font=F["small"])
    les_lbl.pack(anchor="w", pady=(4, 0))
    tk.Label(foot, text=f"Version {app_version()}", bg=B.SIDEBAR, fg="#5d636b",
             font=F["small"]).pack(anchor="w", pady=(10, 0))
    for w in (eng_line, eng_lbl, dot):
        w.bind("<Button-1>", lambda e: go("settings"))

    def refresh_status(*_):
        e = engine.get()
        label = {"claude": "Engine: Claude", "local": "Engine: local model", "none": "Engine: none"}[e]
        ok = (e == "claude" and key.get().strip()) or e == "local"
        colour = B.GOOD if ok else (B.WARN if e == "claude" else B.MUTE)
        if e == "claude" and not key.get().strip():
            label += " (no key)"
        eng_lbl.configure(text=label)
        dot.delete("all")
        dot.create_oval(1, 1, 9, 9, fill=colour, outline=colour)
        n = lessons_known()
        les_lbl.configure(text=f"{n} lesson{'s' if n != 1 else ''} learned")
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

    # ---------------- run panel
    run.columnconfigure(0, weight=1)
    run.rowconfigure(4, weight=1)
    rc = ttk.Frame(run, style="Card.TFrame", padding=(18, 16))
    rc.grid(row=0, column=0, sticky="ew")
    mute_label(rc, text="Results go to").pack(anchor="w")
    out_lbl = ttk.Label(rc, textvariable=outdir, wraplength=280, justify="left")
    out_lbl.pack(anchor="w", pady=(2, 12))
    start = ttk.Button(rc, text="Start", style="Big.Accent.TButton")
    start.pack(fill="x")
    cancel = ttk.Button(rc, text="Cancel")
    bar = ttk.Progressbar(rc, mode="indeterminate")
    status = mute_label(rc, text="Drop a video or script anywhere on this window, or choose one.",
                        justify="left", wraplength=280)
    status.pack(anchor="w", pady=(10, 0))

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
    res_head = tk.Label(res_card, bg=BG, fg=B.INK, font=(display, 18, "bold"), anchor="w", justify="left")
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
        logbox.configure(state="normal")
        logbox.insert("end", time.strftime("%H:%M  "), "time")
        logbox.insert("end", msg + "\n", tag)
        logbox.see("end")
        logbox.configure(state="disabled")

    # ---------------- step tracker
    state: dict = {"proc": None, "q": None, "t0": 0.0, "steps": [], "active": -1, "kind": "", "name": ""}
    MARK = {"todo": ("○", B.MUTE), "run": ("●", B.ACCENT), "done": ("✓", B.GOOD), "fail": ("✕", "#ff6b6b"),
            "skip": ("–", B.MUTE)}

    def plan(kind: str, a: dict) -> list[tuple[str, list[str]]]:
        eng = engine.get() != "none"
        if kind == "subtitles":
            p = [("Listen and find shot changes", ["listening to the soundtrack"])]
            if eng:
                p.append(("Review every line", ["reviewing every line"]))
            p.append(("Check against streaming rules", ["checking every subtitle"]))
            if a.get("sdh"):
                p.append(("SDH version and sound cues", ["deaf and hard of hearing"]))
            if a.get("targets") and eng:
                p.append(("Translate and check", ["translating into"]))
            return p + [("Write SRT, WebVTT and TTML", ["done."])]
        if kind == "scripts":
            p = [("Read the script", ["reading the script"])]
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
            tk.Label(row, text=sym, fg=colr, bg=BG, font=F["bold"], width=2).pack(side="left")
            ttk.Label(row, text=label, font=F["bold"] if st == "run" else F["body"],
                      foreground=B.INK if st in ("run", "done") else B.MUTE).pack(side="left", padx=(4, 0))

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
        if path.exists():
            ttk.Button(res_btns, text=text, style="Accent.TButton" if accent else "TButton",
                       command=lambda: open_folder(str(path))).pack(fill="x", pady=2)

    def show_results(kind: str, s: dict | None, error: str = "") -> str:
        for w in res_btns.winfo_children():
            w.destroy()
        res_card.grid(row=2, column=0, sticky="ew", pady=(12, 0))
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
                import re
                tail = cov_md.read_text(encoding="utf-8").split("## Verdict")[-1]
                m = re.search(r"\b(RECOMMEND|CONSIDER|PASS)\b", tail)
                verdict = m.group(1) if m else ""
            res_head.configure(text=verdict or s.get("title", "Done"),
                               fg={"RECOMMEND": B.GOOD, "CONSIDER": B.ACCENT_2, "PASS": "#ff6b6b"}.get(verdict, B.INK))
            bits = [f"{s.get('scenes', 0)} scenes, {s.get('pages', '?')} pages"]
            if s.get("shoot_days"):
                bits.append(f"{s['shoot_days']} shoot days, {s.get('cast', 0)} cast")
            if s.get("lessons_applied"):
                bits.append(f"{s['lessons_applied']} learned fixes applied")
            res_text.configure(text=" · ".join(bits))
            file_button("Open the Excel workbook", folder / "Breakdown and schedule.xlsx", accent=True)
            file_button("Breakdown and schedule page", folder / "Breakdown and schedule.html")
            file_button("Coverage", folder / "Coverage.html")
            file_button("Script numbers", folder / "Script numbers.html")
            file_button("Open folder", folder)
            return (f"{verdict.title()} · " if verdict else "") + f"{s.get('scenes', 0)} scenes"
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
            bar.pack(fill="x", pady=(12, 0), before=status)
            bar.start(12)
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
        state.update(proc=proc, q=qq, t0=time.time(), kind=kind, name=name, active=-1, plan=plan(kind, a))
        state["steps"] = [(label, "todo") for label, _ in state["plan"]]
        steps_title.configure(text=name if len(name) < 30 else name[:28] + "...")
        draw_steps()
        set_running(True)
        status.configure(text="Working. You can keep using the computer.")
        write_log(f"Starting: {name}")
        proc.start()
        tick()

    def finish(result: dict | None, error: str = ""):
        import time
        kind, proc = state["kind"], state["proc"]
        state["proc"] = None
        if proc is not None:
            proc.join(timeout=1)
        if error:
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
        root.after_idle(lambda: logbox.see("end"))
        status.configure(text=(f"Finished in {sec // 60} min {sec % 60} s." if sec >= 60 else
                               f"Finished in {max(sec, 1)} s.") if not error else "Stopped.")
        if result and kind != "teach":
            rec = [r for r in settings.get("recent", []) if r.get("folder") != result["folder"]]
            rec.insert(0, {"kind": kind, "name": state["name"], "folder": result["folder"], "headline": headline,
                           "when": time.strftime("%d %b, %H:%M")})
            settings["recent"] = rec[:12]
            save_settings(settings)
            render_recent()
        refresh_status()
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
        if proc is not None and messagebox.askyesno(APP_NAME, "Stop this job? Files already written are kept."):
            proc.terminate()
            state["q"] = None
            write_log("Cancelled.")
            finish(None, "Cancelled. Files already written are kept.")

    def number(var: tk.StringVar, default: float) -> float:
        try:
            return max(0.5, float(var.get().replace(",", ".")))
        except ValueError:
            return default

    def on_start():
        api_key = key.get().strip()
        settings.update(outdir=outdir.get(), api_key=api_key, engine=engine.get())
        page = current.get()
        if page == "settings":
            save_settings(settings)
            refresh_status()
            write_log("Settings saved.")
            status.configure(text="Settings saved.")
            return
        if engine.get() == "claude" and not api_key:
            messagebox.showwarning(APP_NAME, "Claude needs an API key. Paste one in under Settings, or "
                                             "choose another engine.")
            go("settings")
            return
        if page == "subtitles":
            if not Path(video.get()).is_file():
                messagebox.showwarning(APP_NAME, "Choose a video file first, or drop one on the window.")
                return
            targets = [c for c, v in tvars.items() if v.get()]
            if targets and engine.get() == "none":
                if not messagebox.askyesno(APP_NAME, "Translation needs Claude or the local model. Continue "
                                                     "without translations?"):
                    return
                targets = []
            a = {"video": video.get(), "outdir": outdir.get(), "targets": targets, "sdh": sdh.get(),
                 "kids": kids.get(), "cast": cast.get("1.0", "end").strip(),
                 "spoken": None if spoken.get() == "Detect automatically" else langs[spoken.get()]}
            settings.update(spoken=spoken.get(), sdh=sdh.get(), targets=targets)
            launch("subtitles", a, Path(a["video"]).name)
        else:
            if not Path(script.get()).is_file():
                messagebox.showwarning(APP_NAME, "Choose a script file first, or drop one on the window.")
                return
            if not (do_bd.get() or do_cov.get()):
                messagebox.showwarning(APP_NAME, "Tick the breakdown, the coverage or both.")
                return
            a = {"script": script.get(), "outdir": outdir.get(), "ppd": number(ppd, 5),
                 "lpd": int(number(lpd, 3)), "bd": do_bd.get(), "cov": do_cov.get()}
            settings.update(do_breakdown=a["bd"], do_coverage=a["cov"], pages_per_day=a["ppd"],
                            locations_per_day=a["lpd"])
            launch("scripts", a, Path(a["script"]).name)

    def on_teach():
        folder = filedialog.askdirectory(title="Choose the results folder you corrected")
        if folder:
            launch("teach", {"folder": folder}, "Learning from " + Path(folder).name)

    # ---------------- settings: test buttons
    def check_in_background(fn, lbl):
        lbl.configure(text="Checking...", fg=B.MUTE)

        def run_check():
            try:
                ok, msg = fn()
            except Exception as e:  # shown next to the button
                ok, msg = False, str(e)[:120]
            root.after(0, lambda: lbl.configure(text=("✓ " if ok else "✕ ") + msg,
                                                fg=B.GOOD if ok else "#ff6b6b"))
        threading.Thread(target=run_check, daemon=True).start()

    def test_key():
        k = key.get().strip()
        if not k:
            return False, "Paste a key first."
        import anthropic
        anthropic.Anthropic(api_key=k).models.list(limit=1)
        return True, "The key works."

    def test_local():
        from . import claude_api
        st = claude_api.local_status()
        return {"ready": (True, f"Ready ({claude_api.local_model()})."),
                "no-model": (True, "Ollama runs; the model downloads on the first job (about 5 GB)."),
                "no-ollama": (False, "Ollama isn't running. Install it, open it, then check again.")}[st]

    key_row = ttk.Frame(key_card.body)
    key_row.pack(fill="x", pady=(10, 0))
    key_msg = tk.Label(key_card.body, bg=BG, fg=B.MUTE, font=F["small"], anchor="w")
    ttk.Button(key_row, text="Test key", command=lambda: check_in_background(test_key, key_msg)).pack(side="left")
    key_msg.pack(anchor="w", pady=(6, 0))
    local_row = ttk.Frame(engine_card.body)
    local_row.pack(fill="x", padx=(28, 0), pady=(8, 0))
    local_msg = tk.Label(engine_card.body, bg=BG, fg=B.MUTE, font=F["small"], anchor="w", justify="left",
                         wraplength=260)
    ttk.Button(local_row, text="Check local model",
               command=lambda: check_in_background(test_local, local_msg)).pack(side="left")
    local_msg.pack(anchor="w", padx=(28, 0), pady=(6, 0))

    # ---------------- drag and drop files onto the window
    VIDEO_EXT = {e.strip("*") for e in VIDEO_TYPES[0][1].split()}
    SCRIPT_EXT = {e.strip("*") for e in SCRIPT_TYPES[0][1].split()}

    def dropped(event):
        for f in root.tk.splitlist(event.data):
            ext = Path(f).suffix.lower()
            if ext in VIDEO_EXT:
                video.set(f)
                go("subtitles")
            elif ext in SCRIPT_EXT:
                script.set(f)
                go("scripts")
            else:
                write_log(f"Can't use {Path(f).name}: drop a video or a script.")
        return event.action
    if hasattr(root, "drop_target_register"):
        try:
            from tkinterdnd2 import DND_FILES
            root.drop_target_register(DND_FILES)
            root.dnd_bind("<<Drop>>", dropped)
        except Exception:
            pass

    teach_btn.configure(command=on_teach)
    start.configure(command=on_start)
    cancel.configure(command=on_cancel)
    write_log("Ready.")
    render_recent()
    go(current.get())
    root.after(150, pump)
    _windows_polish(root)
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
                script.set(demo)
                go("scripts")
                on_start()
            root.after(500, run_demo)
        root.after(int(os.environ.get("TOOLKIT_GUI_SHOT_MS", 1500)), shot)
    root.mainloop()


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
        q.put(("error", str(e) or e.__class__.__name__, traceback.format_exc()))


def selftest(video: str, out: str, log_file: str) -> int:
    """Headless run used by the build check: `ProductionToolkit.exe --selftest video out log.txt`."""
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
    """Headless check of the Scripts tab: `ProductionToolkit.exe --selftest-script script out log.txt`."""
    with open(log_file, "w", encoding="utf-8") as fh:
        def log(m: str) -> None:
            fh.write(m + "\n")
            fh.flush()
        try:
            from .learning import Lessons
            from .script_job import run_script_job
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
