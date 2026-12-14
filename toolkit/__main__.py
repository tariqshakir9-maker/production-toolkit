"""Command line: python -m toolkit <command> ...   (run with --help for details)"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except BrokenPipeError:
        return 0
    except (RuntimeError, ValueError, FileNotFoundError, KeyError) as e:
        # Plain message instead of a Python traceback.
        print(f"Error: {e}", file=sys.stderr)
        return 1


def _main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m toolkit", description="Subtitle toolkit (plus older script tools)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("breakdown", help="Script -> breakdown sheets, stripboard, draft schedule")
    p.add_argument("script")
    p.add_argument("-o", "--out", default="output/breakdown")
    p.add_argument("--pages-per-day", type=float, default=5)
    p.add_argument("--locations-per-day", type=int, default=3)

    p = sub.add_parser("render-breakdown", help="Rebuild reports after editing breakdown.json")
    p.add_argument("json")
    p.add_argument("-o", "--out")
    p.add_argument("--pages-per-day", type=float, default=5)
    p.add_argument("--locations-per-day", type=int, default=3)

    p = sub.add_parser("subs-qc", help="Check (and optionally fix) a subtitle file against Netflix rules")
    p.add_argument("subtitles")
    p.add_argument("-l", "--lang", default="en")
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("--kids", action="store_true", help="Use children's reading speeds")
    p.add_argument("--sdh", action="store_true", help="Subtitles for the deaf and hard of hearing (SDH) limits")
    p.add_argument("--fix", action="store_true", help="Write a fixed copy and re-check it")
    p.add_argument("--shots", help="shots.json from subs-from-video: also check timing against shot changes")
    p.add_argument("-o", "--out")

    p = sub.add_parser("subs-from-video", help="Film or episode -> timed subtitles (Whisper), shot-change "
                                                "timing, QC, SRT/WebVTT/TTML/iTT/SCC")
    p.add_argument("video")
    p.add_argument("-l", "--lang", help="Spoken language code; detected if left out")
    p.add_argument("-o", "--out", default="output/subs")
    p.add_argument("--fps", type=float, help="Frame rate; read from the video if left out")
    p.add_argument("--sdh", action="store_true", help="Also suggest SDH sound cues")
    p.add_argument("--kids", action="store_true")
    p.add_argument("--model", help="Whisper model (default large-v3-turbo)")
    p.add_argument("--transcript", help="Reuse a transcript.json (e.g. after correcting words)")

    p = sub.add_parser("subs-formats", help="Write SRT, WebVTT, TTML/IMSC 1.1, iTT and SCC copies of a "
                                             "subtitle file")
    p.add_argument("subtitles")
    p.add_argument("-l", "--lang", required=True)
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("-o", "--out", help="Base path without extension (default: next to the file)")

    p = sub.add_parser("subs-filmhub", help="English SDH file -> Filmhub-ready pack (their style and rules, "
                                             "SRT/WebVTT/iTT/SCC, check sheet)")
    p.add_argument("subtitles", help="The finished English SDH file")
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("-o", "--out", help="Folder (default: 'Filmhub-ready' next to the file)")
    p.add_argument("--name", help="Film name for the files (default: from the file name)")

    p = sub.add_parser("subs-export", help="Make a translation worksheet (JSON) with per-line character budgets")
    p.add_argument("subtitles")
    p.add_argument("-l", "--lang", required=True, help="Target language code, e.g. es, fr, de")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--kids", action="store_true")
    p.add_argument("--sdh", action="store_true")

    p = sub.add_parser("subs-translate", help="Fill a worksheet with the Claude API (needs ANTHROPIC_API_KEY)")
    p.add_argument("worksheet")

    p = sub.add_parser("subs-import", help="Build the translated subtitle file from a filled worksheet")
    p.add_argument("worksheet")
    p.add_argument("-o", "--out", required=True)

    p = sub.add_parser("coverage", help="Script -> numbers + coverage brief (+ report with API key)")
    p.add_argument("script")
    p.add_argument("-o", "--out", default="output/coverage")

    p = sub.add_parser("coverage-page", help="A written coverage.md + its script -> the client's page (coverage.html)")
    p.add_argument("report")
    p.add_argument("script")
    p.add_argument("-o", "--out", default=None)

    p = sub.add_parser("shotlist", help="Script -> shotlist.json with an image prompt per panel")
    p.add_argument("script")
    p.add_argument("-o", "--out", default="output/storyboard/shotlist.json")
    p.add_argument("--panels", type=int, default=4, help="Panels per scene")

    p = sub.add_parser("board", help="shotlist.json -> panel images + storyboard.html (fal.ai if FAL_KEY set)")
    p.add_argument("shotlist")
    p.add_argument("--redo", action="store_true", help="Regenerate every panel, not just missing ones")

    p = sub.add_parser("animatic", help="Panels -> timed animatic.mp4")
    p.add_argument("shotlist")
    p.add_argument("-o", "--out")
    p.add_argument("--audio")

    p = sub.add_parser("previs", help="Panels -> moving previs clips via fal.ai image-to-video")
    p.add_argument("shotlist")
    p.add_argument("--ids", nargs="*", help="Only these panel ids, e.g. 1.1 1.2")
    p.add_argument("--model")

    p = sub.add_parser("assemble", help="Cut images/clips (and music) into one video, e.g. a trailer")
    p.add_argument("items", nargs="+", help="file or file:seconds")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--audio")

    p = sub.add_parser("learn-breakdown", help="Teach the app from a corrected breakdown.json")
    p.add_argument("script")
    p.add_argument("corrected", help="breakdown.json after Claude or a person fixed it")
    p.add_argument("--into", help="Lessons file (default: this computer's lessons; "
                                  "toolkit/lessons/claude.json ships them with the app)")

    p = sub.add_parser("learn-subs", help="Teach the app from a corrected subtitle file")
    p.add_argument("draft", help="The machine draft")
    p.add_argument("corrected")
    p.add_argument("-l", "--lang", required=True)
    p.add_argument("--job", help="Name of the film or episode (default: the draft's file name)")
    p.add_argument("--into")

    p = sub.add_parser("lessons", help="Show what the app has learned")
    p.add_argument("--into")

    p = sub.add_parser("free-ai", help="The free AI on this computer: set it up, check it, stop it or remove it")
    p.add_argument("what", choices=["setup", "status", "stop", "remove"])

    a = ap.parse_args(argv)

    if a.cmd == "breakdown":
        from . import breakdown
        paths = breakdown.run(a.script, a.out, a.pages_per_day, a.locations_per_day)
    elif a.cmd == "render-breakdown":
        from . import breakdown
        paths = breakdown.rerender(a.json, a.out, a.pages_per_day, a.locations_per_day)
    elif a.cmd == "subs-qc":
        from . import subtitles
        r = subtitles.run_qc(a.subtitles, a.lang, a.fps, a.kids, a.out, a.fix, a.sdh, a.shots)
        if not r["rules"]["verified"]:
            print(f"Note: {r['rules']['name']} rules are not verified against Netflix's current guide.")
        errs = [i for i in r["issues"] if i.severity == "error"]
        print(f"{'PASS' if not errs else 'FAIL'}: {len(errs)} problem(s), {len(r['issues']) - len(errs)} style note(s).")
        if a.fix:
            left = [i for i in r["remaining"] if i.severity == "error"]
            print(f"{len(r['changes'])} automatic fix(es); after fixing: {'PASS' if not left else 'FAIL'}, "
                  f"{len(left)} problem(s) still need rewording or re-timing.")
            print(f"Fixed file: {r['fixed']}")
        paths = r["reports"]
    elif a.cmd == "subs-from-video":
        from . import autosub
        r = autosub.make_subtitles(a.video, a.lang, a.out, a.fps, a.sdh, a.kids, a.model, a.transcript)
        errors = [i for i in r["issues"] if i.severity == "error"]
        print(f"{r['events']} subtitles from {r['words']} words ({r['language']}, {r['fps']:g} fps, "
              f"{r['shots']} shot changes). {r['unsure']} unsure word(s) to review"
              + (f", {r['cues']} sound cue(s) suggested" if a.sdh else "") + ".")
        if not r["events"]:
            print("WARNING: no speech was found. Check the audio track (or pass -l if the language is unusual).")
        else:
            print(("PASS" if not errors else f"FAIL: {len(errors)} problem(s) to fix") + " (see qc_report.md)")
        if not r["shots"]:
            print("Note: no shot changes found (audio-only file or a single shot); timing ignores cuts.")
        paths = {**{k: v for k, v in r["files"].items()}, **r["reports"]}
    elif a.cmd == "subs-formats":
        from . import autosub, subtitles
        src = Path(a.subtitles)
        base = Path(a.out) if a.out else src.with_name(src.stem.removesuffix(".fixed"))
        paths = autosub.export_all(subtitles.load_subs(str(src)), base, a.lang, a.fps)
    elif a.cmd == "subs-filmhub":
        from .delivery import filmhub_pack
        src = Path(a.subtitles)
        name = a.name or src.name.split(".")[0]
        r = filmhub_pack(src, Path(a.out) if a.out else src.parent / "Filmhub-ready", name, a.fps)
        print("Follows Filmhub's caption rules." if not r["problems"] else
              f"{len(r['problems'])} thing(s) to fix (see 'Filmhub check.txt').")
        paths = {**r["files"], "check": r["check"]}
    elif a.cmd == "subs-export":
        from . import subtitles
        paths = {"worksheet": subtitles.export_for_translation(a.subtitles, a.lang, a.out, a.kids, a.sdh)}
    elif a.cmd == "subs-translate":
        from . import subtitles
        paths = {"worksheet": subtitles.translate_with_claude(a.worksheet)}
    elif a.cmd == "subs-import":
        from . import subtitles
        paths = {"subtitles": subtitles.import_translation(a.worksheet, a.out)}
    elif a.cmd == "coverage":
        from . import coverage
        paths = coverage.run(a.script, a.out)
    elif a.cmd == "coverage-page":
        from . import coverage
        paths = coverage.render(a.report, a.script, a.out)
    elif a.cmd == "shotlist":
        from . import storyboard
        paths = {"shotlist": storyboard.make_shotlist(a.script, a.out, a.panels)}
    elif a.cmd == "board":
        from . import storyboard
        paths = {"storyboard": storyboard.board(a.shotlist, only_missing=not a.redo)}
    elif a.cmd == "animatic":
        from . import storyboard
        paths = {"animatic": storyboard.animatic(a.shotlist, a.out, a.audio)}
    elif a.cmd == "previs":
        from . import storyboard
        paths = {f"clip{i}": c for i, c in enumerate(storyboard.previs(a.shotlist, a.model, a.ids), 1)}
    elif a.cmd == "assemble":
        from . import storyboard
        import re
        items = []
        for it in a.items:  # "file.png:2.5" means show for 2.5 seconds; a bare file uses its own length
            m = re.match(r"^(.*?):(\d+(?:\.\d+)?)$", it)
            items.append((m.group(1), float(m.group(2))) if m else (it, None))
        paths = {"video": storyboard.assemble(items, a.out, a.audio)}
    elif a.cmd == "free-ai":
        from . import local_ai
        if a.what == "setup":
            last = {"at": -1}

            def show(stage: str, part: float, detail: str) -> None:
                step = (stage, int(part * 20))
                if step != last["at"]:
                    last["at"] = step
                    print(f"{stage}: {int(part * 100)}% {detail}", flush=True)
            print(f"This computer: {local_ai.ram_gb():.0f} GB memory, NVIDIA card: {local_ai.nvidia()}. "
                  f"Model: {local_ai.model()}. To download: about {local_ai.download_gb()} GB.")
            print("Ready:", local_ai.setup(show))
        elif a.what == "status":
            print(local_ai.status(), "| engine at", local_ai.url(), "| model", local_ai.model())
        elif a.what == "stop":
            local_ai.stop()
        else:
            local_ai.remove()
        paths = {}
    elif a.cmd in ("learn-breakdown", "learn-subs", "lessons"):
        import json
        from . import learning
        lessons = learning.Lessons.load(Path(a.into) if a.into else None)
        if a.cmd == "learn-breakdown":
            from . import breakdown, screenplay
            from .script_job import scene_texts
            sp = screenplay.load(a.script)
            draft = breakdown.break_down(sp)
            _, final = breakdown.from_json(json.loads(Path(a.corrected).read_text(encoding="utf-8")))
            n = learning.learn_breakdown(lessons, Path(a.script).stem, scene_texts(sp, draft), draft, final)
            print(f"Learned from {n} correction(s).")
        elif a.cmd == "learn-subs":
            from .job import _timed
            pairs = learning.pair_by_time(_timed(Path(a.draft)), _timed(Path(a.corrected)))
            n = learning.learn_subtitles(lessons, a.lang, pairs, a.job or Path(a.draft).name.split(".")[0])
            print(f"Learned from {n} correction(s) in {len(pairs)} matched subtitle(s).")
        if a.cmd != "lessons":
            lessons.save()
        print(f"Trusted lessons the app applies by itself: {lessons.count()} "
              f"(a lesson needs to be seen {learning.MIN_SEEN}+ times). File: {lessons.path}")
        paths = {}
    else:  # pragma: no cover
        ap.error("unknown command")

    for name, path in paths.items():
        print(f"{name}: {Path(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
