"""Trailer cards: the line, title and credit cards, drawn to match the approved sample look.

The approved sample trailer drew its cards in a web page (cards.html) and photographed them frame by
frame. The app cannot carry a browser, so this module draws the same picture with Pillow and numpy:

* the words in Inter Display Medium, widely letter-spaced, pale blue-white (#eef2f6);
* a soft blue glow close around the letters and a wide, faint pink one (the page's text-shadow);
* a dim blue haze behind the words (the page's radial gradient);
* under a title, a thin rule running pink to blue that grows out from the middle;
* an optional small grey line under the words (the "sub", e.g. under a credit);
* over the card's life the letters drift 0.05 em further apart and the whole card grows 3.5%, with a
  quick fade in and out (a slower fade out for the credit, which ends the trailer).

Sizes follow the frame (1920x1080 is the reference; a tall 1080x1920 phone frame gets larger type).
The words are shrunk, or wrapped onto two or three balanced lines, until they stay inside the
title-safe area (the middle 90% of the frame) at every frame, the growth and the drift included.

Letters are drawn from large pictures of each glyph, shrunk to size and placed at fractional
positions, so the slow drift and growth move smoothly instead of jumping a pixel at a time.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
import threading
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Iterator

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).resolve().parent / "fonts"
FACE_FILE = "InterDisplay-Medium.ttf"      # the face the approved sample used (font-weight 500): the credit
TITLE_FACE = "Cinzel-SemiBold.ttf"         # the film's title: the inscriptional capitals of a film poster
LINE_FACE = "Cinzel-Medium.ttf"            # the words between the shots

KINDS = ("line", "title", "credit")
REF_SHORT_SIDE = 1080.0     # every size below is for a frame whose short side is 1080 px
SAFE = 0.05                 # title-safe margin on each side, as a share of the frame
SAFE_SLACK = 2.0            # extra pixels kept clear inside the title-safe line (soft letter edges)
DRIFT_EM = 0.05             # how much further apart the letters drift over the card's life
GROW = 0.035                # how much the whole card grows over its life
PORTRAIT_BOOST = 1.25       # a tall phone frame is watched small: its type is this much larger

INK = (238, 242, 246)                        # #eef2f6, the words
SUB_INK = (159, 176, 192)                    # #9fb0c0, the small line under them
# The glows: colour, strength and spread (Gaussian sigma, px). The page asked for text-shadow
# "0 0 34px rgba(110,190,255,.45), 0 0 90px rgba(255,60,170,.18)"; these are what the browser actually
# put on screen in the approved sample, measured from its frames (it narrows wide blurs and loses much
# of a faint shadow to 8-bit rounding), so the cards look the way the approved sample did.
NEAR_GLOW = ((110, 190, 255), 0.38, 15.0)
FAR_GLOW = ((255, 60, 170), 0.07, 30.0)
HAZE_RGB, HAZE_ALPHA = (64, 150, 255), 0.16  # the radial glow behind the words
HAZE_RADII = (900.0, 300.0)                  # its ellipse ...
HAZE_STOP = 0.7                              # ... fades to nothing at 70% of that
HAZE_DROP = 16.0                             # its centre sits this far below the frame's centre
RULE_PINK, RULE_BLUE, RULE_ALPHA = (255, 70, 170), (90, 200, 255), 0.9
# "metal": letters lit like brushed steel (bright top, a darker waist, a bright band, a dark foot), a
# neutral silver glow and a dim haze, as film titles are lit, instead of the sample's blue tech glow
METAL_STOPS = ((0.0, (252, 250, 246)), (0.40, (198, 197, 196)), (0.52, (236, 234, 230)), (1.0, (132, 131, 130)))
METAL_SOFT = 0.45            # the words between shots: this much of the way from flat ink to metal
METAL_NEAR = ((228, 236, 248), 0.22, 14.0)
METAL_FAR = ((120, 156, 214), 0.065, 34.0)
METAL_HAZE = ((46, 70, 108), 0.10)
SWEEP = (0.10, 0.70, 0.11, 78.0)    # the light crosses between these points of the card's life, this wide
                                    # (a share of the words' width), adding this much brightness at its heart
FLARE = ((150, 200, 255), 1.0, 0.07, 0.16)   # colour, strength, peak (share of the card's life), decay
RULE_HEIGHT = 2.0
GAP = 34.0                                   # space above the rule and above the sub line
SUB_PX, SUB_TRACK = 28.0, 0.34
RULE_GROW_FRAMES = 22.0                      # at 24 fps, like every frame count below
STILL_T = 0.6                                # where a card is at its fullest (for previews)
WRAP_BELOW = {"landscape": 0.6, "portrait": 0.8}   # wrap when one line would be smaller than this
SUB_WRAP_BELOW = 0.75
SEPARATORS = {"|", "·", "•", "/", "—", "–", "-", "+"}   # a line may break here; the mark is dropped


@dataclass(frozen=True)
class Style:
    """How one kind of card looks and moves (sizes for a frame whose short side is 1080 px, times in
    frames at 24 fps, as in the approved sample)."""

    px: float           # type size
    track: float        # letter spacing, in em
    capitals: bool      # shown in capitals (the approved credit kept its own case)
    rule_em: float      # length of the rule under the words, in em (0: no rule)
    fade_in: float      # frames to fade in
    out_lead: float     # the fade out starts this many frames before the end ...
    out_len: float      # ... and lasts this many frames
    seconds: float      # the usual length, used when no length is given
    leading: float      # baseline to baseline when the words wrap, in em
    face: str = FACE_FILE   # the font file (a card falls back to Inter if this face lacks a letter)
    look: str = "glow"      # "glow": flat ink in a blue glow; "metal": brushed metal letters, silver glow
    sweep: bool = False     # a light that sweeps across the letters
    flare: bool = False     # an anamorphic streak through the words as the card lands on its hit


STYLES = {
    "line": Style(70.0, 0.28, True, 0.0, 5.0, 4.0, 4.0, 2.0, 1.4, face=LINE_FACE, look="metal"),
    "title": Style(132.0, 0.14, True, 0.0, 6.0, 4.0, 4.0, 4.0, 1.22, face=TITLE_FACE, look="metal", sweep=True,
                   flare=True),
    "credit": Style(46.0, 0.12, False, 0.0, 5.0, 30.0, 26.0, 4.0, 1.4, look="metal"),
}


# ---------------------------------------------------------------- the font

@dataclass
class _Glyph:
    """One letter's picture at a given size, with where its pen point sits in the picture."""

    image: Image.Image | None   # None for a space
    ox: float                   # pen point (left edge, baseline) inside the picture
    oy: float
    size: float                 # the type size it was drawn at


