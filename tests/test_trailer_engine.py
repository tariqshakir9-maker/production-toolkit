"""Cutline's engine: the editor's brain, its learning taste, the music finder, the cutter and make.run.

The end-to-end test makes a short film on the spot (drawn stills with hard cuts and a steady beat) and
replaces Whisper with fixed words, so it runs anywhere ffmpeg is installed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from toolkit import media
from toolkit.trailer import brain, checks, cut, make, music, study, timeline
from toolkit.trailer.taste import KNOBS, PRIOR, Taste

HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


# ------------------------------------------------------------------ small pieces
@pytest.mark.parametrize("name,title", [
    ("tears_of_steel_1080p.mov", "Tears of Steel"),
    ("THE.LONG.NIGHT.2024.2160p.WEB.mp4", "The Long Night"),
    ("My Film - final v3.mov", "My Film"),
    ("Kiss-Kiss_Bang.mxf", "Kiss Kiss Bang"),
    ("ElCamino.mp4", "ElCamino"),
])
def test_guess_title(name, title):
    assert make.guess_title(name) == title


def test_card_text_from_lines():
    assert brain.card_text("The world's changed, Celia.") == "The world's changed"
    assert brain.card_text("Well, nothing to worry about.") == "nothing to worry about"
    assert brain.card_text("Tom, there she is.") == "there she is"
    assert brain.card_text("I'm...") is None
    assert brain.card_text("Go!") is None                          # one word is not a card
    assert brain.card_text("We have to follow our passions and be awesome in space.") is None
    assert brain.card_text("It's not my fault, you know.") == "It's not my fault"   # the tag comes off


def test_one_line_told_across_two_cards():
    assert brain.card_pair("You are closer than you know.") == ("You are closer", "than you know")
    assert brain.card_pair("This blade has a dark past.") == ("This blade", "has a dark past")
    assert brain.card_pair("Remind her what love is.") == ("Remind her", "what love is")
    assert brain.card_pair("Look, Celia, there's a lesson to be learned from this.") == (
        "there's a lesson", "to be learned from this")
    assert brain.card_pair("Nothing to worry about.") is None          # no half stands on its own
    assert brain.card_pair("Shouldn't you be down there?") is None     # a question does not build
    assert brain.card_pair("We're out of time, we're out of time!") is None   # the same words twice
    assert brain.card_pair("I've been alone for as long as I can remember") is None   # too long
    for line in ("It has shed much innocent blood.", "We have to follow our passions."):
        a, b = brain.card_pair(line)
        assert a.split()[-1].lower() not in brain.STIFF_END and 2 <= len(b.split()) <= 5


def _shots_study(lengths, fps=24.0):
    n = int(sum(lengths) * fps)
    starts, t = [], 0.0
    for sec in lengths:
        starts.append(int(t * fps))
        t += sec
    shots = [{"index": i, "start": a, "end": (starts[i + 1] if i + 1 < len(starts) else n),
              "seconds": round(((starts[i + 1] if i + 1 < len(starts) else n) - a) / fps, 3), "motion_mean": 0.03,
              "motion_peak": 0.05, "bright": 0.5, "sat": 0.4, "dark": False, "speech": 0.0, "credits": False}
             for i, a in enumerate(starts)]
    rng = np.random.default_rng(1)
    return {"fps": fps, "duration": n / fps, "frames": n, "lines": [], "words": [], "shots": shots, "cuts": starts[1:],
            "soft": [], "motion": rng.uniform(0, 0.05, n), "bright": np.full(n, 0.5), "sat": np.full(n, 0.4)}


def test_a_long_take_is_offered_as_several_shots():
    st = _shots_study([3.0, 12.0, 4.0])
    shots = brain.candidates(st)["shots"]
    parts = [s for s in shots if s.get("part_of") == 1]
    assert len(parts) == 4 and parts[0]["start"] == st["shots"][1]["start"] and parts[-1]["end"] == st["shots"][1]["end"]
    assert len({s["index"] for s in shots}) == len(shots)                 # every part has its own number
    assert [s for s in shots if s.get("part_of") is None and s["index"] in (0, 2)]   # short takes stay whole


def test_credits_over_the_picture_are_kept_out(monkeypatch):
    st = _shots_study([5.0] * 30)                      # a 150 s film; lettering from 120 s on
    cands = brain.candidates(st)
    monkeypatch.setattr(make.study, "has_text", lambda film, t: t >= 122.0)
    picks = make._no_lettering("film.mp4", cands, Taste(), brain.choose(cands, Taste()))
    used = [s for k in ("big", "rush", "spare_big", "spare_rush") for s in picks[k]]
    assert used and all(s["end_s"] <= 120.0 + 1e-6 for s in used)      # nothing from just before the credits on
    assert picks["lettered"]


def test_one_burned_in_subtitle_late_in_the_film_only_rules_out_its_shot(monkeypatch):
    st = _shots_study([5.0] * 30)                      # a 150 s film; one shot at 100-105 s carries a subtitle
    cands = brain.candidates(st)
    monkeypatch.setattr(make.study, "has_text", lambda film, t: 100.0 <= t < 105.0)
    picks = make._no_lettering("film.mp4", cands, Taste(), brain.choose(cands, Taste()))
    used = [s for k in ("big", "rush", "spare_big", "spare_rush") for s in picks[k]]
    assert not [s for s in used if s["start_s"] < 104.0 and s["end_s"] > 101.0]
    assert [s for s in used if s["start_s"] >= 105.0]                     # the end of the film is still there
    assert make._credits_start([(95.0, False), (110.0, True), (130.0, True), (140.0, True)], 150.0) == 110.0
    assert make._credits_start([(110.0, True), (130.0, False)], 150.0) is None
    assert make._credits_start([(140.0, True)], 150.0) == 140.0


def test_your_own_card_words():
    assert [c["text"] for c in brain.user_cards("One village / one llama")] == ["One village", "one llama"]
    assert [c.get("pair") for c in brain.user_cards("One village / one llama")] == [1, 2]
    assert [c["text"] for c in brain.user_cards("The world has changed and so must we")] == [
        "The world has changed", "and so must we"]
    assert [c["text"] for c in brain.user_cards("Coming soon")] == ["Coming soon"]
    assert brain.user_cards("") == [] and brain.user_cards(None) == []
    assert len(brain.user_cards("a / b / c")) == 2


def test_flat_everyday_words_count_against_a_card():
    def feats(text):
        return brain.line_feats({"text": text, "start": 10, "end": 12, "clean_db": 12, "level_db": -20,
                                 "prob": 0.95}, 600)
    t = Taste()
    flat, strong = feats("We're almost done."), feats("The world's changed.")
    assert flat["plain"] > 0 and strong["plain"] == 0
    assert t.score("card", strong) > t.score("card", flat)


def test_saved_taste_gains_new_rules(tmp_path):
    old = {"version": 1, "weights": {"card": {"short": 2.0}}, "knobs": {}}
    (tmp_path / "taste.json").write_text(json.dumps(old))
    t = Taste.load(tmp_path / "taste.json")
    assert t.weights["card"]["short"] == 2.0                      # what it learned is kept
    assert t.weights["card"]["plain"] < 0 and "pair" in t.weights["card"]


def test_a_strong_line_becomes_two_cards_in_every_cut():
    st = {"fps": 24.0, "duration": 600.0, "frames": 14400, "cuts": [], "soft": [], "shots": []}
    pieces = []
    for i, (t0, text) in enumerate([(300.0, "You are closer than you know."), (420.0, "Sit still.")]):
        f = brain.line_feats({"text": text, "start": t0, "end": t0 + 2, "clean_db": 15, "level_db": -20,
                              "prob": 0.97}, 600)
        pieces.append({"id": f"p{i}", "text": text, "start": t0, "end": t0 + 2, "first": i, "last": i,
                       "prob": 0.97, "clean_db": 15, "level_db": -20, "n_words": len(text.split()),
                       "scene": i, "feats": f, "timing_ok": True, "ends_scene": True})
    cands = {"duration": 600.0, "shots": [], "pieces": pieces, "lines": []}
    picks = brain.choose(cands, Taste())
    assert [c["text"] for c in picks["cards"]] == ["You are closer", "than you know"]
    assert [c.get("pair") for c in picks["cards"]] == [1, 2]
    for kind in ("trailer", "teaser", "phone"):
        lay = brain.FORMATS[kind]["act1_pair"]
        assert lay.count("card") == 2 and lay[lay.index("card") + 1] == "big"   # a shot between the halves


def test_feats_basics():
    f = brain.line_feats({"text": "Look, Celia.", "start": 10, "end": 11, "clean_db": 9, "level_db": -18,
                          "prob": 0.95}, 600)
    assert f["order"] == 0.0 and f["name"] == 1.0                 # "Look," is a lead-in, not an order
    f = brain.line_feats({"text": "Remind her what love is.", "start": 10, "end": 12, "clean_db": 6,
                          "level_db": -20, "prob": 0.98}, 600)
    assert f["order"] == 1.0 and f["feel"] > 0


def test_taste_learns_and_stays_near_the_rules(tmp_path):
    t = Taste(path=tmp_path / "taste.json")
    good, bad = {"clean": 1.0, "question": 1.0}, {"clean": 0.2, "question": 0.0}
    before = t.score("bite", good) - t.score("bite", bad)
    for _ in range(30):
        t.learn("bite", [good], [bad], source="test")
    assert t.score("bite", good) - t.score("bite", bad) > before
    assert all(abs(v) <= 4.0 for v in t.weights["bite"].values())
    t.nudge("pace", 5.0)
    assert t.knob("pace") == KNOBS["pace"][2]                      # held inside its range
    t.save()
    again = Taste.load(tmp_path / "taste.json")
    assert again.weights["bite"] == t.weights["bite"] and again.lessons == t.lessons
    assert set(PRIOR) <= set(again.weights)


def test_flash_rule_and_picture_fitting():
    st = {"fps": 24.0, "frames": 2000, "duration": 2000 / 24, "cuts": [100, 200, 300], "words": []}
    assert brain.clean_span(st["cuts"], 120, 180)
    assert not brain.clean_span(st["cuts"], 95, 150)              # 5 frames of the shot before
    assert brain.clean_span(st["cuts"], 90, 150)                  # 10 frames: allowed
    p = brain.fit_fixed(st, 205 / 24, 230 / 24, 48)
    assert p is not None and brain.clean_span(st["cuts"], p, p + 48) and p <= 205 + brain.LEAD
    p0, p1 = brain.fit_free(st, 196 / 24, 260 / 24)
    assert brain.clean_span(st["cuts"], p0, p1)


def test_sound_window_keeps_whole_words():
    words = [{"text": " No!", "start": 9.0, "end": 9.5}, {"text": " You", "start": 9.52, "end": 9.7},
             {"text": " broke", "start": 9.7, "end": 10.0}, {"text": " it.", "start": 10.0, "end": 10.4},
             {"text": " Run!", "start": 10.45, "end": 10.8}]
    st = {"words": words, "duration": 60.0}
    piece = {"start": 9.52, "end": 10.4}
    a0, a1 = brain.sound_window(st, piece, Taste())
    assert a0 <= 9.50 and a1 >= 10.42                             # own words whole
    assert a1 <= 10.45                                            # not into "Run!"
    assert brain._timing_ok(words, 9.52, 10.4)
    # the next line starts the instant this one ends ("Emo, why?" "Why?"): the sound stops there too
    touching = words[:4] + [{"text": " Why?", "start": 10.4, "end": 10.8}]
    a0, a1 = brain.sound_window({"words": touching, "duration": 60.0}, piece, Taste())
    assert a1 <= 10.43
    squashed = words[:1] + [{"text": " You", "start": 9.5, "end": 9.5}] + words[2:]
    assert not brain._timing_ok(squashed, 9.5, 10.4)


def test_music_none_grid():
    m = music.none()
    g = brain.Grid(m, 24.0, 100)
    assert g.at(0) == 100 and g.frames(0, 4) == 48 and g.available > 100


# ------------------------------------------------------------------ the whole run
LINES = [  # (start, end, text): a pretend scene early on, a few lines in the middle, a closing line
    (2.0, 3.0, "You're late again, Sam!"), (3.4, 5.6, "Why don't you ever listen to me?"),
    (6.0, 7.0, "We're done."), (18.0, 19.6, "Remember what we promised."),
    (24.0, 25.2, "Run, now!"), (33.0, 34.4, "This changes everything."),
    (40.0, 44.5, "I was wrong about you, but that's no reason to blow up the bridge."),
]


def _fake_words():
    out = []
    for s, e, text in LINES:
        ws = text.split()
        step = (e - s) / len(ws)
        for i, w in enumerate(ws):
            out.append(media.Word(" " + w, round(s + i * step, 3), round(s + (i + 0.9) * step, 3), 0.97))
    return out


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg is not installed")
    from toolkit.trailer import _demo
    root = tmp_path_factory.mktemp("engine")
    film = _demo.make_sample_film(str(root / "The Long Night.mp4"), 60, size=(640, 360))
    mp = pytest.MonkeyPatch()
    mp.setenv("CUTLINE_HOME", str(root / "home"))
    mp.setattr(media, "transcribe", lambda audio, language=None, model=None, **kw: (_fake_words(), "en", []))
    heard = []

    def listen(plan, video, language=None, transcribe=None):
        # the first cut's first listen "mishears" its first spoken line, so the engine has to swap it
        spoken = [e.get("pick") for e in plan["events"] if e.get("speech") and e.get("pick")]
        heard.append((plan["kind"], spoken))
        if len(heard) == 1 and spoken:
            return [{"name": "Every line heard in full", "ok": False, "note": "test"}], {spoken[0]}
        return [{"name": "Every line heard in full", "ok": True, "note": "test"}], set()
    mp.setattr(checks, "listen_checks", listen)
    seen = []
    result = make.run(film, str(root / "out"), cuts=("teaser", "phone"), keep_work=True,
                      progress=lambda stage, frac, note, image=None: seen.append((stage, frac, note, image)))
    yield {"root": root, "film": film, "result": result, "seen": seen, "heard": heard}
    mp.undo()


def test_run_makes_every_cut(made):
    r = made["result"]
    assert [c["kind"] for c in r["cuts"]] == ["teaser", "phone"]
    for c in r["cuts"]:
        assert Path(c["video"]).is_file() and Path(c["poster"]).is_file() and Path(c["timeline"]).is_file()
        w, h = (1920, 1080) if c["kind"] == "teaser" else (1080, 1920)
        assert (c["width"], c["height"]) == (w, h)
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height", "-of", "csv=p=0", c["video"]], capture_output=True, text=True)
        assert out.stdout.strip() == f"{w},{h}"
    assert Path(r["report"]).is_file()
    assert {s for s, *_ in made["seen"]} >= {"listen", "watch", "music", "choose", "cut", "check"}
    phone = next(c for c in r["cuts"] if c["kind"] == "phone")      # and a copy with the lines on the picture
    assert Path(phone["captioned"]).is_file() and "(captions)" in Path(phone["captioned"]).name
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", phone["feed"]], capture_output=True, text=True)
    assert out.stdout.strip() == "1080,1350"                       # and a 4:5 post for the feeds
    readme = (Path(r["folder"]) / "READ ME.txt").read_text(encoding="utf-8")   # and a note on every file
    for c in r["cuts"]:
        assert Path(c["video"]).name in readme and Path(c["poster"]).name in readme
    assert Path(phone["feed"]).name in readme and "checked the cuts" in readme
    for c in r["cuts"]:                        # every cut with words in it comes with its subtitle file
        if c.get("subtitles"):
            assert Path(c["subtitles"]).read_text(encoding="utf-8").startswith("1\n")
    assert any(c.get("subtitles") for c in r["cuts"])


def test_run_checks_pass(made):
    items = made["result"]["checks"]["items"]
    must = ("No flashes of the wrong shot", "No word cut off", "Exact length", "Sound matches picture", "Loudness",
            "Titles inside the safe area", "No stray frames in the finished cut", "Dissolves blend cleanly")
    for it in items:
        if any(it["name"].endswith(m) for m in must):
            assert it["ok"], it


def test_run_timeline_reads_back(made):
    for c in made["result"]["cuts"]:
        tl = timeline.read_fcp7_xml(c["timeline"])
        assert tl["video"] and timeline.check(tl) == []
        assert tl["duration"] == json.loads((Path(c["timeline"]).parent / "timeline.json").read_text())["duration"]


def test_run_found_the_beat(made):
    mem = json.loads((Path(made["result"]["folder"]) / make.MEMORY).read_text())
    assert mem["music"]["kind"] == "film" and abs(mem["music"]["bpm"] - 120) < 2


def test_feedback_and_editor_lessons_change_the_taste(made):
    folder = made["result"]["folder"]
    home = Path(made["root"]) / "home"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CUTLINE_HOME", str(home))
        make.feedback(folder, "teaser", False, "Too slow; Wrong lines")
        t = Taste.load()
        assert t.knob("pace") > KNOBS["pace"][0] and t.lessons >= 1
        fb = json.loads((Path(folder) / "feedback.json").read_text())
        assert fb[-1]["liked"] is False
        # an editor removes the first film piece of the teaser and keeps the rest
        xml = [c for c in made["result"]["cuts"] if c["kind"] == "teaser"][0]["timeline"]
        tl = timeline.read_fcp7_xml(xml)
        first = next(i for i, e in enumerate(tl["video"]) if e["kind"] == "film")
        del tl["video"][first]
        edited = Path(folder) / "edited.xml"
        timeline.write_fcp7_xml(tl, edited)
        sentence = make.learn_from_timeline(folder, str(edited))
        assert "cut 1" in sentence and "kept" in sentence


def test_unclear_line_is_swapped_and_bars_never_go_back(made):
    heard = made["heard"]
    assert heard[0][0] == heard[1][0] == "teaser", heard   # the teaser was listened to twice
    assert heard[0][1] and heard[0][1][0] not in heard[1][1]   # and the misheard line is gone the second time
    last = {}
    for stage, frac, note, _ in made["seen"]:
        assert frac >= last.get(stage, 0.0) - 1e-9, (stage, frac, note)
        last[stage] = frac
    assert any("swapping an unclear line" in note for _, _, note, _ in made["seen"])
    notes = json.loads(Path(made["result"]["report"]).read_text())["notes"]
    assert any("swapped 1 line" in n for n in notes)


def test_remake_redraws_only_what_changed(made):
    work = Path(made["result"]["folder"]) / ".work" / "teaser"
    clips = list(work.glob("*.mp4"))
    listed = [l.split("'")[1] for l in (work / "list.txt").read_text().splitlines()]
    assert set(listed) <= {c.name for c in clips}
    # pieces from the first try that the second try kept were not drawn again
    assert len(clips) < 2 * len(set(listed))


def test_cuts_flow_with_dissolves(made):
    mem = json.loads((Path(made["result"]["folder"]) / make.MEMORY).read_text())
    for kind, cut in mem["cuts"].items():
        ev = cut["plan"]["events"]
        mixes = [e for e in ev if e.get("x_out")]
        assert mixes, kind                                    # shots melt into each other, not hard switches
        for a, b in zip(ev, ev[1:]):
            assert a.get("x_out", 0) == b.get("x_in", 0)
            if not (a["type"] == b["type"] == "black"):        # no hard switch anywhere: a dissolve or a dip
                assert a.get("x_out") or a.get("fade_out") or b.get("fade_in"), (kind, a, b)
            assert a["frames"] - a.get("x_in", 0) - a.get("x_out", 0) >= 2   # every piece is seen on its own
        assert any(it["name"].endswith("Dissolves blend cleanly") and it["ok"] for it in cut["checks"]), kind
        xml = Path(cut["timeline"]).with_name(f"{cut['plan']['label']}.xml")
        assert "<transitionitem>" in xml.read_text(encoding="utf-8")


def test_dissolve_check_catches_a_flash():
    import numpy as np
    plan = {"fps": 24.0, "events": [{"rec": 0, "frames": 20, "x_out": 3}, {"rec": 20, "frames": 20, "x_in": 3}]}
    frames = np.zeros((40, 20, 48), dtype=np.float32)
    frames[20:] = 0.6
    for k in range(17, 23):                                   # a proper dissolve: fine
        frames[k] = 0.6 * (k - 16.5) / 6
    assert checks.dissolve_glitches(plan, frames) == []
    frames[19, :, :24] = 1.0                                  # one frame with half of it blown out
    assert checks.dissolve_glitches(plan, frames) == ["0.79s"]


def test_too_choppy_makes_the_dissolves_longer(made, monkeypatch):
    from toolkit.trailer.taste import Taste
    monkeypatch.setenv("CUTLINE_HOME", str(Path(made["root"]) / "home_choppy"))
    before = Taste.load().knob("flow")
    make.feedback(made["result"]["folder"], "teaser", False, "Too choppy")
    after = Taste.load().knob("flow")
    assert after > before
    a, b = {"type": "film", "role": "big"}, {"type": "film", "role": "big"}
    from toolkit.trailer import brain
    assert brain.dissolve(a, b, 24.0, after) > brain.dissolve(a, b, 24.0, before)
    assert brain.dissolve(a, b, 24.0, 0.0) == 0                 # flow 0: straight cuts



def test_a_film_with_no_talk_still_makes_full_length_cuts(tmp_path):
    # A film told without words (no opening scene, bites, cards or button) is cut from its pictures alone:
    # spare shots fill a middle act so each cut still reaches its proper length.
    import numpy as np
    fps, each, count = 24.0, 72, 200                       # ten minutes of 3-second shots
    rng = np.random.default_rng(7)
    frames = each * count
    shots = [{"index": i, "start": i * each, "end": (i + 1) * each, "seconds": each / fps, "dark": False,
              "bright": 0.4, "sat": 0.3, "motion_mean": float(rng.uniform(0.005, 0.05)),
              "motion_peak": float(rng.uniform(0.02, 0.1)), "speech": 0.0, "credits": False}
             for i in range(count)]
    st = {"fps": fps, "frames": frames, "duration": frames / fps, "shots": shots, "lines": [], "words": [],
          "cuts": [s["start"] for s in shots[1:]], "soft": [],
          "motion": rng.uniform(0.005, 0.03, frames).astype(np.float32)}
    m = music.none(fps)
    taste = Taste(path=tmp_path / "taste.json")
    picks = brain.choose(brain.candidates(st), taste)
    assert not picks["cold"] and not picks["bites"] and not picks["cards"] and picks["button"] is None
    for kind in ("trailer", "teaser", "phone"):
        p = brain.plan(kind, picks, st, m, taste, "The Long Night", "(CC) Somebody" if kind == "trailer" else None)
        lo, hi = checks.LENGTHS[kind]
        assert lo <= p["total"] / p["fps"] <= hi, (kind, p["total"] / p["fps"])
        shown = [e["src"] // each for e in p["events"] if e["type"] == "film"]
        assert len(set(shown)) == len(shown)                              # no shot shown twice


def test_delivery_masters_with_and_without_the_cards(made, tmp_path):
    folder = Path(made["result"]["folder"])
    mem = json.loads((folder / make.MEMORY).read_text(encoding="utf-8"))
    plan = mem["cuts"]["teaser"]["plan"]
    bare = cut.textless(plan)
    assert [e["type"] for e in bare["events"]].count("card") == 0
    assert sum(e["frames"] for e in bare["events"]) == plan["total"]
    assert any(e.get("was_card") for e in bare["events"])
    work = folder / ".work" / "teaser"
    pieces, _ = cut.picture(plan, made["film"], (640, 360), work)
    wav = work / "sound.wav"
    got = make._masters(plan, pieces, wav, made["film"], (640, 360), work, tmp_path, "Film", "Teaser", None,
                        lambda x: None)
    for key in ("master", "textless"):
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,pix_fmt,profile",
                              "-of", "json", got[key]], capture_output=True, text=True)
        streams = json.loads(out.stdout)["streams"]
        assert streams[0]["codec_name"] == "prores" and streams[0]["pix_fmt"] == "yuv422p10le"
        assert "HQ" in streams[0].get("profile", "")
        assert streams[1]["codec_name"] == "pcm_s24le"
    assert "textless" in Path(got["textless"]).name


def test_pictures_alone_gather_pace_in_film_order():
    grid = brain.Grid.__new__(brain.Grid)
    grid.period, grid.fps = 0.5, 24.0                   # 120 beats a minute
    shots = [{"start": float(t), "end": float(t) + 400, "index": i} for i, t in enumerate([90, 10, 50, 30, 70, 20, 60, 40, 80])]
    body = [("big", 4, s) for s in shots[:3]] + [("card", 4, {"start": 0.0})] + [("big", 4, s) for s in shots[3:]] \
        + [("rush", 1, {"start": 5.0})]
    brain._build_up(body, grid)
    bigs = [(b, it["start"]) for k, b, it in body if k == "big"]
    assert [t for _, t in bigs] == sorted(t for _, t in bigs)          # the film's own order
    assert bigs[0][0] > bigs[4][0] > bigs[-1][0]                       # held long, then quicker
    assert body[3][0] == "card" and body[-1][0] == "rush"              # cards and the rush stay where they were


def test_a_line_that_repeats_itself_counts_against_a_bite():
    p = {"text": "Oh, I'm sorry. Sorry.", "start": 10.0, "end": 12.0, "clean_db": 12.0, "prob": 0.9, "level_db": -20.0}
    assert brain.line_feats(p, 600)["echo"] == 1.0
    assert brain.line_feats(dict(p, text="You'll see. You'll see."), 600)["echo"] == 1.0
    assert brain.line_feats(dict(p, text="Remind her what love is."), 600)["echo"] == 0.0
    assert brain.line_feats(dict(p, text="I know you, and you know me."), 600)["echo"] == 0.0   # "you" is a small word
    assert PRIOR["bite"]["echo"] < 0 and PRIOR["button"]["echo"] < 0


def test_a_long_tagline_is_told_across_two_cards_not_cut_short():
    cards = brain.user_cards("In a world where nobody remembers, one girl will not forget")
    assert [c["text"] for c in cards] == ["In a world where nobody remembers", "one girl will not forget"]
    assert not any(c.get("shortened") for c in cards)
    long = brain.user_cards(" ".join(f"w{i}" for i in range(19)))
    assert long and all(len(c["text"].split()) <= brain.CARD_WORDS for c in long) and long[0].get("shortened")


def test_file_names_from_any_title(tmp_path):
    assert make._safe("Mission: Impossible") == "Mission Impossible"
    assert make._safe('AC/DC: "Live"?') == "AC DC Live" and make._safe(" ... ") == "Film"


def test_a_failed_write_leaves_no_part_file(tmp_path):
    out = tmp_path / "Film - Trailer (ProRes 422 HQ).mov"

    def fail(tmp):
        tmp.write_bytes(b"half a master")
        raise RuntimeError("disk full")
    with pytest.raises(RuntimeError):
        cut._finished(out, ".mov", fail)
    assert list(tmp_path.iterdir()) == []
    assert cut._finished(out, ".mov", lambda tmp: tmp.write_bytes(b"whole")) == out and out.read_bytes() == b"whole"


def test_masters_are_skipped_when_the_disk_is_nearly_full(tmp_path, monkeypatch):
    """A ProRes master runs to gigabytes: with too little free space none is started, and the reason is given."""
    plan = {"size": (1920, 1080), "fps": 24.0, "total": 1440, "events": [{"type": "card"}, {"type": "film"}]}
    monkeypatch.setattr(make.shutil, "disk_usage", lambda p: type("U", (), {"free": 2 * 2 ** 30})())
    monkeypatch.setattr(make.cut, "master_mov", lambda *a, **k: pytest.fail("a master was started"))
    with pytest.raises(RuntimeError, match="free disk space"):
        make._masters(plan, [], None, "film.mp4", (1920, 1080), tmp_path, tmp_path, "Film", "Trailer", None,
                      lambda x: None)
    assert list(tmp_path.iterdir()) == []


def test_a_line_heard_a_letter_off_still_counts_but_a_cut_one_does_not():
    ok = lambda want, got: checks._heard_whole(checks._norm(want), checks._norm(got))   # noqa: E731
    assert ok("Pub, Emo! Is that what you want?", "Pulp,  Emo!  Is  that  what  you  want?")   # a made-up name
    assert ok("No! The Colossus of Rhodos!", "No!  The  Colossus  uprode  us!")
    assert ok("This blade has a dark past.", "music This blade has a dark past.")
    assert not ok("This blade has a dark past.", "This blade has")                        # cut short
    assert not ok("You are closer than you know.", "are closer than you know")            # its start lost
    assert not ok("These are Dragonlands, Sintel.", "To be the Dragonlance to my conclusion.")
    assert not ok("I have failed.", "")
