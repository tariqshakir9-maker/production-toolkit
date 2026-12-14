"""Subtitle quality control, auto-fixing and translation hand-off.

Reads and writes SRT, WebVTT, ASS/SSA and more through the open-source
`pysubs2` library. Rules follow the Netflix Timed Text Style Guide:
  General Requirements   https://partnerhelp.netflixstudios.com/hc/en-us/articles/215758617
  Subtitle Timing        https://partnerhelp.netflixstudios.com/hc/en-us/articles/360051554394
  plus each language's own guide (linked per language below).

Numbers were checked against those pages on 2026-12-09. Languages marked
verified=False could not be checked that day: confirm their guide before
delivery. Netflix updates these guides, so re-check before big deliveries.
"""
from __future__ import annotations

import csv
import json
import os
import re
import textwrap
from dataclasses import asdict, dataclass
from pathlib import Path

import pysubs2

_G = "https://partnerhelp.netflixstudios.com/hc/en-us/articles/"
# chars = max characters per line; cps = reading speed (characters per second).
LANGUAGE_RULES: dict[str, dict] = {
    "en": dict(name="English", chars=42, cps=20, cps_kids=17, cps_sdh=20, cps_sdh_kids=17, guide=_G + "217350977",
               dash="-"),   # "Use a hyphen without a space to indicate two speakers"
    "es": dict(name="Spanish", chars=42, cps=17, cps_kids=13, cps_sdh=17, cps_sdh_kids=13, guide=_G + "217349997",
               dash="- "),  # "Use a hyphen followed by a space to indicate two speakers"
    "de": dict(name="German", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, guide=_G + "217351587"),
    "it": dict(name="Italian", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, guide=_G + "215349898"),
    "pt": dict(name="Portuguese (Portugal)", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17,
               guide=_G + "216787938"),
    "pt-br": dict(name="Portuguese (Brazil)", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17,
                  guide=_G + "215600497"),
    "nl": dict(name="Dutch", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, guide=_G + "215350158"),
    "tr": dict(name="Turkish", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, guide=_G + "215342858"),
    "ru": dict(name="Russian", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, guide=_G + "215346638"),
    "ar": dict(name="Arabic", chars=42, cps=20, cps_kids=17, cps_sdh=23, cps_sdh_kids=20, guide=_G + "215517947"),
    "hi": dict(name="Hindi", chars=42, cps=22, cps_kids=18, cps_sdh=25, cps_sdh_kids=20, guide=_G + "115003196707"),
    "ko": dict(name="Korean", chars=16, cps=12, cps_kids=9, cps_sdh=14, cps_sdh_kids=11, guide=_G + "216001127",
               half_width_latin=True),
    "zh": dict(name="Chinese (Simplified)", chars=16, chars_sdh=18, cps=9, cps_kids=7, cps_sdh=11, cps_sdh_kids=9,
               guide=_G + "215986007"),
    "zh-tw": dict(name="Chinese (Traditional)", chars=16, chars_sdh=18, cps=9, cps_kids=7, cps_sdh=11,
                  cps_sdh_kids=9, guide=_G + "215994807"),
    # Japanese guide gives no separate children's numbers; it uses the adult ones.
    "ja": dict(name="Japanese", chars=13, chars_sdh=16, cps=4, cps_kids=4, cps_sdh=7, cps_sdh_kids=7,
               guide=_G + "215767517"),
    # French guide could not be reached on 2026-12-09: the usual European values.
    "fr": dict(name="French", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17, verified=False),
    "pl": dict(name="Polish", chars=42, cps=17, cps_kids=13, cps_sdh=20, cps_sdh_kids=17,
               guide=_G + "216787928", dash="- "),  # "a hyphen followed by a space"
}
MAX_LINES = 2
MIN_DURATION_S = 5 / 6        # "5/6 of a second", i.e. 20 frames at 24 fps
MAX_DURATION_S = 7.0
MIN_GAP_FRAMES = 2            # gaps must be 2 frames, or at least half a second
CHAIN_GAP_S = 0.5

TAG_RE = re.compile(r"\{[^}]*\}|<[^>]+>")
WHOLE_ITALIC_RE = re.compile(r"\{\\i1\}(?:(?!\{\\i[01]\}).)*\{\\i0\}|<i>(?:(?!</?i>).)*</i>", re.S)
# Words a subtitle line should not end on (break *before* them instead).
WEAK_LINE_ENDINGS = {
    "a", "an", "the", "and", "or", "but", "of", "to", "in", "on", "at", "for", "with", "from", "by", "my",
    "your", "his", "her", "our", "their", "its", "this", "that", "i", "is", "was", "not",
    "el", "la", "los", "las", "un", "una", "y", "o", "de", "del", "en", "con", "por", "para", "que", "su", "mi",
    "le", "les", "des", "du", "et", "au", "der", "die", "das", "und", "ein", "eine", "il", "lo", "di", "e",
}


