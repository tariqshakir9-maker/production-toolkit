"""Draws every picture Clearline's installer window shows (run by the Clearline Windows build).

Like Scriptline's installer (app/installer_art.py), it is one borderless window made of pictures:
Inno Setup (app/clearline.iss) only shows them, moves the progress bar and reacts to clicks.
`LAYOUT` is the single source of truth for sizes and positions; running this script also writes
`layout.iss` so the installer script uses the same numbers.

The moving part is a before/after strip: a soft, low-resolution picture on the left of a glowing
divider and the same picture sharp on the right, the divider sweeping to and fro (one picture
per moment, like Scriptline's sound wave).

    python app/clearline_installer_art.py <folder> [--preview]
        writes <folder>/setup/*.bmp + layout.iss (and preview PNGs with --preview)
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from toolkit import art  # noqa: E402
from toolkit import brand as B  # noqa: E402

try:  # Clearline's own mark, when the window work has written it
    from clearline import look as L  # noqa: E402
except Exception:  # pragma: no cover - only while clearline/look.py does not exist yet
    L = None

W, H = 800, 480                      # window size at 100% screen scale
DPIS = (96, 120, 144, 168, 192)      # 100%, 125%, 150%, 175%, 200%
SWEEPS = 24                          # pictures in the moving before/after strip
LAYOUT = {                           # x, y, width, height at 100% (buttons include room for their glow)
    "close": (754, 14, 32, 32),
    "install": (338, 252, 232, 72),
    "shortcut": (586, 270, 168, 36),
    "open": (338, 252, 230, 72),
    "later": (562, 252, 110, 72),
    "bar": (350, 240, 384, 10),
    "percent": (350, 258, 384, 22),
    "sweep": (350, 336, 384, 88),
}
CARD = (318, 34, 768, 446)           # the frosted panel on the right
BASE = "#06070c"
COOL = getattr(L, "CYAN", "#3ad8ff") if L else "#3ad8ff"   # Clearline's cool light (a clean picture) beside the warm family colours


def _hot():
    return tuple(getattr(L, "HOT", art.HOT)) if L else art.HOT


def _px(v: float, dpi: int) -> int:
    return int(v * dpi) // 96


def _rect(name: str, dpi: int) -> tuple[int, int, int, int]:
    x, y, w, h = LAYOUT[name]
    return _px(x, dpi), _px(y, dpi), _px(x + w, dpi), _px(y + h, dpi)


# ----------------------------------------------------------------------------------------------
# The mark and the name: Clearline's own (clearline/look.py) where it exists.

def _logo(size: int):
    if L is not None and hasattr(L, "logo"):
        try:
            return L.logo(size).convert("RGBA")
        except Exception:
            pass
    return _fallback_logo(size)


def _fallback_logo(size: int):
    """A lens: a midnight tile with a glowing aperture ring and a sharpening sweep across it."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    k = 4
    n = size * k
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    tile = Image.new("L", (n, n), 0)
    ImageDraw.Draw(tile).rounded_rectangle((0, 0, n - 1, n - 1), int(n * 0.23), fill=255)
    body = art.ramp(n, n, ("#1b1d2c", "#0b0c14"), vertical=True).convert("RGBA")
    img.paste(body, (0, 0), tile)
    ring = Image.new("L", (n, n), 0)
    rd = ImageDraw.Draw(ring)
    c, r = n / 2, n * 0.31
    rd.ellipse((c - r, c - r, c + r, c + r), outline=255, width=int(n * 0.075))
    hot = art.ramp(n, n, _hot()).convert("RGBA")
    glow = ring.filter(ImageFilter.GaussianBlur(n * 0.04))
    img.paste(hot, (0, 0), ImageChops.multiply(glow, tile).point(lambda v: v * 0.7))
    img.paste(hot, (0, 0), ring)
    sweep = Image.new("L", (n, n), 0)
    sd = ImageDraw.Draw(sweep)
    w = n * 0.06
    sd.polygon([(n * 0.30, n * 0.82), (n * 0.30 + w, n * 0.82), (n * 0.70 + w, n * 0.18), (n * 0.70, n * 0.18)], fill=255)
    img.paste(Image.new("RGBA", (n, n), "#ffffff"), (0, 0), sweep)
    return img.resize((size, size), Image.LANCZOS)


