import json
from pathlib import Path

import pysubs2

from toolkit import breakdown, coverage, screenplay, storyboard, subtitles

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "samples" / "tell_tale_heart.fountain"
SRT = ROOT / "samples" / "tell_tale_heart.en.srt"


def test_parse_scenes():
    sp = screenplay.load(SCRIPT)
    assert sp.title.startswith("The Tell-Tale Heart")
    assert [s.int_ext for s in sp.scenes] == ["INT", "INT", "EXT", "INT"]
    assert [s.day_night for s in sp.scenes] == ["NIGHT", "NIGHT", "NIGHT", "DAY"]
    assert sp.scenes[0].speaking_characters == ["OLD MAN", "NARRATOR"]


def test_split_heading():
    assert screenplay.split_heading("INT./EXT. CAR - MOVING - NIGHT") == ("INT/EXT", "CAR - MOVING", "NIGHT")
    assert screenplay.split_heading("EXT. BEACH - DAY #12#") == ("EXT", "BEACH", "DAY")
    assert screenplay.format_eighths(11) == "1 3/8"


def test_fdx():
    fdx = """<FinalDraft><Content>
    <Paragraph Type="Scene Heading"><Text>INT. LAB - NIGHT</Text></Paragraph>
    <Paragraph Type="Action"><Text>ANA lifts a SYRINGE.</Text></Paragraph>
    <Paragraph Type="Character"><Text>ANA</Text></Paragraph>
    <Paragraph Type="Dialogue"><Text>Hold still.</Text></Paragraph>
    </Content></FinalDraft>"""
    sp = screenplay.parse_fdx(fdx)
    assert sp.scenes[0].speaking_characters == ["ANA"]
    bd = breakdown.break_down(sp)
    assert "Syringe" in bd[0].elements["props"]


def test_breakdown_elements(tmp_path):
    bd = breakdown.break_down(screenplay.load(SCRIPT))
    assert "NARRATOR" in bd[1].elements["cast"]
    assert "crowbar" in bd[1].elements["weapons"]
    assert any("Police Officers" in x for x in bd[2].elements["background"])
    assert bd[2].elements.get("sfx")
    assert bd[3].elements.get("vfx")
    paths = breakdown.render("T", bd, tmp_path)
    assert all(p.exists() for p in paths.values())
    # editing the JSON and re-rendering works
    data = json.loads(paths["json"].read_text())
    data["scenes"][0]["elements"]["props"].append("Pocket watch")
    paths["json"].write_text(json.dumps(data))
    breakdown.rerender(str(paths["json"]))
    assert "Pocket watch" in paths["markdown"].read_text()


def test_schedule_respects_page_limit():
    bd = breakdown.break_down(screenplay.load(SCRIPT))
    days = breakdown.draft_schedule(bd, max_eighths_per_day=4)
    assert all(sum(s.eighths for s in d) <= 4 or len(d) == 1 for d in days)
    assert sorted(s.number for d in days for s in d) == [1, 2, 3, 4]


def test_subtitle_qc_and_fix(tmp_path):
    subs = pysubs2.load(str(SRT))
    rules = {i.rule for i in subtitles.qc(subs)}
    assert {"Line too long", "Too short", "Too long on screen", "Overlap", "Too many lines",
            "Gap too small", "Reading speed too fast"} <= rules
    subtitles.autofix(subs)
    remaining = {i.rule for i in subtitles.qc(subs)}
    assert remaining <= {"Reading speed too fast"}  # only condensing is left for a human/Claude


def test_rewrap_prefers_punctuation():
    assert subtitles._rewrap("I kept quite still. For a whole hour I did not move a muscle.", 42) == \
        "I kept quite still.\\NFor a whole hour I did not move a muscle."


def test_translation_roundtrip(tmp_path):
    ws = subtitles.export_for_translation(str(SRT), "es", str(tmp_path / "es.json"))
    data = json.loads(ws.read_text())
    for it in data["items"]:
        it["translation"] = "Texto de prueba"
    ws.write_text(json.dumps(data))
    out = subtitles.import_translation(str(ws), str(tmp_path / "es.srt"))
    subs = pysubs2.load(str(out))
    assert len(subs) == 7 and subs[0].text == "Texto de prueba"


def test_coverage(tmp_path):
    paths = coverage.run(str(SCRIPT), str(tmp_path), use_api=False)
    assert "NARRATOR" in paths["stats"].read_text()
    assert "PASS / CONSIDER / RECOMMEND" in paths["brief"].read_text()


def test_storyboard_without_key(tmp_path, monkeypatch):
    monkeypatch.delenv("FAL_KEY", raising=False)
    sl = storyboard.make_shotlist(str(SCRIPT), str(tmp_path / "shotlist.json"), panels_per_scene=2)
    page = storyboard.board(str(sl))
    assert page.exists() and len(list((tmp_path / "panels").glob("*.png"))) == 8
    video = storyboard.animatic(str(sl))
    assert video.exists() and video.stat().st_size > 1000