# Netflix: break lines before conjunctions and prepositions.
BREAK_BEFORE = {"in", "on", "at", "for", "with", "from", "by", "to", "of", "into", "about", "and", "or", "but",
                "because", "when", "while", "if", "that", "which", "who", "en", "con", "por", "para", "y", "pero",
                "porque", "dans", "avec", "pour", "et", "mais", "parce", "mit", "und", "aber", "weil", "für"}


def load_subs(path: str) -> "pysubs2.SSAFile":
    """Open a subtitle file. Accepts UTF-8 (with or without BOM) and older
    Windows-1252 files; gives a plain error for empty or unreadable files."""
    if not Path(path).is_file():
        raise FileNotFoundError(f"cannot find {path}")
    if not Path(path).read_bytes().strip():
        raise ValueError(f"{path} is empty")
    if Path(path).suffix.lower() == ".scc" or Path(path).read_bytes()[:16].lstrip(b"\xef\xbb\xbf").startswith(b"Scenarist_SCC"):
        from .delivery import read_scc
        return read_scc(path)
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return pysubs2.load(path, encoding=enc)
        except UnicodeDecodeError:
            continue
        except pysubs2.exceptions.FormatAutodetectionError:
            raise ValueError(f"{path} is not a subtitle file this tool can read (SRT, VTT, SCC, ASS, TTML...)") from None
    raise ValueError(f"{path}: unknown text encoding; save it as UTF-8")


def rules_for(lang: str, kids: bool = False, sdh: bool = False) -> dict:
    key = lang.lower().replace("_", "-")
    key = {"zh-hant": "zh-tw", "zh-hans": "zh", "zh-cn": "zh", "pt-pt": "pt"}.get(key, key)
    if key not in LANGUAGE_RULES:
        key = key.split("-")[0]
    if key not in LANGUAGE_RULES:
        raise ValueError(f"No Netflix rules stored for language '{lang}'. Known: {', '.join(LANGUAGE_RULES)}")
    r = LANGUAGE_RULES[key].copy()
    r.setdefault("verified", True)
    r["code"] = key
    if sdh:
        r["chars"] = r.get("chars_sdh", r["chars"])
        r["cps_limit"] = r["cps_sdh_kids"] if kids else r["cps_sdh"]
    else:
        r["cps_limit"] = r["cps_kids"] if kids else r["cps"]
    r["mode"] = ("children's " if kids else "adult ") + ("SDH" if sdh else "subtitles")
    return r


def raw_lines(event: pysubs2.SSAEvent) -> list[str]:
    text = event.text.replace("\\N", "\n").replace("\\n", "\n")
    return [TAG_RE.sub("", line) for line in text.split("\n")]


def plain_lines(event: pysubs2.SSAEvent) -> list[str]:
    return [line.strip() for line in raw_lines(event)]


def char_count(text: str, rules: dict | None = None) -> float:
    """Characters as Netflix counts them (Korean: Latin letters, spaces and punctuation count as half)."""
    if rules and rules.get("half_width_latin"):
        return sum(0.5 if ord(c) < 0x3000 else 1 for c in text)
    return len(text)


def reading_speed(event: pysubs2.SSAEvent, rules: dict | None = None) -> float:
    chars = sum(char_count(line, rules) for line in plain_lines(event))
    seconds = max(event.duration / 1000, 0.001)
    return chars / seconds


def ms_to_tc(ms: int) -> str:
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _frames(ms: float, fps: float) -> int:
    return round(ms * fps / 1000)


def _min_duration_ms() -> int:
    return round(MIN_DURATION_S * 1000)  # 833 ms


@dataclass
class Issue:
    number: int        # subtitle number as shown in an SRT (1-based)
    start: str
    rule: str
    detail: str
    text: str
    fixable: bool
    severity: str = "error"  # "error" fails delivery; "warning" is style guidance to review


def _is_dual_speaker(lines: list[str]) -> bool:
    return len(lines) == 2 and all(ln.startswith("-") for ln in lines)


def _starts_sentence(events: list, i: int) -> bool:
    """True when subtitle i starts a new sentence (first one, or the one before ends one)."""
    if i == 0:
        return True
    prev = " ".join(plain_lines(events[i - 1])).rstrip(" \"'”’»)]")
    return prev.endswith((".", "?", "!", "…")) and not prev.endswith("...")


