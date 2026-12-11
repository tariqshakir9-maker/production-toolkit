"""Claude's review pass over machine-made subtitles, for unattended runs (the app).

In a chat session Claude does this by reading the file itself (see CLAUDE.md).
Here the same job goes through the Claude API: fix clear mishearings, use the
cast list for names, mark two speakers in one subtitle, and condense lines that
read too fast. Claude cannot hear the audio, so every change is listed in
review_notes.md, with guesses marked for a person to listen to.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import subtitles as st

PROMPT = """You are the senior subtitle editor reviewing a machine-made {lang} subtitle file for a
premium streaming release (film/TV drama). The words came from speech recognition, so some are
misheard. You cannot hear the audio: change words only where the context makes the mistake clear.

For each subtitle you get its number, text, length on screen (seconds), the most characters it may
hold at the allowed reading speed (max_chars), whether it is too fast now, and any words the speech
model was unsure of.

Fix, following the Netflix Timed Text Style Guide for {lang}:
- Misheard words and nonsense phrases that context makes clear (mark guess=true when unsure).
- Names: spell characters as in the cast list below.
- Punctuation and capitalisation, including a missing question mark.
- Two people speaking in one subtitle: use the dual-speaker format ({dash}), one line per speaker.
- Lines marked too_fast: condense to fit max_chars, keeping the meaning.
- Keep lines at most {chars} characters, at most 2 lines, with \\n between lines.
Do not rewrite lines that are fine. Do not change the number of subtitles.

Cast list / character names: {cast}

Reply with only a JSON list of the subtitles you changed, each as
{{"number": n, "text": "...", "reason": "short reason", "guess": true/false}}.
Reply [] if nothing needs changing.

Subtitles:
{payload}
"""


CHANGE = {"type": "object", "required": ["number", "text", "reason", "guess"],
          "properties": {"number": {"type": "integer"}, "text": {"type": "string"},
                         "reason": {"type": "string"}, "guess": {"type": "boolean"}}}


def _alike(a: str, b: str) -> float:
    """How alike two lines are, 0 to 1. A real correction changes a word or two: 0.8 and up."""
    import difflib
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()


def review_with_claude(srt: str, out_srt: str, lang: str, review_json: str | None = None, cast: str = "",
                       kids: bool = False, sdh: bool = False, model: str | None = None,
                       batch: int | None = None) -> tuple[Path, list[dict]]:
    """Returns the reviewed file and the list of changes made."""
    from . import claude_api

    batch = batch or claude_api.batch(120, 25)

    rules = st.rules_for(lang, kids, sdh)
    subs = st.load_subs(srt)
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    unsure: dict[int, list[str]] = {}
    if review_json and Path(review_json).is_file():
        for u in json.loads(Path(review_json).read_text(encoding="utf-8")).get("unsure_words", []):
            unsure.setdefault(u["subtitle"], []).append(u["word"].strip())
    items = []
    for n, ev in enumerate(events, 1):
        secs = ev.duration / 1000
        items.append({"number": n, "text": "\n".join(st.plain_lines(ev)), "seconds": round(secs, 2),
                      "max_chars": min(int(secs * rules["cps_limit"]), rules["chars"] * st.MAX_LINES),
                      "too_fast": st.reading_speed(ev, rules) > rules["cps_limit"] + 0.05,
                      "unsure_words": unsure.get(n, [])})
    changes: list[dict] = []
    local = claude_api.engine() == "local"
    for start in range(0, len(items), batch):
        chunk = items[start:start + batch]
        prompt = PROMPT.format(lang=rules["name"], dash="a hyphen" + (" and a space" if rules.get("dash", "-") != "-"
                                                                      else " with no space") + " before each line",
                               chars=rules["chars"], cast=cast.strip() or "(none given)",
                               payload=json.dumps(chunk, ensure_ascii=False))
        if local:   # a small model tends to copy every line back: that is slow
            prompt += ('\nMost subtitles are already right: leave those out of your reply completely. For example, '
                       'if only subtitle 12 has a mistake, your whole reply is {"items": [{"number": 12, "text": '
                       '"the corrected text", "reason": "misheard word", "guess": false}]}. Keep each reason to a '
                       'few words.')
        found = claude_api.ask_list(prompt, CHANGE, model, answer=3500)
        for f in found:
            try:
                n = int(f.get("number", 0))
            except (TypeError, ValueError):
                continue
            if start < n <= start + len(chunk) and str(f.get("text") or "").strip():
                ev = events[n - 1]
                before = "\n".join(st.plain_lines(ev))
                new = str(f["text"]).strip()
                if new == before:
                    continue
                if local and not chunk[n - start - 1]["too_fast"] and _alike(before, new) < 0.5:
                    continue   # a small model sometimes rewrites a whole line: that is not a correction
                lines = [x.strip() for x in new.split("\n") if x.strip()]
                if len(lines) <= st.MAX_LINES and all(st.char_count(x, rules) <= rules["chars"] for x in lines):
                    ev.text = "\\N".join(lines)
                else:
                    ev.text = st._rewrap(" ".join(lines), rules["chars"], rules)
                changes.append({"number": n, "before": before, "after": "\n".join(st.plain_lines(ev)),
                                "reason": str(f.get("reason") or ""), "guess": bool(f.get("guess"))})
    Path(out_srt).parent.mkdir(parents=True, exist_ok=True)
    subs.save(out_srt, encoding="utf-8")
    return Path(out_srt), changes


def write_notes(changes: list[dict], unsure_count: int, path: Path, lang_name: str) -> Path:
    def cell(s: str) -> str:
        return s.replace("\n", " / ").replace("|", "\\|")

    lines = [f"# Review notes ({lang_name})", "",
             "Claude reviewed this file by reading it. Claude cannot hear the audio, so changes are based on "
             "context. Lines marked **listen** are guesses: a person should check them against the video.", ""]
    if changes:
        lines += ["| # | Machine heard | Final | Why | Check |", "|---|---|---|---|---|"]
        lines += [f"| {c['number']} | {cell(c['before'])} | {cell(c['after'])} | {cell(c['reason'])} | "
                  f"{'listen' if c['guess'] else ''} |" for c in changes]
    else:
        lines.append("No changes were needed.")
    lines += ["", f"The speech model was unsure of {unsure_count} word(s); see review.json for their times.",
              "Character names are spelled from the cast list if one was given, otherwise by sound."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path
