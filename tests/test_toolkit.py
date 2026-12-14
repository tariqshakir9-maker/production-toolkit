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
    assert "crowbar" in [w.lower() for w in bd[1].elements["weapons"]]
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


LOW_TIDE_FOR_TITLE = ROOT / "samples" / "low_tide.fountain"


def test_title_page_names_the_writer(tmp_path):
    assert screenplay.load(LOW_TIDE_FOR_TITLE).writer == "Production Toolkit test script (original)"
    pdf = screenplay.load(LOW_TIDE_FOR_TITLE.with_suffix(".pdf"))
    assert (pdf.title, pdf.writer) == ("LOW TIDE", "Production Toolkit test script (original)")
    page = screenplay.title_page
    assert page(['"BODYGUARD"', "Episode 1", "", "by", "", "JED EXAMPLE"]) == ("BODYGUARD", "Jed Example")
    assert page(["THE THING", "Screenplay by", "Ana de Example", "and", "Lars von Sample", "", "1 High Street"]) \
        == ("THE THING", "Ana de Example and Lars von Sample")
    assert page(["X", "Written by", "Ann Example", "ann@example.com"]) == ("X", "Ann Example")
    assert page(["By the door, a man waits."]) == ("", "")           # a sentence, not a credit
    assert page(["TITLE", "Written by", "", "12 March 2020"]) == ("", "")
    plain = tmp_path / "plain.txt"
    plain.write_text("THE LONG ROOM\n\nWritten by\n\nAnn Example\n\nINT. ROOM - DAY\n\nA room.\n")
    assert screenplay.load(plain).writer == "Ann Example"


def test_final_draft_title_page_is_not_part_of_the_script():
    fdx = """<?xml version="1.0" encoding="UTF-8"?><FinalDraft DocumentType="Script" Version="5"><Content>
<Paragraph Type="Scene Heading"><Text>INT. HOUSE - DAY</Text></Paragraph>
<Paragraph Type="Action"><Text>A room.</Text></Paragraph>
</Content>
<HeaderAndFooter><Header><Paragraph Alignment="Right"><DynamicLabel Type="Page #"/><Text>.</Text></Paragraph></Header></HeaderAndFooter>
<TitlePage><HeaderAndFooter><Header><Paragraph><Text>header</Text></Paragraph></Header></HeaderAndFooter><Content>
<Paragraph Alignment="Center"><Text></Text></Paragraph>
<Paragraph Alignment="Center"><Text Style="Underline">THE LONG ROOM</Text></Paragraph>
<Paragraph Alignment="Center"><Text>Written by</Text></Paragraph>
<Paragraph Alignment="Center"><Text>Ann Example</Text></Paragraph>
<Paragraph Alignment="Left"><Text>ann@example.com</Text></Paragraph>
</Content></TitlePage></FinalDraft>"""
    sp = screenplay.parse_fdx(fdx, "File Name")
    assert (sp.title, sp.writer) == ("THE LONG ROOM", "Ann Example")
    assert [(e.kind, e.text) for e in sp.scenes[0].elements] == [("action", "A room.")]


def test_coverage_report_is_tidied_and_checked():
    sp = screenplay.load(LOW_TIDE_FOR_TITLE)
    st = coverage.stats(sp)
    assert "| **Writer** | Production Toolkit test script (original) |" in coverage.template(st)
    good = (ROOT / "examples" / "low_tide" / "coverage" / "coverage.md").read_text(encoding="utf-8")
    md, missing = coverage.finish("Here is the coverage:\n\n```markdown\n" + good + "\n```", st)
    assert missing == [] and md.startswith("# Coverage: LOW TIDE")
    got = coverage.parse(md)
    assert (got["script"], got["writer"]) == ("CONSIDER", "CONSIDER")
    assert got["grades"]["Pacing"] == "Fair" and len(got["grades"]) == len(coverage.GRADE_AREAS)
    # a small model's habits: the writer left blank, a grade as a word, a grade left out, no numbers
    rough = good.split("\n---\n")[0].replace("| **Writer** | Production Toolkit test script (original) |", "| **Writer** | (fill in) |") \
        .replace("| Dialogue | | X | | |", "| Dialogue | | Good | | |").replace("| Pacing | | | X | |", "| Pacing | | | | |")
    md, missing = coverage.finish(rough, st)
    assert "| **Writer** | Production Toolkit test script (original) |" in md
    assert "| Dialogue |  | X |  |  |" in md and "Script by the numbers" in md
    assert missing == ["a grade for Pacing"]
    loose = good.replace("| Premise / concept | | X | | |", "| **Premise/Concept** | | ✓ | | |") \
        .replace("| Producibility (budget fit) | | | X | |", "| Producibility | | | Fair | |")
    md, missing = coverage.finish(loose, st)                        # the rows spelled another way
    assert missing == [] and coverage.parse(md)["grades"]["Premise / concept"] == "Good"
    assert "| Producibility (budget fit) |  |  | X |  |" in md
    said = coverage.parse("## Verdict\n**Script: PASS.** Close to a CONSIDER, but the ending fails.\n\n"
                          "**Writer: CONSIDER.** Read the next one.")
    assert (said["script"], said["writer"]) == ("PASS", "CONSIDER")
    md, missing = coverage.finish(coverage.template(st), st)      # the template sent back unfilled
    assert missing == ["the logline", "the synopsis", "the comments", "the grades",
                       "the verdict (PASS, CONSIDER or RECOMMEND)"]