def _small_first_letter(text: str) -> int:
    """Index of the first letter of the text (outside {tags}) if it is lower case, else -1.
    A sound description such as [music playing] or (whispering) is meant to start small."""
    if TAG_RE.sub("", text).lstrip("- ").startswith(("[", "(")):
        return -1
    depth = 0
    for k, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0 and ch.isalpha():
            return k if ch.islower() and ch.upper() != ch else -1
    return -1


def qc(subs: pysubs2.SSAFile, lang: str = "en", fps: float = 24.0, kids: bool = False,
       sdh: bool = False) -> list[Issue]:
    r = rules_for(lang, kids, sdh)
    issues: list[Issue] = []
    in_file = [e for e in subs if not e.is_comment]
    position = {id(e): k for k, e in enumerate(in_file, 1)}  # numbers match the file's own order
    events = sorted(in_file, key=lambda e: e.start)
    for i, ev in enumerate(events):
        n = position[id(ev)]
        lines = plain_lines(ev)
        flat = " / ".join(lines)

        def add(rule: str, detail: str, fixable: bool, severity: str = "error") -> None:
            issues.append(Issue(n, ms_to_tc(ev.start), rule, detail, flat, fixable, severity))

        if i > 0 and position[id(events[i - 1])] > n:
            add("Out of order", f"Listed before subtitle {position[id(events[i - 1])]} in the file but plays after it", True)
        if not "".join(lines).strip():
            add("Empty subtitle", "No text in this event", True)
            continue
        if len(lines) > MAX_LINES:
            add("Too many lines", f"{len(lines)} lines (max {MAX_LINES})", True)
        for ln in lines:
            if char_count(ln, r) > r["chars"]:
                add("Line too long", f"{char_count(ln, r):g} characters (max {r['chars']}): “{ln}”", True)
        if any(ln != ln.strip() or "  " in ln for ln in raw_lines(ev)) or any(not ln for ln in lines):
            add("Extra spaces / blank line", "Leading, trailing or double spaces, or an empty line", True)
        want_dash = r.get("dash")
        if want_dash and _is_dual_speaker(lines) and not all(
                ln.startswith(want_dash) and (want_dash.endswith(" ") or not ln[1:2].isspace()) for ln in lines):
            shown = "a hyphen and a space" if want_dash.endswith(" ") else "a hyphen with no space"
            add("Two-speaker format", f"{r['name']} marks each speaker with {shown}", True)
        if (len(lines) == 2 and not _is_dual_speaker(lines)
                and char_count(" ".join(lines), r) <= r["chars"] and not TAG_RE.search(ev.text)):
            add("Unneeded line break",
                "Fits on one line; Netflix says text should usually stay on one line unless it's too long",
                True, "warning")
        if not _is_dual_speaker(lines) and _starts_sentence(events, i) and _small_first_letter(ev.text) >= 0:
            add("Small first letter", "Starts a sentence with a small letter", True, "warning")
        if ev.duration <= 0:
            add("Ends before it starts", f"Out-time is not after in-time ({ev.duration} ms)", False)
            continue
        if ev.duration < _min_duration_ms() - 1:
            add("Too short", f"{ev.duration / 1000:.2f}s on screen (min 5/6 s = 20 frames at 24 fps)", True)
        if ev.duration > MAX_DURATION_S * 1000 + 1:
            add("Too long on screen", f"{ev.duration / 1000:.2f}s (max {MAX_DURATION_S:.0f}s)", True)
        cps = reading_speed(ev, r)
        if cps > r["cps_limit"] + 0.05:
            add("Reading speed too fast",
                f"{cps:.1f} characters/second (max {r['cps_limit']}). Extend timing or condense text", True)
        if i + 1 < len(events):
            nxt = events[i + 1]
            gap = nxt.start - ev.end
            gf = _frames(gap, fps)
            if gap < 0:
                add("Overlap", f"Overlaps the next subtitle by {-gap} ms", True)
            elif gf < MIN_GAP_FRAMES:
                add("Gap too small", f"{gf} frame(s) to the next subtitle (min {MIN_GAP_FRAMES} frames)", True)
            elif gf > MIN_GAP_FRAMES and gap < CHAIN_GAP_S * 1000 - 1:
                add("Gap should be closed",
                    f"{gf}-frame gap: gaps under half a second must be closed to {MIN_GAP_FRAMES} frames", True)
    return issues


