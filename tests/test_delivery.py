"""SCC and iTT caption files, and the Filmhub-ready pack."""
import re
import xml.etree.ElementTree as ET

import pysubs2
import pytest

from toolkit import autosub, delivery as d, subtitles as st


def make(*events):
    subs = pysubs2.SSAFile()
    for start, end, text in events:
        subs.append(pysubs2.SSAEvent(start=start, end=end, text=text))
    return subs


SAMPLE = [(1000, 3000, "Hello there."),
          (3083, 5500, "This is a much longer subtitle line that\\Nruns to two lines of forty-two chars."),
          (5583, 7000, "-Who's there?\\N-Me. ¿Qué pasó, señor? ¡Ándale!"),
          (9000, 11000, "{\\i1}An italic narrator line.{\\i0}"),
          (11083, 12000, "[music playing] ♪"),
          (20000, 22000, "Café “quoted” — naïve façade… über Größe")]


def test_drop_frame_timecode_counts_real_time():
    assert d._df_timecode(0) == "00:00:00;00"
    assert d._df_timecode(1800) == "00:01:00;02"         # frames 00 and 01 are skipped each minute
    assert d._df_timecode(17982) == "00:10:00;00"        # but not every tenth minute
    assert d._df_timecode(107892) == "01:00:00;00"       # so an hour of timecode is an hour of film
    for n in (1, 29, 1799, 1801, 17981, 17983, 107891, 215784, 1234567):
        assert d._timecode_frames(d._df_timecode(n)) == n


def test_every_byte_has_odd_parity_and_known_codes_match_the_standard():
    assert (d.ENM, d.RCL, d.EDM, d.EOC) == ("94ae", "9420", "942c", "942f")
    assert d._word(0x14, 0x70) == "9470" and d._word(0x17, 0x21) == "97a1" and d._word(0x11, 0x37) == "9137"
    for a in range(128):
        assert bin(d._parity(a)).count("1") % 2 == 1


def test_scc_round_trip_keeps_words_times_and_italics(tmp_path):
    path = d.write_scc(make(*SAMPLE), tmp_path / "x.scc")
    text = path.read_text()
    assert text.startswith("Scenarist_SCC V1.0\n\n")
    assert all(re.fullmatch(r"\d\d:\d\d:\d\d;\d\d\t[0-9a-f]{4}( [0-9a-f]{4})*", x) for x in text.split("\n")[2:] if x)
    back = d.read_scc(path)
    assert [e.text for e in back] == [
        "Hello there.",
        "This is a much longer\\Nsubtitle line that runs to\\Ntwo lines of forty-two chars.",
        "-Who's there?\\N-Me. ¿Qué pasó, señor? ¡Ándale!",
        "{\\i1}An italic narrator line.{\\i0}",
        "[music playing] ♪",
        'Café "quoted" — naïve façade...\\Nüber Größe']
    for (start, end, _), ev in zip(SAMPLE, back):       # within a frame of 29.97
        assert abs(ev.start - start) <= 34 and abs(ev.end - end) <= 34
    assert all(len(x) <= 32 for e in back for x in st.plain_lines(e))


def test_scc_is_read_the_same_by_another_program(tmp_path):
    pycaption = pytest.importorskip("pycaption")
    path = d.write_scc(make(*SAMPLE), tmp_path / "x.scc")
    caps = pycaption.SCCReader().read(path.read_text()).get_captions("en-US")
    flat = lambda s: " ".join(s.replace("\xa0", " ").split())
    assert [flat(c.get_text()) for c in caps] == [flat(st.TAG_RE.sub("", e.text).replace("\\N", " "))
                                                  for e in d.read_scc(path)]
    for (start, _, _), c in zip(SAMPLE, caps):
        assert abs(c.start / 1000 - start) <= 70


def test_scc_caption_too_close_to_be_sent_in_time_shows_late_not_scrambled(tmp_path):
    long = "A long line of words that takes a while\\Nto send down the caption channel, see."
    path = d.write_scc(make((1000, 2000, long), (2083, 2900, long), (2983, 5000, "Short.")), tmp_path / "x.scc")
    back = d.read_scc(path)
    assert len(back) == 3 and back[2].text == "Short."
    # 79 characters cannot be sent in the 1 second the first caption is up (the format carries
    # 60 characters a second), so the second shows late, stays long enough to read, and the third
    # still follows it
    assert 2083 <= back[1].start < 2083 + 2000 and back[1].duration >= 600
    assert all(a.end <= b.start for a, b in zip(back, list(back)[1:]))


