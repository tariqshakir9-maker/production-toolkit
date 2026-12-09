"""Script breakdown: turn a screenplay into breakdown sheets, a stripboard and
a draft shooting schedule.

The automatic pass is a strong first draft. It follows the conventions ADs use:
characters, props and effects introduced in CAPITALS, scene headings give
INT/EXT, location and time of day, and page length is measured in eighths.
Keyword lists flag stunts, VFX, effects, makeup, wardrobe, vehicles, animals
and weapons. Claude then reviews `breakdown.json`, fixes anything wrong, and
re-renders the reports with `render-breakdown`.
"""
from __future__ import annotations

import csv
import html
import json
import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .screenplay import Screenplay, clean_character, format_eighths, load

# Industry breakdown colours (used on the HTML sheets)
CATEGORIES = OrderedDict([
    ("cast", ("Cast", "#d7263d")),
    ("background", ("Background / extras", "#2e9e4f")),
    ("stunts", ("Stunts", "#f08a24")),
    ("props", ("Props", "#7a4cc2")),
    ("wardrobe", ("Wardrobe", "#555555")),
    ("makeup", ("Makeup / hair", "#e0559b")),
    ("sfx", ("Special effects (on set)", "#2a6fdb")),
    ("vfx", ("Visual effects", "#109c9c")),
    ("vehicles", ("Vehicles", "#c2a700")),
    ("animals", ("Animals", "#8a5a2b")),
    ("weapons", ("Weapons", "#8b0000")),
    ("sound", ("Sound / music", "#6b7280")),
    ("notes", ("Notes", "#999999")),
])

KEYWORDS = {
    "stunts": r"fight|fights|punch\w*|kick\w*|leap\w*|jump\w*|falls? (?:down|to|off|over|from|through)|tumbl\w*|crash\w*|drags?|tackl\w*|"
              r"thrown?|throws|struggl\w*|chase\w*|smash\w*|stunt|collaps\w*|wrestl\w*|stab\w*|strangl\w*|hang(s|ing)",
    "vfx": r"vfx|cgi|green ?screen|blue ?screen|digital\w*|morph\w*|transform\w*|disintegrat\w*|hologram\w*|"
           r"pulse|pulses|pulsing|teleport\w*|levitat\w*|glow\w*|invisible",
    "sfx": r"rain\w*|snow\w*|smoke|fog\w*|mist|fire|flames?|explo\w*|wind|storm|sparks?|breakaway|"
           r"squib\w*|steam|lightning|\(\w+ fx\)|\bsfx\b|\bfx\b",
    "makeup": r"blood\w*|bleed\w*|wound\w*|scar\w*|bruis\w*|sweat\w*|tears|pale|gaunt|aged|prosthetic\w*|"
              r"tattoo\w*|cut lip|black eye|dirt-?streaked|wig|beard|vulture eye",
    "wardrobe": r"coats?|greatcoats?|dress\w*|suits?|uniforms?|costumes?|hats?|gloves?|boots|cloaks?|robes?|"
                r"jackets?|shirts?|nightgown|nightshirt|scarf|tuxedo|gown|period clothes|18\d0s|19\d0s",
    "vehicles": r"cars?|trucks?|vans?|taxi|bus|motorcycles?|bikes?|carriages?|wagons?|boats?|helicopters?|planes?|"
                r"police cruiser|ambulance|train",
    "animals": r"dogs?|cats?|horses?|birds?|crows?|ravens?|rats?|snakes?|beetles?|insects?|cattle|cows?",
    "weapons": r"guns?|pistols?|rifles?|revolvers?|shotguns?|knife|knives|swords?|daggers?|axe|crowbar|"
               r"bat|blade|razor",
    "sound": r"heartbeat|knock\w*|creak\w*|tick\w*|shriek\w*|scream\w*|bang\w*|music|song|sings?|"
             r"playback|radio|phone rings|ring\w*|v\.o\.|o\.s\.",
}
KEYWORD_RE = {k: re.compile(rf"\b(?:{v})\b", re.IGNORECASE) for k, v in KEYWORDS.items()}
NEGATION_RE = re.compile(r"\b(no|not|without|never)\s+(a\s+)?$", re.IGNORECASE)