def _rewrap(text: str, width: int, rules: dict | None = None) -> str:
    """Re-break text into at most 2 lines following Netflix line-break rules.

    One line if it fits. Otherwise break after punctuation where possible, never
    leave an article, preposition, conjunction or pronoun dangling at the end of
    the top line, and keep the lines balanced (bottom line may be longer).
    """
    words = " ".join(text.split())
    count = lambda s: char_count(s, rules)
    if count(words) <= width:
        return words
    best = None
    tokens = words.split(" ")
    for k in range(1, len(tokens)):
        a, b = " ".join(tokens[:k]), " ".join(tokens[k:])
        if count(a) <= width and count(b) <= width:
            last = re.sub(r"[^\w']", "", tokens[k - 1]).lower()
            score = (abs(count(a) - count(b))
                     - (25 if a[-1] in ".!?" else 12 if a[-1] in ",;:" else 0)
                     + (20 if last in WEAK_LINE_ENDINGS and a[-1] not in ".!?,;:" else 0)
                     - (8 if tokens[k].lower() in BREAK_BEFORE else 0)
                     + (3 if count(a) > count(b) else 0))
            if best is None or score < best[0]:
                best = (score, a, b)
    if best:
        return best[1] + "\\N" + best[2]
    return "\\N".join(textwrap.wrap(words, width))  # still too long: must be condensed by Claude


def autofix(subs: pysubs2.SSAFile, lang: str = "en", fps: float = 24.0, kids: bool = False,
            sdh: bool = False) -> list[str]:
    """Fix everything that can be fixed safely without changing meaning.

    Returns a list of what was changed. Text is never reworded: lines that are
    still too long or too fast after re-timing are left for condensing.
    """
    r = rules_for(lang, kids, sdh)
    gap_ms = MIN_GAP_FRAMES * 1000 / fps
    changes: list[str] = []
    before = len(subs.events)
    subs.events = [e for e in subs.events if e.is_comment or "".join(plain_lines(e)).strip()]
    if len(subs.events) != before:
        changes.append(f"removed {before - len(subs.events)} empty subtitle(s); numbers below refer to the fixed file")
    subs.sort()
    events = [e for e in subs if not e.is_comment]
    max_ms = int(MAX_DURATION_S * 1000)
    for i, ev in enumerate(events):
        n = i + 1
        lines = plain_lines(ev)
        nxt = events[i + 1] if i + 1 < len(events) else None
        # 1. Line breaks (left alone for two-speaker subtitles and mixed styling).
        italic = WHOLE_ITALIC_RE.fullmatch(ev.text)
        joined = " ".join(" ".join(lines).split())
        needs_rebreak = (len(lines) > MAX_LINES or any(char_count(x, r) > r["chars"] for x in lines)
                         or any(x != x.strip() or "  " in x for x in raw_lines(ev)) or any(not x for x in lines)
                         or (len(lines) > 1 and char_count(joined, r) <= r["chars"]))
        # Valid line breaks are left exactly as the subtitler wrote them.
        if needs_rebreak and (italic or not TAG_RE.search(ev.text)) and not _is_dual_speaker(lines):
            new = _rewrap(" ".join(lines), r["chars"], r)
            if italic:  # whole subtitle in italics: re-break, then italicise each line
                new = "\\N".join("{\\i1}" + x + "{\\i0}" for x in new.split("\\N"))
            if new != ev.text:
                ev.text = new
                changes.append(f"#{n}: re-broke lines")
        elif any(ln != ln.strip() or "  " in ln for ln in raw_lines(ev)):
            ev.text = "\\N".join(re.sub(r" {2,}", " ", ln.strip()) for ln in ev.text.replace("\\n", "\\N").split("\\N"))
            changes.append(f"#{n}: removed extra spaces")
        # A new sentence starts with a capital letter.
        k = _small_first_letter(ev.text)
        if k >= 0 and not _is_dual_speaker(plain_lines(ev)) and _starts_sentence(events, i):
            ev.text = ev.text[:k] + ev.text[k].upper() + ev.text[k + 1:]
            changes.append(f"#{n}: capital letter at the start of the sentence")
        # Two speakers: hyphen style for this language.
        if r.get("dash") and _is_dual_speaker(plain_lines(ev)) and not TAG_RE.search(ev.text):
            new = "\\N".join(r["dash"] + ln.lstrip("-").strip() for ln in plain_lines(ev))
            if new != ev.text:
                ev.text = new
                changes.append(f"#{n}: two-speaker hyphens set to {r['name']} style")
        # Latest allowed out-time: 2 frames before the next subtitle.
        snap = lambda ms: round(round(ms * fps / 1000) * 1000 / fps)  # keep times on whole frames
        limit_end = snap(nxt.start - gap_ms) if nxt else ev.start + max_ms
        # 2. Overlaps / too-small gaps: pull the out-time back.
        if nxt and ev.end > limit_end:
            ev.end = max(ev.start + 1, limit_end)
            changes.append(f"#{n}: out-time moved to 2 frames before the next subtitle")
        # 3. Too short or reading too fast: extend into free time.
        chars = sum(char_count(x, r) for x in plain_lines(ev))
        want = min(max(_min_duration_ms(), int(chars / r["cps_limit"] * 1000) + 1), max_ms)
        if ev.duration < want and ev.end < limit_end:
            new_end = min(snap(ev.start + want + 1000 / fps / 2), limit_end)  # round up to a whole frame
            changes.append(f"#{n}: extended {ev.duration}→{new_end - ev.start} ms")
            ev.end = new_end
        # 4. Over 7 seconds: trim.
        if ev.duration > max_ms:
            ev.end = ev.start + max_ms
            changes.append(f"#{n}: trimmed to {MAX_DURATION_S:.0f}s")
        # 5. Gaps under half a second must be closed to 2 frames ("chaining").
        if nxt:
            gap = nxt.start - ev.end
            if _frames(gap, fps) > MIN_GAP_FRAMES and gap < CHAIN_GAP_S * 1000 - 1 \
                    and limit_end - ev.start <= max_ms:
                ev.end = limit_end
                changes.append(f"#{n}: closed {_frames(gap, fps)}-frame gap to {MIN_GAP_FRAMES} frames")
    return changes