@dataclass(frozen=True)
class _Metrics:
    """One letter's advance and ink edges, in em, measured from its pen point on the baseline."""

    advance: float
    left: float
    top: float
    right: float
    bottom: float
    ink: bool


class _Face:
    """Inter Display Medium: exact advances and big glyph pictures, made once and shared."""

    METRIC_PX = 384        # glyph ink edges are measured at this size
    EXACT_PX = 2048        # the face's own units per em: advances are exact at this size

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fonts: dict[float, ImageFont.FreeTypeFont] = {}
        exact = self._font(self.EXACT_PX)
        asc, desc = exact.getmetrics()
        self.ascent = asc / self.EXACT_PX
        self.descent = desc / self.EXACT_PX
        self._metrics: dict[str, _Metrics] = {}
        self._glyphs: dict[tuple[str, int], _Glyph] = {}
        self._lock = threading.RLock()
        self._has: dict[str, bool] = {}
        missing = self._picture("\uffff", 64)[0]      # what the face draws for a letter it lacks
        self._notdef = missing.tobytes() if missing is not None else b""

    def _font(self, px: float) -> ImageFont.FreeTypeFont:
        f = self._fonts.get(px)
        if f is None:
            f = ImageFont.truetype(str(self.path), px, layout_engine=ImageFont.Layout.BASIC)
            self._fonts[px] = f
        return f

    def _picture(self, ch: str, px: int) -> tuple[Image.Image | None, float, float, tuple | None]:
        """Draws one letter with room around it; returns the picture, its pen point and its ink box (em)."""
        font = self._font(px)
        l, t, r, b = font.getbbox(ch, anchor="ls")      # covers the ink (and the advance)
        pad = max(8, int(px * 0.2))                     # room for the shrinking filter's reach
        ox, oy = pad - min(l, 0), pad - min(t, 0)
        canvas = Image.new("L", (int(ox + max(r, 1) + pad), int(oy + max(b, 0) + pad)), 0)
        ImageDraw.Draw(canvas).text((ox, oy), ch, font=font, fill=255, anchor="ls")
        bb = canvas.getbbox()
        if not bb:
            return None, 0.0, 0.0, None
        x0, y0 = max(0, bb[0] - pad), max(0, bb[1] - pad)
        x1, y1 = min(canvas.width, bb[2] + pad), min(canvas.height, bb[3] + pad)
        pic = canvas.crop((x0, y0, x1, y1))
        pic.load()
        ink = ((bb[0] - ox) / px, (bb[1] - oy) / px, (bb[2] - ox) / px, (bb[3] - oy) / px)
        return pic, float(ox - x0), float(oy - y0), ink

    def has(self, ch: str) -> bool:
        """Whether the face really has this letter (a missing one would come out as an empty box)."""
        if ch.isspace():
            return True
        with self._lock:
            known = self._has.get(ch)
            if known is None:
                pic = self._picture(ch, 64)[0]
                if pic is None:      # no ink: fine for joiners and marks, not for a letter
                    known = not unicodedata.category(ch).startswith(("L", "N", "S", "P"))
                else:
                    known = pic.tobytes() != self._notdef
                self._has[ch] = known
            return known

    def metrics(self, ch: str) -> _Metrics:
        with self._lock:
            m = self._metrics.get(ch)
            if m is None:
                adv = self._font(self.EXACT_PX).getlength(ch) / self.EXACT_PX
                _, _, _, ink = self._picture(ch, self.METRIC_PX)
                if ink is None:
                    m = _Metrics(adv, 0.0, 0.0, adv, 0.0, False)
                else:
                    m = _Metrics(adv, ink[0], ink[1], ink[2], ink[3], True)
                self._metrics[ch] = m
            return m

    def glyph(self, ch: str, px: int) -> _Glyph:
        with self._lock:
            key = (ch, px)
            g = self._glyphs.get(key)
            if g is None:
                pic, ox, oy, _ = self._picture(ch, px)
                g = _Glyph(pic, ox, oy, float(px))
                self._glyphs[key] = g
            return g


_FACES: dict[str, _Face] = {}
_FACE_LOCK = threading.Lock()


def font_path(name: str = FACE_FILE) -> Path:
    """A bundled card font (Inter Display, Cinzel: SIL Open Font Licence, see fonts/OFL.txt)."""
    return FONTS / name


def _face(name: str = FACE_FILE) -> _Face:
    with _FACE_LOCK:
        face = _FACES.get(name)
        if face is None:
            path = font_path(name)
            if not path.is_file():
                raise FileNotFoundError(
                    f"The card font is missing ({path}). Cutline ships its fonts in "
                    f"toolkit/trailer/fonts; reinstall the app or restore that folder.")
            face = _FACES[name] = _Face(path)
        return face


def _atlas_px(px: float) -> int:
    """The size letters are drawn at before shrinking: about three times the size they are shown at."""
    want = 3.0 * px
    for size in (128, 192, 256, 384, 512, 768, 1024, 1536):
        if size >= want:
            return size
    return 2048


# ---------------------------------------------------------------- measuring words

@dataclass
class _Line:
    """One line of letters with what is needed to place them at any letter spacing."""

    text: str
    chars: list[str]
    base: np.ndarray        # each letter's pen point with no letter spacing, in em
    first: int              # the first and last letters with ink
    last: int
    ink_left: float         # first letter's ink edge, in em
    ink_right0: float       # last letter's ink edge with no letter spacing, in em
    top: float              # highest ink above the baseline (negative), in em
    bottom: float           # lowest ink below it, in em

    def width(self, track: float) -> float:
        """Ink width in em at this letter spacing (CSS adds the spacing after every letter)."""
        return self.ink_right0 - self.ink_left + (self.last - self.first) * track

    def pens(self, track: float) -> np.ndarray:
        """Each letter's pen point in em, measured from the middle of the line's ink."""
        centre = (self.ink_left + self.first * track + self.ink_right0 + self.last * track) / 2.0
        return self.base + np.arange(len(self.chars)) * track - centre


def _line(face: _Face, text: str) -> _Line:
    chars = list(text)
    mets = [face.metrics(c) for c in chars]
    adv = np.array([m.advance for m in mets], dtype=np.float64)
    base = np.concatenate([[0.0], np.cumsum(adv)[:-1]]) if chars else np.zeros(0)
    inked = [i for i, m in enumerate(mets) if m.ink]
    if not inked:
        return _Line(text, chars, base, 0, 0, 0.0, 0.0, 0.0, 0.0)
    first, last = inked[0], inked[-1]
    top = min(mets[i].top for i in inked)
    bottom = max(mets[i].bottom for i in inked)
    return _Line(text, chars, base, first, last, float(base[first] + mets[first].left),
                 float(base[last] + mets[last].right), float(top), float(bottom))


