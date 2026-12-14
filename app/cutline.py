"""Entry point for the packaged Cutline app (built by .github/workflows/cutline-app.yml).

  Cutline.exe                                opens the window
  Cutline.exe make <film> -o <folder> ...    makes trailers without the window (see toolkit/trailer/cli.py)
  Cutline.exe --self-test [options]          proves a build works end to end, for the build machine:
      --film F      the film to cut (default: a 40 second sample film is made with ffmpeg)
      --voice W     a WAV of speech mixed into that sample film, so the listening step has words to hear
      --out D       where the trailers go (default: cutline_selftest next to the current folder)
      --log L       also write everything to this file
      --minutes M   give up after this long (default 25)
      --teach       also try "Good / Not quite" and learning from an editor's timeline
      --allow-demo  pass even when only the stand-in engine is in the build (never for a release)
  It prints SELFTEST OK or SELFTEST FAILED: <why>, and exits 0 or 1.
"""
from __future__ import annotations

import multiprocessing
import os
import sys

# A windowed app has no console: give libraries somewhere harmless to print progress.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")


class _Log:
    """Prints a line and keeps it for the log file."""

    def __init__(self, path: str | None):
        self.path, self.lines = path, []

    def __call__(self, text: str) -> None:
        print(text, flush=True)
        self.lines.append(text)
        if self.path:
            try:
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(text + "\n")
            except OSError:
                pass


def _args(argv: list[str]) -> dict:
    import argparse

    p = argparse.ArgumentParser(prog="Cutline --self-test")
    p.add_argument("--film")
    p.add_argument("--voice")
    p.add_argument("--out", default="cutline_selftest")
    p.add_argument("--log")
    p.add_argument("--minutes", type=float, default=25.0)
    p.add_argument("--teach", action="store_true")
    p.add_argument("--allow-demo", action="store_true")
    return vars(p.parse_args(argv))


