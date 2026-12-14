"""One complete script job, as the Windows app runs it.

script (PDF, Final Draft .fdx, Fountain or plain text)
  -> breakdown (every scene's cast, props, wardrobe, effects...) -> Claude checks it
     against the script (if an API key is set)
  -> stripboard, draft shooting schedule and Day Out of Days
  -> coverage (Claude writes the reader's report if a key is set; the numbers always)
  -> one folder with an Excel workbook, web pages that print well, and a READ ME.
"""
from __future__ import annotations

import html
import json
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from . import breakdown as bd
from . import coverage as cov
from .screenplay import Screenplay, load

Log = Callable[[str], None]

REVIEW_PROMPT = """You are an experienced 1st Assistant Director doing the script breakdown for a premium
film/TV drama. A keyword tool made a first draft of the breakdown. Check every scene below against
its script text and return the corrected breakdown.

Fix:
- Missing elements: props characters handle or that the story needs, wardrobe changes, makeup and
  hair continuity (blood, wounds, wet, ageing), background / extras with a count where the script
  implies one (e.g. "Commuters (8-10)"), stunts, special effects on set, visual effects, vehicles,
  animals, weapons, notable sound or music playback.
- False flags: remove items that are not physical needs (a "beetle" that is only a sound, a "fire"
  that is a figure of speech, a word in a sign or on a screen).
- Cast: speaking and non-speaking characters who appear on screen. A voice heard off screen or on
  the phone goes in cast only if the actor must be recorded; say so in notes (e.g. "Voice only: X").
  Spell names exactly as in the cast list.
- Synopsis: one clear sentence, present tense, what happens in the scene (at most 20 words).
- Notes: anything the departments must plan for (night shoot with rain, child actor, intimacy
  coordinator, period detail, safety, story-day continuity).

Categories (use these keys only): {cats}

Cast list (spell names like this): {cast}

{reply}

Scenes:
{payload}
"""
REPLY_WHOLE = """For every scene, reply with
{"scene": "<scene label>", "synopsis": "...", "elements": {"<category>": ["item", ...], ...},
  "changed": "what you changed and why, in a few words, or empty if nothing"}
Reply with only a JSON list, one entry per scene, in the same order."""
# The free AI writes slowly and is less sure-footed: it gives only its corrections, which is quicker
# and cannot wreck a scene the draft had right.
REPLY_CHANGES = """For every scene, reply with your corrections to the draft only, never the whole breakdown:
{"scene": "<scene label>", "synopsis": "one sentence",
 "add": {"<category>": ["missing item", ...]}, "remove": {"<category>": ["wrong draft item, spelled as in the draft", ...]},
 "changed": "what you changed and why, in a few words, or empty if nothing"}
Leave "add" and "remove" empty when the draft is right, and never repeat an item the draft already has.
Reply with only a JSON list, one entry per scene, in the same order."""


