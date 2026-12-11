"""The learning memory: every correction becomes a lesson the app applies by itself.

Whenever Claude, the local model or a person corrects a machine breakdown or a
machine subtitle draft, the difference is saved as lessons:

- breakdown: items the tool flags wrongly (drop), items it files under the wrong
  department (move), and items it misses although the script names them (add,
  with the words in the script that call for them);
- subtitles: words the speech model keeps mishearing (replace).

A lesson is applied only once it has been seen often enough (``MIN_SEEN``) and
was not contradicted more often than confirmed, so one odd correction never
changes later jobs. Lessons live in the user's own folder; the app also ships
the lessons Claude learned on the example scripts (``toolkit/lessons/``).
"""
from __future__ import annotations

import difflib
import json
import os
import re
from pathlib import Path

SEED_DIR = Path(__file__).resolve().parent / "lessons"
MIN_SEEN = 2
NOT_A_TRIGGER = {"a", "an", "the", "of", "and", "or", "in", "on", "at", "to", "his", "her", "their", "its",
                 "with", "from", "for", "by", "into", "up", "down", "out", "off", "over", "some", "one", "two"}


def app_home() -> Path:
    """The app's own folder for settings and lessons. The app used to be called Production Toolkit:
    the first time the renamed app runs, that older folder is copied over, so nothing is lost."""
    import sys
    base = Path(os.environ.get("APPDATA") or (Path.home() / "Library" / "Application Support"
                                              if sys.platform == "darwin" else Path.home() / ".config"))
    home, old = base / "Scriptline", base / "ProductionToolkit"
    if old.is_dir() and not home.exists():
        import shutil
        try:
            shutil.copytree(old, home)
        except Exception:  # a half copy would hide the old settings for good: start clean instead
            shutil.rmtree(home, ignore_errors=True)
    return home


def store_dir() -> Path:
    if os.environ.get("TOOLKIT_LESSONS_DIR"):
        return Path(os.environ["TOOLKIT_LESSONS_DIR"])
    return app_home() / "lessons"


def _empty() -> dict:
    return {"breakdown": {"drop": {}, "keep": {}, "move": {}, "add": {}}, "subtitles": {}, "jobs": 0}


def _merge(into: dict, other: dict) -> None:
    for kind in ("drop", "keep", "move", "add"):
        for k, v in other.get("breakdown", {}).get(kind, {}).items():
            cur = into["breakdown"][kind].setdefault(k, {"n": 0, "scripts": []})
            cur["n"] += v["n"]
            cur["scripts"] = sorted(set(cur["scripts"]) | set(v["scripts"]))
            for extra in ("to", "item"):
                if extra in v:
                    cur[extra] = v[extra]
    for lang, pairs in other.get("subtitles", {}).items():
        mine = into["subtitles"].setdefault(lang, {})
        for k, v in pairs.items():
            cur = mine.setdefault(k, {"n": 0, "to": v["to"], "kept": 0, "jobs": []})
            cur["n"] += v["n"]
            cur["kept"] += v.get("kept", 0)
            cur["to"] = v["to"]
            cur["jobs"] = sorted(set(cur.get("jobs", [])) | set(v.get("jobs", [])))
    into["jobs"] = into.get("jobs", 0) + other.get("jobs", 0)


