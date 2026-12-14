"""Cutline's taste: how much each quality of a line or a shot counts when it chooses, and how that changes.

Every candidate (a spoken line, a shot) is described by a few plain numbers ("features": how clear the
speech is, whether it is a question, how much the picture moves...). For each job in the trailer (the cold
open, a spoken bite under the music, the last funny line, a big opening shot, a half-second shot in the
rush...) a set of weights says how much each feature counts. The weights start from rules an editor would
give, are tuned by the lessons shipped with the app, and then keep learning on the user's own computer:

- when Claude is connected, from Claude's picks (so the rules slowly learn to choose like Claude and the
  app needs Claude less and less),
- from the user's "Good" / "Not quite" on each cut,
- from an editor's polished timeline dropped back in (what they kept, cut and added).

Learning is a small pairwise update (the picked candidate should score above the one passed over), pulled
gently back towards the starting rules so one odd film cannot undo them.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
from pathlib import Path

VERSION = 1

# The editor's rules: what each job in a trailer wants. Features are roughly 0..1 (see brain.py).
PRIOR: dict[str, dict[str, float]] = {
    # three short spoken pieces from one early scene, natural sound, before the music
    "cold": {"clean": 1.2, "sure": 1.0, "short": 0.6, "question": 0.5, "exclaim": 0.4, "you": 0.5,
             "name": 0.5, "feel": 0.6, "early": 1.6, "trail": -1.5, "number": -1.0, "single": -0.8,
             "dur": -0.2},
    # a line heard over the music (it has to be clear and mean something on its own)
    "bite": {"clean": 0.7, "sure": 1.0, "short": 0.8, "feel": 1.2, "order": 0.7, "you": 0.4, "name": 0.3,
             "question": 0.3, "exclaim": 0.0, "trail": -1.5, "number": -1.0, "single": -0.8, "loud": -0.5,
             "dur": -0.3, "plain": -0.6, "echo": -0.8},
    # a shouted line in the rush near the end
    "shout": {"exclaim": 1.0, "loud": 1.0, "feel": 0.8, "clean": 0.6, "sure": 0.8, "short": 0.6,
              "single": -0.5, "number": -1.0, "trail": -1.5},
    # the line played dry after the music stops: usually the funniest or most quotable one
    "button": {"long": 1.0, "turn": 0.9, "swear": 0.7, "me": 0.4, "name": 0.4, "clean": 1.0, "sure": 1.2,
               "feel": 0.5, "question": -0.2, "exclaim": -0.2, "trail": -2.0, "number": -1.0, "plain": -1.0,
               "echo": -0.6},
    # words for a title card taken from the film's own lines (when no AI writes them)
    # ("pair": one line told across two cards with a shot between, the way trailers build a sentence)
    "card": {"short": 1.0, "sure": 1.5, "feel": 1.0, "question": -0.5, "exclaim": -0.3, "name": -1.0,
             "you": -0.3, "me": -0.5, "trail": -2.0, "number": -1.0, "single": -1.0, "plain": -1.5,
             "pair": 0.4},
    # big opening shots: lit, colourful, some movement, nobody talking
    "big": {"lit": 1.0, "colour": 0.6, "move": 0.4, "calm": 0.2, "talk": -0.8, "long": 0.5, "dark": -2.0,
            "early": 0.3},
    # half-second shots in the rush: as much movement as possible
    "rush": {"move": 1.2, "burst": 0.8, "lit": 0.5, "colour": 0.3, "talk": -0.4, "dark": -1.5, "late": 0.3},
}

# Settings of the cut itself that feedback can move (with the range each may move in).
KNOBS: dict[str, tuple[float, float, float]] = {
    "pace": (1.0, 0.7, 1.5),        # >1: shorter shots in the opening act
    "bites": (4.0, 2.0, 6.0),       # spoken bites in the middle act of the trailer
    "rush": (1.0, 0.6, 1.6),        # share of half-second shots in the last act
    "bed_db": (-18.0, -24.0, -13.0),  # music level under the cut
    "pre": (0.12, 0.04, 0.4),       # seconds kept before a line starts
    "tail": (0.3, 0.1, 0.8),        # seconds kept after a line ends
    "latest": (0.9, 0.6, 0.97),     # how far into the film lines and shots may come from (less: fewer spoilers)
    "flow": (1.0, 0.0, 2.0),        # length of the dissolves between shots (0: straight cuts, 2: twice as long)
}

PULL = 0.04      # how strongly each lesson pulls the weights back towards the rules
RATE = 0.25      # how big one lesson is
LIMIT = 4.0      # no weight may grow past this


def home() -> Path:
    """Cutline's own folder (settings, lessons, the film cache)."""
    if os.environ.get("CUTLINE_HOME"):
        return Path(os.environ["CUTLINE_HOME"])
    if os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "Cutline"


