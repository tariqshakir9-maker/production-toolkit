"""The editor's brain: which lines, shots and title words go into each cut, and where they sit on the music.

It works from the film study (study.py) and the music's beat grid (music.py), following the recipe of a
trailer the owner approved:

  cold open   three short spoken pieces from one early scene, natural sound, dips to black between them
  music in    the music slams in on the first cut after the cold open
  act one     big shots and title cards, each four beats long
  act two     spoken bites heard over the music (the music dips under them)
  act three   the rush: half-second shots on every beat, with one or two shouted lines
  stop        the music stops dead on a bar line; half a second of black
  button      one funny or quotable line, played dry
  title       the title card with the music back (and a credit card if the film needs one)

Rules pick the candidates (taste.py weighs them and learns); Claude, when connected, can pick instead and
the rules then learn from its picks. Every spoken piece is placed so that no word is cut, and every piece
of picture so that no stray frames of a neighbouring shot flash at its head or tail.
"""
from __future__ import annotations

import itertools
import json
import math
import re
import statistics
from bisect import bisect_left, bisect_right

import numpy as np

from . import study as _study
from .taste import Taste

MIN_PIECE = 10       # frames: the shortest bit of a shot that may show inside a cut (less reads as a flash)
LEAD = 8             # frames a line's sound may start before its picture (a J-cut: it begins under the shot before)
LAG = 6              # frames a line's sound may run on after its picture ends (an L-cut)
LONG_SHOT = 6.0      # a take this long is offered as several parts ...
PART_SECONDS = 3.0   # ... of about this many seconds each
SCENE_GAP = 3.0      # seconds of silence that end a spoken scene
JOIN_GAP = 1.2       # lines closer than this can be heard as one piece
ACCENT_SECONDS = 1.0     # the quick shot laid between two lines under the music (two beats at 120 a minute)
BIG_SECONDS = 2.0        # an opening shot (four beats at 120 a minute): the same time at any tempo
CARD_SECONDS = 2.2       # a title card holds long enough to read at any tempo
PUSH_ROLES = ("big", "cold", "bite", "button")   # held pieces get a slow push in, as trailers do
PUSH_PER_SECOND = 0.018                          # how much closer the frame gets each second ...
PUSH_MAX = 0.06                                  # ... and the most it ever gets (6%)
TITLE_GAP = 0.33                                 # seconds of black between the button and the title
BUTTON_SECONDS = (1.2, 4.2)                      # a button is a short line that lands, played dry

FORMATS: dict[str, dict] = {
    "trailer": {"label": "Trailer", "size": (1920, 1080), "cold": 3, "cold_max": 15.0, "piece_max": 6.5,
                "act1": ["big", "big", "card", "big", "big", "card"], "act1_pair": ["big", "big", "big", "card", "big", "card"],
                "bites": 4, "shouts": 2,
                "rush_a": [1, 1, 2, 1, 1, 1], "rush_b": [1, 1, 1, 1, 2, 1, 1], "button": True, "head": 14, "least": 46.0},
    "teaser": {"label": "Teaser", "size": (1920, 1080), "cold": 2, "cold_max": 8.5, "piece_max": 5.0,
               "act1": ["big", "card", "big"], "act1_pair": ["big", "card", "big", "card"], "bites": 1, "shouts": 0,
               "rush_a": [1, 1, 1, 1, 1, 1, 2, 1], "rush_b": [], "button": True, "head": 10, "least": 21.0},
    "phone": {"label": "Phone", "size": (1080, 1920), "cold": 1, "cold_max": 4.6, "piece_max": 4.6,
              "act1": ["big", "card"], "act1_pair": ["big", "card", "big", "card"], "bites": 1, "shouts": 1,
              "rush_a": [1, 1, 2, 1, 1], "rush_b": [1, 1, 1], "button": True, "head": 0, "least": 17.5},
}

FEEL = set("""love loved loves heart hate fault sorry world dead die dying kill killed never always remember
forgive broke broken crush destroy passion passions afraid scared freaked nightmare nightmares change changed
lesson trust lie lied alone home end ending fight war save lost lose believe dream fear hope truth promise
sacrifice family revenge blood power free chance everything nothing life death together gone wrong worse forgot
forget mistake heart enemy future past ready time stop run hurt saved jerk admit whatever stupid idiot liar shut
betray left leaving blade sword dark darkness shadow innocent quest hunter hunt dangerous danger closer kindred
spirit soul dawn night legend fate destiny fire rise fall last memory memories earth lesson learned forever
secret secrets journey survive monster beast dragon hero brave courage cold storm curse wild""".split())
# everyday words that make a line read flat on a title card ("we're almost done", "sit still")
PLAIN = set("""almost just really maybe gonna wanna okay ok yeah yep guys thing things stuff sit nice pretty kinda
got totally actually anyway cool fine sure um uh hey ow""".split())
TAGS = {"you know", "right", "okay", "ok", "huh", "man", "then", "though", "yeah", "please", "you see"}
FILLER = set("""i you he she it we they me him us them all just so very too then there here this what who
no yes oh not""".split())
SPLIT_BEFORE = set("than to when until but and if because before after where who what for or while unless".split())
STIFF_END = set("""a an the to and or but so if than that these those my your his our their its is are was were
be been has have had will would can could should must not of in on at with from""".split())
ORDER = set("""remind be look listen go move come tell stop let get run don't do take give help wait hold leave
find show keep follow trust think remember forget say abort shoot fire hurry""".split())
SWEAR = set("dick damn hell shit fuck fucking ass asses bastard crap bitch bloody".split())
DANGLING = set("""a an the to and or but so if than that these those my your his her our their its""".split())
NEEDS_OBJECT = set("""see know do get be have go find say tell make take""".split())
LEAD_INS = set("well oh look listen so now okay ok yeah hey man and but um uh shh shhh sh psst hmm ah ahh".split())
NOT_NAME = {"I", "I'm", "I'll", "I've", "I'd", "OK", "Okay", "God", "Oh", "No", "Yes"}
WORD = re.compile(r"[A-Za-z][A-Za-z'’]*")


# ------------------------------------------------------------------ candidates
def _words(text: str) -> list[str]:
    return WORD.findall(text)


