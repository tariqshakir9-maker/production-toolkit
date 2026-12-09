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
        "night_pct": round(100 * sum(s.day_night == "NIGHT" for s in scenes) / total),
        "speaking_roles": len(words),
        "dialogue_share": [(c, round(100 * w / total_words), lines[c]) for c, w in words.most_common()],
        "scenes_with": dict(flags),
    }


def stats_markdown(st: dict) -> str:
    md = [f"## Script by the numbers: {st['title']}", "",
          f"- **Length:** {st['pages']} pages (about {st['runtime_minutes']} minutes on screen)",
          f"- **Scenes:** {st['scenes']} across {st['locations']} location(s)",
          f"- **Interior / exterior:** {st['int_pct']}% / {st['ext_pct']}% · **Night scenes:** {st['night_pct']}%",
          f"- **Speaking roles:** {st['speaking_roles']}"]
    if st["dialogue_share"]:
        md += ["", "| Character | Share of dialogue | Speeches |", "|---|---|---|"]
        md += [f"| {c} | {p}% | {n} |" for c, p, n in st["dialogue_share"]]
    if st["scenes_with"]:
        md += ["", "**Budget flags (number of scenes):** " +
               ", ".join(f"{k.upper() if k in ('vfx', 'sfx') else k} {v}" for k, v in st["scenes_with"].items())]
    return "\n".join(md)


def brief(sp: Screenplay, st: dict) -> str:
    """Everything Claude needs to write the coverage: instructions, numbers, the script text."""
    grade_rows = "\n".join(f"| {a} | | | | |" for a in GRADE_AREAS)
    template = REPORT_TEMPLATE.format(title=st["title"], pages=st["pages"], runtime=st["runtime_minutes"],
                                      grade_rows=grade_rows)
    script = "\n\n".join(f"{s.heading}\n{s.text}" for s in sp.scenes)
    return (
        "You are a senior story analyst writing coverage for a premium film/TV producer. Read the full "
        "script below and fill in the template. Be specific: cite scenes and moments. Judge it against "
        "produced work in its genre at streaming-premium level. Put a single X in each grade row. Keep it "
        "honest and useful: most scripts are a PASS. Use the numbers section as given.\n\n"
        "---- TEMPLATE ----\n" + template + "\n" + stats_markdown(st) +
        "\n\n---- SCRIPT ----\n" + script)


def run(script_path: str, out_dir: str, use_api: bool | None = None, model: str | None = None) -> dict[str, Path]:
    sp = load(script_path)
    st = stats(sp)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {"stats": out / "coverage_stats.md", "brief": out / "coverage_brief.md"}
    paths["stats"].write_text(stats_markdown(st), encoding="utf-8")
    b = brief(sp, st)
    paths["brief"].write_text(b, encoding="utf-8")
    if use_api is None:
        use_api = bool(os.environ.get("ANTHROPIC_API_KEY"))
    if use_api:
        import anthropic

        client = anthropic.Anthropic()
        msg = client.messages.create(
            model=model or os.environ.get("TOOLKIT_CLAUDE_MODEL", "claude-opus-5-5"),
            max_tokens=8000, messages=[{"role": "user", "content": b}])
        report = "".join(x.text for x in msg.content if getattr(x, "type", "") == "text")
        paths["report"] = out / "coverage.md"
        paths["report"].write_text(report, encoding="utf-8")
    return paths
