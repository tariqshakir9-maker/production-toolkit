"""Cutline's engine: the editor's brain, its learning taste, the music finder, the cutter and make.run.

The end-to-end test makes a short film on the spot (drawn stills with hard cuts and a steady beat) and
replaces Whisper with fixed words, so it runs anywhere ffmpeg is installed.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from toolkit import media
from toolkit.trailer import brain, checks, make, music, study, timeline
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
