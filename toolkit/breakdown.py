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
    "stunts": r"fight|fights|fighting|punch\w*|kick\w*|leap\w*|jump\w*|falls? (?:down|to|off|over|from|through|into)|"
              r"tumbl\w*|crash(?:es|ed)? (?:into|through)|drags?|dragged|tackl\w*|thrown|throws (?:him|her|them)|"
              r"struggl\w*(?!\s+to\b)|chase\w*|stunt\w*|collaps\w*|wrestl\w*|stab\w*|strangl\w*|smother\w*|rams|rammed|"
              r"fishtail\w*|slams? (?:through|into)|skid\w*|flips?|hanging from|dangl\w*|knock(?:s|ed)? (?:down|out)",
    "vfx": r"vfx|cgi|green ?screen|blue ?screen|digital\w*|morph\w*|transform\w*|disintegrat\w*|hologram\w*|"
           r"pulse|pulses|pulsing|teleport\w*|levitat\w*|invisible|screen insert|monitor insert|clean[- ]?up",
    "sfx": r"rain\w*|snow\w*|smoke|fog|fogs|foggy|mist|fire|flames?|explo\w*|wind machine|storm|sparks?|breakaway|"
           r"squib\w*|steam|lightning|gunshots?|muzzle flash\w*|\(\w+ fx\)|\bsfx\b|\bfx\b|paper rain",
    "makeup": r"blood\w*|bleed\w*|wound\w*|scar\w*|bruis\w*|sweat\w*|tears|pale|gaunt|aged|prosthetic\w*|"
              r"tattoo\w*|cut lip|black eye|dirt-?streaked|wig|beard|soaked|drenched|bandage\w*|sling|"
              r"vulture eye",
    "wardrobe": r"coats?|greatcoats?|dress|dresses|suits?|uniform\w*|costumes?|hats?|gloves?|boots|cloaks?|robes?|"
                r"jackets?|shirts?|nightgown|nightshirt|scarf|tuxedo|gown|apron|period clothes|18\d0s|19\d0s",
    "vehicles": r"cars?|trucks?|vans?|suvs?|taxi|bus|motorcycles?|motorbikes?|bikes?|carriages?|wagons?|boats?|"
                r"helicopters?|planes?|police car|cruiser|ambulance|train",
    "animals": r"dogs?|cats?|horses?|birds?|gulls?|crows?|ravens?|rats?|snakes?|beetles?|insects?|cattle|cows?|"
               r"collies?|labradors?|retrievers?|terriers?|spaniels?|alsatians?",
    "weapons": r"guns?|pistols?|rifles?|revolvers?|shotguns?|knife|knives|swords?|daggers?|axe|crowbar|"
               r"baseball bat|blade|razor",
    "sound": r"heartbeat|knock\w*|creak\w*|tick\w*|shriek\w*|scream\w*|bang\w*|music|song|sings?|"
             r"playback|radio|phone rings|buzz\w*|beep\w*|filtered|distorted",
}
KEYWORD_RE = {k: re.compile(rf"\b(?:{v})\b", re.IGNORECASE) for k, v in KEYWORDS.items()}
NEGATION_RE = re.compile(r"\b(no|not|without|never)\s+(a\s+)?$", re.IGNORECASE)

EXTRAS_WORDS = re.compile(
    r"\b(CROWDS?|EXTRAS|PEOPLE|GUESTS|SOLDIERS|OFFICERS|COPS|PATRONS|DINERS|PASSERS-?BY|PEDESTRIANS|"
    r"WORKERS|STUDENTS|NURSES|DOCTORS|GUARDS|SERVANTS|VILLAGERS|MOURNERS|DANCERS|AUDIENCE|BYSTANDERS|"
    r"COMMUTERS|TOURISTS|CUSTOMERS|STAFF|WAITERS|PASSENGERS|MEN|WOMEN|CHILDREN|KIDS|REPORTERS|"
    r"JOURNALISTS|PHOTOGRAPHERS|PARAMEDICS|FANS|SHOPPERS|DRINKERS|PRISONERS|INMATES|PROTESTERS)\b")
