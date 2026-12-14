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
    r"^(?P<ie>(?:INT|EXT)\.?\s*/\s*\.?(?:INT|EXT)\.?|I/E\.?|INT\.?|EXT\.?|EST\.?)\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
TIMES = ["NIGHT", "DAY", "DAWN", "DUSK", "MORNING", "EVENING", "AFTERNOON",
         "SUNSET", "SUNRISE", "MAGIC HOUR", "CONTINUOUS", "LATER", "MOMENTS LATER",
         "SAME", "SAME TIME", "MIDNIGHT", "NOON", "TWILIGHT", "FIRST LIGHT"]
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
    story_day: str = ""  # story day from UK-style headings, e.g. "DAY 1" or "NIGHT 2"
    measured_eighths: int | None = None  # real length measured on a PDF's pages, when known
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
        if self.measured_eighths:
            return self.measured_eighths
        return max(1, math.ceil(self.estimated_lines() / LINES_PER_PAGE * 8))


@dataclass
class Screenplay:
    title: str
    scenes: list[Scene]
    writer: str = ""     # from the title page, when it names one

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


STORY_DAY_RE = re.compile(r"^(?:STORY\s+)?(?:DAY|NIGHT|D|N)\s*\d+[A-Z]?$")
# Short words that end in a full stop inside a place name (ST. PAUL'S), not a separator.
_ABBREV = {"ST", "DR", "MR", "MRS", "MS", "MT", "NO", "FT", "JR", "SR", "CO", "LT", "SGT", "DET", "INSP"}


_TIME_WORD_RE = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, TIMES), key=len, reverse=True)) + r")\b")


def _is_time(part: str) -> bool:
    return bool(_TIME_WORD_RE.search(part))


def split_heading(heading: str) -> tuple[str, str, str]:
    ie, loc, time, _ = split_heading_full(heading)
    return ie, loc, time


def split_heading_full(heading: str) -> tuple[str, str, str, str]:
    """INT./EXT., location, time of day and story day from a scene heading.

    Handles US style (INT. HOUSE - KITCHEN - NIGHT) and UK style with full stops
    and story days (INT. TOWER BLOCK. STAIRWELL. DAWN. DAY 1.).
    """
    h = heading.strip().lstrip(".").strip()
    h = re.sub(r"\s*#.*#\s*$", "", h)  # Fountain scene numbers
    m = HEADING_RE.match(h)
    if not m:
        return "", h.upper(), "", ""
    ie = re.sub(r"[.\s]", "", m.group("ie").upper())
    ie = {"I/E": "INT/EXT", "EXT/INT": "INT/EXT"}.get(ie, ie)
    rest = m.group("rest").strip().upper().rstrip(".").strip()
    # Split on dashes, and on full stops that end a word (not abbreviations like ST.)
    parts: list[str] = []
    for chunk in re.split(r"\s+[-–—]\s+", rest):
        buf = ""
        for piece in re.split(r"(?<=\.)\s+", chunk):
            buf = f"{buf} {piece}".strip()
            word = re.sub(r"[^A-Z]", "", buf.split()[-1]) if buf.split() else ""
            if buf.endswith(".") and word in _ABBREV:
                continue
            parts.append(buf.rstrip(".").strip())
            buf = ""
        if buf:
            parts.append(buf.rstrip(".").strip())
    parts = [p for p in parts if p]
    story_day = ""
    while len(parts) > 1 and STORY_DAY_RE.match(parts[-1]):
        story_day = parts.pop()
    time_parts: list[str] = []
    while len(parts) > 1 and _is_time(parts[-1]):
        time_parts.insert(0, parts.pop())
    time = " - ".join(time_parts)
    if not time and story_day:  # "INT. KITCHEN. DAY 3." - the story day also tells day or night
        time = "NIGHT" if story_day.startswith("N") else "DAY"
    location = " - ".join(parts).strip()
    return ie, location, time, story_day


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
    ie, loc, time, story_day = split_heading_full(clean)
    return Scene(number=number, heading=clean.upper(), int_ext=ie, location=loc, time=time,
                 label=label or str(number), story_day=story_day)


# ---------------------------------------------------------------- Title page
_CREDIT_RE = re.compile(
    r"^(?:(?:(?:original\s+)?screenplay|teleplay|script|story|written|created|adapted|a\s+film)\s+)+by\b\s*:?\s*(.*)$"
    r"|^by\b\s*:?\s*(.*)$", re.I)