def _clean(text: str, capitals: bool, face: "_Face | None" = None) -> list[str]:
    """The words of each forced line (a newline in the text keeps its break), tidied for the face."""
    face = face or _face()
    text = unicodedata.normalize("NFC", text or "")
    if capitals:
        text = text.upper()
    out = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        kept = []
        for ch in raw:
            if ch.isspace():
                kept.append(" ")
            elif face.has(ch):
                kept.append(ch)
            else:
                plain = "".join(c for c in unicodedata.normalize("NFKD", ch)
                                if not unicodedata.combining(c))
                if plain and all(face.has(c) for c in plain):
                    kept.append(plain)
                elif unicodedata.category(ch).startswith("L") or unicodedata.category(ch).startswith("N"):
                    raise ValueError(f"The card font cannot draw {ch!r} (in {text!r}).")
                # symbols the face lacks (emoji and the like) are left out
        line = " ".join("".join(kept).split())
        if line:
            out.append(line)
    return out


def _split(words: list[str], n: int, width) -> list[str] | None:
    """The most even way to put the words on n lines (narrowest widest line), or None if impossible."""
    if n == 1:
        return [" ".join(words)]
    best, best_cost = None, math.inf

    def strip(ws: list[str]) -> list[str]:
        a, b = 0, len(ws)
        while a < b and ws[a] in SEPARATORS:
            a += 1
        while b > a and ws[b - 1] in SEPARATORS:
            b -= 1
        return ws[a:b]

    k = len(words)

    def cuts(start: int, left: int):
        if left == 1:
            yield []
            return
        for c in range(start + 1, k - left + 2):
            for rest in cuts(c, left - 1):
                yield [c] + rest

    for cs in cuts(0, n):
        edges = [0] + cs + [k]
        lines, seps = [], 0
        for a, b in zip(edges, edges[1:]):
            ws = strip(words[a:b])
            if not ws:
                break
            lines.append(" ".join(ws))
        else:
            for c in cs:
                if words[c - 1] in SEPARATORS or words[c] in SEPARATORS:
                    seps += 1
            cost = max(width(t) for t in lines) * (1.0 - 0.08 * seps / (n - 1))
            if cost < best_cost - 1e-9:
                best, best_cost = lines, cost
    return best


# ---------------------------------------------------------------- the layout

@dataclass
class _Layout:
    """Where everything on a card goes, relative to the frame's centre, before the card grows."""

    kind: str
    size: tuple[int, int]
    scale: float                    # frame short side / 1080
    style: Style
    lines: list[_Line]
    px: int
    track: float
    baselines: list[float]
    sub_lines: list[_Line]
    sub_px: float
    sub_baselines: list[float]
    rule_top: float
    rule_h: float
    rule_w: float
    block_h: float

    def box(self, t: float, rule_progress: float = 1.0) -> tuple[float, float, float, float]:
        """The ink box (words, rule and sub line) in frame pixels at time t of the card's life."""
        w, h = self.size
        cx, cy = w / 2.0, h / 2.0
        z = 1.0 + GROW * t
        tr = self.track + DRIFT_EM * t
        half = max(self.px * ln.width(tr) / 2.0 for ln in self.lines)
        top = min(b + self.px * ln.top for b, ln in zip(self.baselines, self.lines))
        bottom = max(b + self.px * ln.bottom for b, ln in zip(self.baselines, self.lines))
        if self.rule_w > 0:
            half = max(half, self.rule_w * rule_progress / 2.0)
            bottom = max(bottom, self.rule_top + self.rule_h)
        for b, ln in zip(self.sub_baselines, self.sub_lines):
            half = max(half, self.sub_px * ln.width(SUB_TRACK) / 2.0)
            top = min(top, b + self.sub_px * ln.top)
            bottom = max(bottom, b + self.sub_px * ln.bottom)
        return (cx - z * half, cy + z * top, cx + z * half, cy + z * bottom)


def _safe(size: tuple[int, int]) -> tuple[float, float, float, float]:
    w, h = size
    return (w * SAFE + SAFE_SLACK, h * SAFE + SAFE_SLACK, w * (1 - SAFE) - SAFE_SLACK, h * (1 - SAFE) - SAFE_SLACK)


def _stack(kind: str, size: tuple[int, int], style: Style, lines: list[_Line], px: float, normal: float,
           sub_lines: list[_Line], sub_px: float) -> _Layout:
    """Stacks the words, the rule and the sub line like the page's centred column did."""
    face = _face(style.face)
    s = min(size) / REF_SHORT_SIDE
    content = face.ascent + face.descent          # CSS "line-height: normal" for this face
    shrink = min(1.0, max(0.5, px / normal))      # gaps follow the type when it had to shrink
    gap = GAP * s * shrink
    lead = style.leading if len(lines) > 1 else content
    baselines, y = [], 0.0
    for i in range(len(lines)):
        baselines.append(y + (lead - content) / 2.0 * px + face.ascent * px)
        y += lead * px
    rule_top = rule_h = rule_w = 0.0
    if style.rule_em > 0:
        widest = max(px * ln.width(style.track + DRIFT_EM) for ln in lines)
        rule_w = min(style.rule_em * px, max(1.6 * widest, 4.0 * px))
        rule_w = min(rule_w, (size[0] * (1 - 2 * SAFE) - 2 * SAFE_SLACK) / (1 + GROW))
        y += gap
        rule_top = y
        rule_h = max(1.0, RULE_HEIGHT * s)
        y += rule_h
    sub_baselines = []
    if sub_lines:
        y += gap
        sub_lead = 1.5 if len(sub_lines) > 1 else content
        for i in range(len(sub_lines)):
            sub_baselines.append(y + (sub_lead - content) / 2.0 * sub_px + face.ascent * sub_px)
            y += sub_lead * sub_px
    off = -y / 2.0
    return _Layout(kind, size, s, style, lines, int(px), style.track,
                   [b + off for b in baselines], sub_lines, sub_px, [b + off for b in sub_baselines],
                   rule_top + off, rule_h, rule_w, y)


def _inside(lay: _Layout) -> bool:
    x0, y0, x1, y1 = lay.box(1.0)
    sx0, sy0, sx1, sy1 = _safe(lay.size)
    return x0 >= sx0 and y0 >= sy0 and x1 <= sx1 and y1 <= sy1


