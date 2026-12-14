"""Cutline's engine: one call turns a finished film into a teaser, a trailer and a tall phone cut.

    result = make.run("Film.mov", "Videos/Cutline", title="My Film")

Steps (each reported through `progress(stage, fraction, note, image)`):
  listen / watch   the film study (study.py), cached so a second run of the same film starts at once
  music            the user's track, or the film's own score found by ear (music.py)
  choose           the editor's brain (brain.py) picks lines, shots and card words; Claude helps when connected
  cut              each cut is made: picture, sound mix, poster frame, editor's timeline (cut.py)
  check            every cut is checked by machine (checks.py)

The app learns: `feedback()` takes the user's Good / Not quite, `learn_from_timeline()` an editor's polished
timeline; both change the taste (taste.py) used for the next film.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import brain, captions, checks, cut, music as _music, study
from . import timeline as _tl
from .taste import KNOBS, Taste, home

STAGES = [("listen", "Listening to the film"), ("watch", "Watching every shot"), ("music", "Finding the music"),
          ("choose", "Choosing the moments"), ("cut", "Cutting the trailers"), ("check", "Checking every cut")]
ORDER = ("teaser", "trailer", "phone")
MEMORY = "cutline.json"


class Stopped(RuntimeError):
    pass


def engine_name() -> str:
    from .. import claude_api
    return "Claude" if claude_api.engine() == "claude" else "on its own"


_JUNK = re.compile(r"^(?:\d{3,4}p|4k|uhd|hd|x26[45]|h26[45]|hevc|avc|bluray|blu|ray|web|webrip|web-dl|dl|hdr|"
                   r"final|master|export|prores|dnxhd|v\d+|copy|draft|mix|stereo|5\.1|aac|mov|mp4)$", re.I)
_SMALL = {"a", "an", "the", "of", "and", "or", "in", "on", "at", "to", "for", "by", "with", "from"}


def guess_title(film: str) -> str:
    """A tidy title from the file name: 'tears_of_steel_1080p.mov' becomes 'Tears of Steel'."""
    stem = Path(film).stem
    words = [w for w in re.split(r"[\s._\-]+", stem) if w]
    keep = []
    for w in words:
        if _JUNK.match(w) or re.fullmatch(r"[\[(]?(19|20)\d\d[\])]?", w):
            if keep:
                break
            continue
        keep.append(w)
    if not keep:
        return stem
    if all(w.islower() or w.isupper() for w in keep):
        keep = [w.lower() if i and w.lower() in _SMALL else w[:1].upper() + w[1:].lower() for i, w in enumerate(keep)]
    return " ".join(keep)


def _key(film: str) -> str:
    p = Path(film)
    st = p.stat()
    return hashlib.sha1(f"{p.resolve()}|{st.st_size}|{int(st.st_mtime)}".encode("utf-8", "replace")).hexdigest()[:16]


def _safe(title: str) -> str:
    """The title as Windows (and every other system) allows it in a file or folder name."""
    return re.sub(r"\s+", " ", re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title)).strip(" .") or "Film"


def _new_folder(out_dir: Path, title: str) -> Path:
    safe = _safe(title)
    out_dir.mkdir(parents=True, exist_ok=True)
    folder = out_dir / safe
    n = 2
    while folder.exists():
        folder = out_dir / f"{safe} ({n})"
        n += 1
    folder.mkdir(parents=True)
    return folder


def _check_stop(stop) -> None:
    if stop is not None and stop.is_set():
        raise Stopped()


def _ai_picks(cands: dict, title: str, picks: dict, taste: Taste, log: list) -> dict:
    """Claude's picks when a key is connected (the rules learn from them); otherwise the rules' own."""
    from .. import claude_api
    if claude_api.engine() != "claude":
        return picks
    try:
        ai = brain.ask_ai(cands, title, lambda prompt: claude_api.ask(prompt, max_tokens=4000, effort="medium"))
    except Exception as e:  # no network, a bad key...: the rules carry on alone
        log.append(f"Claude could not help this time ({type(e).__name__}); the rules chose on their own.")
        return picks
    if not ai:
        log.append("Claude's answer was not usable; the rules chose on their own.")
        return picks
    merged = brain.merge_ai(picks, ai, taste, cands)
    try:
        taste.save()
    except OSError:
        pass
    log.append("Claude chose the lines and wrote the title cards; the rules learned from its picks.")
    return merged


def _credits_start(looked: list[tuple[float, bool]], dur: float) -> float | None:
    """When credits over the picture begin, from the moments looked at: the first lettering after 60% of the
    film that every later look finds too (at least two looks), or a single find in the last tenth."""
    late = sorted(x for x in looked if x[0] >= 0.6 * dur)
    for k, (t, hit) in enumerate(late):
        if hit and all(h for _, h in late[k:]) and (len(late) - k >= 2 or t >= 0.9 * dur):
            return t
    return None


def _no_lettering(film: str, cands: dict, taste: Taste, picks: dict, say=None, rounds: int = 3) -> dict:
    """Shots with words on the picture (credits laid over the film, its own title) are swapped for others:
    the trailer puts its own words on its own cards. Each chosen shot is looked at a third and two thirds in.
    Lettering late in the film that goes on to the end (every later look finds it too, or it is in the
    last tenth) is taken as credits over the picture: from a few seconds before it (credits fade in) to the
    end, no shot is used. A one-off (a burned-in subtitle in the third act) only rules out its own shot."""
    from concurrent.futures import ThreadPoolExecutor
    dur = float(cands["duration"])
    seen: dict[int, list[float]] = {}           # shot -> the times lettering was found in it
    looked: list[tuple[float, bool]] = []       # every moment looked at, and whether it had lettering
    avoid: set[int] = set()
    for _ in range(rounds):
        shots = [s for k in ("big", "rush", "spare_big", "spare_rush") for s in picks.get(k, [])]
        fresh = list({s["index"]: s for s in shots if s["index"] not in seen}.values())
        if say and fresh:
            say("choose", 0.3, "Looking for words on the picture")
        looks = [(s, s["start_s"] + f * s["seconds"]) for s in fresh for f in (0.33, 0.67)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            found = list(pool.map(lambda x: study.has_text(film, x[1]), looks))
        for s in fresh:
            seen[s["index"]] = []
        for (s, t), hit in zip(looks, found):
            looked.append((t, bool(hit)))
            if hit:
                seen[s["index"]].append(t)
        new = {i for i, ts in seen.items() if ts}
        start = _credits_start(looked, dur)
        if start is not None:
            new |= {s["index"] for s in cands["shots"] if s["end_s"] > start - 3.0}
        new -= avoid
        if not new:
            break
        avoid |= new
        picks = brain.choose(cands, taste, avoid_shots=avoid)
    picks["lettered"] = sorted(avoid)
    return picks


def _runner_ups(cands: dict, picks: dict, taste: Taste) -> dict:
    """For learning later: what was used for each job, and the best of what was passed over."""
    used = {p["id"] for k in ("cold", "bites", "shouts") for p in picks[k]}
    if picks.get("button"):
        used.add(picks["button"]["id"])
    used_shots = {s["index"] for k in ("big", "rush") for s in picks[k]}
    mem = {}
    for key, role in (("cold", "cold"), ("bites", "bite"), ("shouts", "shout")):
        rest = sorted((p for p in cands["pieces"] if p["id"] not in used),
                      key=lambda p: taste.score(role, p["feats"]), reverse=True)[:8]
        mem[role] = {"used": [p["feats"] for p in picks[key]], "rest": [p["feats"] for p in rest]}
    if picks.get("button"):
        rest = sorted((p for p in cands["pieces"] if p["id"] not in used),
                      key=lambda p: taste.score("button", p["feats"]), reverse=True)[:8]
        mem["button"] = {"used": [picks["button"]["feats"]], "rest": [p["feats"] for p in rest]}
    for key in ("big", "rush"):
        rest = sorted((s for s in cands["shots"] if s["index"] not in used_shots),
                      key=lambda s: taste.score(key, s["feats"]), reverse=True)[:10]
        mem[key] = {"used": [s["feats"] for s in picks[key]], "rest": [s["feats"] for s in rest]}
    return mem


def _readme(folder: Path, title: str, results: list, items: list) -> Path:
    """'READ ME.txt': what each file in the folder is for, in plain words."""
    rows = []
    for r in results:
        label = r["label"]
        size = f"{r['width']} x {r['height']}"
        noun = {"phone": "phone cut"}.get(r["kind"], label.lower())
        if rows:
            rows.append(("", ""))
        rows.append((Path(r["video"]).name, f"the {noun}, {r['seconds']:.1f} s, {size}, ready to post"))
        if r.get("captioned"):
            rows.append((Path(r["captioned"]).name, "the same with its lines on the picture, for people watching "
                                                    "with the sound off"))
        if r.get("feed"):
            rows.append((Path(r["feed"]).name, "the same as a 4:5 post (1080 x 1350) for Instagram and Facebook "
                                               "feeds"))
        if r.get("subtitles"):
            rows.append((Path(r["subtitles"]).name, "its lines as a subtitle file (SRT) for YouTube and the "
                                                    "platforms"))
        if r.get("master"):
            rows.append((Path(r["master"]).name, "delivery master: Apple ProRes 422 HQ, 24-bit stereo sound"))
        if r.get("textless"):
            rows.append((Path(r["textless"]).name, "the master with the title cards left out (textless), so the "
                                                   "cards can be set in another language"))
        rows.append((Path(r["poster"]).name, "a poster frame"))
        rows.append((Path(r["timeline"]).parent.name + "/", "the cut for Premiere Pro or DaVinci Resolve (its own "
                                                            "READ ME says how)"))
    bad = [i for i in items if not i.get("ok")]
    checked = (f"Cutline checked the cuts {len(items)} ways before you saw them, and every check passed."
               if not bad else f"Cutline checked the cuts {len(items)} ways; {len(bad)} need a look (see report.json "
               "or the checks in the app).")
    width = max(len(a) for a, _ in rows) + 3
    text = (f"{title}: trailers made by Cutline on {time.strftime('%Y-%m-%d at %H:%M')}\n\n"
            + "\n".join(f"{a.ljust(width)}{b}".rstrip() for a, b in rows)
            + f"\n\n{'report.json'.ljust(width)}what was checked and what Cutline chose"
            + f"\n{MEMORY.ljust(width)}what Cutline remembers about this run (it reads it when you teach it)\n\n"
            + checked + "\nThe sound is mixed to -15 LUFS with peaks under -1 dB, the level streaming sites play at.\n")
    out = folder / "READ ME.txt"
    out.write_text(text, encoding="utf-8")
    return out


MASTERED = ("trailer", "teaser")
MASTER_BYTES_PER_SECOND = 20e6    # ProRes 422 HQ at 1080p24 with 24-bit sound measured about 17.5 MB a second     # the cuts distributors take as files; the phone cut goes straight online


def _masters(plan: dict, pieces: list, wav, film: str, src_size, work: Path, folder: Path, title: str, label: str,
             stop, part) -> dict:
    """The cut as a ProRes 422 HQ master, and its textless version (cards left out) as a master too, each
    checked to be the cut's exact length in frames."""
    out = {}
    made: list[Path] = []
    W, H = plan["size"]
    count = 2 if any(e.get("type") == "card" for e in plan["events"]) else 1
    need = count * plan["total"] / plan["fps"] * MASTER_BYTES_PER_SECOND * (W * H) / (1920 * 1080) + 2 ** 30
    free = shutil.disk_usage(folder).free
    if free < need:                       # never fill the disk: say so, and the cut stands without them
        raise RuntimeError(f"they need about {need / 2 ** 30:.1f} GB of free disk space and "
                           f"{free / 2 ** 30:.1f} GB is free")
    part(0.0)
    try:
        mov = cut.master_mov(pieces, wav, folder / f"{title} - {label} (ProRes 422 HQ).mov", plan["fps"], stop)
        made.append(mov)
        part(0.4)
        bare = cut.textless(plan)
        if any(e.get("was_card") for e in bare["events"]):
            clean, _ = cut.picture(bare, film, src_size, work, stop=stop)
            part(0.7)
            clean_mov = cut.master_mov(clean, wav, folder / f"{title} - {label} textless (ProRes 422 HQ).mov",
                                       plan["fps"], stop)
            made.append(clean_mov)
            out["textless"] = str(clean_mov)
        for f in made:
            got = cut.count_frames(f)
            if got != plan["total"]:
                raise RuntimeError(f"{f.name} came out {got} frames long instead of {plan['total']}")
    except BaseException:
        for g in made:                    # half a pair, or a master of the wrong length, is not left behind
            try:
                g.unlink()
            except OSError:
                pass
        raise
    out["master"] = str(mov)
    part(1.0)
    return out