EXTRAS_WORDS = re.compile(
    r"\b(CROWD|EXTRAS|PEOPLE|GUESTS|SOLDIERS|OFFICERS|COPS|PATRONS|DINERS|PASSERS-?BY|PEDESTRIANS|"
    r"WORKERS|STUDENTS|NURSES|DOCTORS|GUARDS|SERVANTS|VILLAGERS|MOURNERS|DANCERS|AUDIENCE|BYSTANDERS|"
    r"COMMUTERS|TOURISTS|CUSTOMERS|STAFF|WAITERS|PASSENGERS|MEN|WOMEN|CHILDREN|KIDS)\b")
NUMBER_WORDS = r"(?:two|three|four|five|six|seven|eight|nine|ten|dozens? of|several|many|a few|\d+)"
TRANSITION_RE = re.compile(r"^\s*(SMASH CUT|CUT|FADE|DISSOLVE|MATCH CUT|JUMP CUT)\b.*(TO|OUT|IN)\b", re.I)
SOUND_CAPS = {"KNOCK", "BANG", "CRASH", "SMASH", "THUD", "CREAK", "RING", "BOOM", "SLAM", "BEEP", "CLICK"}
CAPS_RE = re.compile(r"\b([A-Z][A-Z0-9'#\-]+(?:\s+[A-Z][A-Z0-9'#\-]+)*)\b")
NOT_ELEMENTS = {"I", "A", "OK", "TV", "V.O", "O.S", "CONT'D", "INT", "EXT", "CUT", "FADE", "SMASH CUT",
                "BLACK", "LATER", "CONTINUOUS", "THE", "VFX", "SFX", "FX", "POV", "CU", "ECU", "MCU", "WS"}


@dataclass
class SceneBreakdown:
    number: int
    heading: str
    int_ext: str
    location: str
    time: str
    day_night: str
    eighths: int
    synopsis: str
    elements: dict[str, list[str]] = field(default_factory=dict)
    flags: list[str] = field(default_factory=list)  # sentences that triggered a keyword, for review

    @property
    def length(self) -> str:
        return format_eighths(self.eighths)


