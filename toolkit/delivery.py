"""Caption files the way platforms ask for them.

  * SCC (Scenarist, CEA-608 pop-on captions): what US broadcasters and many platforms take.
    Written and read here, so a client's SCC file can be checked like any other.
  * iTT (iTunes Timed Text): Apple's format, also accepted by Filmhub.
  * A Filmhub-ready English SDH pack: Filmhub's own caption rules, read on 2026-12-14 from
    help.filmhub.com/en/articles/2663817-captions-requirements and
    help.filmhub.com/captions-not-sdh-requirements-and-fixes. Re-read them before a big delivery.
"""
from __future__ import annotations

import re
import textwrap
import unicodedata
from pathlib import Path

import pysubs2

from . import subtitles as st

# ------------------------------------------------------------------ SCC (CEA-608)
SCC_COLS, SCC_ROWS = 32, 4            # a caption line holds 32 characters; up to 4 lines at the bottom
SCC_FPS = 30000 / 1001                # SCC timecode counts 29.97 frames a second (drop-frame)

# The 608 character set is ASCII with a few accented letters in odd places.
_BASIC = {chr(c): c for c in range(0x20, 0x7b) if c not in (0x2a, 0x5c, 0x5e, 0x5f, 0x60)}
_BASIC.update({"á": 0x2a, "é": 0x5c, "í": 0x5e, "ó": 0x5f, "ú": 0x60, "ç": 0x7b, "÷": 0x7c, "Ñ": 0x7d, "ñ": 0x7e})
_SPECIAL = dict(zip("®°½¿™¢£♪à\x00èâêîôû", range(0x30, 0x40)))   # sent as 0x11 + code; \x00 = unused slot
_SPECIAL.pop("\x00")
_EXT1 = dict(zip("ÁÉÓÚÜü‘¡*'—©℠•“”ÀÂÇÈÊËëÎÏïÔÙùÛ«»", range(0x20, 0x40)))    # 0x12 + code
_EXT2 = dict(zip("ÃãÍÌìÒòÕõ{}\\^_¦~ÄäÖöß¥¤│ÅåØø┌┐└┘", range(0x20, 0x40)))    # 0x13 + code
_BASIC_BACK = {v: k for k, v in _BASIC.items()}
_SPECIAL_BACK = {v: k for k, v in _SPECIAL.items()}
_EXT1_BACK = {v: k for k, v in _EXT1.items()}
_EXT2_BACK = {v: k for k, v in _EXT2.items()}
# An extended character replaces the plain one sent just before it (old decoders show the plain one).
_FALLBACK = {"‘": "'", "¡": "!", "*": "#", "—": "-", "©": "c", "℠": "s", "•": ".", "“": '"', "”": '"', "«": '"',
             "»": '"', "{": "(", "}": ")", "\\": "/", "^": "'", "_": "-", "¦": "/", "~": "-", "ß": "s", "¥": "Y",
             "¤": "o", "│": "/", "Ø": "O", "ø": "o", "┌": "+", "┐": "+", "└": "+", "┘": "+"}