# ------------------------------------------------------------------ reports
def write_report(issues: list[Issue], src: str, rules: dict, out_dir: Path, changes: list[str] | None = None,
                 remaining: list[Issue] | None = None, fps: float = 24.0, count: int | None = None,
                 shots_checked: bool = False) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, md_path = out_dir / "qc_report.csv", out_dir / "qc_report.md"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(Issue.__dataclass_fields__))
        w.writeheader()
        for i in issues:
            w.writerow(asdict(i))
    r = rules
    by_rule: dict[str, int] = {}
    for i in issues:
        if i.severity == "error":
            by_rule[i.rule] = by_rule.get(i.rule, 0) + 1
    source = (f"[{r['name']} guide]({r['guide']})" if r.get("guide") else f"{r['name']} guide")
    md = [f"# Subtitle QC: {Path(src).name}", "",
          f"Language: **{r['name']}** ({r['mode']}, {fps:g} fps). Rules: max {r['chars']} characters per line, "
          f"{MAX_LINES} lines, {r['cps_limit']} characters/second, 5/6 s to {MAX_DURATION_S:.0f} s on screen, "
          f"gaps of exactly {MIN_GAP_FRAMES} frames or at least half a second. Source: {source}."]
    if not r.get("verified", True):
        md.append("")
        md.append(f"> **Check before delivery:** the {r['name']} numbers could not be confirmed against "
                  "Netflix's current guide when this tool was last updated.")
    md.append("")
    errors = [i for i in issues if i.severity == "error"]
    warnings = [i for i in issues if i.severity != "error"]
    if not errors:
        md.append("**PASS.** No rule broken." + (f" {len(warnings)} style note(s) below." if warnings else ""))
    else:
        md += [f"**FAIL: {len(errors)} problem(s) found**" + (f", plus {len(warnings)} style note(s)." if warnings else "."),
               "", "| Rule | Count |", "|---|---|"]
        md += [f"| {k} | {v} |" for k, v in sorted(by_rule.items(), key=lambda x: -x[1])]
    if issues:
        md += ["", "`#` is the subtitle's position in the file. Severity: error = breaks the spec, "
               "note = style guidance to review.", "",
               "| # | Starts | Severity | Rule | Detail | Text |", "|---|---|---|---|---|---|"]
        md += [f"| {i.number} | {i.start} | {'error' if i.severity == 'error' else 'note'} | {i.rule} | {i.detail} | "
               f"{i.text.replace('|', '/')} |" for i in issues]
    if changes is not None:
        md += ["", f"## Automatic fixes ({len(changes)})", ""] + [f"- {c}" for c in changes]
    if remaining is not None:
        md += ["", f"## Still needs attention after fixing ({len(remaining)})", ""]
        md += [f"- #{i.number} {i.start} {i.rule}{' (note)' if i.severity != 'error' else ''}: {i.detail}"
               for i in remaining] or ["- Nothing. Ready to deliver."]
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    html_path = write_html_report(issues, src, rules, out_dir / "qc_report.html", changes, remaining, fps,
                                  count, shots_checked)
    return {"csv": csv_path, "markdown": md_path, "html": html_path}


