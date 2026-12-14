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
# AudioSet label -> (SDH wording, how sure the model must be). Only distinct, story-relevant sounds:
# generic labels ("Sound effect", "Inside, small room") and ones the model gets wrong on film
# soundtracks ("Whale vocalization", "Printer") are left out. Vague labels need more certainty.
SDH_CUES = {
    "Gunshot, gunfire": ("gunshot", .25), "Machine gun": ("gunfire", .25), "Fusillade": ("gunfire", .25),
    "Artillery fire": ("explosions", .3), "Explosion": ("explosion", .25), "Eruption": ("loud rumbling", .3),
    "Boom": ("loud boom", .25), "Rumble": ("rumbling", .3), "Smash, crash": ("crash", .25),
    "Thump, thud": ("thud", .3), "Whoosh, swoosh, swish": ("whoosh", .3), "Bang": ("bang", .3),
    "Siren": ("siren wailing", .25), "Police car (siren)": ("siren wailing", .25),
    "Ambulance (siren)": ("siren wailing", .25), "Fire engine, fire truck (siren)": ("siren wailing", .25),
    "Alarm": ("alarm blaring", .3), "Car alarm": ("car alarm blaring", .25), "Smoke detector, smoke alarm": ("alarm beeping", .3),
    "Beep, bleep": ("beeping", .3), "Telephone bell ringing": ("phone ringing", .25), "Ringtone": ("phone ringing", .25),
    "Doorbell": ("doorbell rings", .25), "Knock": ("knocking", .25), "Door": ("door closes", .35),
    "Slam": ("door slams", .3), "Glass": ("glass shatters", .35), "Shatter": ("glass shatters", .25),
    "Dog": ("dog barking", .3), "Bark": ("dog barking", .25), "Howl": ("howling", .3), "Growling": ("growling", .3),
    "Roar": ("roaring", .3), "Cat": ("cat meows", .35), "Meow": ("cat meows", .25), "Horse": ("horse neighs", .35),
    "Clip-clop": ("hooves clopping", .25), "Neigh, whinny": ("horse neighs", .25), "Bird": ("birds chirping", .3),
    "Bird vocalization, bird call, bird song": ("birds chirping", .25), "Chirp, tweet": ("birds chirping", .25),
    "Pigeon, dove": ("pigeons cooing", .3), "Crow": ("crows cawing", .3), "Owl": ("owl hooting", .3),
    "Insect": ("insects buzzing", .35), "Cricket": ("crickets chirping", .3),
    "Laughter": ("laughter", .3), "Giggle": ("giggling", .3), "Chuckle, chortle": ("chuckling", .3),
    "Crying, sobbing": ("sobbing", .3), "Baby cry, infant cry": ("baby crying", .25), "Screaming": ("screaming", .3),
    "Shout": ("shouting", .35), "Yell": ("shouting", .35), "Groan": ("groaning", .3), "Grunt": ("grunting", .3),
    "Gasp": ("gasps", .3), "Sigh": ("sighs", .3), "Cough": ("coughing", .3), "Sneeze": ("sneezes", .3),
    "Breathing": ("heavy breathing", .35), "Snoring": ("snoring", .3), "Whispering": ("whispering", .35),
    "Applause": ("applause", .3), "Clapping": ("clapping", .3), "Cheering": ("cheering", .3),
    "Crowd": ("crowd murmuring", .35), "Chatter": ("indistinct chatter", .3),
    "Hubbub, speech noise, speech babble": ("indistinct chatter", .3), "Children shouting": ("children shouting", .3),
    "Thunder": ("thunder rumbling", .25), "Thunderstorm": ("thunder rumbling", .3), "Rain": ("rain falling", .3),
    "Rain on surface": ("rain falling", .3), "Wind": ("wind blowing", .35), "Fire": ("fire crackling", .3),
    "Crackle": ("crackling", .35), "Stream": ("water running", .3), "Waves, surf": ("waves crashing", .3),
    "Ocean": ("waves crashing", .3), "Splash, splatter": ("splash", .3), "Water": ("water running", .4),
    "Helicopter": ("helicopter whirring", .25), "Aircraft": ("aircraft overhead", .3),
    "Fixed-wing aircraft, airplane": ("aircraft overhead", .3), "Jet engine": ("jet engine roaring", .3),
    "Train": ("train passing", .3), "Train horn": ("train horn blares", .25), "Vehicle": ("vehicle rumbling", .35),
    "Car": ("car passing", .35), "Car passing by": ("car passing", .3), "Motorcycle": ("motorcycle revving", .3),
    "Engine": ("engine running", .35), "Engine starting": ("engine starts", .25), "Tire squeal": ("tires screech", .25),
    "Skidding": ("tires screech", .3), "Vehicle horn, car horn, honking": ("horn honks", .25),
    "Footsteps": ("footsteps", .3), "Walk, footsteps": ("footsteps", .3), "Run": ("running footsteps", .3),
    "Bell": ("bell rings", .3), "Church bell": ("church bell tolling", .25), "Tick-tock": ("clock ticking", .25),
    "Clock": ("clock ticking", .35), "Typing": ("typing", .3), "Computer keyboard": ("typing", .3),
    "Heart sounds, heartbeat": ("heartbeat", .3), "Static": ("static", .35), "Radio": ("radio playing", .35),
    "Television": ("TV playing", .35), "Singing": ("singing", .35), "Choir": ("choir singing", .3),
    "Whistling": ("whistling", .3), "Humming": ("humming", .3), "Fireworks": ("fireworks", .25),
}
MUSIC_MIN = 0.5            # "Music" at or above this in a pause counts as music playing
MUSIC_MOOD = {"Scary music": "tense", "Sad music": "sad", "Happy music": "upbeat", "Tender music": "gentle",
              "Exciting music": "rousing", "Angry music": "intense", "Funny music": "playful"}
