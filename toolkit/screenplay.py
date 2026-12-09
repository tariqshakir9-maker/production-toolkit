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
NIGHT_TIMES = {"NIGHT", "EVENING", "MIDNIGHT"}
DAWN_TIMES = {"DAWN", "SUNRISE", "FIRST LIGHT"}
DUSK_TIMES = {"DUSK", "SUNSET", "MAGIC HOUR", "TWILIGHT"}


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
    day_night: str = ""  # DAY, NIGHT, DAWN or DUSK after resolving CONTINUOUS/LATER
    label: str = ""      # scene number as printed in the script (e.g. "12A"); defaults to the count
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
        elif any(n in t for n in DAWN_TIMES):
            s.day_night = "DAWN"
        elif any(n in t for n in DUSK_TIMES):
            s.day_night = "DUSK"
        elif any(n in t for n in NIGHT_TIMES):
            s.day_night = "NIGHT"
        else:
            s.day_night = "DAY"
        last = s.day_night


def _new_scene(number: int, heading: str, label: str | None = None) -> Scene:
    m = re.search(r"#([^#]+)#\s*$", heading)
    if m and not label:
        label = m.group(1).strip()
    clean = re.sub(r"\s*#[^#]*#\s*$", "", heading).strip().lstrip(".").strip()
    ie, loc, time = split_heading(clean)
    return Scene(number=number, heading=clean.upper(), int_ext=ie, location=loc, time=time,
                 label=label or str(number))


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
            num = getattr(p, "scene_number", None)
            current = _new_scene(len(scenes) + 1, str(p.line), str(num) if num else None)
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
        if para.find(".//Paragraph") is not None:
            continue  # wrapper (e.g. DualDialogue); its inner paragraphs are read on their own
        kind = para.get("Type", "")
        text = "".join(t.text or "" for t in para.iter("Text")).strip()
        if not text:
            continue
        if kind == "Scene Heading":
            current = _new_scene(len(scenes) + 1, text, para.get("Number"))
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
    """Rebuild Fountain from a screenplay PDF using each line's indentation.

    Standard screenplay layout puts action at the left margin, dialogue about
    10 characters in, parentheticals a little further, character names about
    22 in, and transitions on the right. pypdf's layout mode keeps that
    spacing, so each line can be classified reliably. Side-by-side (dual)
    dialogue in a PDF is read as two separate speeches.
    """
    from collections import Counter
    from pypdf import PdfReader

    out: list[str] = []
    for page in PdfReader(str(path)).pages:
        raw = (page.extract_text(extraction_mode="layout") or "").splitlines()
        lines = [ln.rstrip() for ln in raw]
        indents = Counter(len(ln) - len(ln.lstrip()) for ln in lines
                          if ln.strip() and not ln.strip().isupper() and not HEADING_RE.match(ln.strip()))
        if not indents:
            continue
        margin = indents.most_common(1)[0][0]
        kind = ""            # kind of the paragraph being built: action / dialogue
        dual: dict | None = None  # side-by-side dialogue being collected

        def flush_dual() -> None:
            nonlocal dual
            if dual:
                out.extend(["", dual["cues"][0], " ".join(dual["left"]), "",
                            dual["cues"][1] + " ^", " ".join(dual["right"]), ""])
                dual = None

        for ln in lines:
            text = ln.strip()
            if not text:
                flush_dual()
                out.append("")
                kind = ""
                continue
            if re.fullmatch(r"\d+\.?", text) or text in ("(MORE)", "(CONTINUED)", "CONTINUED:"):
                continue
            # Scene numbers printed beside headings: "12   INT. HOUSE - DAY   12"
            m = re.match(r"^(\d+[A-Z]?)\s{2,}(.+?)(?:\s{2,}\1)?$", text)
            if m and HEADING_RE.match(m.group(2)):
                out += ["", f"{m.group(2).strip()} #{m.group(1)}#", ""]
                kind = ""
                continue
            if HEADING_RE.match(text):
                out += ["", text, ""]
                kind = ""
                continue
            offset = (len(ln) - len(ln.lstrip())) - margin
            letters = re.sub(r"[^A-Za-z]", "", re.sub(r"\(.*?\)", "", text))
            if dual is not None:
                col = dual["col"]
                left, right = ln[:col].strip(), ln[col:].strip()
                if left:
                    dual["left"].append(left)
                if right:
                    dual["right"].append(right)
                continue
            if offset >= 30 and text.isupper() and not re.search(r"\s{3,}", text):  # transition (right side)
                out += ["", "> " + text, ""]
                kind = ""
            elif letters and letters.isupper() and not text.startswith("(") and (
                    offset >= 15 or (offset >= 8 and re.search(r"\S\s{3,}\S", text))):
                cue = re.sub(r"\s*\(CONT'D\)", "", text)
                two = re.match(r"^(.+?)\s{3,}(.+)$", cue)
                if two:  # dual dialogue: two cues side by side
                    col = ln.index(two.group(2), ln.index(two.group(1)) + len(two.group(1)))
                    dual = {"cues": [two.group(1), two.group(2)], "col": col - 12, "left": [], "right": []}
                else:
                    out += ["", cue]
                    kind = "dialogue"
            elif kind == "dialogue" or offset >= 5:
                if text.startswith("(") or (out and out[-1].startswith("(") and out[-1].endswith(")")) \
                        or _is_cue(out[-1] if out else ""):
                    out.append(text)  # parenthetical, or first line after cue/parenthetical
                else:
                    out[-1] += " " + text  # wrapped dialogue line
                kind = "dialogue"
            elif kind == "action" and out and out[-1]:
                out[-1] += " " + text  # wrapped action line joins its paragraph
            else:
                out.append(text)
                kind = "action"
        flush_dual()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


def _is_cue(line: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", re.sub(r"\(.*?\)", "", line))
    return bool(letters) and letters.isupper() and not HEADING_RE.match(line) and len(line) < 45


def load(path: str | Path) -> Screenplay:
    path = Path(path)
    title = path.stem.replace("_", " ").title()
    suffix = path.suffix.lower()
    if suffix == ".fdx":
        sp = parse_fdx(path.read_text(encoding="utf-8"), title)
    elif suffix == ".pdf":
        sp = parse_fountain(pdf_to_fountain_text(path), title)
    else:
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")  # older Windows text files
        sp = parse_fountain(text, title)
    if not sp.scenes:
        raise ValueError(f"no scene headings (INT. / EXT.) found in {path.name}; is this a screenplay?")
    return sp