# What a QC covers, in the order a client reads it: (heading, the rule names it gathers, the limit).
CHECKS = [
    ("Line length", ("Line too long",), "at most {chars} characters a line"),
    ("Lines per subtitle", ("Too many lines",), "at most {lines} lines"),
    ("Reading speed", ("Reading speed too fast",), "at most {cps} characters a second"),
    ("Time on screen", ("Too short", "Too long on screen", "Ends before it starts"), "5/6 of a second to {max_s:.0f} seconds"),
    ("Gaps between subtitles", ("Gap too small", "Gap should be closed"), "exactly {gap} frames, or half a second and more"),
    ("Overlaps and order", ("Overlap", "Out of order"), "no two subtitles on screen at once, in playing order"),
    ("Empty subtitles and stray spaces", ("Empty subtitle", "Extra spaces / blank line"), "none"),
    ("Two-speaker format", ("Two-speaker format",), "the hyphen style of the language"),
    ("Timing against shot changes", ("In-time just before a shot change", "In-time just after a shot change",
                                     "Out-time near a shot change", "Out-time just after a shot change"),
     "in and out times placed on or clear of every cut"),
    ("Style: line breaks", ("Unneeded line break",), "one line when the text fits on one"),
    ("Style: capital letters", ("Small first letter",), "a sentence starts with a capital"),
]