def review_breakdown_with_claude(sp: Screenplay, scenes: list[bd.SceneBreakdown], batch: int | None = None,
                                 model: str | None = None, log: Log = print) -> list[dict]:
    """Claude reads each scene and corrects its breakdown in place. Returns what changed."""
    from . import claude_api

    batch = batch or claude_api.batch(12, 3)
    lists = {"type": "object", "properties": {c: {"type": "array", "items": {"type": "string"}}
                                              for c in bd.CATEGORIES}}
    only_changes = claude_api.engine() == "local"
    entry = {"type": "object", "properties": {"scene": {"type": "string"}, "synopsis": {"type": "string"},
                                              "changed": {"type": "string"}}}
    if only_changes:
        entry.update(required=["scene", "synopsis", "add", "remove", "changed"])
        entry["properties"].update(add=lists, remove=lists)
    else:
        entry.update(required=["scene", "synopsis", "elements", "changed"])
        entry["properties"].update(elements=lists)

    def tidy(found) -> dict[str, list[str]]:
        got = {k: [str(x).strip() for x in v if str(x).strip()]
               for k, v in (found or {}).items() if k in bd.CATEGORIES and isinstance(v, list)}
        return {k: v for k, v in got.items() if v}

    cast: list[str] = []
    for s in scenes:
        cast += [c for c in s.elements.get("cast", []) if c not in cast]
    text_by_number = {sc.number: f"{sc.heading}\n{sc.text}" for sc in sp.scenes}
    chunks = [scenes[i:i + batch] for i in range(0, len(scenes), batch)]

    def one(chunk: list[bd.SceneBreakdown]) -> list[dict]:
        payload = [{"scene": s.label, "script": text_by_number.get(s.number, s.heading),
                    "draft_synopsis": s.synopsis, "draft_elements": s.elements,
                    "lines_the_tool_was_unsure_of": s.flags} for s in chunk]
        prompt = REVIEW_PROMPT.format(cats=", ".join(bd.CATEGORIES), cast=", ".join(cast) or "(none found)",
                                      reply=REPLY_CHANGES if only_changes else REPLY_WHOLE,
                                      payload=json.dumps(payload, ensure_ascii=False, indent=1))
        return claude_api.ask_list(prompt, entry, model, answer=(700 if only_changes else 1500) * len(chunk))

    changes: list[dict] = []
    with ThreadPoolExecutor(max_workers=claude_api.workers(4)) as pool:
        for n, (chunk, found) in enumerate(zip(chunks, pool.map(one, chunks)), 1):
            by_label = {str(f.get("scene", "")).strip(): f for f in found if isinstance(f, dict)}
            for s in chunk:
                f = by_label.get(s.label)
                if not f:
                    continue
                if only_changes:
                    drop = {k: {x.lower() for x in v} for k, v in tidy(f.get("remove")).items()}
                    els = {k: [x for x in v if x.lower() not in drop.get(k, ())] for k, v in s.elements.items()}
                    for k, v in tidy(f.get("add")).items():
                        for x in v:
                            if x.lower() not in {y.lower() for y in els.get(k, [])}:
                                els[k] = els.get(k, []) + [x]
                    els = {k: v for k, v in els.items() if v}
                else:
                    els = tidy(f.get("elements"))
                if els.get("cast") or not s.elements.get("cast"):
                    s.elements = els
                else:  # never lose the whole cast list to a bad answer
                    s.elements = {**els, "cast": s.elements["cast"]}
                if str(f.get("synopsis", "")).strip():
                    s.synopsis = str(f["synopsis"]).strip()
                s.flags = []
                if str(f.get("changed", "")).strip():
                    changes.append({"scene": s.label, "changed": str(f["changed"]).strip()})
            log(f"  Checked scenes {chunk[0].label} to {chunk[-1].label} ({n} of {len(chunks)}).")
    return changes