def _clip(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def _has_name(text: str) -> bool:
    ws = text.replace("—", " ").split()
    for i, w in enumerate(ws):
        bare = w.strip(".,!?;:\"'()…")
        if not bare or bare in NOT_NAME or not bare[0].isupper():
            continue
        if i > 0 and not ws[i - 1].endswith((".", "!", "?")):
            return True
        if i == 0 and w.endswith(","):         # "Tom, there she is."
            return True
    return False


def _first_has_comma(text: str) -> bool:
    """'Look, Celia.' and 'Listen, ...' are lead-ins, not orders."""
    first = text.strip().split(" ", 1)[0]
    return first.endswith(",")


def line_feats(p: dict, duration: float) -> dict:
    """What a spoken piece is like, as numbers about 0..1 (see taste.PRIOR for how each counts)."""
    text = p["text"]
    ws = [w.lower().replace("’", "'") for w in _words(text)]
    n = len(ws)
    first = ws[0] if ws else ""
    pos = p["start"] / max(duration, 1.0)
    return {
        "clean": _clip((p["clean_db"] - 3.0) / 12.0, -0.5, 1.0),
        "sure": _clip(p["prob"]),
        "short": 1.0 if 3 <= n <= 8 else (0.6 if n == 2 else (0.5 if 9 <= n <= 12 else 0.0)),
        "long": 1.0 if 8 <= n <= 18 else (0.5 if 6 <= n <= 22 else 0.0),
        "dur": _clip((p["end"] - p["start"]) / 6.0),
        "question": 1.0 if text.rstrip().endswith("?") else 0.0,
        "exclaim": 1.0 if "!" in text else 0.0,
        "you": 1.0 if any(w in ("you", "you're", "your", "you'll", "you've") for w in ws) else 0.0,
        "me": 1.0 if any(w in ("i", "i'm", "me", "my", "i've", "i'll") for w in ws) else 0.0,
        "feel": _clip(sum(1 for w in ws if w in FEEL) / 2.0),
        "order": 1.0 if first in ORDER and not _first_has_comma(text) else 0.0,
        "name": 1.0 if _has_name(text) else 0.0,
        "swear": 1.0 if any(w in SWEAR for w in ws) else 0.0,
        "turn": 1.0 if " but " in f" {' '.join(ws)} " else 0.0,
        "loud": _clip((p["level_db"] + 20.0) / 12.0),
        "early": _clip(1.0 - pos),
        "number": 1.0 if re.search(r"\d", text) else 0.0,
        "trail": 1.0 if (text.rstrip().endswith(("...", "…")) or (text[:1].islower())) else 0.0,
        "single": 1.0 if n <= 1 else 0.0,
        "plain": _clip(sum(1 for w in ws if w in PLAIN) / 1.5),
        "echo": 1.0 if _echoes(text, ws) else 0.0,
    }


def _echoes(text: str, ws: list[str]) -> bool:
    """A line that says the same thing twice ("Sorry. Sorry.", "You'll see. You'll see."): in a scene it
    plays, but as a line on its own under the music it sounds like a stammer."""
    said = [re.sub(r"[^a-z' ]", "", x.lower()).strip() for x in re.split(r"[.!?]+", text)]
    said = [x for x in said if x]
    if len(said) >= 2 and len(set(said)) < len(said):
        return True
    return len(ws) <= 6 and any(ws.count(w) >= 2 for w in set(ws) if w not in FILLER and len(w) > 2)


def shot_feats(s: dict, duration: float) -> dict:
    pos = s["start_s"] / max(duration, 1.0)
    move = _clip(s["motion_mean"] / 0.04)
    return {
        "lit": _clip((s["bright"] - 0.12) / 0.3),
        "colour": _clip(s["sat"] / 0.5),
        "move": move,
        "burst": _clip(s["motion_peak"] / 0.08),
        "calm": 1.0 - move,
        "talk": _clip(s["speech"]),
        "long": _clip(s["seconds"] / 4.0),
        "dark": 1.0 if s["dark"] else 0.0,
        "early": _clip(1.0 - pos),
        "late": _clip(pos),
    }


def _ok_line(ln: dict) -> bool:
    if ln.get("prob", 0) < 0.5 or ln["end"] - ln["start"] < 0.25:
        return False
    return bool(_words(ln["text"]))


def _timing_ok(words: list[dict], start: float, end: float) -> bool:
    """False when Whisper's word times around a piece look squashed (a word with no length, or one jammed
    against the line): then the in-point could clip the first word, so the piece is not used for sound."""
    inside = [w for w in words if w["start"] >= start - 0.01 and w["end"] <= end + 0.01]
    if not inside or any(w["end"] - w["start"] < 0.03 for w in inside):
        return False
    if inside[0]["end"] - inside[0]["start"] < 0.06:
        return False
    before = [w for w in words if w["end"] <= start + 0.01 and w["start"] < start - 0.005]
    if before:
        b = max(before, key=lambda w: w["end"])
        if start - b["end"] < 0.08 and b["end"] - b["start"] < 0.06:
            return False
    return True


def candidates(st: dict) -> dict:
    """Spoken pieces (one to three neighbouring lines), the scenes they belong to, and the shots."""
    fps, dur = float(st["fps"]), float(st["duration"])
    credit_spans = [(s["start"] / fps, s["end"] / fps) for s in st["shots"] if s.get("credits")]

    def in_credits(t0: float, t1: float) -> bool:
        return any(a <= t0 < b or a < t1 <= b for a, b in credit_spans)

    lines = [dict(ln) for ln in st["lines"] if _ok_line(ln) and not in_credits(ln["start"], ln["end"])]
    scene = 0
    for i, ln in enumerate(lines):
        if i and ln["start"] - lines[i - 1]["end"] > SCENE_GAP:
            scene += 1
        ln["scene"], ln["i"] = scene, i
    scene_last = {}
    for ln in lines:
        scene_last[ln["scene"]] = ln["i"]
    pieces = []
    for i in range(len(lines)):
        for j in range(i, min(i + 3, len(lines))):
            if j > i and (lines[j]["start"] - lines[j - 1]["end"] > JOIN_GAP or lines[j]["scene"] != lines[i]["scene"]):
                break
            group = lines[i:j + 1]
            start, end = group[0]["start"], group[-1]["end"]
            if end - start > 9.5:
                break
            secs = [max(0.05, g["end"] - g["start"]) for g in group]
            p = {"id": f"p{i}" if i == j else f"p{i}-{j}", "first": i, "last": j, "scene": group[0]["scene"],
                 "start": start, "end": end, "text": " ".join(g["text"].strip() for g in group),
                 "lines": [g["text"].strip() for g in group],
                 "n_words": sum(len(_words(g["text"])) for g in group),
                 "clean_db": sum(g["clean_db"] * s for g, s in zip(group, secs)) / sum(secs),
                 "level_db": max(g["level_db"] for g in group), "prob": min(g["prob"] for g in group),
                 "ends_scene": scene_last[group[-1]["scene"]] == j}
            p["feats"] = line_feats(p, dur)
            p["timing_ok"] = _timing_ok(st["words"], start, end)
            pieces.append(p)
    shots = []
    extra = 1 + max([int(s["index"]) for s in st["shots"]] or [0])
    for s in st["shots"]:
        if s.get("credits"):
            continue
        for part in _parts(st, s):
            if part is not s:
                part["index"], extra = extra, extra + 1
            part = dict(part, start_s=part["start"] / fps, end_s=part["end"] / fps)
            part["feats"] = shot_feats(part, dur)
            shots.append(part)
    return {"lines": lines, "pieces": pieces, "shots": shots, "duration": dur, "fps": fps}


def _parts(st: dict, s: dict) -> list[dict]:
    """A long take holds several moments (a camera move, a new action): one of LONG_SHOT seconds or more
    is offered as parts of about PART_SECONDS each, so a film made of a few long takes still gives a
    trailer enough different pictures. Each part is described from its own frames."""
    fps = float(st["fps"])
    if s["seconds"] < LONG_SHOT or st.get("motion") is None:
        return [s]
    n = int(s["seconds"] // PART_SECONDS)
    motion = np.asarray(st["motion"], dtype=np.float64)
    bright = np.asarray(st["bright"], dtype=np.float64)
    sat = np.asarray(st["sat"], dtype=np.float64)
    span = max(1, int(round(fps / 4)))
    edges = [int(round(s["start"] + (s["end"] - s["start"]) * i / n)) for i in range(n + 1)]
    out = []
    for a, b in zip(edges, edges[1:]):
        inner = motion[a + 1:b]
        if not len(inner):
            continue
        peak = float(np.convolve(inner, np.ones(span) / span, mode="valid").max()) if len(inner) >= span \
            else float(inner.mean())
        mean_b = float(bright[a:b].mean())
        out.append(dict(s, start=a, end=b, seconds=round((b - a) / fps, 3), part_of=s["index"],
                        motion_mean=round(float(inner.mean()), 4), motion_peak=round(peak, 4),
                        bright=round(mean_b, 4), sat=round(float(sat[a:b].mean()), 4), dark=mean_b < _study.DARK))
    return out or [s]


# ------------------------------------------------------------------ choosing
def _overlap(a0: float, a1: float, b0: float, b1: float, pad: float = 0.0) -> bool:
    return a0 < b1 + pad and b0 < a1 + pad


def _greedy(items: list, score, count: int, spacing: float, taken: list[tuple[float, float]], key=None) -> list:
    """Best-first, keeping `spacing` seconds between picks and away from what is already used."""
    key = key or (lambda x: (x["start"] if "start" in x and isinstance(x["start"], float) else x["start_s"],
                             x["end"] if "end" in x and isinstance(x["end"], float) else x["end_s"]))
    out = []
    for it in sorted(items, key=score, reverse=True):
        if len(out) >= count:
            break
        a, b = key(it)
        if any(_overlap(a, b, x0, x1, spacing) for x0, x1 in taken):
            continue
        out.append(it)
        taken.append((a, b))
    return sorted(out, key=lambda x: key(x)[0])


def _said(p: dict, texts: list[str]) -> bool:
    """True when this piece says much the same words as one already used (a line repeated later in a film)."""
    def key(text):
        ws = [w for w in _words(text.lower()) if len(w) >= 3]
        return set(ws) if len(ws) >= 2 else set(_words(text.lower()))
    mine = key(p["text"])
    if not mine:
        return False
    for t in texts:
        theirs = key(t)
        if theirs and len(mine & theirs) / min(len(mine), len(theirs)) >= 0.7:
            return True
    return False


def _card_clean(line: str) -> str | None:
    """A line made ready for a card: lead-ins ("Look,"), names ("Tom,") and tags (", you know") taken off;
    None when it is two sentences or trails off."""
    t = line.strip().strip('"').replace("…", "...")
    if t.endswith("...") or not t:
        return None
    parts = [x.strip() for x in t.split(",")]
    while len(parts) > 1 and (parts[0].lower() in LEAD_INS or _single_name(parts[0])):
        parts.pop(0)
    while len(parts) > 1 and (_single_name(parts[-1].rstrip(".!?"))
                              or parts[-1].rstrip(".!?").lower() in TAGS):
        parts.pop()
    t = ", ".join(parts).rstrip(".!")
    if "." in t.rstrip(".") or "!" in t:     # two sentences: not a card
        return None
    return t or None


def _cut_off(ws: list[str]) -> bool:
    last = ws[-1].lower()
    return last in DANGLING or (len(ws) >= 3 and ws[-2].lower() == "to" and last in NEEDS_OBJECT)


def _says_something(words: list[str]) -> bool:
    """True when some word here carries meaning (not only "at all", "of the", "to you")."""
    return any(w.strip(",.!?").lower().replace("’", "'") not in STIFF_END | FILLER for w in words)


def card_text(line: str) -> str | None:
    """A title card made from one of the film's own lines: lead-in words and names taken off, 2 to 5 words."""
    t = _card_clean(line)
    if not t:
        return None
    ws = _words(t)
    if not 2 <= len(ws) <= 5 or _cut_off(ws):
        return None                       # "You've only failed to see": the thought is cut off
    return t


def card_pair(line: str, strict: bool = True) -> tuple[str, str] | None:
    """One line told across two cards with a shot between them, the way trailers build a sentence
    ("You are closer" ... "than you know"). Split at a comma or before a joining word, never after
    "the", "to" or "has", each half 2 to 5 words. None when the line does not split well."""
    t = _card_clean(line)
    if not t or t.rstrip().endswith("?"):
        return None
    toks = t.split()
    if not 5 <= len(_words(t)) <= 8 or len(toks) != len(_words(t)) or _cut_off(_words(t)):
        return None                       # four words or fewer read best on one card
    best, best_score = None, -1.0
    for k in range(2, len(toks) - 1):
        a, b = toks[:k], toks[k:]
        if not (2 <= len(a) <= 4 and 2 <= len(b) <= 5):
            continue
        end = a[-1].rstrip(",").lower().replace("’", "'")
        if end in STIFF_END or (strict and not (_says_something(a) and _says_something(b))):
            continue                      # never "No, nothing" ... "at all": each card must say something
        score = (2.0 if a[-1].endswith(",") else 0.0) + (1.5 if b[0].lower() in SPLIT_BEFORE else 0.0)
        score += 0.3 * (len(b) >= len(a)) - 0.4 * abs(len(a) - len(b)) + 1.0
        if score > best_score:
            best, best_score = (" ".join(a).rstrip(","), " ".join(b)), score
    if not best or best[0].lower() == best[1].lower():
        return None
    return best


def user_cards(text: str | None) -> list[dict]:
    """The user's own words for the title cards (a tagline): "One village / one llama" is told across two
    cards with a shot between them; one line without a slash is split the same way when it splits well,
    else it is one card. Each card keeps at most 7 words."""
    parts = [" ".join(x.split()) for x in re.split(r"\s*[/|\n]\s*", text or "") if x.strip()][:2]
    if len(parts) == 1 and len(_words(parts[0])) > 5:
        parts = list(card_pair(parts[0], strict=False) or _halves(parts[0]) or parts)   # theirs to judge
    short = any(len(x.split()) > CARD_WORDS for x in parts)
    parts = [" ".join(x.split()[:CARD_WORDS]) for x in parts]
    extra = {"shortened": True} if short else {}
    if len(parts) == 2:
        return [{"text": parts[0], "from": "user", "pair": 1, **extra},
                {"text": parts[1], "from": "user", "pair": 2, **extra}]
    return [{"text": t, "from": "user", **extra} for t in parts]


CARD_WORDS = 7            # words on one card at most


def _halves(line: str) -> tuple[str, str] | None:
    """A tagline too long for card_pair, split in two at the best place a reader would pause (after a comma,
    before "and", "but", "when", never after "the" or "to"), each half fitting one card. None when it cannot."""
    toks = line.split()
    best, best_score = None, None
    for k in range(1, len(toks)):
        a, b = toks[:k], toks[k:]
        if len(a) > CARD_WORDS or len(b) > CARD_WORDS:
            continue
        end = re.sub(r"[^a-z']", "", a[-1].lower().replace("’", "'"))
        score = (2.0 if re.search(r"[,;:]$", a[-1]) else 0.0) + (1.5 if b[0].lower() in SPLIT_BEFORE else 0.0)
        score -= (3.0 if end in STIFF_END else 0.0) + 0.4 * abs(len(a) - len(b)) + (2.0 if min(len(a), len(b)) < 2 else 0)
        if best_score is None or score > best_score:
            best, best_score = (" ".join(a).rstrip(",;:"), " ".join(b)), score
    return best


def _single_name(s: str) -> bool:
    ws = s.split()
    return len(ws) == 1 and ws[0][:1].isupper() and ws[0] not in NOT_NAME


def choose(cands: dict, taste: Taste, counts: dict | None = None, avoid: set | None = None,
           avoid_shots: set | None = None) -> dict:
    """The rules' picks for every job; `counts` says how many of each the longest cut needs, `avoid` names
    pieces not to use for sound (e.g. ones the listening check could not hear in full), `avoid_shots` the
    shots not to show (e.g. ones with credits over the picture)."""
    c = {"cold": 3, "bites": int(round(taste.knob("bites"))), "shouts": 2, "cards": 2, "big": 4, "rush": 18}
    c.update(counts or {})
    avoid = set(avoid or ())
    dur = cands["duration"]
    shots = [s for s in cands["shots"] if s["index"] not in (avoid_shots or ())]
    all_pieces = cands["pieces"]
    pieces = [p for p in all_pieces if p.get("timing_ok", True) and p["id"] not in avoid]
    picks = {"cold": [], "bites": [], "shouts": [], "button": None, "cards": [], "big": [], "rush": [],
             "hook": None}

    # cold open: the best set of pieces from one early scene, in film order
    best, best_score = [], -1e9
    by_scene: dict[int, list] = {}
    for p in pieces:
        if p["start"] < 0.5 * dur and p["end"] - p["start"] <= FORMATS["trailer"]["piece_max"] and p["n_words"] >= 2:
            by_scene.setdefault(p["scene"], []).append(p)
    scene_lines: dict[int, int] = {}
    for ln in cands["lines"]:
        scene_lines[ln["scene"]] = scene_lines.get(ln["scene"], 0) + 1
    for scene, ps in by_scene.items():
        ps = sorted(ps, key=lambda p: taste.score("cold", p["feats"]), reverse=True)[:14]
        for k in range(min(c["cold"], len(ps)), 0, -1):
            for combo in itertools.combinations(ps, k):
                combo = sorted(combo, key=lambda p: p["start"])
                if any(combo[i + 1]["first"] <= combo[i]["last"] for i in range(len(combo) - 1)):
                    continue
                total = sum(p["end"] - p["start"] for p in combo)
                if total > FORMATS["trailer"]["cold_max"]:
                    continue
                s = sum(taste.score("cold", p["feats"]) for p in combo) + (0.6 if combo[-1]["ends_scene"] else 0.0)
                s += 0.15 * min(8, scene_lines.get(scene, 0))   # a real exchange, not two stray lines
                s -= 1.5 * (c["cold"] - k)            # fewer pieces than wanted counts against
                if s > best_score:
                    best, best_score = combo, s
            if best:
                break
    picks["cold"] = list(best)
    cold_scene = best[0]["scene"] if best else None
    hooks = [p for p in pieces if p["end"] - p["start"] <= FORMATS["phone"]["piece_max"] and p["n_words"] >= 3
             and p["start"] < 0.7 * dur and p["prob"] >= 0.7]
    if hooks:
        picks["hook"] = max(hooks, key=lambda p: taste.score("cold", p["feats"]) + taste.score("bite", p["feats"])
                            - 0.8 * p["feats"]["name"] - 1.2 * p["feats"]["early"])

    taken = [(p["start"], p["end"]) for p in picks["cold"]]
    scene_span = None
    if cold_scene is not None:
        ls = [ln for ln in cands["lines"] if ln["scene"] == cold_scene]
        scene_span = (ls[0]["start"], ls[-1]["end"])
        taken.append(scene_span)

    latest = taste.knob("latest")
    # shouts in the rush
    pool = [p for p in pieces if 0.3 * dur <= p["start"] <= latest * dur and p["end"] - p["start"] <= 2.6 and "!" in p["text"]
            and p["level_db"] >= -13.0 and p["prob"] >= 0.75 and p["n_words"] >= 2 and p["clean_db"] >= 2.0]
    picks["shouts"] = _greedy(pool, lambda p: taste.score("shout", p["feats"]), c["shouts"], 3.0, taken)
    if len(picks["shouts"]) < c["shouts"] and pieces:   # a quietly mixed film: louder than its own talking will do
        ids = {p["id"] for p in picks["shouts"]}
        usual = statistics.median(p["level_db"] for p in pieces)
        pool = [p for p in pieces if 0.2 * dur <= p["start"] <= latest * dur and p["end"] - p["start"] <= 2.6
                and "!" in p["text"] and p["level_db"] >= usual + 1.0 and p["prob"] >= 0.75 and p["n_words"] >= 2
                and p["clean_db"] >= 1.0 and p["id"] not in ids]
        picks["shouts"] += _greedy(pool, lambda p: taste.score("shout", p["feats"]), c["shouts"] - len(ids), 3.0, taken)

    # quote cards from lines not heard elsewhere: a short line on one card, or one line told across two
    cards, pairs = [], []
    for p in all_pieces:
        if p["first"] != p["last"] or p["prob"] < 0.85 or p["end"] > latest * dur:
            continue
        t = card_text(p["text"])
        if t:
            f = dict(p["feats"], short=1.0 if 2 <= len(_words(t)) <= 5 else 0.0, name=1.0 if _has_name(t) else 0.0)
            cards.append(dict(p, card=t, feats_card=f))
        two = card_pair(p["text"])
        if two and not _has_name(" ".join(two)):
            f = dict(p["feats"], short=1.0, name=0.0, pair=1.0)
            pairs.append(dict(p, card=two, feats_card=f))
    score = lambda p: taste.score("card", p["feats_card"])       # noqa: E731
    on_card = _greedy(cards, score, c["cards"], 5.0, list(taken))
    pairs = [p for p in pairs if not any(_overlap(p["start"], p["end"], a, b, 5.0) for a, b in taken)]
    top_pair = max(pairs, key=score, default=None)
    if top_pair and score(top_pair) > (score(on_card[0]) if on_card else -1e9):
        on_card = [top_pair]
        picks["cards"] = [{"text": top_pair["card"][0], "from": top_pair["id"], "pair": 1},
                          {"text": top_pair["card"][1], "from": top_pair["id"], "pair": 2}]
    else:
        picks["cards"] = [{"text": p["card"], "from": p["id"]} for p in on_card]
    on_cards = [(p["start"], p["end"]) for p in on_card]     # a line read on a card is not also heard

    def unread(p):
        return all(p["end"] <= a or p["start"] >= b for a, b in on_cards)

    def said():
        return ([q["text"] for q in picks["cold"] + picks["shouts"] + picks["bites"]]
                + [p["text"] for p in on_card])

    # bites: clear, meaningful lines from the middle of the film
    pool = [p for p in pieces if 0.12 * dur <= p["start"] <= (latest - 0.02) * dur and p["end"] - p["start"] <= 4.6
            and p["clean_db"] >= 3.0 and p["prob"] >= 0.7 and p["n_words"] >= 2 and unread(p)
            and not _said(p, said())]
    picks["bites"] = _greedy(pool, lambda p: taste.score("bite", p["feats"]), c["bites"], 10.0, taken)

    # the button: played dry after the music stops
    lo, hi = BUTTON_SECONDS
    pool = [p for p in pieces if lo <= p["end"] - p["start"] <= hi and p["prob"] >= 0.8 and p["clean_db"] >= 4.0
            and p["n_words"] >= 3 and p["end"] <= latest * dur and unread(p) and not _said(p, said())]
    if not pool:        # nothing short enough: the old, longer kind
        pool = [p for p in pieces if 2.0 <= p["end"] - p["start"] <= 9.5 and p["prob"] >= 0.8
                and p["clean_db"] >= 4.0 and p["n_words"] >= 5 and p["end"] <= latest * dur and unread(p)
                and not _said(p, said())]
    got = _greedy(pool, lambda p: taste.score("button", p["feats"]), 1, 2.0, taken)
    picks["button"] = got[0] if got else None

    # shots: big ones for act one, lively ones for the rush (not the shots the spoken bits already show)
    spoken = [(p["start"], p["end"]) for p in picks["cold"] + picks["bites"] + picks["shouts"]]
    if picks["button"]:
        spoken.append((picks["button"]["start"], picks["button"]["end"]))
    if scene_span:
        spoken.append(scene_span)
    pool = [s for s in shots if s["seconds"] >= 2.3 and 0.03 * dur <= s["start_s"] <= 0.8 * dur and not s["dark"]]
    # shots are kept apart in a long film so the cut spans it; a short film (a few minutes) has no room
    # for that, and any gap at all would rule out the shots next to each one used
    gap = _clip((dur - 240.0) / 360.0)
    picks["big"] = _greedy(pool, lambda s: taste.score("big", s["feats"]), c["big"], 10.0 * gap, list(spoken))
    used = list(spoken) + [(s["start_s"], s["end_s"]) for s in picks["big"]]
    pool = [s for s in shots if s["seconds"] >= 0.75 and 0.25 * dur <= s["start_s"] <= min(0.97, latest + 0.05) * dur
            and s["bright"] >= 0.1]
    picks["rush"] = _greedy(pool, lambda s: taste.score("rush", s["feats"]), c["rush"], 1.5 * gap, used)

    # spares, used only when a cut would come out too short: a film with little or no talk (no opening
    # scene, bites or button) is told by its pictures, so it needs more of them
    pool = [s for s in shots if s["seconds"] >= 2.0 and 0.03 * dur <= s["start_s"] <= 0.85 * dur and not s["dark"]]
    picks["spare_big"] = _greedy(pool, lambda s: taste.score("big", s["feats"]), 12, 5.0 * gap, list(used))
    used += [(s["start_s"], s["end_s"]) for s in picks["spare_big"]]
    pool = [s for s in shots if s["seconds"] >= 0.75 and 0.1 * dur <= s["start_s"] <= min(0.97, latest + 0.05) * dur
            and s["bright"] >= 0.1]
    picks["spare_rush"] = _greedy(pool, lambda s: taste.score("rush", s["feats"]), 16, 1.5 * gap, used)
    return picks


# ------------------------------------------------------------------ AI picks (optional)
def ask_ai(cands: dict, title: str, ask) -> dict | None:
    """Ask Claude (through `ask(prompt) -> str`) to choose; None when it fails or answers out of shape."""
    pieces = cands["pieces"]
    show = sorted(pieces, key=lambda p: (p["start"], p["last"] - p["first"]))
    rows = [f'{p["id"]} | {p["start"]:.1f}s | {p["end"] - p["start"]:.1f}s | clear {p["clean_db"]:.0f} dB | {p["text"]}'
            for p in show if p["prob"] >= 0.6][:400]
    prompt = (
        f"You are cutting a trailer for the film \"{title}\" from its own dialogue. Below are its spoken pieces "
        "(id | time in the film | length | how clear the speech is over music and effects | words).\n\n"
        + "\n".join(rows) + "\n\n"
        "Choose, using only ids from the list:\n"
        "- cold: 1 to 3 piece ids from ONE early scene, in film order, that set up the main relationship or "
        "conflict and end on a strong closing line (heard with natural sound before the music starts);\n"
        "- bites: 4 piece ids in film order, each under 4.5 s and clear, that tell the stakes when heard over music;\n"
        "- shouts: 2 short shouted piece ids from the action, heard in the fast cutting near the end;\n"
        "- button: 1 piece id, the funniest or most quotable line, played dry after the music stops;\n"
        "- cards: 2 title card lines of 2 to 5 words each, no character names, that read together pitch the "
        "film (for example \"THE WORLD IS ENDING\" then \"OVER A BREAKUP\"); do not spoil the ending.\n"
        "Never pick the same id twice. Reply with JSON only: "
        '{"cold": [...], "bites": [...], "shouts": [...], "button": "...", "cards": ["...", "..."]}')
    try:
        text = ask(prompt)
        m = re.search(r"\{.*\}", text, re.S)
        got = json.loads(m.group(0)) if m else None
    except Exception:
        return None
    if not isinstance(got, dict):
        return None
    ids = {p["id"]: p for p in pieces}

    def take(v, n):
        v = v if isinstance(v, list) else [v]
        out = [ids[x] for x in v if isinstance(x, str) and x in ids]
        return sorted(out, key=lambda p: p["start"])[:n]
    out = {"cold": take(got.get("cold"), 3), "bites": take(got.get("bites"), 6),
           "shouts": take(got.get("shouts"), 3)}
    b = take(got.get("button"), 1)
    out["button"] = b[0] if b else None
    cards = [str(x).strip()[:60] for x in (got.get("cards") or []) if isinstance(x, str) and 1 <= len(_words(str(x))) <= 7]
    out["cards"] = [{"text": t, "from": "ai"} for t in cards[:3]]
    if out["cold"] and len({p["scene"] for p in out["cold"]}) > 1:
        out["cold"] = [p for p in out["cold"] if p["scene"] == out["cold"][0]["scene"]]
    return out


def merge_ai(rule: dict, ai: dict | None, taste: Taste, cands: dict) -> dict:
    """Use the AI's picks where it gave good ones, and teach the rules from the difference."""
    if not ai:
        return rule
    out = dict(rule)
    for key, role in (("cold", "cold"), ("bites", "bite"), ("shouts", "shout")):
        if ai.get(key):
            good = [p["feats"] for p in ai[key]]
            bad = [p["feats"] for p in rule[key] if p["id"] not in {q["id"] for q in ai[key]}]
            taste.learn(role, good, bad, source="claude")
            out[key] = ai[key]
    if ai.get("button"):
        if rule.get("button") and rule["button"]["id"] != ai["button"]["id"]:
            taste.learn("button", [ai["button"]["feats"]], [rule["button"]["feats"]], source="claude")
        out["button"] = ai["button"]
    if ai.get("cards"):
        out["cards"] = ai["cards"]
    return out


# ------------------------------------------------------------------ placing on the music
def _word_edges(st: dict, t0: float, t1: float) -> tuple[float, float]:
    """(end of the last word before the piece, start of the first word after it): sound must not reach into them."""
    prev_end, next_start = -1e9, 1e9
    for w in st["words"]:
        if w["start"] < t0 - 0.005 and w["end"] > prev_end:
            prev_end = w["end"]
        if w["start"] >= t1 - 0.001 and w["start"] < next_start:     # a word starting right as the piece ends counts
            next_start = w["start"]
    return prev_end, next_start


def sound_window(st: dict, p: dict, taste: Taste) -> tuple[float, float]:
    """Seconds of the film's sound to use for a spoken piece: a little air around it, never part of another
    word if there is any gap, and never less than the whole of its own words."""
    prev_end, next_start = _word_edges(st, p["start"], p["end"])
    a0 = max(p["start"] - taste.knob("pre"), prev_end + 0.03, 0.0)
    a0 = min(a0, max(0.0, p["start"] - 0.02))
    a1 = min(p["end"] + taste.knob("tail"), next_start - 0.03, float(st["duration"]))
    a1 = max(a1, min(float(st["duration"]), p["end"] + 0.02))
    return round(a0, 3), round(a1, 3)


def _audio_frames(a0: float, a1: float, src: int, frames: int, fps: float) -> dict:
    """The sound window in seconds (exact) and in frames from the event's first frame (rounded outwards, for
    the timeline). audio_in can be below 0 and audio_out past the event's end: J- and L-cuts."""
    return {"a0": a0, "a1": a1, "audio_in": math.floor(a0 * fps) - src, "audio_out": math.ceil(a1 * fps) - src}


def clean_span(cuts: list[int], a: int, b: int) -> bool:
    """True when every cut inside [a, b) leaves at least MIN_PIECE frames on both sides (no flash)."""
    i = bisect_right(cuts, a)
    while i < len(cuts) and cuts[i] < b:
        if cuts[i] - a < MIN_PIECE or b - cuts[i] < MIN_PIECE:
            return False
        i += 1
    return True


def fit_fixed(st: dict, a0: float, a1: float, length: int, lead: int = LEAD) -> int | None:
    """First frame of a `length`-frame picture span for the sound [a0, a1] with no flash, or None.

    Best is the picture starting two frames before the sound; failing that the sound may start up to `lead`
    frames before the picture (heard under the shot before) or run up to LAG frames past it."""
    fps, cuts = float(st["fps"]), st["cuts"]
    first, last = math.floor(a0 * fps), math.ceil(a1 * fps)
    lo, hi = max(0, last - LAG - length), first + max(0, lead)
    want = first - 2
    order = sorted(range(lo, hi + 1), key=lambda p: (abs(p - want) + (0.5 if p > first else 0.0)))
    for p in order:
        if p + length <= int(st["frames"]) and clean_span(cuts, p, p + length):
            return p
    return None


def fit_free(st: dict, a0: float, a1: float, lead: int = LEAD) -> tuple[int, int]:
    """Picture span [p0, p1) for sound [a0, a1] when its length is free (cold open, button)."""
    fps, cuts = float(st["fps"]), st["cuts"]
    p0, p1 = max(0, math.floor(a0 * fps) - 2), min(int(st["frames"]), math.ceil(a1 * fps) + 2)
    for _ in range(6):
        changed = False
        i = bisect_right(cuts, p0)
        if i < len(cuts) and cuts[i] < p1 and cuts[i] - p0 < MIN_PIECE:
            c = cuts[i]
            # start on the cut when the sound may lead into it; otherwise keep enough of the shot before
            p0 = c if c - a0 * fps <= max(0, lead) else max(0, c - MIN_PIECE)
            changed = True
        j = bisect_left(cuts, p1) - 1
        if j >= 0 and cuts[j] > p0 and p1 - cuts[j] < MIN_PIECE:
            c = cuts[j]
            p1 = c if a1 * fps - c <= LAG else c + MIN_PIECE
            changed = True
        if not changed:
            break
    return p0, p1


class Grid:
    """The music's beats as frames of the cut: beat k of the body starts at frame at(k)."""

    def __init__(self, music: dict, fps: float, body0: int):
        self.music, self.fps, self.body0 = music, fps, body0
        beats = list(music["beats"])
        k0 = int(music["start_index"])
        self.t0 = beats[k0]
        self.rel = [b - self.t0 for b in beats[k0:]]
        self.period = 60.0 / float(music["bpm"])
        self.per_bar = int(music.get("per_bar", 4))

    def time(self, k: int) -> float:
        if k < len(self.rel):
            return self.rel[k]
        return self.rel[-1] + (k - len(self.rel) + 1) * self.period

    def at(self, k: int) -> int:
        return self.body0 + int(round(self.time(k) * self.fps))

    def frames(self, k: int, n: int) -> int:
        return self.at(k + n) - self.at(k)

    def beats_for(self, seconds: float, k: int) -> int:
        n = 1
        while self.time(k + n) - self.time(k) < seconds - 1e-6:
            n += 1
        return n

    def even_beats(self, seconds: float, least: float = 0.0) -> int:
        """The even number of beats (at least 2) closest to this many seconds at the music's tempo, and
        never shorter than `least` seconds."""
        n = max(2, 2 * int(seconds / self.period / 2 + 0.5))
        while n * self.period < least - 1e-6:
            n += 2
        return n

    @property
    def available(self) -> int:
        """How many beats of real music there are after the body starts."""
        return int(self.music.get("usable_beats", len(self.rel) - 1))


def plan(kind: str, picks: dict, st: dict, music: dict, taste: Taste, title: str, credit: str | None = None) -> dict:
    """Every event of one cut, in frames, ready for the cutter."""
    f = FORMATS[kind]
    fps = float(st["fps"])
    W, H = f["size"]
    ev: list[dict] = []
    notes: list[str] = []
    frame = 0

    def add(e: dict) -> None:
        nonlocal frame
        e["rec"] = frame
        ev.append(e)
        frame += e["frames"]

    def lag_before() -> int:
        """How far the sound of the event before runs past its picture (lead + lag must stay short)."""
        if not ev or ev[-1]["type"] != "film" or not ev[-1].get("sound"):
            return 0
        return max(0, ev[-1]["audio_out"] - ev[-1]["frames"])

    def spoken(p: dict, role: str, **kw) -> dict:
        a0, a1 = sound_window(st, p, taste)
        p0, p1 = fit_free(st, a0, a1, lead=LEAD - lag_before())
        return dict(type="film", role=role, src=p0, frames=p1 - p0, sound=True, line=p["text"],
                    clean_db=p["clean_db"], pick=p["id"], speech=[p["start"], p["end"]],
                    **_audio_frames(a0, a1, p0, p1 - p0, fps), **kw)

    # ---- cold open (or the phone's one-line hook)
    if f["head"]:
        add({"type": "black", "frames": f["head"]})
    cold = picks["cold"][-f["cold"]:] if f["cold"] < 3 else picks["cold"]
    if kind == "teaser" and len(picks["cold"]) >= 2:
        cold = [picks["cold"][0], picks["cold"][-1]]
    if kind == "phone":
        cold = [picks["hook"]] if picks.get("hook") else picks["cold"][:1]
    total = 0.0
    keep = []
    for p in cold:
        if total + (p["end"] - p["start"]) <= f["cold_max"] or not keep:
            keep.append(p)
            total += p["end"] - p["start"]
    for p in keep:          # the pieces flow into each other with dissolves (see smooth)
        add(spoken(p, "cold"))

    # ---- the body on the beat grid
    grid = Grid(music, fps, frame)
    body: list[tuple] = []                # (kind, beats, item)
    big = [s for s in picks["big"]]
    cards = list(picks["cards"])
    pace = taste.knob("pace")
    big_beats = grid.even_beats(BIG_SECONDS if pace < 1.25 else BIG_SECONDS / 2)    # same time at any tempo
    card_beats = grid.even_beats(CARD_SECONDS, least=1.9)
    bi = ci = 0
    paired = len(cards) >= 2 and cards[0].get("pair") == 1 and cards[1].get("pair") == 2
    for slot in f["act1_pair"] if paired else f["act1"]:
        if slot == "big" and bi < len(big):
            body.append(("big", big_beats, big[bi]))
            bi += 1
        elif slot == "card" and ci < len(cards):
            body.append(("card", card_beats, cards[ci]))
            ci += 1
    nb = f["bites"] if kind != "trailer" else int(round(taste.knob("bites")))
    heard = [(p["start"], p["end"]) for p in keep]      # a line already heard in the opening is not heard again
    fresh = [p for p in picks["bites"] if all(p["end"] <= a or p["start"] >= b for a, b in heard)]
    taken_idx = {x[2].get("index") for x in body if x[0] == "big"}
    accents = [s for s in picks.get("spare_big", []) if s.get("index") not in taken_idx]
    for i, p in enumerate(fresh[:nb]):
        if i and accents:      # never two lines back to back: a quick shot between them lets each one land
            body.append(("accent", grid.even_beats(ACCENT_SECONDS), accents.pop(0)))
        body.append(("bite", None, p))
    rush = list(picks["rush"])
    rush_used = 0
    scale = taste.knob("rush")

    def rush_slots(pattern):
        nonlocal rush_used
        n = max(0, int(round(len(pattern) * scale)))
        pat = (pattern * 3)[:n]
        for b in pat:
            if rush_used < len(rush):
                body.append(("rush", b, rush[rush_used]))
                rush_used += 1
    rush_slots(f["rush_a"])
    for p in [p for p in picks["shouts"] if all(p["end"] <= a or p["start"] >= b for a, b in heard)][:f["shouts"]]:
        body.append(("shout", None, p))
    rush_slots(f["rush_b"])
    _fill(body, f, picks, st, grid, taste, fps, frame, big_beats, credit is not None and kind == "trailer")

    def place(body: list) -> tuple[list[dict], int, list[str]]:
        k = 0
        placed: list[dict] = []
        notes: list[str] = []
        for kind_, beats, item in body:
            if kind_ in ("big", "rush", "accent"):
                n = grid.frames(k, beats)
                s = item
                src = _study.lively_window(st, s["start"], s["end"], n)
                if src is None:
                    continue
                placed.append(dict(type="film", role="big" if kind_ == "accent" else kind_, src=src, frames=n,
                                   sound=False, pick=f"s{s['index']}", beat=k, beats=beats))
                k += beats
            elif kind_ == "card":
                n = grid.frames(k, beats)
                placed.append(dict(type="card", kind="line", text=item["text"], frames=n, beat=k, beats=beats,
                                   pick=item.get("from")))
                k += beats
            else:   # a spoken bite or shout on the grid
                a0, a1 = sound_window(st, item, taste)
                beats_n = max(2, grid.beats_for(a1 - a0 + 0.08, k))
                src = None
                prev = placed[-1] if placed else None
                lead = LEAD - (max(0, prev["audio_out"] - prev["frames"]) if prev and prev.get("sound") else 0)
                for extra in (0, 1, 2):
                    n = grid.frames(k, beats_n + extra)
                    src = fit_fixed(st, a0, a1, n, lead=lead)
                    if src is not None:
                        beats_n += extra
                        break
                if src is None:
                    notes.append(f"Left out \"{item['text'][:40]}\": no clean way to cut it.")
                    continue
                n = grid.frames(k, beats_n)
                placed.append(dict(type="film", role=kind_, src=src, frames=n, sound=True, line=item["text"],
                                   clean_db=item["clean_db"], pick=item["id"], beat=k, beats=beats_n,
                                   speech=[item["start"], item["end"]], **_audio_frames(a0, a1, src, n, fps)))
                k += beats_n
        return placed, k, notes

    # a cut longer than the music loses its middle first (a bite and its accent, then an opening shot), so the
    # rush and its shouts, the climax, are kept; only then is anything taken off the end
    limit = grid.available
    placed, k, skipped = place(body)
    while k > limit:
        drop = _middle_to_drop(body)
        if drop is None:
            break
        for i in sorted(drop, reverse=True):
            body.pop(i)
        placed, k, skipped = place(body)
        notes.append("Shortened to fit the music.")
    notes.extend(skipped)
    # fit inside the music there is, then end on a bar line (where the music will stop dead)
    per_bar = grid.per_bar
    shots_by_pick = {f"s{s['index']}": s for s in picks["rush"] + picks["big"]}
    while k > limit and placed:
        k -= placed.pop()["beats"]
        notes.append("Shortened to fit the music.")
    while k % per_bar and placed:
        need = per_bar - k % per_bar
        if k + need > limit:
            k -= placed.pop()["beats"]
            continue
        if rush_used < len(rush):               # one more half-second shot
            s = rush[rush_used]
            rush_used += 1
            n = grid.frames(k, 1)
            src = _study.lively_window(st, s["start"], s["end"], n)
            if src is not None:
                placed.append(dict(type="film", role="rush", src=src, frames=n, sound=False,
                                   pick=f"s{s['index']}", beat=k, beats=1))
                k += 1
            continue
        last = placed[-1]                       # no shots left: hold the last silent shot longer
        sh = shots_by_pick.get(last.get("pick")) if last["type"] == "film" and not last["sound"] else None
        n_new = grid.frames(last["beat"], last["beats"] + need)
        src = _study.lively_window(st, sh["start"], sh["end"], n_new) if sh else None
        if src is None:
            k -= placed.pop()["beats"]
            continue
        last.update(src=src, frames=n_new, beats=last["beats"] + need)
        k += need
    for e in placed:
        add(e)
    body_beats = k
    music_events = []
    if music.get("kind") != "none" and body_beats:
        music_events.append({"at": grid.at(0), "src": grid.t0, "frames": grid.at(body_beats) - grid.at(0),
                             "fade_in": 0.004, "fade_out": 0.07, "role": "bed"})

    # ---- stop, black, the button, the title
    add({"type": "black", "frames": int(round(0.5 * fps))})
    if f["button"] and picks.get("button"):
        add(spoken(picks["button"], "button"))
        add({"type": "black", "frames": int(round(TITLE_GAP * fps))})    # a breath, then the title slams in
    tail_frames = int(round(grid.time(8) * fps)) if music.get("kind") != "none" else int(round(4 * fps))
    tail_at = frame
    add({"type": "card", "kind": "title", "text": title, "frames": tail_frames})
    if credit:
        add({"type": "card", "kind": "credit", "text": credit, "frames": tail_frames})
    if music.get("kind") != "none":
        music_events.append({"at": tail_at, "src": grid.t0, "frames": frame - tail_at, "fade_in": 0.004,
                             "fade_out": min(3.2, (frame - tail_at) / fps * 0.8), "role": "tail"})
    add({"type": "black", "frames": 8})
    for e in ev:
        if e["type"] == "film" and e.get("role") in PUSH_ROLES and e["frames"] >= 1.2 * fps:
            e["push"] = round(min(PUSH_MAX, PUSH_PER_SECOND * e["frames"] / fps + 0.01), 4)
    smooth(ev, st, fps, taste.knob("flow"))
    return {"kind": kind, "label": f["label"], "fps": fps, "size": [W, H], "events": ev, "music": music_events,
            "total": frame, "title": title, "notes": notes, "body_beats": body_beats,
            "bpm": music.get("bpm"), "music_kind": music.get("kind")}


def _middle_to_drop(body: list) -> list[int] | None:
    """What to take out of the body when the cut is longer than the music: the last spoken bite (with the
    quick shot before it) while two or more are left, then opening shots down to two, then the last spoken
    bite; None when only the climax would be left to cut (the end is trimmed then)."""
    bites = [i for i, x in enumerate(body) if x[0] == "bite"]
    if len(bites) >= 2:
        i = bites[-1]
        return [i - 1, i] if i and body[i - 1][0] == "accent" else [i]
    bigs = [i for i, x in enumerate(body) if x[0] == "big"]
    if len(bigs) > 2:
        cards = [i for i, x in enumerate(body) if x[0] == "card"]
        keep_near = {i - 1 for i in cards} | {i + 1 for i in cards}      # the shot between two halves of a line
        loose = [i for i in bigs if i not in keep_near] or bigs
        return [loose[-1]]
    if bites:
        i = bites[-1]
        return [i - 1, i] if i and body[i - 1][0] == "accent" else [i]
    return None


def _fill(body: list, f: dict, picks: dict, st: dict, grid: "Grid", taste: Taste, fps: float, head: int,
          big_beats: int, credit: bool) -> None:
    """A cut that would come out shorter than its format's least length (a film with little or no talk:
    no opening scene, bites, cards or button) gets a middle act of pictures from the spare shots: wide,
    slow shots first, then quicker two-beat ones, laid in after the opening shots and before the rush."""
    def beats(item) -> int:
        kind_, b, it = item
        if b is not None:
            return b
        a0, a1 = sound_window(st, it, taste)
        return max(2, grid.beats_for(a1 - a0 + 0.08, 0))

    def length(items) -> float:
        tail = 0.5 + 8 / fps + grid.time(8) * (2 if credit else 1)
        if f["button"] and picks.get("button"):
            tail += picks["button"]["end"] - picks["button"]["start"] + 0.4 + TITLE_GAP
        return head / fps + grid.time(sum(beats(x) for x in items)) + tail

    need = f.get("least", 0.0)
    if length(body) >= need:
        return
    used = {x[2].get("index") for x in body if x[0] in ("big", "rush", "accent")}
    slow = [s for s in picks.get("spare_big", []) if s.get("index") not in used]
    quick = [s for s in picks.get("spare_rush", []) if s.get("index") not in used]
    at = 0
    while at < len(body) and body[at][0] in ("big", "card"):    # after the opening shots and cards
        at += 1
    extra: list[tuple] = []

    def laid(extra: list) -> list:
        # in film order within each speed, slow ones first, then gathering pace
        extra = sorted([x for x in extra if x[0] == "big"], key=lambda x: x[2]["start"]) + \
            sorted([x for x in extra if x[0] == "rush"], key=lambda x: x[2]["start"])
        out = body[:at] + extra + body[at:]
        _build_up(out, grid)
        return out
    while length(laid(extra)) < need and (slow or quick):
        gap = need - length(laid(extra))
        if slow and (gap > 8.0 or not quick):
            extra.append(("big", big_beats, slow.pop(0)))
        else:
            pool = quick or slow
            extra.append(("rush", 2, pool.pop(0)))
    body[:] = laid(extra)


def _build_up(body: list, grid: "Grid") -> None:
    """With nothing said, the pictures tell the story, so the big shots before the rush run in the film's own
    order and speed up as they go: the first third held longer (wide, to set the world), the last third
    quicker, so the trailer gathers pace into the rush instead of ticking at one speed. Cards stay put."""
    slots = []
    for i, (kind_, b, it) in enumerate(body):
        if kind_ in ("rush", "shout", "bite", "button"):
            break
        if kind_ == "big":
            slots.append(i)
    n = len(slots)
    if n < 6:
        return
    shots = sorted((body[i][2] for i in slots), key=lambda it: it["start"])
    fps = getattr(grid, "fps", 24.0)
    for k, (i, it) in enumerate(zip(slots, shots)):
        sec = BIG_SECONDS * (1.5 if k < n / 3 else 0.625 if k >= 2 * n / 3 else 1.0)    # ~3 s, 2 s, ~1 s
        b, was = grid.even_beats(sec), body[i][1]
        while b > was and b * grid.period * fps + 16 > it["end"] - it["start"]:
            b -= 2                         # a shot held longer only if it has the frames (and some to dissolve)
        body[i] = ("big", b, it)


def dissolve(a: dict, b: dict, fps: float, flow: float = 1.0) -> int:
    """How many frames shot `a` takes to melt into shot `b` (0 for a straight cut). Long and soft where the
    trailer breathes (big shots, title cards), short where it races (the rush, shouts), so it flows without
    losing the beat. A dissolve sits centred on the cut, so every change still lands on its beat."""
    ra = a.get("role") or a.get("kind") or a["type"]
    rb = b.get("role") or b.get("kind") or b["type"]
    fast = {"rush", "shout"}
    slow = {"big", "line", "title", "credit"}
    if a["type"] == "black" or b["type"] == "black":
        d = 12 if (ra in ("title", "credit") or rb in ("title", "credit") or rb == "cold") else 8
        if a["type"] == "black" and rb == "title":       # the title lands on its hit, out of black
            d = 4
        if ra in fast or ra in ("bite", "big"):          # into the black when the music stops: quick
            d = 4
    elif ra in fast or rb in fast:
        d = 4
    elif ra in slow and rb in slow:
        d = 12
    elif ra == "cold" and rb == "cold":
        d = 8
    elif ra == "cold":                                    # the music comes in: soft but still a hit
        d = 6
    else:
        d = 10
    short = min(a.get("frames", 10 ** 6), b.get("frames", 10 ** 6)) * 24.0 / fps
    if a["type"] != "black" and b["type"] != "black" and short <= 30:
        d = min(d, max(4, int(short // 4)))      # a quick shot keeps most of its frames in the clear
    return int(round(d * flow * fps / 24.0 / 2)) * 2


def smooth(ev: list[dict], st: dict, fps: float, flow: float = 1.0) -> None:
    """Gives every change between two pieces a dissolve: sets x_out on the piece before and x_in on the piece
    after (half the dissolve each, in frames). The frames a dissolve borrows from past a piece's end or before
    its start (its handles) must come from the same shot, so a dissolve is shortened, or left a straight cut,
    where the film cuts away too soon. Every piece keeps at least a few frames of its own in the clear."""
    cuts, total = st["cuts"], int(st.get("frames") or 10 ** 9)
    keep_clear = 2
    for a, b in zip(ev, ev[1:]):
        if a["type"] == "black" or b["type"] == "black":
            # to or from black: a fade inside the picture itself, which borrows nothing from the film
            if a["type"] == "black" and b["type"] != "black":
                b["fade_in"] = max(0, min(dissolve(a, b, fps, flow), b["frames"] - keep_clear))
            elif b["type"] == "black" and a["type"] != "black":
                a["fade_out"] = max(0, min(dissolve(a, b, fps, flow), a["frames"] - a.get("x_in", 0) - a.get("fade_in", 0)
                                           - keep_clear))
            continue
        h = dissolve(a, b, fps, flow) // 2
        h = max(0, min(h, a["frames"] - a.get("x_in", 0) - a.get("fade_in", 0) - keep_clear,
                       (b["frames"] - keep_clear) // 2))
        while h > 0:
            ok = True
            if a["type"] == "film":
                end = a["src"] + a["frames"]
                ok = end + h <= total and clean_span(cuts, a["src"] - a.get("x_in", 0), end + h) \
                    and not _cut_in(cuts, end, end + h)
            if ok and b["type"] == "film":
                ok = b["src"] - h >= 0 and clean_span(cuts, b["src"] - h, b["src"] + b["frames"]) \
                    and not _cut_in(cuts, b["src"] - h + 1, b["src"] + 1)
            if ok:
                break
            h -= 1
        if h > 0:
            a["x_out"] = h
            b["x_in"] = h
        else:
            # the film cuts away right at the edge, so nothing can be borrowed: dip through black instead
            # (each side fades inside its own frames), which still flows where a straight cut would jolt
            k = max(1, dissolve(a, b, fps, flow) // 2) if flow > 0 else 0
            a_room = a["frames"] - a.get("x_in", 0) - a.get("fade_in", 0) - keep_clear
            b_room = (b["frames"] - keep_clear) // 2
            if k and a_room > 0 and b_room > 0:
                a["fade_out"] = min(k, a_room)
                b["fade_in"] = min(k, b_room)


def _cut_in(cuts: list[int], a: int, b: int) -> bool:
    """True when a shot starts at any frame in [a, b)."""
    i = bisect_left(cuts, a)
    return i < len(cuts) and cuts[i] < b


def summary(p: dict) -> list[str]:
    """The cut in plain words, one line per event (for the report and for checking by eye)."""
    fps = p["fps"]
    out = []
    for e in p["events"]:
        t = f"{e['rec'] / fps:6.2f}s {e['frames'] / fps:5.2f}s"
        if e["type"] == "film":
            what = f"film {e['src'] / fps:7.2f}s {e['role']}"
            if e.get("line"):
                what += f'  "{e["line"]}"'
        elif e["type"] == "card":
            what = f"card {e['kind']}: {e['text']}"
        else:
            what = "black"
        out.append(f"{t}  {what}")
    return out
