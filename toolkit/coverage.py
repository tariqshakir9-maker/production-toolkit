"""Script coverage: the reader's report a studio or producer uses to decide
whether to pursue a script.

Two parts:
1. Hard numbers worked out from the script itself (length, runtime, locations,
   speaking roles, who carries the dialogue, budget flags from the breakdown).
2. The written report (logline, synopsis, comments, grades, PASS / CONSIDER /
   RECOMMEND). Claude writes this, either directly in a session using
   `coverage_brief.md`, or through the API when ANTHROPIC_API_KEY is set.
"""
from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from .breakdown import break_down
from .screenplay import Screenplay, clean_character, format_eighths, load

GRADE_AREAS = ["Premise / concept", "Story / structure", "Characters", "Dialogue",
               "Pacing", "Tone / genre execution", "Marketability", "Producibility (budget fit)"]

REPORT_TEMPLATE = """# Coverage: {title}

| | |
|---|---|
| **Title** | {title} |
| **Writer** | (fill in) |
| **Format / length** | {pages} pages, about {runtime} minutes |
| **Genre** | |
| **Setting / period** | |
| **Reader's verdict** | PASS / CONSIDER / RECOMMEND |

## Logline
One sentence.

## Synopsis
About one page, in present tense, covering the full story including the ending.

## Comments
Strengths, weaknesses and notes for the writer: premise, structure, characters,
dialogue, pacing, tone, market comparisons (comps), and producibility.

## Grades
| Area | Excellent | Good | Fair | Poor |
|---|---|---|---|---|
{grade_rows}

## Verdict
PASS, CONSIDER or RECOMMEND, with two or three sentences on why.
"""


def stats(sp: Screenplay) -> dict:
    scenes = sp.scenes
    bd = break_down(sp)
    words: Counter[str] = Counter()
    lines: Counter[str] = Counter()
    for sc in scenes:
        for e in sc.elements:
            if e.kind == "dialogue" and e.character:
                name = clean_character(e.character)
                words[name] += len(e.text.split())
                lines[name] += 1
    total_words = sum(words.values()) or 1
    total = len(scenes) or 1
    eighths = sp.total_eighths
    flags = Counter()
    for s in bd:
        for cat in ("stunts", "vfx", "sfx", "vehicles", "animals", "weapons"):
            if s.elements.get(cat):
                flags[cat] += 1
    return {
        "title": sp.title,
        "pages": format_eighths(eighths),
        "runtime_minutes": round(eighths / 8),
        "scenes": len(scenes),
        "locations": len({s.location.split(" - ")[0] for s in scenes}),
        "int_pct": round(100 * sum(s.int_ext == "INT" for s in scenes) / total),
        "ext_pct": round(100 * sum(s.int_ext == "EXT" for s in scenes) / total),
        "both_pct": round(100 * sum(s.int_ext == "INT/EXT" for s in scenes) / total),
        "night_pct": round(100 * sum(s.day_night == "NIGHT" for s in scenes) / total),
        "speaking_roles": len(words),
        "dialogue_share": [(c, round(100 * w / total_words), lines[c]) for c, w in words.most_common()],
        "scenes_with": dict(flags),
    }


def stats_markdown(st: dict) -> str:
    md = [f"## Script by the numbers: {st['title']}", "",
          f"- **Length:** {st['pages']} pages (roughly {st['runtime_minutes']} minutes on screen at the usual "
          f"page a minute; dialogue-heavy or tightly cut drama often runs shorter)",
          f"- **Scenes:** {st['scenes']} across {st['locations']} location(s)",
          f"- **Interior / exterior:** {st['int_pct']}% / {st['ext_pct']}%"
          + (f" / both {st['both_pct']}%" if st['both_pct'] else "") + f" · **Night scenes:** {st['night_pct']}%",
          f"- **Speaking roles:** {st['speaking_roles']}"]
    if st["dialogue_share"]:
        md += ["", "| Character | Share of dialogue | Speeches |", "|---|---|---|"]
        md += [f"| {c} | {p}% | {n} |" for c, p, n in st["dialogue_share"]]
    if st["scenes_with"]:
        md += ["", "**Budget flags (number of scenes):** " +
               ", ".join(f"{k.upper() if k in ('vfx', 'sfx') else k} {v}" for k, v in st["scenes_with"].items())]
    return "\n".join(md)