def markdown_to_html(md: str, title: str) -> str:
    try:
        import markdown
        body = markdown.markdown(md, extensions=["tables"])
    except ImportError:
        body = f"<pre>{html.escape(md)}</pre>"
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font:16px/1.6 Georgia,serif;max-width:820px;margin:40px auto;padding:0 24px;color:#111}}
h1,h2,h3{{font-family:system-ui,sans-serif}} table{{border-collapse:collapse;margin:12px 0}}
td,th{{border:1px solid #bbb;padding:5px 10px;text-align:left}} th{{background:#f1f1ee}}</style>
</head><body>{body}</body></html>"""


def scene_texts(sp: Screenplay, scenes: list[bd.SceneBreakdown]) -> dict[str, str]:
    by_number = {sc.number: f"{sc.heading}\n{sc.text}" for sc in sp.scenes}
    return {s.label: by_number.get(s.number, s.heading) for s in scenes}


def run_script_job(script: str, out_root: str, pages_per_day: float = 5, locations_per_day: int = 3,
                   do_breakdown: bool = True, do_coverage: bool = True, log: Log = print,
                   model: str | None = None, learn: bool = True) -> dict:
    from . import claude_api
    from .learning import Lessons, apply_breakdown, learn_breakdown

    eng = claude_api.engine()
    if eng == "local":
        claude_api.prepare_local(log)
    name = Path(script).stem
    out = Path(out_root) / name
    work = out / "working files"
    work.mkdir(parents=True, exist_ok=True)
    summary: dict = {"script": script, "folder": str(out), "engine": eng, "reviewed": bool(eng), "files": {}}

    log("Reading the script...")
    sp = load(script)
    st = cov.stats(sp)
    summary.update(title=sp.title, scenes=len(sp.scenes), pages=st["pages"])
    log(f"Found {len(sp.scenes)} scenes, {st['pages']} pages, {st['speaking_roles']} speaking roles.")

    if do_breakdown:
        log("Breaking down every scene (cast, props, wardrobe, effects, vehicles...)...")
        scenes = bd.break_down(sp)
        texts = scene_texts(sp, scenes)
        lessons = Lessons.load()
        applied = apply_breakdown(lessons, texts, scenes) if learn else []
        summary["lessons_applied"] = len(applied)
        if applied:
            log(f"  Applied {len(applied)} lesson(s) learned from earlier corrections.")
        bd_dir = work / "breakdown"
        bd_dir.mkdir(parents=True, exist_ok=True)
        # What the machine made: kept so later corrections (by Claude or a person) can be learned from.
        (bd_dir / "machine_draft.json").write_text(json.dumps(bd.to_json(sp.title, scenes), indent=1),
                                                   encoding="utf-8")
        (bd_dir / "scene_texts.json").write_text(json.dumps(texts, indent=1, ensure_ascii=False),
                                                 encoding="utf-8")
        notes = ["BREAKDOWN NOTES", ""]
        if applied:
            notes += ["Lessons the app learned from earlier corrections and applied by itself:", ""] + applied + [""]
        if eng:
            log(f"Checking the breakdown against the script with {claude_api.engine_name()}, scene by scene...")
            draft = [bd.SceneBreakdown(**json.loads(json.dumps(x.__dict__))) for x in scenes]
            changes = review_breakdown_with_claude(sp, scenes, batch=None,
                                                   model=model, log=log)
            notes += [f"{claude_api.engine_name()[0].upper() + claude_api.engine_name()[1:]} read every scene "
                      "and corrected the breakdown. What changed:", ""]
            notes += [f"Scene {c['scene']}: {c['changed']}" for c in changes] or ["Nothing needed changing."]
            log(f"  {len(changes)} scene(s) corrected.")
            if learn and eng == "claude":  # learn from Claude only: the local model is the student
                n = learn_breakdown(lessons, name, texts, draft, scenes)
                lessons.save()
                log(f"  Learned from {n} correction(s); the app now knows {lessons.count()} trusted lesson(s).")
        if len(notes) > 2:
            (out / "Breakdown notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
        paths = bd.render(sp.title, scenes, bd_dir, pages_per_day, locations_per_day)
        days = bd.draft_schedule(scenes, int(pages_per_day * 8), locations_per_day)
        summary.update(shoot_days=len(days), cast=len(bd.cast_ids(scenes)))
        if "xlsx" in paths:
            _keep_edited_workbook(out, log)
            shutil.copy(paths["xlsx"], out / "Breakdown and schedule.xlsx")
        shutil.copy(paths["html"], out / "Breakdown and schedule.html")
        summary["files"]["breakdown"] = str(out / "Breakdown and schedule.html")
        log(f"Draft schedule: {len(days)} shoot day(s) at up to {pages_per_day:g} pages a day.")

    if do_coverage:
        log("Coverage: working out the numbers" + (f" and {claude_api.engine_name()} is reading the whole "
                                                    "script (a few minutes)..." if eng else "..."))
        paths = cov.run(script, str(work / "coverage"), use_api=bool(eng), model=model,
                        script_first=eng == "local")
        if "report" in paths:
            md, missing = cov.finish(paths["report"].read_text(encoding="utf-8"), st)
            note = ("Written by the free AI on this computer, not by Claude. Check it before sending it "
                    "to a client." if eng == "local" else "")
            if missing:
                summary["coverage_missing"] = missing
                note = (note + " " if note else "") + "This report is missing " + "; ".join(missing) + "."
                log("  The coverage came back without " + "; ".join(missing) +
                    ". It is saved as it is: read it before it goes anywhere.")
            (out / "Coverage.html").write_text(cov.report_html(md, st, note), encoding="utf-8")
            (out / "Coverage.md").write_text((f"> {note}\n\n" if note else "") + md, encoding="utf-8")
            summary["files"]["coverage"] = str(out / "Coverage.html")
            log("Coverage written.")
        else:
            md = cov.stats_markdown(st)
            (out / "Script numbers.html").write_text(markdown_to_html(md, f"Numbers: {sp.title}"),
                                                     encoding="utf-8")
            summary["files"]["numbers"] = str(out / "Script numbers.html")
            log("Coverage report skipped (it needs Claude or the free AI); the script's numbers are saved.")

    _write_readme(out, summary, do_breakdown, do_coverage)
    (work / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    log("Done.")
    return summary


def _keep_edited_workbook(out: Path, log: Log) -> None:
    """Running a script again must not wipe a workbook someone corrected by hand: keep a copy."""
    xlsx, made = out / "Breakdown and schedule.xlsx", out / "working files" / "summary.json"
    if xlsx.is_file() and made.is_file() and xlsx.stat().st_mtime > made.stat().st_mtime + 2:
        import time
        keep = out / f"Breakdown and schedule (your edits {time.strftime('%Y-%m-%d %H%M')}).xlsx"
        shutil.copy2(xlsx, keep)
        log(f"  Your edited workbook was kept as '{keep.name}' (teach the app from it if you haven't).")


def read_corrected_workbook(path: Path) -> dict[str, dict[str, list[str]]]:
    """Scene label -> elements, from the Breakdown tab of a workbook a person corrected."""
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True)["Breakdown"]
    rows = list(ws.iter_rows(values_only=True))
    labels = {v[0]: k for k, v in bd.CATEGORIES.items()}
    head = [str(h or "") for h in rows[0]]
    out = {}
    for row in rows[1:]:
        if row[0] is None:
            continue
        els = {}
        for h, v in zip(head, row):
            if h in labels and v:
                items = [x.strip() for x in str(v).replace(";", "\n").splitlines() if x.strip()]
                if items:
                    els[labels[h]] = items
        out[str(row[0]).strip()] = els
    return out


def teach_from_folder(folder: str, log: Log = print) -> int:
    """A person corrected 'Breakdown and schedule.xlsx' in a results folder: learn from it."""
    from .learning import Lessons, learn_breakdown

    out = Path(folder)
    if out.is_file():
        out = out.parent
    bd_dir = out / "working files" / "breakdown"
    xlsx = out / "Breakdown and schedule.xlsx"
    if not (xlsx.is_file() and (bd_dir / "machine_draft.json").is_file()):
        raise FileNotFoundError("Choose a results folder made by this app (it has 'Breakdown and "
                                "schedule.xlsx' and a 'working files' folder).")
    title, draft = bd.from_json(json.loads((bd_dir / "machine_draft.json").read_text(encoding="utf-8")))
    texts = json.loads((bd_dir / "scene_texts.json").read_text(encoding="utf-8"))
    corrected = read_corrected_workbook(xlsx)
    final = []
    for s in draft:
        f = bd.SceneBreakdown(**json.loads(json.dumps(s.__dict__)))
        if s.label in corrected:
            f.elements = corrected[s.label]
        final.append(f)
    lessons = Lessons.load()
    n = learn_breakdown(lessons, out.name, texts, draft, final)
    lessons.save()
    log(f"Learned from {n} correction(s) in {xlsx.name}. The app now knows {lessons.count()} trusted lesson(s).")
    return n


def _write_readme(out: Path, s: dict, did_bd: bool, did_cov: bool) -> None:
    t = ["SCRIPT BREAKDOWN, SCHEDULE AND COVERAGE - READ ME FIRST", "",
         f"Script: {s['title']} ({s['scenes']} scenes, {s['pages']} pages)", ""]
    if did_bd:
        t += ["Breakdown and schedule.xlsx  - open in Excel. Tabs: Schedule (stripboard, coloured by",
              "                               INT/EXT and day/night), Breakdown (every scene's needs),",
              "                               Day out of days (which actor works which day), Cast list.",
              "Breakdown and schedule.html  - the same as a web page, with a breakdown sheet per scene.",
              f"                               {s.get('shoot_days', 0)} draft shoot days for "
              f"{s.get('cast', 0)} cast members.", ""]
        if s["engine"] == "claude":
            t += ["Claude checked every scene of the breakdown against the script; see",
                  "'Breakdown notes.txt' for what changed. The app learned from those corrections."]
        elif s["engine"] == "local":
            t += ["The free AI on this computer checked every scene against the script; see 'Breakdown notes.txt'.",
                  "It is weaker than Claude: have the breakdown checked before it goes to a client."]
        else:
            t += ["This breakdown is the MACHINE DRAFT (no thinking engine was used). It finds most",
                  "characters, locations and props written in CAPITALS, but it misses things the",
                  "script only implies and can flag words that are not real needs. Have it checked."]
        if s.get("lessons_applied"):
            t += [f"{s['lessons_applied']} lesson(s) learned from earlier corrections were applied by the app."]
        t += ["If you correct the Breakdown tab of the Excel file, use 'Teach from my corrections'",
              "in the app so it learns from you too."]
        t += ["The schedule is a first draft: it groups scenes by location, keeps day and night",
              "work apart and limits pages per day. The 1st AD adjusts it for actor availability,",
              "location access, weather cover and turnaround.", ""]
    if did_cov:
        if "coverage" in s["files"]:
            who = "the free AI on this computer" if s["engine"] == "local" else "Claude"
            t += ["Coverage.html - the reader's report, written by " + who + " after reading the whole",
                  "                script: a PASS / CONSIDER / RECOMMEND verdict on the script and on",
                  "                the writer, logline, synopsis, characters, comments, grades, budget",
                  "                level and comparable titles. Coverage.md is the same text for editing.", ""]
            if s.get("coverage_missing"):
                t += ["                NOT COMPLETE: it is missing " + "; ".join(s["coverage_missing"]) + ".", ""]
        else:
            t += ["Script numbers.html - length, scenes, locations and who carries the dialogue.",
                  "The written coverage needs Claude or the free AI.", ""]
    t += ["The 'working files' folder holds CSV copies for scheduling software and the raw data."]
    (out / "READ ME FIRST.txt").write_text("\n".join(t) + "\n", encoding="utf-8")