def test_coverage_page_for_a_client(tmp_path):
    st = coverage.stats(screenplay.load(LOW_TIDE_FOR_TITLE))
    good = (ROOT / "examples" / "low_tide" / "coverage" / "coverage.md").read_text(encoding="utf-8")
    page = coverage.report_html(good, st, "Check <this> first.")
    assert "<h1>LOW TIDE</h1>" in page and "Written by Production Toolkit test script (original)" in page
    assert page.count("class='badge CONSIDER'") == 2 and "Check &lt;this&gt; first." in page
    assert page.count("class='dot on'") == len(coverage.GRADE_AREAS)
    for part in ("Logline", "In short", "Synopsis", "Characters", "Comments", "Grades", "Verdict",
                 "The script by the numbers", "Broadchurch, Shetland, Hinterland"):
        assert part in page
    assert "<hr" not in page
    bare = coverage.report_html("# Coverage\n\nNo headings at all.", st)     # whatever came back still makes a page
    assert "Not given" in bare and "The script by the numbers" in bare
    out = coverage.render(str(ROOT / "examples" / "low_tide" / "coverage" / "coverage.md"), str(LOW_TIDE_FOR_TITLE),
                          str(tmp_path / "c.html"))
    assert out["page"].read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_coverage_asks_again_when_parts_are_missing(tmp_path, monkeypatch):
    from toolkit import claude_api
    good = (ROOT / "examples" / "low_tide" / "coverage" / "coverage.md").read_text(encoding="utf-8")
    asked = []

    def fake_ask(prompt, model=None, **kw):
        asked.append(prompt)
        return "# Coverage: LOW TIDE\n\n## Logline\nShort." if len(asked) == 1 else good

    monkeypatch.setattr(claude_api, "ask", fake_ask)
    monkeypatch.setattr(claude_api, "engine", lambda: "claude")
    paths = coverage.run(str(LOW_TIDE_FOR_TITLE), str(tmp_path), use_api=True)
    assert len(asked) == 2 and "left out the logline; the synopsis" in asked[1]
    assert paths["report"].read_text(encoding="utf-8").startswith("# Coverage: LOW TIDE")
    assert "class='badge CONSIDER'" in paths["page"].read_text(encoding="utf-8")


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


# ------------------------------------------------------------------ "Low Tide": harder, original test script
LOW_TIDE = ROOT / "samples" / "low_tide.fountain"
LOW_TIDE_PDF = ROOT / "samples" / "low_tide.pdf"
LOW_TIDE_SRT = ROOT / "samples" / "low_tide.en.srt"


def test_low_tide_scenes_and_labels():
    sp = screenplay.load(LOW_TIDE)
    assert len(sp.scenes) == 12
    assert [s.label for s in sp.scenes] == [str(n) for n in range(1, 13)]
    assert [s.day_night for s in sp.scenes][-2:] == ["DAWN", "DAWN"]
    assert sp.scenes[4].day_night == "DAY"          # CONTINUOUS inherits from the scene before
    assert sp.scenes[2].speaking_characters == ["O'NEILL", "MAYA"]  # dual dialogue read as two speeches


def test_pdf_matches_fountain():
    a, b = screenplay.load(LOW_TIDE_PDF), screenplay.load(LOW_TIDE)
    assert [s.heading for s in a.scenes] == [s.heading for s in b.scenes]
    assert [s.label for s in a.scenes] == [s.label for s in b.scenes]
    assert [s.speaking_characters for s in a.scenes] == [s.speaking_characters for s in b.scenes]
    # The PDF is measured on its real pages (4 pages); Fountain is estimated from line counts.
    assert all(s.measured_eighths for s in a.scenes)
    assert sum(s.eighths for s in a.scenes) == 32
    assert abs(sum(s.eighths for s in a.scenes) - sum(s.eighths for s in b.scenes)) <= 8