def _first_sentence(text: str, limit: int = 110) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    s = m.group(1) if m else text
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _add(d: dict[str, list[str]], cat: str, item: str) -> None:
    item = re.sub(r"\s+", " ", item).strip(" .,;:")
    if not item:
        return
    lst = d.setdefault(cat, [])
    if item.lower() not in (x.lower() for x in lst):
        lst.append(item)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def break_down(sp: Screenplay) -> list[SceneBreakdown]:
    # Every name that ever speaks is cast.
    all_cast: set[str] = set()
    for sc in sp.scenes:
        all_cast.update(sc.speaking_characters)
    cast_first_words = {c.split()[0] for c in all_cast}

    out: list[SceneBreakdown] = []
    for sc in sp.scenes:
        els: dict[str, list[str]] = {}
        flags: list[str] = []
        for c in sc.speaking_characters:
            _add(els, "cast", c)
        action = "\n".join(x for x in sc.action_text.splitlines() if not TRANSITION_RE.search(x))

        # Known cast mentioned by name in action lines ("The Narrator freezes").
        for c in sorted(all_cast):
            base = re.sub(r"\s*#\d+$", "", c)
            if re.search(rf"\b{re.escape(base)}\b", action, re.IGNORECASE) and c not in els.get("cast", []):
                if "#" not in c:
                    _add(els, "cast", c)

        # Capitalised words in action lines: by convention these are new
        # characters, extras, props or sounds the AD needs to know about.
        for m in CAPS_RE.finditer(action):
            phrase = m.group(1).strip("-'")
            if phrase in NOT_ELEMENTS or len(phrase) < 2 or TRANSITION_RE.search(phrase):
                continue
            name = clean_character(phrase)
            if name in all_cast:
                _add(els, "cast", name)
            elif EXTRAS_WORDS.search(phrase):
                count = re.search(NUMBER_WORDS + r"\s+$", action[max(0, m.start() - 20): m.start()], re.I)
                _add(els, "background", (count.group(0).strip().title() + " " if count else "") + phrase.title())
            elif phrase.split()[0] in SOUND_CAPS:
                _add(els, "sound", phrase.title())
            else:
                _add(els, "props", phrase.title())

        # Keyword scan, sentence by sentence, with the sentence kept as a review flag.
        for sentence in _sentences(action):
            for cat, rx in KEYWORD_RE.items():
                for km in rx.finditer(sentence):
                    if NEGATION_RE.search(sentence[: km.start()]):
                        continue
                    word = km.group(0)
                    if cat in ("weapons", "vehicles", "animals", "wardrobe") :
                        _add(els, cat, word.lower())
                    else:
                        flag = f"[{CATEGORIES[cat][0]}] {sentence}"
                        if flag not in flags:
                            flags.append(flag)
                        _add(els, cat, _first_sentence(sentence, 70))
        # Off-screen voices need sound/ADR attention
        for e in sc.elements:
            if e.kind == "dialogue" and e.character and re.search(r"\((V\.O\.|O\.S\.|O\.C\.)\)", e.character):
                _add(els, "sound", f"{clean_character(e.character)} voice-over / off-screen")

        # A prop that is also listed as a weapon stays a weapon only.
        if "weapons" in els and "props" in els:
            weapons = {w.lower() for w in els["weapons"]}
            els["props"] = [p for p in els["props"] if p.lower() not in weapons]
        els = {k: v for k, v in els.items() if v}

        out.append(SceneBreakdown(
            number=sc.number, heading=sc.heading, int_ext=sc.int_ext, location=sc.location,
            time=sc.time, day_night=sc.day_night, eighths=sc.eighths,
            synopsis=_first_sentence(action or sc.text), elements=els, flags=flags))
    return out


