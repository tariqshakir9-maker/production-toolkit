"""Captions burned into a copy of the phone cut, the way trailers are posted to social feeds.

Most phone video is watched with the sound off, so the lines of a phone trailer are put on the picture:
a few words at a time, timed to the words as they are spoken (Whisper's word times), bold white with a
dark edge, low in the frame, and the words that carry the feeling picked out in gold. The clean phone cut
is kept as it is (platforms that add their own captions want it clean); this makes "<title> - Phone
(captions).mp4" beside it.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import brain as _brain
from . import cut as _cut

FONT = Path(__file__).resolve().parent / "fonts" / "Inter-ExtraBold.ttf"
WORDS_PER = 4              # at most this many words on screen at once ...
CHARS_PER = 20             # ... and about this many letters
HEIGHT = 0.70              # where the captions sit, as a share of the frame's height (their middle)
SIZE = 0.074               # letter size, as a share of the frame's width
GOLD = (255, 214, 92)
WHITE = (255, 255, 255)
HOLD = 0.3                 # seconds the last words stay up after they are said
LINE = 42                  # subtitle file: letters per line (the streaming services' limit), two lines at most
MIN_SUB = 0.83             # subtitle file: shortest time a subtitle stays up (20 frames)


def _clean(word: str) -> str:
    return word.strip().strip('"').replace("…", "...")


SUBJECTS = {"i", "you", "we", "they", "he", "she", "it", "i'm", "you're", "we're", "they're"}
LEAN = {"to", "for", "as", "than", "like", "so", "not", "never", "very", "too", "about", "into", "onto", "over",
        "under", "through", "without", "against"}


def _breakable(texts: list[str]) -> bool:
    """These words fit a subtitle: one line of 42 letters, or two of them broken between words."""
    if len(" ".join(texts)) <= LINE:
        return True
    return any(len(" ".join(texts[:k])) <= LINE and len(" ".join(texts[k:])) <= LINE for k in range(1, len(texts)))


def _split(phrase: list[dict], words_per: int = WORDS_PER, chars_per: int = CHARS_PER,
           ideal: int = 14, fits=None) -> list[list[dict]]:
    """... and is set in the fewest, most even captions that break where a reader would pause: never after
    "the", "my" or "I", gladly before "for", "than", "when" (the least costly breaks, worked out exactly).
    `fits`, when given, must also accept every caption of more than one word (the subtitle file's two lines)."""
    texts = [_clean(w["text"]) for w in phrase]
    n = len(texts)
    best, back = [0.0] + [float("inf")] * n, [0] * (n + 1)
    for j in range(1, n + 1):
        for i in range(max(0, j - words_per), j):
            chars = sum(len(t) for t in texts[i:j]) + (j - i - 1)
            if j - i > 1 and (chars > chars_per or (fits is not None and not fits(texts[i:j]))):
                continue
            # each caption costs; very short or very full ones more
            cost = 1.0 + 0.004 * (chars - ideal) ** 2 * (14 / ideal) ** 2
            if j < n:
                last = re.sub(r"[^a-z']", "", texts[j - 1].lower())
                nxt = re.sub(r"[^a-z']", "", texts[j].lower())
                if last in _brain.STIFF_END:
                    cost += 3.0
                elif last in SUBJECTS or last in LEAN:
                    cost += 2.0
                if nxt in _brain.SPLIT_BEFORE or nxt in LEAN:
                    cost -= 0.6
            if j - i == 1 and n > 1:
                cost += 1.2                                   # one word alone reads as a stutter
            if best[i] + cost < best[j]:
                best[j], back[j] = best[i] + cost, i
    out, j = [], n
    while j > 0:
        out.insert(0, phrase[back[j]:j])
        j = back[j]
    return out


def chunks(plan: dict, st: dict, sidecar: bool = False) -> list[dict]:
    """[{"t0", "t1", "words": [...]}] in seconds of the cut: every spoken piece's words, a few at a time (or,
    for a subtitle file beside the cut, a sentence at a time in up to two lines of 42 letters)."""
    fps = float(plan["fps"])
    words = st.get("words") or []
    out: list[dict] = []
    for e in plan["events"]:
        if e.get("type") != "film" or not e.get("sound") or not e.get("line"):
            continue
        a0 = e.get("a0", e["src"] / fps)
        a1 = e.get("a1", (e["src"] + e["frames"]) / fps)
        shift = e["rec"] / fps - e["src"] / fps          # film time -> time in the cut
        end = (e["rec"] + e["frames"]) / fps
        mine = [w for w in words if w["start"] >= a0 - 0.02 and w["end"] <= a1 + 0.05 and _clean(w["text"])]
        groups: list[list[dict]] = []
        phrase: list[dict] = []
        ends = r"[.?!]$" if sidecar else r"[.?!,;:]$"
        cut_up = (lambda ph: _split(ph, 16, 2 * LINE, 60, _breakable)) if sidecar else _split
        for w in mine:                    # a phrase runs to the next comma or full stop ...
            phrase.append(w)
            if re.search(ends, _clean(w["text"])):
                groups += cut_up(phrase)
                phrase = []
        if phrase:
            groups += cut_up(phrase)
        for k, g in enumerate(groups):
            t0 = max(e["rec"] / fps, g[0]["start"] + shift - 0.05)
            t1 = groups[k + 1][0]["start"] + shift - 0.05 if k + 1 < len(groups) else g[-1]["end"] + shift + HOLD
            t1 = min(t1, end)
            if sidecar and k + 1 < len(groups):         # a subtitle stays a little after its words, not to the next
                t1 = min(t1, max(g[-1]["end"] + shift + 0.6, t0 + MIN_SUB))
            if t1 - t0 >= 0.12:
                out.append({"t0": round(t0, 3), "t1": round(t1, 3), "words": [_clean(w["text"]) for w in g]})
    return out


def draw(words: list[str], size: tuple[int, int]) -> Image.Image:
    """One caption: the words in capitals, bold white on a dark edge and a soft shadow; feeling words in gold."""
    W, _ = size
    parts = [re.sub(r"(?<!\.)[.,;:]$", "", w.upper()) or w.upper() for w in words]
    px = max(24, int(round(W * SIZE)))
    for _ in range(2):                    # a long line is set smaller so it keeps a margin either side
        font = ImageFont.truetype(str(FONT), px)
        space = font.getlength(" ")
        widths = [font.getlength(p) for p in parts]
        text_w = int(sum(widths) + space * (len(parts) - 1))
        if text_w <= 0.8 * W:
            break
        px = max(16, int(px * 0.8 * W / text_w))
    edge = max(3, px // 11)
    pad = edge * 4
    img = Image.new("RGBA", (text_w + 2 * pad, int(px * 1.45) + 2 * pad), (0, 0, 0, 0))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d, ds = ImageDraw.Draw(img), ImageDraw.Draw(shadow)
    x = pad
    for p, w in zip(parts, widths):
        bare = re.sub(r"[^a-z']", "", p.lower())
        ds.text((x, pad + px * 0.12), p, font=font, fill=(0, 0, 0, 170), stroke_width=edge, stroke_fill=(0, 0, 0, 170))
        d.text((x, pad), p, font=font, fill=GOLD if bare in _brain.FEEL else WHITE, stroke_width=edge,
               stroke_fill=(10, 10, 14, 255))
        x += w + space
    shadow = shadow.filter(ImageFilter.GaussianBlur(edge * 1.5))
    return Image.alpha_composite(shadow, img)


def burn(video: str | Path, plan: dict, st: dict, out: str | Path, stop=None) -> Path | None:
    """A copy of `video` with its lines captioned; None when nothing is spoken in it."""
    caps = chunks(plan, st)
    if not caps:
        return None
    W, H = plan["size"]
    out = Path(out)
    with tempfile.TemporaryDirectory(prefix="cutline_caps_") as tmp:
        args = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(video)]
        graph, last = [], "0:v"
        for k, c in enumerate(caps):
            img = draw(c["words"], (W, H))
            png = Path(tmp) / f"c{k:03d}.png"
            img.save(png)
            args += ["-i", str(png)]
            x = (W - img.width) // 2
            y = int(round(H * HEIGHT - img.height / 2))
            tag = f"v{k}"
            graph.append(f"[{last}][{k + 1}:v]overlay={x}:{y}:enable='between(t,{c['t0']:.3f},{c['t1']:.3f})'[{tag}]")
            last = tag
        _cut._finished(out, ".mp4", lambda tmp_out: _cut._run(
            args + ["-filter_complex", ";".join(graph), "-map", f"[{last}]", "-map", "0:a?",
                    "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-r", _cut.rate(plan["fps"]), "-colorspace", "bt709", "-color_primaries", "bt709",
                    "-color_trc", "bt709", "-c:a", "copy", "-movflags", "+faststart", str(tmp_out)], stop))
    return out


def inside_frame(plan: dict, st: dict) -> bool:
    """Every caption fits across the frame with a margin (the title-safe width)."""
    W, H = plan["size"]
    return all(draw(c["words"], (W, H)).width <= 0.9 * W for c in chunks(plan, st))


def _two_lines(text: str) -> str:
    """A subtitle over 42 letters as two lines, broken nearest the middle, after punctuation where it can."""
    if len(text) <= LINE:
        return text
    words = text.split()
    if len(words) < 2:
        return text
    # if no break keeps both lines to 42 (chunks never makes such a subtitle), the most even one is taken
    best, at = None, min(range(1, len(words)), key=lambda k: max(len(" ".join(words[:k])), len(" ".join(words[k:]))))
    for k in range(1, len(words)):
        a, b = " ".join(words[:k]), " ".join(words[k:])
        if len(a) > LINE or len(b) > LINE:
            continue
        last = re.sub(r"[^a-z']", "", words[k - 1].lower())
        nxt = re.sub(r"[^a-z']", "", words[k].lower())
        cost = abs(len(a) - len(b)) - (12 if re.search(r"[,;:.?!]$", a) else 0) \
            + (12 if last in _brain.STIFF_END else 10 if last in SUBJECTS or last in LEAN else 0) \
            - (6 if nxt in _brain.SPLIT_BEFORE or nxt in LEAN else 0)
        if best is None or cost < best:
            best, at = cost, k
    return " ".join(words[:at]) + "\n" + " ".join(words[at:])


def _stamp(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(plan: dict, st: dict, out: str | Path) -> Path | None:
    """The cut's lines as a subtitle file (SRT) beside it, for YouTube, the platforms and the deaf and hard of
    hearing; None when nothing is spoken in the cut."""
    cues = chunks(plan, st, sidecar=True)
    if not cues:
        return None
    gap = 2 / float(plan["fps"])                      # two frames between subtitles, as the platforms ask
    for a, b in zip(cues, cues[1:]):
        a["t1"] = min(a["t1"], b["t0"] - gap)
    out = Path(out)
    body = []
    for k, c in enumerate(cues, 1):
        text = _two_lines(" ".join(c["words"]))
        body.append(f"{k}\n{_stamp(c['t0'])} --> {_stamp(c['t1'])}\n{text}\n")
    out.write_text("\n".join(body), encoding="utf-8")
    return out
