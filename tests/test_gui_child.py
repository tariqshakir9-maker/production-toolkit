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