# Unnamed single roles: a featured extra / bit part when they don't speak.
ROLE_WORDS = {"SECURITY", "GUARD", "WAITER", "WAITRESS", "NURSE", "DRIVER", "BARTENDER", "RECEPTIONIST", "CLERK",
              "PRIEST", "DOCTOR", "OFFICER", "POLICE", "UNIFORMED", "PARAMEDIC", "COP", "SOLDIER", "TAXI",
              "CASHIER", "PORTER", "MAID", "BUTLER", "REPORTER", "JOURNALIST", "PHOTOGRAPHER", "OLD", "YOUNG",
              "MAN", "WOMAN", "BOY", "GIRL", "DETECTIVE", "SERGEANT", "AGENT", "VOICE", "STRANGER", "#1", "#2",
              "SOLICITOR", "LAWYER", "JUDGE", "CORONER", "INSPECTOR", "CONSTABLE", "SUPERINTENDENT", "SNIPER",
              "PILOT", "PASSENGER", "PC", "WPC", "DC", "DS", "DI", "DCI", "PS", "CHIEF", "SUPERVISOR"}
NUMBER_WORDS = (r"(?:two|three|four|five|six|seven|eight|nine|ten|a dozen|dozens? of|several|many|a few|"
                r"a crowd of|crowds of|a group of|groups of|a handful of|a line of|a pair of|\d+)")
AGE_INTRO_RE = re.compile(r"^\s*\((?:[^)]*\b\d0s\b|[^)]*\bteens?\b|\d{1,2}\b|[^)]*\b(?:early|mid|late)\s+\d0s)",
                          re.IGNORECASE)