def brief(sp: Screenplay, st: dict, script_first: bool = False) -> str:
    """Everything Claude needs to write the coverage: instructions, numbers, the script text.

    ``script_first`` puts the instructions after the script, for local models whose
    memory may cut off the start of a long prompt."""
    grade_rows = "\n".join(f"| {a} | | | | |" for a in GRADE_AREAS)
    template = REPORT_TEMPLATE.format(title=st["title"], pages=st["pages"], runtime=st["runtime_minutes"],
                                      grade_rows=grade_rows)
    script = "\n\n".join(f"{s.heading}\n{s.text}" for s in sp.scenes)
    if script_first:
        return ("---- SCRIPT ----\n" + script + "\n\n---- YOUR TASK ----\n"
                "You are a senior story analyst writing coverage for a premium film/TV producer. Using the "
                "script above, fill in the template below. Be specific: cite scenes and moments. Put a single X "
                "in each grade row. Keep it honest: most scripts are a PASS. Reply with the filled template only."
                "\n\n" + template + "\n" + stats_markdown(st))
    return (
        "You are a senior story analyst writing coverage for a premium film/TV producer. Read the full "
        "script below and fill in the template. Be specific: cite scenes and moments. Judge it against "
        "produced work in its genre at streaming-premium level. Put a single X in each grade row. Keep it "
        "honest and useful: most scripts are a PASS. Use the numbers section as given.\n\n"
        "---- TEMPLATE ----\n" + template + "\n" + stats_markdown(st) +
        "\n\n---- SCRIPT ----\n" + script)


ANSWER = 3500   # the longest coverage report, in tokens
NOTES_TASK = ("\n\n---- YOUR TASK ----\nYou are helping a story analyst who will write coverage of this script "
              "and has not read it. This is part {n} of {of}. Write notes on this part only: what happens, scene by "
              "scene; what we learn about each character; the strongest and the weakest moments, naming the scene; "
              "and one or two lines of dialogue worth quoting. At most 400 words. Reply with the notes only.")


def brief_from_notes(sp: Screenplay, st: dict, ask, limit: int) -> str:
    """For a script too long for the free AI to read at once: it reads the script in parts, makes
    notes on each, then writes the coverage from its notes."""
    room = (limit - 1200 - 300) * 3 - len(NOTES_TASK)   # characters of script per part
    parts: list[str] = [""]
    for s in sp.scenes:
        text = f"{s.heading}\n{s.text}\n\n"
        while len(text) > room:    # one enormous scene: cut it
            parts.append(text[:room])
            text = text[room:]
        if len(parts[-1]) + len(text) > room:
            parts.append("")
        parts[-1] += text
    parts = [p for p in parts if p.strip()]
    notes = [ask("---- SCRIPT, PART {n} OF {of} ----\n".format(n=n, of=len(parts)) + p +
                 NOTES_TASK.format(n=n, of=len(parts)), answer=1000) for n, p in enumerate(parts, 1)]
    words = max(300, (limit - ANSWER - 900) * 3 // max(1, len(notes)))   # keep the last prompt within the limit
    grade_rows = "\n".join(f"| {a} | | | | |" for a in GRADE_AREAS)
    template = REPORT_TEMPLATE.format(title=st["title"], pages=st["pages"], runtime=st["runtime_minutes"],
                                      grade_rows=grade_rows)
    return ("---- NOTES ON THE WHOLE SCRIPT, IN ORDER ----\n" +
            "\n\n".join(f"[Part {n} of {len(notes)}]\n{x[:words]}" for n, x in enumerate(notes, 1)) +
            "\n\n---- YOUR TASK ----\n"
            "You are a senior story analyst writing coverage for a premium film/TV producer. The notes above "
            "were made from the full script, part by part. Using them, fill in the template below. Be specific: "
            "cite scenes and moments. Put a single X in each grade row. Keep it honest: most scripts are a PASS. "
            "Reply with the filled template only.\n\n" + template + "\n" + stats_markdown(st))


def run(script_path: str, out_dir: str, use_api: bool | None = None, model: str | None = None,
        script_first: bool = False) -> dict[str, Path]:
    sp = load(script_path)
    st = stats(sp)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {"stats": out / "coverage_stats.md", "brief": out / "coverage_brief.md"}
    paths["stats"].write_text(stats_markdown(st) + "\n", encoding="utf-8")
    b = brief(sp, st, script_first)
    paths["brief"].write_text(b, encoding="utf-8")
    if use_api is None:
        from .claude_api import engine
        use_api = bool(engine())
    if use_api:
        from . import claude_api, local_ai

        if claude_api.engine() == "local" and local_ai.tokens(b) + ANSWER > local_ai.context_limit():
            b = brief_from_notes(sp, st, claude_api.ask, local_ai.context_limit())
            paths["brief"].write_text(b, encoding="utf-8")
        report = claude_api.ask(b, model, answer=ANSWER)
        paths["report"] = out / "coverage.md"
        paths["report"].write_text(report, encoding="utf-8")
    return paths
