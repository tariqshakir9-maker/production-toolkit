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

For every scene, reply with
{{"scene": "<scene label>", "synopsis": "...", "elements": {{"<category>": ["item", ...], ...}},
  "changed": "what you changed and why, in a few words, or empty if nothing"}}
Reply with only a JSON list, one entry per scene, in the same order.

Scenes:
{payload}
"""


def review_breakdown_with_claude(sp: Screenplay, scenes: list[bd.SceneBreakdown], batch: int = 12,
                                 model: str | None = None, log: Log = print) -> list[dict]:
    """Claude reads each scene and corrects its breakdown in place. Returns what changed."""
    from .claude_api import ask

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
                                      payload=json.dumps(payload, ensure_ascii=False, indent=1))
        text = ask(prompt, model)
        return json.loads(text[text.index("["): text.rindex("]") + 1])

    changes: list[dict] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for n, (chunk, found) in enumerate(zip(chunks, pool.map(one, chunks)), 1):
            by_label = {str(f.get("scene", "")).strip(): f for f in found if isinstance(f, dict)}
            for s in chunk:
                f = by_label.get(s.label)
                if not f:
                    continue
                els = {k: [str(x).strip() for x in v if str(x).strip()]
                       for k, v in (f.get("elements") or {}).items() if k in bd.CATEGORIES and isinstance(v, list)}
                els = {k: v for k, v in els.items() if v}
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


def run_script_job(script: str, out_root: str, pages_per_day: float = 5, locations_per_day: int = 3,
                   do_breakdown: bool = True, do_coverage: bool = True, log: Log = print,
                   model: str | None = None) -> dict:
    use_claude = bool(os.environ.get("ANTHROPIC_API_KEY"))
    name = Path(script).stem
    out = Path(out_root) / name
    work = out / "working files"
    work.mkdir(parents=True, exist_ok=True)
    summary: dict = {"script": script, "folder": str(out), "reviewed": use_claude, "files": {}}

    log("Reading the script...")
    sp = load(script)
    st = cov.stats(sp)
    summary.update(title=sp.title, scenes=len(sp.scenes), pages=st["pages"])
    log(f"Found {len(sp.scenes)} scenes, {st['pages']} pages, {st['speaking_roles']} speaking roles.")

    if do_breakdown:
        log("Breaking down every scene (cast, props, wardrobe, effects, vehicles...)...")
        scenes = bd.break_down(sp)
        if use_claude:
            log("Claude is checking the breakdown against the script, scene by scene...")
            changes = review_breakdown_with_claude(sp, scenes, model=model, log=log)
            notes = ["BREAKDOWN REVIEW NOTES", "",
                     "Claude read every scene and corrected the machine breakdown. What changed:", ""]
            notes += [f"Scene {c['scene']}: {c['changed']}" for c in changes] or ["Nothing needed changing."]
            (out / "Breakdown review notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
            log(f"  {len(changes)} scene(s) corrected.")
        paths = bd.render(sp.title, scenes, work / "breakdown", pages_per_day, locations_per_day)
        days = bd.draft_schedule(scenes, int(pages_per_day * 8), locations_per_day)
        summary.update(shoot_days=len(days), cast=len(bd.cast_ids(scenes)))
        if "xlsx" in paths:
            shutil.copy(paths["xlsx"], out / "Breakdown and schedule.xlsx")
        shutil.copy(paths["html"], out / "Breakdown and schedule.html")
        summary["files"]["breakdown"] = str(out / "Breakdown and schedule.html")
        log(f"Draft schedule: {len(days)} shoot day(s) at up to {pages_per_day:g} pages a day.")

    if do_coverage:
        log("Coverage: working out the numbers" + (" and Claude is reading the whole script "
                                                    "(a few minutes)..." if use_claude else "..."))
        paths = cov.run(script, str(work / "coverage"), use_api=use_claude, model=model)
        if "report" in paths:
            md = paths["report"].read_text(encoding="utf-8")
            if "Script by the numbers" not in md:
                md += "\n\n" + cov.stats_markdown(st) + "\n"
            (out / "Coverage.html").write_text(markdown_to_html(md, f"Coverage: {sp.title}"), encoding="utf-8")
            shutil.copy(paths["report"], out / "Coverage.md")
            summary["files"]["coverage"] = str(out / "Coverage.html")
            log("Coverage written.")
        else:
            md = cov.stats_markdown(st)
            (out / "Script numbers.html").write_text(markdown_to_html(md, f"Numbers: {sp.title}"),
                                                     encoding="utf-8")
            summary["files"]["numbers"] = str(out / "Script numbers.html")
            log("Coverage report skipped (it needs a Claude API key); the script's numbers are saved.")

    _write_readme(out, summary, do_breakdown, do_coverage)
    (work / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    log("Done.")
    return summary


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
        if s["reviewed"]:
            t += ["Claude checked every scene of the breakdown against the script; see",
                  "'Breakdown review notes.txt' for what changed."]
        else:
            t += ["This breakdown is the MACHINE DRAFT (no Claude API key was entered). It finds most",
                  "characters, locations and props written in CAPITALS, but it misses things the",
                  "script only implies and can flag words that are not real needs. Have it checked."]
        t += ["The schedule is a first draft: it groups scenes by location, keeps day and night",
              "work apart and limits pages per day. The 1st AD adjusts it for actor availability,",
              "location access, weather cover and turnaround.", ""]
    if did_cov:
        if "coverage" in s["files"]:
            t += ["Coverage.html - the reader's report (logline, synopsis, comments, grades and a",
                  "                PASS / CONSIDER / RECOMMEND verdict), written by Claude after",
                  "                reading the whole script. Coverage.md is the same text for editing.", ""]
        else:
            t += ["Script numbers.html - length, scenes, locations and who carries the dialogue.",
                  "The written coverage needs a Claude API key.", ""]
    t += ["The 'working files' folder holds CSV copies for scheduling software and the raw data."]
    (out / "READ ME FIRST.txt").write_text("\n".join(t) + "\n", encoding="utf-8")

