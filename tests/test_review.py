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


def test_english_sdh_for_a_film_in_another_language(tmp_path, monkeypatch):
    from toolkit import job, subtitles

    s = pysubs2.SSAFile()
    s.events = [pysubs2.SSAEvent(start=1000, end=3000, text="[gunfire]"),
                pysubs2.SSAEvent(start=4000, end=7000, text="¿Quién anda ahí?"),
                pysubs2.SSAEvent(start=8000, end=10000, text="[la puerta se cierra]"),     # a reviewer's own cue
                pysubs2.SSAEvent(start=11000, end=14000, text="No hay nadie.")]
    src = tmp_path / "film.es.sdh.srt"
    s.save(str(src))
    (tmp_path / "review.json").write_text(json.dumps({"sound_cues": [{"cue": "gunfire", "start": 1.0, "end": 3.0}]}))
    asked = []

    def fake_list(prompt, item, model=None, **kw):
        asked.append(prompt)
        lines = json.loads(prompt[prompt.rindex("\n\n") + 2:])
        english = {"¿Quién anda ahí?": "Who's there?", "[la puerta se cierra]": "[door closes]",
                   "No hay nadie.": "There's nobody."}
        return [{"number": x["number"], "translation": english[x["source"]]} for x in lines]

    monkeypatch.setattr(claude_api, "ask_list", fake_list)
    monkeypatch.setattr(claude_api, "batch", lambda a, b: 40)
    out = job.english_sdh_from(src, tmp_path / "review.json", tmp_path, "film")
    assert [e.plaintext for e in subtitles.load_subs(str(out))] == ["[gunfire]", "Who's there?", "[door closes]",
                                                                    "There's nobody."]
    assert len(asked) == 1 and "gunfire" not in asked[0].split("\n\n")[-1]     # the app's own cue was not sent
    assert "deaf and hard of hearing" in asked[0]


def test_sound_descriptions_go_into_the_films_language_and_back(tmp_path, monkeypatch):
    from toolkit import job, subtitles

    s = pysubs2.SSAFile()
    s.events = [pysubs2.SSAEvent(start=1000, end=3000, text="[gunfire]"),
                pysubs2.SSAEvent(start=4000, end=7000, text="¿Quién anda ahí?"),
                pysubs2.SSAEvent(start=8000, end=10000, text="[tense music playing]"),
                pysubs2.SSAEvent(start=11000, end=13000, text="[gunfire]")]
    src = tmp_path / "film.es.sdh.srt"
    s.save(str(src))
    (tmp_path / "review.json").write_text(json.dumps({"sound_cues": [{"cue": "gunfire"}, {"cue": "tense music playing"}]}))
    asked = []

    def fake_list(prompt, item, model=None, **kw):
        asked.append(prompt)
        if "sound descriptions" in prompt and "Translate these film subtitles" not in prompt:
            return [{"english": "[gunfire]", "translation": "[disparos]"},
                    {"english": "[tense music playing]", "translation": "música tensa"},      # lost its brackets: not used
                    {"english": "[never asked]", "translation": "[x]"}]
        lines = json.loads(prompt[prompt.rindex("\n\n") + 2:])
        return [{"number": x["number"], "translation": "Who's there?"} for x in lines]

    monkeypatch.setattr(claude_api, "ask_list", fake_list)
    monkeypatch.setattr(claude_api, "batch", lambda a, b: 40)
    back = job.cues_into(src, subtitles.rules_for("es", sdh=True))
    assert back == {"[disparos]": "[gunfire]"} and "Spanish" in asked[0]
    assert [e.plaintext for e in subtitles.load_subs(str(src))] == ["[disparos]", "¿Quién anda ahí?",
                                                                    "[tense music playing]", "[disparos]"]
    out = job.english_sdh_from(src, tmp_path / "review.json", tmp_path, "film", english=back)
    assert [e.plaintext for e in subtitles.load_subs(str(out))] == ["[gunfire]", "Who's there?",
                                                                    "[tense music playing]", "[gunfire]"]
    assert len(json.loads(asked[1][asked[1].rindex("\n\n") + 2:])) == 1      # only the line of dialogue was sent

    monkeypatch.setattr(claude_api, "ask_list", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no answer")))
    assert job.cues_into(src, subtitles.rules_for("es", sdh=True)) == {}   # the file is left as it was
