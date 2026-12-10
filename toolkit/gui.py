"""Production Toolkit: the Windows app window (tkinter, no extra installs).

Two tabs. Subtitles: pick a video, choose languages, press Start. Scripts: pick a
screenplay and get the breakdown, shooting schedule, Day Out of Days and coverage.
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


def main() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from .subtitles import LANGUAGE_RULES

    setup_bundled_tools()
    langs = {v["name"]: k for k, v in LANGUAGE_RULES.items()}
    settings = load_settings()

    root = tk.Tk()
    root.title(APP_NAME)
    root.minsize(720, 760)
    pad = {"padx": 10, "pady": 4}
    outer = ttk.Frame(root, padding=12)
    outer.pack(fill="both", expand=True)
    outer.columnconfigure(1, weight=1)
    tabs = ttk.Notebook(outer)
    tabs.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))

    # ------------------------------------------------------------ Subtitles tab
    frm = ttk.Frame(tabs, padding=8)
    frm.columnconfigure(1, weight=1)
    tabs.add(frm, text="  Subtitles  ")
    video = tk.StringVar()
    spoken = tk.StringVar(value=settings.get("spoken", "Detect automatically"))
    sdh = tk.BooleanVar(value=settings.get("sdh", False))
    kids = tk.BooleanVar(value=False)

    def browse_video():
        p = filedialog.askopenfilename(title="Choose the video", filetypes=VIDEO_TYPES)
        if p:
            video.set(p)

    r = 0
    ttk.Label(frm, text="Video").grid(row=r, column=0, sticky="w", **pad)
    ttk.Entry(frm, textvariable=video).grid(row=r, column=1, sticky="ew", **pad)
    ttk.Button(frm, text="Choose...", command=browse_video).grid(row=r, column=2, **pad)
    r += 1
    ttk.Label(frm, text="Spoken language").grid(row=r, column=0, sticky="w", **pad)
    ttk.Combobox(frm, textvariable=spoken, state="readonly",
                 values=["Detect automatically"] + sorted(langs)).grid(row=r, column=1, sticky="w", **pad)
    r += 1
    opts = ttk.Frame(frm)
    opts.grid(row=r, column=1, sticky="w", **pad)
    ttk.Checkbutton(opts, text="Also make SDH (deaf and hard of hearing)", variable=sdh).pack(side="left")
    ttk.Checkbutton(opts, text="Children's content", variable=kids).pack(side="left", padx=12)
    r += 1
    ttk.Label(frm, text="Translate into").grid(row=r, column=0, sticky="nw", **pad)
    tgrid = ttk.Frame(frm)
    tgrid.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
    tvars: dict[str, tk.BooleanVar] = {}
    for i, nm in enumerate(sorted(langs)):
        v = tk.BooleanVar(value=langs[nm] in settings.get("targets", []))
        tvars[langs[nm]] = v
        ttk.Checkbutton(tgrid, text=nm, variable=v).grid(row=i // 3, column=i % 3, sticky="w", padx=(0, 14))
    r += 1
    ttk.Label(frm, text="Character names\n(optional)").grid(row=r, column=0, sticky="nw", **pad)
    cast = tk.Text(frm, height=2, wrap="word")
    cast.grid(row=r, column=1, columnspan=2, sticky="ew", **pad)

    # ------------------------------------------------------------ Scripts tab
    sfrm = ttk.Frame(tabs, padding=8)
    sfrm.columnconfigure(1, weight=1)
    tabs.add(sfrm, text="  Script breakdown, schedule & coverage  ")
    script = tk.StringVar()
    do_bd = tk.BooleanVar(value=settings.get("do_breakdown", True))
    do_cov = tk.BooleanVar(value=settings.get("do_coverage", True))
    ppd = tk.StringVar(value=str(settings.get("pages_per_day", 5)))
    lpd = tk.StringVar(value=str(settings.get("locations_per_day", 3)))

    def browse_script():
        p = filedialog.askopenfilename(title="Choose the script", filetypes=SCRIPT_TYPES)
        if p:
            script.set(p)

    r = 0
    ttk.Label(sfrm, text="Script").grid(row=r, column=0, sticky="w", **pad)
    ttk.Entry(sfrm, textvariable=script).grid(row=r, column=1, sticky="ew", **pad)
    ttk.Button(sfrm, text="Choose...", command=browse_script).grid(row=r, column=2, **pad)
    r += 1
    ttk.Label(sfrm, foreground="#5b5f66", text="PDF, Final Draft (.fdx), Fountain or a text file.").grid(
        row=r, column=1, columnspan=2, sticky="w", padx=10)
    r += 1
    ttk.Label(sfrm, text="Make").grid(row=r, column=0, sticky="nw", **pad)
    mk = ttk.Frame(sfrm)
    mk.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
    ttk.Checkbutton(mk, text="Breakdown, stripboard, shooting schedule and Day Out of Days",
                    variable=do_bd).pack(anchor="w")
    ttk.Checkbutton(mk, text="Coverage (reader's report with a PASS / CONSIDER / RECOMMEND verdict)",
                    variable=do_cov).pack(anchor="w")
    r += 1
    ttk.Label(sfrm, text="Schedule").grid(row=r, column=0, sticky="w", **pad)
    sch = ttk.Frame(sfrm)
    sch.grid(row=r, column=1, columnspan=2, sticky="w", **pad)
    ttk.Label(sch, text="Pages per shoot day").pack(side="left")
    ttk.Spinbox(sch, from_=1, to=15, increment=0.5, width=5, textvariable=ppd).pack(side="left", padx=(6, 18))
    ttk.Label(sch, text="Locations per day, at most").pack(side="left")
    ttk.Spinbox(sch, from_=1, to=8, width=4, textvariable=lpd).pack(side="left", padx=6)
    r += 1
    ttk.Label(sfrm, foreground="#5b5f66", wraplength=520, justify="left",
              text="TV drama usually shoots 5 to 8 pages a day; feature films 2 to 4. Use the client's "
                   "number if they gave one.").grid(row=r, column=1, columnspan=2, sticky="w", padx=10)
    r += 1
    teach_btn = ttk.Button(sfrm, text="Teach from my corrections...")
    teach_btn.grid(row=r, column=0, sticky="w", padx=10, pady=(12, 4))
    ttk.Label(sfrm, foreground="#5b5f66", wraplength=520, justify="left",
              text="Fixed the Breakdown tab of a results Excel file? Choose that results folder and the app "
                   "learns from your changes for next time.").grid(row=r, column=1, columnspan=2, sticky="w",
                                                                   padx=10, pady=(12, 4))

    # ------------------------------------------------------------ shared
    key = tk.StringVar(value=settings.get("api_key", ""))
    outdir = tk.StringVar(value=settings.get("outdir") or str(Path.home() / "Documents" / "Production Toolkit"))

    def browse_out():
        p = filedialog.askdirectory(title="Where should the results go?")
        if p:
            outdir.set(p)

    engines = {"claude": "Claude (best results; needs an API key)",
               "local": "Local model on this computer (free; needs the Ollama program)",
               "none": "None (machine draft plus what the app has learned)"}
    engine = tk.StringVar(value=engines.get(settings.get("engine") or ("claude" if key.get() else "none"),
                                            engines["none"]))
    r = 1
    ttk.Label(outer, text="Thinking engine").grid(row=r, column=0, sticky="w", **pad)
    ttk.Combobox(outer, textvariable=engine, state="readonly", values=list(engines.values()), width=58).grid(
        row=r, column=1, sticky="w", **pad)
    olink = ttk.Label(outer, text="Get Ollama", foreground="#2a6fdb", cursor="hand2")
    olink.grid(row=r, column=2, **pad)
    olink.bind("<Button-1>", lambda e: webbrowser.open("https://ollama.com/download"))
    r += 1
    ttk.Label(outer, text="Claude API key\n(optional)").grid(row=r, column=0, sticky="nw", **pad)
    ttk.Entry(outer, textvariable=key, show="•").grid(row=r, column=1, sticky="ew", **pad)
    link = ttk.Label(outer, text="Get a key", foreground="#2a6fdb", cursor="hand2")
    link.grid(row=r, column=2, **pad)
    link.bind("<Button-1>", lambda e: webbrowser.open("https://console.anthropic.com/settings/keys"))
    r += 1
    ttk.Label(outer, foreground="#5b5f66", wraplength=520, justify="left",
              text="The engine reviews every subtitle and translates, checks the breakdown scene by scene "
                   "and writes the coverage. The app learns from every Claude review and from your own "
                   "corrections, and applies those lessons by itself, with any engine or none. "
                   f"Lessons it trusts so far: {lessons_known()}."
              ).grid(row=r, column=1, columnspan=2, sticky="w", padx=10)
    r += 1
    ttk.Label(outer, text="Save to").grid(row=r, column=0, sticky="w", **pad)
    ttk.Entry(outer, textvariable=outdir).grid(row=r, column=1, sticky="ew", **pad)
    ttk.Button(outer, text="Choose...", command=browse_out).grid(row=r, column=2, **pad)
    r += 1
    btns = ttk.Frame(outer)
    btns.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(10, 4))
    start = ttk.Button(btns, text="Start")
    start.pack(side="left", padx=10)
    result_btn = ttk.Button(btns, text="Open results folder", state="disabled")
    result_btn.pack(side="left")
    bar = ttk.Progressbar(btns, mode="indeterminate", length=200)
    bar.pack(side="right", padx=10)
    r += 1
    logbox = tk.Text(outer, height=12, wrap="word", state="disabled")
    logbox.grid(row=r, column=0, columnspan=3, sticky="nsew", **pad)
    outer.rowconfigure(r, weight=1)

    q: queue.Queue = queue.Queue()

    def log(msg: str) -> None:
        q.put(("log", msg))

    def pump():
        try:
            while True:
                kind, val = q.get_nowait()
                if kind == "log":
                    logbox.configure(state="normal")
                    logbox.insert("end", val + "\n")
                    logbox.see("end")
                    logbox.configure(state="disabled")
                elif kind == "done":
                    bar.stop()
                    start.configure(state="normal")
                    if val:
                        result_btn.configure(state="normal", command=lambda p=val: open_folder(p))
        except queue.Empty:
            pass
        root.after(200, pump)

    def chosen_engine() -> str:
        return next((k for k, v in engines.items() if v == engine.get()), "none")

    def work(job: Callable[[], dict], api_key: str) -> None:
        folder = ""
        try:
            os.environ["TOOLKIT_ENGINE"] = chosen_engine()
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

    def on_start():
        api_key = key.get().strip()
        settings.update(outdir=outdir.get(), api_key=api_key, engine=chosen_engine())
        if chosen_engine() == "claude" and not api_key:
            messagebox.showwarning(APP_NAME, "Claude needs an API key. Paste one in, or choose another engine.")
            return
        if tabs.index("current") == 0:
            if not Path(video.get()).is_file():
                messagebox.showwarning(APP_NAME, "Please choose a video file first.")
                return
            targets = [c for c, v in tvars.items() if v.get()]
            if targets and chosen_engine() == "none":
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
            first = (f"Starting: {Path(a['video']).name}. The first run downloads the speech models "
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
            first = f"Starting: {Path(a['script']).name}."
        save_settings(settings)
        start.configure(state="disabled")
        result_btn.configure(state="disabled")
        bar.start(12)
        log(first)
        threading.Thread(target=work, args=(job, api_key), daemon=True).start()

    def on_teach():
        folder = filedialog.askdirectory(title="Choose the results folder you corrected")
        if not folder:
            return

        def job() -> dict:
            from .script_job import teach_from_folder
            teach_from_folder(folder, log)
            return {"folder": folder}
        start.configure(state="disabled")
        bar.start(12)
        threading.Thread(target=work, args=(job, key.get().strip()), daemon=True).start()

    teach_btn.configure(command=on_teach)
    tabs.select(settings.get("tab", 0) if isinstance(settings.get("tab"), int) else 0)
    tabs.bind("<<NotebookTabChanged>>", lambda e: settings.update(tab=tabs.index("current")))
    start.configure(command=on_start)
    root.after(200, pump)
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
