"""Cutline's own pictures, drawn with Pillow: the backdrop, the logo, buttons, chips, the drop area,
the stage icons, the film strip, the preview monitor and the result tiles.

Nothing here is a shipped image file. Everything is drawn at the size the window asks for (so it stays
sharp on high-resolution screens) and returned as a Pillow image; the window only shows it. The colours
and the glow come from Scriptline's toolkit/brand.py, so the two apps belong together.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from .. import art
from .. import brand as B

NAME = "Cutline"                      # the app's name: change it here and everything follows
TAGLINE = "Trailers from your film"
FONTS = Path(__file__).resolve().parent / "fonts"
K = 3                                 # drawn this many times too big, then shrunk, for smooth edges
HOT = art.HOT                         # amber, orange, hot pink
GREEN = ("#3ecf8e", "#12b3a0")
INK = B.INK                           # main text
NIGHT = "#07080c"                     # the deepest tone, behind everything
FIELD = "#10121a"                     # the inside of a text field (the typing box sits on it)
LINE = "#2a2d3d"                      # quiet outlines
SOFT = "#b4b8c9"                      # body text on the dark
DIM = "#80859a"                       # small print
WARN = "#ffb35c"                      # what needs a look (warm, not alarming)


def font(size: int, weight: str = "medium"):
    """The app's display face (Inter Display, shipped with the app); the system face if it is missing."""
    from PIL import ImageFont

    name = {"medium": "InterDisplay-Medium.ttf", "regular": "InterDisplay-Regular.ttf"}.get(weight,
                                                                                             "InterDisplay-Medium.ttf")
    try:
        return ImageFont.truetype(str(FONTS / name), max(1, int(size)))
    except OSError:
        return B._font(max(1, int(size)), bold=weight != "regular")


def _rgb(colour) -> tuple[int, int, int]:
    return B._rgb(colour) if isinstance(colour, str) else tuple(colour[:3])  # type: ignore[return-value]


def _rounded_mask(w: int, h: int, r: int):
    from PIL import Image, ImageDraw

    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), max(0, r), fill=255)
    return m


def _soft(img, radius: float):
    from PIL import ImageFilter

    return img.filter(ImageFilter.GaussianBlur(max(0.1, radius)))


# ------------------------------------------------------------------ the brand

