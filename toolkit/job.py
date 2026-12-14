"""One complete subtitle job, as the Windows app runs it.

video -> subtitles (+ SDH) -> Claude review (if an API key is set) -> QC/fix with
shot changes -> translations -> QC/fix each -> SRT, WebVTT, TTML, iTT and SCC for each
(+ a Filmhub-ready English SDH pack).
"""
from __future__ import annotations

import json
import os
import re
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
        from .claude_api import engine_name
        log(f"  {len(left)} line(s) still break the rules; asking {engine_name()} to condense them...")
        from .review import review_with_claude
        current, _ = review_with_claude(str(current), str(current), lang, cast=cast, kids=kids, sdh=sdh)
        r = st.run_qc(str(current), lang, fps, kids, str(reports / f"qc_{tag}"), fix=True, sdh=sdh,
                      shots=str(shots))
        current, left = Path(r["fixed"]), [i for i in r["remaining"] if i.severity == "error"]
    return current, len(left)


def cues_into(sdh_srt: Path, rules: dict) -> dict[str, str]:
    """Put the app's sound descriptions, which it writes in English, into the film's language
    (one question for all of them). Changes the file in place and returns {new wording: English},
    empty when there was nothing to change or the answer could not be used."""
    from . import claude_api

    lang_name = rules["name"]
    subs = st.load_subs(str(sdh_srt))
    cues = sorted({e.plaintext for e in subs if re.fullmatch(r"\[[^\]\n]+\]", e.plaintext)})
    if not cues:
        return {}
    item = {"type": "object", "required": ["english", "translation"],
            "properties": {"english": {"type": "string"}, "translation": {"type": "string"}}}
    try:
        found = claude_api.ask_list(
            f"These sound descriptions come from subtitles for the deaf and hard of hearing. Put each into "
            f"{lang_name} the way {lang_name} SDH subtitles word it: short, lower case, inside square brackets. "
            f"Reply with only a JSON list of objects with 'english' (as given) and 'translation'.\n\n"
            + json.dumps(cues, ensure_ascii=False), item, answer=1500)
    except RuntimeError:
        return {}
    said = {str(f.get("english", "")).strip(): str(f.get("translation", "")).strip() for f in found}
    said = {en: tr for en, tr in said.items()
            if en in cues and re.fullmatch(r"\[[^\]\n]+\]", tr) and st.char_count(tr, rules) <= rules["chars"]}
    for e in subs:
        if e.plaintext in said:
            e.text = said[e.plaintext]
    subs.save(str(sdh_srt), encoding="utf-8")
    return {tr: en for en, tr in said.items()}


def english_sdh_from(sdh_srt: Path, review_json: Path, work: Path, name: str, kids: bool = False,
                     english: dict[str, str] | None = None) -> Path:
    """The SDH file of a film in another language, translated into English. The sound descriptions
    the app wrote itself go back to its own English wording (`english`, from `cues_into`, or as
    they are when they were never translated); anything a reviewer added or reworded is
    translated with the dialogue."""
    ws = st.export_for_translation(str(sdh_srt), "en", str(work / "en.sdh.worksheet.json"), kids, sdh=True)
    sheet = json.loads(ws.read_text(encoding="utf-8"))
    ours = {f"[{c['cue']}]" for c in json.loads(Path(review_json).read_text(encoding="utf-8")).get("sound_cues", [])}
    ours = {**{x: x for x in ours}, **(english or {})}
    for item in sheet["items"]:
        if item["source"] in ours:
            item["translation"] = ours[item["source"]]
    ws.write_text(json.dumps(sheet, ensure_ascii=False, indent=2), encoding="utf-8")
    st.translate_with_claude(str(ws))
    return st.import_translation(str(ws), str(work / f"{name}.en.sdh.srt"))