def test_scc_refuses_letters_it_cannot_hold(tmp_path):
    with pytest.raises(ValueError, match="cannot hold"):
        d.write_scc(make((0, 1000, "Zażółć gęślą jaźń")), tmp_path / "x.scc")
    files = autosub.export_all(make((1000, 2000, "Привет")), tmp_path / "film.ru", "ru", 25.0)
    assert "scc" not in files and not (tmp_path / "film.ru.scc").exists() and files["itt"].is_file()


def test_a_client_scc_file_opens_like_any_subtitle_file(tmp_path):
    path = d.write_scc(make(*SAMPLE), tmp_path / "client.scc")
    assert len(st.load_subs(str(path))) == len(SAMPLE)
    (tmp_path / "bad.scc").write_text("hello")
    with pytest.raises(ValueError):
        st.load_subs(str(tmp_path / "bad.scc"))


def test_itt_times_are_frames_of_the_films_own_rate(tmp_path):
    subs = make((1000, 2500, "{\\i1}Narrator{\\i0}\\Nplain & simple"), (3600_000, 3601_000, "An hour in."))
    ns = "{http://www.w3.org/ns/ttml}"
    par = "{http://www.w3.org/ns/ttml#parameter}"
    root = ET.parse(d.write_itt(subs, tmp_path / "a.itt", "en", 24.0)).getroot()
    assert (root.get(par + "frameRate"), root.get(par + "frameRateMultiplier"), root.get(par + "timeBase"),
            root.get(par + "dropMode")) == ("24", "1 1", "smpte", "nonDrop")
    ps = root.findall(f".//{ns}p")
    assert (ps[0].get("begin"), ps[0].get("end")) == ("00:00:01:00", "00:00:02:12")
    assert ps[0].find(f"{ns}span").get("style") == "italic" and ps[0].find(f"{ns}br") is not None
    assert ps[1].get("begin") == "01:00:00:00"
    root = ET.parse(d.write_itt(subs, tmp_path / "b.itt", "en", 23.976)).getroot()
    assert (root.get(par + "frameRate"), root.get(par + "frameRateMultiplier")) == ("24", "999 1000")
    # at 23.976 an hour of film is 86,314 frames: 3 seconds and 14 frames short of an hour of timecode
    assert root.findall(f".//{ns}p")[1].get("begin") == "00:59:56:10"


def test_filmhub_style():
    subs = make((1000, 3000, "[music playing]"),
                (3083, 5500, "{\\i1}You're a jerk, Tom.{\\i0}"),
                (5583, 7000, "-Who's there?\\N-[Celia] It's me."),
                (7083, 9000, "[whispering] Look, Celia, we have to follow"),
                (9083, 11000, "our passions, you have your robotics"),
                (11083, 13000, "and I just want to be awesome in space."),
                (13020, 15000, "[Narrator] Forty years later..."),
                (20000, 22000, "<i>♪ La la la ♪</i>"))
    d.filmhub_style(subs, 24.0)
    assert [e.text for e in subs] == [
        "[MUSIC PLAYING]", "You're a jerk, Tom.", "-Who's there?\\N-CELIA: It's me.",
        "(whispering) Look, Celia,\\Nwe have to follow...", "our passions, you have your robotics...",
        "and I just want to be awesome in space.", "NARRATOR: Forty years later...", "La la la"]
    assert subs[6].start - subs[5].end >= 42
    assert d.filmhub_check(subs) == []


def test_filmhub_check_names_each_broken_rule():
    subs = make((0, 400, "Too short to read."),
                (1000, 9500, "On screen far too long."),
                (10000, 11000, "This line is longer than the forty-three characters allowed."),
                (12000, 12700, "Far too many words to read in the time that this one has got."[:43]),
                (13000, 15000, "{\\i1}italic{\\i0}"),
                (15010, 17000, "-One speaker\\nand no second hyphen"))
    found = " | ".join(d.filmhub_check(subs))
    for words in ("on screen 0.40 s", "on screen 8.50 s", "line of 60 characters", "characters a second",
                  "formatting marks", "gap of 10 ms", "hyphen at the start of both", "not SDH"):
        assert words in found, words


def test_filmhub_pack_writes_every_format_and_a_check_sheet(tmp_path):
    src = tmp_path / "film.en.sdh.srt"
    make((1000, 3000, "[door slams]"), (3083, 6000, "{\\i1}Who's there?{\\i0}")).save(str(src))
    r = d.filmhub_pack(src, tmp_path / "Filmhub-ready", "film", 24.0)
    assert sorted(r["files"]) == ["itt", "scc", "srt", "vtt"] and not r["problems"]
    srt = r["files"]["srt"].read_text()
    assert "[DOOR SLAMS]" in srt and "<i>" not in srt and "Who's there?" in srt
    assert "every caption follows the rules" in r["check"].read_text()
    assert [e.text for e in d.read_scc(r["files"]["scc"])] == ["[DOOR SLAMS]", "Who's there?"]
