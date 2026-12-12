"""Entry point for the packaged Clearline app (Windows and Mac builds).

  Clearline.exe                                  opens the window
  Clearline.exe --selftest <media> <out> <log>   headless check of the build (prints SELFTEST OK / FAILED)
  Clearline.exe --think <file>                   prints what Clearline makes of a clip, and its plan
"""
import multiprocessing
import os
import sys

# A windowed app has no console: give libraries somewhere harmless to print progress.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

# This file is called clearline.py, like the package: run from source, its own folder must not hide the
# package, so look in the repository instead (the packaged app finds the package inside itself).
if not getattr(sys, "frozen", False):   # (never in the packaged app: its own folder is where its parts are)
    _here = os.path.dirname(os.path.abspath(__file__))
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or os.getcwd()) != _here]
    sys.path.insert(0, os.path.dirname(_here))

try:
    from clearline import gui  # noqa: E402
except BaseException:
    if len(sys.argv) >= 5 and sys.argv[1] == "--selftest":
        # the build check must end with a reason in its log, never with a pop-up nobody is there to close
        import traceback
        with open(sys.argv[4], "w", encoding="utf-8") as _log:
            _log.write("The app could not start:\n" + traceback.format_exc() + "\nSELFTEST FAILED\n")
        sys.exit(1)
    raise


def think(path: str) -> int:
    from clearline import brain
    r = brain.think(path)
    print(r["summary"])
    for line in r.get("reasons", []):
        print("  - " + line)
    plan = r["plan"].to_dict() if hasattr(r["plan"], "to_dict") else r["plan"]
    print("Plan: " + ", ".join(f"{k}={v}" for k, v in plan.items()))
    print(f"Confidence {r.get('confidence', 0):.0%}, learned from {r.get('learned_from', 0)} similar clip(s).")
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) >= 5 and sys.argv[1] == "--selftest":
        sys.exit(gui.selftest(*sys.argv[2:5]))
    if len(sys.argv) >= 3 and sys.argv[1] == "--think":
        sys.exit(think(sys.argv[2]))
    gui.main()
    gui.leave()          # the window has closed: end at once, whatever a preview thread is still doing