def _wordmark(s: float, size: int):
    if L is not None and hasattr(L, "wordmark"):
        try:
            return L.wordmark(s, size=size).convert("RGBA")
        except Exception:
            pass
    from PIL import Image, ImageDraw

    K = art.K
    font = B._font(int(size * s * K), bold=True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    whole = probe.textlength("Clearline", font=font)
    asc, desc = font.getmetrics()
    w, h = int(whole) + 4, int((asc + desc) * 1.02)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((0, 0), "Clear", font=font, fill=B.INK)
    start = int(whole - probe.textlength("line", font=font))
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).text((start, 0), "line", font=font, fill=255)
    hot = Image.new("RGB", (w, h))
    hot.paste(art.ramp(w - start, h, _hot()), (start, 0))
    img.paste(hot, (0, 0), m)
    return img.resize((max(1, w // K), max(1, h // K)), Image.LANCZOS)


# ----------------------------------------------------------------------------------------------
# The before/after picture in the strip.

_scene: dict = {}


def _scene_pair(w: int, h: int):
    """(sharp, soft) pictures of a little film still: dusk over hills, a sun, city lights, stars."""
    if (w, h) in _scene:
        return _scene[w, h]
    from PIL import Image, ImageDraw, ImageFilter

    k = 3
    W2, H2 = w * k, h * k
    sky = art.ramp(W2, H2, ("#120d2e", "#3b1f5e", "#c2416b", "#ff8a4a"), vertical=True).convert("RGBA")
    d = ImageDraw.Draw(sky)
    # sun with a soft halo
    halo = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    sx, sy, sr = W2 * 0.66, H2 * 0.62, H2 * 0.22
    ImageDraw.Draw(halo).ellipse((sx - sr * 2.4, sy - sr * 2.4, sx + sr * 2.4, sy + sr * 2.4), fill=(255, 170, 90, 90))
    sky = Image.alpha_composite(sky, halo.filter(ImageFilter.GaussianBlur(sr)))
    d = ImageDraw.Draw(sky)
    d.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(255, 214, 150, 255))
    # stars: fine detail that only survives in the sharp version
    import random
    rnd = random.Random(7)
    for _ in range(int(w * h / 240)):
        x, y = rnd.random() * W2, rnd.random() * H2 * 0.45
        r = k * (0.35 + rnd.random() * 0.5)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, int(120 + rnd.random() * 135)))
    # far and near hills
    for depth, colour, amp, base, freq in ((0, (70, 34, 92, 255), 0.10, 0.70, 3.1), (1, (28, 16, 44, 255), 0.14, 0.82, 5.3)):
        pts = [(0, H2)]
        for i in range(0, W2 + 1, k * 2):
            u = i / W2
            v = base - amp * (0.6 * math.sin(u * freq + depth) + 0.4 * math.sin(u * freq * 2.7 + 1.3 * depth))
            pts.append((i, v * H2))
        pts.append((W2, H2))
        d.polygon(pts, fill=colour)
    # a skyline of tiny lit windows on the near hill
    for i in range(int(w / 7)):
        x = rnd.random() * W2
        bw, bh = k * (2 + rnd.random() * 4), k * (6 + rnd.random() * 20)
        top = H2 * 0.86 - bh
        d.rectangle((x, top, x + bw, H2), fill=(16, 10, 28, 255))
        for yy in range(int(top + k * 2), int(H2), k * 3):
            if rnd.random() < 0.45:
                d.rectangle((x + k, yy, x + k * 1.6, yy + k * 1.2), fill=(255, 200, 120, 255))
    sharp = sky.convert("RGB").resize((w, h), Image.LANCZOS)
    # "before": a small, compressed-looking copy blown up again (soft, blocky, a little flat)
    small = sharp.resize((max(4, w // 7), max(4, h // 7)), Image.BILINEAR)
    soft = small.resize((w, h), Image.NEAREST).filter(ImageFilter.GaussianBlur(max(1, w / 260)))
    from PIL import ImageEnhance
    soft = ImageEnhance.Contrast(ImageEnhance.Color(soft).enhance(0.72)).enhance(0.82)
    _scene[w, h] = (sharp, soft)
    return _scene[w, h]


def _chip(text: str, s: float, fill, ink="#ffffff"):
    from PIL import Image, ImageDraw

    K = art.K
    f = B._font(round(9.5 * s * K), True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    spaced = " ".join(text)
    tw = probe.textlength(spaced, font=f)
    w, h = int(tw + 14 * s * K), int(18 * s * K)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, w - 1, h - 1), h // 2, fill=fill)
    x0, y0, x1, y1 = d.textbbox((0, 0), spaced, font=f)
    d.text(((w - (x1 - x0)) / 2 - x0, (h - (y1 - y0)) / 2 - y0), spaced, font=f, fill=ink)
    return img.resize((max(1, w // K), max(1, h // K)), Image.LANCZOS)


def _divider(img, x: int, s: float):
    """A glowing line with a round handle (only used when clearline/look.py has no divider)."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = img.size
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(glow).rectangle((x - 3 * s, 0, x + 3 * s, h), fill=B._rgb(COOL) + (170,))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(5 * s)))
    K = art.K
    over = Image.new("RGBA", (w * K, h * K), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    lw = max(K, round(1.6 * s * K))
    od.rectangle((x * K - lw / 2, 0, x * K + lw / 2, h * K), fill=(255, 255, 255, 240))
    r = 10 * s * K
    cy = h * K / 2
    od.ellipse((x * K - r, cy - r, x * K + r, cy + r), fill=(255, 255, 255, 250))
    a = 3.4 * s * K
    for dx in (-1, 1):  # the two little arrows in the handle
        tip = x * K + dx * (r * 0.62)
        od.polygon([(tip, cy), (tip - dx * a, cy - a), (tip - dx * a, cy + a)], fill=(20, 22, 34, 255))
    return Image.alpha_composite(img, over.resize((w, h), Image.LANCZOS))


def _sweep(w: int, h: int, at: float, s: float):
    """The strip with its divider at `at` (0-1 across): soft on the left, sharp on the right."""
    sharp, soft = _scene_pair(w, h)
    x = int(round(w * at))
    img = sharp.copy().convert("RGBA")
    img.paste(soft.crop((0, 0, x, h)), (0, 0))
    if L is not None and hasattr(L, "divider") and hasattr(L, "tag"):  # the window's own before/after pieces
        div = L.divider(h, s * 0.8)
        img.alpha_composite(div, (x - div.width // 2, 0))
        before, after = L.tag("BEFORE", s * 0.9), L.tag("4K", s * 0.9, hot=True)
    else:
        img = _divider(img, x, s)
        before = _chip("BEFORE", s, (10, 11, 18, 170), "#c9cbdb")
        after = _chip("4K", s, B._rgb(COOL) + (235,), "#05131c")
    m = round(8 * s)
    if x > before.width + 2 * m:
        img.alpha_composite(before, (m, m))
    if w - x > after.width + 2 * m:
        img.alpha_composite(after, (w - after.width - m, m))
    return img


# ----------------------------------------------------------------------------------------------
# Whole window pictures.

_shared: dict = {}


def _stage_art(dpi: int, version: str):
    """What every screen shares: the light, the brand on the left, the frosted panel on the right."""
    if (dpi, version) not in _shared:
        _shared[dpi, version] = _draw_stage(dpi, version)
    return _shared[dpi, version].copy()


def _draw_stage(dpi: int, version: str):
    from PIL import Image, ImageDraw, ImageFilter

    s = dpi / 96
    w, h = _px(W, dpi), _px(H, dpi)
    hot = _hot()
    img = art.glow(w, h, BASE, [
        (w * 0.00, h * 1.06, 520 * s, hot[1], 0.60),
        (w * 0.34, h * 1.28, 420 * s, hot[-1], 0.40),
        (w * 1.02, h * -0.10, 560 * s, COOL, 0.42),
        (w * 0.80, h * -0.02, 380 * s, B.VIOLET, 0.40),
        (w * 0.14, h * 0.20, 260 * s, hot[1], 0.20)]).convert("RGBA")
    # faint scan lines over the left side: the picture being "read" and rebuilt
    lines = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ld = ImageDraw.Draw(lines)
    for yy in range(0, h, max(2, round(4 * s))):
        ld.line((0, yy, round(CARD[0] * s), yy), fill=(255, 255, 255, 6))
    img = Image.alpha_composite(img, lines)
    k = 3
    over = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    x0, y0, x1, y1 = (round(v * s * k) for v in CARD)
    od.rounded_rectangle((x0, y0, x1, y1), round(20 * s * k), fill=(8, 9, 16, 158), outline=(255, 255, 255, 38),
                         width=max(1, round(s * k)))
    img = Image.alpha_composite(img, over.resize((w, h), Image.LANCZOS))
    # the brand, in a pool of light
    size = round(76 * s)
    lx, ly = round(44 * s), round(52 * s)
    halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(halo).rounded_rectangle((lx, ly + round(12 * s), lx + size, ly + size + round(12 * s)),
                                           round(size * 0.22), fill=B._rgb(hot[1]) + (150,))
    img = Image.alpha_composite(img, halo.filter(ImageFilter.GaussianBlur(20 * s)))
    img.alpha_composite(_logo(size), (lx, ly))
    name = _wordmark(s, 44)
    ny = ly + size + round(24 * s)
    img.alpha_composite(name, (lx, ny))
    d = ImageDraw.Draw(img)
    tag = "U P S C A L E   ·   R E S T O R E"
    d.text((lx + round(2 * s), ny + name.height + round(6 * s)), tag, font=B._font(round(10.5 * s), True), fill="#8d91a8")
    top = ny + name.height + round(40 * s)
    feats = ("AI upscaling to 4K", "Noise and flicker clean-up", "Film grain, ProRes delivery", "Learns what you like")
    cols = (COOL, hot[0], hot[1], hot[-1])
    for i, line in enumerate(feats):
        yy = top + round(i * 29 * s)
        spark = art.icon("spark", round(14 * s), cols[i])
        img.alpha_composite(spark, (lx, yy + round(3 * s)))
        d.text((lx + round(26 * s), yy), line, font=B._font(round(14 * s), False), fill="#e6e7f0")
    if version:
        d.text((lx, h - round(40 * s)), f"Version {version}", font=B._font(round(11.5 * s), False), fill="#7f8399")
    d.rectangle((0, 0, w - 1, h - 1), outline=(44, 47, 66, 255))
    return img


def _checkbox(dpi: int, on: bool, hover: bool):
    """The 'Desktop shortcut' switch, drawn see-through so it can sit on the panel."""
    from PIL import Image, ImageDraw

    s = dpi / 96
    K = art.K
    x0, y0, x1, y1 = _rect("shortcut", dpi)
    w, h = x1 - x0, y1 - y0
    img = Image.new("RGBA", (w * K, h * K), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if hover:
        d.rounded_rectangle((0, 0, w * K - 1, h * K - 1), round(10 * s * K), fill=(255, 255, 255, 22))
    bx, bs = round(10 * s * K), round(18 * s * K)
    by = (h * K - bs) // 2
    if on:
        img.paste(art.ramp(bs, bs, _hot()).convert("RGBA"), (bx, by), _round_mask(bs, round(5 * s * K)))
        lw = max(K, round(2.2 * s * K))
        d.line([(bx + bs * 0.24, by + bs * 0.52), (bx + bs * 0.43, by + bs * 0.71), (bx + bs * 0.77, by + bs * 0.31)],
               fill="#ffffff", width=lw, joint="curve")
    else:
        d.rounded_rectangle((bx, by, bx + bs, by + bs), round(5 * s * K), outline=(255, 255, 255, 150 if hover else 100),
                            width=max(K, round(1.4 * s * K)))
    f = B._font(round(13 * s * K), False)
    label = "Desktop shortcut"
    tx = bx + bs + round(10 * s * K)
    _, t0, _, t1 = d.textbbox((0, 0), label, font=f)
    d.text((tx, (h * K - (t1 - t0)) / 2 - t0), label, font=f, fill="#ffffff" if hover else "#c9cbdb")
    return img.resize((w, h), Image.LANCZOS)


def _round_mask(n: int, r: int):
    from PIL import Image, ImageDraw
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, n - 1, n - 1), r, fill=255)
    return m


def _sweep_at(i: int) -> float:
    """Where the divider is in picture i of the loop: eases to and fro between 18% and 82%."""
    return 0.5 - 0.32 * math.cos(2 * math.pi * i / SWEEPS)


def _frame(stage: str, dpi: int, hover: str = "", version: str = "", full_bar: bool = False, sweep: int = 0,
           shortcut: bool = True):
    """One whole window picture. stage: welcome | installing | done | blank (just what all share)."""
    from PIL import Image, ImageDraw

    s = dpi / 96
    img = _stage_art(dpi, version)
    d = ImageDraw.Draw(img)
    hot = _hot()

    def text(x, y, words, size, colour, bold=True):
        d.text((round(x * s), round(y * s)), words, font=B._font(round(size * s), bold), fill=colour)

    def eyebrow(words, colours=(B.PINK, B.VIOLET, COOL)):  # the light of the name's "line"
        f = B._font(round(11.5 * s), True)
        spaced = " ".join(words)
        tw = int(d.textlength(spaced, font=f)) + 4
        m = Image.new("L", (tw, round(20 * s)), 0)
        ImageDraw.Draw(m).text((0, 0), spaced, font=f, fill=255)
        img.paste(art.ramp(tw, m.height, colours).convert("RGBA"), (round(350 * s), round(74 * s)), m)

    def button(name, label, glass=False):
        x0, y0, x1, y1 = _rect(name, dpi)
        pic = art.button(x1 - x0, y1 - y0, label, None, "hover" if hover == name else "normal", pad=round(11 * s), s=s,
                         size=16, glass=glass, colours=hot)
        img.alpha_composite(pic, (x0, y0))

    if stage != "installing":  # close cross (not while files are being copied)
        x0, y0, x1, y1 = _rect("close", dpi)
        if hover == "close":
            d.rounded_rectangle((x0, y0, x1, y1), radius=round(8 * s), fill=(255, 255, 255, 40))
        cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, 5.2 * s
        for dx in (1, -1):
            d.line((cx - r, cy - r * dx, cx + r, cy + r * dx), fill="#ffffff" if hover == "close" else "#a9adc2",
                   width=max(1, round(1.6 * s)))

    if stage == "welcome":
        eyebrow("SETUP")
        text(350, 98, "Install Clearline", 27, B.INK)
        text(350, 150, "Drop in a clip or a still, press one button,", 14.5, "#c9cbdb", bold=False)
        text(350, 174, "and get it back clean and sharp in 4K.", 14.5, "#c9cbdb", bold=False)
        text(350, 214, "About a minute  ·  Works on this computer, no account", 12, "#8d91a8", bold=False)
        button("install", "Install")
        x0, y0, x1, y1 = _rect("shortcut", dpi)
        img.alpha_composite(_checkbox(dpi, shortcut, hover == "shortcut"), (x0, y0))
    elif stage == "installing":
        eyebrow("INSTALLING")
        text(350, 98, "Setting things up", 27, B.INK)
        text(350, 150, "Copying the app and its picture engine.", 14.5, "#c9cbdb", bold=False)
        text(350, 174, "You can keep using the computer.", 14.5, "#c9cbdb", bold=False)
        x0, y0, x1, y1 = _rect("bar", dpi)
        img.alpha_composite(art.filled(x1 - x0, y1 - y0, None, 1.0 if full_bar else 0.0), (x0, y0))
    elif stage == "done":
        eyebrow("ALL SET", (B.GOOD, "#12b3a0"))
        medal = art.badge("check", round(54 * s), (B.GOOD, "#12b3a0"), pad=round(7 * s))
        img.alpha_composite(medal, (round(343 * s), round(92 * s)))
        text(404, 98, "Ready", 27, B.INK)
        text(350, 158, "Clearline is installed and waiting for you", 14.5, "#c9cbdb", bold=False)
        text(350, 182, "in the Start menu.", 14.5, "#c9cbdb", bold=False)
        text(350, 218, "Drop your first clip on its window to begin.", 12, "#8d91a8", bold=False)
        button("open", "Open Clearline")
        button("later", "Close", glass=True)
    x0, y0, x1, y1 = _rect("sweep", dpi)
    strip = _sweep(x1 - x0, y1 - y0, _sweep_at(sweep), s)
    # rounded corners: the strip is cut out of the panel, so it is drawn rounded onto it
    K = art.K
    big = Image.new("L", ((x1 - x0) * K, (y1 - y0) * K), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, big.width - 1, big.height - 1), round(12 * s * K), fill=255)
    img.paste(strip, (x0, y0), big.resize((x1 - x0, y1 - y0), Image.LANCZOS))
    edge = Image.new("RGBA", ((x1 - x0) * K, (y1 - y0) * K), (0, 0, 0, 0))
    ImageDraw.Draw(edge).rounded_rectangle((0, 0, edge.width - 1, edge.height - 1), round(12 * s * K),
                                           outline=(255, 255, 255, 52), width=max(K, round(s * K)))
    img.alpha_composite(edge.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))
    if stage == "blank":
        img = img.crop((x0, y0, x1, y1))
    return img.convert("RGB")


def save_all(folder: str | Path, version: str = "") -> list[Path]:
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []

    def keep(img, name):
        out.append(folder / name)
        img.save(out[-1])

    for dpi in DPIS:
        frames = {s: _frame(s, dpi, version=version) for s in ("welcome", "installing", "done")}
        for s, im in frames.items():
            keep(im, f"{s}-{dpi}.bmp")
        for name, stage in (("install", "welcome"), ("open", "done"), ("later", "done"), ("close", "welcome")):
            keep(frames[stage].crop(_rect(name, dpi)), f"{name}-{dpi}.bmp")
            keep(_frame(stage, dpi, hover=name, version=version).crop(_rect(name, dpi)), f"{name}-hover-{dpi}.bmp")
        r = _rect("shortcut", dpi)
        for on in (True, False):
            tag = "on" if on else "off"
            keep(_frame("welcome", dpi, version=version, shortcut=on).crop(r), f"shortcut-{tag}-{dpi}.bmp")
            keep(_frame("welcome", dpi, hover="shortcut", version=version, shortcut=on).crop(r),
                 f"shortcut-{tag}-hover-{dpi}.bmp")
        keep(_frame("installing", dpi, version=version, full_bar=True).crop(_rect("bar", dpi)), f"barfull-{dpi}.bmp")
        for i in range(SWEEPS):  # the before/after strip, one picture per moment
            keep(_frame("blank", dpi, version=version, sweep=i), f"sweep{i}-{dpi}.bmp")
    lines = ["; Written by app/clearline_installer_art.py: sizes and positions at 100% screen scale.",
             f"#define UiW {W}", f"#define UiH {H}", f"#define Sweeps {SWEEPS}"]
    for name, (x, y, w, h) in LAYOUT.items():
        n = name.capitalize()
        lines += [f"#define {n}X {x}", f"#define {n}Y {y}", f"#define {n}W {w}", f"#define {n}H {h}"]
    (folder / "layout.iss").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    import os

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "app/art/clearline")
    version = os.environ.get("APP_VERSION", "")
    version = version.removeprefix("clearline-").lstrip("v")
    if "--preview" in sys.argv:  # PNG copies that are easy to look at (no BMPs)
        target.mkdir(parents=True, exist_ok=True)
        for s in ("welcome", "installing", "done"):
            _frame(s, 192, version=version or "1.0.0", full_bar=s == "installing", sweep=3,
                   hover="install" if s == "welcome" else "").save(target / f"preview-{s}.png")
        print("previews in", target)
    else:
        made = save_all(target / "setup", version)
        print(f"{len(made)} installer pictures in {target / 'setup'}")