_TIDY = {"…": "...", "’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "\u00a0": " ", "\t": " ", "`": "'",
         "|": "¦", "″": '"', "′": "'", "‐": "-", "‑": "-"}
# first byte and base of the second byte of the code that starts a row (rows 12-15 are used here)
_ROW = {1: (0x11, 0x40), 2: (0x11, 0x60), 3: (0x12, 0x40), 4: (0x12, 0x60), 5: (0x15, 0x40), 6: (0x15, 0x60),
        7: (0x16, 0x40), 8: (0x16, 0x60), 9: (0x17, 0x40), 10: (0x17, 0x60), 11: (0x10, 0x40), 12: (0x13, 0x40),
        13: (0x13, 0x60), 14: (0x14, 0x40), 15: (0x14, 0x60)}
_ROW_BACK = {(a, b): r for r, (a, b) in _ROW.items()}
ENM, RCL, EDM, EOC, ITALIC, PLAIN = "94ae", "9420", "942c", "942f", "91ae", "9120"


def _parity(b: int) -> int:
    return b | 0x80 if bin(b & 0x7f).count("1") % 2 == 0 else b & 0x7f


def _word(a: int, b: int) -> str:
    return f"{_parity(a):02x}{_parity(b):02x}"


def scc_text(text: str) -> str:
    """The text as an SCC file can hold it. Raises ValueError naming any letters it cannot hold."""
    for a, b in _TIDY.items():
        text = text.replace(a, b)
    bad = sorted({c for c in text if c not in _BASIC and c not in _SPECIAL and c not in _EXT1 and c not in _EXT2})
    if bad:
        raise ValueError("SCC captions cannot hold these characters: " + " ".join(bad))
    return text


def _text_words(text: str) -> list[str]:
    out: list[str] = []
    pend: list[int] = []

    def flush() -> None:
        if pend:
            out.append(_word(pend.pop(), 0))

    def basic(ch: str) -> None:
        if pend:
            out.append(_word(pend.pop(), _BASIC[ch]))
        else:
            pend.append(_BASIC[ch])

    for ch in text:
        if ch in _BASIC:
            basic(ch)
        elif ch in _SPECIAL:
            flush()
            out.append(_word(0x11, _SPECIAL[ch]))
        else:
            plain = _FALLBACK.get(ch) or unicodedata.normalize("NFD", ch)[0]
            basic(plain if plain in _BASIC else " ")
            flush()
            out.append(_word(0x12, _EXT1[ch]) if ch in _EXT1 else _word(0x13, _EXT2[ch]))
    flush()
    return out


def scc_lines(lines: list[str]) -> list[str]:
    """Re-break a subtitle (lines of up to 42 characters) into caption lines of up to 32."""
    lines = [" ".join(x.split()) for x in lines if x.strip()]
    if all(len(x) <= SCC_COLS for x in lines):
        return lines
    if st._is_dual_speaker(lines):       # each speaker keeps their own lines
        return [y for x in lines for y in textwrap.wrap(x, SCC_COLS, subsequent_indent=" ")]
    text = " ".join(lines)
    two = st._rewrap(text, SCC_COLS).split("\\N")
    if len(two) <= 2 and all(len(x) <= SCC_COLS for x in two):
        return two
    best = textwrap.wrap(text, SCC_COLS)
    for width in range(SCC_COLS - 1, 15, -1):     # same number of lines, but evenly filled
        trial = textwrap.wrap(text, width)
        if len(trial) != len(best):
            break
        best = trial
    return best


def _caption_words(lines: list[str], italic: list[bool]) -> list[str]:
    words = [ENM, ENM, RCL, RCL]
    first_row = 16 - len(lines)
    for k, text in enumerate(lines):
        a, b = _ROW[first_row + k]
        col = (SCC_COLS - len(text)) // 2
        if italic[k] and col == 0:
            pac = _word(a, b + 0x0e)                      # the row starts in italics at the left edge
            words += [pac, pac]
        else:
            start = col - 1 if italic[k] else col         # the italics code takes one column itself
            pac = _word(a, b + 0x10 + (start // 4) * 2)
            words += [pac, pac]
            if start % 4:
                tab = _word(0x17, 0x20 + start % 4)
                words += [tab, tab]
            if italic[k]:
                words += [ITALIC, ITALIC]
        words += _text_words(text)
    return words


def _df_timecode(n: int) -> str:
    """Frame number at 29.97 -> drop-frame timecode HH:MM:SS;FF."""
    d, m = divmod(n, 17982)
    n += 18 * d + (2 * ((m - 2) // 1798) if m > 2 else 0)
    return f"{n // 108000:02d}:{n // 1800 % 60:02d}:{n // 30 % 60:02d};{n % 30:02d}"


def _timecode_frames(tc: str) -> int:
    h, m, s, f = (int(x) for x in re.split(r"[:;]", tc))
    n = 108000 * h + 1800 * m + 30 * s + f
    if ";" in tc:
        minutes = 60 * h + m
        n -= 2 * (minutes - minutes // 10)
    return n


def _is_control(word: str) -> bool:
    return 0x10 <= (int(word[:2], 16) & 0x7f) <= 0x1f


def write_scc(subs: pysubs2.SSAFile, path: Path) -> Path:
    """Pop-on SCC captions at 29.97 drop-frame, bottom centre, re-broken to 32 characters a line.

    Each caption is sent ahead of time (two bytes a frame) so that it appears on its in-time. A
    caption that follows another too closely to be sent in time appears a few frames late: that is
    how the format works, not a fault. Raises ValueError for text SCC cannot hold (it only has
    Western European letters)."""
    caps = []
    for ev in sorted((e for e in subs if not e.is_comment), key=lambda e: e.start):
        raw = ev.text.replace("\\n", "\\N").split("\\N")
        italic_all = bool(st.WHOLE_ITALIC_RE.fullmatch(ev.text))
        plain = [scc_text(st.TAG_RE.sub("", x)).strip() for x in raw]
        lines = scc_lines(plain)
        if not lines:
            continue
        if len(lines) == len([x for x in plain if x]):       # line breaks kept: italics line by line
            kept = [x for x in raw if st.TAG_RE.sub("", x).strip()]
            italic = [italic_all or bool(re.fullmatch(r"(\{\\i1\}|<i>).*(\{\\i0\}|</i>)", x.strip())) for x in kept]
        else:
            italic = [italic_all] * len(lines)
        lines, italic = lines[-SCC_ROWS:], italic[-SCC_ROWS:]
        caps.append((round(ev.start / 1000 * SCC_FPS), round(ev.end / 1000 * SCC_FPS), _caption_words(lines, italic)))

    stream: list[tuple[int, str]] = []
    free, erase_at, shown_last = 0, None, -100
    for show, hide, load in caps:
        seq = list(load)
        start = show - len(seq)
        if erase_at is not None and erase_at < show - 1:     # the screen is empty before this one shows
            if free <= erase_at and erase_at + 2 <= start:
                stream += [(erase_at, EDM), (erase_at + 1, EDM)]
                free = erase_at + 2
            else:                                             # the erase falls while this one is being sent
                start -= 2
                k = min(max(erase_at - max(start, free), 0), len(seq))
                while 0 < k < len(seq) and seq[k] == seq[k - 1] and _is_control(seq[k]):
                    k += 1                                    # never between the two copies of a code
                seq[k:k] = [EDM, EDM]
        start = max(start, free, shown_last + 20 - len(seq))   # the one before stays up 20 frames at least
        show = shown_last = start + len(seq)
        stream += [(start + i, w) for i, w in enumerate(seq)] + [(show, EOC), (show + 1, EOC)]
        free = show + 2
        erase_at = max(hide, show + 20)      # one that showed late still stays up long enough to read
    if erase_at is not None:
        erase_at = max(erase_at, free)
        stream += [(erase_at, EDM), (erase_at + 1, EDM)]

    out, run, run_start, last = ["Scenarist_SCC V1.0", ""], [], None, None
    for frame, word in sorted(stream):
        if last is not None and frame != last + 1:
            out += [f"{_df_timecode(run_start)}\t{' '.join(run)}", ""]
            run = []
        if not run:
            run_start = frame
        run.append(word)
        last = frame
    if run:
        out += [f"{_df_timecode(run_start)}\t{' '.join(run)}", ""]
    Path(path).write_text("\n".join(out), encoding="ascii", newline="\n")
    return Path(path)


def read_scc(path: str | Path) -> pysubs2.SSAFile:
    """Read pop-on SCC captions (the kind films use) into timed subtitles."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if not text.lstrip("\ufeff").startswith("Scenarist_SCC"):
        raise ValueError(f"{path} is not an SCC file")
    subs = pysubs2.SSAFile()
    memory: dict[int, list[tuple[str, bool]]] = {}     # the caption being sent: row -> [(character, italic)]
    row, italic, shown, shown_at, prev, rollup = 15, False, None, 0.0, None, False

    def render(mem: dict) -> str:
        lines = []
        for r in sorted(mem):
            chars = mem[r]
            s = "".join(c for c, _ in chars).strip()
            if s:
                lines.append("{\\i1}" + s + "{\\i0}" if all(i for c, i in chars if c.strip()) else s)
        return "\\N".join(lines)

    def close(t: float) -> None:
        nonlocal shown
        if shown:
            subs.append(pysubs2.SSAEvent(start=round(shown_at * 1000), end=round(t * 1000), text=shown))
        shown = None

    for line in text.splitlines():
        m = re.match(r"\s*(\d\d:\d\d:\d\d[:;]\d\d)\s+(.*)", line)
        if not m:
            continue
        frame = _timecode_frames(m.group(1))
        for i, word in enumerate(re.findall(r"[0-9a-fA-F]{4}", m.group(2))):
            t = (frame + i) / SCC_FPS
            a, b = int(word[:2], 16) & 0x7f, int(word[2:], 16) & 0x7f
            if 0x10 <= a <= 0x1f:
                again, prev = (prev == (a, b)), (a, b)
                if again:                      # every code is sent twice; the copy does nothing
                    prev = None
                    continue
                if a in (0x14, 0x1c) and b in (0x25, 0x26, 0x27, 0x29, 0x2d):
                    rollup = True              # roll-up and paint-on: live TV styles
                elif a in (0x14, 0x1c) and b == 0x20:
                    rollup = False
                elif a in (0x14, 0x1c) and b == 0x2e:
                    memory = {}
                elif a in (0x14, 0x1c) and b == 0x2c:
                    close(t)
                elif a in (0x14, 0x1c) and b == 0x2f:
                    close(t)
                    shown, shown_at, memory = render(memory) or None, t, {}
                elif a in (0x17, 0x1f) and 0x21 <= b <= 0x23:
                    memory.setdefault(row, []).extend([(" ", italic)] * (b - 0x20))
                elif a in (0x11, 0x19) and 0x20 <= b <= 0x2f:
                    italic = b in (0x2e, 0x2f)
                    memory.setdefault(row, []).append((" ", italic))
                elif a in (0x11, 0x19) and 0x30 <= b <= 0x3f:
                    memory.setdefault(row, []).append((_SPECIAL_BACK.get(b, " "), italic))
                elif a in (0x12, 0x1a, 0x13, 0x1b) and 0x20 <= b <= 0x3f:
                    cell = memory.setdefault(row, [])
                    if cell:
                        cell.pop()
                    cell.append(((_EXT1_BACK if a in (0x12, 0x1a) else _EXT2_BACK).get(b, " "), italic))
                elif b >= 0x40 and (a & 0x17, b & 0x60) in _ROW_BACK:     # start of a row
                    row = _ROW_BACK[(a & 0x17, b & 0x60)]
                    low = b & 0x1f
                    italic = low in (0x0e, 0x0f)
                    memory.setdefault(row, []).extend([(" ", italic)] * (((low - 0x10) // 2) * 4 if low >= 0x10 else 0))
                continue
            prev = None
            for c in (a, b):
                if c >= 0x20 and not rollup:
                    memory.setdefault(row, []).append((_BASIC_BACK.get(c, " "), italic))
    close(shown_at + 3.0)
    if not subs.events:
        raise ValueError(f"{path} has no pop-on captions this tool can read (roll-up captions are not supported)")
    return subs


# ------------------------------------------------------------------ iTT (Apple)
def write_itt(subs: pysubs2.SSAFile, path: Path, lang: str, fps: float) -> Path:
    """iTunes Timed Text: times as frames of the video's own rate (non-drop), bottom centre, italics kept."""
    from xml.sax.saxutils import escape

    base = round(fps)
    mult = "999 1000" if abs(fps - base) > 0.01 else "1 1"     # Apple's way of writing 23.976 and 29.97

    def tc(ms: int) -> str:
        n = round(ms * fps / 1000)
        s, f = divmod(n, base)
        return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"

    def body(ev: pysubs2.SSAEvent) -> str:
        parts = []
        for line in ev.text.replace("\\n", "\\N").split("\\N"):
            italic, buf = False, ""
            for ch in re.split(r"(\{\\i[01]\}|</?i>)", line):
                if ch in ("{\\i1}", "<i>"):
                    italic = True
                elif ch in ("{\\i0}", "</i>"):
                    italic = False
                elif ch:
                    t = escape(st.TAG_RE.sub("", ch))
                    buf += f'<span style="italic">{t}</span>' if italic and t.strip() else t
            if buf.strip():
                parts.append(buf.strip())
        return "<br/>".join(parts)

    ps = "\n".join(f'      <p begin="{tc(e.start)}" end="{tc(e.end)}" region="bottom">{body(e)}</p>'
                   for e in sorted(subs, key=lambda e: e.start) if not e.is_comment and body(e))
    font = 'tts:fontFamily="sansSerif" tts:fontWeight="normal" tts:color="white" tts:fontSize="100%"'
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<tt xmlns="http://www.w3.org/ns/ttml" xmlns:tt="http://www.w3.org/ns/ttml"
    xmlns:ttm="http://www.w3.org/ns/ttml#metadata" xmlns:tts="http://www.w3.org/ns/ttml#styling"
    xmlns:ttp="http://www.w3.org/ns/ttml#parameter" xml:lang="{escape(lang)}" ttp:timeBase="smpte"
    ttp:frameRate="{base}" ttp:frameRateMultiplier="{mult}" ttp:dropMode="nonDrop">
  <head>
    <styling>
      <style xml:id="normal" tts:fontStyle="normal" {font}/>
      <style xml:id="italic" tts:fontStyle="italic" {font}/>
    </styling>
    <layout>
      <region xml:id="top" tts:origin="0% 0%" tts:extent="100% 15%" tts:textAlign="center" tts:displayAlign="before"/>
      <region xml:id="bottom" tts:origin="0% 85%" tts:extent="100% 15%" tts:textAlign="center" tts:displayAlign="after"/>
    </layout>
  </head>
  <body style="normal" region="bottom">
    <div>
{ps}
    </div>
  </body>
</tt>
"""
    Path(path).write_text(xml, encoding="utf-8")
    return Path(path)


# ------------------------------------------------------------------ Filmhub
FILMHUB = dict(chars=43, lines=2, cps=25.0, min_s=0.6, max_s=8.0, gap_ms=42)
_SENTENCE_END = re.compile(r"[.?!…][\"'”’)\]]*$")
_BRACKET = re.compile(r"\[[^\]\[]*\]")
_NAME = re.compile(r"[A-Z][\w'.-]*(?: [A-Z#0-9][\w'.-]*){0,2}$")


def _is_sound(text: str) -> bool:
    """A subtitle that is only a description of sound, such as [music playing]."""
    return bool(re.fullmatch(r"(?:\s*[\[(][^\])]*[\])]\s*)+", text.replace("\\N", " ")))


def filmhub_style(subs: pysubs2.SSAFile, fps: float = 24.0) -> list[str]:
    """Turn a (Netflix-style) English SDH file into the style Filmhub asks for. Returns what changed.

    Sounds and music in capitals in brackets ([MUSIC PLAYING]); a speaker's name in capitals with a
    colon (JOHN:); manner in small letters in round brackets ((whispering)); no italics or other
    formatting (Filmhub deletes anything in {} or <>, which can leave an empty line); a sentence that
    runs on into the next caption ends with an ellipsis; gaps of at least 42 milliseconds."""
    changes: list[str] = []
    events = sorted((e for e in subs if not e.is_comment), key=lambda e: e.start)
    for ev in events:
        ev.text = "\\N".join(x.strip() for x in st.raw_lines(ev) if x.strip()).replace("{", "(").replace("}", ")")
        ev.text = ev.text.replace("<", "").replace(">", "").replace("♪", "").strip()
    subs.events = [e for e in subs.events if e.is_comment or e.text.strip()]
    events = [e for e in events if e.text.strip()]
    for n, ev in enumerate(events, 1):
        lines = ev.text.split("\\N")
        for k, line in enumerate(lines):
            dash = re.match(r"-\s*", line)
            head, rest = (dash.group(0) if dash else ""), line[dash.end() if dash else 0:]
            m = re.match(r"\[([^\]]+)\]\s*(?=\S)", rest)
            if m:                                  # a label in front of spoken words: who, or how
                label = m.group(1).strip()
                if _NAME.match(label):
                    rest = f"{label.upper()}: " + rest[m.end():]
                else:
                    rest = f"({label.lower()}) " + rest[m.end():]
            rest = _BRACKET.sub(lambda b: b.group(0).upper(), rest)
            lines[k] = head + rest
        new = "\\N".join(lines)
        if new != ev.text:
            changes.append(f"#{n}: sounds in capitals / labels in Filmhub's form")
            ev.text = new
    # a sentence that runs on into the next caption is bridged with an ellipsis
    for n, (ev, nxt) in enumerate(zip(events, events[1:]), 1):
        flat = " ".join(ev.text.split("\\N"))
        if (_is_sound(ev.text) or _is_sound(nxt.text) or _SENTENCE_END.search(flat) or flat.endswith(("...", "-", "]", ")"))
                or nxt.start - ev.end > 1000 or st._is_dual_speaker(ev.text.split("\\N"))):
            continue
        joined = flat.rstrip(",;:") + "..."
        fitted = st._rewrap(joined, FILMHUB["chars"])
        if all(len(x) <= FILMHUB["chars"] for x in fitted.split("\\N")) and fitted.count("\\N") < FILMHUB["lines"]:
            keep = ev.text.split("\\N")
            keep[-1] = keep[-1].rstrip(",;:") + "..."
            ev.text = "\\N".join(keep) if all(len(x) <= FILMHUB["chars"] for x in keep) else fitted
            changes.append(f"#{n}: ellipsis, the sentence runs on into the next caption")
    for n, (ev, nxt) in enumerate(zip(events, events[1:]), 1):
        if nxt.start - ev.end < FILMHUB["gap_ms"] and nxt.start - FILMHUB["gap_ms"] > ev.start:
            ev.end = nxt.start - FILMHUB["gap_ms"]
            changes.append(f"#{n}: gap opened to 42 ms")
    return changes


def filmhub_check(subs: pysubs2.SSAFile) -> list[str]:
    """Problems against Filmhub's published caption rules ([] means the file follows them all)."""
    f, out = FILMHUB, []
    events = sorted((e for e in subs if not e.is_comment), key=lambda e: e.start)
    sounds = 0
    for n, ev in enumerate(events, 1):
        lines = ev.text.replace("\\n", "\\N").split("\\N")
        flat = " / ".join(lines)
        sounds += bool(re.search(r"[\[(][^\])]+[\])]", ev.text))
        if re.search(r"[{}<>]", ev.text):
            out.append(f"#{n}: formatting marks ({{ }} or < >) that Filmhub deletes: {flat}")
        if len(lines) > f["lines"]:
            out.append(f"#{n}: {len(lines)} lines (most {f['lines']}): {flat}")
        if any(not x.strip() for x in lines):
            out.append(f"#{n}: an empty line")
        for x in lines:
            if len(x) > f["chars"]:
                out.append(f"#{n}: line of {len(x)} characters (most {f['chars']}): {x}")
        secs = ev.duration / 1000
        if secs < f["min_s"] - 0.001 or secs > f["max_s"] + 0.001:
            out.append(f"#{n}: on screen {secs:.2f} s (Filmhub allows {f['min_s']} to {f['max_s']:g} s): {flat}")
        elif sum(len(x) for x in lines) / max(secs, 0.001) > f["cps"] + 0.05:
            out.append(f"#{n}: reads at {sum(len(x) for x in lines) / secs:.1f} characters a second "
                       f"(most {f['cps']:g}): {flat}")
        if len(lines) == 2 and lines[0].startswith("-") != lines[1].startswith("-"):
            out.append(f"#{n}: two speakers need a hyphen at the start of both lines: {flat}")
        if n < len(events) and events[n].start - ev.end < f["gap_ms"]:
            out.append(f"#{n}: gap of {events[n].start - ev.end} ms to the next caption (least {f['gap_ms']} ms)")
    if events and not sounds:
        out.append("No sound or music descriptions at all: Filmhub marks such a file as 'not SDH'.")
    return out


def filmhub_pack(sdh_srt: str | Path, folder: Path, name: str, fps: float) -> dict:
    """Write the Filmhub-ready English SDH files (SRT, WebVTT, iTT and SCC) and a check sheet."""
    subs = st.load_subs(str(sdh_srt))
    changes = filmhub_style(subs, fps)
    problems = filmhub_check(subs)
    folder.mkdir(parents=True, exist_ok=True)
    base = folder / f"{name}.en.sdh"
    files: dict[str, Path] = {}
    for ext in ("srt", "vtt"):
        files[ext] = Path(f"{base}.{ext}")
        subs.save(str(files[ext]), encoding="utf-8")
    files["itt"] = write_itt(subs, Path(f"{base}.itt"), "en", fps)
    notes: list[str] = []
    try:
        files["scc"] = write_scc(subs, Path(f"{base}.scc"))
    except ValueError as e:
        notes.append(f"No SCC file: {e}")
    sheet = [
        "FILMHUB-READY ENGLISH SDH", "",
        "These files follow Filmhub's caption rules (help.filmhub.com, 'Captions requirements', read",
        "14 December 2026): at most 43 characters a line and 2 lines, at most 25 characters a second,",
        "0.6 to 8 seconds on screen, gaps of at least 42 milliseconds, sounds and music in capitals in",
        "[brackets], no italics or other formatting, a hyphen in front of each of two speakers.", "",
        "Upload the .srt file: it is the simplest. The .vtt, .itt and .scc files say the same thing in the",
        "other formats Filmhub takes. The .scc file is timed at 29.97 drop-frame with lines of up to 32",
        "characters, as that format demands; if Filmhub shows another timecode Format for it, choose",
        "29.97 drop-frame.", "",
        ("CHECK: every caption follows the rules above." if not problems else
         f"CHECK: {len(problems)} thing(s) to fix before upload:"),
    ] + [f"  - {p}" for p in problems] + [
        "", "What a program cannot check: Filmhub also wants every spoken word captioned as spoken, the",
        "whole film covered including song lyrics in the credits, and captions within half a second of",
        "the sound. A person should watch the film once with these captions on before upload.", "",
        f"{len(changes)} caption(s) were put into Filmhub's style from the streaming-style SDH file."]
    sheet += [""] + notes if notes else []
    check = folder / "Filmhub check.txt"
    check.write_text("\n".join(sheet) + "\n", encoding="utf-8")
    return {"files": files, "check": check, "problems": problems, "changes": changes}