_NOT_A_NAME = re.compile(r"\d|@|https?:|\bdraft\b|\bbased on\b|\bcopyright\b|©|\bepisode\b|\brevis", re.I)
_NAME_WORD = r"(?:[A-ZÀ-Þ][\w.'’\-]*|&|and|de|del|della|der|van|von|da|di|la|le|bin|al|y|e)"
_NAME_RE = re.compile(rf"{_NAME_WORD}(?:,?\s+{_NAME_WORD}){{0,11}}")


def title_page(lines: list[str]) -> tuple[str, str]:
    """(title, writer) from a title page: the writer is what follows "Written by" (or "Screenplay
    by", "by"), on the same line or the next; the title is the first line above that credit.
    Either is empty when the page does not say."""
    lines = [re.sub(r"[*_]+", "", ln).strip() for ln in lines]
    for i, ln in enumerate(lines):
        m = _CREDIT_RE.match(ln)
        if not m:
            continue
        same_line = (m.group(1) or m.group(2) or "").strip()
        names = [same_line]
        if not same_line:
            rest = lines[i + 1:i + 8]
            while rest and not rest[0]:
                rest = rest[1:]
            names = rest[:1]
            for x in rest[1:]:  # more lines belong only when "&" or "and" joins them
                joins = re.match(r"^(?:&|and\b)", x, re.I) or re.search(r"(?:&|\band)$", names[-1], re.I)
                if not x or not joins:
                    break
                names.append(x)
        name = re.sub(r"\s+", " ", " ".join(names)).strip(" ,;:-")
        if name.isupper():
            name = name.title()
        # "by ..." at the start of a line could be a sentence, so there the rest must look like names.
        strict = m.group(2) is not None and bool(same_line)
        if not name or len(name) > 80 or _NOT_A_NAME.search(name) or (strict and not _NAME_RE.fullmatch(name)):
            continue
        title = next((x.strip("\"“”' ") for x in lines[:i] if x), "")
        return (title if 0 < len(title) <= 80 and not _NOT_A_NAME.search(title) else ""), name
    return "", ""


def credit(lines: list[str]) -> str:
    return title_page(lines)[1]


# ---------------------------------------------------------------- Fountain
def parse_fountain(text: str, title: str = "Untitled") -> Screenplay:
    from screenplain.parsers import fountain
    from screenplain import types as t

    sp = fountain.parse(io.StringIO(text))
    tp = getattr(sp, "title_page", None) or {}
    if tp.get("Title"):
        title = " ".join(str(x) for x in tp["Title"])
    keys = {k.lower().strip(): v for k, v in tp.items()}
    writer = next((" ".join(str(x) for x in keys[k]).strip() for k in
                   ("author", "authors", "writer", "writers", "written by", "screenplay by") if keys.get(k)), "")
    writer = re.sub(r"[*_]+", "", writer).strip()
    if not writer:   # a title page typed as plain lines: "Written by" then the name
        head = []
        for ln in text.splitlines()[:60]:
            if HEADING_RE.match(ln.strip().lstrip(".")):
                break
            head.append(ln)
        writer = credit(head)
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
    return Screenplay(title=str(title), scenes=scenes, writer=writer)


# ---------------------------------------------------------------- Final Draft
def parse_fdx(data: str, title: str = "Untitled") -> Screenplay:
    root = ET.fromstring(data)
    scenes: list[Scene] = []
    current: Scene | None = None
    pending_char: str | None = None
    pending_paren: str | None = None
    # The script is the file's own <Content>. A Final Draft file also holds a title page and page
    # headers made of paragraphs, which are not script (they used to land in the last scene).
    body = root.find("Content")
    front = root.find("TitlePage")
    front = front.find("Content") if front is not None else None
    page = ["".join(t.text or "" for t in para.iter("Text")).strip()
            for para in (front.iter("Paragraph") if front is not None else [])]
    named, writer = title_page(page)
    named = named or next((x for x in page if x and not _CREDIT_RE.match(x) and len(x) <= 80), "")
    title = named or title
    for para in (body if body is not None else root).iter("Paragraph"):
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
    return Screenplay(title=title, scenes=scenes, writer=writer)


# ---------------------------------------------------------------- PDF
def pdf_to_fountain_text(path: Path) -> str:
    return _pdf_to_fountain(path)[0]