def test_fdx_dual_dialogue_and_numbers():
    fdx = """<FinalDraft DocumentType="Script"><Content>
    <Paragraph Number="7A" Type="Scene Heading"><Text>INT. CAR (MOVING) - </Text><Text>NIGHT</Text></Paragraph>
    <Paragraph Type="Action"><Text>MAYA grips the wheel.</Text></Paragraph>
    <Paragraph><DualDialogue>
      <Paragraph Type="Character"><Text>MAYA</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>Left.</Text></Paragraph>
      <Paragraph Type="Character"><Text>JAMES</Text></Paragraph>
      <Paragraph Type="Dialogue"><Text>Right.</Text></Paragraph>
    </DualDialogue></Paragraph>
    </Content></FinalDraft>"""
    sp = screenplay.parse_fdx(fdx)
    sc = sp.scenes[0]
    assert sc.label == "7A" and sc.location == "CAR (MOVING)" and sc.day_night == "NIGHT"
    assert sc.speaking_characters == ["MAYA", "JAMES"]
    assert "MAYA: Left." in sc.text and "Left.Right" not in sc.text


def test_low_tide_breakdown():
    bd = {b.label: b for b in breakdown.break_down(screenplay.load(LOW_TIDE))}
    assert "MAYA" in bd["1"].elements["cast"]                       # "DETECTIVE MAYA OKAFOR (40s...)"
    assert not any("Maya" in p for p in bd["1"].elements.get("props", []))
    assert any("Reporters" in x for x in bd["9"].elements["background"])
    assert any("Skipper" in a for a in bd["4"].elements["animals"])
    assert bd["8"].elements.get("stunts") and bd["8"].elements.get("vfx")
    assert any("shotgun" in w.lower() for w in bd["11"].elements["weapons"])
    assert bd["10"].elements.get("makeup")                          # cut lip, bruise, bandage
    assert not bd["1"].elements.get("stunts")                       # "waves smash" is not a stunt


def test_schedule_never_mixes_day_and_night():
    bd = breakdown.break_down(screenplay.load(LOW_TIDE))
    for limit in (8, 16, 40):
        days = breakdown.draft_schedule(bd, limit)
        assert sorted(s.number for d in days for s in d) == list(range(1, 13))
        for d in days:
            assert len({breakdown.WORK_PERIOD[s.day_night] for s in d}) == 1
            assert sum(s.eighths for s in d) <= limit or len(d) == 1
            dawn = [s.day_night in ("DAWN", "DUSK") for s in d]
            assert dawn == sorted(dawn)                             # dawn/dusk at the end of the day
            assert len({breakdown.location_group(s.location) for s in d}) <= 3 or len(d) == 1


def test_cast_ids_by_importance():
    ids = breakdown.cast_ids(breakdown.break_down(screenplay.load(LOW_TIDE)))
    assert ids["MAYA"] == 1


def test_netflix_rules_match_guides():
    # Checked against the Netflix partner help centre guides on 2026-12-09.
    r = subtitles.rules_for
    assert (r("en")["chars"], r("en")["cps_limit"], r("en", kids=True)["cps_limit"]) == (42, 20, 17)
    assert (r("es")["cps_limit"], r("es", kids=True)["cps_limit"]) == (17, 13)
    assert r("de", sdh=True)["cps_limit"] == 20
    assert r("hi")["cps_limit"] == 22 and r("ar")["cps_limit"] == 20
    assert (r("ja")["chars"], r("ja")["cps_limit"]) == (13, 4)
    assert (r("zh", sdh=True)["chars"], r("ko")["cps_limit"]) == (18, 12)
    assert r("pt-BR")["name"] == "Portuguese (Brazil)"
    assert r("fr")["verified"] is False
    import pytest
    with pytest.raises(ValueError):
        r("xx")


def test_korean_counts_latin_as_half():
    r = subtitles.rules_for("ko")
    assert subtitles.char_count("안녕 OK", r) == 3.5


def test_gap_rules():
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=0, end=1000, text="One."))
    subs.append(pysubs2.SSAEvent(start=1208, end=2500, text="Two."))     # 5-frame gap: must close
    subs.append(pysubs2.SSAEvent(start=2500, end=3500, text="Three."))   # 0 gap: must open to 2 frames
    subs.append(pysubs2.SSAEvent(start=4500, end=5500, text="Four."))    # 1 s gap: fine
    rules = [i.rule for i in subtitles.qc(subs)]
    assert rules == ["Gap should be closed", "Gap too small"]
    subtitles.autofix(subs)
    assert subtitles.qc(subs) == []
    assert subs[0].end == 1208 - 83 and subs[1].end == 2500 - 83