def write_html_report(issues: list[Issue], src: str, rules: dict, path: Path, changes: list[str] | None = None,
                      remaining: list[Issue] | None = None, fps: float = 24.0, count: int | None = None,
                      shots_checked: bool = False) -> Path:
    """The QC report as one page a client can open, read and print: the verdict, every check that
    was run with its limit and result, each remaining problem with its time, and what was fixed."""
    from datetime import date
    from html import escape as e

    final = issues if remaining is None else remaining
    errors = [i for i in final if i.severity == "error"]
    notes = [i for i in final if i.severity != "error"]
    limits = dict(chars=rules["chars"], lines=MAX_LINES, cps=rules["cps_limit"], max_s=MAX_DURATION_S, gap=MIN_GAP_FRAMES)
    rows = []
    for title, names, limit in CHECKS:
        if title.startswith("Timing against") and not shots_checked:
            rows.append(f"<tr class='off'><td>{e(title)}</td><td>needs the video</td><td>not checked</td></tr>")
            continue
        n = sum(1 for i in final if i.rule in names)
        was = sum(1 for i in issues if i.rule in names)
        result = "<b class='ok'>pass</b>" if not n else f"<b class='{'bad' if not title.startswith('Style') else 'note'}'>{n} found</b>"
        if remaining is not None and was > n:
            result += f" <span class='dim'>({was - n} fixed)</span>"
        rows.append(f"<tr><td>{e(title)}</td><td>{e(limit.format(**limits))}</td><td>{result}</td></tr>")
    verdict = ("<div class='verdict pass'>PASS</div><p class='lead'>No rule is broken." if not errors else
               f"<div class='verdict fail'>{len(errors)} to fix</div><p class='lead'>{len(errors)} subtitle "
               f"problem{'s' if len(errors) != 1 else ''} still break the delivery rules.")
    verdict += (f" {len(notes)} style note{'s' if len(notes) != 1 else ''} to look at." if notes else "") + "</p>"
    facts = [("File", Path(src).name), ("Language", f"{rules['name']} ({rules['mode']})"), ("Frame rate", f"{fps:g}"),
             ("Checked", date.today().strftime("%-d %B %Y") if os.name != "nt" else date.today().strftime("%d %B %Y"))]
    if count is not None:
        facts.insert(1, ("Subtitles", str(count)))
    if changes is not None:
        facts.append(("Fixed automatically", str(len(changes))))
    table = ""
    if final:
        body = "".join(
            f"<tr><td>{i.number}</td><td>{e(i.start)}</td><td>{'problem' if i.severity == 'error' else 'style note'}</td>"
            f"<td>{e(i.rule)}</td><td>{e(i.detail)}</td><td>{e(i.text)}</td></tr>" for i in final)
        table = ("<h2>What still needs a look</h2><table class='issues'><tr><th>#</th><th>Starts</th><th>Kind</th>"
                 f"<th>Rule</th><th>Detail</th><th>Text</th></tr>{body}</table>")
    fixed = ""
    if changes:
        fixed = (f"<details><summary>The {len(changes)} automatic fix{'es' if len(changes) != 1 else ''} "
                 "(timing and line breaks only; no word was changed)</summary><ul>"
                 + "".join(f"<li>{e(c)}</li>" for c in changes) + "</ul></details>")
    guide = (f"<a href='{e(rules['guide'])}'>Netflix Timed Text Style Guide for {e(rules['name'])}</a>"
             if rules.get("guide") else f"the Netflix Timed Text Style Guide for {e(rules['name'])}")
    unverified = ("" if rules.get("verified", True) else
                  f"<p class='warn'>The {e(rules['name'])} numbers could not be confirmed against the current "
                  "guide when this tool was last updated: check them before delivery.</p>")
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Subtitle QC report: {e(Path(src).name)}</title>
<style>
body{{font:15px/1.5 -apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;color:#1c1b22;margin:0;background:#f4f3f7}}
main{{max-width:960px;margin:0 auto;padding:40px 28px 56px;background:#fff;min-height:100vh}}
h1{{font-size:26px;margin:0 0 4px}} h2{{font-size:17px;margin:34px 0 10px}}
.sub{{color:#6b6878;margin:0 0 26px}} .lead{{font-size:17px;margin:10px 0 0}}
.verdict{{display:inline-block;font-weight:800;font-size:22px;letter-spacing:.04em;padding:6px 18px;border-radius:8px}}
.pass{{background:#e3f6ea;color:#0f7a3d}} .fail{{background:#fde8e6;color:#b3261e}}
.facts{{display:flex;flex-wrap:wrap;gap:10px 34px;margin:24px 0 0;padding:16px 20px;background:#f7f6fa;border-radius:10px}}
.facts div{{min-width:120px}} .facts small{{display:block;color:#6b6878;font-size:12px;text-transform:uppercase;letter-spacing:.06em}}
table{{border-collapse:collapse;width:100%}} th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid #e7e5ee;vertical-align:top}}
th{{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:#6b6878}}
.ok{{color:#0f7a3d}} .bad{{color:#b3261e}} .note{{color:#9a5b00}} .dim,.off td{{color:#8d8a99}}
.issues td:nth-child(1),.issues td:nth-child(2){{white-space:nowrap;font-variant-numeric:tabular-nums}}
details{{margin-top:26px}} summary{{cursor:pointer;font-weight:600}} li{{margin:2px 0}}
.warn{{background:#fff4e0;padding:10px 14px;border-radius:8px}} footer{{margin-top:38px;color:#6b6878;font-size:13px}}
@media print{{body{{background:#fff}} main{{padding:0}} details{{display:none}}}}
</style></head><body><main>
<h1>Subtitle QC report</h1><p class="sub">{e(Path(src).name)}</p>
{verdict}
<div class="facts">{"".join(f"<div><small>{e(k)}</small>{e(v)}</div>" for k, v in facts)}</div>
{unverified}
<h2>What was checked</h2>
<table><tr><th>Check</th><th>Rule</th><th>Result</th></tr>{"".join(rows)}</table>
{table}
{fixed}
<footer>Rules follow {guide}. A program checks timing, length and layout; it cannot hear the film, so a
person should still watch it once with these subtitles on. Checked with Scriptline.</footer>
</main></body></html>
"""
    path.write_text(html, encoding="utf-8")
    return path


def run_qc(path: str, lang: str = "en", fps: float = 24.0, kids: bool = False,
           out_dir: str | None = None, fix: bool = False, sdh: bool = False, shots: str | None = None) -> dict:
    """QC a subtitle file. With `shots` (a shots.json of cut times from the video),
    timing around shot changes is checked and fixed too."""
    rules = rules_for(lang, kids, sdh)
    subs = load_subs(path)
    cuts = json.loads(Path(shots).read_text()) if shots else None
    if cuts is not None:
        from .autosub import settle, shot_issues
    issues = qc(subs, lang, fps, kids, sdh) + (shot_issues(subs, cuts, fps) if cuts is not None else [])
    out = Path(out_dir or Path(path).parent / "qc")
    count = sum(1 for e in subs if not e.is_comment)
    result: dict = {"issues": issues, "rules": rules}
    if fix:
        changes = autofix(subs, lang, fps, kids, sdh)
        if cuts is not None:
            changes += settle(subs, cuts, fps, rules)
        remaining = qc(subs, lang, fps, kids, sdh) + (shot_issues(subs, cuts, fps) if cuts is not None else [])
        fixed = out / (Path(path).stem + ".fixed" + Path(path).suffix)
        out.mkdir(parents=True, exist_ok=True)
        subs.save(str(fixed), encoding="utf-8")
        result.update(changes=changes, remaining=remaining, fixed=fixed)
        result["reports"] = write_report(issues, path, rules, out, changes, remaining, fps, count, cuts is not None)
    else:
        result["reports"] = write_report(issues, path, rules, out, fps=fps, count=count, shots_checked=cuts is not None)
    return result


# ------------------------------------------------------------------ translation
def export_for_translation(path: str, target_lang: str, out_path: str, kids: bool = False,
                           sdh: bool = False) -> Path:
    """Write a JSON worksheet: one entry per subtitle with its character budget.

    Claude (or a translator) fills in "translation" for each entry, then
    `import_translation` builds the new subtitle file with the original timing.
    """
    subs = load_subs(path)
    r = rules_for(target_lang, kids, sdh)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    items = []
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    for i, ev in enumerate(events, 1):
        budget = int(ev.duration / 1000 * r["cps_limit"])
        items.append({"number": i, "start": ms_to_tc(ev.start), "seconds": round(ev.duration / 1000, 2),
                      "source": "\n".join(plain_lines(ev)),
                      "italic": bool(re.fullmatch(r"(?:\{\\i1\}[^{]*\{\\i0\}(?:\\N)?)+", ev.text)),
                      "max_total_characters": min(budget, r["chars"] * MAX_LINES),
                      "max_line_characters": r["chars"], "translation": ""})
    # Source path is stored relative to the worksheet so the pair can be moved together.
    try:
        rel = os.path.relpath(Path(path).resolve(), out.parent.resolve())
    except ValueError:  # Windows: different drives, so keep the full path
        rel = str(Path(path).resolve())
    out.write_text(json.dumps({"source_file": rel, "target_lang": target_lang, "kids": kids, "sdh": sdh,
                               "rules": r, "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def import_translation(worksheet: str, out_path: str) -> Path:
    ws = Path(worksheet)
    data = json.loads(ws.read_text(encoding="utf-8"))
    src = Path(data["source_file"])
    if not src.is_absolute():
        src = ws.parent / src
    subs = load_subs(str(src))
    r = rules_for(data["target_lang"], data.get("kids", False), data.get("sdh", False))
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    if len(events) != len(data["items"]):
        raise ValueError(f"Worksheet has {len(data['items'])} lines but the source has {len(events)} subtitles")
    for ev, item in zip(events, data["items"]):
        t = item.get("translation", "").strip()
        if not t:
            raise ValueError(f"Subtitle {item['number']} has no translation yet")
        lines = [x.strip() for x in t.split("\n")]
        if len(lines) <= MAX_LINES and all(char_count(x, r) <= r["chars"] for x in lines):
            ev.text = "\\N".join(lines)
        else:
            ev.text = _rewrap(" ".join(lines), r["chars"], r)
        if item.get("italic"):  # source was in italics (e.g. off-screen voice): keep it
            ev.text = "\\N".join("{\\i1}" + x + "{\\i0}" for x in ev.text.split("\\N"))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    subs.save(out_path, encoding="utf-8")
    return Path(out_path)


def translate_with_claude(worksheet: str, model: str | None = None, batch: int | None = None) -> Path:
    """Fill a worksheet using the Claude API (needs ANTHROPIC_API_KEY).

    When Claude is running this toolkit directly in a session, it can fill the
    worksheet itself instead, so no API key is needed.
    """
    from . import claude_api

    batch = batch or claude_api.batch(40, 20)
    line = {"type": "object", "required": ["number", "translation"],
            "properties": {"number": {"type": "integer"}, "translation": {"type": "string"}}}
    p = Path(worksheet)
    data = json.loads(p.read_text(encoding="utf-8"))
    lang = data["rules"]["name"]
    items = data["items"]
    for start in range(0, len(items), batch):
        chunk = items[start:start + batch]
        payload = [{k: it[k] for k in ("number", "source", "max_total_characters", "max_line_characters")}
                   for it in chunk if not str(it.get("translation") or "").strip()]   # filled in already: kept
        if not payload:
            continue
        prompt = (
            f"Translate these film subtitles into {lang} for a premium streaming release. Follow the "
            f"Netflix Timed Text Style Guide for {lang}. Keep each translation within max_total_characters "
            f"(condense naturally if needed, never drop meaning), at most 2 lines, each line within "
            f"max_line_characters, split with \\n where a line break belongs (only if it does not fit on one line). Keep speaker dashes. "
            f"Use the surrounding lines for context and keep names and tone consistent. "
            + (f"These are subtitles for the deaf and hard of hearing: translate a sound description in square "
               f"brackets into {lang} and keep the brackets, and keep a speaker's name in front of a line. "
               if data.get("sdh") else "") +
            f"Reply with only a JSON "
            f"list of objects with 'number' and 'translation'.\n\n" + json.dumps(payload, ensure_ascii=False))
        by_num: dict = {}
        for attempt in range(2):   # a small model sometimes skips lines: ask once more for those
            todo = [x for x in payload if x["number"] not in by_num]
            if not todo:
                break
            ask_for = prompt if len(todo) == len(payload) else prompt.replace(
                json.dumps(payload, ensure_ascii=False), json.dumps(todo, ensure_ascii=False))
            for f in claude_api.ask_list(ask_for, line, model, answer=3000):
                if str(f.get("translation") or "").strip():
                    by_num[f.get("number")] = str(f["translation"]).strip()
        for it in chunk:
            it["translation"] = by_num.get(it["number"], it["translation"])
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