def run(film: str, out_dir: str, *, title: str | None = None, music: str | None = None,
        cuts: tuple = ORDER, progress=None, stop=None, credit: str | None = None, language: str | None = None,
        keep_work: bool = False, cards: str | None = None, masters: bool = False) -> dict:
    """Make the cuts; returns {"folder", "title", "cuts": [...], "checks": {...}, "report"}."""
    t_start = time.time()
    film = str(Path(film).resolve())
    if not Path(film).is_file():
        raise FileNotFoundError(f"cannot find {film}")
    cuts = tuple(k for k in ORDER if k in set(cuts)) or ORDER
    title = (title or "").strip() or guess_title(film)
    folder = _new_folder(Path(out_dir), title)
    name = _safe(title)                           # the title as it can stand in a file name
    cache = home() / "films" / _key(film)
    work = folder / ".work"
    log: list[str] = []

    high: dict = {}   # a step's bar never moves backwards, even when a cut is made again

    def say(stage: str, frac: float, note: str = "", image: str | None = None) -> None:
        if progress:
            frac = max(high.get(stage, 0.0), max(0.0, min(1.0, float(frac))))
            high[stage] = frac
            try:
                progress(stage, frac, note, image)
            except Exception:
                pass

    # ---- the film study (listening and watching run side by side)
    def study_progress(stage, frac, note=""):
        say(stage if stage in ("listen", "watch") else "watch", frac, note)
    try:
        st = study.study(film, cache, progress=study_progress, stop=stop, language=language)
    except study.Stopped as e:
        raise Stopped() from e
    _check_stop(stop)
    say("listen", 1.0, f"Heard {len(st['lines'])} lines")
    say("watch", 1.0, f"Found {len(st['shots'])} shots")
    if not st["lines"]:
        log.append("No speech was heard: the cut is made from pictures and music only.")

    # ---- the music
    say("music", 0.05, "Listening for the score" if not music else "Reading your track")
    prefs_path = cache / "prefs.json"
    prefs = json.loads(prefs_path.read_text(encoding="utf-8")) if prefs_path.is_file() else {}
    m = None
    try:
        m = _music.from_track(music) if music else _music.from_film(film, st, skip=int(prefs.get("music_skip", 0)))
    except Exception as e:
        log.append(f"The music could not be read ({e}).")
    if not m:
        m = _music.none(st["fps"])
        log.append("No steady music was found in the film, so Cutline wrote an orchestral score for each cut "
                   "(you can add your own track instead).")
        say("music", 1.0, "No steady music in the film; Cutline will write the score")
    else:
        where = "your track" if music else f"the film's own score at {int(m['start'] // 60)}:{int(m['start'] % 60):02d}"
        say("music", 1.0, f"Music from {where}, {m['bpm']:.0f} beats a minute")
    _check_stop(stop)

    # ---- choosing
    taste = Taste.load()
    say("choose", 0.1, "Weighing every line and shot")
    cands = brain.candidates(st)
    picks = brain.choose(cands, taste)
    picks = _no_lettering(film, cands, taste, picks, say)
    say("choose", 0.4, f"Weighed {len(cands['pieces'])} lines and {len(cands['shots'])} shots")
    picks = _ai_picks(cands, title, picks, taste, log)
    if cards and brain.user_cards(cards):          # the user's own words for the cards come first
        picks["cards"] = brain.user_cards(cards)
        if any(c.get("shortened") for c in picks["cards"]):
            log.append("Your title card words were too long for two cards (7 words each); the cards keep the "
                       "first 7 words of each half.")
        log.append("The title cards use your own words.")
    thumbs = cache / "moments"
    thumbs.mkdir(parents=True, exist_ok=True)
    moments = [("cold", p["start"]) for p in picks["cold"]] + [("big", s["start_s"] + s["seconds"] / 2) for s in picks["big"]]
    moments += [("bite", p["start"]) for p in picks["bites"]] + [("rush", s["start_s"] + s["seconds"] / 2) for s in picks["rush"][:6]]
    for i, (role, t) in enumerate(moments):
        _check_stop(stop)
        jpg = thumbs / f"m{i:02d}_{int(t * 100)}.jpg"
        try:
            if not jpg.is_file():
                jpg.write_bytes(study.frame_at(film, int(t * st["fps"]), st["fps"], size=(320, 180)))
            say("choose", 0.4 + 0.5 * (i + 1) / len(moments), {"cold": "Opening line", "big": "Big shot",
                                                               "bite": "Line under the music",
                                                               "rush": "Fast cut"}[role], str(jpg))
        except Exception:
            pass
    plans = {k: brain.plan(k, picks, st, m, taste, title, credit if k == "trailer" else None) for k in cuts}
    say("choose", 1.0, "Every moment chosen")

    # ---- cutting (each cut is listened to once it is made; a line that doesn't come through whole is
    # swapped for the next best and that cut is made again)
    results, all_items = [], []
    memory = {"version": 1, "film": film, "title": title, "made": time.strftime("%Y-%m-%d %H:%M"),
              "music": {k: v for k, v in m.items() if k not in ("beats", "downbeats")},
              "learn": _runner_ups(cands, picks, taste), "cuts": {}, "log": log}
    src_size = (int(st["width"]), int(st["height"]))
    avoid: set = set()
    listened: dict = {}
    posters: set = set()      # film frames the cuts' posters show, so each cut gets its own
    for n, kind in enumerate(cuts):
        label = brain.FORMATS[kind]["label"]
        base = n / len(cuts)
        for attempt in range(3):
            plan = plans[kind]

            doing = "cutting the picture" if attempt == 0 else "swapping an unclear line and cutting again"

            def part(x, label=label, base=base, doing=doing):
                say("cut", base + x / len(cuts), f"{label}: {doing}")
            pieces, clips = cut.picture(plan, film, src_size, work / kind, progress=lambda x: part(0.55 * x),
                                        stop=stop)
            say("cut", base + 0.6 / len(cuts), f"{label}: mixing the sound")
            stems: dict = {}
            raw, sound_report = cut.mix(plan, film, m, bed_db=taste.knob("bed_db"), stop=stop, stems=stems)
            wav = cut.master(raw, work / kind, stop=stop)
            say("cut", base + 0.7 / len(cuts), f"{label}: putting it together")
            video = cut.join(pieces, wav, folder / f"{name} - {label}.mp4", plan["fps"], stop=stop)
            _check_stop(stop)
            say("cut", base + 0.8 / len(cuts), f"{label}: listening to every line")
            items, failed = checks.listen_checks(plan, video, language=st.get("language"))
            failed.discard(None)
            if not failed or attempt == 2:
                break
            avoid |= failed
            log.append(f"{label}: swapped {len(failed)} line(s) that did not come through whole when listened to.")
            lettered, mine = picks.get("lettered", []), picks["cards"]
            picks = brain.choose(cands, taste, avoid=avoid, avoid_shots=set(lettered))
            picks["lettered"] = lettered
            if cards and brain.user_cards(cards):      # the user's words stay on the cards
                picks["cards"] = mine
            plans = {k: (brain.plan(k, picks, st, m, taste, title, credit if k == "trailer" else None)
                         if k not in listened else plans[k]) for k in cuts}
        listened[kind] = items
        poster = cut.poster(video, plan, folder / f"{name} - {label}.jpg", posters)
        xml = cut.editor_timeline(plan, film, st, m, clips, folder / f"{label} timeline", design=stems.get("design"),
                                  score=stems.get("score"))
        try:
            srt = captions.write_srt(plan, st, folder / f"{name} - {label}.srt")
        except Exception as e:          # the cut stands without it
            srt = None
            log.append(f"The subtitle file for the {label.lower()} could not be written ({e}).")
        captioned = post = None
        if kind == "phone":          # phone video is mostly watched muted: a copy with the lines on the picture
            try:
                captioned = captions.burn(video, plan, st, folder / f"{name} - {label} (captions).mp4", stop=stop)
            except cut.Stopped:
                raise
            except Exception as e:      # the clean cut stands without it
                log.append(f"The captioned phone cut could not be made ({e}).")
            try:                        # and a 4:5 post for the feeds, captioned where there are lines
                post = cut.feed(Path(captioned or video), folder / f"{name} - {label} 4x5 feed.mp4", plan["fps"],
                                stop)
            except cut.Stopped:
                raise
            except Exception as e:
                post = None
                log.append(f"The 4:5 feed copy could not be made ({e}).")
        delivery = {}
        if masters and kind in MASTERED:     # files for distributors: ProRes masters, with and without the cards
            try:
                delivery = _masters(plan, pieces, wav, film, src_size, work / kind, folder, name, label, stop,
                                    lambda x: say("cut", base + (0.9 + 0.1 * x) / len(cuts),
                                                  f"{label}: delivery masters"))
            except cut.Stopped:
                raise
            except Exception as e:      # the cut stands without them
                log.append(f"The {label.lower()}'s delivery masters could not be made ({e}).")
        say("cut", base + 1.0 / len(cuts), f"{label} made", str(poster))
        results.append({"kind": kind, "label": label, "video": str(video), "poster": str(poster),
                        "seconds": round(plan["total"] / plan["fps"], 2), "width": plan["size"][0],
                        "height": plan["size"][1], "timeline": str(xml),
                        **({"captioned": str(captioned)} if captioned else {}),
                        **({"subtitles": str(srt)} if srt else {}), **({"feed": str(post)} if post else {}),
                        **delivery})
        memory["cuts"][kind] = {"plan": plan, "sound": sound_report, "timeline": str(xml.parent / "timeline.json")}

    # ---- checking
    for n, kind in enumerate(cuts):
        _check_stop(stop)
        plan = plans[kind]
        say("check", n / len(cuts), f"Checking the {plan['label'].lower()} frame by frame")
        items = (checks.plan_checks(plan, st) + checks.video_checks(plan, st, Path(results[n]["video"]), film)
                 + listened.get(kind, []))
        for it in items:
            it["name"] = f"{plan['label']}: {it['name']}"
        all_items += items
        memory["cuts"][kind]["checks"] = items
    say("check", 1.0, "All checks done")
    passed = all(i["ok"] for i in all_items)
    report = {"title": title, "film": film, "seconds_taken": round(time.time() - t_start, 1),
              "engine": engine_name(), "music": memory["music"], "notes": log,
              "cuts": [{**r, "events": brain.summary(plans[r["kind"]])} for r in results],
              "checks": all_items, "passed": passed}
    report_path = folder / "report.json"
    report_path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    try:
        _readme(folder, title, results, all_items)
    except OSError:
        pass
    (folder / MEMORY).write_text(json.dumps(memory, indent=1, default=float), encoding="utf-8")
    if not keep_work:
        shutil.rmtree(work, ignore_errors=True)
    return {"folder": str(folder), "title": title, "cuts": results,
            "checks": {"passed": passed, "items": all_items}, "report": str(report_path)}


