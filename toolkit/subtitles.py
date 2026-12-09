"""Subtitle quality control, auto-fixing and translation hand-off.

Reads and writes SRT, WebVTT, ASS/SSA and more through the open-source
`pysubs2` library. Rules follow the Netflix Timed Text Style Guide
(General Requirements plus each language's own guide):
https://backlothelp.netflix.com/hc/en-us/articles/215758617

The per-language numbers below are the common defaults. Always confirm the
current language-specific guide before delivery, because Netflix updates them.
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

# max characters per line, reading speed (characters per second) for adults / kids
LANGUAGE_RULES: dict[str, dict] = {
    "en": {"name": "English", "chars": 42, "cps": 20, "cps_kids": 17},
    "es": {"name": "Spanish", "chars": 42, "cps": 17, "cps_kids": 15},
    "fr": {"name": "French", "chars": 42, "cps": 17, "cps_kids": 15},
    "de": {"name": "German", "chars": 42, "cps": 17, "cps_kids": 15},
    "it": {"name": "Italian", "chars": 42, "cps": 17, "cps_kids": 15},
    "pt": {"name": "Portuguese", "chars": 42, "cps": 17, "cps_kids": 15},
    "nl": {"name": "Dutch", "chars": 42, "cps": 17, "cps_kids": 15},
    "pl": {"name": "Polish", "chars": 42, "cps": 17, "cps_kids": 15},
    "tr": {"name": "Turkish", "chars": 42, "cps": 17, "cps_kids": 15},
    "ar": {"name": "Arabic", "chars": 42, "cps": 17, "cps_kids": 15},
    "hi": {"name": "Hindi", "chars": 42, "cps": 17, "cps_kids": 15},
    "ru": {"name": "Russian", "chars": 42, "cps": 17, "cps_kids": 15},
    "ko": {"name": "Korean", "chars": 16, "cps": 12, "cps_kids": 9},
    "zh": {"name": "Chinese", "chars": 16, "cps": 9, "cps_kids": 7},
    "ja": {"name": "Japanese", "chars": 13, "cps": 4, "cps_kids": 4},
}
MAX_LINES = 2
MIN_DURATION_S = 5 / 6        # 20 frames at 24 fps
MAX_DURATION_S = 7.0
MIN_GAP_FRAMES = 2

TAG_RE = re.compile(r"\{[^}]*\}|<[^>]+>")


def rules_for(lang: str, kids: bool = False) -> dict:
    base = LANGUAGE_RULES.get(lang.split("-")[0].lower(), LANGUAGE_RULES["en"]).copy()
    base["cps_limit"] = base["cps_kids"] if kids else base["cps"]
    return base


def plain_lines(event: pysubs2.SSAEvent) -> list[str]:
    text = event.text.replace("\\N", "\n").replace("\\n", "\n")
    return [TAG_RE.sub("", line).strip() for line in text.split("\n")]


def reading_speed(event: pysubs2.SSAEvent) -> float:
    chars = sum(len(line) for line in plain_lines(event))
    seconds = max(event.duration / 1000, 0.001)
    return chars / seconds


def ms_to_tc(ms: int) -> str:
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


@dataclass
class Issue:
    number: int        # subtitle number as shown in an SRT (1-based)
    start: str
    rule: str
    detail: str
    text: str
    fixable: bool


def qc(subs: pysubs2.SSAFile, lang: str = "en", fps: float = 24.0, kids: bool = False) -> list[Issue]:
    r = rules_for(lang, kids)
    min_gap_ms = round(MIN_GAP_FRAMES * 1000 / fps)
    issues: list[Issue] = []
    events = [e for e in subs if not e.is_comment]
    for i, ev in enumerate(events):
        n = i + 1
        lines = plain_lines(ev)
        flat = " / ".join(lines)
        add = lambda rule, detail, fixable: issues.append(Issue(n, ms_to_tc(ev.start), rule, detail, flat, fixable))
        if not "".join(lines).strip():
            add("Empty subtitle", "No text in this event", True)
            continue
        if len(lines) > MAX_LINES:
            add("Too many lines", f"{len(lines)} lines (max {MAX_LINES})", True)
        for ln in lines:
            if len(ln) > r["chars"]:
                add("Line too long", f"{len(ln)} characters (max {r['chars']}): “{ln}”", True)
        for ln in lines:
            if ln != ln.strip() or "  " in ln:
                add("Extra spaces", "Leading, trailing or double spaces", True)
                break
        dur = ev.duration / 1000
        if dur < MIN_DURATION_S - 1e-6:
            add("Too short", f"{dur:.2f}s on screen (min {MIN_DURATION_S:.2f}s, 20 frames)", True)
        if dur > MAX_DURATION_S + 1e-6:
            add("Too long on screen", f"{dur:.2f}s (max {MAX_DURATION_S:.0f}s)", True)
        cps = reading_speed(ev)
        if cps > r["cps_limit"] + 0.05:
            add("Reading speed too fast",
                f"{cps:.1f} characters/second (max {r['cps_limit']}). Extend timing or condense text", True)
        if i + 1 < len(events):
            nxt = events[i + 1]
            gap = nxt.start - ev.end
            if gap < 0:
                add("Overlap", f"Overlaps the next subtitle by {-gap} ms", True)
            elif 0 < gap < min_gap_ms:
                add("Gap too small", f"{gap} ms gap to next subtitle (min {MIN_GAP_FRAMES} frames = {min_gap_ms} ms)", True)
    return issues


def _rewrap(text: str, width: int) -> str:
    """Re-break text into at most 2 lines, as evenly as possible (bottom-heavy pyramid)."""
    words = " ".join(text.split())
    if len(words) <= width:
        return words
    best = None
    tokens = words.split(" ")
    for k in range(1, len(tokens)):
        a, b = " ".join(tokens[:k]), " ".join(tokens[k:])
        if len(a) <= width and len(b) <= width:
            # prefer breaking after punctuation, and a top line not longer than the bottom
            score = (abs(len(a) - len(b)) - (25 if a[-1] in ".!?" else 10 if a[-1] in ",;:" else 0)
                     + (3 if len(a) > len(b) else 0))
            if best is None or score < best[0]:
                best = (score, a, b)
    if best:
        return best[1] + "\\N" + best[2]
    return "\\N".join(textwrap.wrap(words, width))  # still too long: needs a human/Claude to condense


def autofix(subs: pysubs2.SSAFile, lang: str = "en", fps: float = 24.0, kids: bool = False) -> list[str]:
    """Fix everything that can be fixed safely without changing meaning.

    Returns a list of what was changed. Text is never reworded: lines that are
    still too long or too fast after re-timing are left for condensing.
    """
    r = rules_for(lang, kids)
    min_gap_ms = round(MIN_GAP_FRAMES * 1000 / fps)
    changes: list[str] = []
    subs.events = [e for e in subs.events if e.is_comment or "".join(plain_lines(e)).strip()]
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    for i, ev in enumerate(events):
        n = i + 1
        lines = plain_lines(ev)
        has_tags = bool(TAG_RE.search(ev.text))
        dialogue_dash = len(lines) == 2 and all(ln.startswith("-") for ln in lines)
        if not has_tags and not dialogue_dash and (len(lines) > MAX_LINES or any(len(ln) > r["chars"] for ln in lines)
                                                   or any(ln != ln.strip() or "  " in ln for ln in lines)):
            new = _rewrap(" ".join(lines), r["chars"])
            if new != ev.text:
                ev.text = new
                changes.append(f"#{n}: re-broke lines")
        nxt = events[i + 1] if i + 1 < len(events) else None
        limit_end = (nxt.start - min_gap_ms) if nxt else ev.start + int(MAX_DURATION_S * 1000)
        # Extend if too short or too fast, using free space before the next subtitle.
        chars = sum(len(x) for x in plain_lines(ev))
        want = max(int(MIN_DURATION_S * 1000) + 1, int(chars / r["cps_limit"] * 1000) + 1)
        want = min(want, int(MAX_DURATION_S * 1000))
        if ev.duration < want and ev.end < limit_end:
            new_end = min(ev.start + want, limit_end)
            changes.append(f"#{n}: extended {ev.duration}→{new_end - ev.start} ms")
            ev.end = new_end
        if ev.duration > MAX_DURATION_S * 1000:
            ev.end = ev.start + int(MAX_DURATION_S * 1000)
            changes.append(f"#{n}: trimmed to {MAX_DURATION_S:.0f}s")
        if nxt and nxt.start - ev.end < min_gap_ms and nxt.start != ev.end:
            ev.end = max(ev.start + 1, nxt.start - min_gap_ms)
            changes.append(f"#{n}: closed overlap / small gap to {min_gap_ms} ms")
    return changes


# ------------------------------------------------------------------ reports
def write_report(issues: list[Issue], src: str, lang: str, out_dir: Path, changes: list[str] | None = None,
                 remaining: list[Issue] | None = None) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, md_path = out_dir / "qc_report.csv", out_dir / "qc_report.md"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(Issue.__dataclass_fields__))
        w.writeheader()
        for i in issues:
            w.writerow(asdict(i))
    r = rules_for(lang)
    by_rule: dict[str, int] = {}
    for i in issues:
        by_rule[i.rule] = by_rule.get(i.rule, 0) + 1
    md = [f"# Subtitle QC: {Path(src).name}", "",
          f"Language: **{r['name']}** · max {r['chars']} characters per line, {MAX_LINES} lines, "
          f"{r['cps']} characters/second, {MIN_DURATION_S:.2f}s to {MAX_DURATION_S:.0f}s on screen, "
          f"{MIN_GAP_FRAMES}-frame minimum gap.", ""]
    if not issues:
        md.append("**PASS.** No problems found.")
    else:
        md += [f"**{len(issues)} problem(s) found.**", "", "| Rule | Count |", "|---|---|"]
        md += [f"| {k} | {v} |" for k, v in sorted(by_rule.items(), key=lambda x: -x[1])]
        md += ["", "| # | Starts | Rule | Detail | Text |", "|---|---|---|---|---|"]
        md += [f"| {i.number} | {i.start} | {i.rule} | {i.detail} | {i.text} |" for i in issues]
    if changes is not None:
        md += ["", f"## Automatic fixes ({len(changes)})", ""] + [f"- {c}" for c in changes]
    if remaining is not None:
        md += ["", f"## Still needs attention after fixing ({len(remaining)})", ""]
        md += [f"- #{i.number} {i.start} {i.rule}: {i.detail}" for i in remaining] or ["- Nothing. Ready to deliver."]
    md_path.write_text("\n".join(md), encoding="utf-8")
    return {"csv": csv_path, "markdown": md_path}


def run_qc(path: str, lang: str = "en", fps: float = 24.0, kids: bool = False,
           out_dir: str | None = None, fix: bool = False) -> dict:
    subs = pysubs2.load(path, encoding="utf-8")
    issues = qc(subs, lang, fps, kids)
    out = Path(out_dir or Path(path).parent / "qc")
    result: dict = {"issues": issues}
    if fix:
        changes = autofix(subs, lang, fps, kids)
        remaining = qc(subs, lang, fps, kids)
        fixed = out / (Path(path).stem + ".fixed" + Path(path).suffix)
        out.mkdir(parents=True, exist_ok=True)
        subs.save(str(fixed), encoding="utf-8")
        result.update(changes=changes, remaining=remaining, fixed=fixed)
        result["reports"] = write_report(issues, path, lang, out, changes, remaining)
    else:
        result["reports"] = write_report(issues, path, lang, out)
    return result


# ------------------------------------------------------------------ translation
def export_for_translation(path: str, target_lang: str, out_path: str, kids: bool = False) -> Path:
    """Write a JSON worksheet: one entry per subtitle with its character budget.

    Claude (or a translator) fills in "translation" for each entry, then
    `import_translation` builds the new subtitle file with the original timing.
    """
    subs = pysubs2.load(path, encoding="utf-8")
    r = rules_for(target_lang, kids)
    items = []
    for i, ev in enumerate([e for e in subs if not e.is_comment], 1):
        budget = int(ev.duration / 1000 * r["cps_limit"])
        items.append({"number": i, "start": ms_to_tc(ev.start), "seconds": round(ev.duration / 1000, 2),
                      "source": "\n".join(plain_lines(ev)),
                      "max_total_characters": min(budget, r["chars"] * MAX_LINES),
                      "max_line_characters": r["chars"], "translation": ""})
    out = Path(out_path)
    out.write_text(json.dumps({"source_file": str(path), "target_lang": target_lang,
                               "rules": r, "items": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def import_translation(worksheet: str, out_path: str) -> Path:
    data = json.loads(Path(worksheet).read_text(encoding="utf-8"))
    subs = pysubs2.load(data["source_file"], encoding="utf-8")
    r = data["rules"]
    events = [e for e in subs if not e.is_comment]
    for ev, item in zip(events, data["items"]):
        t = item.get("translation", "").strip()
        if not t:
            raise ValueError(f"Subtitle {item['number']} has no translation yet")
        lines = t.split("\n")
        if len(lines) <= MAX_LINES and all(len(x) <= r["chars"] for x in lines):
            ev.text = "\\N".join(x.strip() for x in lines)
        else:
            ev.text = _rewrap(" ".join(lines), r["chars"])
    subs.save(out_path, encoding="utf-8")
    return Path(out_path)


def translate_with_claude(worksheet: str, model: str | None = None, batch: int = 40) -> Path:
    """Fill a worksheet using the Claude API (needs ANTHROPIC_API_KEY).

    When Claude is running this toolkit directly in a session, it can fill the
    worksheet itself instead, so no API key is needed.
    """
    import anthropic

    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise RuntimeError("ANTHROPIC_API_KEY is not set. Fill the worksheet in a Claude session instead.")
    client = anthropic.Anthropic()
    model = model or os.environ.get("TOOLKIT_CLAUDE_MODEL", "claude-opus-5-5")
    p = Path(worksheet)
    data = json.loads(p.read_text(encoding="utf-8"))
    lang = LANGUAGE_RULES.get(data["target_lang"], {"name": data["target_lang"]})["name"]
    items = data["items"]
    for start in range(0, len(items), batch):
        chunk = items[start:start + batch]
        payload = [{k: it[k] for k in ("number", "source", "max_total_characters", "max_line_characters")}
                   for it in chunk]
        prompt = (
            f"Translate these film subtitles into {lang} for a premium streaming release. Follow the "
            f"Netflix Timed Text Style Guide for {lang}. Keep each translation within max_total_characters "
            f"(condense naturally if needed, never drop meaning), at most 2 lines, each line within "
            f"max_line_characters, split with \\n where a line break belongs. Keep speaker dashes. "
            f"Use the surrounding lines for context and keep names and tone consistent. Reply with only a JSON "
            f"list of objects with 'number' and 'translation'.\n\n" + json.dumps(payload, ensure_ascii=False))
        msg = client.messages.create(model=model, max_tokens=16000,
                                     messages=[{"role": "user", "content": prompt}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        found = json.loads(text[text.index("["): text.rindex("]") + 1])
        by_num = {f["number"]: f["translation"] for f in found}
        for it in chunk:
            it["translation"] = by_num.get(it["number"], it["translation"])
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
