"""The app's script job (breakdown, schedule, Day Out of Days, coverage), with the Claude API stubbed."""
import csv
import json
from pathlib import Path

from openpyxl import load_workbook

from toolkit import breakdown, claude_api, screenplay, script_job

ROOT = Path(__file__).resolve().parent.parent
LOW_TIDE = ROOT / "samples" / "low_tide.fountain"


def test_day_out_of_days_codes():
    bd = breakdown.break_down(screenplay.load(LOW_TIDE))
    days = breakdown.draft_schedule(bd, 8)
    rows = {r["name"]: r for r in breakdown.day_out_of_days(bd, days)}
    for r in rows.values():
        worked = [c for c in r["codes"] if c and c != "H"]
        assert len(worked) == r["work"]
        if r["work"] == 1:
            assert worked == ["SWF"]
        else:
            assert worked[0] == "SW" and worked[-1] == "WF"
        first, last = r["start"] - 1, r["finish"] - 1
        assert all(c in ("", ) for c in r["codes"][:first] + r["codes"][last + 1:])
        assert all(c for c in r["codes"][first:last + 1])  # holds fill the gaps


def test_job_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    s = script_job.run_script_job(str(LOW_TIDE), str(tmp_path), 3, 3, log=lambda m: None)
    out = Path(s["folder"])
    assert {"Breakdown and schedule.xlsx", "Breakdown and schedule.html", "Script numbers.html",
            "READ ME FIRST.txt"} <= {p.name for p in out.iterdir()}
    wb = load_workbook(out / "Breakdown and schedule.xlsx")
    assert wb.sheetnames == ["Schedule", "Breakdown", "Day out of days", "Cast list"]
    assert wb["Breakdown"].max_row == s["scenes"] + 1
    assert "MACHINE DRAFT" in (out / "READ ME FIRST.txt").read_text()
    dood = list(csv.reader((out / "working files" / "breakdown" / "day_out_of_days.csv").open()))
    assert dood[0][2] == "Day 1" and len(dood[0]) == 2 + s["shoot_days"] + 5


def test_job_with_claude(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    calls = []

    def fake_ask(prompt, model=None, **kw):
        calls.append(prompt)
        if "1st Assistant Director" in prompt:
            scenes = json.loads(prompt.split("Scenes:\n", 1)[1])
            return "Here:\n" + json.dumps([
                {"scene": sc["scene"], "synopsis": f"Scene {sc['scene']} happens.",
                 "elements": {**sc["draft_elements"], "props": ["Torch"], "bogus": ["x"]},
                 "changed": "added torch" if sc["scene"] == "1" else ""} for sc in scenes])
        return "# Coverage: Low Tide\n\n## Verdict\nCONSIDER"

    monkeypatch.setattr(claude_api, "ask", fake_ask)
    s = script_job.run_script_job(str(LOW_TIDE), str(tmp_path), log=lambda m: None)
    out = Path(s["folder"])
    data = json.loads((out / "working files" / "breakdown" / "breakdown.json").read_text())
    assert all(sc["elements"]["props"] == ["Torch"] and "bogus" not in sc["elements"] for sc in data["scenes"])
    assert all(sc["synopsis"].endswith("happens.") and not sc["flags"] for sc in data["scenes"])
    assert "Scene 1: added torch" in (out / "Breakdown notes.txt").read_text()
    cov = (out / "Coverage.html").read_text()
    assert "CONSIDER" in cov and "The script by the numbers" in cov
    assert "This report is missing" in cov and s["coverage_missing"]     # the stub wrote two lines: said plainly
    assert any("story analyst" in c for c in calls)
