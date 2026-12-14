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
import re
from collections import Counter
from pathlib import Path

from .breakdown import break_down
from .screenplay import Screenplay, clean_character, format_eighths, load

GRADE_AREAS = ["Premise / concept", "Story / structure", "Characters", "Dialogue",
               "Pacing", "Tone / genre execution", "Marketability", "Producibility (budget fit)"]

RATINGS = ["Excellent", "Good", "Fair", "Poor"]
VERDICTS = ["PASS", "CONSIDER", "RECOMMEND"]
SECTIONS = ["Logline", "In short", "Synopsis", "Characters", "Comments", "Grades", "Verdict"]
NO_WRITER = "Not named on the script"

REPORT_TEMPLATE = """# Coverage: {title}

| | |
|---|---|
| **Title** | {title} |
| **Writer** | {writer} |
| **Format / length** | {pages} pages, about {runtime} minutes |
| **Genre** | |
| **Setting / period** | |
| **Budget** | LOW / MEDIUM / HIGH, then the two or three things that drive the cost |
| **Comparable titles** | Two or three produced films or series it would sit beside |
| **Verdict on the script** | PASS / CONSIDER / RECOMMEND |
| **Verdict on the writer** | PASS / CONSIDER / RECOMMEND |

## Logline
One sentence.

## In short
Three or four sentences a busy producer can read in place of the report: what it is, what
works, what does not, and the verdict.

## Synopsis
About one page, in present tense, covering the full story including the ending.

## Characters
The leads, one line each: who they are, what they want, and how they change (or fail to).

## Comments
Strengths, weaknesses and notes for the writer: premise, structure, characters,
dialogue, pacing, tone, the market, and producibility.

## Grades
| Area | Excellent | Good | Fair | Poor |
|---|---|---|---|---|
{grade_rows}

## Verdict
**Script:** PASS, CONSIDER or RECOMMEND, with two or three sentences on why.

**Writer:** PASS, CONSIDER or RECOMMEND (would you read this writer's next script?), with one sentence on why.
"""


def template(st: dict) -> str:
    grade_rows = "\n".join(f"| {a} | | | | |" for a in GRADE_AREAS)
    return REPORT_TEMPLATE.format(title=st["title"], writer=st.get("writer") or NO_WRITER, pages=st["pages"],
                                  runtime=st["runtime_minutes"], grade_rows=grade_rows)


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
        "writer": sp.writer,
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
    script = "\n\n".join(f"{s.heading}\n{s.text}" for s in sp.scenes)
    if script_first:
        return ("---- SCRIPT ----\n" + script + "\n\n---- YOUR TASK ----\n"
                "You are a senior story analyst writing coverage for a premium film/TV producer. Using the "
                "script above, fill in the template below. " + RULES + " Reply with the filled template only."
                "\n\n" + template(st) + "\n" + stats_markdown(st))
    return (
        "You are a senior story analyst writing coverage for a premium film/TV producer. Read the full "
        "script below and fill in the template. Judge it against produced work in its genre at "
        "streaming-premium level. " + RULES + " Use the numbers section as given.\n\n"
        "---- TEMPLATE ----\n" + template(st) + "\n" + stats_markdown(st) +
        "\n\n---- SCRIPT ----\n" + script)


# What every engine is told about filling the template in.
RULES = ("Be specific: cite scenes and moments, and quote a line where it proves a point. Keep every heading "
         "and every row of the template. Put a single X in each grade row. Name real, produced films or series "
         "as comparable titles. Judge the budget from what is on the page (locations, cast size, night "
         "work, stunts, effects), not from the genre. The two verdicts can differ: a script that is a PASS "
         "can come from a writer worth a CONSIDER. Keep it honest and useful: most scripts are a PASS.")