MUSIC_KIND = {"Piano": "piano", "Orchestra": "orchestral", "Classical music": "classical", "Jazz": "jazz",
              "Rock music": "rock", "Electronic music": "electronic", "Choir": "choral", "Opera": "opera",
              "Violin, fiddle": "violin", "Acoustic guitar": "guitar", "Hip hop music": "hip-hop",
              "Organ": "organ", "Lullaby": "lullaby"}
SAME_CUE_GAP = 30.0        # seconds before the same sound is described again
# Sounds a viewer takes as one thing going on: "explosion" then "loud boom" 7 seconds later is noise.
ALIKE = [{"gunshot", "gunfire"}, {"explosion", "explosions", "loud boom", "loud rumbling", "rumbling", "bang",
                                   "fireworks", "crash", "thud"},
         {"laughter", "giggling", "chuckling"}, {"shouting", "screaming", "children shouting", "cheering"},
         {"thunder rumbling", "rain falling"}, {"vehicle rumbling", "car passing", "engine running"},
         {"indistinct chatter", "crowd murmuring"}, {"applause", "clapping"}]


def _alike(a: str, b: str) -> bool:
    return a == b or any(a in group and b in group for group in ALIKE)

MUSIC_AGAIN = 60.0         # seconds before music that changes mood is described again


def free_spans(subs: pysubs2.SSAFile, total: float, fps: float, shortest: float = 1.0,
               longest: float = 10.0) -> list[tuple[float, float]]:
    """Stretches with no subtitle on screen, where a sound cue can go: at least `shortest` seconds,
    cut into pieces of at most `longest`."""
    pad = st.MIN_GAP_FRAMES / fps
    events = sorted((e for e in subs if not e.is_comment), key=lambda e: e.start)
    edges = [0.0] + [t for e in events for t in (e.start / 1000 - pad, e.end / 1000 + pad)] + [total]
    spans = []
    for a, b in zip(edges[::2], edges[1::2]):
        a = max(a, 0.0)
        while b - a >= shortest:
            # never leave a last piece too short to hold a cue
            cut = b if b - a <= longest else a + longest if b - a - longest >= shortest else a + (b - a) / 2
            spans.append((round(a, 3), round(cut, 3)))
            a = cut
    return spans