def _pdf_to_fountain(path: Path) -> tuple[str, list[float]]:
    """Rebuild Fountain from a screenplay PDF using each line's indentation.

    Standard screenplay layout puts action at the left margin, dialogue about
    10 characters in, parentheticals a little further, character names about
    22 in, and transitions on the right. pypdf's layout mode keeps that
    spacing, so each line can be classified reliably. Side-by-side (dual)
    dialogue in a PDF is read as two separate speeches.

    Also returns each scene's real length in pages, measured on the PDF's own
    pages (lines from its heading to the next heading / a full page's lines).
    """
    from collections import Counter
    from pypdf import PdfReader

    out: list[str] = []
    pages = [_clean_page((p.extract_text(extraction_mode="layout") or "").splitlines())
             for p in PdfReader(str(path)).pages]
    # Running headers ("Show" Episode 1 Shooting Script 18.08.11   2.) repeat on most pages.
    firsts = Counter(_header_key(pg) for pg in pages if _header_key(pg))
    repeated = {k for k, n in firsts.items() if n >= max(3, len(pages) // 2)}
    bodies = []
    for lines in pages:
        if _header_key(lines) in repeated:
            first = next(i for i, ln in enumerate(lines) if ln.strip())
            lines = lines[first + 1:]
        while lines and (not lines[-1].strip() or re.fullmatch(r"\s*\d+\.?\s*", lines[-1])):
            lines = lines[:-1]  # trailing blanks and the page number
        while lines and not lines[0].strip():
            lines = lines[1:]
        bodies.append(lines)
    full = sorted(len(b) for b in bodies if b)
    page_lines = full[int(len(full) * 0.75)] if full else 55  # a typical full page
    # Script text before the first heading (e.g. "SOUND ONLY OVER TITLES" with radio dialogue)
    # goes into an opening scene, kept only if it turns out to hold dialogue.
    opening = ".OPENING (BEFORE THE FIRST SCENE HEADING) #0#"
    out += [opening, ""]
    measured: list[float] = [0.0]
    pre_dialogue = 0  # dialogue lines (at dialogue indent) seen before the first heading
    ended = False
    # Action margin: the most common indent of mixed-case lines across the whole script
    # (one page may be nearly all dialogue, so a per-page guess can be wrong).
    indents = Counter(len(ln) - len(ln.lstrip()) for b in bodies for ln in b
                      if ln.strip() and not ln.strip().isupper() and not HEADING_RE.match(ln.strip()))
    margin = indents.most_common(1)[0][0] if indents else 0
    for lines in bodies:
        if ended:
            break
        # Action is the leftmost regular text. Use this page's own margin when it sits further
        # left than the script-wide one (a page laid out differently), never further right
        # (a page that is nearly all dialogue).
        page_ind = Counter(len(ln) - len(ln.lstrip()) for ln in lines
                           if ln.strip() and not ln.strip().isupper() and not HEADING_RE.match(ln.strip()))
        frequent = [i for i, n in page_ind.items() if n >= 2]
        page_margin = min([margin] + frequent)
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
            if measured:
                measured[-1] += 1 / page_lines
            if re.match(r"^\(?\s*(?:END\s+|CLOSING\s+)?CREDITS\b", text, re.I) or \
                    re.fullmatch(r"(?:THE END|END OF (?:EPISODE|PART|ACT)\b.*)", text.rstrip("."), re.I):
                ended = True  # end credits / end of episode: nothing after this is script
                break
            if not text:
                flush_dual()
                out.append("")
                if kind != "heading":
                    kind = ""
                continue
            if re.fullmatch(r"\d+\.?", text) or text in ("(MORE)", "(CONTINUED)", "CONTINUED:"):
                continue
            if re.fullmatch(r"(?:[A-Z]?\d+[A-Z]?(?:[/.]\d+[A-Z]?)?\s+)?OMITTED(?:\s+\S+)?", text):
                continue  # scene cut from the script; its number stays reserved
            # Scene numbers printed beside headings: "12   INT. HOUSE - DAY   12", "1/10  INT. ..."
            m = re.match(r"^([A-Z]?\d+[A-Z]?(?:[/.]\d+[A-Z]?)?)\s{2,}(.+?)(?:\s{2,}\1)?$", text)
            if m and HEADING_RE.match(m.group(2)):
                measured.append(1 / page_lines)
                out += ["", f".{m.group(2).strip()} #{m.group(1)}#", ""]
                kind = "heading"
                continue
            if HEADING_RE.match(text):
                measured.append(1 / page_lines)
                out += ["", "." + text, ""]  # "." forces a heading (EXT/INT. is not standard Fountain)
                kind = "heading"
                continue
            if kind == "heading" and text.isupper() and len(text) < 30 and _is_time(text):
                # heading that wrapped onto a second line ("... CONTINUOUS." / "NIGHT")
                i = max(k for k, x in enumerate(out) if x)
                m2 = re.match(r"^(.*?)(\s*#[^#]+#)?$", out[i])
                out[i] = f"{m2.group(1)} {text}{m2.group(2) or ''}"
                continue
            offset = (len(ln) - len(ln.lstrip())) - page_margin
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
                cue = re.sub(r"\s*\(CONT[’']?D\.?\)", "", text, flags=re.I).strip()
                two = re.match(r"^(.+?)\s{3,}(.+)$", cue)
                if two:  # dual dialogue: two cues side by side
                    col = ln.index(two.group(2), ln.index(two.group(1)) + len(two.group(1)))
                    dual = {"cues": [two.group(1), two.group(2)], "col": col - 12, "left": [], "right": []}
                else:
                    out += ["", cue]
                    kind = "dialogue"
            elif kind == "dialogue" or offset >= 5:
                if len(measured) == 1 and 5 <= offset < 15:
                    pre_dialogue += 1
                if not out or not out[-1] or text.startswith("(") \
                        or (out[-1].startswith("(") and out[-1].endswith(")")) or _is_cue(out[-1]):
                    out.append(text)  # parenthetical, or first line after cue/parenthetical
                else:
                    out[-1] += " " + text  # wrapped dialogue line
                kind = "dialogue"
            elif kind == "action" and out and out[-1] and not _is_cue(out[-1]):
                out[-1] += " " + text  # wrapped action line joins its paragraph
            else:
                out.append(text)
                kind = "action"
        flush_dual()
    nxt = next((i for i, x in enumerate(out[1:], 1) if x.startswith(".") and not x.startswith("..")), len(out))
    if pre_dialogue < 2:  # no real dialogue before the first heading (just a title page): drop it
        out, measured = out[nxt:], measured[1:]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n") + "\n", measured


_TIMECODE_RE = re.compile(r"^(\s*)(\d{1,2}:\d{2}:\d{2}(?::\d{2})?)(?=\s{2,}|$)")


def _clean_page(raw: list[str]) -> list[str]:
    """Remove things printed around the script text: timecodes in the left margin
    (as-broadcast scripts) and notes or revision bars in the right margin."""
    lines = []
    for ln in raw:
        ln = ln.rstrip()
        ln = _TIMECODE_RE.sub(lambda m: m.group(1) + " " * len(m.group(2)), ln)
        # Right-margin notes start far right after a wide gap (music cues, "|" bars, "*" revision marks).
        while True:
            gaps = list(re.finditer(r"\s{4,}", ln))
            if not gaps or gaps[-1].end() < 70 or gaps[-1].end() >= len(ln):
                break
            tail = ln[gaps[-1].end():]
            if re.fullmatch(r"[A-Z]?\d+[A-Z]?(?:[/.]\d+[A-Z]?)?\.?", tail):
                break  # scene number on the right of a heading: keep it
            ln = ln[:gaps[-1].start()].rstrip()
        if re.fullmatch(r"\s*[|*]\s*", ln):
            ln = ""
        lines.append(ln)
    return lines


def _header_key(lines: list[str]) -> str:
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    if HEADING_RE.match(first) or len(first) < 12:
        return ""
    return re.sub(r"[\d.\s]+$", "", first)


def _is_cue(line: str) -> bool:
    letters = re.sub(r"[^A-Za-z]", "", re.sub(r"\(.*?\)", "", line))
    return bool(letters) and letters.isupper() and not HEADING_RE.match(line) and len(line) < 45


def _pdf_title_page(path: Path) -> tuple[str, str]:
    """(title, writer) from a PDF's title page: its first page, down to the first scene heading."""
    from pypdf import PdfReader

    try:
        first = (PdfReader(str(path)).pages[0].extract_text(extraction_mode="layout") or "").splitlines()
    except Exception:
        return "", ""
    head = []
    for ln in first:
        if HEADING_RE.match(ln.strip()) or re.match(r"^[A-Z]?\d+[A-Z]?\s{2,}(?:INT|EXT)", ln.strip()):
            break
        head.append(ln)
    return title_page(head)


def load(path: str | Path) -> Screenplay:
    path = Path(path)
    title = path.stem.replace("_", " ").title()
    suffix = path.suffix.lower()
    if suffix == ".fdx":
        sp = parse_fdx(path.read_text(encoding="utf-8"), title)
    elif suffix == ".pdf":
        text, measured = _pdf_to_fountain(path)
        sp = parse_fountain(text, title)
        named, writer = _pdf_title_page(path)
        sp.title, sp.writer = named or sp.title, sp.writer or writer
        if len(measured) == len(sp.scenes):  # use real page lengths from the PDF
            for sc, pages in zip(sp.scenes, measured):
                sc.measured_eighths = max(1, round(pages * 8))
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