def test_low_tide_subtitles_fix(tmp_path):
    r = subtitles.run_qc(str(LOW_TIDE_SRT), out_dir=str(tmp_path), fix=True)
    found = {i.rule for i in r["issues"]}
    assert {"Out of order", "Empty subtitle", "Extra spaces / blank line", "Unneeded line break",
            "Gap should be closed", "Overlap", "Too many lines", "Too long on screen"} <= found
    left = {i.rule for i in r["remaining"]}
    assert left <= {"Reading speed too fast", "Line too long"}          # only rewording is left
    fixed = pysubs2.load(str(r["fixed"]))
    assert fixed[6].text == r"{\i1}Drowned. No marks.{\i0}\N{\i1}Pathologist says he went in alive.{\i0}"


def test_rewrap_keeps_articles_with_nouns():
    out = subtitles._rewrap("I told you that I would be waiting at the old harbour wall", 42)
    top = out.split("\\N")[0]
    assert top.split()[-1].lower() not in subtitles.WEAK_LINE_ENDINGS


def test_worksheet_moves_with_source(tmp_path):
    import shutil
    src = tmp_path / "a" / "ep.srt"
    src.parent.mkdir()
    shutil.copy(SRT, src)
    ws = subtitles.export_for_translation(str(src), "es", str(tmp_path / "a" / "ws.json"))
    moved = tmp_path / "b"
    shutil.copytree(tmp_path / "a", moved)
    data = json.loads((moved / "ws.json").read_text())
    for it in data["items"]:
        it["translation"] = "Hola."
    (moved / "ws.json").write_text(json.dumps(data))
    out = subtitles.import_translation(str(moved / "ws.json"), str(moved / "ep.es.srt"))
    assert pysubs2.load(str(out))[0].text == "Hola."


def test_two_speaker_hyphens_by_language():
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=0, end=3000, text="-Revisa el barco.\\N-Ya lo reviso."))
    assert [i.rule for i in subtitles.qc(subs, "es")] == ["Two-speaker format"]
    subtitles.autofix(subs, "es")
    assert subs[0].text == "- Revisa el barco.\\N- Ya lo reviso." and subtitles.qc(subs, "es") == []
    en = pysubs2.SSAFile()
    en.append(pysubs2.SSAEvent(start=0, end=3000, text="- Check the boat.\\N- I'm checking."))
    subtitles.autofix(en, "en")
    assert en[0].text == "-Check the boat.\\N-I'm checking."


def test_title_case_and_shotlist_folder(tmp_path):
    from toolkit.breakdown import _title
    from toolkit.storyboard import make_shotlist
    assert _title("MAYA'S CAR (MOVING)") == "Maya's Car (Moving)"
    assert _title("HOSPITAL - ICU") == "Hospital - ICU"
    out = make_shotlist(str(ROOT / "samples" / "low_tide.fountain"), str(tmp_path / "board"), 2)
    assert out.name == "shotlist.json" and out.exists()


def test_awkward_inputs_give_plain_errors(tmp_path, capsys):
    from toolkit.__main__ import main
    from toolkit.subtitles import load_subs
    empty = tmp_path / "empty.srt"
    empty.write_text("")
    assert main(["subs-qc", str(empty), "-l", "en"]) == 1
    prose = tmp_path / "notes.txt"
    prose.write_text("Just some notes, no scenes.\n")
    assert main(["breakdown", str(prose), "-o", str(tmp_path / "bd")]) == 1
    assert "no scene headings" in capsys.readouterr().err
    old = tmp_path / "old.srt"  # Windows-1252 file with accents
    old.write_bytes(b"1\r\n00:00:01,000 --> 00:00:03,000\r\nCaf\xe9 cr\xe8me.\r\n")
    assert load_subs(str(old))[0].text == "Café crème."


