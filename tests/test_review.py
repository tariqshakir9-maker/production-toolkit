"""The app's Claude review pass, with the API replaced by a stand-in (no network)."""
import json

import pysubs2

from toolkit import claude_api, review


def test_review_applies_changes(tmp_path, monkeypatch):
    s = pysubs2.SSAFile()
    s.events = [pysubs2.SSAEvent(start=1000, end=3000, text="Should it you be down there"),
                pysubs2.SSAEvent(start=4000, end=6000, text="It's fine.")]
    src = tmp_path / "a.srt"
    s.save(str(src))
    seen = {}

    def fake_ask(prompt, model=None, **kw):
        seen["prompt"] = prompt
        return 'Sure: [{"number": 1, "text": "Shouldn\'t you be down there?", "reason": "misheard", "guess": true}]'

    monkeypatch.setattr(claude_api, "ask", fake_ask)
    out, changes = review.review_with_claude(str(src), str(tmp_path / "b.srt"), "en", cast="Thom, Celia")
    assert "Thom, Celia" in seen["prompt"]
    assert json.loads(seen["prompt"].split("Subtitles:\n", 1)[1])[0]["max_chars"] == 40
    assert [e.plaintext for e in pysubs2.load(str(out))] == ["Shouldn't you be down there?", "It's fine."]
    notes = review.write_notes(changes, 3, tmp_path / "notes.md", "English").read_text()
    assert "listen" in notes and "Should it you" in notes
