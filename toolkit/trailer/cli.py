"""`python -m toolkit.trailer` opens the Cutline window.

`python -m toolkit.trailer make <film> -o <folder> [--title T] [--music file] [--cuts teaser,trailer,phone]
[--cards "One village / one llama"] [--credit "In cinemas this spring"] [--masters]`
runs the engine without the window and prints a line for each step (Ctrl+C stops it cleanly).
"""
from __future__ import annotations

import argparse
import sys
import threading
import time

KNOWN_CUTS = ("teaser", "trailer", "phone")


def make_command(argv: list[str]) -> int:
    from .app import fmt_cut, pick_engine, setup_bundled_tools

    p = argparse.ArgumentParser(prog="python -m toolkit.trailer make",
                                description="Make a teaser, a trailer and a phone cut from a finished film.")
    p.add_argument("film", help="the finished film (MP4, MOV, MKV, MXF...)")
    p.add_argument("-o", "--out", required=True, help="the folder the trailers go in")
    p.add_argument("--title", help="the title on the cards (guessed from the file name if left out)")
    p.add_argument("--music", help="a music file to cut to (the film's own score if left out)")
    p.add_argument("--cuts", default=",".join(KNOWN_CUTS), help="which cuts, comma separated (default: all three)")
    p.add_argument("--cards", help='your own words for the title cards, e.g. "One village / one llama" '
                                   "(taken from the film's lines if left out)")
    p.add_argument("--credit", help="a last card after the title in the trailer, e.g. \"In cinemas this spring\"")
    p.add_argument("--masters", action="store_true", help="also make ProRes 422 HQ delivery masters of the trailer and "
                                                          "teaser, with and without the title cards")
    a = p.parse_args(argv)
    cuts = tuple(c.strip().lower() for c in a.cuts.split(",") if c.strip())
    wrong = [c for c in cuts if c not in KNOWN_CUTS]
    if wrong or not cuts:
        p.error(f"--cuts takes {', '.join(KNOWN_CUTS)} (got {a.cuts!r})")
    setup_bundled_tools()
    eng, why = pick_engine()
    if why:
        print(f"Using the stand-in engine ({why}).", flush=True)
    stop = threading.Event()
    last = {"stage": None}

    def progress(stage, fraction=0.0, note="", image=None):
        if stage != last["stage"]:
            last["stage"] = stage
            label = dict(getattr(eng, "STAGES", [])).get(stage, stage)
            print(f"== {label}", flush=True)
        print(f"   [{stage}] {int(float(fraction or 0) * 100):3d}%  {note}" + (f"  (picked {image})" if image else ""),
              flush=True)
    box: dict = {}

    def work():
        try:
            box["result"] = eng.run(a.film, a.out, title=a.title, music=a.music, cuts=cuts, progress=progress, stop=stop,
                                    credit=a.credit, cards=a.cards, masters=a.masters)
        except BaseException as e:  # shown below
            box["error"] = e
    t0 = time.time()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.2)
    except KeyboardInterrupt:
        stop.set()
        print("Stopping...", flush=True)
        worker.join(30)
        return 130
    if "error" in box:
        from .app import friendly_error
        import traceback
        traceback.print_exception(box["error"])
        print(f"Stopped: {friendly_error(box['error'])}", flush=True)
        return 1
    r = box["result"]
    print(f"Done in {int(time.time() - t0)} s. Trailers for {r.get('title')} are in {r.get('folder')}")
    for c in r.get("cuts", []):
        print(f"  {c.get('label', c.get('kind')):8} {fmt_cut(c.get('seconds')):>6}  {c.get('width')}x{c.get('height')}  "
              f"{c.get('video')}")
    checks = r.get("checks") or {}
    if checks.get("passed", True):
        print("Checks: all passed")
    else:
        print("Checks: worth a look")
        for it in checks.get("items", []):
            if not it.get("ok"):
                print(f"  - {it.get('name')}: {it.get('note')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "make":
        return make_command(argv[1:])
    if argv and argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    from .app import main as window
    window()
    return 0
