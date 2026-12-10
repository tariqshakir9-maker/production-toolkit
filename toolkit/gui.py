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
        name = ttk.Label(row, text=f"No {what} chosen yet", style="File.TLabel")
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
                name.configure(text=p.name)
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
    ppd = tk.StringVar(value=str(settings.get("pages_per_day", 5)))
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
    ttk.Label(g, text="Pages per shoot day").grid(row=0, column=0, sticky="w", pady=4)
    ttk.Spinbox(g, from_=1, to=15, increment=0.5, width=6, textvariable=ppd).grid(row=0, column=1, padx=12)
    ttk.Label(g, text="Locations per day, at most").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Spinbox(g, from_=1, to=8, width=6, textvariable=lpd).grid(row=1, column=1, padx=12)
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
    c = card(pages["settings"], "Thinking engine",
             "Who reviews the subtitles, translates, checks the breakdown and writes the coverage.")
    c.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 12), rowspan=2)
    for val, label, desc in ENGINES:
        ttk.Radiobutton(c.body, text=label, value=val, variable=engine).pack(anchor="w", pady=(6, 0))
        note(c.body, desc, padx=(28, 0))
    link(c.body, "Get Ollama (free)", "https://ollama.com/download").pack(anchor="w", padx=(28, 0), pady=(8, 0))
    c = card(pages["settings"], "Claude API key")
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

    # ---------------- run panel
    run.columnconfigure(0, weight=1)
    run.rowconfigure(3, weight=1)
    rc = ttk.Frame(run, style="Card.TFrame", padding=(18, 16))
    rc.grid(row=0, column=0, sticky="ew")
    mute_label(rc, text="Results go to").pack(anchor="w")
    out_lbl = ttk.Label(rc, textvariable=outdir, wraplength=280, justify="left")
    out_lbl.pack(anchor="w", pady=(2, 12))
    start = ttk.Button(rc, text="Start", style="Big.Accent.TButton")
    start.pack(fill="x")
    barbox = ttk.Frame(rc, height=6)
    barbox.pack(fill="x", pady=(14, 6))
    bar = ttk.Progressbar(barbox, mode="indeterminate")
    status = mute_label(rc, text="Ready")
    status.pack(anchor="w")

    def busy(on: bool) -> None:
        if on:
            bar.pack(fill="x")
            bar.start(12)
        else:
            bar.stop()
            bar.pack_forget()
    result_btn = ttk.Button(rc, text="Open results folder", state="disabled")
    result_btn.pack(fill="x", pady=(12, 0))
    ttk.Label(run, text="Activity", style="H2.TLabel").grid(row=2, column=0, sticky="w", pady=(18, 6))
    logwrap = tk.Frame(run, bg=B.LOG_BG, highlightthickness=1, highlightbackground=B.CARD_EDGE)
    logwrap.grid(row=3, column=0, sticky="nsew")
    logbox = tk.Text(logwrap, wrap="word", state="disabled", bg=B.LOG_BG, fg="#d6d9de", font=F["mono"],
                     relief="flat", padx=12, pady=10, width=38, highlightthickness=0, spacing1=2, spacing3=2)
    logbox.pack(fill="both", expand=True)
    logbox.tag_configure("time", foreground="#5d636b")
    logbox.tag_configure("good", foreground=B.GOOD)
    logbox.tag_configure("bad", foreground="#ff6b6b")
    logbox.tag_configure("head", foreground=B.ACCENT_2)

    q: queue.Queue = queue.Queue()

    def log(msg: str) -> None:
        q.put(("log", msg))

    def write_log(msg: str) -> None:
        import time
        low = msg.lower()
        tag = ("bad" if "went wrong" in low or "fail" in low else
               "good" if low.startswith(("done", "your files")) or "pass" in msg else
               "head" if low.startswith("starting") else "")
        logbox.configure(state="normal")
        logbox.insert("end", time.strftime("%H:%M  "), "time")
        logbox.insert("end", msg + "\n", tag)
        logbox.see("end")
        logbox.configure(state="disabled")
        if msg.strip() and not msg.startswith("  "):
            status.configure(text=msg if len(msg) < 48 else msg[:46] + "...")

    def pump():
        try:
            while True:
                kind, val = q.get_nowait()
                if kind == "log":
                    write_log(val)
                elif kind == "done":
                    busy(False)
                    start.configure(state="normal")
                    refresh_status()
                    if val:
                        result_btn.configure(state="normal", command=lambda p=val: open_folder(p))
        except queue.Empty:
            pass
        root.after(200, pump)

    def work(job: Callable[[], dict], api_key: str, eng: str) -> None:
        folder = ""
        try:
            os.environ["TOOLKIT_ENGINE"] = eng
            if api_key:
                os.environ["ANTHROPIC_API_KEY"] = api_key
            else:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            folder = job()["folder"]
            log(f"Your files are in: {folder}")
        except Exception as e:  # show the problem in the window instead of crashing
            log(f"Something went wrong: {e}")
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            (SETTINGS.parent / "last_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            log(f"Details were saved to {SETTINGS.parent / 'last_error.txt'}")
        q.put(("done", folder))

    def number(var: tk.StringVar, default: float) -> float:
        try:
            return max(0.5, float(var.get().replace(",", ".")))
        except ValueError:
            return default

    def launch(job: Callable[[], dict], first: str) -> None:
        save_settings(settings)
        start.configure(state="disabled")
        result_btn.configure(state="disabled")
        busy(True)
        log(first)
        threading.Thread(target=work, args=(job, key.get().strip(), engine.get()), daemon=True).start()

    def on_start():
        api_key = key.get().strip()
        settings.update(outdir=outdir.get(), api_key=api_key, engine=engine.get())
        page = current.get()
        if page == "settings":
            save_settings(settings)
            refresh_status()
            write_log("Settings saved.")
            return
        if engine.get() == "claude" and not api_key:
            messagebox.showwarning(APP_NAME, "Claude needs an API key. Paste one in under Settings, or "
                                             "choose another engine.")
            go("settings")
            return
        if page == "subtitles":
            if not Path(video.get()).is_file():
                messagebox.showwarning(APP_NAME, "Please choose a video file first.")
                return
            targets = [c for c, v in tvars.items() if v.get()]
            if targets and engine.get() == "none":
                if not messagebox.askyesno(APP_NAME, "Translation needs Claude or the local model. Continue "
                                                     "without translations?"):
                    return
            a = {"video": video.get(), "outdir": outdir.get(), "targets": targets, "sdh": sdh.get(),
                 "kids": kids.get(), "cast": cast.get("1.0", "end").strip(),
                 "spoken": None if spoken.get() == "Detect automatically" else langs[spoken.get()]}
            settings.update(spoken=spoken.get(), sdh=sdh.get(), targets=targets)

            def job() -> dict:
                from .job import run_job
                return run_job(a["video"], a["outdir"], a["spoken"], a["targets"], a["sdh"], a["kids"],
                               a["cast"], log)
            launch(job, f"Starting: {Path(a['video']).name}. The first run downloads the speech models "
                        f"(about 2 GB), so it takes longer.")
        else:
            if not Path(script.get()).is_file():
                messagebox.showwarning(APP_NAME, "Please choose a script file first.")
                return
            if not (do_bd.get() or do_cov.get()):
                messagebox.showwarning(APP_NAME, "Tick the breakdown, the coverage or both.")
                return
            a = {"script": script.get(), "outdir": outdir.get(), "ppd": number(ppd, 5),
                 "lpd": int(number(lpd, 3)), "bd": do_bd.get(), "cov": do_cov.get()}
            settings.update(do_breakdown=a["bd"], do_coverage=a["cov"], pages_per_day=a["ppd"],
                            locations_per_day=a["lpd"])

            def job() -> dict:
                from .script_job import run_script_job
                return run_script_job(a["script"], a["outdir"], a["ppd"], a["lpd"], a["bd"], a["cov"], log)
            launch(job, f"Starting: {Path(a['script']).name}")

    def on_teach():
        folder = filedialog.askdirectory(title="Choose the results folder you corrected")
        if not folder:
            return

        def job() -> dict:
            from .script_job import teach_from_folder
            teach_from_folder(folder, log)
            return {"folder": folder}
        launch(job, "Starting: learning from your corrections")

    teach_btn.configure(command=on_teach)
    start.configure(command=on_start)
    write_log("Ready. Choose a file and press Start.")
    go(current.get())
    root.after(200, pump)
    _windows_polish(root)
    if os.environ.get("TOOLKIT_GUI_SHOT"):  # used to check the design: save a picture and close
        def shot():
            from PIL import ImageGrab
            root.update()
            x, y = root.winfo_rootx(), root.winfo_rooty()
            ImageGrab.grab((x, y, x + root.winfo_width(), y + root.winfo_height())).save(
                os.environ["TOOLKIT_GUI_SHOT"])
            root.destroy()
        page = os.environ.get("TOOLKIT_GUI_PAGE")
        if page:
            root.after(300, lambda: go(page))
        root.after(1500, shot)
    root.mainloop()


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
            folder = Path(s["folder"])
            need = ["Breakdown and schedule.xlsx", "Breakdown and schedule.html", "READ ME FIRST.txt"]
            ok = s["scenes"] > 0 and all((folder / n).stat().st_size > 0 for n in need)
            log("SELFTEST " + ("OK" if ok else "FAILED"))
            return 0 if ok else 1
        except Exception:
            log(traceback.format_exc())
            log("SELFTEST FAILED")
            return 1
