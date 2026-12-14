"""The free AI on this computer, with a stand-in for the engine and for the download (no network)."""
import io
import json
import os
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from toolkit import claude_api, coverage, local_ai, subtitles
from toolkit.screenplay import load


def make_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("ollama.exe", b"engine" * 1000)
        z.writestr("lib/ollama/ggml-base.dll", b"cpu" * 5000)
        z.writestr("lib/ollama/vulkan/ggml-vulkan.dll", b"vk" * 5000)
        z.writestr("lib/ollama/cuda_v12/big.dll", os.urandom(300000))    # does not compress, like the real ones
        z.writestr("lib/ollama/cuda_v13/big.dll", os.urandom(200000))
    return buf.getvalue()


class Engine(BaseHTTPRequestHandler):
    """Answers like Ollama: version, the models it has, a model download and a chat."""
    models: set = set()
    chats: list = []
    reply = "{}"
    blob = b""
    ranges: list = []

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/engine.zip":     # the download, with range requests like GitHub
            start, end = (int(x) for x in self.headers["Range"].split("=")[1].split("-"))
            Engine.ranges.append((start, end))
            data = Engine.blob[start:end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{len(Engine.blob)}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/version":
            self._json({"version": "test"})
        else:
            self._json({"models": [{"name": m} for m in Engine.models]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/pull":
            self.send_response(200)
            self.end_headers()
            for done in (10, 60, 100):
                self.wfile.write(json.dumps({"status": "pulling", "digest": "sha256:a", "total": 100,
                                             "completed": done}).encode() + b"\n")
            Engine.models.add(body["model"])
            self.wfile.write(b'{"status": "success"}\n')
        else:
            Engine.chats.append(body)
            reply = Engine.reply(body) if callable(Engine.reply) else Engine.reply
            self._json({"message": {"content": reply}})


@pytest.fixture
def engine(monkeypatch):
    Engine.models, Engine.chats, Engine.reply, Engine.ranges, Engine.blob = set(), [], "{}", [], make_zip()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("OLLAMA_HOST", f"http://127.0.0.1:{srv.server_port}")
    monkeypatch.setenv("TOOLKIT_ENGINE", "local")
    monkeypatch.delenv("TOOLKIT_LOCAL_MODEL", raising=False)
    monkeypatch.setattr(local_ai, "nvidia", lambda: None)
    monkeypatch.setattr(local_ai, "ram_gb", lambda: 16.0)
    yield srv
    srv.shutdown()


def test_model_fits_the_computer(monkeypatch):
    monkeypatch.setattr(local_ai, "MAC", False)
    assert local_ai.pick(16, None) == "standard" and local_ai.pick(64, None) == "standard"
    assert local_ai.pick(16, (8.0, 560)) == "large" and local_ai.pick(16, (4.0, 560)) == "standard"
    assert local_ai.pick(6, None) == "small"
    assert local_ai.context_limit(16) == 32768 and local_ai.context_limit(8) == 16384
    monkeypatch.setattr(local_ai, "MAC", True)   # an Apple chip's graphics share the computer's memory
    assert local_ai.pick(32, None) == "large" and local_ai.pick(16, None) == "standard"


def test_only_the_needed_parts_of_the_engine_are_downloaded(engine, tmp_path):
    """Without an NVIDIA card the NVIDIA libraries (most of the zip) are never fetched."""
    address = f"http://127.0.0.1:{engine.server_port}/engine.zip"
    seen = []
    web = local_ai.HttpFile(address)
    web.AHEAD = 4096
    dest = local_ai.install(lambda *a: seen.append(a), source=io.BufferedReader(web, 4096), gpu=None)
    got = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
    assert got == ["VERSION", "lib/ollama/ggml-base.dll", "lib/ollama/vulkan/ggml-vulkan.dll", "ollama.exe"]
    assert (dest / "ollama.exe").read_bytes() == b"engine" * 1000
    assert web.fetched < len(Engine.blob) / 2
    assert seen[0][0] == "engine" and seen[-1][:2] == ("engine", 1.0)
    assert all(0 <= part <= 1 for _, part, _ in seen)


def test_nvidia_card_gets_the_libraries_for_its_driver(tmp_path):
    for gpu, want in (((8.0, 560), "cuda_v12"), ((12.0, 595), "cuda_v13")):
        dest = local_ai.install(source=io.BytesIO(make_zip()), gpu=gpu)
        assert [p.name for p in (dest / "lib" / "ollama").iterdir() if p.name.startswith("cuda")] == [want]


def test_setup_downloads_the_model_once(engine):
    assert local_ai.status() == "no-model" and local_ai.download_gb() == 3.3
    seen = []
    assert local_ai.setup(lambda *a: seen.append(a)) == "qwen3.5:4b-q4_K_M"
    assert [s for s, _, _ in seen if s == "model"] and seen[-1][0] == "done"
    assert local_ai.status() == "ready" and local_ai.download_gb() == 0
    lines = []
    claude_api.prepare_local(lines.append)   # nothing left to do: says nothing
    assert lines == []


def test_job_sets_the_free_ai_up_itself(engine):
    lines = []
    claude_api.prepare_local(lines.append)
    assert "downloading the model, about 3.3 GB" in lines[0] and lines[-1].strip() == "The free AI is ready."


def test_not_set_up_says_so(monkeypatch):
    monkeypatch.setenv("PATH", "")
    monkeypatch.setattr(local_ai.sys, "platform", "linux")
    monkeypatch.setattr(local_ai, "MAC", False)   # on Linux the app does not fetch the engine itself
    assert local_ai.status() == "no-engine"
    with pytest.raises(RuntimeError, match="Ollama"):
        claude_api.prepare_local(lambda *_: None)


def test_small_model_gets_a_schema_and_a_small_context(engine):
    Engine.models.add("qwen3.5:4b-q4_K_M")
    Engine.reply = '{"items": [{"number": 1, "translation": "Hola."}]}'
    item = {"type": "object", "properties": {"number": {"type": "integer"}}}
    assert claude_api.ask_list("Translate.", item) == [{"number": 1, "translation": "Hola."}]
    body = Engine.chats[-1]
    assert body["format"]["properties"]["items"]["items"] == item and body["think"] is False
    assert body["options"]["num_ctx"] == 8192 and body["model"] == "qwen3.5:4b-q4_K_M"
    with pytest.raises(RuntimeError, match="too long"):
        claude_api.ask("x" * 200000)


def test_bad_answer_is_asked_again_then_reported(engine):
    Engine.models.add("qwen3.5:4b-q4_K_M")
    answers = iter(["sorry, no", '{"items": [{"number": 2}]}'])
    Engine.reply = lambda body: next(answers)
    assert claude_api.ask_list("x", {"type": "object"}) == [{"number": 2}]
    Engine.reply = "still not a list"
    with pytest.raises(RuntimeError, match="expected form"):
        claude_api.ask_list("x", {"type": "object"})


def test_translation_asks_again_for_skipped_lines(engine, tmp_path):
    Engine.models.add("qwen3.5:4b-q4_K_M")
    items = [{"number": n, "source": f"Line {n}.", "max_total_characters": 40, "max_line_characters": 42,
              "translation": ""} for n in (1, 2, 3)]
    ws = tmp_path / "ws.json"
    ws.write_text(json.dumps({"rules": {"name": "Spanish"}, "items": items}))

    def reply(body):
        asked = [n for n in (1, 2, 3) if f'"number": {n},' in body["messages"][0]["content"]]
        give = asked[:2] if len(asked) == 3 else asked     # first time, one line is skipped
        return json.dumps({"items": [{"number": n, "translation": f"Línea {n}."} for n in give]})
    Engine.reply = reply
    subtitles.translate_with_claude(str(ws))
    assert [i["translation"] for i in json.loads(ws.read_text(encoding="utf-8"))["items"]] == ["Línea 1.", "Línea 2.", "Línea 3."]
    assert len(Engine.chats) == 2


def test_long_script_is_read_in_parts(engine, tmp_path, monkeypatch):
    Engine.models.add("qwen3.5:4b-q4_K_M")
    monkeypatch.setenv("TOOLKIT_LOCAL_CONTEXT", "2200")
    monkeypatch.setattr(coverage, "ANSWER", 500)
    sp = load("samples/low_tide.fountain")
    Engine.reply = lambda body: ("REPORT" if "NOTES ON THE WHOLE SCRIPT" in body["messages"][0]["content"]
                                 else "notes on a part")
    paths = coverage.run("samples/low_tide.fountain", str(tmp_path), use_api=True)
    assert paths["report"].read_text().startswith("REPORT")
    parts = [c for c in Engine.chats if "---- SCRIPT, PART" in c["messages"][0]["content"]]
    # "REPORT" is not a whole coverage, so it is asked for once more; that prompt must fit as well
    assert len(parts) >= 2 and len(Engine.chats) == len(parts) + 2
    assert "Your last answer left out" in Engine.chats[-1]["messages"][0]["content"]
    assert all(local_ai.tokens(c["messages"][0]["content"]) + c["options"]["num_predict"] <= 2200
               for c in Engine.chats)
    said = "".join(c["messages"][0]["content"] for c in parts)
    assert all(s.heading in said for s in sp.scenes)


def test_breakdown_check_takes_only_corrections(engine):
    """The free AI names what to add and remove; what the draft had right is kept as it was."""
    from toolkit import breakdown as bd
    from toolkit.script_job import review_breakdown_with_claude
    Engine.models.add("qwen3.5:4b-q4_K_M")
    sp = load("samples/low_tide.fountain")
    scenes = bd.break_down(sp)
    first = scenes[0]
    before = {k: list(v) for k, v in first.elements.items()}
    gone = before["cast"][0]

    def reply(body):
        text = body["messages"][0]["content"]
        assert "corrections to the draft only" in text and "add" in body["format"]["properties"]["items"]["items"]["properties"]
        labels = [s.label for s in scenes if f'"scene": "{s.label}"' in text]
        return json.dumps({"items": [{"scene": lab, "synopsis": "Someone does something.",
                                      "add": {"props": ["Zeppelin", "zeppelin"]} if lab == first.label else {},
                                      "remove": {"cast": before["cast"]} if lab == first.label else {},
                                      "changed": "added a torch" if lab == first.label else ""}
                                     for lab in labels]})
    Engine.reply = reply
    changes = review_breakdown_with_claude(sp, scenes, log=lambda *_: None)
    assert changes == [{"scene": first.label, "changed": "added a torch"}]
    assert first.elements["props"] == before.get("props", []) + ["Zeppelin"]
    assert first.elements["cast"] == before["cast"] and gone in first.elements["cast"]   # never loses all its cast
    assert all(first.elements[k] == v for k, v in before.items() if k not in ("props", "cast"))
    assert all(len(c["messages"][0]["content"]) and c["options"]["num_predict"] <= 2100 for c in Engine.chats)


def test_free_ai_may_correct_a_line_but_not_rewrite_it(engine, tmp_path):
    """Seen in a real run: the small model 'corrected' "You're a jerk, Tom." into "Oh, I'm sorry."."""
    from toolkit import review
    Engine.models.add("qwen3.5:4b-q4_K_M")
    srt = tmp_path / "in.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nShould it you be down there?\n\n"
                   "2\n00:00:05,000 --> 00:00:08,000\nYou're a jerk, Tom.\n", encoding="utf-8")
    Engine.reply = json.dumps({"items": [
        {"number": 1, "text": "Should you be down there?", "reason": "extra word", "guess": False},
        {"number": 2, "text": "Oh, I'm sorry.", "reason": "misheard", "guess": False}]})
    _, changes = review.review_with_claude(str(srt), str(tmp_path / "out.srt"), "en")
    assert [(c["number"], c["after"]) for c in changes] == [(1, "Should you be down there?")]
    assert "You're a jerk, Tom." in (tmp_path / "out.srt").read_text(encoding="utf-8")
