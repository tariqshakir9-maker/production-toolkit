"""Entry point for the packaged Windows app (built by .github/workflows/windows-app.yml)."""
import multiprocessing
import os
import sys

# A windowed app has no console: give libraries somewhere harmless to print progress.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")

from toolkit import gui  # noqa: E402

if __name__ == "__main__":
    multiprocessing.freeze_support()
    if len(sys.argv) >= 5 and sys.argv[1] == "--selftest":
        sys.exit(gui.selftest(*sys.argv[2:5]))
    if len(sys.argv) >= 5 and sys.argv[1] == "--selftest-script":
        sys.exit(gui.selftest_script(*sys.argv[2:5]))
    gui.main()
