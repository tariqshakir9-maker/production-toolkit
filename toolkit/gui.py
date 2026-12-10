"""Subtitle Maker: the Windows app window (tkinter, no extra installs).

Pick a video, choose languages, press Start. Everything runs on this computer;
only the optional Claude review and translation go over the internet.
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

APP_NAME = "Subtitle Maker"
SETTINGS = Path(os.environ.get("APPDATA") or Path.home() / ".config") / "SubtitleMaker" / "settings.json"
VIDEO_TYPES = [("Video or audio", "*.mov *.mp4 *.mxf *.mkv *.avi *.m4v *.wav *.mp3 *.m4a *.aac *.flac"),
               ("All files", "*.*")]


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


def main() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    from .subtitles import LANGUAGE_RULES

    setup_bundled_tools()
    langs = {v["name"]: k for k, v in LANGUAGE_RULES.items()}
    settings = load_settings()

    root = tk.Tk()
    root.title(APP_NAME)
    root.minsize(640, 600)
    pad = {"padx": 10, "pady": 4}
    frm = ttk.Frame(root, padding=12)
    frm.pack(fill="both", expand=True)
    frm.columnconfigure(1, weight=1)

    video = tk.StringVar()
    outdir = tk.StringVar(value=settings.get("outdir") or str(Path.home() / "Documents" / "Subtitles"))
    spoken = tk.StringVar(value=settings.get("spoken", "Detect automatically"))
    sdh = tk.BooleanVar(value=settings.get("sdh", False))
    kids = tk.BooleanVar(value=False)
    key = tk.StringVar(value=settings.get("api_key", ""))

    def browse_video():
        p = filedialog.askopenfilename(title="Choose the video", filetypes=VIDEO_TYPES)
        if p:
            video.set(p)

    def browse_out():
        p = filedialog.askdirectory(title="Where should the subtitles go?")
        if p:
            outdir.set(p)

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
    r += 1
    ttk.Label(frm, text="Claude API key\n(optional)").grid(row=r, column=0, sticky="nw", **pad)
    ttk.Entry(frm, textvariable=key, show="•").grid(row=r, column=1, sticky="ew", **pad)
    link = ttk.Label(frm, text="Get a key", foreground="#2a6fdb", cursor="hand2")
    link.grid(row=r, column=2, **pad)
    link.bind("<Button-1>", lambda e: webbrowser.open("https://console.anthropic.com/settings/keys"))
    r += 1
    ttk.Label(frm, foreground="#5b5f66", wraplength=470, justify="left",
              text="With a key, Claude reviews every line and translates. Without one you get the "
                   "machine draft and its check report.").grid(row=r, column=1, columnspan=2, sticky="w",
                                                              padx=10)
    r += 1
    ttk.Label(frm, text="Save to").grid(row=r, column=0, sticky="w", **pad)
    ttk.Entry(frm, textvariable=outdir).grid(row=r, column=1, sticky="ew", **pad)
    ttk.Button(frm, text="Choose...", command=browse_out).grid(row=r, column=2, **pad)
    r += 1
    btns = ttk.Frame(frm)
    btns.grid(row=r, column=0, columnspan=3, sticky="ew", pady=(10, 4))
    start = ttk.Button(btns, text="Start")
    start.pack(side="left", padx=10)
    result_btn = ttk.Button(btns, text="Open results folder", state="disabled")
    result_btn.pack(side="left")
    bar = ttk.Progressbar(btns, mode="indeterminate", length=200)
    bar.pack(side="right", padx=10)
    r += 1
    logbox = tk.Text(frm, height=12, wrap="word", state="disabled")
    logbox.grid(row=r, column=0, columnspan=3, sticky="nsew", **pad)
    frm.rowconfigure(r, weight=1)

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

    def work(args: dict) -> None:
        folder = ""
        try:
            from .job import run_job
            if args["key"]:
                os.environ["ANTHROPIC_API_KEY"] = args["key"]
            else:
                os.environ.pop("ANTHROPIC_API_KEY", None)
            s = run_job(args["video"], args["outdir"], args["spoken"], args["targets"], args["sdh"],
                        args["kids"], args["cast"], log)
            folder = s["folder"]
            log(f"Your files are in: {folder}")
        except Exception as e:  # show the problem in the window instead of crashing
            log(f"Something went wrong: {e}")
            (SETTINGS.parent / "last_error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            log(f"Details were saved to {SETTINGS.parent / 'last_error.txt'}")
        q.put(("done", folder))

    def on_start():
        if not Path(video.get()).is_file():
            messagebox.showwarning(APP_NAME, "Please choose a video file first.")
            return
        targets = [c for c, v in tvars.items() if v.get()]
        if targets and not key.get().strip():
            if not messagebox.askyesno(APP_NAME, "Translation needs a Claude API key. Continue without "
                                                 "translations?"):
                return
        args = {"video": video.get(), "outdir": outdir.get(), "targets": targets, "sdh": sdh.get(),
                "kids": kids.get(), "cast": cast.get("1.0", "end").strip(), "key": key.get().strip(),
                "spoken": None if spoken.get() == "Detect automatically" else langs[spoken.get()]}
        save_settings({"outdir": outdir.get(), "spoken": spoken.get(), "sdh": sdh.get(), "targets": targets,
                       "api_key": key.get().strip()})
        start.configure(state="disabled")
        result_btn.configure(state="disabled")
        bar.start(12)
        log(f"Starting: {Path(args['video']).name}. The first run downloads the speech models "
            f"(about 2 GB), so it takes longer.")
        threading.Thread(target=work, args=(args,), daemon=True).start()

    start.configure(command=on_start)
    root.after(200, pump)
    root.mainloop()


def selftest(video: str, out: str, log_file: str) -> int:
    """Headless run used by the build check: `SubtitleMaker.exe --selftest video out log.txt`."""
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
