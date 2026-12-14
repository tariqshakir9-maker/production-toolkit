"""Subtitles from a film or episode, start to finish.

video -> words with times (Whisper) -> subtitle events cut to Netflix rules ->
times snapped to shot changes -> automatic QC fixes -> optional SDH sound cues
-> reports and delivery files (SRT, WebVTT, TTML/IMSC 1.1, iTT and SCC).

The automatic transcript is a first draft. Names, slang, overlapping speech,
accents and quiet lines are where speech recognition makes mistakes, so the
review list highlights words Whisper was unsure of, and a person (or Claude in
the session) checks the text before delivery.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pysubs2

from . import subtitles as st
from .media import SoundEvent, Word

SENTENCE_END = re.compile(r"[.?!…]['\"”’)]*$")
CLAUSE_END = re.compile(r"[,;:–—-]['\"”’)]*$")
HARD_PAUSE = 1.0      # seconds of silence that always ends a subtitle
SOFT_PAUSE = 0.35     # a pause after a sentence ends a subtitle
LOW_CONFIDENCE = 0.5  # Whisper word probability below this goes on the review list


def _frame(sec: float, fps: float) -> int:
    return round(sec * fps)


def _ms(frame: int, fps: float) -> int:
    return round(frame * 1000 / fps)


# ------------------------------------------------------------------ segmentation
def _join(words: list[Word]) -> str:
    return re.sub(r"\s+", " ", "".join(w.text for w in words)).strip()


def repair_word_times(words: list[Word]) -> int:
    """Fix a known Whisper timing slip: the first word of a sentence sometimes gets the
    time of the end of the previous stretch of speech, far from the rest of its sentence
    ("Shouldn't ... [55 s] ... you be down there?"). A word with no punctuation followed
    by a long gap is moved to just before the word it belongs with, but only when it
    stands alone: the word before it ends a sentence (or it is the first word). A word
    that simply ends unpunctuated speech ("... awesome in space") stays where it is."""
    moved = 0
    end_mark = r"[.?!…,;:\-–—]['\"”’)]*$"
    for i in range(len(words) - 1):
        w, nxt = words[i], words[i + 1]
        alone = i == 0 or bool(re.search(r"[.?!…]['\"”’)]*$", words[i - 1].text.strip()))
        if alone and nxt.start - w.end > 1.5 and not re.search(end_mark, w.text.strip()):
            dur = min(max(w.end - w.start, 0.15), 0.4)
            new_start = max(nxt.start - dur - 0.05, words[i - 1].end if i else 0.0)
            words[i] = Word(w.text, round(new_start, 3), round(new_start + dur, 3), w.prob)
            moved += 1
    return moved


def segment(words: list[Word], rules: dict) -> list[list[Word]]:
    """Group words into subtitle-sized pieces.

    A subtitle ends at a long pause, at a sentence end followed by a pause, when
    the next word would make it longer than two full lines or seven seconds, and
    preferably at punctuation or before a conjunction/preposition.
    """
    limit = rules["chars"] * st.MAX_LINES
    groups: list[list[Word]] = []
    cur: list[Word] = []
    for i, w in enumerate(words):
        if cur:
            pause = w.start - cur[-1].end
            text = _join(cur)
            too_long = st.char_count(_join(cur + [w]), rules) > limit or w.end - cur[0].start > st.MAX_DURATION_S
            sentence_done = bool(SENTENCE_END.search(text))
            if pause >= HARD_PAUSE:
                groups.append(cur)
                cur = []
            elif too_long or (sentence_done and (
                    pause >= SOFT_PAUSE or st.char_count(text, rules) >= rules["chars"] * 0.8)):
                if too_long and not sentence_done:
                    cur, carry = _best_split(cur, rules)
                    groups.append(cur)
                    cur = carry
                else:
                    groups.append(cur)
                    cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return _merge_fragments(groups, rules)


def _merge_fragments(groups: list[list[Word]], rules: dict) -> list[list[Word]]:
    """Join a tiny unfinished piece ("Now," / "Tom,") onto the words that complete it,
    when the two fit in one subtitle and the pause between them is under 2 seconds."""
    limit = rules["chars"] * st.MAX_LINES
    out: list[list[Word]] = []
    for g in groups:
        if out:
            prev = out[-1]
            text = _join(prev)
            if (len(text) <= 15 and not SENTENCE_END.search(text) and g[0].start - prev[-1].end < 2.0
                    and st.char_count(_join(prev + g), rules) <= limit
                    and g[-1].end - prev[0].start <= st.MAX_DURATION_S):
                out[-1] = prev + g
                continue
        out.append(g)
    return out


def _best_split(cur: list[Word], rules: dict) -> tuple[list[Word], list[Word]]:
    """Where to end a subtitle that is getting too long: after punctuation, or before a
    conjunction/preposition, keeping at least 40% of the words in the first part."""
    best, best_score = len(cur), None
    for k in range(max(1, int(len(cur) * 0.4)), len(cur)):
        left = _join(cur[:k])
        nxt = re.sub(r"[^\w']", "", cur[k].text).lower()
        score = (0 if SENTENCE_END.search(left) else 1 if CLAUSE_END.search(left) else
                 2 if nxt in st.BREAK_BEFORE else 3, -k)
        if best_score is None or score < best_score:
            best, best_score = k, score
    return cur[:best], cur[best:]


def build_events(groups: list[list[Word]], rules: dict, fps: float) -> pysubs2.SSAFile:
    """Timed events from word groups: in-time at the first word, out-time after the last,
    extended for minimum duration and reading speed into the free time that follows."""
    subs = pysubs2.SSAFile()
    gap = st.MIN_GAP_FRAMES
    for i, g in enumerate(groups):
        text = _join(g)
        start_f = _frame(g[0].start, fps)
        end_f = _frame(g[-1].end, fps)
        next_f = _frame(groups[i + 1][0].start, fps) if i + 1 < len(groups) else None
        chars = st.char_count(text, rules)
        want = max(_frame(st.MIN_DURATION_S, fps), -(-int(chars / rules["cps_limit"] * fps * 1000) // 1000))
        want = max(want, end_f - start_f)
        latest = next_f - gap if next_f is not None else start_f + _frame(st.MAX_DURATION_S, fps)
        end_f = max(end_f, min(start_f + want, latest))
        end_f = min(end_f, start_f + _frame(st.MAX_DURATION_S, fps))
        subs.append(pysubs2.SSAEvent(start=_ms(start_f, fps), end=_ms(max(end_f, start_f + 1), fps),
                                     text=st._rewrap(text, rules["chars"], rules)))
    return subs


# ------------------------------------------------------------------ shot changes
def snap_to_shots(subs: pysubs2.SSAFile, shots: list[float], fps: float, rules: dict | None = None) -> list[str]:
    """Apply Netflix's shot-change timing rules (half a second = 12 frames at 24 fps).

    In-times: dialogue starting on or up to half a second after a cut starts on the
    cut; dialogue starting just before a cut starts at least half a second before it.
    Out-times: within half a second before a cut -> 2 frames before the cut; just after
    a cut -> 2 frames before it, or half a second after it if the line runs on.
    With `rules`, reading speed is protected: a line is only pulled back if it stays
    readable, otherwise it runs on past the cut and the next line starts a few frames
    later to make room.
    """
    def readable(ev: pysubs2.SSAEvent, start: int, end: int) -> bool:
        if not rules:
            return False
        chars = sum(st.char_count(x, rules) for x in st.plain_lines(ev))
        return end > start and chars / ((end - start) / fps) <= rules["cps_limit"]

    half = round(fps / 2)
    cuts = sorted({_frame(s, fps) for s in shots})
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    changes: list[str] = []
    min_len = _frame(st.MIN_DURATION_S, fps)
    for i, ev in enumerate(events):
        prev_end = _frame(events[i - 1].end / 1000, fps) if i else -10**9
        nxt_start = _frame(events[i + 1].start / 1000, fps) if i + 1 < len(events) else 10**9
        s, e = _frame(ev.start / 1000, fps), _frame(ev.end / 1000, fps)
        for c in cuts:
            if c <= s <= c + half and s != c and c >= prev_end + st.MIN_GAP_FRAMES:
                changes.append(f"#{i + 1}: in-time moved to the shot change")
                s = c
                break
            if c - half < s < c:
                if c - half >= prev_end + st.MIN_GAP_FRAMES:
                    changes.append(f"#{i + 1}: in-time moved to half a second before the shot change")
                    s = c - half
                elif c - s <= 4 and e - c >= min_len:
                    changes.append(f"#{i + 1}: in-time moved forward to the shot change")
                    s = c
                break
        for c in cuts:
            if c - half <= e < c and e != c - st.MIN_GAP_FRAMES and c - st.MIN_GAP_FRAMES - s >= min_len:
                changes.append(f"#{i + 1}: out-time set to 2 frames before the shot change")
                e = c - st.MIN_GAP_FRAMES
                break
            if c <= e < c + half:
                back = c - st.MIN_GAP_FRAMES
                next_on_cut = c < nxt_start <= c + half
                if back - s >= min_len and (e - c <= 3 or (next_on_cut and readable(ev, s, back))):
                    e = back
                    changes.append(f"#{i + 1}: out-time pulled back to 2 frames before the shot change")
                elif c + half <= nxt_start - st.MIN_GAP_FRAMES and c + half - s <= _frame(st.MAX_DURATION_S, fps):
                    e = c + half
                    changes.append(f"#{i + 1}: out-time extended to half a second after the shot change")
                elif rules and i + 1 < len(events) and c + half - s <= _frame(st.MAX_DURATION_S, fps):
                    # run on past the cut and start the next line a few frames later
                    nxt = events[i + 1]
                    new_start = c + half + st.MIN_GAP_FRAMES
                    nxt_end = _frame(nxt.end / 1000, fps)
                    limit = _frame(events[i + 2].start / 1000, fps) - st.MIN_GAP_FRAMES if i + 2 < len(events) else 10**9
                    chars = sum(st.char_count(x, rules) for x in st.plain_lines(nxt))
                    need = max(min_len, -(-int(chars * fps * 100) // int(rules["cps_limit"] * 100)))
                    new_end = min(max(nxt_end, new_start + need), limit)
                    if 0 <= new_start - nxt_start <= 6 and new_end - new_start >= min_len and readable(nxt, new_start, new_end):
                        e = c + half
                        nxt.start, nxt.end = _ms(new_start, fps), _ms(new_end, fps)
                        changes.append(f"#{i + 1}: out-time extended to half a second after the shot change; "
                                       f"#{i + 2} starts {new_start - nxt_start} frame(s) later")
                break
        ev.start, ev.end = _ms(s, fps), _ms(e, fps)
    return changes


def close_gaps(subs: pysubs2.SSAFile, fps: float) -> list[str]:
    """Gaps must be exactly 2 frames or at least half a second: overlaps, touching
    subtitles and 3-11 frame gaps are closed to 2 frames by moving the earlier out-time."""
    half = round(fps / 2)
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    changes = []
    for i in range(len(events) - 1):
        a, b = events[i], events[i + 1]
        gap = _frame(b.start / 1000, fps) - _frame(a.end / 1000, fps)
        if gap != st.MIN_GAP_FRAMES and gap < half:
            new_end = _frame(b.start / 1000, fps) - st.MIN_GAP_FRAMES
            if new_end > _frame(a.start / 1000, fps):
                a.end = _ms(new_end, fps)
                changes.append(f"#{i + 1}: {gap}-frame gap set to 2 frames")
    return changes


def settle(subs: pysubs2.SSAFile, shots: list[float], fps: float, rules: dict | None = None) -> list[str]:
    """Apply the shot-change rules and the gap rule together. Fixing one can upset the
    other, so repeat until nothing changes (at most a few rounds)."""
    log: list[str] = []
    for _ in range(4):
        changes = snap_to_shots(subs, shots, fps, rules) + close_gaps(subs, fps)
        if not changes:
            break
        log += changes
    return log


def shot_issues(subs: pysubs2.SSAFile, shots: list[float], fps: float) -> list[st.Issue]:
    """QC against shot changes (needs the video's cut list)."""
    half = round(fps / 2)
    cuts = sorted({_frame(s, fps) for s in shots})
    issues = []
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    for n, ev in enumerate(events, 1):
        s, e = _frame(ev.start / 1000, fps), _frame(ev.end / 1000, fps)
        text = " / ".join(st.plain_lines(ev))
        for c in cuts:
            if c - half < s < c:
                issues.append(st.Issue(n, st.ms_to_tc(ev.start), "In-time just before a shot change",
                                       f"{c - s} frame(s) before a cut: start on the cut or at least half a "
                                       f"second before it", text, True))
            elif c < s <= c + half:
                issues.append(st.Issue(n, st.ms_to_tc(ev.start), "In-time just after a shot change",
                                       f"{s - c} frame(s) after a cut: start on the cut", text, True, "warning"))
            if c - half <= e < c and e != c - st.MIN_GAP_FRAMES:
                issues.append(st.Issue(n, st.ms_to_tc(ev.start), "Out-time near a shot change",
                                       f"ends {c - e} frame(s) before a cut: end 2 frames before it", text, True,
                                       "warning"))
            elif c <= e < c + half:
                issues.append(st.Issue(n, st.ms_to_tc(ev.start), "Out-time just after a shot change",
                                       f"ends {e - c} frame(s) after a cut: end 2 frames before it or at least "
                                       f"half a second after it", text, True, "warning"))
    return issues


# ------------------------------------------------------------------ SDH sound cues
# AudioSet label -> SDH wording. Only distinct, story-relevant sounds; generic labels
# ("Speech", "Sound effect", "Inside, small room") are ignored.
SDH_CUES = {
    "Music": "music playing", "Gunshot, gunfire": "gunshot", "Machine gun": "gunfire", "Explosion": "explosion",
    "Siren": "siren wailing", "Police car (siren)": "siren wailing", "Ambulance (siren)": "siren wailing",
    "Telephone bell ringing": "phone ringing", "Ringtone": "phone ringing", "Doorbell": "doorbell rings",
    "Knock": "knocking", "Door": "door closes", "Slam": "door slams", "Glass": "glass shatters",
    "Shatter": "glass shatters", "Dog": "dog barking", "Bark": "dog barking", "Laughter": "laughter",
    "Crying, sobbing": "sobbing", "Screaming": "screaming", "Applause": "applause", "Cheering": "cheering",
    "Thunder": "thunder rumbling", "Helicopter": "helicopter whirring", "Car alarm": "car alarm blaring",
    "Vehicle horn, car horn, honking": "horn honks", "Footsteps": "footsteps", "Whispering": "whispering",
    "Gasp": "gasps", "Sigh": "sighs", "Cough": "coughs", "Alarm": "alarm blaring", "Beep, bleep": "beeping",
    "Engine starting": "engine starts", "Tire squeal": "tires screech", "Crowd": "crowd chattering",
}


def sdh_cues(sounds: list[SoundEvent], subs: pysubs2.SSAFile, fps: float, min_prob: float = 0.35) -> list[dict]:
    """Suggested SDH sound cues in the free time between subtitles.

    Each suggestion has its time, wording and confidence; nothing is inserted into
    dialogue. A person (or Claude in the session) keeps, rewords or drops each one:
    the model hears "music" but cannot say "tense music" or who is laughing.
    """
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    busy = [(e.start / 1000, e.end / 1000) for e in events]
    pad = 2 / fps

    # 1. join overlapping detection windows of the same sound into one stretch
    stretches: list[dict] = []
    for snd in sorted(sounds, key=lambda x: (x.label, x.start)):
        cue = SDH_CUES.get(snd.label)
        if not cue or snd.prob < (0.5 if cue == "music playing" else min_prob):
            continue
        last = stretches[-1] if stretches else None
        if last and last["label"] == snd.label and snd.start <= last["end"] + 0.5:
            last["end"] = max(last["end"], snd.end)
            last["confidence"] = max(last["confidence"], snd.prob)
        else:
            stretches.append({"label": snd.label, "cue": cue, "start": snd.start, "end": snd.end,
                              "confidence": snd.prob})

    # 2. one cue per stretch, in the first free second inside it
    def free_slot(t0: float, t1: float) -> tuple[float, float] | None:
        t = t0
        for a, b in busy:
            if b + pad <= t:
                continue
            if a - pad >= t + 1.0:
                break
            t = b + pad
        if t + 1.0 > t1:
            return None
        nxt = min([a for a, _ in busy if a >= t] + [t1 + 2.0])
        return t, min(nxt - pad, t + 2.0)

    out: list[dict] = []
    for st_ in sorted(stretches, key=lambda x: (x["start"], -x["confidence"])):
        slot = free_slot(st_["start"], st_["end"])
        if not slot:
            continue
        if any(c["cue"] == st_["cue"] and slot[0] - c["end"] < 20 for c in out):
            continue  # the same sound was just described
        if any(slot[0] < c["end"] + pad and c["start"] < slot[1] + pad for c in out):
            continue  # another cue already uses this space
        out.append({"start": round(slot[0], 3), "end": round(slot[1], 3), "cue": st_["cue"],
                    "label": st_["label"], "confidence": st_["confidence"]})
    return sorted(out, key=lambda c: c["start"])


def add_cues(subs: pysubs2.SSAFile, cues: list[dict], fps: float) -> None:
    for c in cues:
        subs.append(pysubs2.SSAEvent(start=_ms(_frame(c["start"], fps), fps), end=_ms(_frame(c["end"], fps), fps),
                                     text=f"[{c['cue']}]"))
    subs.sort()


# ------------------------------------------------------------------ delivery files
def write_imsc(subs: pysubs2.SSAFile, path: Path, lang: str, fps: float) -> Path:
    """TTML in the IMSC 1.1 Text profile (what Netflix and most streamers ingest).
    Italics are kept; each subtitle sits bottom-centre."""
    from xml.sax.saxutils import escape

    def tc(ms: int) -> str:
        h, ms = divmod(ms, 3_600_000)
        m, ms = divmod(ms, 60_000)
        s, ms = divmod(ms, 1000)
        return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"

    def body(ev: pysubs2.SSAEvent) -> str:
        parts = []
        for line in ev.text.replace("\\n", "\\N").split("\\N"):
            chunks = re.split(r"(\{\\i[01]\}|</?i>)", line)
            italic, buf = False, ""
            for ch in chunks:
                if ch in ("{\\i1}", "<i>"):
                    italic = True
                elif ch in ("{\\i0}", "</i>"):
                    italic = False
                elif ch:
                    t = escape(st.TAG_RE.sub("", ch))
                    buf += f'<span tts:fontStyle="italic">{t}</span>' if italic else t
            parts.append(buf.strip())
        return "<br/>".join(parts)

    rate, mult = (round(fps), "1000 1001") if abs(fps - round(fps)) > 0.01 else (round(fps), "1 1")
    ps = "\n".join(f'      <p begin="{tc(e.start)}" end="{tc(e.end)}">{body(e)}</p>'
                   for e in sorted(subs, key=lambda e: e.start) if not e.is_comment)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttp="http://www.w3.org/ns/ttml#parameter"
    xmlns:tts="http://www.w3.org/ns/ttml#styling" xmlns:ttm="http://www.w3.org/ns/ttml#metadata"
    ttp:profile="http://www.w3.org/ns/ttml/profile/imsc1.1/text" ttp:timeBase="media"
    ttp:frameRate="{rate}" ttp:frameRateMultiplier="{mult}" xml:lang="{escape(lang)}">
  <head>
    <styling>
      <style xml:id="s1" tts:fontFamily="proportionalSansSerif" tts:fontSize="100%" tts:textAlign="center"
             tts:color="white" tts:backgroundColor="transparent" tts:textOutline="black 5%"/>
    </styling>
    <layout>
      <region xml:id="bottom" tts:origin="10% 10%" tts:extent="80% 80%" tts:displayAlign="after"/>
    </layout>
  </head>
  <body style="s1" region="bottom">
    <div>
{ps}
    </div>
  </body>
</tt>
"""
    path.write_text(xml, encoding="utf-8")
    return path


def export_all(subs: pysubs2.SSAFile, base: Path, lang: str, fps: float) -> dict[str, Path]:
    """SRT, WebVTT, TTML/IMSC 1.1, iTT (Apple) and SCC (US broadcast) versions of the same subtitles.
    There is no SCC file for a language whose letters that format cannot hold (it is Western
    European only), and none is left behind from an earlier run."""
    from . import delivery

    base.parent.mkdir(parents=True, exist_ok=True)
    out = {}
    for ext in ("srt", "vtt"):
        p = base.parent / f"{base.name}.{ext}"
        subs.save(str(p), encoding="utf-8")
        out[ext] = p
    out["ttml"] = write_imsc(subs, base.parent / f"{base.name}.ttml", lang, fps)
    out["itt"] = delivery.write_itt(subs, base.parent / f"{base.name}.itt", lang, fps)
    scc = base.parent / f"{base.name}.scc"
    try:
        out["scc"] = delivery.write_scc(subs, scc)
    except ValueError:
        scc.unlink(missing_ok=True)
    return out


# ------------------------------------------------------------------ the whole job
def review_list(words: list[Word], subs: pysubs2.SSAFile) -> list[dict]:
    """Words Whisper was unsure of, with the subtitle they ended up in."""
    events = sorted([e for e in subs if not e.is_comment], key=lambda e: e.start)
    out = []
    for w in words:
        if w.prob >= LOW_CONFIDENCE:
            continue
        n = next((k for k, e in enumerate(events, 1) if e.start - 50 <= w.start * 1000 <= e.end + 50), None)
        out.append({"subtitle": n, "time": st.ms_to_tc(int(w.start * 1000)), "word": w.text.strip(),
                    "confidence": w.prob})
    return out


def make_subtitles(video: str, lang: str | None = None, out_dir: str = "output/subs", fps: float | None = None,
                   sdh: bool = False, kids: bool = False, model: str | None = None,
                   words_json: str | None = None) -> dict:
    """The full job for one video. Returns paths and counts for the report."""
    from . import media

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    name = Path(video).stem
    clock = media.picture_clock(video)
    fps = fps or clock["fps"] or media.video_fps(video)
    audio = media.load_audio(video)
    if words_json:  # reuse an earlier (possibly corrected) transcript
        data = json.loads(Path(words_json).read_text(encoding="utf-8"))
        words, heard = [Word(**w) for w in data["words"]], data["language"]
    else:
        words, heard, dropped = media.transcribe(audio, lang, model)
        (out / "transcript.json").write_text(json.dumps(
            {"language": heard, "words": [w.__dict__ for w in words], "removed_as_invented": dropped},
            ensure_ascii=False, indent=1), encoding="utf-8")
    lang = lang or heard
    rules = st.rules_for(lang, kids, sdh)
    shots = media.detect_shots(video, clock)
    media.save_json(shots, out / "shots.json")

    moved = repair_word_times(words)
    subs = build_events(segment(words, rules), rules, fps)
    log = [f"moved {moved} word(s) that Whisper timed far from their sentence"] if moved else []
    if clock["variable"]:
        log.append(f"this video's frame rate varies; shot changes use each frame's real time and "
                   f"subtitles are timed on a {fps:g} frames-a-second grid")
    if clock["start"] > 0.02:
        log.append(f"the picture starts {clock['start']:.2f} s into the file; times follow the file's own clock")
    log += st.autofix(subs, lang, fps, kids, sdh)
    log += settle(subs, shots, fps, rules)
    cues: list[dict] = []
    if sdh:
        sounds = media.detect_sounds(audio)
        media.save_json(sounds, out / "sound_events.json")
        cues = sdh_cues(sounds, subs, fps)
        add_cues(subs, cues, fps)
        log += settle(subs, shots, fps, rules)
        log.append(f"added {len(cues)} suggested sound cue(s) for review")
    issues = st.qc(subs, lang, fps, kids, sdh) + shot_issues(subs, shots, fps)
    kind = ".sdh" if sdh else ""
    files = export_all(subs, out / f"{name}.{lang}{kind}", lang, fps)
    review = review_list(words, subs)
    (out / "review.json").write_text(json.dumps({"unsure_words": review, "sound_cues": cues}, ensure_ascii=False,
                                                indent=1), encoding="utf-8")
    reports = st.write_report(issues, str(files["srt"]), rules, out, log, issues, fps)
    return {"files": files, "reports": reports, "issues": issues, "events": len(subs), "words": len(words),
            "unsure": len(review), "cues": len(cues), "shots": len(shots), "language": lang, "fps": fps,
            "variable_rate": clock["variable"], "picture_start": clock["start"]}


def requalify(path: str, lang: str, video_shots: str | None, fps: float = 24.0, kids: bool = False,
              sdh: bool = False) -> list[st.Issue]:
    """QC an existing file, including shot changes when a shots.json is given."""
    subs = st.load_subs(path)
    issues = st.qc(subs, lang, fps, kids, sdh)
    if video_shots:
        issues += shot_issues(subs, json.loads(Path(video_shots).read_text()), fps)
    return issues