def _check(kind: str, size) -> tuple[int, int]:
    if kind not in STYLES:
        raise ValueError(f"Unknown card kind {kind!r}; use one of {', '.join(KINDS)}.")
    w, h = int(size[0]), int(size[1])
    if w < 16 or h < 16:
        raise ValueError(f"Card size {w}x{h} is too small.")
    return w, h


@lru_cache(maxsize=64)
def _layout(kind: str, text: str, size: tuple[int, int], sub: str | None) -> _Layout:
    """Fits the words (and sub line) into the title-safe area: shrink, or wrap onto balanced lines."""
    size = _check(kind, size)
    style = STYLES[kind]
    try:
        forced = _clean(text, style.capitals, _face(style.face))
        if sub:
            _clean(sub, True, _face(style.face))
    except ValueError:
        if style.face == FACE_FILE:
            raise
        style = replace(style, face=FACE_FILE)        # a script the film face lacks: Inter draws it
        forced = _clean(text, style.capitals, _face(style.face))
    face = _face(style.face)
    if not forced:
        raise ValueError("A card needs some words.")
    w, h = size
    s = min(size) / REF_SHORT_SIDE
    portrait = h > w * 1.1
    boost = PORTRAIT_BOOST if portrait else 1.0
    normal = style.px * s * boost
    sx0, _, sx1, _ = _safe(size)
    room = (sx1 - sx0) / (1 + GROW)               # widest a line may be before the card grows

    # the sub line: as large as it may be on one line, else on two balanced lines
    sub_lines: list[_Line] = []
    sub_px = 0.0
    sub_words = _clean(sub, True, face) if sub else []
    if sub_words:
        words = " ".join(sub_words).split()
        sub_normal = SUB_PX * s * boost
        options = []
        for n in (1, 2) if len(words) > 1 else (1,):
            texts = _split(words, n, lambda t: _line(face, t).width(SUB_TRACK))
            if texts is None:
                continue
            lns = [_line(face, t) for t in texts]
            fit = min(sub_normal, room / max(ln.width(SUB_TRACK) for ln in lns))
            options.append((lns, fit))
        sub_lines, sub_px = options[0]
        if sub_px < SUB_WRAP_BELOW * sub_normal and len(options) > 1 and options[1][1] > sub_px:
            sub_lines, sub_px = options[1]

    end_track = style.track + DRIFT_EM

    def fitted(lns: list[_Line]) -> _Layout:
        lo, hi = 1, max(1, int(normal))
        if not _inside(_stack(kind, size, style, lns, lo, normal, sub_lines, sub_px)):
            return _stack(kind, size, style, lns, lo, normal, sub_lines, sub_px)
        while lo < hi:                             # largest whole type size that stays inside
            mid = (lo + hi + 1) // 2
            if _inside(_stack(kind, size, style, lns, mid, normal, sub_lines, sub_px)):
                lo = mid
            else:
                hi = mid - 1
        return _stack(kind, size, style, lns, lo, normal, sub_lines, sub_px)

    if len(forced) > 1:                            # the text chose its own line breaks
        return fitted([_line(face, t) for t in forced[:3]] if len(forced) <= 3 else
                      [_line(face, t) for t in _split(" ".join(forced).split(), 3,
                                                      lambda t: _line(face, t).width(end_track))])
    words = forced[0].split()
    threshold = WRAP_BELOW["portrait" if portrait else "landscape"] * normal
    options: list[_Layout] = []
    for n in range(1, min(3, len(words)) + 1):
        texts = _split(words, n, lambda t: _line(face, t).width(end_track))
        if texts is None:
            continue
        lay = fitted([_line(face, t) for t in texts])
        options.append(lay)
        if lay.px >= threshold:
            return lay
    return max(options, key=lambda lay: (lay.px, -len(lay.lines)))


def layout(kind: str, text: str, size: tuple[int, int] = (1920, 1080), sub: str | None = None) -> dict:
    """Where the text goes: {"lines": [...], "font_px": int, "box": (x0, y0, x1, y1)} after fitting.

    The box is the ink of the words, rule and sub line at its widest (the card's last frame, grown and
    drifted), in frame pixels; it always lies inside the title-safe area.
    """
    lay = _layout(kind, text, (int(size[0]), int(size[1])), sub)
    x0, y0, x1, y1 = lay.box(1.0)
    return {
        "lines": [ln.text for ln in lay.lines],
        "font_px": lay.px,
        "box": (math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1)),
        "sub_lines": [ln.text for ln in lay.sub_lines],
        "sub_px": round(lay.sub_px, 2),
        "safe": tuple(round(v) for v in (lay.size[0] * SAFE, lay.size[1] * SAFE,
                                         lay.size[0] * (1 - SAFE), lay.size[1] * (1 - SAFE))),
    }


def text_box(kind: str, text: str, t: float, size: tuple[int, int] = (1920, 1080),
             sub: str | None = None) -> tuple[int, int, int, int]:
    """The ink box (words, rule at full length, sub line) at time t, in whole frame pixels."""
    lay = _layout(kind, text, (int(size[0]), int(size[1])), sub)
    x0, y0, x1, y1 = lay.box(min(1.0, max(0.0, float(t))))
    return (math.floor(x0), math.floor(y0), math.ceil(x1), math.ceil(y1))


# ---------------------------------------------------------------- time

def _ease(x: float) -> float:
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    return x * x * (3.0 - 2.0 * x)


@dataclass(frozen=True)
class _Timing:
    frames: int
    fade_in: float
    out_start: float
    out_len: float
    rule: float

    def at(self, t: float) -> tuple[float, float]:
        """Opacity and how far the rule has grown at time t (0 first frame, 1 last frame)."""
        f = min(1.0, max(0.0, t)) * max(0, self.frames - 1)
        o_in = _ease(f / self.fade_in) if self.fade_in >= 1.0 else 1.0
        o_out = 1.0 - _ease((f - self.out_start) / self.out_len) if self.out_len >= 1.0 else 1.0
        grown = _ease(f / self.rule) if self.rule >= 1.0 else 1.0
        return min(o_in, o_out), grown


def _timing(style: Style, frames: int, fps: float) -> _Timing:
    """The sample's frame counts (made at 24 fps), kept in seconds and squeezed for very short cards."""
    k = fps / 24.0
    fin, lead, olen, rule = style.fade_in * k, style.out_lead * k, style.out_len * k, RULE_GROW_FRAMES * k
    squeeze = min(1.0, frames / (2.0 * (fin + lead)))
    fin, lead, olen, rule = fin * squeeze, lead * squeeze, olen * squeeze, rule * squeeze
    return _Timing(frames, fin, frames - lead, olen, rule)