class Lessons:
    """Load with ``Lessons.load()``; ``save()`` writes only the user's own lessons."""

    def __init__(self, own: dict | None = None, seed: dict | None = None, path: Path | None = None):
        self.own = own or _empty()
        self.path = path or store_dir() / "lessons.json"
        self.all = _empty()
        _merge(self.all, seed or _empty())
        _merge(self.all, self.own)

    @classmethod
    def load(cls, path: Path | None = None, use_seed: bool = True) -> "Lessons":
        path = path or store_dir() / "lessons.json"
        own = _empty()
        if path.is_file():
            try:
                _merge(own, json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        seed = _empty()
        if use_seed and SEED_DIR.is_dir():
            for f in sorted(SEED_DIR.glob("*.json")):
                if f.resolve() == path.resolve():
                    continue  # writing the shipped lessons themselves
                try:
                    _merge(seed, json.loads(f.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
        return cls(own, seed, path)

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.own, indent=1, ensure_ascii=False), encoding="utf-8")
        return self.path

    def _record(self, kind: str, key: str, script: str, **extra) -> None:
        for d in (self.own, self.all):
            cur = d["breakdown"][kind].setdefault(key, {"n": 0, "scripts": []})
            cur["n"] += 1
            if script not in cur["scripts"]:
                cur["scripts"].append(script)
            cur.update(extra)

    def count(self) -> int:
        b = self.all["breakdown"]
        return sum(self._trusted(k, v, kind) for kind in ("drop", "move", "add") for k, v in b[kind].items()) + \
            sum(_sub_trusted(v) for p in self.all["subtitles"].values() for v in p.values())

    def _trusted(self, key: str, v: dict, kind: str) -> bool:
        if v["n"] < MIN_SEEN:
            return False
        if kind in ("drop", "move"):
            kept = self.all["breakdown"]["keep"].get(key, {"n": 0})["n"]
            if v["n"] <= kept:
                return False
            if key.startswith("cast|") and len(v["scripts"]) < 2:
                return False  # a character's name is only "wrong" if that happens in several scripts
        return True


def _sub_trusted(v: dict) -> bool:
    """A mishearing is fixed automatically only after it was corrected in two different
    videos (a character's name in one film is no rule for the next) and more often than kept."""
    return v["n"] >= MIN_SEEN and len(v.get("jobs", [])) >= 2 and v["n"] > v.get("kept", 0)


# ------------------------------------------------------------------ breakdown
def _norm(item: str) -> str:
    item = re.sub(r"\s*\((?:non-speaking|featured)\)", "", item, flags=re.I)
    return re.sub(r"\s+", " ", item).strip(" .,;:").lower()


def _core(item: str) -> str:
    """The words a script would use for an item: 'Torch (lit)' -> 'torch', 'Two Nurses' -> 'nurses'."""
    s = re.sub(r"\([^)]*\)", "", item.lower())
    s = re.sub(r"^(?:\d+[-–]?\d*|two|three|four|five|six|several|a few|many|a dozen)\s+", "", s.strip())
    return re.sub(r"\s+", " ", s).strip(" .,;:")


def _trigger(item: str, text: str, cat: str = "props") -> str | None:
    """The words in the scene that call for this item, when the script names it."""
    if ":" in item:
        return None  # "Rosie: apron" belongs to one character in one script
    core = _core(item)
    words = core.split()
    if not words or len(words) > 4 or all(w in NOT_A_TRIGGER for w in words):
        return None
    low = text.lower()
    if re.search(rf"\b{re.escape(core)}\b", low):
        return core
    if len(words) > 1 and core.endswith("s") and re.search(rf"\b{re.escape(core[:-1])}\b", low):
        return core[:-1]
    last = words[-1]  # "Battered Torch" in the breakdown, "torch" in the script
    if cat not in SENTENCE_CATS and len(words) == 2 and last not in NOT_A_TRIGGER and len(last) > 3 and re.search(rf"\b{re.escape(last)}\b", low):
        return last
    return None


SENTENCE_CATS = ("sfx", "vfx", "stunts", "makeup", "sound", "notes")


def learn_breakdown(lessons: Lessons, script_name: str, scene_texts: dict[str, str],
                    draft: list, final: list) -> int:
    """Compare the machine breakdown with the corrected one, scene by scene. Returns lessons recorded."""
    by_label = {s.label: s for s in final}
    n = 0
    for d in draft:
        f = by_label.get(d.label)
        if f is None:
            continue
        text = scene_texts.get(d.label, "")
        final_items = [(c, x.lower()) for c, items in f.elements.items() for x in items]
        draft_cores = [_core(x) for items in d.elements.values() for x in items if _core(x)]

        def contains(big: str, small: str) -> bool:
            return bool(small) and re.search(rf"\b{re.escape(small)}s?\b", big) is not None

        for cat, items in d.elements.items():
            if cat in SENTENCE_CATS:
                continue  # these hold whole sentences from the script, which never repeat
            for x in items:
                key = f"{cat}|{_norm(x)}"
                core = _core(x)
                if any(c == cat and (contains(y, core) or _norm(x) == _norm(y)) for c, y in final_items):
                    lessons._record("keep", key, script_name)  # kept, or kept with more detail
                    continue
                moved = [c for c, y in final_items if _core(y) == core]
                if moved:
                    lessons._record("move", key, script_name, to=moved[0])
                    n += 1
                elif not any(contains(y, core) for c, y in final_items if c not in SENTENCE_CATS):
                    lessons._record("drop", key, script_name)
                    n += 1
        for cat, items in f.elements.items():
            if cat in ("cast", "notes"):
                continue
            for x in items:
                if any(contains(x.lower(), dc) for dc in draft_cores):
                    continue  # the draft had it under a shorter name
                trig = _trigger(x, text, cat)
                if trig:
                    lessons._record("add", f"{cat}|{trig}", script_name, item=_shorten(x))
                    n += 1
    lessons.own["jobs"] = lessons.own.get("jobs", 0) + 1
    return n


def _shorten(item: str) -> str:
    return re.sub(r"\s+", " ", item).strip()[:80]


def apply_breakdown(lessons: Lessons, scene_texts: dict[str, str], scenes: list) -> list[str]:
    """Apply trusted lessons to a machine breakdown. Returns a note for each change."""
    b = lessons.all["breakdown"]
    notes: list[str] = []
    for s in scenes:
        text = scene_texts.get(s.label, "").lower()
        for cat in list(s.elements):
            kept = []
            for x in s.elements[cat]:
                key = f"{cat}|{_norm(x)}"
                mv = b["move"].get(key)
                if key in b["drop"] and lessons._trusted(key, b["drop"][key], "drop") and \
                        not (mv and mv["n"] > b["drop"][key]["n"]):
                    notes.append(f"Scene {s.label}: removed '{x}' from {cat} (learned)")
                    continue
                if mv and lessons._trusted(key, mv, "move") and mv["to"] != cat:
                    s.elements.setdefault(mv["to"], [])
                    if _norm(x) not in map(_norm, s.elements[mv["to"]]):
                        s.elements[mv["to"]].append(x)
                    notes.append(f"Scene {s.label}: moved '{x}' from {cat} to {mv['to']} (learned)")
                    continue
                kept.append(x)
            s.elements[cat] = kept
        have = {_norm(x) for items in s.elements.values() for x in items}
        have_core = {_core(x) for items in s.elements.values() for x in items}
        for key, v in b["add"].items():
            cat, trig = key.split("|", 1)
            if not lessons._trusted(key, v, "add") or not re.search(rf"\b{re.escape(trig)}\b", text):
                continue
            neg = re.search(rf"\b(?:no|not|without|never)\s+(?:a\s+|an\s+|the\s+)?{re.escape(trig)}\b", text)
            item = re.sub(r"\s*\([^)]*\)", "", v.get("item") or trig).strip() or trig
            if neg or _norm(item) in have or trig in have_core or any(trig in h for h in have_core):
                continue
            s.elements.setdefault(cat, []).append(item)
            have.add(_norm(item))
            have_core.add(trig)
            notes.append(f"Scene {s.label}: added '{item}' to {cat} (learned)")
        s.elements = {k: v for k, v in s.elements.items() if v}
    return notes


# ------------------------------------------------------------------ subtitles
WORD_RE = re.compile(r"[\w'’-]+|[^\w\s]")


def _tokens(text: str) -> list[str]:
    return WORD_RE.findall(text.replace("\\N", " ").replace("\n", " "))


def pair_by_time(draft: list[tuple[int, int, str]], final: list[tuple[int, int, str]]) -> list[tuple[str, str]]:
    """Line up subtitles (start ms, end ms, text) of a draft and its corrected version.

    Only subtitles that are each other's best match by time are paired, so merged,
    split or re-timed subtitles don't teach wrong lessons."""
    def overlap(a, b):
        return max(0, min(a[1], b[1]) - max(a[0], b[0]))

    best_f = [max(range(len(final)), key=lambda j: overlap(d, final[j]), default=None) for d in draft]
    best_d = [max(range(len(draft)), key=lambda i: overlap(draft[i], f), default=None) for f in final]
    out = []
    for i, j in enumerate(best_f):
        if j is not None and best_d[j] == i and overlap(draft[i], final[j]) > 0:
            a_words, b_words = len(_tokens(draft[i][2])), len(_tokens(final[j][2]))
            if a_words and abs(a_words - b_words) <= max(3, a_words // 2):
                out.append((draft[i][2], final[j][2]))
    return out


def learn_subtitles(lessons: Lessons, lang: str, pairs_of_lines: list[tuple[str, str]], job: str = "") -> int:
    """Word-level differences between machine-draft lines and their corrected versions."""
    n = 0
    pairs = lessons.own["subtitles"].setdefault(lang, {})
    pairs_all = lessons.all["subtitles"].setdefault(lang, {})
    draft_lines = [a for a, _ in pairs_of_lines]
    final_lines = [b for _, b in pairs_of_lines]
    for a, b in zip(draft_lines, final_lines):
        ta, tb = _tokens(a), _tokens(b)
        sm = difflib.SequenceMatcher(a=[t.lower() for t in ta], b=[t.lower() for t in tb], autojunk=False)
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op != "replace" or i2 - i1 > 3 or j2 - j1 > 3:
                continue
            src = [t for t in ta[i1:i2] if re.match(r"\w", t)]
            dst = [t for t in tb[j1:j2] if re.match(r"\w", t)]
            if not src or not dst or " ".join(src).lower() == " ".join(dst).lower():
                continue
            if src[0][:1].isupper() and dst[0][:1].isupper():
                # both start a sentence: the capital is positional, not part of the word
                dst = [dst[0][:1].lower() + dst[0][1:]] + dst[1:]
            if len(src) == 1 and src[0].lower() in NOT_A_TRIGGER:
                continue  # "a" -> "the": a matter of style, not a mishearing
            key = " ".join(src).lower()
            for d in (pairs, pairs_all):
                cur = d.setdefault(key, {"n": 0, "to": " ".join(dst), "kept": 0, "jobs": []})
                cur["n"] += 1
                cur["to"] = " ".join(dst)
                if job and job not in cur.setdefault("jobs", []):
                    cur["jobs"].append(job)
            n += 1
    # A word the speech model heard that a reviewer left alone counts against changing it.
    for a, b in zip(draft_lines, final_lines):
        low_b = b.lower()
        for key in list(pairs_all):
            if re.search(rf"(?<![\w'’]){re.escape(key)}(?![\w'’])", a.lower()) and \
                    re.search(rf"(?<![\w'’]){re.escape(key)}(?![\w'’])", low_b):
                for d in (pairs, pairs_all):
                    if key in d:
                        d[key]["kept"] = d[key].get("kept", 0) + 1
    return n


def apply_subtitles(lessons: Lessons, lang: str, lines: list[str]) -> tuple[list[str], list[str]]:
    """Fix words the speech model is known to mishear. Returns new lines and notes."""
    pairs = {k: v for k, v in lessons.all["subtitles"].get(lang, {}).items() if _sub_trusted(v)}
    if not pairs:
        return lines, []
    out, notes = [], []
    for i, line in enumerate(lines, 1):
        new = line
        for key in sorted(pairs, key=len, reverse=True):
            to = pairs[key]["to"]

            def swap(m: re.Match, to: str = to) -> str:
                return to[:1].upper() + to[1:] if m.group(0)[:1].isupper() else to

            new = re.sub(rf"(?<![\w'’]){re.escape(key)}(?![\w'’])", swap, new, flags=re.I)
        if new != line:
            notes.append(f"Subtitle {i}: '{line}' -> '{new}' (learned)")
        out.append(new)
    return out, notes