ANSWER = 3500   # the longest coverage report, in tokens
AGAIN = 150     # room kept in the free AI's memory for "your last answer left out ..."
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
    task = ("\n\n---- YOUR TASK ----\n"
            "You are a senior story analyst writing coverage for a premium film/TV producer. The notes above "
            "were made from the full script, part by part. Using them, fill in the template below. " + RULES +
            " Reply with the filled template only.\n\n" + template(st) + "\n" + stats_markdown(st))
    from .local_ai import tokens
    # Keep the last prompt within the limit: what is left after the answer and the task is shared by the notes.
    words = max(300, (limit - ANSWER - AGAIN - tokens(task) - 60 * len(notes)) * 3 // max(1, len(notes)))
    return ("---- NOTES ON THE WHOLE SCRIPT, IN ORDER ----\n" +
            "\n\n".join(f"[Part {n} of {len(notes)}]\n{x[:words]}" for n, x in enumerate(notes, 1)) + task)


# ---------------------------------------------------------------- the written report, checked
def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _plain(text: str) -> str:
    return re.sub(r"[*_`]+", "", text).strip()


def _area(name: str) -> str:
    """The grade area a table row is about ("" if none), however the row spells it:
    "Premise/Concept", "**Dialogue**" and "Producibility" all count."""
    def key(x: str) -> str:
        return re.sub(r"[^a-z]", "", x.lower())

    k = key(_plain(name))
    for a in GRADE_AREAS:
        if k and (k == key(a) or k == key(a.split("(")[0]) or k in [key(x) for x in a.split("(")[0].split("/")]):
            return a
    return ""


def parse(md: str) -> dict:
    """The parts of a written coverage report: the header rows, each section's text, the grade given
    to each area, and the two verdicts ("" where the report does not say)."""
    head: dict[str, str] = {}
    sections: dict[str, str] = {}
    current = None
    for line in md.splitlines():
        m = re.match(r"^#{2,3}\s+(.+?)\s*#*$", line)
        if m:
            current = _plain(m.group(1))
            sections[current] = ""
            continue
        if current is None:
            c = _cells(line) if line.strip().startswith("|") else []
            if len(c) == 2 and _plain(c[0]) and not set(c[0]) <= set("-: "):
                head[_plain(c[0])] = c[1]
        elif not re.fullmatch(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*", line):    # a rule between parts is not text
            sections[current] += line + "\n"
    sections = {k: v.strip() for k, v in sections.items()}
    grades: dict[str, str] = {}
    for line in sections.get("Grades", "").splitlines():
        c = _cells(line)
        if len(c) < 5 or not _area(c[0]):
            continue
        marks = [RATINGS[i] for i, x in enumerate(c[1:5]) if _plain(x)]
        named = [r for r in RATINGS if any(_plain(x).lower() == r.lower() for x in c[1:5])]
        grades[_area(c[0])] = named[0] if len(named) == 1 else marks[0] if len(marks) == 1 else ""

    def verdict(*places: str) -> str:
        for text in places:      # the first of the three words said, unless all three are there (not filled in)
            found = sorted((m.start(), v) for v in VERDICTS for m in [re.search(rf"\b{v}\b", text)] if m)
            if found and len(found) < len(VERDICTS):
                return found[0][1]
        return ""

    end = sections.get("Verdict", "")
    on_writer = re.search(r"\*{0,2}Writer:?\*{0,2}:?\s*(.*)", end)
    on_script = re.search(r"\*{0,2}Script:?\*{0,2}:?\s*(.*)", end)
    first = end.split("\n")[0] if end else ""
    return {"head": head, "sections": sections, "grades": grades,
            "script": verdict(head.get("Verdict on the script", ""), head.get("Reader's verdict", ""),
                              on_script.group(1) if on_script else "", first),
            "writer": verdict(head.get("Verdict on the writer", ""), on_writer.group(1) if on_writer else "")}


def finish(md: str, st: dict) -> tuple[str, list[str]]:
    """Tidy what the engine wrote and say what is missing from it.

    Removes a code fence or chatter around the report, fills in the writer from the title page,
    turns grades written as words into a single X, and adds the numbers if they were left off.
    The list names each part a reader would miss (empty when the report is complete)."""
    md = md.strip()
    fence = re.match(r"^```[a-z]*\n(.*?)\n```\s*$", md, re.S)
    if fence:
        md = fence.group(1).strip()
    start = re.search(r"^# ", md, re.M)
    if start and start.start() and "## " not in md[:start.start()]:
        md = md[start.start():]      # "Here is the coverage:" before the report
    writer = st.get("writer") or NO_WRITER
    md = re.sub(r"^(\|\s*\*{0,2}Writer\*{0,2}\s*\|)\s*(?:\(fill in\)|unknown|n/?a|not (?:named|stated|given|credited)[^|]*)?\s*\|",
                lambda m: f"{m.group(1)} {writer} |", md, count=1, flags=re.M | re.I)
    out = []
    for line in md.splitlines():      # "| Dialogue | | Good | | |" becomes an X in the right column
        c = _cells(line) if line.strip().startswith("|") else []
        if len(c) >= 5 and _area(c[0]):
            named = [r for r in RATINGS if any(_plain(x).lower() == r.lower() for x in c[1:5])]
            marks = [i for i, x in enumerate(c[1:5]) if _plain(x)]
            pick = RATINGS.index(named[0]) if len(named) == 1 else marks[0] if len(marks) == 1 else None
            if pick is not None:
                line = "| " + " | ".join([_area(c[0])] + ["X" if i == pick else "" for i in range(4)]) + " |"
        out.append(line)
    md = "\n".join(out).strip() + "\n"
    if "Script by the numbers" not in md:
        md += "\n---\n\n" + stats_markdown(st) + "\n"
    got = parse(md)
    missing = [f"the {name.lower()}" for name in ("Logline", "Synopsis", "Comments")
               if len(got["sections"].get(name, "")) < (20 if name == "Logline" else 200)
               or got["sections"][name].startswith(("One sentence.", "About one page", "Strengths, weaknesses and notes"))]
    ungraded = [a for a in GRADE_AREAS if not got["grades"].get(a)]
    if ungraded:
        missing.append("a grade for " + ", ".join(ungraded) if len(ungraded) < len(GRADE_AREAS) else "the grades")
    if not got["script"]:
        missing.append("the verdict (PASS, CONSIDER or RECOMMEND)")
    return md, missing


_CSS = """
body{font:16px/1.6 Georgia,'Times New Roman',serif;color:#1c1b22;margin:0;background:#f4f3f7}
main{max-width:860px;margin:0 auto;padding:44px 36px 56px;background:#fff;min-height:100vh}
h1,h2,h3,.label,.facts,.badge,table,footer,.note{font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif}
.label{font-size:12px;letter-spacing:.14em;text-transform:uppercase;color:#6b6878;margin:0}
h1{font-size:34px;line-height:1.15;margin:6px 0 2px} .by{color:#4a4756;margin:0 0 22px;font-size:17px}
h2{font-size:13px;letter-spacing:.12em;text-transform:uppercase;color:#6b6878;margin:38px 0 8px;
border-top:1px solid #e7e5ee;padding-top:18px}
.badges{display:flex;flex-wrap:wrap;gap:12px;margin:0 0 6px}
.badge{border-radius:10px;padding:10px 18px;min-width:150px}
.badge small{display:block;font-size:11px;letter-spacing:.1em;text-transform:uppercase;opacity:.75}
.badge b{font-size:22px;letter-spacing:.04em}
.PASS{background:#fde8e6;color:#9c2019} .CONSIDER{background:#fff1d6;color:#7a4a00} .RECOMMEND{background:#e3f6ea;color:#0f7a3d}
.none{background:#eeedf3;color:#4a4756}
.facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:14px 30px;margin:22px 0 0;
padding:18px 22px;background:#f7f6fa;border-radius:10px;font-size:15px;line-height:1.45}
.facts small{display:block;color:#6b6878;font-size:11px;text-transform:uppercase;letter-spacing:.08em}
.logline{font-size:22px;line-height:1.45;margin:0;font-style:italic}
table{border-collapse:collapse;width:100%;font-size:15px} th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e7e5ee}
th{font-size:11px;text-transform:uppercase;letter-spacing:.08em;color:#6b6878}
.grades td:nth-child(n+2),.grades th:nth-child(n+2){text-align:center;width:15%}
.dot{display:inline-block;width:14px;height:14px;border-radius:50%;border:1.5px solid #cfcbdc}
.dot.on{background:#1c1b22;border-color:#1c1b22}
.bar{display:inline-block;height:9px;border-radius:5px;background:#7c6cf0;vertical-align:middle;margin-right:8px}
.numbers li{margin:2px 0} .numbers{font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px}
.note{background:#fff4e0;padding:10px 14px;border-radius:8px;font-size:14px;margin:0 0 22px}
footer{margin-top:40px;color:#6b6878;font-size:13px;line-height:1.5}
@media print{body{background:#fff} main{padding:0;max-width:none} h2{break-after:avoid} .badge,.facts,.dot.on,.bar,.note{print-color-adjust:exact;-webkit-print-color-adjust:exact}}
"""


def _body(text: str) -> str:
    """A section's words as HTML."""
    from html import escape

    try:
        import markdown
        return markdown.markdown(text, extensions=["tables"])
    except ImportError:
        paragraphs = [escape(x).replace("\n", "<br>") for x in re.split(r"\n\s*\n", text) if x.strip()]
        return "".join("<p>" + re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", x) + "</p>" for x in paragraphs)


def report_html(md: str, st: dict, note: str = "") -> str:
    """The coverage as one page a producer can read on screen or print: the two verdicts at the top,
    the facts, the logline, each section, the grades as a chart and the script's numbers."""
    from datetime import date
    from html import escape as e

    got = parse(md)
    head, sections = got["head"], got["sections"]

    def badge(label: str, verdict: str) -> str:
        return f"<div class='badge {verdict or 'none'}'><small>{label}</small><b>{verdict or 'Not given'}</b></div>"

    def fact(*names: str) -> str:
        return next((_plain(head[n]) for n in names if _plain(head.get(n, ""))), "")

    facts = [("Format / length", fact("Format / length")), ("Genre", fact("Genre")),
             ("Setting / period", fact("Setting / period")), ("Budget", fact("Budget")),
             ("Comparable titles", fact("Comparable titles")),
             ("Read", date.today().strftime("%d %B %Y").lstrip("0"))]
    unfilled = ("LOW / MEDIUM / HIGH", "Two or three produced")
    facts = [(k, v) for k, v in facts if v and not v.startswith(unfilled)]
    writer = fact("Writer") or st.get("writer") or NO_WRITER
    parts = []
    if sections.get("Logline"):
        parts.append(f"<h2>Logline</h2><p class='logline'>{e(_plain(sections['Logline']))}</p>")
    for name in ("In short", "Synopsis", "Characters", "Comments"):
        if sections.get(name):
            parts.append(f"<h2>{name}</h2>{_body(sections[name])}")
    if got["grades"]:
        rows = "".join(
            f"<tr><td>{e(a)}</td>" + "".join(
                f"<td><span class='dot{' on' if got['grades'].get(a) == r else ''}' "
                f"title='{r if got['grades'].get(a) == r else ''}'></span></td>" for r in RATINGS) + "</tr>"
            for a in GRADE_AREAS)
        parts.append("<h2>Grades</h2><table class='grades'><tr><th>Area</th>"
                     + "".join(f"<th>{r}</th>" for r in RATINGS) + f"</tr>{rows}</table>")
    if sections.get("Verdict"):
        parts.append(f"<h2>Verdict</h2>{_body(sections['Verdict'])}")
    known = set(SECTIONS) | {k for k in sections if k.startswith("Script by the numbers")}
    for name, text in sections.items():      # anything else the reader wrote is kept
        if name not in known and text:
            parts.append(f"<h2>{e(name)}</h2>{_body(text)}")
    share = "".join(f"<tr><td>{e(c)}</td><td><span class='bar' style='width:{max(2, p * 2)}px'></span>{p}%</td>"
                    f"<td>{n}</td></tr>" for c, p, n in st["dialogue_share"][:12])
    more = len(st["dialogue_share"]) - 12
    flags = ", ".join(f"{k.upper() if k in ('vfx', 'sfx') else k} in {v} scene{'s' if v != 1 else ''}"
                      for k, v in st["scenes_with"].items())
    numbers = (f"<h2>The script by the numbers</h2><ul class='numbers'>"
               f"<li><b>{e(st['pages'])} pages</b>, roughly {st['runtime_minutes']} minutes on screen</li>"
               f"<li><b>{st['scenes']} scenes</b> across {st['locations']} location{'s' if st['locations'] != 1 else ''}</li>"
               f"<li>Interior {st['int_pct']}%, exterior {st['ext_pct']}%"
               + (f", both {st['both_pct']}%" if st["both_pct"] else "") + f"; night scenes {st['night_pct']}%</li>"
               f"<li><b>{st['speaking_roles']} speaking roles</b></li>"
               + (f"<li>Costly items: {e(flags)}</li>" if flags else "") + "</ul>"
               + (f"<table><tr><th>Character</th><th>Share of dialogue</th><th>Speeches</th></tr>{share}</table>"
                  + (f"<p class='numbers'>and {more} smaller part{'s' if more != 1 else ''}.</p>" if more > 0 else "")
                  if share else ""))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Coverage: {e(st['title'])}</title>
<style>{_CSS}</style></head><body><main>
{f"<p class='note'>{e(note)}</p>" if note else ""}
<p class="label">Script coverage</p>
<h1>{e(st['title'])}</h1><p class="by">Written by {e(writer)}</p>
<div class="badges">{badge("The script", got["script"])}{badge("The writer", got["writer"]) if got["writer"] else ""}</div>
<div class="facts">{"".join(f"<div><small>{e(k)}</small>{e(v)}</div>" for k, v in facts)}</div>
{"".join(parts)}
{numbers}
<footer>Coverage is one reader's judgement of this draft, written to help decide whether to pursue it.
The numbers are counted from the script itself. Prepared with Scriptline.</footer>
</main></body></html>
"""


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

        if claude_api.engine() == "local" and local_ai.tokens(b) + ANSWER + AGAIN > local_ai.context_limit():
            b = brief_from_notes(sp, st, claude_api.ask, local_ai.context_limit())
            paths["brief"].write_text(b, encoding="utf-8")
        report, missing = finish(claude_api.ask(b, model, answer=ANSWER), st)
        if missing:     # parts left out (a small model can run out of room or drop a heading): one more try
            again, still = finish(claude_api.ask(
                b + "\n\nYour last answer left out " + "; ".join(missing) + ". Write the whole report again "
                "with every heading and every row of the template filled in.", model, answer=ANSWER), st)
            if len(still) < len(missing):
                report, missing = again, still
        paths["report"] = out / "coverage.md"
        paths["report"].write_text(report, encoding="utf-8")
        paths["page"] = out / "coverage.html"
        paths["page"].write_text(report_html(report, st), encoding="utf-8")
    return paths


def render(report_path: str, script_path: str, out_path: str | None = None) -> dict[str, Path]:
    """Make the client's page from a coverage report written (or corrected) by hand."""
    st = stats(load(script_path))
    md, missing = finish(Path(report_path).read_text(encoding="utf-8"), st)
    page = Path(out_path) if out_path else Path(report_path).with_suffix(".html")
    page.write_text(report_html(md, st), encoding="utf-8")
    if missing:
        print("Still missing from the report: " + "; ".join(missing))
    return {"page": page}
