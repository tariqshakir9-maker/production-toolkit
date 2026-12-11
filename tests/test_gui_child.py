"""The window runs each job in its own process through gui._child; check what it reports back."""
import multiprocessing as mp
import queue
from pathlib import Path

from toolkit import gui

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "low_tide.fountain"


def _drain(q):
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def test_child_runs_script_job(tmp_path):
    q = queue.Queue()
    a = {"script": str(SAMPLE), "outdir": str(tmp_path), "ppd": 5.0, "lpd": 3, "bd": True, "cov": True}
    gui._child("scripts", a, {"TOOLKIT_ENGINE": "none", "ANTHROPIC_API_KEY": ""}, q)
    msgs = _drain(q)
    assert msgs[-1][0] == "done"
    s = msgs[-1][1]
    assert Path(s["folder"], "Breakdown and schedule.xlsx").is_file()
    logs = [m[1].lower() for m in msgs if m[0] == "log"]
    assert any("reading the script" in m for m in logs)
    assert any("draft schedule" in m for m in logs)


def test_child_reports_errors(tmp_path):
    q = queue.Queue()
    a = {"script": str(tmp_path / "missing.fountain"), "outdir": str(tmp_path), "ppd": 5.0, "lpd": 3,
         "bd": True, "cov": False}
    gui._child("scripts", a, {"TOOLKIT_ENGINE": "none"}, q)
    kind, msg, details = _drain(q)[-1]
    assert kind == "error" and msg and "Traceback" in details


def test_child_works_in_a_spawned_process(tmp_path):
    ctx = mp.get_context("spawn")
    q = ctx.Queue()
    a = {"script": str(SAMPLE), "outdir": str(tmp_path), "ppd": 5.0, "lpd": 3, "bd": True, "cov": False}
    p = ctx.Process(target=gui._child, args=("scripts", a, {"TOOLKIT_ENGINE": "none"}, q))
    p.start()
    got = []
    while not got or got[-1][0] not in ("done", "error"):
        got.append(q.get(timeout=120))
    p.join(30)
    assert got[-1][0] == "done", got[-1]


def test_friendly_errors():
    assert "Excel" in gui.friendly_error(PermissionError(13, "Permission denied", "x.xlsx"))
    AuthenticationError = type("AuthenticationError", (Exception,), {})
    assert "API key" in gui.friendly_error(AuthenticationError("Error code: 401 invalid x-api-key"))
    assert "credit" in gui.friendly_error(Exception("Your credit balance is too low to access the Anthropic API"))
    assert gui.friendly_error(ValueError("something odd")) == "something odd"


def test_rerun_keeps_hand_edited_workbook(tmp_path):
    import os
    import time
    from toolkit.script_job import run_script_job
    run_script_job(str(SAMPLE), str(tmp_path), do_coverage=False, log=lambda m: None)
    xlsx = tmp_path / "low_tide" / "Breakdown and schedule.xlsx"
    later = time.time() + 60
    os.utime(xlsx, (later, later))  # someone corrected it in Excel
    run_script_job(str(SAMPLE), str(tmp_path), do_coverage=False, log=lambda m: None)
    kept = list((tmp_path / "low_tide").glob("Breakdown and schedule (your edits *).xlsx"))
    assert len(kept) == 1
    run_script_job(str(SAMPLE), str(tmp_path), do_coverage=False, log=lambda m: None)  # untouched: no new copy
    assert len(list((tmp_path / "low_tide").glob("*your edits*"))) == 1