# ------------------------------------------------------------------ learning
def _load_memory(folder: str) -> dict:
    p = Path(folder) / MEMORY
    return json.loads(p.read_text(encoding="utf-8"))


def feedback(folder: str, kind: str, liked: bool, note: str | None = None) -> None:
    """The user's Good / Not quite on one cut, with the reasons they ticked."""
    mem = _load_memory(folder)
    taste = Taste.load()
    learn = mem.get("learn", {})
    reasons = (note or "").lower()
    src = f"feedback:{kind}"
    if liked:
        for role, d in learn.items():
            taste.learn(role, d.get("used", []), d.get("rest", [])[:4], source=src, strength=0.4)
    else:
        if "too slow" in reasons:
            taste.nudge("pace", 0.1, src)
            taste.nudge("rush", 0.1, src)
        if "too fast" in reasons:
            taste.nudge("pace", -0.1, src)
            taste.nudge("rush", -0.1, src)
        if "wrong lines" in reasons:
            for role in ("cold", "bite", "shout", "button"):
                d = learn.get(role, {})
                taste.learn(role, d.get("rest", [])[:3], d.get("used", []), source=src, strength=0.6)
        if "wrong moments" in reasons or "too dark" in reasons:
            for role in ("big", "rush"):
                d = learn.get(role, {})
                rest = d.get("rest", [])
                if "too dark" in reasons:
                    rest = sorted(rest, key=lambda f: f.get("lit", 0), reverse=True)
                taste.learn(role, rest[:3], d.get("used", []), source=src, strength=0.6)
        if "too choppy" in reasons:
            taste.nudge("flow", 0.3, src)
        if "too fast" in reasons and "too choppy" not in reasons:
            taste.nudge("flow", 0.1, src)
        if "too slow" in reasons:
            taste.nudge("flow", -0.1, src)
        if "gives too much away" in reasons:
            taste.nudge("latest", -0.05, src)
        if "music" in reasons:
            film = mem.get("film")
            if film and Path(film).is_file():
                prefs_path = home() / "films" / _key(film) / "prefs.json"
                prefs = json.loads(prefs_path.read_text(encoding="utf-8")) if prefs_path.is_file() else {}
                prefs["music_skip"] = int(prefs.get("music_skip", 0)) + 1
                prefs_path.parent.mkdir(parents=True, exist_ok=True)
                prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
    taste.save()
    fb = Path(folder) / "feedback.json"
    got = json.loads(fb.read_text(encoding="utf-8")) if fb.is_file() else []
    got.append({"t": time.strftime("%Y-%m-%d %H:%M"), "cut": kind, "liked": bool(liked), "note": note})
    fb.write_text(json.dumps(got, indent=1), encoding="utf-8")