def logo(size: int = 256):
    """A rounded tile in the brand gradient with a white play mark sliced by a cut: a film, cut."""
    from PIL import Image, ImageChops, ImageDraw

    s = size * 4
    tile = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ramp = Image.linear_gradient("L").rotate(45, expand=True, resample=Image.BILINEAR)
    side = ramp.size[0]
    ramp = ramp.crop(((side - 181) // 2, (side - 181) // 2, (side + 181) // 2, (side + 181) // 2)).resize((s, s))
    a, b = Image.new("RGB", (s, s), B.ACCENT_2), Image.new("RGB", (s, s), B.PINK)
    grad = Image.composite(b, a, ramp)
    mid = Image.new("RGB", (s, s), B.ACCENT)
    centre = Image.new("L", (s, s), 0)
    ImageDraw.Draw(centre).ellipse((-s * 0.2, -s * 0.2, s * 1.2, s * 1.2), fill=120)
    grad = Image.composite(mid, grad, _soft(centre, s * 0.18))
    tile.paste(grad, (0, 0), _rounded_mask(s, s, int(s * 0.24)))
    # a soft shine on the upper half
    shine = Image.linear_gradient("L").resize((s, s)).point(lambda v: max(0, int(44 - v * 0.34)))
    tile.paste(Image.new("RGBA", (s, s), (255, 255, 255, 255)), (0, 0),
               ImageChops.multiply(shine, _rounded_mask(s, s, int(s * 0.24))))
    # the play mark, cut in two along a slanted line; the lower piece slips a little, like a cut in film
    tri = Image.new("L", (s, s), 0)
    ImageDraw.Draw(tri).polygon([(s * 0.355, s * 0.255), (s * 0.355, s * 0.745), (s * 0.775, s * 0.5)], fill=255)
    upper = Image.new("L", (s, s), 0)
    ImageDraw.Draw(upper).polygon([(0, 0), (s, 0), (s, s * 0.40), (0, s * 0.64)], fill=255)
    band = Image.new("L", (s, s), 0)
    ImageDraw.Draw(band).line([(0, s * 0.64), (s, s * 0.40)], fill=255, width=int(s * 0.042))
    top = ImageChops.subtract(ImageChops.multiply(tri, upper), band)
    low = ImageChops.subtract(ImageChops.subtract(tri, upper), band)
    low = ImageChops.offset(low, int(s * 0.030), -int(s * 0.007))   # the lower piece slips along the cut
    mark = ImageChops.lighter(top, low)
    shadow = Image.new("RGBA", (s, s), (90, 10, 30, 0))
    shadow.putalpha(_soft(ImageChops.offset(mark, 0, int(s * 0.02)), s * 0.02).point(lambda v: v * 0.55))
    tile = Image.alpha_composite(tile, shadow)
    white = Image.new("RGBA", (s, s), (255, 255, 255, 0))
    white.putalpha(mark)
    tile = Image.alpha_composite(tile, white)
    return tile.resize((size, size), Image.LANCZOS)


def wordmark(size: int = 17, s: float = 1.0):
    """The name, with its second half in the brand gradient ('Cut' white, 'line' hot)."""
    from PIL import Image, ImageDraw

    f = font(int(size * s * K))
    first, second = _split_name(NAME)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    whole = probe.textlength(NAME, font=f)
    asc, desc = f.getmetrics()
    W, H = int(whole) + 2 * K, int((asc + desc) * 1.04)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((0, 0), first, font=f, fill=B.INK)
    start = int(whole - probe.textlength(second, font=f))
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).text((start, 0), second, font=f, fill=255)
    hot = Image.new("RGB", (W, H))
    hot.paste(art.ramp(max(1, W - start), H, HOT), (start, 0))
    img.paste(hot, (0, 0), m)
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def _split_name(name: str) -> tuple[str, str]:
    """Where the name changes colour: at an inner capital (CutLine), else 'line'/'cut', else half way."""
    for i in range(1, len(name)):
        if name[i].isupper():
            return name[:i], name[i:]
    low = name.lower()
    for tail in ("line", "cut", "reel", "lab"):
        if low.endswith(tail) and len(name) > len(tail):
            return name[:-len(tail)], name[-len(tail):]
    return name[:(len(name) + 1) // 2], name[(len(name) + 1) // 2:]


def save_icon(path: str | Path) -> Path:
    """Windows .ico with every size the shell asks for (used by the build); .icns/.png otherwise."""
    path = Path(path)
    if path.suffix.lower() == ".ico":
        logo(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    else:
        logo(1024).save(path)
    return path


# ------------------------------------------------------------------ small helpers

def cover(img, w: int, h: int):
    """The picture scaled to fill w x h, cropped at the centre (like a cinema screen)."""
    from PIL import Image, ImageOps

    return ImageOps.fit(img.convert("RGB"), (max(1, int(w)), max(1, int(h))), Image.LANCZOS, centering=(0.5, 0.45))


def _cover_kept(img, w: int, h: int):
    """cover(), remembered on the picture itself for each size (the film strip redraws the same moments
    many times while it rolls)."""
    sizes = getattr(img, "_cutline_covers", None)
    if sizes is None:
        try:
            sizes = img._cutline_covers = {}
        except AttributeError:
            return cover(img, w, h)
    if (w, h) not in sizes:
        if len(sizes) > 3:
            sizes.clear()
        sizes[(w, h)] = cover(img, w, h)
    return sizes[(w, h)]


def contain(img, w: int, h: int):
    """The picture scaled to fit inside w x h, keeping its shape."""
    from PIL import Image

    img = img.convert("RGB")
    k = min(w / img.width, h / img.height)
    return img.resize((max(1, int(img.width * k)), max(1, int(img.height * k))), Image.LANCZOS)


def _layer(size, colour, alpha_mask):
    """A layer of one colour (or a picture) seen through a greyscale mask."""
    from PIL import Image

    if isinstance(colour, (str, tuple)):
        img = Image.new("RGBA", size, _rgb(colour) + (255,))
    else:
        img = colour.convert("RGBA")
    img.putalpha(alpha_mask)
    return img


def _ring(W: int, H: int, box, r: int, width: int):
    from PIL import Image, ImageDraw

    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle(box, r, outline=255, width=max(1, width))
    return m


def _fill(W: int, H: int, box, r: int, value: int = 255):
    from PIL import Image, ImageDraw

    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle(box, r, fill=value)
    return m


def _text_size(text: str, f) -> tuple[int, int, int, int]:
    from PIL import Image, ImageDraw

    return ImageDraw.Draw(Image.new("L", (4, 4))).textbbox((0, 0), text, font=f)


def fit_text(text: str, f, width: float) -> str:
    """The text, shortened with an ellipsis if it is wider than `width` pixels in font `f`."""
    if f.getlength(text) <= width:
        return text
    while len(text) > 1 and f.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _profile(n: int, centre: float, sigma: float) -> list[int]:
    return [int(255 * math.exp(-((i - centre) / max(1e-6, sigma)) ** 2)) for i in range(n)]


# ------------------------------------------------------------------ the backdrop

MOODS = {
    "home": {"top": [(0.10, -0.12, 820, B.ACCENT, 0.34), (0.45, -0.20, 700, B.PINK, 0.22),
                     (0.88, -0.12, 860, B.VIOLET, 0.44)],
             "low": [(0.85, 1.15, 700, "#2b6bff", 0.16), (0.10, 1.15, 600, B.PINK, 0.07)],
             "line": (0.72, "#8fb0ff")},
    "work": {"top": [(0.08, -0.14, 820, B.VIOLET, 0.40), (0.50, -0.22, 700, B.ACCENT, 0.18),
                     (0.92, -0.10, 820, "#2b6bff", 0.34)],
             "low": [(0.50, 1.20, 800, B.PINK, 0.07)],
             "line": (0.32, "#a6b8ff")},
    "done": {"top": [(0.10, -0.12, 820, "#12b3a0", 0.30), (0.46, -0.20, 700, B.ACCENT, 0.16),
                     (0.88, -0.12, 860, B.VIOLET, 0.40)],
             "low": [(0.85, 1.15, 700, "#2b6bff", 0.14)],
             "line": (0.64, "#a8ead6")},
}


def _line_light(w: int, h: int, cx: float, cy: float, s: float):
    """A thin anamorphic streak through (cx, cy), and its soft halo, as two greyscale masks."""
    from PIL import Image, ImageChops

    def layer(sx: float, sy: float, strength: float):
        hx, vy = Image.new("L", (w, 1)), Image.new("L", (1, h))
        hx.putdata(_profile(w, cx, sx))
        vy.putdata(_profile(h, cy, sy))
        return ImageChops.multiply(hx.resize((w, h)), vy.resize((w, h))).point(lambda v: int(v * strength))
    return layer(w * 0.30, 1.3 * s, 0.8), layer(w * 0.16, 9 * s, 0.35)


def backdrop(w: int, h: int, s: float = 1.0, mood: str = "home", line_y: float | None = None):
    """The whole window's background: midnight, lit softly from above in the brand colours, with a thin
    line of anamorphic light under the title bar (at line_y), a little dust in the light and film grain.
    mood: home, work or done (the light shifts a little with each screen)."""
    from PIL import Image, ImageChops, ImageDraw

    w, h = max(16, int(w)), max(16, int(h))
    m = MOODS.get(mood, MOODS["home"])
    g = max(s, w / 1180)
    light = art.glow(w, h, NIGHT, [(w * x, h * y, r * g, c, a) for x, y, r, c, a in m["top"]], grain=0)
    img = Image.composite(light, Image.new("RGB", (w, h), NIGHT),
                          art._fade(w, h, [(0, 255), (0.30, 200), (0.75, 40), (1, 0)]))
    img = ImageChops.lighter(img, art.glow(w, h, NIGHT, [(w * x, h * y, r * g, c, a) for x, y, r, c, a in m["low"]],
                                           grain=0))
    # a little dust caught in the light
    rnd = random.Random(11)
    dust = Image.new("L", (w, h), 0)
    dd = ImageDraw.Draw(dust)
    for _ in range(int(46 * w * h / (1180 * 760))):
        x, y = w * (rnd.random() ** 0.55), h * 0.62 * (rnd.random() ** 1.3)
        r = rnd.choice((0.6, 0.8, 1.0, 1.3)) * s
        dd.ellipse((x - r, y - r, x + r, y + r), fill=rnd.randint(22, 70))
    for _ in range(int(5 * w * h / (1180 * 760))):
        x, y, r = w * rnd.uniform(0.45, 1.0), h * rnd.uniform(0.05, 0.5), rnd.uniform(5, 13) * s
        dd.ellipse((x - r, y - r, x + r, y + r), fill=rnd.randint(5, 10))
    img = Image.composite(Image.new("RGB", (w, h), "#ffe9e0"), img, _soft(dust, 0.6 * s))
    lx, colour = m["line"]
    core, halo = _line_light(w, h, w * lx, 52 * s if line_y is None else line_y, s)
    img = Image.composite(Image.new("RGB", (w, h), colour), img, halo)
    img = Image.composite(Image.new("RGB", (w, h), "#eef2ff"), img, core)
    return ImageChops.add(img, Image.effect_noise((w, h), 4).convert("RGB"), 1, -128)


# ------------------------------------------------------------------ type

def eyebrow(text: str, s: float = 1.0, colours=HOT, size: float = 11.5):
    """Small spaced capitals in the brand gradient: the line above a headline."""
    from PIL import Image, ImageDraw

    f = font(round(size * s * K))
    spaced = " ".join(text.upper())
    x0, y0, x1, y1 = _text_size(spaced, f)
    W, H = x1 + 2 * K, y1 + 3 * K
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).text((0, 0), spaced, font=f, fill=255)
    img = _layer((W, H), art.ramp(W, H, colours), m)
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def headline(text: str, size: float, s: float = 1.0, hot: str = "", colour: str = B.INK,
             max_width: float | None = None, weight: str = "medium", colours=HOT):
    """Big display type, one or more lines ('\\n'). The words in `hot` are filled with the brand gradient.
    Shrinks to fit max_width (pixels of the finished picture)."""
    from PIL import Image, ImageDraw

    lines = text.split("\n")
    px = size * s * K
    f = font(round(px), weight)
    if max_width:
        while px > 10 * K and max(f.getlength(t) for t in lines) > max_width * K - 2 * K:
            px *= 0.96
            f = font(round(px), weight)
    asc, desc = f.getmetrics()
    step = int(px * 1.10)
    W = int(max(f.getlength(t) for t in lines)) + 4 * K
    H = step * (len(lines) - 1) + asc + desc + 2 * K
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        y = i * step
        if hot and hot in line:
            before, after = line.split(hot, 1)
            d.text((0, y), before, font=f, fill=colour)
            x = int(f.getlength(before))
            hw = int(f.getlength(hot)) + 2 * K
            m = Image.new("L", (hw, asc + desc + K), 0)
            ImageDraw.Draw(m).text((0, 0), hot, font=f, fill=255)
            img.alpha_composite(_layer(m.size, art.ramp(hw, m.height, colours), m), (x, y))
            d.text((x + int(f.getlength(hot)), y), after, font=f, fill=colour)
        else:
            d.text((0, y), line, font=f, fill=colour)
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


# ------------------------------------------------------------------ little line icons

def glyph(kind: str, size: int, colour: str = "#ffffff"):
    """A small line icon. Kinds: play, folder, timeline, check, pencil, gear, lock, alert, film, drop, music,
    listen, watch, choose, cut, spark, clock, plus, close, min, max, back."""
    from PIL import Image, ImageDraw

    n = max(4, int(size)) * 4
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = _rgb(colour) + (255,)
    t = max(2, round(n / 11))

    def u(v: float) -> int:
        return int(n * v)
    if kind == "play":
        d.polygon([(u(.30), u(.20)), (u(.30), u(.80)), (u(.82), u(.50))], fill=c)
    elif kind == "folder":
        d.rounded_rectangle((u(.08), u(.24), u(.92), u(.84)), u(.08), outline=c, width=t)
        d.rounded_rectangle((u(.08), u(.16), u(.44), u(.30)), u(.05), fill=c)
    elif kind == "timeline":
        for i, (x0, x1) in enumerate(((.08, .46), (.52, .92), (.20, .70))):
            y = u(.24 + i * .22)
            d.rounded_rectangle((u(x0), y, u(x1), y + u(.14)), u(.04), fill=c)
        d.rectangle((u(.60), u(.08), u(.60) + t // 2 + 1, u(.92)), fill=c)
    elif kind == "check":
        d.line([(u(.18), u(.52)), (u(.40), u(.74)), (u(.82), u(.28))], fill=c, width=int(t * 1.4), joint="curve")
    elif kind == "pencil":
        d.polygon([(u(.20), u(.66)), (u(.62), u(.24)), (u(.76), u(.38)), (u(.34), u(.80))], fill=c)
        d.polygon([(u(.20), u(.66)), (u(.34), u(.80)), (u(.14), u(.86))], fill=c)
        d.polygon([(u(.67), u(.19)), (u(.74), u(.12)), (u(.88), u(.26)), (u(.81), u(.33))], fill=c)
    elif kind == "gear":
        cx = cy = n / 2
        for i in range(8):
            a = math.radians(i * 45)
            x, y = cx + math.cos(a) * n * .34, cy + math.sin(a) * n * .34
            d.ellipse((x - n * .085, y - n * .085, x + n * .085, y + n * .085), fill=c)
        d.ellipse((cx - n * .33, cy - n * .33, cx + n * .33, cy + n * .33), fill=c)
        d.ellipse((cx - n * .13, cy - n * .13, cx + n * .13, cy + n * .13), fill=(0, 0, 0, 0))
    elif kind == "lock":
        d.rounded_rectangle((u(.18), u(.44), u(.82), u(.90)), u(.10), fill=c)
        d.arc((u(.30), u(.10), u(.70), u(.62)), 180, 360, fill=c, width=t)
        d.line([(u(.30), u(.36)), (u(.30), u(.46))], fill=c, width=t)
        d.line([(u(.70), u(.36)), (u(.70), u(.46))], fill=c, width=t)
    elif kind == "alert":
        d.ellipse((u(.06), u(.06), u(.94), u(.94)), outline=c, width=t)
        d.rounded_rectangle((u(.46), u(.24), u(.54), u(.58)), u(.04), fill=c)
        d.ellipse((u(.44), u(.66), u(.56), u(.78)), fill=c)
    elif kind == "film":
        d.rounded_rectangle((u(.10), u(.18), u(.90), u(.82)), u(.10), outline=c, width=t)
        d.polygon([(u(.42), u(.36)), (u(.42), u(.64)), (u(.66), u(.50))], fill=c)
    elif kind == "drop":
        d.line([(u(.14), u(.56)), (u(.14), u(.86)), (u(.86), u(.86)), (u(.86), u(.56))], fill=c, width=t, joint="curve")
        d.line([(u(.50), u(.10)), (u(.50), u(.62))], fill=c, width=t)
        d.line([(u(.30), u(.44)), (u(.50), u(.64)), (u(.70), u(.44))], fill=c, width=t, joint="curve")
    elif kind == "music":
        d.ellipse((u(.14), u(.62), u(.42), u(.86)), fill=c)
        d.ellipse((u(.56), u(.52), u(.84), u(.76)), fill=c)
        d.rectangle((u(.36), u(.18), u(.36) + t, u(.74)), fill=c)
        d.rectangle((u(.78), u(.10), u(.78) + t, u(.64)), fill=c)
        d.polygon([(u(.36), u(.18)), (u(.84), u(.08)), (u(.84), u(.22)), (u(.36), u(.32))], fill=c)
    elif kind == "listen":
        for i, hgt in enumerate((.22, .46, .70, .38, .58, .28)):
            x = u(.12 + i * .15)
            d.rounded_rectangle((x, u(.5 - hgt / 2), x + t, u(.5 + hgt / 2)), t // 2, fill=c)
    elif kind == "watch":
        d.chord((u(.04), u(.22), u(.96), u(.98)), 200, 340, outline=c, width=t)
        d.chord((u(.04), u(.02), u(.96), u(.78)), 20, 160, outline=c, width=t)
        d.ellipse((u(.36), u(.36), u(.64), u(.64)), fill=c)
    elif kind == "choose":
        pts = []
        for i in range(10):
            a = math.radians(-90 + i * 36)
            r = n * (.44 if i % 2 == 0 else .19)
            pts.append((n / 2 + math.cos(a) * r, n * .53 + math.sin(a) * r))
        d.polygon(pts, fill=c)
    elif kind == "cut":
        d.ellipse((u(.08), u(.62), u(.38), u(.92)), outline=c, width=t)
        d.ellipse((u(.62), u(.62), u(.92), u(.92)), outline=c, width=t)
        d.line([(u(.32), u(.66)), (u(.74), u(.08))], fill=c, width=t)
        d.line([(u(.68), u(.66)), (u(.26), u(.08))], fill=c, width=t)
    elif kind == "inspect":
        d.ellipse((u(.10), u(.10), u(.66), u(.66)), outline=c, width=t)
        d.line([(u(.58), u(.58)), (u(.88), u(.88))], fill=c, width=int(t * 1.4))
    elif kind == "spark":
        d.polygon([(u(.5), u(.06)), (u(.60), u(.40)), (u(.94), u(.5)), (u(.60), u(.60)), (u(.5), u(.94)),
                   (u(.40), u(.60)), (u(.06), u(.5)), (u(.40), u(.40))], fill=c)
    elif kind == "clock":
        d.ellipse((u(.08), u(.08), u(.92), u(.92)), outline=c, width=t)
        d.line([(u(.5), u(.5)), (u(.5), u(.24))], fill=c, width=t)
        d.line([(u(.5), u(.5)), (u(.70), u(.60))], fill=c, width=t)
    elif kind == "plus":
        d.rounded_rectangle((u(.46), u(.14), u(.54), u(.86)), t // 2, fill=c)
        d.rounded_rectangle((u(.14), u(.46), u(.86), u(.54)), t // 2, fill=c)
    elif kind == "close":
        d.line([(u(.26), u(.26)), (u(.74), u(.74))], fill=c, width=max(2, t * 3 // 4))
        d.line([(u(.26), u(.74)), (u(.74), u(.26))], fill=c, width=max(2, t * 3 // 4))
    elif kind == "min":
        d.line([(u(.26), u(.52)), (u(.74), u(.52))], fill=c, width=max(2, t * 3 // 4))
    elif kind == "max":
        d.rounded_rectangle((u(.28), u(.28), u(.72), u(.72)), u(.05), outline=c, width=max(2, t * 3 // 4))
    elif kind == "back":
        d.line([(u(.62), u(.18)), (u(.30), u(.50)), (u(.62), u(.82))], fill=c, width=t, joint="curve")
    return img.resize((int(size), int(size)), Image.LANCZOS)


# ------------------------------------------------------------------ buttons, chips, fields, panels

def button(w: int, h: int, text: str, s: float = 1.0, state: str = "normal", kind: str = "hot", size: float = 15,
           icon: str | None = None, pad: int | None = None, colours=HOT, radius: float | None = None,
           icon_colour: str | None = None):
    """A button picture, see-through around it. kind: hot (the glowing gradient), glass (quiet frosted) or
    line (just words that light up). state: normal, hover, down or off. The button sits `pad` pixels inside
    the picture so its glow has room. radius: corner roundness (large for a pill); icon_colour tints the icon."""
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance

    pad = round((10 if kind == "hot" else 2) * s) if pad is None else pad
    W, H, p = int(w) * K, int(h) * K, pad * K
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    box = (p, p, W - p - 1, H - p - 1)
    r = int(min((11 if radius is None else radius) * s * K, (H - 2 * p) / 2))
    shape = _fill(W, H, box, r)
    ink = B.INK
    if state == "off":
        img = Image.alpha_composite(img, _layer((W, H), (255, 255, 255), shape.point(lambda v: v * 16 // 255)))
        img = Image.alpha_composite(img, _layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * 34 // 255)))
        ink = DIM
    elif kind == "glass":
        fill = {"hover": 34, "down": 12}.get(state, 20)
        edge = {"hover": 92, "down": 50}.get(state, 54)
        img = Image.alpha_composite(img, _layer((W, H), (255, 255, 255), shape.point(lambda v: v * fill // 255)))
        img = Image.alpha_composite(img, _layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * edge // 255)))
    elif kind == "line":
        ink = B.INK if state in ("hover", "down") else SOFT
        if state == "hover":
            img = Image.alpha_composite(img, _layer((W, H), (255, 255, 255), shape.point(lambda v: v * 14 // 255)))
    else:
        body = art.ramp(W, H, colours)
        if state == "hover":
            body = ImageEnhance.Brightness(body).enhance(1.10)
        elif state == "down":
            body = ImageEnhance.Brightness(body).enhance(0.88)
        halo = Image.new("L", (W, H), 0)
        ImageDraw.Draw(halo).rounded_rectangle((box[0] + p * 0.5, box[1] + p * 0.8, box[2] - p * 0.5, box[3] + p * 0.35),
                                               r, fill={"hover": 210, "down": 90}.get(state, 140))
        img = _layer((W, H), body, _soft(halo, p * 0.45))
        img.alpha_composite(_layer((W, H), body, shape))
        shine = art._fade(W, H, [(0, 0), (p / max(1, H), 64), (0.55, 0), (1, 0)])
        img.alpha_composite(_layer((W, H), (255, 255, 255), ImageChops.multiply(shine, shape)))
        img.alpha_composite(_layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * 40 // 255)))
    d = ImageDraw.Draw(img)
    f = font(round(size * s * K))
    gap = int(8 * s * K) if icon else 0
    isz = int(size * 1.05 * s * K) if icon else 0
    room = W - 2 * p - 20 * s * K
    while f.size > 9 * K and f.getlength(text) + isz + gap > room:
        f = font(f.size - K)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=f)
    total = (x1 - x0) + isz + gap
    sx = (W - total) / 2
    drop = K if state == "down" else 0
    cy = H / 2 + drop
    if icon:
        g = glyph(icon, max(4, isz // 4) * 4, icon_colour or (ink if kind != "hot" else "#ffffff"))
        g = g.resize((isz, isz), Image.LANCZOS)
        img.alpha_composite(g, (int(sx), int(cy - isz / 2)))
    tx = sx + isz + gap - x0
    asc, desc = f.getmetrics()
    ty = cy - (asc + desc) / 2 + (desc * 0.15)
    if kind == "hot" and state != "off":
        d.text((tx, ty + K), text, font=f, fill=(120, 20, 40, 150))
    d.text((tx, ty), text, font=f, fill=ink)
    return img.resize((int(w), int(h)), Image.LANCZOS)


def chip(w: int, h: int, title: str, sub: str, s: float = 1.0, on: bool = True, hover: bool = False,
         pad: int | None = None):
    """A toggle chip (the cuts to make): lit with the brand gradient when on, quiet glass when off."""
    from PIL import Image, ImageDraw

    pad = round(4 * s) if pad is None else pad
    W, H, p = int(w) * K, int(h) * K, pad * K
    box = (p, p, W - p - 1, H - p - 1)
    r = int(12 * s * K)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shape = _fill(W, H, box, r)
    if on:
        glow_ = _soft(_ring(W, H, box, r, int(3 * s * K)), 5 * s * K).point(lambda v: min(255, v * 2) * (140 if hover else 90) // 255)
        img = _layer((W, H), art.ramp(W, H, HOT), glow_)
        img.alpha_composite(_layer((W, H), (255, 96, 70), shape.point(lambda v: v * (40 if hover else 28) // 255)))
        img.alpha_composite(_layer((W, H), art.ramp(W, H, HOT), _ring(W, H, box, r, int(1.6 * s * K))))
    else:
        img.alpha_composite(_layer((W, H), (255, 255, 255), shape.point(lambda v: v * (18 if hover else 9) // 255)))
        img.alpha_composite(_layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * (80 if hover else 46) // 255)))
    d = ImageDraw.Draw(img)
    left = p + int(14 * s * K)
    ft, fs = font(round(14.5 * s * K)), font(round(12 * s * K), "regular")
    dot = int(18 * s * K)
    room = W - left - p - dot - int(22 * s * K)
    d.text((left, p + int(11 * s * K)), fit_text(title, ft, room), font=ft, fill=B.INK if on else SOFT)
    d.text((left, p + int(31 * s * K)), fit_text(sub, fs, room), font=fs, fill="#c9ccd8" if on else DIM)
    cx, cy = W - p - int(14 * s * K) - dot // 2, p + int(20 * s * K)
    if on:
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).ellipse((cx - dot // 2, cy - dot // 2, cx + dot // 2, cy + dot // 2), fill=255)
        img.alpha_composite(_layer((W, H), art.ramp(W, H, HOT), m))
        g = glyph("check", dot // K, "#ffffff").resize((int(dot * 0.78), int(dot * 0.78)), Image.LANCZOS)
        img.alpha_composite(g, (int(cx - g.width / 2), int(cy - g.height / 2)))
    else:
        d.ellipse((cx - dot // 2, cy - dot // 2, cx + dot // 2, cy + dot // 2), outline=(255, 255, 255, 90),
                  width=max(1, int(1.4 * s * K)))
    return img.resize((int(w), int(h)), Image.LANCZOS)


def option(w: int, h: int, title: str, sub: str, s: float = 1.0, on: bool = False, hover: bool = False,
           pad: int | None = None):
    """A choice row with a round marker (the music source): lit when chosen."""
    from PIL import Image, ImageDraw

    pad = round(4 * s) if pad is None else pad
    W, H, p = int(w) * K, int(h) * K, pad * K
    box = (p, p, W - p - 1, H - p - 1)
    r = int(12 * s * K)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shape = _fill(W, H, box, r)
    if on:
        img.alpha_composite(_layer((W, H), (255, 96, 70), shape.point(lambda v: v * (30 if hover else 20) // 255)))
        img.alpha_composite(_layer((W, H), art.ramp(W, H, HOT), _ring(W, H, box, r, int(1.4 * s * K)).point(lambda v: v * 210 // 255)))
    else:
        img.alpha_composite(_layer((W, H), (255, 255, 255), shape.point(lambda v: v * (16 if hover else 7) // 255)))
        img.alpha_composite(_layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * (74 if hover else 40) // 255)))
    d = ImageDraw.Draw(img)
    dot = int(18 * s * K)
    cx, cy = p + int(16 * s * K) + dot // 2, H // 2
    if on:
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).ellipse((cx - dot // 2, cy - dot // 2, cx + dot // 2, cy + dot // 2), fill=255)
        ImageDraw.Draw(m).ellipse((cx - dot // 2 + int(2 * s * K), cy - dot // 2 + int(2 * s * K),
                                   cx + dot // 2 - int(2 * s * K), cy + dot // 2 - int(2 * s * K)), fill=0)
        ImageDraw.Draw(m).ellipse((cx - dot // 5, cy - dot // 5, cx + dot // 5, cy + dot // 5), fill=255)
        img.alpha_composite(_layer((W, H), art.ramp(W, H, HOT), m))
    else:
        d.ellipse((cx - dot // 2, cy - dot // 2, cx + dot // 2, cy + dot // 2), outline=(255, 255, 255, 96),
                  width=max(1, int(1.4 * s * K)))
    left = cx + dot // 2 + int(14 * s * K)
    ft, fs = font(round(14.5 * s * K)), font(round(12 * s * K), "regular")
    room = W - left - p - int(12 * s * K)
    d.text((left, cy - int(19 * s * K)), fit_text(title, ft, room), font=ft, fill=B.INK if on else SOFT)
    d.text((left, cy + int(2 * s * K)), fit_text(sub, fs, room), font=fs, fill="#c9ccd8" if on else DIM)
    return img.resize((int(w), int(h)), Image.LANCZOS)


def field(w: int, h: int, s: float = 1.0, focus: bool = False, pad: int | None = None):
    """A text field's box. Its inside is exactly FIELD, so the typing box placed on it disappears into it."""
    from PIL import Image

    pad = round(4 * s) if pad is None else pad
    W, H, p = int(w) * K, int(h) * K, pad * K
    box = (p, p, W - p - 1, H - p - 1)
    r = int(10 * s * K)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if focus:
        img = _layer((W, H), art.ramp(W, H, HOT), _soft(_ring(W, H, box, r, int(3 * s * K)), 4 * s * K).point(lambda v: min(255, v * 2) // 3))
    img.alpha_composite(_layer((W, H), FIELD, _fill(W, H, box, r)))
    if focus:
        img.alpha_composite(_layer((W, H), art.ramp(W, H, HOT), _ring(W, H, box, r, int(1.4 * s * K))))
    else:
        img.alpha_composite(_layer((W, H), "#2c3044", _ring(W, H, box, r, K)))
    return img.resize((int(w), int(h)), Image.LANCZOS)


def panel(w: int, h: int, s: float = 1.0, r: float = 20, tint=(10, 11, 18), alpha: int = 150):
    """A dark glass panel: the backdrop shows through a little; a fine light edge along its top."""
    from PIL import Image

    W, H = int(w) * K, int(h) * K
    rr = int(r * s * K)
    box = (0, 0, W - 1, H - 1)
    img = _layer((W, H), tint, _fill(W, H, box, rr, alpha))
    img.alpha_composite(_layer((W, H), (255, 255, 255), _ring(W, H, box, rr, K).point(lambda v: v * 26 // 255)))
    top = art._fade(W, H, [(0, 0), (0.15, 80), (0.85, 80), (1, 0)], vertical=False)
    edge = Image.new("L", (W, H), 0)
    edge.paste(top.crop((0, 0, W, K)), (0, 0))
    from PIL import ImageChops
    img.alpha_composite(_layer((W, H), (255, 255, 255), ImageChops.multiply(edge, _fill(W, H, box, rr))))
    return img.resize((int(w), int(h)), Image.LANCZOS)


def hover_back(w: int, h: int, s: float = 1.0, red: bool = False, r: float = 8):
    """What lights up behind a title-bar button under the mouse."""
    W, H = int(w) * K, int(h) * K
    fill = _fill(W, H, (0, 0, W - 1, H - 1), int(r * s * K), 255 if red else 30)
    from PIL import Image
    return _layer((W, H), "#e5484d" if red else (255, 255, 255), fill).resize((int(w), int(h)), Image.LANCZOS)


def toast(w: int, h: int, s: float = 1.0, tone: str = "good"):
    """The small message pill that rises at the foot of the window for a moment."""
    from PIL import Image, ImageDraw

    W, H = int(w) * K, int(h) * K
    box = (0, 0, W - 1, H - 1)
    r = H // 2
    img = _layer((W, H), (17, 18, 28), _fill(W, H, box, r, 238))
    img.alpha_composite(_layer((W, H), (255, 255, 255), _ring(W, H, box, r, K).point(lambda v: v * 46 // 255)))
    colours = {"good": GREEN, "warn": (B.ACCENT_2, B.ACCENT), "info": HOT}.get(tone, HOT)
    dot = int(9 * s * K)
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).ellipse((int(16 * s * K), H // 2 - dot // 2, int(16 * s * K) + dot, H // 2 + dot // 2), fill=255)
    img.alpha_composite(_layer((W, H), art.ramp(W, H, colours), m))
    return img.resize((int(w), int(h)), Image.LANCZOS)


# ------------------------------------------------------------------ the drop area

def _dashes(W: int, H: int, box, r: int, width: int, dash: float, gap: float, phase: float):
    """A dashed rounded outline as a greyscale mask (phase 0-1 walks the dashes round, for marching)."""
    from PIL import Image, ImageDraw

    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    x0, y0, x1, y1 = box
    pts: list[tuple[float, float]] = []
    step = 2.0

    def straight(ax, ay, bx, by):
        k = max(1, int(math.hypot(bx - ax, by - ay) / step))
        pts.extend((ax + (bx - ax) * i / k, ay + (by - ay) * i / k) for i in range(k))

    def corner(cx, cy, a0):
        k = max(2, int(r * math.pi / 2 / step))
        pts.extend((cx + r * math.cos(math.radians(a0 + 90 * i / k)), cy + r * math.sin(math.radians(a0 + 90 * i / k)))
                   for i in range(k))
    straight(x0 + r, y0, x1 - r, y0)
    corner(x1 - r, y0 + r, -90)
    straight(x1, y0 + r, x1, y1 - r)
    corner(x1 - r, y1 - r, 0)
    straight(x1 - r, y1, x0 + r, y1)
    corner(x0 + r, y1 - r, 90)
    straight(x0, y1 - r, x0, y0 + r)
    corner(x0 + r, y0 + r, 180)
    on, off = max(1, int(dash / step)), max(1, int(gap / step))
    period = on + off
    i = -(int(phase * period) % period)
    while i < len(pts):
        seg = pts[max(0, i):i + on + 1]
        if len(seg) > 1:
            d.line(seg, fill=255, width=width)
        i += period
    return m


def drop_zone(w: int, h: int, s: float = 1.0, state: str = "idle", phase: float = 0.0, poster=None,
              radius: float = 18):
    """The big drop area. state: idle (dashed, waiting), hot (lit, marching dashes: the mouse or a dragged
    file is over it), busy (reading the film), full (the film's poster frame fills it) or full-hot."""
    from PIL import Image, ImageEnhance

    k2 = 2   # the dashes are drawn at twice the size, which is plenty for a thin line
    W2, H2 = int(w) * k2, int(h) * k2
    r2 = int(radius * s * k2)
    box2 = (k2, k2, W2 - k2 - 1, H2 - k2 - 1)
    img = Image.new("RGBA", (W2, H2), (0, 0, 0, 0))
    shape = _fill(W2, H2, box2, r2)
    if state.startswith("full") and poster is not None:
        pic = cover(poster, W2, H2)
        if state == "full-hot":
            pic = ImageEnhance.Brightness(pic).enhance(1.08)
        scrim = art._fade(W2, H2, [(0, 70), (0.22, 0), (0.50, 0), (1, 225)])
        pic = Image.composite(Image.new("RGB", (W2, H2), "#05060a"), pic, scrim)
        img = _layer((W2, H2), pic, shape)
        edge = (art.ramp(W2, H2, HOT) if state == "full-hot" else (255, 255, 255))
        ring = _ring(W2, H2, box2, r2, int(1.5 * s * k2))
        img.alpha_composite(_layer((W2, H2), edge, ring if state == "full-hot" else ring.point(lambda v: v * 52 // 255)))
        return img.resize((int(w), int(h)), Image.LANCZOS)
    if state == "hot":
        light = art.glow(W2, H2, "#000000", [(W2 * 0.10, H2 * 1.0, H2 * 2.2, B.ACCENT, 0.55),
                                              (W2 * 0.70, H2 * 1.1, H2 * 1.8, B.PINK, 0.30),
                                              (W2 * 0.95, H2 * -0.1, H2 * 1.4, B.VIOLET, 0.25)], grain=0)
        img = _layer((W2, H2), light, shape.point(lambda v: v * 120 // 255))
        img.alpha_composite(_layer((W2, H2), (255, 255, 255), shape.point(lambda v: v * 8 // 255)))
        dash = _dashes(W2, H2, box2, r2, max(2, int(1.6 * s * k2)), 10 * s * k2, 8 * s * k2, phase)
        img.alpha_composite(_layer((W2, H2), art.ramp(W2, H2, HOT), dash))
    else:
        img.alpha_composite(_layer((W2, H2), (255, 255, 255), shape.point(lambda v: v * (9 if state == "busy" else 7) // 255)))
        if state == "busy":
            img.alpha_composite(_layer((W2, H2), (255, 255, 255), _ring(W2, H2, box2, r2, int(1.5 * s * k2)).point(lambda v: v * 50 // 255)))
        else:
            dash = _dashes(W2, H2, box2, r2, max(2, int(1.5 * s * k2)), 10 * s * k2, 8 * s * k2, phase)
            img.alpha_composite(_layer((W2, H2), (255, 255, 255), dash.point(lambda v: v * 74 // 255)))
    return img.resize((int(w), int(h)), Image.LANCZOS)


def medallion(size: int, s: float = 1.0, kind: str = "drop", lit: bool = False, colours=HOT):
    """A glass disc with a gradient rim and a line icon in it, glowing softly (more when lit)."""
    from PIL import Image, ImageDraw

    n = int(size) * K
    p = int(size * 0.16) * K
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    halo = Image.new("L", (n, n), 0)
    ImageDraw.Draw(halo).ellipse((p * 0.8, p * 1.1, n - p * 0.8, n - p * 0.5), fill=200 if lit else 110)
    img = _layer((n, n), art.ramp(n, n, colours), _soft(halo, p * 0.55))
    disc = Image.new("L", (n, n), 0)
    ImageDraw.Draw(disc).ellipse((p, p, n - p, n - p), fill=255)
    img.alpha_composite(_layer((n, n), "#0d0e16", disc))
    ring = Image.new("L", (n, n), 0)
    ImageDraw.Draw(ring).ellipse((p, p, n - p, n - p), outline=255, width=max(2, int(2 * s * K)))
    img.alpha_composite(_layer((n, n), art.ramp(n, n, colours), ring))
    inner = int((n - 2 * p) * 0.46)
    g = glyph(kind, max(4, inner // K), B.INK).resize((inner, inner), Image.LANCZOS)
    img.alpha_composite(g, ((n - inner) // 2, (n - inner) // 2))
    return img.resize((int(size), int(size)), Image.LANCZOS)


# ------------------------------------------------------------------ the working screen

def stage_medal(kind: str, size: int, state: str = "todo", s: float = 1.0):
    """The round marker of one stage. state: todo (quiet ring), run (glowing gradient), done (green tick)
    or fail (red). The picture has room for the glow around the disc."""
    from PIL import Image, ImageDraw

    n = int(size) * K
    p = int(size * 0.18) * K
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    disc = Image.new("L", (n, n), 0)
    ImageDraw.Draw(disc).ellipse((p, p, n - p, n - p), fill=255)
    inner = int((n - 2 * p) * 0.50)
    kind = {"check": "inspect"}.get(kind, kind)   # the checking stage looks for problems: a magnifier
    if state in ("run", "done"):
        colours = HOT if state == "run" else GREEN
        halo = Image.new("L", (n, n), 0)
        ImageDraw.Draw(halo).ellipse((p * 0.7, p * 0.9, n - p * 0.7, n - p * 0.4), fill=230 if state == "run" else 90)
        img = _layer((n, n), art.ramp(n, n, colours), _soft(halo, p * 0.5))
        img.alpha_composite(_layer((n, n), art.ramp(n, n, colours), disc))
        g = glyph("check" if state == "done" else kind, max(4, inner // K), "#ffffff")
    elif state == "fail":
        img.alpha_composite(_layer((n, n), "#3a1418", disc))
        ring = Image.new("L", (n, n), 0)
        ImageDraw.Draw(ring).ellipse((p, p, n - p, n - p), outline=255, width=max(2, int(1.6 * s * K)))
        img.alpha_composite(_layer((n, n), "#ff6b6b", ring))
        g = glyph("alert", max(4, inner // K), "#ff8a8a")
    else:
        img.alpha_composite(_layer((n, n), (255, 255, 255), disc.point(lambda v: v * 10 // 255)))
        ring = Image.new("L", (n, n), 0)
        ImageDraw.Draw(ring).ellipse((p, p, n - p, n - p), outline=255, width=max(2, int(1.3 * s * K)))
        img.alpha_composite(_layer((n, n), (255, 255, 255), ring.point(lambda v: v * 46 // 255)))
        g = glyph(kind, max(4, inner // K), "#6f748a")
    g = g.resize((inner, inner), Image.LANCZOS)
    img.alpha_composite(g, ((n - inner) // 2, (n - inner) // 2))
    return img.resize((int(size), int(size)), Image.LANCZOS)


def stage_pill(w: int, h: int, s: float = 1.0):
    """The glass highlight behind the stage that is running, with its glowing bar on the left."""
    return art.nav_pill(int(w), int(h), s, strong=True)


def meter(w: int, h: int, part: float):
    """A fine progress line filled with the brand gradient (see-through around it)."""
    return art.filled(int(w), max(2, int(h)), None, part)


def film_strip(w: int, h: int, s: float = 1.0, frames=(), slide: float = 1.0):
    """A strip of film with sprocket holes, filling from the left with the moments the engine picks (the
    newest last). slide 0-1 animates the newest one in: it fades in while the strip has room, and the strip
    rolls one frame to the left once it is full."""
    from PIL import Image, ImageDraw

    W, H = int(w), int(h)
    k = 2
    WW, HH = W * k, H * k
    img = Image.new("RGBA", (WW, HH), (0, 0, 0, 0))
    body = _fill(WW, HH, (0, 0, WW - 1, HH - 1), int(10 * s * k))
    img.alpha_composite(_layer((WW, HH), (6, 7, 11), body.point(lambda v: v * 236 // 255)))
    img.alpha_composite(_layer((WW, HH), (255, 255, 255), _ring(WW, HH, (0, 0, WW - 1, HH - 1), int(10 * s * k), k).point(lambda v: v * 22 // 255)))
    band = int(max(9, 12 * s) * k)
    slot_h = HH - 2 * band
    slot_w = int(slot_h * 16 / 9)
    gap = int(5 * s * k)
    margin = int(8 * s * k)
    pitch = slot_w + gap
    fit = max(1, (WW - 2 * margin + gap) // pitch)
    frames = list(frames)
    rolling = len(frames) > fit
    shown = frames[-(fit + 1):] if rolling else frames
    shift = int((1 - slide) * pitch) if rolling else 0
    strip = Image.new("RGBA", (WW, HH), (0, 0, 0, 0))
    d = ImageDraw.Draw(strip)
    # sprocket holes, rolling with the frames
    hole_w, hole_h, hole_gap = int(7 * s * k), int(5 * s * k), int(15 * s * k)
    start = (shift % hole_gap) - hole_gap
    for x in range(start, WW + hole_gap, hole_gap):
        for y in (band // 2 - hole_h // 2, HH - band // 2 - hole_h // 2):
            d.rounded_rectangle((x, y, x + hole_w, y + hole_h), max(1, int(1.5 * s * k)), fill=(255, 255, 255, 34))
    slot_r = max(1, int(3 * s * k))
    base = margin - (pitch if rolling else 0) + shift
    for i in range(fit + (1 if rolling else 0)):
        x = base + i * pitch
        if x + slot_w < 0 or x > WW:
            continue
        m = _fill(slot_w, slot_h, (0, 0, slot_w - 1, slot_h - 1), slot_r)
        if i < len(shown):
            pic = _cover_kept(shown[i], slot_w, slot_h).convert("RGBA")
            a = m
            if not rolling and i == len(shown) - 1 and slide < 1:
                a = m.point(lambda v: int(v * max(0.0, min(1.0, slide))))
            pic.putalpha(a)
            strip.alpha_composite(pic, (x, band))
        else:
            empty = _layer((slot_w, slot_h), (255, 255, 255), m.point(lambda v: v * 9 // 255))
            strip.alpha_composite(empty, (x, band))
    clip = Image.new("L", (WW, HH), 0)
    clip.paste(body, (0, 0))
    a = strip.getchannel("A")
    from PIL import ImageChops
    strip.putalpha(ImageChops.multiply(a, clip))
    img.alpha_composite(strip)
    # the ends of the strip fade into the dark
    edge = art._fade(WW, HH, [(0, 255), (0.04, 0), (0.96, 0), (1, 255)], vertical=False)
    img.alpha_composite(_layer((WW, HH), (6, 7, 11), ImageChops.multiply(edge, body).point(lambda v: v * 200 // 255)))
    return img.resize((W, H), Image.LANCZOS)


_MONITOR_PARTS: dict = {}


def _monitor_parts(W: int, H: int, s: float, pad: int):
    """The parts of the preview screen that never change for a size (shadow, rounded mask, edge), drawn once."""
    from PIL import Image, ImageDraw

    key = (W, H, round(s, 3), pad)
    if key in _MONITOR_PARTS:
        return _MONITOR_PARTS[key]
    k = 2
    sw, sh = W - 2 * pad, H - 2 * pad
    shadow = Image.new("L", (W * k, H * k), 0)
    ImageDraw.Draw(shadow).rounded_rectangle((pad * k + 6 * s * k, pad * k + 14 * s * k, (W - pad) * k - 6 * s * k,
                                              (H - pad) * k + 4 * s * k), int(16 * s * k), fill=170)
    base = _layer((W * k, H * k), (0, 0, 0), _soft(shadow, pad * k * 0.55)).resize((W, H), Image.LANCZOS)
    mask = _fill(sw * k, sh * k, (0, 0, sw * k - 1, sh * k - 1), int(14 * s * k)).resize((sw, sh), Image.LANCZOS)
    ring = _ring(sw * k, sh * k, (0, 0, sw * k - 1, sh * k - 1), int(14 * s * k), k)
    edge = _layer((sw * k, sh * k), (255, 255, 255), ring.point(lambda v: v * 40 // 255)).resize((sw, sh), Image.LANCZOS)
    if len(_MONITOR_PARTS) > 12:
        _MONITOR_PARTS.clear()
    _MONITOR_PARTS[key] = (base, mask, edge)
    return _MONITOR_PARTS[key]


def monitor(w: int, h: int, s: float = 1.0, frame=None, before=None, t: float = 1.0, pad: int | None = None):
    """The preview screen: the moment just picked, filling a rounded 16:9 screen with a soft shadow.
    `before` and t (0-1) cross-fade from the previous moment. Fast enough to redraw for every step of the fade."""
    from PIL import Image

    pad = round(14 * s) if pad is None else pad
    W, H = int(w), int(h)
    sw, sh = max(1, W - 2 * pad), max(1, H - 2 * pad)
    base, mask, edge = _monitor_parts(W, H, s, pad)
    if frame is not None:
        pic = cover(frame, sw, sh)
        if before is not None and t < 1:
            pic = Image.blend(cover(before, sw, sh), pic, max(0.0, min(1.0, t)))
    else:
        g = art._fade(sw, sh, [(0, 30), (1, 8)])
        pic = Image.merge("RGB", [g.point(lambda v: v // 2), g.point(lambda v: v // 2), g])
    img = base.copy()
    img.alpha_composite(_layer((sw, sh), pic, mask), (pad, pad))
    img.alpha_composite(edge, (pad, pad))
    return img


# ------------------------------------------------------------------ the results

def placeholder(w: int, h: int, s: float = 1.0):
    """A dark frame with a film mark, for when no picture could be taken from a video."""
    from PIL import Image

    img = Image.new("RGB", (int(w), int(h)), "#0c0d14")
    light = art.glow(int(w), int(h), "#0c0d14", [(w * 0.2, h * 0.1, w * 0.9, B.VIOLET, 0.25),
                                                  (w * 0.9, h * 1.0, w * 0.8, B.ACCENT, 0.18)], grain=2)
    img.paste(light)
    g = glyph("film", int(min(w, h) * 0.28), "#5d6278")
    img.paste(g, ((int(w) - g.width) // 2, (int(h) - g.height) // 2), g)
    return img


def tile(w: int, h: int, s: float = 1.0, poster=None, portrait: bool = False, hover: bool = False,
         badge: str = "", tag: str = ""):
    """A result's picture: its poster frame with rounded corners, the length in a pill at the bottom right,
    a small tag (like 9:16) at the top left and a play button when the mouse is over it. A tall (9:16) poster
    sits on a blurred, darkened copy of itself so every tile has the same shape."""
    from PIL import Image, ImageDraw, ImageEnhance

    W, H = int(w), int(h)
    k = 2
    WW, HH = W * k, H * k
    r = int(14 * s * k)
    src = poster if poster is not None else placeholder(W, H, s)
    if portrait:
        back = ImageEnhance.Brightness(_soft(cover(src, WW // 4, HH // 4), 4 * s)).enhance(0.42).resize((WW, HH))
        fg = contain(src, WW, HH - int(20 * s * k))
        sh = Image.new("L", (WW, HH), 0)
        x0, y0 = (WW - fg.width) // 2, (HH - fg.height) // 2
        ImageDraw.Draw(sh).rounded_rectangle((x0 - 4 * k, y0 + 6 * k, x0 + fg.width + 4 * k, y0 + fg.height + 10 * k),
                                             int(10 * s * k), fill=200)
        back = Image.composite(Image.new("RGB", (WW, HH), "#000000"), back, _soft(sh, 10 * s * k))
        fm = _fill(fg.width, fg.height, (0, 0, fg.width - 1, fg.height - 1), int(8 * s * k))
        back.paste(fg, (x0, y0), fm)
        pic = back
    else:
        pic = cover(src, WW, HH)
    if hover:
        pic = ImageEnhance.Brightness(pic).enhance(1.10)
    shape = _fill(WW, HH, (0, 0, WW - 1, HH - 1), r)
    img = _layer((WW, HH), pic, shape)
    ring = _ring(WW, HH, (0, 0, WW - 1, HH - 1), r, int((1.6 if hover else 1) * s * k))
    img.alpha_composite(_layer((WW, HH), art.ramp(WW, HH, HOT) if hover else (255, 255, 255),
                               ring if hover else ring.point(lambda v: v * 44 // 255)))
    d = ImageDraw.Draw(img)
    f = font(round(12 * s * k))
    if badge:
        tw = int(f.getlength(badge))
        bw, bh = tw + int(16 * s * k), int(22 * s * k)
        x1, y1 = WW - int(10 * s * k), HH - int(10 * s * k)
        d.rounded_rectangle((x1 - bw, y1 - bh, x1, y1), bh // 2, fill=(0, 0, 0, 170))
        d.text((x1 - bw + int(8 * s * k), y1 - bh + int(4 * s * k)), badge, font=f, fill=B.INK)
    if tag:
        tw = int(f.getlength(tag))
        bw, bh = tw + int(16 * s * k), int(22 * s * k)
        x0, y0 = int(10 * s * k), int(10 * s * k)
        d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), bh // 2, fill=(255, 255, 255, 40))
        d.text((x0 + int(8 * s * k), y0 + int(4 * s * k)), tag, font=f, fill=B.INK)
    if hover:
        rr = int(30 * s * k)
        cx, cy = WW // 2, HH // 2
        disc = Image.new("L", (WW, HH), 0)
        ImageDraw.Draw(disc).ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=255)
        img.alpha_composite(_layer((WW, HH), (0, 0, 0), _soft(disc, 8 * s * k).point(lambda v: v * 110 // 255)))
        img.alpha_composite(_layer((WW, HH), art.ramp(WW, HH, HOT), disc.point(lambda v: v * 235 // 255)))
        g = glyph("play", int(rr * 0.9 / k) * k, "#ffffff")
        img.alpha_composite(g, (cx - g.width // 2 + int(2 * s * k), cy - g.height // 2))
    return img.resize((W, H), Image.LANCZOS)


# ------------------------------------------------------------------ pop-ups and the opening card

def dialog_back(w: int, h: int, s: float = 1.0, tone: str = "normal"):
    """The background of the app's own pop-ups: deep midnight, a soft glow in one corner, the brand
    hairline along the top and a fine edge."""
    from PIL import ImageDraw

    W, H = int(w), int(h)
    corner = {"good": "#12b3a0", "warn": B.ACCENT, "bad": "#e5484d"}.get(tone, B.VIOLET)
    img = art.glow(W, H, "#0c0d14", [(W * 0.05, -H * 0.15, 420 * s, B.ACCENT if tone == "normal" else corner, 0.22),
                                     (W * 0.98, -H * 0.10, 420 * s, corner, 0.20)], grain=3)
    img.paste(art.ramp(W, max(2, round(2 * s)), HOT + (B.VIOLET,)), (0, 0))
    ImageDraw.Draw(img).rectangle((0, 0, W - 1, H - 1), outline="#2c2f42")
    return img.convert("RGB")


def splash(w: int, h: int, version: str = "", s: float = 1.0):
    """The opening card: the logo in a pool of light, the name and what it does."""
    from PIL import Image, ImageDraw

    W, H = int(w), int(h)
    img = backdrop(W, H, s, "home", line_y=H * 0.70).convert("RGBA")
    size = round(92 * s)
    mark = logo(size)
    lx, ly = (W - size) // 2, round(H * 0.15)
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(halo).rounded_rectangle((lx, ly + round(14 * s), lx + size, ly + size + round(14 * s)),
                                           round(size * 0.24), fill=_rgb(B.ACCENT) + (150,))
    img = Image.alpha_composite(img, _soft(halo, 22 * s))
    img.alpha_composite(mark, (lx, ly))
    name = wordmark(44, s)
    img.alpha_composite(name, ((W - name.width) // 2, ly + size + round(22 * s)))
    d = ImageDraw.Draw(img)
    f = font(round(14 * s), "regular")
    line = "Teaser   ·   Trailer   ·   Phone cut   ·   Timeline"
    d.text(((W - f.getlength(line)) / 2, ly + size + round(22 * s) + name.height + round(12 * s)), line, font=f,
           fill="#c3c6d4")
    if version:
        d.text((round(28 * s), H - round(30 * s)), f"Version {version}", font=font(round(11 * s), "regular"),
               fill="#8a8fa3")
    img = img.convert("RGB")
    ImageDraw.Draw(img).rectangle((0, 0, W - 1, H - 1), outline="#2c2f42")
    return img


if __name__ == "__main__":   # python -m toolkit.trailer.look icon <file.ico>
    import sys

    if len(sys.argv) >= 3 and sys.argv[1] == "icon":
        print(save_icon(sys.argv[2]))
    else:
        print(NAME)
