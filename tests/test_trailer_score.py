"""Cutline's own score for a film with no steady music: a trailer pulse written for the cut itself."""
from __future__ import annotations

import json

import numpy as np

from toolkit.trailer import checks, cut, score, sfx

SR = sfx.SR


def _db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)) + 1e-12)


def _plan():
    """A cut with no music in its film: a shot and a card, a line, the fast part on a 120 grid, stop, title."""
    fps, ev, rec = 24.0, [], 0

    def add(e):
        nonlocal rec
        e["rec"] = rec
        ev.append(e)
        rec += e["frames"]
    add({"type": "black", "frames": 12})
    beat = 0
    for role, beats in [("big", 4), ("big", 4), ("card", 4), ("big", 4), ("bite", 6), ("big", 2)] + [("rush", 1)] * 16:
        e = {"type": "card", "kind": "line", "text": "Words"} if role == "card" else {"type": "film", "role": role, "src": 100}
        e.update(frames=12 * beats, beat=beat, beats=beats)
        add(e)
        beat += beats
    add({"type": "black", "frames": 12})
    add({"type": "card", "kind": "title", "text": "Title", "frames": 96})
    add({"type": "black", "frames": 8})
    return {"kind": "trailer", "fps": fps, "events": ev, "total": rec, "size": [1920, 1080], "music": [], "body_beats": beat,
            "bpm": 120.0, "music_kind": "none"}


def test_the_score_fills_the_body_stops_dead_and_returns_under_the_title():
    plan = _plan()
    total = int(round(plan["total"] / plan["fps"] * SR))
    x = score.render(plan, total)
    assert x.shape == (total, 2) and x.dtype == np.float32 and np.isfinite(x).all()
    assert np.abs(x).max() <= 1.0
    t0 = 12 / 24
    stop = t0 + plan["body_beats"] * 0.5
    title = next(e for e in plan["events"] if e.get("kind") == "title")["rec"] / 24
    assert np.abs(x[: int((t0 - 0.1) * SR)]).max() < 1e-6                    # nothing until the first attacks land
    assert np.abs(x[int(stop * SR) + 10:int(title * SR) - 10]).max() < 1e-6    # dead silence at the stop
    assert _db(x[int(title * SR):int((title + 1) * SR)]) > -30                 # the orchestra under the title
    first = x[int(t0 * SR):int((t0 + 3) * SR)]
    last = x[int((stop - 3) * SR):int(stop * SR)]
    assert _db(last) > _db(first) + 8                                          # it builds, a lot


def test_the_drums_land_on_the_grid_in_the_fast_part():
    plan = _plan()
    total = int(round(plan["total"] / plan["fps"] * SR))
    x = score.render(plan, total).mean(axis=1)
    fast = next(e for e in plan["events"] if e.get("role") == "rush")["rec"] / 24
    hop = SR // 100
    env = np.array([np.sqrt(np.mean(x[i:i + hop] ** 2)) for i in range(0, len(x) - hop, hop)])
    rise = np.diff(env, prepend=env[0])
    nears, offs = [], []
    for k in range(8):
        beat = fast + k * 0.5
        nears.append(rise[int(beat * 100) - 2:int(beat * 100) + 4].max())
        offs.append(rise[int((beat + 0.0625) * 100) - 1:int((beat + 0.0625) * 100) + 3].max())
    assert np.mean(nears) > 1.8 * np.mean(offs)                               # the hits come on the beat, not between


def test_each_drum_and_short_note_is_heard_exactly_where_it_is_placed():
    for inst, key, vel in (("taiko", 52, 127), ("taiko", 60, 96), ("timpani", 38, 124), ("bassdrum", 35, 127),
                           ("spiccato", 38, 72), ("spiccato", 50, 116), ("piano", 74, 56), ("trombones", 50, 124)):
        note = [{"inst": inst, "key": key, "vel": vel, "at": 1.0, "dur": 0.3 if inst == "trombones" else None,
                 "gain": 1.0, "swell": None}]
        dry = np.zeros((2 * SR, 2), np.float32)
        send = np.zeros_like(dry)
        score._play(note, score._bank(note), dry, send)
        m = np.abs(dry).max(axis=1)
        heard = np.argmax(m >= 0.1 * m.max()) / SR
        assert abs(heard - 1.0) < 0.006, (inst, key, heard)


