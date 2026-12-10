"""One complete subtitle job, as the Windows app runs it.

video -> subtitles (+ SDH) -> Claude review (if an API key is set) -> QC/fix with
shot changes -> translations -> QC/fix each -> SRT, WebVTT and TTML for each.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable

from . import autosub, subtitles as st

Log = Callable[[str], None]


def _qc_until_pass(srt: Path, lang: str, fps: float, shots: Path, reports: Path, kids: bool, sdh: bool,
                   log: Log, use_claude: bool, cast: str) -> tuple[Path, int]:
    """Fix what can be fixed safely; with Claude, condense what is still too long or fast."""
    tag = lang + (".sdh" if sdh else "")
    r = st.run_qc(str(srt), lang, fps, kids, str(reports / f"qc_{tag}"), fix=True, sdh=sdh, shots=str(shots))
    current, left = Path(r["fixed"]), [i for i in r["remaining"] if i.severity == "error"]
    for attempt in range(2):
        if not left or not use_claude:
            break
        log(f"  {len(left)} line(s) still break the rules; asking Claude to condense them...")
        from .review import review_with_claude
        current, _ = review_with_claude(str(current), str(current), lang, cast=cast, kids=kids, sdh=sdh)
        r = st.run_qc(str(current), lang, fps, kids, str(reports / f"qc_{tag}"), fix=True, sdh=sdh,
                      shots=str(shots))
        current, left = Path(r["fixed"]), [i for i in r["remaining"] if i.severity == "error"]
    return current, len(left)


def run_job(video: str, out_root: str, source_lang: str | None = None, targets: list[str] | None = None,
            sdh: bool = False, kids: bool = False, cast: str = "", log: Log = print,
            model: str | None = None) -> dict:
    """Run everything for one video. Returns a summary with the delivered files."""
    use_claude = bool(os.environ.get("ANTHROPIC_API_KEY"))
    name = Path(video).stem
    out = Path(out_root) / name
    work = out / "working files"
    work.mkdir(parents=True, exist_ok=True)
    summary: dict = {"video": video, "folder": str(out), "languages": {}, "reviewed": use_claude, "problems": 0}

    log("Listening to the soundtrack and finding shot changes (this is the slow part)...")
    r = autosub.make_subtitles(video, source_lang, str(work / "draft"), sdh=False, kids=kids, model=model)
    lang, fps = r["language"], r["fps"]
    rules = st.rules_for(lang, kids)
    log(f"Heard {r['words']} words in {rules['name']}; made {r['events']} subtitles; "
        f"{r['shots']} shot changes; {r['unsure']} word(s) the model was unsure of.")
    if not r["events"]:
        log("No speech was found in this video. Check that it has a dialogue track.")
        summary["error"] = "no speech found"
        return summary
    draft = Path(r["files"]["srt"])
    shots = work / "draft" / "shots.json"
    transcript = work / "draft" / "transcript.json"
    review_json = work / "draft" / "review.json"

    def finish(srt: Path, code: str, kind: str = "") -> None:
        tag = code + kind
        files = autosub.export_all(st.load_subs(str(srt)), out / f"{name}.{tag}", code, fps)
        summary["languages"][tag] = {k: str(v) for k, v in files.items()}

    # --- source language
    src = draft
    if use_claude:
        log("Claude is reviewing every line (mishearings, names, punctuation, two speakers)...")
        from .review import review_with_claude, write_notes
        src, changes = review_with_claude(str(draft), str(work / f"{name}.{lang}.reviewed.srt"), lang,
                                          str(review_json), cast, kids)
        write_notes(changes, r["unsure"], out / f"Review notes ({lang}).md", rules["name"])
        guesses = sum(c["guess"] for c in changes)
        log(f"  {len(changes)} line(s) corrected; {guesses} of them are guesses to check by ear.")
    final, left = _qc_until_pass(src, lang, fps, shots, work, kids, False, log, use_claude, cast)
    summary["problems"] += left
    finish(final, lang)
    log(f"{rules['name']}: " + ("PASS" if not left else f"{left} line(s) still need a person"))

    # --- SDH version (same words, SDH rules, sound cues)
    if sdh:
        log("Making the deaf and hard of hearing (SDH) version and listening for music and sounds...")
        rs = autosub.make_subtitles(video, lang, str(work / "sdh"), fps=fps, sdh=True, kids=kids,
                                    words_json=str(transcript))
        sdh_src = Path(rs["files"]["srt"])
        if use_claude:
            from .review import review_with_claude
            sdh_src, _ = review_with_claude(str(sdh_src), str(work / f"{name}.{lang}.sdh.reviewed.srt"), lang,
                                            str(work / "sdh" / "review.json"), cast, kids, sdh=True)
        sdh_final, sdh_left = _qc_until_pass(sdh_src, lang, fps, shots, work, kids, True, log, use_claude, cast)
        summary["problems"] += sdh_left
        finish(sdh_final, lang, ".sdh")
        log(f"SDH: {rs['cues']} sound cue(s) suggested; " + ("PASS" if not sdh_left else f"{sdh_left} to fix"))

    # --- translations
    for code in targets or []:
        code = code.lower()
        if code == lang:
            continue
        name_t = st.rules_for(code)["name"]
        if not use_claude:
            log(f"{name_t}: skipped (translation needs a Claude API key).")
            continue
        log(f"Translating into {name_t}...")
        ws = st.export_for_translation(str(final), code, str(work / f"{code}.worksheet.json"), kids)
        st.translate_with_claude(str(ws))
        tr = st.import_translation(str(ws), str(work / f"{name}.{code}.srt"))
        t_final, t_left = _qc_until_pass(tr, code, fps, shots, work, kids, False, log, True, cast)
        summary["problems"] += t_left
        finish(t_final, code)
        log(f"{name_t}: " + ("PASS" if not t_left else f"{t_left} line(s) still need a person"))

    # --- reports next to the files
    for qc_dir in sorted(work.glob("qc_*")):
        md = qc_dir / "qc_report.md"
        if md.is_file():
            shutil.copy(md, out / f"QC report ({qc_dir.name[3:]}).md")
    _write_readme(out, summary, rules["name"], r["unsure"])
    log("Done.")
    return summary


def _write_readme(out: Path, summary: dict, lang_name: str, unsure: int) -> None:
    langs = ", ".join(summary["languages"]) or "none"
    text = [
        "SUBTITLES - READ ME FIRST", "",
        f"Video: {Path(summary['video']).name}",
        f"Languages delivered: {langs}",
        "Each language comes as .srt, .vtt and .ttml (TTML/IMSC 1.1 is the format streamers ingest).", "",
        ("All files pass the timed-text checks." if not summary["problems"] else
         f"{summary['problems']} line(s) still break a rule: see the QC report files."), "",
    ]
    if summary["reviewed"]:
        text += ["Claude reviewed and corrected the text. See 'Review notes' for every change; lines marked",
                 "'listen' are guesses and should be checked against the video."]
    else:
        text += ["This is the MACHINE DRAFT: no Claude review was done (no API key was entered).",
                 f"About 1 word in 15 to 20 may be misheard; {unsure} uncertain word(s) are listed in",
                 "'working files/draft/review.json'. Send the draft for review before delivery."]
    text += ["", "A person should watch the final file once before it goes to air.", "",
             "The 'working files' folder holds the transcript, shot changes and drafts."]
    (out / "READ ME FIRST.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    (out / "working files" / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