def learn_from_timeline(folder: str, edited_timeline_path: str) -> str:
    """An editor's polished timeline (Final Cut XML from Premiere/Resolve, or an EDL): learn what they kept,
    cut, moved and added. Returns one plain sentence for the window."""
    mem = _load_memory(folder)
    path = Path(edited_timeline_path)
    edited = _tl.read_edl(path) if path.suffix.lower() == ".edl" else _tl.read_fcp7_xml(path)
    best = None
    for kind, c in mem.get("cuts", {}).items():
        try:
            orig = json.loads(Path(c["timeline"]).read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError):
            continue
        changes = _tl.compare(orig, edited)
        kept = sum(1 for x in changes if x.get("change") in ("kept", "trimmed", "moved"))
        if best is None or kept > best[0]:
            best = (kept, kind, orig, changes)
    if best is None or best[0] == 0:
        return "That timeline doesn't match any of this film's cuts, so nothing was learned from it."
    _, kind, orig, changes = best
    plan = mem["cuts"][kind]["plan"]
    film_events = [e for e in plan["events"] if e["type"] in ("film", "card")]
    taste = Taste.load()
    study_cache = home() / "films" / _key(mem["film"]) if Path(mem["film"]).is_file() else None
    st = study.study(mem["film"], study_cache) if study_cache else None
    cands = brain.candidates(st) if st else None
    feats_of = {}
    if cands:
        feats_of.update({p["id"]: (p["feats"], r) for p in cands["pieces"] for r in ("x",)})
        feats_of.update({f"s{s['index']}": (s["feats"], "shot") for s in cands["shots"]})
    role_of = {"cold": "cold", "bite": "bite", "shout": "shout", "button": "button", "big": "big", "rush": "rush"}
    good: dict[str, list] = {}
    bad: dict[str, list] = {}
    kept = cutn = added = 0
    pre_shift = []
    for ch in changes:
        if ch.get("change") == "added":
            added += 1
            continue
        i = ch.get("event")
        if i is None or i >= len(film_events):
            continue
        e = film_events[i]
        if e["type"] != "film":
            continue
        role = role_of.get(e.get("role"))
        f = feats_of.get(e.get("pick"), (None,))[0]
        if not role or f is None:
            continue
        if ch["change"] == "removed":
            bad.setdefault(role, []).append(f)
            cutn += 1
        else:
            good.setdefault(role, []).append(f)
            kept += 1
            if e.get("sound") and ch.get("src_shift"):
                pre_shift.append(-ch["src_shift"] / plan["fps"])
    for role in set(good) | set(bad):
        rest = mem.get("learn", {}).get(role, {}).get("rest", [])[:3]
        taste.learn(role, good.get(role, []) or rest, bad.get(role, []) or rest, source="editor", strength=1.0)
    if pre_shift:
        taste.nudge("pre", max(-0.2, min(0.2, sum(pre_shift) / len(pre_shift))), "editor")
    taste.save()
    parts = [f"kept {kept}", f"cut {cutn}"] + ([f"added {added}"] if added else [])
    return (f"Learned from the editor's {plan['label'].lower()}: {', '.join(parts)} of its pieces. "
            "The next film will lean towards what they kept.")