def run_job(video: str, out_root: str, source_lang: str | None = None, targets: list[str] | None = None,
            sdh: bool = False, kids: bool = False, cast: str = "", log: Log = print,
            model: str | None = None) -> dict:
    """Run everything for one video. Returns a summary with the delivered files."""
    from . import claude_api
    from .learning import Lessons, apply_subtitles, learn_subtitles

    eng = claude_api.engine()
    use_claude = bool(eng)
    if eng == "local":
        claude_api.prepare_local(log)
    name = Path(video).stem
    out = Path(out_root) / name
    work = out / "working files"
    work.mkdir(parents=True, exist_ok=True)
    summary: dict = {"video": video, "folder": str(out), "languages": {}, "reviewed": use_claude, "problems": 0,
                     "engine": eng}

    said: dict[str, int] = {}

    def progress(kind: str, done: float, total: float) -> None:
        """On a long film, say how far along the two slow steps are (every tenth of the way)."""
        if total <= 0 or (kind == "speech" and total < 20 * 60) or (kind == "sounds" and total < 150):
            return
        tenth = int(done / total * 10)
        if 0 < tenth < 10 and tenth > said.get(kind, 0):
            said[kind] = tenth
            log(f"  Heard {round(done / 60)} of {round(total / 60)} minutes..." if kind == "speech" else
                f"  Listened to {tenth * 10}% of the pauses for sounds...")

    log("Listening to the soundtrack and finding shot changes (this is the slow part)...")
    r = autosub.make_subtitles(video, source_lang, str(work / "draft"), sdh=False, kids=kids, model=model,
                               progress=progress)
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

    # --- lessons: words the speech model is known to mishear, learned from earlier reviews
    lessons = Lessons.load()
    subs = st.load_subs(str(draft))
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    fixed, learned = apply_subtitles(lessons, lang, [e.text for e in events])
    if learned:
        for e, t in zip(events, fixed):
            e.text = t
        draft = work / "draft" / f"{draft.stem}.learned.srt"
        subs.save(str(draft), encoding="utf-8")
        (out / f"Learned fixes ({lang}).txt").write_text("\n".join(learned) + "\n", encoding="utf-8")
        log(f"  Fixed {len(learned)} line(s) with lessons learned from earlier reviews.")
    summary["lessons_applied"] = len(learned)

    # --- source language
    src = draft
    if use_claude:
        who = claude_api.engine_name()
        log(f"{who[0].upper() + who[1:]} is reviewing every line (mishearings, names, punctuation, "
            f"two speakers)...")
        from .review import review_with_claude, write_notes
        src, changes = review_with_claude(str(draft), str(work / f"{name}.{lang}.reviewed.srt"), lang,
                                          str(review_json), cast, kids)
        write_notes(changes, r["unsure"], out / f"Review notes ({lang}).md", rules["name"])
        guesses = sum(c["guess"] for c in changes)
        log(f"  {len(changes)} line(s) corrected; {guesses} of them are guesses to check by ear.")
        if eng == "claude":  # learn from Claude only: the local model is the student
            from .learning import pair_by_time
            n = learn_subtitles(lessons, lang, pair_by_time(_timed(draft), _timed(src)), name)
            lessons.save()
            log(f"  Learned from {n} correction(s) for next time.")
    log("Checking every subtitle against the streaming rules (reading speed, length, timing, shot changes)...")
    final, left = _qc_until_pass(src, lang, fps, shots, work, kids, False, log, use_claude, cast)
    summary["problems"] += left
    finish(final, lang)
    log(f"{rules['name']}: " + ("PASS" if not left else f"{left} line(s) still need a person"))

    # --- SDH version (same words, SDH rules, sound cues)
    if sdh:
        log("Making the deaf and hard of hearing (SDH) version and listening for music and sounds...")
        rs = autosub.make_subtitles(video, lang, str(work / "sdh"), fps=fps, sdh=True, kids=kids,
                                    words_json=str(transcript), progress=progress)
        sdh_src = Path(rs["files"]["srt"])
        cue_english: dict[str, str] = {}
        if use_claude and lang != "en" and rs["cues"]:
            cue_english = cues_into(sdh_src, st.rules_for(lang, kids, True))     # "[gunfire]" becomes "[disparos]" in a Spanish file
            if cue_english:
                log(f"  Put {len(cue_english)} sound description(s) into {rules['name']}.")
        if use_claude:
            from .review import review_with_claude
            sdh_src, _ = review_with_claude(str(sdh_src), str(work / f"{name}.{lang}.sdh.reviewed.srt"), lang,
                                            str(work / "sdh" / "review.json"), cast, kids, sdh=True)
        sdh_final, sdh_left = _qc_until_pass(sdh_src, lang, fps, shots, work, kids, True, log, use_claude, cast)
        summary["problems"] += sdh_left
        finish(sdh_final, lang, ".sdh")
        log(f"SDH: {rs['cues']} sound cue(s) suggested; " + ("PASS" if not sdh_left else f"{sdh_left} to fix"))
        english_sdh = sdh_final if lang == "en" else None
        if lang != "en" and "en" in [c.lower() for c in targets or []]:
            # Filmhub wants an English SDH file with every title, whatever language the film is in.
            if not use_claude:
                log("English SDH: skipped (translating needs Claude or the free AI).")
            else:
                log("Translating the SDH version into English (stores ask for English SDH with every film)...")
                tr = english_sdh_from(sdh_final, work / "sdh" / "review.json", work, name, kids, cue_english)
                english_sdh, en_left = _qc_until_pass(tr, "en", fps, shots, work, kids, True, log, True, cast)
                summary["problems"] += en_left
                finish(english_sdh, "en", ".sdh")
                log("English SDH: " + ("PASS" if not en_left else f"{en_left} line(s) still need a person"))
        if english_sdh:    # in Filmhub's own caption style, with a sheet saying whether it follows their rules
            from .delivery import filmhub_pack
            pack = filmhub_pack(english_sdh, out / "Filmhub-ready", name, fps)
            summary["filmhub"] = {"folder": str(out / "Filmhub-ready"), "problems": len(pack["problems"]),
                                  "files": {k: str(v) for k, v in pack["files"].items()}}
            log("Filmhub-ready English SDH: " + ("follows Filmhub's caption rules" if not pack["problems"] else
                                                 f"{len(pack['problems'])} thing(s) to fix, see 'Filmhub check'"))

    # --- translations
    for code in targets or []:
        code = code.lower()
        if code == lang:
            continue
        name_t = st.rules_for(code)["name"]
        if not use_claude:
            log(f"{name_t}: skipped (translation needs Claude or the free AI).")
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
    for qc_dir in sorted(work.glob("qc_*")):   # the page a client can be handed; the .md and .csv stay in working files
        page = qc_dir / "qc_report.html"
        if page.is_file():
            shutil.copy(page, out / f"QC report ({qc_dir.name[3:]}).html")
            (out / f"QC report ({qc_dir.name[3:]}).md").unlink(missing_ok=True)   # from a run before version 1.5
    _write_readme(out, summary, rules["name"], r["unsure"])
    log("Done.")
    return summary