# ---------------------------------------------------------------- drawing

def _shrink(mask: np.ndarray, d: int) -> np.ndarray:
    """Averages d x d blocks (the mask is padded with black to whole blocks)."""
    h, w = mask.shape
    hp, wp = -(-h // d) * d, -(-w // d) * d
    if (hp, wp) != (h, w):
        mask = np.pad(mask, ((0, hp - h), (0, wp - w)))
    rows = mask.reshape(hp // d, d, wp).sum(axis=1)
    return rows.reshape(hp // d, wp // d, d).sum(axis=2) * (1.0 / (d * d))


def _gauss(a: np.ndarray, sigma: float) -> np.ndarray:
    """An exact Gaussian blur (black beyond the edges), done by FFT so it needs no BLAS: numpy's
    BLAS spins its own threads and fights the threads that draw frames side by side."""
    h, w = a.shape
    p = int(math.ceil(3.5 * sigma)) + 1
    padded = np.zeros((h + 2 * p, w + 2 * p), dtype=np.float32)
    padded[p:p + h, p:p + w] = a
    fy = np.fft.fftfreq(padded.shape[0]).astype(np.float32)
    fx = np.fft.rfftfreq(padded.shape[1]).astype(np.float32)
    k = np.float32(-2.0 * math.pi * math.pi * sigma * sigma)
    gain = np.exp(k * fy * fy)[:, None] * np.exp(k * fx * fx)[None, :]
    out = np.fft.irfft2(np.fft.rfft2(padded) * gain, s=padded.shape)
    return out[p:p + h, p:p + w].astype(np.float32)


def _blur(mask: np.ndarray, sigma: float, d: int | None = None, small: np.ndarray | None = None) -> np.ndarray:
    """A wide Gaussian blur done at 1/d size (d up to 4) and smoothly enlarged, for speed."""
    h, w = mask.shape
    if d is None:
        d = int(max(1, min(4, sigma // 3)))
    if small is None:
        small = _shrink(mask, d) if d > 1 else mask
    sig = math.sqrt(max(sigma * sigma - d * d / 4.0, 0.25)) / d    # the shrink and enlarge blur a little too
    out = _gauss(small, sig)
    if d > 1:
        big = Image.fromarray(out, mode="F").resize((small.shape[1] * d, small.shape[0] * d),
                                                    Image.Resampling.BILINEAR)
        out = np.asarray(big, dtype=np.float32)
    return out[:h, :w]


def _place(mask: np.ndarray, g: _Glyph, x: float, y: float, px: float) -> None:
    """Draws one letter into the mask with its pen point at (x, y) and its type size px."""
    if g.image is None:
        return
    k = px / g.size
    gw, gh = g.image.size
    x0, x1 = math.ceil(x - g.ox * k), math.floor(x + (gw - g.ox) * k)
    y0, y1 = math.ceil(y - g.oy * k), math.floor(y + (gh - g.oy) * k)
    if x1 <= x0 or y1 <= y0:
        return
    box = (g.ox + (x0 - x) / k, g.oy + (y0 - y) / k, g.ox + (x1 - x) / k, g.oy + (y1 - y) / k)
    box = (max(0.0, box[0]), max(0.0, box[1]), min(float(gw), box[2]), min(float(gh), box[3]))
    pic = np.asarray(g.image.resize((x1 - x0, y1 - y0), Image.Resampling.LANCZOS, box=box), dtype=np.float32)
    mh, mw = mask.shape
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(mw, x1), min(mh, y1)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    part = pic[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0] * (1.0 / 255.0)
    np.maximum(mask[cy0:cy1, cx0:cx1], part, out=mask[cy0:cy1, cx0:cx1])


def _grain_weight(level: np.ndarray) -> np.ndarray:
    """How much grain each pixel gets: none on black, full in the dark haze and glow, none on the
    bright letters (they need no help and stay their exact colour)."""
    return np.clip(np.minimum(level - 0.5, (96.0 - level) * (1.0 / 32.0)), 0.0, 1.0)


class _Card:
    """Everything needed to draw one card at any moment, worked out once."""

    def __init__(self, kind: str, text: str, size: tuple[int, int], sub: str | None, frames: int,
                 fps: float) -> None:
        self.lay = _layout(kind, text, size, sub)
        self.size = size
        self.style = self.lay.style
        self.timing = _timing(self.style, max(1, int(frames)), float(fps))
        w, h = size
        s = self.lay.scale
        self.cx, self.cy = w / 2.0, h / 2.0
        face = _face(self.style.face)
        zmax = 1.0 + GROW
        metal = self.style.look == "metal"
        self.near_glow = METAL_NEAR if metal else NEAR_GLOW
        self.far_glow = METAL_FAR if metal else FAR_GLOW
        self.haze_rgb, self.haze_alpha = METAL_HAZE if metal else (HAZE_RGB, HAZE_ALPHA)
        self.cap = face.metrics("H").top        # cap height in em (negative: above the baseline)
        self.atlas = _atlas_px(self.lay.px * zmax)
        self.sub_atlas = _atlas_px(self.lay.sub_px * zmax) if self.lay.sub_lines else 0
        self.glyphs = [[face.glyph(c, self.atlas) for c in ln.chars] for ln in self.lay.lines]
        self.sub_glyphs = [[face.glyph(c, self.sub_atlas) for c in ln.chars] for ln in self.lay.sub_lines]
        self.haze_rx = HAZE_RADII[0] * s
        self.haze_ry = max(HAZE_RADII[1] * s, 1.43 * self.lay.block_h)
        self.haze_drop = HAZE_DROP * s
        self.near = self.near_glow[2] * s
        self.far = self.far_glow[2] * s
        # the part of the frame anything is ever drawn in; the rest stays black
        bx0, by0, bx1, by1 = self.lay.box(1.0)
        reach = 3.5 * self.far * zmax
        hx = self.haze_rx * HAZE_STOP * zmax + 2
        hy = self.haze_ry * HAZE_STOP * zmax + 2
        hcy = self.cy + self.haze_drop * zmax
        x0 = max(0, math.floor(min(bx0 - reach, self.cx - hx)))
        x1 = min(w, math.ceil(max(bx1 + reach, self.cx + hx)))
        if self.style.flare:                       # the streak runs out to the frame's edges
            x0, x1 = 0, w
        y0 = max(0, math.floor(min(by0 - reach, hcy - hy, self.cy - hy)))
        y1 = min(h, math.ceil(max(by1 + reach, hcy + hy)))
        if w % 2 == 0 and h % 2 == 0:              # whole 2x2 blocks, for video's half-size colour
            x0, y0 = x0 - x0 % 2, y0 - y0 % 2
            x1, y1 = x1 + (x1 - x0) % 2, y1 + (y1 - y0) % 2
        self.region = (x0, y0, x1, y1)
        rw, rh = x1 - x0, y1 - y0
        self.xs = np.arange(rw, dtype=np.float32) + (x0 + 0.5)
        self.ys = np.arange(rh, dtype=np.float32) + (y0 + 0.5)
        # the window the words and their glow live in, and the one the sub line lives in
        self.glow_d = int(max(1, min(4, self.near // 3)))
        d = self.glow_d
        gx0 = max(0, math.floor(bx0 - reach) - x0) // d * d
        gy0 = max(0, math.floor(by0 - reach) - y0) // d * d
        gx1 = min(rw, gx0 + -(-(math.ceil(bx1 + reach) - x0 - gx0) // d) * d)
        gy1 = min(rh, gy0 + -(-(math.ceil(by1 + reach) - y0 - gy0) // d) * d)
        self.glow_window = (gx0, gy0, gx1, gy1)
        self.sub_window = (0, 0, 0, 0)
        if self.lay.sub_lines:
            lay = self.lay
            top = min(b + lay.sub_px * ln.top for b, ln in zip(lay.sub_baselines, lay.sub_lines))
            bottom = max(b + lay.sub_px * ln.bottom for b, ln in zip(lay.sub_baselines, lay.sub_lines))
            sy0 = max(0, math.floor(self.cy + min(top, zmax * top)) - 4 - y0)        # small or grown
            sy1 = min(rh, math.ceil(self.cy + max(bottom, zmax * bottom)) + 4 - y0)
            self.sub_window = (max(0, math.floor(bx0) - 4 - x0), sy0, min(rw, math.ceil(bx1) + 4 - x0), sy1)
        rng = np.random.default_rng(20261212)     # fixed, so the same card always gives the same pixels
        self.dither = (rng.random((rh, rw), dtype=np.float32) - rng.random((rh, rw), dtype=np.float32))

    def _mask(self, lines: list[_Line], glyphs: list[list[_Glyph]], baselines: list[float], px: float,
              track: float, z: float, window: tuple[int, int, int, int]) -> np.ndarray:
        """Coverage (0..1) of some lines of letters, inside a window of the region."""
        wx0, wy0, wx1, wy1 = window
        x0, y0 = self.region[0] + wx0, self.region[1] + wy0
        mask = np.zeros((wy1 - wy0, wx1 - wx0), dtype=np.float32)
        for ln, gs, base in zip(lines, glyphs, baselines):
            pens = ln.pens(track)
            yb = self.cy + z * base - y0
            for g, pen in zip(gs, pens):
                _place(mask, g, self.cx + z * px * pen - x0, yb, px * z)
        return mask

    def _ink(self, t: float, z: float, window: tuple[int, int, int, int]):
        """The colour of the letters over a window of the region: flat, or lit like metal (per line, from the
        top of the capitals to the baseline), with the sweeping light where the card has one."""
        if self.style.look != "metal":
            return INK
        wx0, wy0, wx1, wy1 = window
        ys = self.ys[wy0:wy1]
        xs = self.xs[wx0:wx1]
        lay = self.lay
        u = np.full(len(ys), 0.5, dtype=np.float32)
        for base in lay.baselines:
            yb = self.cy + z * base
            top = yb + z * lay.px * self.cap
            inside = (ys >= top - 0.25 * lay.px * z) & (ys <= yb + 0.25 * lay.px * z)
            u[inside] = ((ys[inside] - top) / max(1.0, yb - top))
        u = np.clip(u, 0.0, 1.0)
        stops = np.array([p for p, _ in METAL_STOPS], dtype=np.float32)
        soft = 1.0 if self.style.flare or self.lay.kind == "title" else METAL_SOFT
        cols = []
        for c in range(3):
            metal = np.interp(u, stops, np.array([col[c] for _, col in METAL_STOPS], dtype=np.float32))
            cols.append((INK[c] + soft * (metal - INK[c]))[:, None] * np.ones((1, len(xs)), dtype=np.float32))
        if self.style.sweep:
            a, b, width, gain = SWEEP
            k = (t - a) / (b - a)
            if 0.0 < k < 1.0:
                x0, _, x1, _ = lay.box(t)
                tw = max(1.0, x1 - x0)
                slant = 0.35 * (ys[:, None] - self.cy) / max(1.0, lay.block_h * z)
                pos = (xs[None, :] - x0) / tw + slant
                centre = -0.3 + 1.6 * k
                band = np.exp(-(((pos - centre) / width) ** 2)) * math.sin(math.pi * k)
                for c in range(3):
                    cols[c] = cols[c] + gain * band
        return [np.minimum(col, 255.0) for col in cols]

    def _flare(self, canvas: np.ndarray, t: float, z: float, opacity: float) -> None:
        """A thin anamorphic streak of light through the middle of the words, brightest as the card lands."""
        colour, strength, peak, decay = FLARE
        if t < peak:
            k = t / peak
        else:
            k = math.exp(-(t - peak) / decay)
        k *= strength
        if k < 0.004:
            return
        x0, y0, x1, y1 = self.region
        lay = self.lay
        s = lay.scale
        yc = self.cy + z * (lay.baselines[0] + lay.px * self.cap / 2.0) if lay.baselines else self.cy
        dy = self.ys - yc
        vert = np.exp(-(dy / (1.3 * s)) ** 2) + 0.28 * np.exp(-(dy / (10.0 * s)) ** 2)
        rows = vert > 0.002
        if not rows.any():
            return
        w = self.size[0]
        horiz = np.exp(-((self.xs - self.cx) / (0.30 * w)) ** 2)
        light = (vert[rows][:, None] * horiz[None, :]) * k
        for c in range(3):
            canvas[c][rows] += light * colour[c]

    def _rule(self, canvas: np.ndarray, z: float, grown: float, opacity: float) -> None:
        """The thin pink-to-blue rule under a title, over the planar (3, h, w) canvas (already faded
        by `opacity`, so the rule's colour is faded the same way and its cover stays as it is)."""
        lay = self.lay
        if lay.rule_w <= 0 or grown <= 0:
            return
        x0, y0, _, _ = self.region
        half = z * lay.rule_w * grown / 2.0
        top = self.cy + z * lay.rule_top
        bottom = top + z * lay.rule_h
        r0, r1 = max(0, math.floor(top) - y0), min(canvas.shape[1], math.ceil(bottom) - y0)
        c0 = max(0, math.floor(self.cx - half) - x0)
        c1 = min(canvas.shape[2], math.ceil(self.cx + half) - x0)
        if r1 <= r0 or c1 <= c0:
            return
        ys = np.arange(r0, r1, dtype=np.float32) + y0
        cover_y = np.clip(np.minimum(ys + 1, bottom) - np.maximum(ys, top), 0, 1)
        xs = np.arange(c0, c1, dtype=np.float32) + x0
        cover_x = np.clip(np.minimum(xs + 1, self.cx + half) - np.maximum(xs, self.cx - half), 0, 1)
        u = (xs + 0.5 - (self.cx - half)) / max(2.0 * half, 1e-6)
        # the CSS gradient: clear -> pink -> blue -> clear, mixed with premultiplied colour
        a = np.where(u < 1 / 3, u * 3, np.where(u > 2 / 3, (1 - u) * 3, 1.0)).clip(0, 1) * RULE_ALPHA
        mix = ((u - 1 / 3) * 3).clip(0, 1)
        alpha = cover_y[:, None] * (cover_x * a)[None, :]
        for c in range(3):
            col = (RULE_PINK[c] * (1 - mix) + RULE_BLUE[c] * mix) * opacity
            part = canvas[c, r0:r1, c0:c1]
            part *= 1 - alpha
            part += alpha * col[None, :]

    def _canvas(self, t: float) -> np.ndarray | None:
        """The drawn part of the frame at time t as planar (3, h, w) RGB floats 0..255; None if black."""
        x0, y0, x1, y1 = self.region
        rh, rw = y1 - y0, x1 - x0
        opacity, grown = self.timing.at(t)
        if opacity <= 0.0:
            return None
        t = min(1.0, max(0.0, t))
        z = 1.0 + GROW * t
        lay = self.lay
        # the haze behind the words
        dx = (self.xs - self.cx) / (self.haze_rx * z)
        dy = (self.ys - (self.cy + self.haze_drop * z)) / (self.haze_ry * z)
        haze = np.sqrt(np.add.outer(dy * dy, dx * dx))
        haze *= -1.0 / HAZE_STOP
        haze += 1.0
        np.clip(haze, 0.0, 1.0, out=haze)
        haze *= self.haze_alpha * opacity
        # the words and their two glows, worked out in the window around the words
        gx0, gy0, gx1, gy1 = self.glow_window
        mask = self._mask(lay.lines, self.glyphs, lay.baselines, lay.px, lay.track + DRIFT_EM * t, z,
                          self.glow_window)
        small = _shrink(mask, self.glow_d) if self.glow_d > 1 else mask
        a_far = _blur(mask, self.far * z, self.glow_d, small) * self.far_glow[1]
        a_near = _blur(mask, self.near * z, self.glow_d, small) * self.near_glow[1]
        # each layer goes over the ones below it ("over" with premultiplied colour), so every pixel is
        # a mix of four colours: haze, far glow, near glow and the words
        keep = 1.0 - mask
        w_near = a_near * keep
        w_far = a_far * (1.0 - a_near) * keep
        w_haze = haze[gy0:gy1, gx0:gx1] * ((1.0 - a_far) * (1.0 - a_near) * keep)
        mask *= opacity
        w_near *= opacity
        w_far *= opacity
        ink = self._ink(t, z, self.glow_window)
        canvas = np.empty((3, rh, rw), dtype=np.float32)
        for c in range(3):
            plane = canvas[c]
            np.multiply(haze, self.haze_rgb[c], out=plane)
            plane[gy0:gy1, gx0:gx1] = (w_haze * self.haze_rgb[c] + w_far * self.far_glow[0][c]
                                       + w_near * self.near_glow[0][c] + mask * ink[c])
        if self.style.flare:
            self._flare(canvas, t, z, opacity)
        self._rule(canvas, z, grown, opacity)
        if lay.sub_lines:
            sx0, sy0, sx1, sy1 = self.sub_window
            sub = self._mask(lay.sub_lines, self.sub_glyphs, lay.sub_baselines, lay.sub_px, SUB_TRACK, z,
                             self.sub_window)
            for c in range(3):
                part = canvas[c, sy0:sy1, sx0:sx1]
                part *= 1.0 - sub
                part += sub * (SUB_INK[c] * opacity)
        return canvas

    def region_at(self, t: float) -> np.ndarray:
        """The drawn part of the frame at time t, as 8-bit RGB (h, w, 3)."""
        x0, y0, x1, y1 = self.region
        canvas = self._canvas(t)
        if canvas is None:
            return np.zeros((y1 - y0, x1 - x0, 3), dtype=np.uint8)
        # a whisper of fixed noise breaks the haze's 8-bit steps into grain instead of rings (the
        # browser that drew the sample dithers its gradients too); black stays exactly black
        grain = _grain_weight(canvas[2])
        grain *= self.dither
        grain += 0.5
        canvas += grain
        np.clip(canvas, 0.0, 255.0, out=canvas)
        return np.moveaxis(canvas.astype(np.uint8), 0, -1)

    def yuv_at(self, t: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The drawn part at time t as 8-bit BT.709 video levels: Y, and Cb and Cr at half size.

        Converting here, straight from the unrounded picture and on all cores, is quicker than
        ffmpeg's single-threaded conversion and rounds only once.
        """
        x0, y0, x1, y1 = self.region
        rh, rw = y1 - y0, x1 - x0
        canvas = self._canvas(t)
        if canvas is None:
            return (np.full((rh, rw), 16, np.uint8), np.full((rh // 2, rw // 2), 128, np.uint8),
                    np.full((rh // 2, rw // 2), 128, np.uint8))
        r, g, b = canvas[0], canvas[1], canvas[2]
        luma = 0.2126 * r + 0.7152 * g + 0.0722 * b                  # 0..255
        cb = _shrink(b - luma, 2) * (224.0 / 1.8556 / 255.0)
        cr = _shrink(r - luma, 2) * (224.0 / 1.5748 / 255.0)
        grain = _grain_weight(luma)
        grain *= self.dither
        y = luma * (219.0 / 255.0)
        y += grain
        y += 16.5
        half = self.dither[::2, ::2][:cb.shape[0], :cb.shape[1]]
        for c in (cb, cr):
            c += half * np.clip(np.abs(c) * 4.0, 0.0, 1.0) + 128.5
        return (np.clip(y, 0, 255).astype(np.uint8), np.clip(cb, 0, 255).astype(np.uint8),
                np.clip(cr, 0, 255).astype(np.uint8))

    def frame_at(self, t: float, out: np.ndarray | None = None) -> np.ndarray:
        w, h = self.size
        if out is None:
            out = np.zeros((h, w, 3), dtype=np.uint8)
        x0, y0, x1, y1 = self.region
        out[y0:y1, x0:x1] = self.region_at(t)
        return out

    def times(self) -> list[float]:
        n = self.timing.frames
        return [i / (n - 1) for i in range(n)] if n > 1 else [STILL_T]


@lru_cache(maxsize=8)
def _card(kind: str, text: str, size: tuple[int, int], sub: str | None, frames: int, fps: float) -> _Card:
    return _Card(kind, text, size, sub, frames, fps)


def _default_frames(kind: str, fps: float) -> int:
    return max(1, round(STYLES[kind].seconds * fps)) if kind in STYLES else 1


def _workers() -> int:
    return max(1, min(4, os.cpu_count() or 1))


def _ordered(card: _Card, draw) -> Iterator:
    """draw(t) for every frame of the card, in order, a few at a time on all cores (the heavy work is
    numpy and Pillow, which let threads run side by side)."""
    times = card.times()
    workers = _workers()
    if workers == 1 or len(times) < 3:
        for t in times:
            yield draw(t)
        return
    with ThreadPoolExecutor(workers) as pool:
        pending: deque = deque()
        it = iter(times)
        for t in it:
            pending.append(pool.submit(draw, t))
            if len(pending) >= 2 * workers:
                break
        while pending:
            result = pending.popleft().result()
            nxt = next(it, None)
            if nxt is not None:
                pending.append(pool.submit(draw, nxt))
            yield result


# ---------------------------------------------------------------- public

def card_frame(kind: str, text: str, t: float, size: tuple[int, int] = (1920, 1080), sub: str | None = None,
               *, frames: int | None = None, fps: float = 24.0) -> Image.Image:
    """One RGB frame of a card at time t (0 = first frame, 1 = last frame of the card's life).

    The fades are timed in frames, like the sample; give the card's length in `frames` (and `fps`) so
    they land where they will in the trailer. Without it the card's usual length is assumed.
    """
    w, h = _check(kind, size)
    n = int(frames) if frames else _default_frames(kind, fps)
    card = _card(kind, text, (w, h), sub, n, float(fps))
    return Image.fromarray(card.frame_at(float(t)), "RGB")


def card_frames(kind: str, text: str, frames: int, size: tuple[int, int] = (1920, 1080), sub: str | None = None,
                *, fps: float = 24.0) -> Iterator[Image.Image]:
    """Yields `frames` RGB frames (the whole animation, fades included)."""
    w, h = _check(kind, size)
    if int(frames) < 1:
        raise ValueError("A card needs at least one frame.")
    card = _card(kind, text, (w, h), sub, int(frames), float(fps))
    x0, y0, x1, y1 = card.region
    for region in _ordered(card, card.region_at):
        full = np.zeros((h, w, 3), dtype=np.uint8)
        full[y0:y1, x0:x1] = region
        yield Image.fromarray(full, "RGB")


def still(kind: str, text: str, size: tuple[int, int] = (1920, 1080), sub: str | None = None) -> Image.Image:
    """The card at its fullest (for previews and the editor's timeline thumbnails)."""
    return card_frame(kind, text, STILL_T, size, sub)


def _rate(fps: float) -> Fraction:
    """The exact frame rate: 23.976 means 24000/1001 (and 29.97 30000/1001), as video uses."""
    for base in (24, 30, 48, 60, 120):
        if abs(float(fps) - base * 1000 / 1001) < 0.002:
            return Fraction(base * 1000, 1001)
    return Fraction(float(fps)).limit_denominator(1001)


def _quiet() -> dict:
    """Keeps a console window from flashing up on Windows while ffmpeg runs."""
    return {"creationflags": 0x08000000} if sys.platform == "win32" else {}


def write_card(path, kind: str, text: str, frames: int, fps: float = 24, size: tuple[int, int] = (1920, 1080),
               sub: str | None = None) -> Path:
    """Renders the card to an H.264 mp4 (yuv420p, crf 16, exactly `frames` frames, constant frame rate)
    by piping raw frames to ffmpeg. The frames are turned into BT.709 video levels here (on all cores,
    from the unrounded picture) and the file is tagged BT.709, as HD video expects."""
    w, h = _check(kind, size)
    if w % 2 or h % 2:
        raise ValueError(f"H.264 needs an even frame size; {w}x{h} is not.")
    n = int(frames)
    if n < 1:
        raise ValueError("A card needs at least one frame.")
    rate = _rate(fps)
    if rate <= 0:
        raise ValueError(f"Frame rate {fps} is not usable.")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    card = _card(kind, text, (w, h), sub, n, float(fps))
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{w}x{h}", "-framerate", str(rate),
           "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-i", "-", "-frames:v", str(n),
           "-c:v", "libx264", "-preset", "medium", "-crf", "16", "-pix_fmt", "yuv420p",
           "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
           "-r", str(rate), "-an", "-movflags", "+faststart", str(path)]
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, **_quiet())
    except FileNotFoundError as e:
        raise FileNotFoundError("ffmpeg is needed to write trailer cards but was not found.") from e
    luma = np.full((h, w), 16, dtype=np.uint8)               # black in video levels
    blue = np.full((h // 2, w // 2), 128, dtype=np.uint8)
    red = np.full((h // 2, w // 2), 128, dtype=np.uint8)
    x0, y0, x1, y1 = card.region
    broken = False
    try:
        for y, cb, cr in _ordered(card, card.yuv_at):
            luma[y0:y1, x0:x1] = y
            blue[y0 // 2:y1 // 2, x0 // 2:x1 // 2] = cb
            red[y0 // 2:y1 // 2, x0 // 2:x1 // 2] = cr
            try:
                for plane in (luma, blue, red):
                    proc.stdin.write(memoryview(plane).cast("B"))
            except (BrokenPipeError, OSError):
                broken = True
                break
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        err = ""
        if proc.stderr:
            with proc.stderr:
                err = proc.stderr.read().decode("utf-8", "replace")
        code = proc.wait()
    if broken or code != 0:
        raise RuntimeError(f"ffmpeg could not write the card {path.name}: {err.strip() or 'exit ' + str(code)}")
    return path