# ---------------------------------------------------------------- schedule
def draft_schedule(scenes: list[SceneBreakdown], max_eighths_per_day: int = 40) -> list[list[SceneBreakdown]]:
    """Group scenes into shoot days.

    Same location shoots together (fewer company moves), interiors before
    exteriors, day work before night work, and no day goes over the page
    limit (default 5 pages). This is a first draft for the 1st AD to adjust
    for actor availability, turnaround and location access.
    """
    order = {"DAY": 0, "NIGHT": 1}
    groups: OrderedDict[str, list[SceneBreakdown]] = OrderedDict()
    for s in scenes:
        groups.setdefault(s.location.split(" - ")[0], []).append(s)
    ordered: list[SceneBreakdown] = []
    for loc_scenes in sorted(groups.values(), key=lambda g: -sum(x.eighths for x in g)):
        ordered += sorted(loc_scenes, key=lambda x: (order.get(x.day_night, 0), x.int_ext != "INT", x.number))
    days: list[list[SceneBreakdown]] = [[]]
    total = 0
    for s in ordered:
        if days[-1] and (total + s.eighths > max_eighths_per_day or
                         (days[-1][-1].day_night != s.day_night and total >= max_eighths_per_day // 2)):
            days.append([])
            total = 0
        days[-1].append(s)
        total += s.eighths
    return [d for d in days if d]


# ---------------------------------------------------------------- outputs
STRIP_COLOURS = {("INT", "DAY"): "#ffffff", ("EXT", "DAY"): "#fff27a",
                 ("INT", "NIGHT"): "#9ec5ff", ("EXT", "NIGHT"): "#9be3a5"}


def to_json(title: str, scenes: list[SceneBreakdown]) -> dict:
    return {"title": title, "scenes": [asdict(s) for s in scenes]}


def from_json(data: dict) -> tuple[str, list[SceneBreakdown]]:
    return data["title"], [SceneBreakdown(**s) for s in data["scenes"]]


def write_csv(scenes: list[SceneBreakdown], path: Path) -> None:
    cats = list(CATEGORIES)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Scene", "INT/EXT", "Location", "Day/Night", "Pages", "Synopsis"] +
                   [CATEGORIES[c][0] for c in cats])
        for s in scenes:
            w.writerow([s.number, s.int_ext, s.location, s.day_night, s.length, s.synopsis] +
                       ["; ".join(s.elements.get(c, [])) for c in cats])


def write_schedule_csv(days: list[list[SceneBreakdown]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Shoot day", "Scene", "INT/EXT", "Location", "Day/Night", "Pages", "Cast", "Synopsis"])
        for i, day in enumerate(days, 1):
            for s in day:
                w.writerow([i, s.number, s.int_ext, s.location, s.day_night, s.length,
                            ", ".join(s.elements.get("cast", [])), s.synopsis])


def write_markdown(title: str, scenes: list[SceneBreakdown], days, path: Path) -> None:
    lines = [f"# Breakdown: {title}", "",
             f"{len(scenes)} scenes, {format_eighths(sum(s.eighths for s in scenes))} pages, "
             f"{len(days)} draft shoot day(s).", ""]
    for s in scenes:
        lines += [f"## Scene {s.number}: {s.heading}", "",
                  f"**{s.int_ext} / {s.day_night} / {s.length} pages.** {s.synopsis}", ""]
        for c, (label, _) in CATEGORIES.items():
            if s.elements.get(c):
                lines.append(f"- **{label}:** {'; '.join(s.elements[c])}")
        if s.flags:
            lines += ["", "<details><summary>Lines to double-check</summary>", ""]
            lines += [f"- {f}" for f in s.flags] + ["", "</details>"]
        lines.append("")
    lines += ["# Draft shooting schedule", ""]
    for i, day in enumerate(days, 1):
        lines.append(f"**Day {i}** ({format_eighths(sum(s.eighths for s in day))} pages)")
        for s in day:
            lines.append(f"- Sc {s.number}: {s.int_ext} {s.location}, {s.day_night}, {s.length}. "
                         f"Cast: {', '.join(s.elements.get('cast', [])) or 'none'}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_html(title: str, scenes: list[SceneBreakdown], days, path: Path) -> None:
    e = html.escape
    cast_ids: dict[str, int] = {}
    for s in scenes:
        for c in s.elements.get("cast", []):
            cast_ids.setdefault(c, len(cast_ids) + 1)
    strips = []
    for i, day in enumerate(days, 1):
        for s in day:
            colour = STRIP_COLOURS.get((s.int_ext if s.int_ext in ("INT", "EXT") else "INT", s.day_night), "#fff")
            ids = ", ".join(str(cast_ids[c]) for c in s.elements.get("cast", []))
            strips.append(f'<tr style="background:{colour}"><td>{s.number}</td><td>{e(s.int_ext)}</td>'
                          f'<td>{e(s.location)}</td><td>{e(s.day_night)}</td><td>{s.length}</td>'
                          f'<td>{ids}</td><td>{e(s.synopsis)}</td></tr>')
        strips.append(f'<tr class="dayend"><td colspan="7">END OF DAY {i} — '
                      f'{format_eighths(sum(s.eighths for s in day))} pages</td></tr>')
    sheets = []
    for s in scenes:
        cells = "".join(
            f'<div class="cat" style="border-top:4px solid {colour}"><h4>{e(label)}</h4>'
            f'<ul>{"".join(f"<li>{e(x)}</li>" for x in s.elements.get(c, []))}</ul></div>'
            for c, (label, colour) in CATEGORIES.items() if s.elements.get(c))
        flags = "".join(f"<li>{e(f)}</li>" for f in s.flags)
        sheets.append(f'<section class="sheet"><h3>Scene {s.number} · {e(s.heading)}</h3>'
                      f'<p><b>{e(s.int_ext)} · {e(s.day_night)} · {s.length} pages</b> — {e(s.synopsis)}</p>'
                      f'<div class="grid">{cells}</div>'
                      + (f'<details><summary>Lines to double-check</summary><ul>{flags}</ul></details>' if flags else "")
                      + '</section>')
    cast_list = "".join(f"<li>{n}. {e(c)}</li>" for c, n in cast_ids.items())
    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Breakdown: {e(title)}</title>
<style>
body{{font:15px/1.5 system-ui,sans-serif;margin:0;padding:24px;color:#111;background:#f6f6f4}}
h1{{margin:0 0 4px}} h2{{margin-top:36px}} table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #bbb;padding:6px 8px;text-align:left;vertical-align:top}}
tr.dayend td{{background:#111;color:#fff;font-weight:700;letter-spacing:.04em}}
.sheet{{background:#fff;border:1px solid #ddd;padding:16px 20px;margin:16px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:10px}}
.cat{{background:#fafafa;padding:8px 10px}} .cat h4{{margin:0 0 4px;font-size:13px;text-transform:uppercase}}
.cat ul{{margin:0;padding-left:18px}} details{{margin-top:10px;color:#555}}
.legend span{{display:inline-block;padding:2px 8px;margin:2px;border:1px solid #bbb}}
</style></head><body>
<h1>Breakdown: {e(title)}</h1>
<p>{len(scenes)} scenes · {format_eighths(sum(s.eighths for s in scenes))} pages · {len(days)} draft shoot day(s)</p>
<h2>Stripboard (draft schedule)</h2>
<p class="legend"><span style="background:#fff">INT DAY</span><span style="background:#fff27a">EXT DAY</span>
<span style="background:#9ec5ff">INT NIGHT</span><span style="background:#9be3a5">EXT NIGHT</span></p>
<table><tr><th>Sc</th><th>I/E</th><th>Location</th><th>D/N</th><th>Pages</th><th>Cast #</th><th>Synopsis</th></tr>
{''.join(strips)}</table>
<h3>Cast IDs</h3><ul>{cast_list}</ul>
<h2>Breakdown sheets</h2>{''.join(sheets)}
</body></html>"""
    path.write_text(doc, encoding="utf-8")


def render(title: str, scenes: list[SceneBreakdown], out_dir: Path, max_pages_per_day: float = 5) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    days = draft_schedule(scenes, int(max_pages_per_day * 8))
    paths = {
        "json": out_dir / "breakdown.json",
        "csv": out_dir / "breakdown.csv",
        "schedule": out_dir / "schedule.csv",
        "markdown": out_dir / "breakdown.md",
        "html": out_dir / "breakdown.html",
    }
    paths["json"].write_text(json.dumps(to_json(title, scenes), indent=2), encoding="utf-8")
    write_csv(scenes, paths["csv"])
    write_schedule_csv(days, paths["schedule"])
    write_markdown(title, scenes, days, paths["markdown"])
    write_html(title, scenes, days, paths["html"])
    return paths


def run(script_path: str, out_dir: str, max_pages_per_day: float = 5) -> dict[str, Path]:
    sp = load(script_path)
    return render(sp.title, break_down(sp), Path(out_dir), max_pages_per_day)


def rerender(json_path: str, out_dir: str | None = None, max_pages_per_day: float = 5) -> dict[str, Path]:
    p = Path(json_path)
    title, scenes = from_json(json.loads(p.read_text(encoding="utf-8")))
    return render(title, scenes, Path(out_dir) if out_dir else p.parent, max_pages_per_day)