def _timed(path: Path) -> list[tuple[int, int, str]]:
    return [(e.start, e.end, e.text) for e in sorted(st.load_subs(str(path)), key=lambda e: e.start)
            if not e.is_comment]


def _write_readme(out: Path, summary: dict, lang_name: str, unsure: int) -> None:
    langs = ", ".join(summary["languages"]) or "none"
    text = [
        "SUBTITLES - READ ME FIRST", "",
        f"Video: {Path(summary['video']).name}",
        f"Languages delivered: {langs}",
        "Each language comes as .srt, .vtt, .ttml (TTML/IMSC 1.1, what streamers ingest), .itt (Apple)",
        "and, for Western European languages, .scc (US broadcast captions, 29.97 drop-frame).", "",
        ("All files pass the timed-text checks." if not summary["problems"] else
         f"{summary['problems']} line(s) still break a rule: see the QC report files."), "",
    ]
    if summary.get("engine") == "local":
        text += ["The FREE AI on this computer reviewed the text (not Claude): it is weaker, so have",
                 "the file checked. See 'Review notes'; lines marked 'listen' are guesses."]
    elif summary["reviewed"]:
        text += ["Claude reviewed and corrected the text. See 'Review notes' for every change; lines marked",
                 "'listen' are guesses and should be checked against the video."]
    else:
        text += ["This is the MACHINE DRAFT: no review was done (no thinking engine was chosen).",
                 f"About 1 word in 15 to 20 may be misheard; {unsure} uncertain word(s) are listed in",
                 "'working files/draft/review.json'. Send the draft for review before delivery."]
    if summary.get("filmhub"):
        text += ["", "The 'Filmhub-ready' folder holds the English SDH file in the style Filmhub asks for",
                 "(sounds in capitals, no italics); its 'Filmhub check' sheet says whether it follows their rules."]
    if summary.get("lessons_applied"):
        text += [f"{summary['lessons_applied']} line(s) were fixed with lessons the app learned from earlier "
                 "reviews (see 'Learned fixes')."]
    text += ["", "A person should watch the final file once before it goes to air.", "",
             "The 'working files' folder holds the transcript, shot changes and drafts."]
    (out / "READ ME FIRST.txt").write_text("\n".join(text) + "\n", encoding="utf-8")
    (out / "working files" / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