def music_wording(heard: dict[str, float]) -> str:
    """'tense music playing' when a mood stands out, 'piano music playing' when an instrument or
    style does, else 'music playing'."""
    mood = max(MUSIC_MOOD, key=lambda k: heard.get(k, 0))
    if heard.get(mood, 0) >= 0.25:
        return f"{MUSIC_MOOD[mood]} music playing"
    kind = max(MUSIC_KIND, key=lambda k: heard.get(k, 0))
    if heard.get(kind, 0) >= 0.3:
        return "lullaby playing" if kind == "Lullaby" else f"{MUSIC_KIND[kind]} music playing"
    return "music playing"


def sdh_cues(sounds: list[SoundEvent], subs: pysubs2.SSAFile | None = None, fps: float = 24.0) -> list[dict]:
    """Suggested SDH sound cues from what was heard in the pauses between subtitles.

    A pause gets at most one cue: a distinct sound if the model is sure enough of one (timed to
    the loudest moment of the pause), otherwise music, described by its mood when one stands out.
    Music is described when it starts, and again only after it stopped or its mood changed. The
    same sound is not described twice within half a minute. Nothing is ever put over dialogue.
    Each suggestion carries its confidence: a person (or Claude in the session) keeps, rewords or
    drops it, because the model can say "gunfire" but not who is shooting."""
    pad = st.MIN_GAP_FRAMES / fps
    spans: dict[tuple[float, float], dict] = {}
    for snd in sounds:
        span = spans.setdefault((snd.start, snd.end), {"heard": {}, "peak": snd.peak})
        span["heard"][snd.label] = max(snd.prob, span["heard"].get(snd.label, 0))
        span["peak"] = snd.peak if span["peak"] is None else span["peak"]
    out: list[dict] = []
    music_on, music_words, music_at, last_end = False, "", -1e9, -1e9
    for (t0, t1), span in sorted(spans.items()):
        heard = span["heard"]
        if t0 - last_end > 20:                   # a long stretch of dialogue or silence: music may have stopped
            music_on = False
        last_end = t1
        effect = max(((p - SDH_CUES[k][1], k) for k, p in heard.items() if k in SDH_CUES and p >= SDH_CUES[k][1]),
                     default=None)
        has_music = heard.get("Music", 0) >= MUSIC_MIN
        cue = None
        if effect:
            label = effect[1]
            words = SDH_CUES[label][0]
            if not any(_alike(c["cue"], words) and t0 - c["end"] < SAME_CUE_GAP for c in out):
                start = min(max(t0, (span["peak"] or t0) - 0.25), t1 - 1.0)
                cue = {"start": start, "end": min(t1, start + 1.5), "cue": words, "label": label,
                       "confidence": heard[label]}
        if cue is None and has_music:
            words = music_wording(heard)
            changed = words != music_words and words != "music playing" and t0 - music_at >= MUSIC_AGAIN
            if not music_on or changed:
                cue = {"start": t0, "end": min(t1, t0 + 2.0), "cue": words, "label": "Music",
                       "confidence": heard["Music"]}
                music_words, music_at = words, t0
        if has_music:
            music_on = True
        elif heard.get("Music", 0) < 0.2 and t1 - t0 >= 3:
            music_on = False                     # a real pause with no music in it
        if cue:
            cue["start"], cue["end"] = round(cue["start"] + (pad if cue["start"] == t0 else 0), 3), round(cue["end"], 3)
            out.append(cue)
    return out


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
                   words_json: str | None = None, progress=None) -> dict:
    """The full job for one video. Returns paths and counts for the report.
    `progress("speech" or "sounds", done, total)` is called through the two slow steps: hearing the
    words (seconds of film) and listening to the pauses for sounds (pauses, SDH only)."""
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
        words, heard, dropped = media.transcribe(audio, lang, model,
                                                 heard=(lambda d, t: progress("speech", d, t)) if progress else None)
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
        spans = free_spans(subs, len(audio) / media.SAMPLE_RATE, fps)
        sounds = media.detect_sounds(audio, spans, heard=(lambda d, t: progress("sounds", d, t)) if progress else None)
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
    reports = st.write_report(issues, str(files["srt"]), rules, out, log, issues, fps, len(subs), bool(shots))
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