SEED = Path(__file__).resolve().parent / "lessons" / "taste.json"


def _sig(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, x))))


class Taste:
    """Load with ``Taste.load()``; ``save()`` writes the user's own copy."""

    def __init__(self, weights: dict | None = None, knobs: dict | None = None, path: Path | None = None,
                 log: list | None = None, lessons: int = 0):
        self.weights = {r: dict(w) for r, w in (weights or PRIOR).items()}
        for r, w in PRIOR.items():          # a rule added since these weights were saved starts at its prior
            mine = self.weights.setdefault(r, dict(w))
            for k, v in w.items():
                mine.setdefault(k, v)
        self.knobs = {k: float((knobs or {}).get(k, v[0])) for k, v in KNOBS.items()}
        self.path = path
        self.log = list(log or [])[-200:]
        self.lessons = int(lessons)

    # ------------------------------------------------------------------ files
    @classmethod
    def load(cls, path: Path | None = None) -> "Taste":
        """The user's own taste if there is one, else the shipped lessons, else the plain rules."""
        path = path or home() / "taste.json"
        for p in (path, SEED):
            try:
                d = json.loads(Path(p).read_text(encoding="utf-8"))
                if d.get("version") == VERSION:
                    return cls(d.get("weights"), d.get("knobs"), path, d.get("log"), d.get("lessons", 0))
            except (OSError, ValueError, AttributeError):
                continue
        return cls(path=path)

    def to_dict(self) -> dict:
        return {"version": VERSION, "weights": self.weights, "knobs": self.knobs, "lessons": self.lessons,
                "log": self.log[-200:]}

    def save(self, path: Path | None = None) -> Path:
        path = Path(path or self.path or home() / "taste.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")
        os.replace(tmp, path)
        self.path = path
        return path

    # ------------------------------------------------------------------ choosing
    def score(self, role: str, feats: dict) -> float:
        w = self.weights.get(role, {})
        return float(sum(w.get(k, 0.0) * float(v) for k, v in feats.items()))

    def knob(self, name: str) -> float:
        return self.knobs.get(name, KNOBS[name][0])

    # ------------------------------------------------------------------ learning
    def learn(self, role: str, good: list[dict], bad: list[dict], source: str = "", strength: float = 1.0) -> int:
        """The `good` candidates should have scored above the `bad` ones. Returns how many pairs taught something."""
        if role not in self.weights or not good or not bad:
            return 0
        w, prior = self.weights[role], PRIOR.get(role, {})
        taught = 0
        rate = RATE * strength / max(1, len(good) * len(bad)) ** 0.5
        for g in good:
            for b in bad:
                margin = self.score(role, g) - self.score(role, b)
                push = 1.0 - _sig(margin)          # nothing to learn when the good one already wins clearly
                if push < 0.05:
                    continue
                taught += 1
                for k in set(g) | set(b):
                    d = float(g.get(k, 0.0)) - float(b.get(k, 0.0))
                    if d:
                        w[k] = w.get(k, 0.0) + rate * push * d
        for k in list(w):                          # stay near the editor's rules
            w[k] -= PULL * strength * (w[k] - prior.get(k, 0.0))
            w[k] = max(-LIMIT, min(LIMIT, w[k]))
        if taught:
            self.lessons += 1
            self.log.append({"t": int(time.time()), "role": role, "source": source, "pairs": taught})
        return taught

    def nudge(self, name: str, by: float, source: str = "") -> float:
        """Move one setting of the cut (e.g. pace) within its range."""
        _, lo, hi = KNOBS[name]
        self.knobs[name] = max(lo, min(hi, self.knob(name) + by))
        self.log.append({"t": int(time.time()), "knob": name, "by": by, "source": source})
        return self.knobs[name]
