"""Read a screenplay (Fountain, plain text, Final Draft .fdx or PDF) into scenes.

Fountain parsing uses the open-source `screenplain` library. Final Draft files
are XML and read with the standard library. PDFs are turned into text with
`pypdf` and then read as Fountain, which works for most normally formatted
scripts because scene headings and character names are in capitals.
"""
from __future__ import annotations

import io
import math
import re
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

LINES_PER_PAGE = 56  # standard screenplay page, Courier 12pt
ACTION_WIDTH = 61
DIALOGUE_WIDTH = 35

HEADING_RE = re.compile(
    r"^(?P<ie>INT\.?/EXT\.?|EXT\.?/INT\.?|I/E\.?|INT\.?|EXT\.?|EST\.?)\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
TIMES = ["NIGHT", "DAY", "DAWN", "DUSK", "MORNING", "EVENING", "AFTERNOON",
         "SUNSET", "SUNRISE", "MAGIC HOUR", "CONTINUOUS", "LATER", "MOMENTS LATER",
         "SAME", "SAME TIME"]
# Times that don't say day or night: the scene inherits it from the scene before.
INHERIT_TIMES = {"CONTINUOUS", "LATER", "MOMENTS LATER", "SAME", "SAME TIME"}
NIGHT_TIMES = {"NIGHT", "DUSK", "EVENING", "SUNSET"}


@dataclass
class Element:
    kind: str  # "action" | "dialogue" | "transition"
    text: str
    character: str | None = None
    parenthetical: str | None = None


@dataclass
class Scene:
    number: int
    heading: str
    int_ext: str = ""
    location: str = ""
    time: str = ""
    day_night: str = ""  # DAY or NIGHT after resolving CONTINUOUS/LATER
    elements: list[Element] = field(default_factory=list)

    @property
    def text(self) -> str:
        out = []
        for e in self.elements:
            if e.kind == "dialogue":
                out.append(f"{e.character}: {e.text}")
            else:
                out.append(e.text)
        return "\n".join(out)

    @property
    def action_text(self) -> str:
        return "\n".join(e.text for e in self.elements if e.kind == "action")

    @property
    def speaking_characters(self) -> list[str]:
        seen: list[str] = []
        for e in self.elements:
            if e.kind == "dialogue" and e.character:
                name = clean_character(e.character)
                if name and name not in seen:
                    seen.append(name)
        return seen

    def estimated_lines(self) -> int:
        n = 2  # heading + blank
        for e in self.elements:
            if e.kind == "dialogue":
                n += 1 + (1 if e.parenthetical else 0)
                n += len(textwrap.wrap(e.text, DIALOGUE_WIDTH)) or 1
            else:
                n += len(textwrap.wrap(e.text, ACTION_WIDTH)) or 1
            n += 1  # blank line after each element
        return n

    @property
    def eighths(self) -> int:
        """Page length in eighths of a page (how ADs measure scenes). Minimum 1/8."""
        return max(1, math.ceil(self.estimated_lines() / LINES_PER_PAGE * 8))


@dataclass
class Screenplay:
    title: str
    scenes: list[Scene]

    @property
    def total_eighths(self) -> int:
        return sum(s.eighths for s in self.scenes)


def clean_character(name: str) -> str:
    name = re.sub(r"\(.*?\)", "", name)  # drop (V.O.), (O.S.), (CONT'D)
    name = name.replace("^", "").strip().upper()
    return name


def format_eighths(eighths: int) -> str:
    pages, rest = divmod(eighths, 8)
    if pages and rest:
        return f"{pages} {rest}/8"
    if pages:
        return str(pages)
    return f"{rest}/8"


def split_heading(heading: str) -> tuple[str, str, str]:
    h = heading.strip().lstrip(".").strip()
    h = re.sub(r"\s*#.*#\s*$", "", h)  # Fountain scene numbers
    m = HEADING_RE.match(h)
    if not m:
        return "", h.upper(), ""
    ie = m.group("ie").upper().rstrip(".")
    ie = {"I/E": "INT/EXT", "INT./EXT": "INT/EXT", "EXT./INT": "INT/EXT"}.get(ie, ie)
    ie = ie.replace(".", "")
    rest = m.group("rest").strip().upper()
    time = ""
    parts = re.split(r"\s+[-–—]\s+", rest)
    if len(parts) > 1 and any(t in parts[-1] for t in TIMES):
        time = parts[-1].strip()
        location = " - ".join(parts[:-1]).strip()
    else:
        location = rest
    return ie, location, time


def _resolve_day_night(scenes: list[Scene]) -> None:
    last = "DAY"
    for s in scenes:
        t = s.time.upper()
        if not t or t in INHERIT_TIMES:
            s.day_night = last
        elif any(n in t for n in NIGHT_TIMES):
            s.day_night = "NIGHT"
        else:
            s.day_night = "DAY"
        last = s.day_night


def _new_scene(number: int, heading: str) -> Scene:
    ie, loc, time = split_heading(heading)
    return Scene(number=number, heading=heading.strip().upper(), int_ext=ie, location=loc, time=time)


# ---------------------------------------------------------------- Fountain
def parse_fountain(text: str, title: str = "Untitled") -> Screenplay:
    from screenplain.parsers import fountain
    from screenplain import types as t

    sp = fountain.parse(io.StringIO(text))
    tp = getattr(sp, "title_page", None) or {}
    if tp.get("Title"):
        title = " ".join(str(x) for x in tp["Title"])
    scenes: list[Scene] = []
    current: Scene | None = None
    for p in sp.paragraphs:
        if isinstance(p, t.Slug):
            current = _new_scene(len(scenes) + 1, str(p.line))
            scenes.append(current)
            continue
        if current is None:
            continue
        if isinstance(p, t.Action):
            current.elements.append(Element("action", " ".join(str(line) for line in p.lines)))
        elif isinstance(p, (t.Dialog, t.DualDialog)):
            dialogs = [p.left, p.right] if isinstance(p, t.DualDialog) else [p]
            for d in dialogs:
                spoken, paren = [], []
                for is_paren, line in d.blocks:
                    (paren if is_paren else spoken).append(str(line))
                current.elements.append(Element(
                    "dialogue", " ".join(spoken), character=str(d.character),
                    parenthetical=" ".join(paren) or None))
        elif isinstance(p, t.Transition):
            current.elements.append(Element("transition", str(p.line)))
    _resolve_day_night(scenes)
    return Screenplay(title=str(title), scenes=scenes)


# ---------------------------------------------------------------- Final Draft
def parse_fdx(data: str, title: str = "Untitled") -> Screenplay:
    root = ET.fromstring(data)
    scenes: list[Scene] = []
    current: Scene | None = None
    pending_char: str | None = None
    pending_paren: str | None = None
    for para in root.iter("Paragraph"):
        kind = para.get("Type", "")
        text = "".join(t.text or "" for t in para.iter("Text")).strip()
        if not text:
            continue
        if kind == "Scene Heading":
            current = _new_scene(len(scenes) + 1, text)
            scenes.append(current)
        elif current is None:
            continue
        elif kind == "Character":
            pending_char, pending_paren = text, None
        elif kind == "Parenthetical":
            pending_paren = text
        elif kind == "Dialogue":
            current.elements.append(Element("dialogue", text, character=pending_char,
                                            parenthetical=pending_paren))
            pending_paren = None
        elif kind == "Transition":
            current.elements.append(Element("transition", text))
        else:
            current.elements.append(Element("action", text))
    _resolve_day_night(scenes)
    return Screenplay(title=title, scenes=scenes)


# ---------------------------------------------------------------- PDF
def pdf_to_fountain_text(path: Path) -> str:
    from pypdf import PdfReader

    lines: list[str] = []
    for page in PdfReader(str(path)).pages:
        for raw in (page.extract_text() or "").splitlines():
            line = raw.strip()
            if re.fullmatch(r"\d+\.?", line):  # page numbers
                continue
            # Scene numbers printed beside headings: "12 INT. HOUSE - DAY 12"
            line = re.sub(r"^\d+[A-Z]?\s+(?=(INT|EXT|I/E)\b)", "", line)
            line = re.sub(r"(?<=\S)\s+\d+[A-Z]?$", "", line) if HEADING_RE.match(line) else line
            # Fountain needs blank lines around headings and character cues
            if HEADING_RE.match(line) or (line.isupper() and len(line) < 40 and not line.endswith(".")):
                lines.append("")
            lines.append(line)
    return "\n".join(lines)


def load(path: str | Path) -> Screenplay:
    path = Path(path)
    title = path.stem.replace("_", " ").title()
    suffix = path.suffix.lower()
    if suffix == ".fdx":
        return parse_fdx(path.read_text(encoding="utf-8"), title)
    if suffix == ".pdf":
        return parse_fountain(pdf_to_fountain_text(path), title)
    return parse_fountain(path.read_text(encoding="utf-8"), title)