# "(KARIM ALI, 20s)" or "AALIYAH, Asian, 20s": a person being introduced.
PERSON_AFTER_RE = re.compile(r"^\s*,[^.()]{0,20}?\b(?:\d0s|teens?|(?:early|mid|late)[- ]\d0s)\b")
SOUND_CAPS = {"KNOCK", "BANG", "CRASH", "SMASH", "THUD", "CREAK", "RING", "BOOM", "SLAM", "BEEP", "CLICK", "BUZZ"}
TRANSITION_RE = re.compile(r"^\s*(SMASH CUT|CUT|FADE|DISSOLVE|MATCH CUT|JUMP CUT)\b.*(TO|OUT|IN)\b", re.I)
CAPS_RE = re.compile(r"(?<![\w'])([A-Z][A-Z0-9'#\-]*[A-Z0-9#](?:\s+[A-Z][A-Z0-9'#\-]*[A-Z0-9#]|\s+#\d+)*)(?![\w'])")
NOT_ELEMENTS = {"UK", "US", "USA", "OMITTED", "CLOSE-UP", "CLOSE UP", "CLOSEUP", "WIDE", "INSERT", "MONTAGE",
                "FLASHBACK", "INTERCUT", "BACK TO SCENE", "SERIES OF SHOTS", "ANGLE ON", "SUPER", "TITLE", "END",
                "I", "A", "OK", "TV", "V.O", "O.S", "CONT'D", "INT", "EXT", "CUT", "FADE", "SMASH CUT",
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
    label: str = ""  # scene number as printed in the script
    story_day: str = ""  # e.g. "DAY 1" when the script tracks story days (continuity)

    @property
    def when(self) -> str:
        return self.day_night + (f" ({self.story_day.title()})" if self.story_day else "")

    def __post_init__(self) -> None:
        self.label = self.label or str(self.number)

    @property
    def length(self) -> str:
        return format_eighths(self.eighths)


SCREEN_TEXT_RE = re.compile(
    r"\b(?:reads?|reading|says|saying|marked|labell?ed|shows?|showing|displays?|displaying|hits|types?|presses|"
    r"sign|signs|caption|super|title|headline|heading|stamped|printed|written|writes|wrote|scrawled|flashes|"
    r"flashing|called|named|file|files)\b\W*(?:\w+\W+){0,4}$", re.IGNORECASE)

ACRONYMS = {"SUV", "TV", "CCTV", "ATM", "ICU", "ER", "FBI", "CIA", "NYPD", "LAPD", "DNA", "GPS", "PC", "DJ", "VHS",
            "CD", "DVD", "USB", "UK", "US", "USA", "BMW", "VW", "4X4", "RV", "UFO", "MRI", "IV"}


def _title(phrase: str) -> str:
    """Title-case a CAPS phrase from a script, keeping acronyms (BLACK SUV -> Black SUV)."""
    def word(w: str) -> str:
        if w.strip('"()') in ACRONYMS:
            return w
        # capitalise each hyphen part; avoids str.title()'s MAYA'S -> Maya'S
        return "-".join(_cap(p) for p in w.split("-"))
    return " ".join(word(w) for w in phrase.split())


def _cap(w: str) -> str:
    for i, ch in enumerate(w):
        if ch.isalpha():
            return w[:i] + ch.upper() + w[i + 1:].lower()
    return w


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
    low = item.lower()
    if cat in ("vehicles", "animals", "weapons", "wardrobe", "props", "background"):
        # "boat" adds nothing next to "Fishing Boat"; a longer name replaces a shorter one
        for i, x in enumerate(lst):
            xl = x.lower()
            if re.search(rf"\b{re.escape(low)}s?\b", xl):
                return
            if re.search(rf"\b{re.escape(xl)}s?\b", low):
                lst[i] = item
                return
    if low not in (x.lower() for x in lst):
        lst.append(item)


def _synopsis(action: str, fallback: str, cast: list[str]) -> str:
    """A one-line draft synopsis: the first action sentence that shows a character
    doing something, else the first full-length sentence. Claude rewrites these."""
    sentences = [re.sub(r"\s*\([^)]*\)", "", x) for x in _sentences(action)]
    sentences = [x for x in sentences if x.strip()]
    names = [w for c in cast for w in (_distinctive(c) or {c})]
    for x in sentences:
        if any(re.search(rf"\b{re.escape(n)}\b", x, re.I) for n in names) and len(x.split()) >= 4:
            return _first_sentence(x)
    for x in sentences:
        if len(x.split()) >= 6:
            return _first_sentence(x)
    return _first_sentence(action or fallback)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


def _distinctive(name: str) -> set[str]:
    """Words of a character name that identify them (not job titles or #numbers)."""
    return {w for w in re.sub(r"#\d+", "", name).split() if w not in ROLE_WORDS}


def break_down(sp: Screenplay) -> list[SceneBreakdown]:
    # Every name that ever speaks is cast.
    all_cast: list[str] = []
    for sc in sp.scenes:
        for c in sc.speaking_characters:
            if c not in all_cast:
                all_cast.append(c)
    known = {c: _distinctive(c) for c in all_cast}

    def match_cast(phrase: str) -> str | None:
        name = clean_character(phrase)
        if name in known:
            return name
        words = set(name.split())
        hits = [c for c, d in known.items() if d and d <= words]
        return hits[0] if len(hits) == 1 else None

    out: list[SceneBreakdown] = []
    for sc in sp.scenes:
        els: dict[str, list[str]] = {}
        flags: list[str] = []
        for c in sc.speaking_characters:
            _add(els, "cast", c)
        action = "\n".join(x for x in sc.action_text.splitlines() if not TRANSITION_RE.search(x))
        action = re.sub(r"\((?:CONT[’']?D|MORE|V\.O\.|O\.S\.|O\.C\.)\)", "", action, flags=re.I)

        # Known cast mentioned by name in action lines ("The Narrator freezes", "Maya's car").
        for c, words in known.items():
            target = " ".join(words) if words else c
            if words and all(re.search(rf"\b{re.escape(w)}\b", action, re.IGNORECASE) for w in words):
                _add(els, "cast", c)
            elif not words and re.search(rf"\b{re.escape(target)}\b", action):
                _add(els, "cast", c)

        # Capitalised words in action lines: by convention these are new
        # characters, extras, props or sounds the AD needs to know about.
        for m in CAPS_RE.finditer(action):
            phrase = m.group(1).strip("-'")
            if phrase in NOT_ELEMENTS or len(phrase) < 2 or TRANSITION_RE.search(phrase):
                continue
            before = action[max(0, m.start() - 30): m.start()]
            after = action[m.end(): m.end() + 30]
            # "DETECTIVE CONSTABLE KATE Fleming (20s)": the surname is written in normal case.
            sur = re.match(r"^\s*(?:[“\"][^”\"]{1,15}[”\"]\s*)?([A-Z][a-z’'\-]+)\s*\(", after)
            if sur:
                phrase = f"{phrase} {sur.group(1).upper()}"
                after = after[sur.end() - 1:]
            cast = match_cast(phrase)
            words = phrase.split()
            if not cast and len(words) >= 4 and not EXTRAS_WORDS.search(phrase):
                continue  # a whole sentence in capitals is a note to the reader, not a prop
            if not cast and SCREEN_TEXT_RE.search(before):
                # Text on a sign, screen or document ("a door that reads FLOOR 1"): art dept graphics.
                _add(els, "props", f"Graphic / screen text: {phrase}")
                continue
            if not cast and len(words) == 1 and phrase not in ACRONYMS and not set(words) & ROLE_WORDS and (
                    re.search(r"\d", phrase) or len(phrase.replace("-", "")) <= 4):
                continue  # organisation codes and abbreviations (CID, AC-12, SCO19), not things to buy
            if cast:
                _add(els, "cast", cast)
            elif AGE_INTRO_RE.match(after) or PERSON_AFTER_RE.match(after):
                _add(els, "cast", clean_character(phrase) + " (non-speaking)")
            elif KEYWORD_RE["animals"].search(before.split(".")[-1]) and len(phrase.split()) == 1:
                kind = KEYWORD_RE["animals"].findall(before.split(".")[-1])[-1].lower()
                _add(els, "animals", f"{_title(phrase)} ({kind})")
            elif EXTRAS_WORDS.search(phrase):
                count = re.search(NUMBER_WORDS + r"\s+$", before, re.I)
                _add(els, "background", (count.group(0).strip() + " " if count else "") + _title(phrase))
            elif set(phrase.split()) <= ROLE_WORDS:
                _add(els, "background", _title(phrase) + " (featured)")
            elif phrase.split()[0] in SOUND_CAPS:
                _add(els, "sound", _title(phrase))
            else:
                routed = False
                for cat in ("vehicles", "weapons", "animals", "wardrobe"):
                    if KEYWORD_RE[cat].search(phrase):
                        _add(els, cat, _title(phrase))
                        routed = True
                        break
                if not routed and KEYWORD_RE["sfx"].search(phrase):
                    routed = True  # e.g. RAIN: the effects sentence is listed by the keyword scan below
                if not routed:
                    _add(els, "props", _title(phrase))

        # Keyword scan, sentence by sentence, with the sentence kept as a review flag.
        for sentence in _sentences(action):
            for cat, rx in KEYWORD_RE.items():
                for km in rx.finditer(sentence):
                    if NEGATION_RE.search(sentence[: km.start()]):
                        continue
                    if cat in ("weapons", "vehicles", "animals", "wardrobe"):
                        _add(els, cat, km.group(0).lower())  # every match: each is its own item
                    else:
                        flag = f"[{CATEGORIES[cat][0]}] {sentence}"
                        if flag not in flags:
                            flags.append(flag)
                        _add(els, cat, _first_sentence(sentence, 90))
                        break  # the sentence is listed once per department
        # Voice-over needs recording separately (V.O.); filtered voices need sound design.
        for e in sc.elements:
            if e.kind == "dialogue" and e.character and re.search(r"\(V\.?O\.?\)", e.character):
                _add(els, "sound", f"{clean_character(e.character)}: voice-over to record")
            if e.kind == "dialogue" and e.parenthetical and re.search(r"filter|distort", e.parenthetical, re.I):
                _add(els, "sound", f"{clean_character(e.character or '')}: {e.parenthetical.strip('()')} voice")

        # A prop that is also listed elsewhere stays only in the more specific list.
        if "props" in els:
            taken = {x.lower() for cat in ("weapons", "vehicles", "animals", "wardrobe", "sfx", "background")
                     for x in els.get(cat, [])}
            els["props"] = [p for p in els["props"] if p.lower() not in taken]
        els = {k: v for k, v in els.items() if v}

        out.append(SceneBreakdown(
            number=sc.number, heading=sc.heading, int_ext=sc.int_ext, location=sc.location,
            time=sc.time, day_night=sc.day_night, eighths=sc.eighths,
            synopsis=_synopsis(action, sc.text, els.get("cast", [])), elements=els, flags=flags, label=sc.label,
            story_day=sc.story_day))
    return out


# ---------------------------------------------------------------- schedule
WORK_PERIOD = {"DAY": "day", "DUSK": "day", "NIGHT": "night", "DAWN": "night"}
TIME_ORDER = {"DAY": 0, "DUSK": 1, "NIGHT": 2, "DAWN": 3}


def location_group(location: str, areas: frozenset[str] = frozenset()) -> str:
    """'HOSPITAL - ICU' and 'HOSPITAL - CORRIDOR' are the same place to shoot.

    When the first part is a town or area rather than a building (UK scripts:
    'KINGSGATE. PUB', 'KINGSGATE. LAY-BY'), group by the second part instead.
    """
    parts = [re.sub(r"\s*\(.*?\)", "", p).strip() for p in location.split(" - ")]
    if parts[0] in areas and len(parts) > 1:
        return parts[1]
    return parts[0]


def find_areas(locations: list[str]) -> frozenset[str]:
    """First parts that are areas, not buildings: one of their sub-locations is a
    place in its own right elsewhere in the script, or they hold places of many kinds."""
    tops = {loc.split(" - ")[0].strip() for loc in locations}
    building = re.compile(r"\b(HOUSE|FLAT|BLOCK|STATION|HOSPITAL|HQ|OFFICE|COURT|HALL|BUILDING|HOTEL|SCHOOL|TRAIN|"
                          r"CAR|VAN|BUS|BOAT|SHIP|PLANE|CHURCH|PRISON|BASE|SHED|FARM|PUB|BAR|CAFE|CAFÉ|SHOP|STORE)\b")
    place = re.compile(r"\b(PUB|BAR|CAFE|CAFÉ|LAY-BY|STREET|ROAD|PARK|STATION|HOUSE|FLAT|SHOP|STORE|HOSPITAL|"
                       r"CHURCH|SCHOOL|HOTEL|ESTATE|SQUARE|MARKET)\b")
    areas = set()
    for loc in locations:
        parts = [p.strip() for p in loc.split(" - ")]
        if len(parts) > 1 and parts[1] != parts[0] and not building.search(parts[0]) and (
                parts[1] in tops or place.search(parts[1])):
            areas.add(parts[0])
    return frozenset(areas)


def draft_schedule(scenes: list[SceneBreakdown], max_eighths_per_day: int = 40,
                   max_locations_per_day: int = 3) -> list[list[SceneBreakdown]]:
    """Group scenes into shoot days.

    Day work and night work are never mixed in one day (crew turnaround).
    Dawn scenes go at the end of night shoots and dusk scenes at the end of
    day shoots. Within that, each location is shot together (fewer company
    moves), biggest location first, no day goes over the page limit
    (default 5 pages) or visits more than 3 locations. This is a first draft for the 1st AD to adjust for
    actor availability, location access and weather cover.
    """
    areas = find_areas([s.location for s in scenes])
    group = lambda loc: location_group(loc, areas)  # noqa: E731
    days: list[list[SceneBreakdown]] = []
    for period in ("day", "night"):
        groups: OrderedDict[str, list[SceneBreakdown]] = OrderedDict()
        for s in scenes:
            if WORK_PERIOD.get(s.day_night, "day") == period:
                groups.setdefault(group(s.location), []).append(s)
        ordered: list[SceneBreakdown] = []
        for loc_scenes in sorted(groups.values(), key=lambda g: -sum(x.eighths for x in g)):
            ordered += sorted(loc_scenes, key=lambda x: (x.location, TIME_ORDER.get(x.day_night, 0), x.number))
        current: list[SceneBreakdown] = []
        total = 0
        for s in ordered:
            locs = {group(x.location) for x in current} | {group(s.location)}
            if current and (total + s.eighths > max_eighths_per_day or len(locs) > max_locations_per_day):
                days.append(current)
                current, total = [], 0
            current.append(s)
            total += s.eighths
        if current:
            days.append(current)
    for day in days:  # dawn/dusk light comes at the end of the shooting day, at the last location
        edge = {group(x.location) for x in day if x.day_night in ("DAWN", "DUSK")}
        day.sort(key=lambda s: (group(s.location) in edge, s.day_night in ("DAWN", "DUSK")))
    return days


# ---------------------------------------------------------------- outputs
# Common stripboard colours. Dawn and dusk get their own colour because the
# light only lasts a short window.
STRIP_COLOURS = {("INT", "DAY"): "#ffffff", ("EXT", "DAY"): "#fff27a",
                 ("INT", "NIGHT"): "#9ec5ff", ("EXT", "NIGHT"): "#9be3a5",
                 ("INT", "DAWN"): "#ffc8dd", ("EXT", "DAWN"): "#ffc8dd",
                 ("INT", "DUSK"): "#ffc8dd", ("EXT", "DUSK"): "#ffc8dd"}


def cast_ids(scenes: list[SceneBreakdown]) -> dict[str, int]:
    """Cast numbers the way ADs assign them: most scenes first (lead = 1)."""
    count: dict[str, int] = {}
    first: dict[str, int] = {}
    for i, s in enumerate(scenes):
        for c in s.elements.get("cast", []):
            count[c] = count.get(c, 0) + 1
            first.setdefault(c, i)
    order = sorted(count, key=lambda c: (-count[c], first[c]))
    return {c: n for n, c in enumerate(order, 1)}


def day_kind(day: list[SceneBreakdown]) -> str:
    return "night work" if WORK_PERIOD.get(day[0].day_night) == "night" else "day work"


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
            w.writerow([s.label, s.int_ext, s.location, s.when, s.length, s.synopsis] +
                       ["; ".join(s.elements.get(c, [])) for c in cats])


def write_schedule_csv(days: list[list[SceneBreakdown]], path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Shoot day", "Scene", "INT/EXT", "Location", "Day/Night", "Pages", "Cast", "Synopsis"])
        for i, day in enumerate(days, 1):
            for s in day:
                w.writerow([i, s.label, s.int_ext, s.location, s.when, s.length,
                            ", ".join(s.elements.get("cast", [])), s.synopsis])


def day_out_of_days(scenes: list[SceneBreakdown], days: list[list[SceneBreakdown]]) -> list[dict]:
    """Day Out of Days: for each cast member, what they do on each shoot day.

    Industry codes: SW start work, W work, WF work finish, SWF start-work-finish
    (one day only), H hold (paid between work days), blank = not needed.
    """
    ids = cast_ids(scenes)
    rows = []
    for name, num in ids.items():
        worked = [i for i, d in enumerate(days, 1) if any(name in s.elements.get("cast", []) for s in d)]
        if not worked:
            continue
        first, last = worked[0], worked[-1]
        codes = []
        for d in range(1, len(days) + 1):
            if d in worked:
                codes.append("SWF" if first == last else "SW" if d == first else "WF" if d == last else "W")
            else:
                codes.append("H" if first < d < last else "")
        rows.append({"id": num, "name": name, "codes": codes, "work": len(worked),
                     "hold": codes.count("H"), "start": first, "finish": last})
    return rows


def write_dood_csv(rows: list[dict], n_days: int, path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["#", "Cast"] + [f"Day {d}" for d in range(1, n_days + 1)] +
                   ["Work days", "Hold days", "Total", "Start day", "Finish day"])
        for r in rows:
            w.writerow([r["id"], r["name"]] + r["codes"] +
                       [r["work"], r["hold"], r["work"] + r["hold"], r["start"], r["finish"]])


def write_xlsx(title: str, scenes: list[SceneBreakdown], days, dood: list[dict], path: Path) -> Path | None:
    """One Excel workbook: stripboard, breakdown, Day Out of Days, cast list."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError:
        return None
    bold = Font(bold=True)
    wrap = Alignment(wrap_text=True, vertical="top")
    ids = cast_ids(scenes)
    wb = Workbook()

    def sheet(ws, header, widths):
        ws.append(header)
        for c in ws[1]:
            c.font = bold
        ws.freeze_panes = "A2"
        for i, wdt in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = wdt

    ws = wb.active
    ws.title = "Schedule"
    sheet(ws, ["Shoot day", "Scene", "INT/EXT", "Location", "Day/Night", "Pages", "Cast #", "Cast", "Synopsis"],
          [10, 8, 9, 34, 14, 8, 12, 30, 60])
    for i, day in enumerate(days, 1):
        for s in day:
            colour = STRIP_COLOURS.get((s.int_ext if s.int_ext in ("INT", "EXT") else "INT", s.day_night), "#ffffff")
            cast = s.elements.get("cast", [])
            ws.append([i, s.label, s.int_ext, s.location, s.when, s.length,
                       ", ".join(str(n) for n in sorted(ids[c] for c in cast)), ", ".join(cast), s.synopsis])
            for c in ws[ws.max_row]:
                c.fill = PatternFill("solid", fgColor=colour.lstrip("#"))
                c.alignment = wrap
        ws.append([f"END OF DAY {i} ({day_kind(day)}): {format_eighths(sum(s.eighths for s in day))} pages"])
        for c in ws[ws.max_row]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="111111")

    ws = wb.create_sheet("Breakdown")
    cats = list(CATEGORIES)
    sheet(ws, ["Scene", "INT/EXT", "Location", "Day/Night", "Pages", "Synopsis"] + [CATEGORIES[c][0] for c in cats],
          [8, 9, 30, 14, 8, 50] + [24] * len(cats))
    for s in scenes:
        ws.append([s.label, s.int_ext, s.location, s.when, s.length, s.synopsis] +
                  ["\n".join(s.elements.get(c, [])) for c in cats])
        for c in ws[ws.max_row]:
            c.alignment = wrap
    for i, c in enumerate(cats, 7):
        ws.cell(1, i).fill = PatternFill("solid", fgColor=CATEGORIES[c][1].lstrip("#"))
        ws.cell(1, i).font = Font(bold=True, color="FFFFFF")

    ws = wb.create_sheet("Day out of days")
    sheet(ws, ["#", "Cast"] + [f"Day {d}" for d in range(1, len(days) + 1)] +
          ["Work", "Hold", "Total", "Start", "Finish"], [5, 26] + [7] * len(days) + [7] * 5)
    fills = {"SW": "c6efce", "W": "c6efce", "WF": "c6efce", "SWF": "c6efce", "H": "ffeb9c"}
    for r in dood:
        ws.append([r["id"], r["name"]] + r["codes"] + [r["work"], r["hold"], r["work"] + r["hold"],
                                                       r["start"], r["finish"]])
        for j, code in enumerate(r["codes"], 3):
            if code:
                ws.cell(ws.max_row, j).fill = PatternFill("solid", fgColor=fills[code])
    ws.append([])
    ws.append(["", "SW start work · W work · WF work finish · SWF one day only · H hold (between work days)"])

    ws = wb.create_sheet("Cast list")
    sheet(ws, ["#", "Character", "Scenes"], [5, 30, 40])
    for name, num in ids.items():
        ws.append([num, name, ", ".join(s.label for s in scenes if name in s.elements.get("cast", []))])
    wb.properties.title = f"Breakdown: {title}"
    wb.save(path)
    return path


def write_markdown(title: str, scenes: list[SceneBreakdown], days, path: Path) -> None:
    lines = [f"# Breakdown: {title}", "",
             f"{len(scenes)} scene{'' if len(scenes) == 1 else 's'}, {format_eighths(sum(s.eighths for s in scenes))} pages, "
             f"{len(days)} draft shoot day(s).", ""]
    for s in scenes:
        lines += [f"## Scene {s.label}: {s.heading}", "",
                  f"**{' / '.join(x for x in (s.int_ext, s.when, s.length + ' pages') if x)}.** {s.synopsis}", ""]
        for c, (label, _) in CATEGORIES.items():
            if s.elements.get(c):
                lines.append(f"- **{label}:** {'; '.join(s.elements[c])}")
        if s.flags:
            lines += ["", "<details><summary>Lines to double-check</summary>", ""]
            lines += [f"- {f}" for f in s.flags] + ["", "</details>"]
        lines.append("")
    lines += ["# Draft shooting schedule", ""]
    for i, day in enumerate(days, 1):
        lines.append(f"**Day {i}**, {day_kind(day)} ({format_eighths(sum(s.eighths for s in day))} pages)")
        for s in day:
            lines.append(f"- Sc {s.label}: {s.int_ext} {s.location}, {s.when}, {s.length}. "
                         f"Cast: {', '.join(s.elements.get('cast', [])) or 'none'}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def write_html(title: str, scenes: list[SceneBreakdown], days, path: Path) -> None:
    e = html.escape
    ids_by_name = cast_ids(scenes)
    strips = []
    for i, day in enumerate(days, 1):
        for s in day:
            colour = STRIP_COLOURS.get((s.int_ext if s.int_ext in ("INT", "EXT") else "INT", s.day_night), "#fff")
            ids = ", ".join(str(n) for n in sorted(ids_by_name[c] for c in s.elements.get("cast", [])))
            strips.append(f'<tr style="background:{colour}"><td>{e(s.label)}</td><td>{e(s.int_ext)}</td>'
                          f'<td>{e(s.location)}</td><td>{e(s.when)}</td><td>{s.length}</td>'
                          f'<td>{ids}</td><td>{e(s.synopsis)}</td></tr>')
        strips.append(f'<tr class="dayend"><td colspan="7">END OF DAY {i} ({day_kind(day)}) — '
                      f'{format_eighths(sum(s.eighths for s in day))} pages</td></tr>')
    sheets = []
    for s in scenes:
        cells = "".join(
            f'<div class="cat" style="border-top:4px solid {colour}"><h4>{e(label)}</h4>'
            f'<ul>{"".join(f"<li>{e(x)}</li>" for x in s.elements.get(c, []))}</ul></div>'
            for c, (label, colour) in CATEGORIES.items() if s.elements.get(c))
        flags = "".join(f"<li>{e(f)}</li>" for f in s.flags)
        sheets.append(f'<section class="sheet"><h3>Scene {e(s.label)} · {e(s.heading)}</h3>'
                      f'<p><b>{e(" · ".join(x for x in (s.int_ext, s.when, s.length + " pages") if x))}</b> — {e(s.synopsis)}</p>'
                      f'<div class="grid">{cells}</div>'
                      + (f'<details><summary>Lines to double-check</summary><ul>{flags}</ul></details>' if flags else "")
                      + '</section>')
    cast_list = "".join(f"<li>{n}. {e(c)}</li>" for c, n in ids_by_name.items())
    dood_rows = "".join(
        f"<tr><td>{r['id']}</td><td>{e(r['name'])}</td>"
        + "".join(f'<td class="c{x}">{x}</td>' for x in r["codes"])
        + f"<td>{r['work']}</td><td>{r['hold']}</td></tr>" for r in day_out_of_days(scenes, days))
    dood_head = "".join(f"<th>{d}</th>" for d in range(1, len(days) + 1))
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
.dood td{{text-align:center}} .dood td:nth-child(2){{text-align:left}}
.cSW,.cW,.cWF,.cSWF{{background:#c6efce}} .cH{{background:#ffeb9c}}
.legend span{{display:inline-block;padding:2px 8px;margin:2px;border:1px solid #bbb}}
</style></head><body>
<h1>Breakdown: {e(title)}</h1>
<p>{len(scenes)} scene{'' if len(scenes) == 1 else 's'} · {format_eighths(sum(s.eighths for s in scenes))} pages · {len(days)} draft shoot day(s)</p>
<h2>Stripboard (draft schedule)</h2>
<p class="legend"><span style="background:#fff">INT DAY</span><span style="background:#fff27a">EXT DAY</span>
<span style="background:#9ec5ff">INT NIGHT</span><span style="background:#9be3a5">EXT NIGHT</span>
<span style="background:#ffc8dd">DAWN / DUSK</span></p>
<table><tr><th>Sc</th><th>I/E</th><th>Location</th><th>D/N</th><th>Pages</th><th>Cast #</th><th>Synopsis</th></tr>
{''.join(strips)}</table>
<h3>Cast IDs</h3><ul>{cast_list}</ul>
<h2>Day out of days</h2>
<p>SW start work · W work · WF work finish · SWF one day only · H hold (paid, between work days)</p>
<table class="dood"><tr><th>#</th><th>Cast</th>{dood_head}<th>Work</th><th>Hold</th></tr>{dood_rows}</table>
<h2>Breakdown sheets</h2>{''.join(sheets)}
</body></html>"""
    path.write_text(doc, encoding="utf-8")


def render(title: str, scenes: list[SceneBreakdown], out_dir: Path, max_pages_per_day: float = 5,
           max_locations_per_day: int = 3) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    days = draft_schedule(scenes, int(max_pages_per_day * 8), max_locations_per_day)
    paths = {
        "json": out_dir / "breakdown.json",
        "csv": out_dir / "breakdown.csv",
        "schedule": out_dir / "schedule.csv",
        "markdown": out_dir / "breakdown.md",
        "html": out_dir / "breakdown.html",
        "dood": out_dir / "day_out_of_days.csv",
    }
    paths["json"].write_text(json.dumps(to_json(title, scenes), indent=2), encoding="utf-8")
    write_csv(scenes, paths["csv"])
    write_schedule_csv(days, paths["schedule"])
    write_markdown(title, scenes, days, paths["markdown"])
    write_html(title, scenes, days, paths["html"])
    dood = day_out_of_days(scenes, days)
    write_dood_csv(dood, len(days), paths["dood"])
    if write_xlsx(title, scenes, days, dood, out_dir / "breakdown.xlsx"):
        paths["xlsx"] = out_dir / "breakdown.xlsx"
    return paths


def run(script_path: str, out_dir: str, max_pages_per_day: float = 5, max_locations_per_day: int = 3) -> dict[str, Path]:
    sp = load(script_path)
    return render(sp.title, break_down(sp), Path(out_dir), max_pages_per_day, max_locations_per_day)


def rerender(json_path: str, out_dir: str | None = None, max_pages_per_day: float = 5,
             max_locations_per_day: int = 3) -> dict[str, Path]:
    p = Path(json_path)
    title, scenes = from_json(json.loads(p.read_text(encoding="utf-8")))
    return render(title, scenes, Path(out_dir) if out_dir else p.parent, max_pages_per_day, max_locations_per_day)