def test_uk_headings_story_days_and_margins():
    from toolkit.screenplay import _clean_page, split_heading_full
    assert split_heading_full("INT. TOWER BLOCK. STAIRWELL. DAWN. DAY 1.") == (
        "INT", "TOWER BLOCK - STAIRWELL", "DAWN", "DAY 1")
    assert split_heading_full("EXT/.INT. MINISTERIAL VEHICLE. NEXT DAY. DAY")[:2] == ("INT/EXT", "MINISTERIAL VEHICLE")
    assert split_heading_full("EXT. ST. PAUL'S CATHEDRAL - DAY")[1] == "ST. PAUL'S CATHEDRAL"
    assert split_heading_full("INT. HOLIDAY INN - LOBBY - NIGHT")[1:3] == ("HOLIDAY INN - LOBBY", "NIGHT")
    assert split_heading_full("INT. AC-12 OFFICE. DAY 2.")[2:] == ("DAY", "DAY 2")
    # As-broadcast scripts: timecodes on the left, music notes and revision bars on the right.
    page = ["10:00:09    INT. TRAIN CARRIAGE 5. NIGHT",
            "            David watches him turn to a bin, his hand being                 Music",
            "            withdrawn.                                                     |",
            "                                                                           |"]
    cleaned = _clean_page(page)
    assert cleaned[0].strip() == "INT. TRAIN CARRIAGE 5. NIGHT" and cleaned[0].startswith(" " * 12)
    assert cleaned[1].rstrip().endswith("being") and cleaned[2].strip() == "withdrawn." and cleaned[3] == ""


def test_town_areas_group_by_place():
    from toolkit.breakdown import find_areas, location_group
    locs = ["KINGSGATE - PUB", "KINGSGATE - LAY-BY", "KINGSGATE - POLICE STATION", "POLICE STATION",
            "HOSPITAL - ICU", "HOSPITAL - CORRIDOR"]
    areas = find_areas(locs)
    assert areas == {"KINGSGATE"}
    assert location_group("KINGSGATE - POLICE STATION", areas) == "POLICE STATION"
    assert location_group("HOSPITAL - ICU", areas) == "HOSPITAL"


def test_capital_letter_at_sentence_start():
    import pysubs2
    from toolkit import subtitles as st
    subs = pysubs2.SSAFile()
    for i, text in enumerate(["Hello there.", "where are you from?", "I think", "we should go.", "{\\i1}run!{\\i0}"]):
        subs.events.append(pysubs2.SSAEvent(start=i * 3000, end=i * 3000 + 2000, text=text))
    rules = [x.rule for x in st.qc(subs)]
    assert rules.count("Small first letter") == 2  # "we should go." continues the sentence
    st.autofix(subs)
    texts = [e.text for e in subs.events]
    assert texts[1] == "Where are you from?" and texts[3] == "we should go." and texts[4] == "{\\i1}Run!{\\i0}"


def test_sound_descriptions_keep_their_small_first_letter(tmp_path):
    import pysubs2
    from toolkit import subtitles as st
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=1000, end=3000, text="[music playing]"))
    subs.append(pysubs2.SSAEvent(start=4000, end=6000, text="(whispering) come here."))
    subs.append(pysubs2.SSAEvent(start=7000, end=9000, text="come here."))
    rules = [i.rule for i in st.qc(subs, "en", 24.0, sdh=True)]
    assert rules == ["Small first letter"]
    st.autofix(subs, "en", 24.0, sdh=True)
    assert [e.text for e in subs] == ["[music playing]", "(whispering) come here.", "Come here."]


def test_qc_report_page_for_a_client(tmp_path):
    import pysubs2
    from toolkit import subtitles as st
    subs = pysubs2.SSAFile()
    subs.append(pysubs2.SSAEvent(start=1000, end=1300, text="Far too quick to read & much too long <b>for</b> one line of text."))
    subs.append(pysubs2.SSAEvent(start=1400, end=4000, text="fine."))
    src = tmp_path / "film.en.srt"
    subs.save(str(src))
    r = st.run_qc(str(src), "en", 24.0, out_dir=str(tmp_path / "qc"), fix=True)
    page = r["reports"]["html"].read_text(encoding="utf-8")
    assert "Subtitle QC report" in page and "film.en.srt" in page and "to fix" in page
    assert "Timing against shot changes</td><td>needs the video</td><td>not checked" in page
    assert "Reading speed</td><td>at most 20 characters a second" in page
    assert "read &amp; much" in page and "<b>for" not in page                  # text is shown, never run
    assert "fixed)" in page and "automatic fix" in page
    clean = pysubs2.SSAFile()
    clean.append(pysubs2.SSAEvent(start=1000, end=3000, text="All good here."))
    clean.save(str(tmp_path / "ok.srt"))
    ok = st.run_qc(str(tmp_path / "ok.srt"), "en", 24.0, out_dir=str(tmp_path / "qc2"), fix=True)
    assert "verdict pass" in ok["reports"]["html"].read_text(encoding="utf-8")