def test_the_score_is_written_in_acts_and_climbs_to_the_dominant():
    plan = _plan()
    tm = score._times(plan)
    body, title = score.compose(tm, plan["body_beats"], 0)
    mid, fast = score._sections(tm, plan["body_beats"])
    t_mid, t_fast = tm["t0"] + mid * 0.5, tm["t0"] + fast * 0.5

    def who(a, b):
        return {n["inst"] for n in body if a - 0.2 <= n["at"] < b - 0.2}
    assert {"piano", "strings"} <= who(tm["t0"], t_mid) and not who(tm["t0"], t_mid) & {"brass", "choir", "taiko"}
    assert {"spiccato", "tremolo", "horns", "timpani"} <= who(t_mid, t_fast)
    assert {"brass", "choir", "taiko", "trombones", "spiccato"} <= who(t_fast, tm["stop"])
    last_bar = [n for n in body if n["inst"] == "choir" and n["at"] >= tm["stop"] - 2.0 - 0.1]
    assert {n["key"] % 12 for n in last_bar} == {9, 1, 4}                     # A major (A, C sharp, E) before the black
    assert all(n["at"] < tm["stop"] for n in body)
    assert {n["key"] % 12 for n in title if n["inst"] == "choir"} == {2, 5, 9}  # D minor under the title
    assert all(abs(n["at"] - tm["title"]) < 1e-6 for n in title)


def test_every_note_is_one_the_orchestra_recorded():
    index = json.loads((score.ORCHESTRA / "orchestra.json").read_text())
    assert set(score.VOICES) == set(index["instruments"])
    assert (score.ORCHESTRA / "LICENSE.txt").is_file()
    for name, info in index["instruments"].items():
        assert (score.ORCHESTRA / info["file"]).is_file()
    have = {(name, k, v) for name, info in index["instruments"].items() for k, v in info["notes"]}
    for seed in range(len(score.PROGRESSIONS)):
        plan = _plan()
        body, title = score.compose(score._times(plan), plan["body_beats"], seed)
        missing = {(n["inst"], n["key"], n["vel"]) for n in body + title} - have
        assert not missing                                                    # nothing played out of tune by shifting


def test_each_film_gets_its_own_progression_and_keeps_it():
    def plan_for(title):
        p = _plan()
        next(e for e in p["events"] if e.get("kind") == "title")["text"] = title
        return p
    seeds = {score.seed_for(plan_for(t)) % len(score.PROGRESSIONS) for t in ("Caminandes", "Sintel", "Tears of Steel",
                                                                               "Big Buck Bunny", "Elephants Dream")}
    assert len(seeds) >= 2
    assert score.seed_for(plan_for("Sintel")) == score.seed_for(plan_for("  sintel "))


def test_notes_read_on_their_own_match_the_whole_file_and_long_notes_hold_without_clicks():
    index = json.loads((score.ORCHESTRA / "orchestra.json").read_text())
    info = index["instruments"]["strings"]
    slot = int(round(info["slot"] * SR))
    whole = score._decode(score.ORCHESTRA / info["file"])
    got = score._slots(score.ORCHESTRA / info["file"], [0, 5, len(info["notes"]) - 1], slot)
    for s, x in got.items():
        assert np.abs(x - whole[s * slot:(s + 1) * slot]).max() < 1e-3
    note = got[5][: int(5 * SR)]
    long = score._held(note, 14.0, 0.45)
    assert len(long) == int(14.0 * SR) + int(0.45 * SR)
    steady = long[int(1 * SR):int(13.5 * SR)]
    w = SR // 20
    rms = np.sqrt(np.mean(steady[: len(steady) // w * w].reshape(-1, w, 2) ** 2, axis=(1, 2)))
    assert rms.min() > 0.25 * np.median(rms)                                  # no hole where the loop joins
    assert np.abs(np.diff(long, axis=0)).max() < 0.2                          # and no click
    assert np.abs(long[-50:]).max() < 1e-3                                    # let go to silence


def test_a_film_with_no_music_gets_the_score_in_the_mix_and_on_the_timeline():
    plan = _plan()
    stems = {}
    out, _ = cut.mix(plan, "", {"kind": "none"}, stems=stems)
    assert "score" in stems and stems["score"].shape == out.shape
    assert plan["score"].startswith("Cutline orchestra")
    music = [it for it in checks.plan_checks(plan, {"cuts": [], "words": []}) if it["name"] == "Music"]
    assert music and music[0]["ok"]
    plain = _plan()
    cut.mix(plain, "", {"kind": "none"}, design=False)
    assert "score" not in plain                                               # only with the trailer sound