def self_test(argv: list[str]) -> int:
    """Checks, in order: ffmpeg, the bundled fonts, the drawn pictures, the engine, a whole run in its own
    process (as the window does it), and every file the run promised."""
    import queue
    import shutil
    import time
    import traceback
    from pathlib import Path

    a = _args(argv)
    if a["log"]:
        try:
            Path(a["log"]).unlink()
        except OSError:
            pass
    log = _Log(a["log"])
    problems: list[str] = []

    def fail(why: str) -> int:
        log(f"SELFTEST FAILED: {why}")
        return 1

    try:
        from toolkit.trailer import app as A
        from toolkit.trailer import cli, look  # noqa: F401  (cli: the window and the make command start here)
    except Exception:
        log(traceback.format_exc())
        return fail("the window's code could not be loaded")

    log(f"{look.NAME} {A.app_version()} self-test on {sys.platform}, Python {sys.version.split()[0]}"
        f"{' (packaged)' if getattr(sys, 'frozen', False) else ''}")
    A.setup_bundled_tools()
    ffmpeg = shutil.which("ffmpeg")
    log(f"ffmpeg: {ffmpeg or 'NOT FOUND'}   ffprobe: {shutil.which('ffprobe') or 'not found'}")
    if not ffmpeg:
        problems.append("ffmpeg is missing")

    # the bundled typeface and the pictures
    fonts = sorted(p.name for p in Path(look.FONTS).glob("*.ttf")) if Path(look.FONTS).is_dir() else []
    log(f"fonts: {', '.join(fonts) or 'NONE'}")
    try:
        from PIL import ImageFont
        if not fonts or not isinstance(look.font(20), ImageFont.FreeTypeFont):
            problems.append("the bundled fonts are missing")
        pics = {"backdrop": look.backdrop(640, 400, 1.0, "home", 40), "logo": look.logo(64),
                "button": look.button(240, 64, "Make trailers", 1.0, "hover", "hot"),
                "splash": look.splash(560, 340, A.app_version(), 1.0)}
        for name, pic in pics.items():
            if pic.width < 10 or pic.height < 10:
                problems.append(f"the {name} picture came out empty")
        log("pictures: " + ", ".join(f"{k} {v.width}x{v.height}" for k, v in pics.items()))
    except Exception:
        log(traceback.format_exc())
        problems.append("the pictures could not be drawn")

    # the engine
    eng, why = A.pick_engine()
    name = getattr(eng, "__name__", "?").rsplit(".", 1)[-1]
    try:
        thinking = eng.engine_name()
    except Exception as e:
        thinking = f"unknown ({e})"
    log(f"engine: {name}, thinking: {thinking}" + (f"  -- stand-in because {why}" if why else ""))
    if why and not a["allow_demo"]:
        return fail(f"the real engine is not in this build ({why})")

    # a film to cut
    out = Path(a["out"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    film = a["film"]
    if not film:
        from toolkit.trailer import _demo
        film = str(out / "Selftest Sample.mp4")
        try:
            _demo.make_sample_film(film, 40, voice=a["voice"])
        except Exception:
            log(traceback.format_exc())
            return fail("no sample film could be made (is ffmpeg there?)")
    if not Path(film).is_file():
        return fail(f"the film {film} does not exist")
    info = A.probe(film)
    log(f"film: {film}  ({A.fmt_length(info.get('seconds'))}, {info.get('width')}x{info.get('height')})")
    try:
        title = eng.guess_title(film)
    except Exception as e:
        problems.append(f"guess_title failed: {e}")
        title = "Selftest Sample"
    log(f"title guess: {title!r}")

    # a whole run in its own process, exactly as the window starts it
    ctx = multiprocessing.get_context("spawn")
    q, stop = ctx.Queue(), ctx.Event()
    env = {"ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
           "TOOLKIT_ENGINE": os.environ.get("TOOLKIT_ENGINE", "")}
    opts = {"title": title, "music": None, "cuts": ["teaser", "trailer", "phone"], "masters": True}
    proc = ctx.Process(target=A._child, args=(film, str(out / "trailers"), opts, env, q, stop), daemon=False)
    t0 = time.time()
    proc.start()
    result, stages, last, frames = None, [], {"key": None, "step": -1}, 0
    while True:
        try:
            msg = q.get(timeout=1.0)
        except queue.Empty:
            if not proc.is_alive() and q.empty():
                proc.join(5)
                return fail(f"the engine's process ended without an answer (exit code {proc.exitcode})")
            if time.time() - t0 > a["minutes"] * 60:
                stop.set()
                proc.join(20)
                if proc.is_alive():
                    proc.terminate()
                return fail(f"the run took longer than {a['minutes']:g} minutes")
            continue
        kind = msg[0]
        if kind == "progress":
            _, stage, fraction, note, image = msg
            frames += 1 if image else 0
            if stage != last["key"]:
                last.update(key=stage, step=-1)
                stages.append(stage)
                log(f"== {dict(getattr(eng, 'STAGES', [])).get(stage, stage)}")
            step = int(fraction * 4)
            if step != last["step"]:
                last["step"] = step
                log(f"   {A.fmt_clock(time.time() - t0)}  [{stage}] {int(fraction * 100):3d}%  {note}")
        elif kind == "note":
            log(f"   note: {msg[1]}")
        elif kind == "done":
            result = msg[1]
            break
        elif kind == "error":
            log(msg[2])
            proc.join(10)
            return fail(f"the engine reported: {msg[1]}")
        elif kind == "stopped":
            return fail("the engine stopped before it finished")
    proc.join(30)
    log(f"run finished in {A.fmt_clock(time.time() - t0)}; stages seen: {', '.join(stages)}; moments shown: {frames}")
    expected = [k for k, _ in getattr(eng, "STAGES", [])]
    missing = [k for k in expected if k not in stages]
    if missing:
        problems.append(f"no progress was reported for: {', '.join(missing)}")

    # every promised file
    if not isinstance(result, dict):
        return fail(f"the engine returned {type(result).__name__}, not the expected result")
    folder = Path(result.get("folder") or "")
    log(f"folder: {folder}")
    if not folder.is_dir():
        problems.append("the trailers folder does not exist")
    cuts = result.get("cuts") or []
    if len(cuts) != 3:
        problems.append(f"{len(cuts)} cuts came back instead of 3")
    for cut in cuts:
        kind = cut.get("kind", "?")
        v, poster, tl = (Path(cut.get(k) or "") for k in ("video", "poster", "timeline"))
        vinfo = A.probe(str(v)) if v.is_file() else {}
        size = v.stat().st_size if v.is_file() else 0
        log(f"cut {kind}: {cut.get('label')} {A.fmt_cut(cut.get('seconds'))} {cut.get('width')}x{cut.get('height')}  "
            f"video {A.fmt_size(size)} ({A.fmt_length(vinfo.get('seconds'))} measured)  poster "
            f"{'ok' if poster.is_file() else 'MISSING'}  timeline {'ok' if tl.is_file() else 'MISSING'}")
        if not size:
            problems.append(f"the {kind} video is missing or empty")
        if not poster.is_file():
            problems.append(f"the {kind} poster frame is missing")
        if not tl.is_file():
            problems.append(f"the {kind} timeline is missing")
        if vinfo.get("seconds") is not None and vinfo["seconds"] <= 0.5:
            problems.append(f"the {kind} video is too short to be a trailer ({vinfo['seconds']} s)")
        if kind in ("trailer", "teaser") and not why:          # delivery masters were asked for
            for k in ("master", "textless"):
                f = Path(cut.get(k) or "")
                finfo = A.probe(str(f)) if f.is_file() else {}
                log(f"   {k}: {f.name or 'MISSING'} ({A.fmt_size(f.stat().st_size) if f.is_file() else '-'}, "
                    f"{A.fmt_length(finfo.get('seconds'))} measured)")
                if not f.is_file() or not f.stat().st_size:
                    problems.append(f"the {kind} {k} (ProRes) is missing")
        if kind == "phone" and not why:
            f = Path(cut.get("feed") or "")
            finfo = A.probe(str(f)) if f.is_file() else {}
            log(f"   feed copy: {f.name or 'MISSING'} ({finfo.get('width')}x{finfo.get('height')})")
            if not f.is_file() or (finfo.get("width") and (finfo["width"], finfo["height"]) != (1080, 1350)):
                problems.append("the 4:5 feed copy of the phone cut is missing or the wrong size")
        if cut.get("captioned"):
            cap = Path(cut["captioned"])
            cinfo = A.probe(str(cap)) if cap.is_file() else {}
            log(f"   captioned copy: {cap.name} ({A.fmt_length(cinfo.get('seconds'))} measured)")
            if not cap.is_file() or not cap.stat().st_size:
                problems.append(f"the captioned {kind} copy is missing or empty")
            elif cinfo.get("seconds") and vinfo.get("seconds") and abs(cinfo["seconds"] - vinfo["seconds"]) > 0.2:
                problems.append(f"the captioned {kind} copy is not the same length as the cut")
    checks = result.get("checks") or {}
    items = checks.get("items") or []
    log(f"checks: {'passed' if checks.get('passed') else 'NOT all passed'} ({len(items)} items)")
    for it in items:
        log(f"   {'ok ' if it.get('ok') else 'BAD'} {it.get('name')}: {it.get('note', '')}")
    report = result.get("report")
    if report and not Path(report).exists():
        problems.append("the report file is missing")

    if a["teach"] and cuts:
        try:
            eng.feedback(str(folder), cuts[0]["kind"], True, None)
            eng.feedback(str(folder), cuts[-1]["kind"], False, "Too slow (self-test)")
            log("feedback: recorded a Good and a Not quite")
        except Exception:
            log(traceback.format_exc())
            problems.append("feedback could not be recorded")
        tl = next((c.get("timeline") for c in cuts if c.get("timeline") and Path(c["timeline"]).is_file()), None)
        if tl:
            try:
                said = eng.learn_from_timeline(str(folder), tl)
                log(f"learned: {said}")
                if not isinstance(said, str) or not said.strip():
                    problems.append("learning from a timeline gave no sentence")
            except Exception:
                log(traceback.format_exc())
                problems.append("learning from a timeline failed")

    try:                                          # the orchestra Cutline scores a film with no music with
        problems += _score_selftest(log)
    except Exception:
        log(traceback.format_exc())
        problems.append("Cutline's own orchestral score could not be made")

    if problems:
        return fail("; ".join(problems))
    log("SELFTEST OK")
    return 0


def _score_selftest(log) -> list[str]:
    """Every instrument of the orchestra read inside the built app, and a short cut scored with it."""
    import json

    import numpy as np

    from toolkit.trailer import score

    index = json.loads((score.ORCHESTRA / "orchestra.json").read_text(encoding="utf-8"))
    notes = [{"inst": name, "key": info["notes"][0][0], "vel": info["notes"][0][1], "at": 0.0, "dur": None,
              "gain": 1.0, "swell": None} for name, info in index["instruments"].items()]
    bank = score._bank(notes)
    silent = [name for name, got in bank.items() if not any(float(np.abs(x).max()) > 0.01 for x, _ in got.values())]
    events, rec, beat = [{"type": "black", "frames": 12, "rec": 0}], 12, 0
    for role, beats in [("big", 4)] * 4 + [("rush", 1)] * 8:
        events.append({"type": "film", "role": role, "src": 0, "frames": 12 * beats, "beat": beat, "beats": beats,
                       "rec": rec})
        rec, beat = rec + 12 * beats, beat + beats
    events += [{"type": "black", "frames": 12, "rec": rec}, {"type": "card", "kind": "title", "text": "Selftest",
                                                               "frames": 72, "rec": rec + 12}]
    plan = {"fps": 24.0, "events": events, "total": rec + 84, "body_beats": beat, "bpm": 120.0}
    x = score.render(plan, int(round(plan["total"] / 24.0 * score.SR)))
    loud = float(20 * np.log10(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)) + 1e-12)) if x is not None else -99.0
    log(f"own score: {len(bank)} instruments read ({', '.join(silent) or 'none'} silent), "
        f"a {plan['total'] / 24:.0f} s cut scored at {loud:.1f} dB")
    problems = []
    if silent or len(bank) != len(index["instruments"]):
        problems.append("some instruments of Cutline's orchestra could not be read: " + ", ".join(silent))
    if x is None or not np.isfinite(x).all() or loud < -40:
        problems.append("Cutline's own orchestral score came out silent or broken")
    return problems


def main() -> int:
    multiprocessing.freeze_support()
    args = sys.argv[1:]
    if args and args[0] in ("--self-test", "--selftest"):
        return self_test(args[1:])
    from toolkit.trailer import cli
    return cli.main(args) or 0


if __name__ == "__main__":
    sys.exit(main())
