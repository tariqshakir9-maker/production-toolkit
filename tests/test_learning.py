"""The learning memory and the local reasoning engine."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from openpyxl import load_workbook

from toolkit import breakdown as bd, claude_api, learning, screenplay, script_job

ROOT = Path(__file__).resolve().parent.parent
LOW_TIDE = ROOT / "samples" / "low_tide.fountain"


def scene(label, **els):
    return bd.SceneBreakdown(number=int(label), heading="INT. ROOM - DAY", int_ext="INT", location="ROOM",
                             time="DAY", day_night="DAY", eighths=8, synopsis="", elements=els, label=label)


def test_breakdown_lessons_need_two_sightings(tmp_path):
    L = learning.Lessons.load(use_seed=False)
    texts = {"1": "She grabs the HOLDALL and fills the kettle."}
    draft = [scene("1", cast=["MAYA"], props=["Holdall"], vehicles=["boat"])]
    final = [scene("1", cast=["MAYA"], props=["Holdall (heavy)", "Kettle (practical)"])]
    learning.learn_breakdown(L, "one", texts, draft, final)
    fresh = [scene("1", cast=["MAYA"], props=["Holdall"], vehicles=["boat"])]
    assert learning.apply_breakdown(L, texts, fresh) == []  # seen once: not trusted yet
    learning.learn_breakdown(L, "two", texts, [scene("1", cast=["MAYA"], props=["Holdall"],
                                                     vehicles=["boat"])], final)
    L.save()
    L = learning.Lessons.load(use_seed=False)
    fresh = [scene("1", cast=["MAYA"], props=["Holdall"], vehicles=["boat"])]
    notes = learning.apply_breakdown(L, {"1": "He boils the kettle on the boat."}, fresh)
    assert "vehicles" not in fresh[0].elements  # "boat" was dropped twice
    assert "Kettle" in fresh[0].elements["props"] and fresh[0].elements["props"][0] == "Holdall"
    assert len(notes) == 2 and all("(learned)" in n for n in notes)


def test_kept_items_outvote_drops():
    L = learning.Lessons.load(use_seed=False)
    t = {"1": "x"}
    for name in ("a", "b"):
        learning.learn_breakdown(L, name, t, [scene("1", props=["Lamp"])], [scene("1")])
    for name in ("c", "d", "e"):
        learning.learn_breakdown(L, name, t, [scene("1", props=["Lamp"])], [scene("1", props=["Lamp (practical)"])])
    s = [scene("1", props=["Lamp"])]
    learning.apply_breakdown(L, t, s)
    assert s[0].elements["props"] == ["Lamp"]


def test_subtitle_lessons_need_two_videos():
    L = learning.Lessons.load(use_seed=False)
    draft = [(0, 1000, "Should it you be down there?"), (2000, 3000, "Overriding the code.")]
    final = [(0, 1000, "Shouldn't you be down there?"), (2000, 3000, "Overwrite the code.")]
    pairs = learning.pair_by_time(draft, final)
    learning.learn_subtitles(L, "en", pairs, "film1")
    learning.learn_subtitles(L, "en", pairs, "film1")
    assert learning.apply_subtitles(L, "en", ["Should it rain?"])[1] == []  # one film only
    learning.learn_subtitles(L, "en", pairs, "film2")
    lines, notes = learning.apply_subtitles(L, "en", ["should it you go?", "Overriding it."])
    assert lines == ["shouldn't you go?", "Overwrite it."] and len(notes) == 2
    assert learning.apply_subtitles(L, "fr", ["Should it you"])[1] == []


def test_pair_by_time_skips_split_subtitles():
    draft = [(0, 4000, "Ready? Yes, let's go now.")]
    final = [(0, 2000, "- Ready?"), (2000, 4000, "- Yes, let's go now.")]
    assert len(learning.pair_by_time(draft, final)) <= 1


def test_teach_from_corrected_workbook(tmp_path, monkeypatch):
    s = script_job.run_script_job(str(LOW_TIDE), str(tmp_path), log=lambda m: None)
    xlsx = Path(s["folder"]) / "Breakdown and schedule.xlsx"
    wb = load_workbook(xlsx)
    ws = wb["Breakdown"]
    head = [c.value for c in ws[1]]
    props = head.index("Props") + 1
    removed = ws.cell(2, props).value.split("\n")[0]
    ws.cell(2, props).value = "\n".join(ws.cell(2, props).value.split("\n")[1:])
    wb.save(xlsx)
    assert script_job.teach_from_folder(s["folder"], log=lambda m: None) >= 1
    L = learning.Lessons.load(use_seed=False)
    assert f"props|{removed.lower()}" in L.own["breakdown"]["drop"]


def test_shipped_lessons_load():
    L = learning.Lessons.load()
    assert L.all["breakdown"]["add"] and L.all["subtitles"].get("en")


def test_local_engine(monkeypatch):
    seen = {}

    class Fake(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"models": [{"name": "test-model"}]}).encode())

        def do_POST(self):
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps({"message": {"content": "<think>hm</think> [1]"}}).encode())

    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("TOOLKIT_LOCAL_MODEL", "test-model")
    monkeypatch.setenv("TOOLKIT_ENGINE", "local")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert claude_api.engine() == "local" and claude_api.local_status() == "ready"
    assert claude_api.ask("hello") == "[1]"
    assert seen["body"]["model"] == "test-model" and seen["body"]["messages"][0]["content"] == "hello"
    srv.shutdown()
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.setenv("PATH", "")
    assert claude_api.local_status() == "no-ollama"


def test_engine_choice(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert claude_api.engine() == ""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    assert claude_api.engine() == "claude"
    monkeypatch.setenv("TOOLKIT_ENGINE", "none")
    assert claude_api.engine() == ""
