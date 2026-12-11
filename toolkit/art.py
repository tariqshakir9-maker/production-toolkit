"""Pictures the app draws for itself with Pillow: glows, buttons, icons, the opening splash.

Nothing here is a shipped image file; everything is drawn at the size the window needs (so it stays
sharp on high-resolution screens) and returned as a Pillow image for the window to show.
"""
from __future__ import annotations

from . import brand as B

HOT = (B.ACCENT_2, B.ACCENT, B.PINK)  # the brand gradient: amber, orange, hot pink
K = 3  # things are drawn this many times too big, then shrunk, for smooth edges


def ramp(w: int, h: int, colours=HOT, vertical: bool = False):
    """A smooth gradient through the colours, left to right (or top to bottom)."""
    from PIL import Image

    strip = Image.new("RGB", (len(colours), 1))
    strip.putdata([B._rgb(c) for c in colours])
    if vertical:
        strip = strip.rotate(-90, expand=True)
    return strip.resize((max(1, w), max(1, h)), Image.BILINEAR)


def glow(w: int, h: int, base: str, spots, grain: int = 3):
    """A dark surface with soft pools of coloured light.

    spots: (centre x, centre y, radius, colour, strength 0-1), in pixels of the finished picture.
    A little film grain keeps the soft light from showing bands.
    """
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    k = 6  # light is soft, so it is painted small and enlarged
    sw, sh = max(8, w // k), max(8, h // k)
    img = Image.new("RGB", (sw, sh), base)
    for cx, cy, r, colour, strength in spots:
        m = Image.new("L", (sw, sh), 0)
        ImageDraw.Draw(m).ellipse(((cx - r * 0.55) / k, (cy - r * 0.55) / k, (cx + r * 0.55) / k,
                                   (cy + r * 0.55) / k), fill=int(255 * strength))
        m = m.filter(ImageFilter.GaussianBlur(max(1.0, r * 0.42 / k)))
        img = Image.composite(Image.new("RGB", (sw, sh), colour), img, m)
    img = img.resize((w, h), Image.BICUBIC)
    if grain:
        noise = Image.effect_noise((w, h), grain).convert("RGB")
        img = ImageChops.add(img, noise, 1, -128)
    return img


def _fade(w: int, h: int, stops, vertical: bool = True):
    """A greyscale mask that goes through (position 0-1, value 0-255) stops."""
    from PIL import Image

    n = h if vertical else w
    line = []
    for i in range(n):
        t = i / max(1, n - 1)
        for (p0, v0), (p1, v1) in zip(stops, stops[1:]):
            if p0 <= t <= p1:
                u = (t - p0) / max(1e-6, p1 - p0)
                u = u * u * (3 - 2 * u)  # ease, so the fade has no visible start or end
                line.append(int(v0 + (v1 - v0) * u))
                break
        else:
            line.append(stops[-1][1])
    m = Image.new("L", (1, n) if vertical else (n, 1))
    m.putdata(line)
    return m.resize((w, h))


def rail(w: int, h: int, s: float = 1.0):
    """The navigation rail: warm light behind the logo, cool light at the foot."""
    return glow(w, h, B.SIDEBAR, [
        (w * 0.10, 10 * s, 250 * s, B.ACCENT, 0.34),
        (w * 0.95, 130 * s, 200 * s, B.PINK, 0.12),
        (w * 0.9, h - 20 * s, 300 * s, B.VIOLET, 0.30),
        (w * 0.05, h - 110 * s, 190 * s, "#2b6bff", 0.12)])


def hero(w: int, h: int, s: float = 1.0, clear_right: int = 0):
    """The band of light behind the page title. It melts into the window colour at the bottom,
    and (clear_right) leaves the top right plain for the window's own buttons."""
    from PIL import Image, ImageChops

    light = glow(w, h, B.BG, [
        (w * 0.08, -40 * s, 480 * s, B.ACCENT, 0.44),
        (w * 0.40, -70 * s, 520 * s, B.PINK, 0.28),
        (w * 0.74, -60 * s, 560 * s, B.VIOLET, 0.36)])
    mask = _fade(w, h, [(0, 255), (0.25, 215), (1, 0)])
    if clear_right:
        side = _fade(w, h, [(0, 255), (max(0.0, 1 - 2.2 * clear_right / w), 255),
                            (max(0.01, 1 - clear_right / w), 0), (1, 0)], vertical=False)
        mask = ImageChops.multiply(mask, side)
    img = Image.composite(light, Image.new("RGB", (w, h), B.BG), mask)
    # a hairline of the brand gradient along the very top edge
    line_h = max(2, round(2 * s))
    line = ramp(w, line_h, HOT + (B.VIOLET,))
    edge = _fade(w, line_h, [(0, 255), (0.55, 255), (max(0.56, 1 - clear_right / w), 0), (1, 0)], vertical=False)
    img.paste(line, (0, 0), edge)
    return img


def button(w: int, h: int, text: str, bg: str | None, state: str = "normal", pad: int = 10, s: float = 1.0,
           size: int = 15, colours=HOT, glass: bool = False):
    """A glowing gradient button on the colour `bg` (see-through around it when bg is None).
    The button itself sits `pad` pixels inside the picture, so its glow has room.
    state: normal, hover, down or off. glass: the quiet second button (frosted, no colour)."""
    from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

    W, H, p = w * K, h * K, pad * K
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    box = (p, p, W - p, H - p)
    r = int(min(12 * s * K, (H - 2 * p) / 2))
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle(box, r, fill=255)
    if state == "off":
        ImageDraw.Draw(img).rounded_rectangle(box, r, fill=B.CARD_EDGE)
        ink = B.MUTE
    elif glass:
        ImageDraw.Draw(img).rounded_rectangle(box, r, fill=(255, 255, 255, 46 if state == "hover" else 22),
                                              outline=(255, 255, 255, 90 if state == "hover" else 56), width=K)
        ink = "#ffffff"
    else:
        body = ramp(W, H, colours)
        if state == "hover":
            body = ImageEnhance.Brightness(body).enhance(1.12)
        elif state == "down":
            body = ImageEnhance.Brightness(body).enhance(0.88)
        body = body.convert("RGBA")
        halo = Image.new("L", (W, H), 0)
        ImageDraw.Draw(halo).rounded_rectangle((box[0] + p * 0.6, box[1] + p * 0.9, box[2] - p * 0.6, box[3] + p * 0.3),
                                               r, fill={"hover": 235, "down": 110}.get(state, 165))
        img = body.copy()
        img.putalpha(halo.filter(ImageFilter.GaussianBlur(p * 0.42)))
        img.paste(body, (0, 0), m)
        # a soft shine on the top half
        shine = _fade(W, H, [(0, 0), (p / H, 70), (0.5, 0), (1, 0)])
        img.paste(Image.new("RGBA", (W, H), "#ffffff"), (0, 0), ImageChops.multiply(shine, m))
        ink = "#ffffff"
    d = ImageDraw.Draw(img)
    font = B._font(int(size * s * K), bold=True)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
    while x1 - x0 > W - 2 * p - 16 * K and font.size > 8 * K:  # long labels shrink to fit
        font = B._font(font.size - K, bold=True)
        x0, y0, x1, y1 = d.textbbox((0, 0), text, font=font)
    ty = (H - (y1 - y0)) / 2 - y0 + (K if state == "down" else 0)
    if state != "off" and not glass:
        d.text(((W - (x1 - x0)) / 2 - x0, ty + K), text, font=font, fill=(120, 20, 30))  # a soft drop shadow
    d.text(((W - (x1 - x0)) / 2 - x0, ty), text, font=font, fill=ink)
    if bg:
        img = Image.alpha_composite(Image.new("RGBA", (W, H), bg), img).convert("RGB")
    return img.resize((w, h), Image.LANCZOS)


def icon(kind: str, size: int, colour: str = "#ffffff"):
    """A small line icon: subtitles, scripts, settings, film, page, check, spark."""
    from PIL import Image, ImageDraw

    n = size * 4
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = B._rgb(colour) + (255,)
    t = max(2, n // 11)  # line thickness

    def u(v: float) -> int:
        return int(n * v)
    if kind == "subtitles":
        d.rounded_rectangle((u(.08), u(.16), u(.92), u(.84)), u(.14), outline=c, width=t)
        d.rounded_rectangle((u(.24), u(.52), u(.60), u(.52) + t), t // 2, fill=c)
        d.rounded_rectangle((u(.66), u(.52), u(.76), u(.52) + t), t // 2, fill=c)
        d.rounded_rectangle((u(.24), u(.66), u(.38), u(.66) + t), t // 2, fill=c)
        d.rounded_rectangle((u(.44), u(.66), u(.76), u(.66) + t), t // 2, fill=c)
    elif kind in ("scripts", "page"):
        d.rounded_rectangle((u(.18), u(.08), u(.82), u(.92)), u(.10), outline=c, width=t)
        for i, wd in enumerate((.36, .36, .22)):
            y = u(.32 + i * .16)
            d.rounded_rectangle((u(.32), y, u(.32 + wd), y + t), t // 2, fill=c)
    elif kind == "settings":
        for i, knob in enumerate((.66, .34, .58)):
            y = u(.24 + i * .26)
            d.rounded_rectangle((u(.10), y - t // 2, u(.90), y + t // 2), t // 2, fill=c)
            r = u(.105)
            d.ellipse((u(knob) - r, y - r, u(knob) + r, y + r), fill=c)
            d.ellipse((u(knob) - r + t, y - r + t, u(knob) + r - t, y + r - t), fill=(0, 0, 0, 0))
    elif kind == "film":
        d.rounded_rectangle((u(.08), u(.18), u(.92), u(.82)), u(.12), outline=c, width=t)
        d.polygon([(u(.41), u(.36)), (u(.41), u(.64)), (u(.65), u(.50))], fill=c)
    elif kind == "check":
        d.line([(u(.22), u(.52)), (u(.42), u(.72)), (u(.78), u(.30))], fill=c, width=int(t * 1.5), joint="curve")
    elif kind == "spark":
        d.polygon([(u(.5), u(.08)), (u(.60), u(.40)), (u(.92), u(.5)), (u(.60), u(.60)), (u(.5), u(.92)),
                   (u(.40), u(.60)), (u(.08), u(.5)), (u(.40), u(.40))], fill=c)
    return img.resize((size, size), Image.LANCZOS)


def badge(kind: str, size: int, colours=HOT, pad: int = 8):
    """A round gradient medallion with an icon in it and a soft glow (see-through around it)."""
    from PIL import Image, ImageDraw, ImageFilter

    n, p = size * K, pad * K
    body = ramp(n, n, colours).convert("RGBA")
    halo = Image.new("L", (n, n), 0)
    ImageDraw.Draw(halo).ellipse((p * 1.1, p * 1.5, n - p * 1.1, n - p * 0.6), fill=150)
    img = body.copy()
    img.putalpha(halo.filter(ImageFilter.GaussianBlur(p * 0.5)))
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).ellipse((p, p, n - p, n - p), fill=255)
    img.paste(body, (0, 0), m)
    inner = int((n - 2 * p) * 0.54)
    pic = icon(kind, inner)
    img.alpha_composite(pic, ((n - inner) // 2, (n - inner) // 2))
    return img.resize((size, size), Image.LANCZOS)


def nav_pill(w: int, h: int, s: float = 1.0, strong: bool = True):
    """The glass highlight behind a rail item (strong: the chosen one, with its glowing bar)."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    W, H = w * K, h * K
    r = int(10 * s * K)
    shape = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, W - 1, H - 1), r, fill=255)
    alpha = ImageChops.multiply(shape, _fade(W, H, [(0, 46 if strong else 20), (1, 14 if strong else 10)], vertical=False))
    img = Image.new("RGBA", (W, H), (255, 255, 255, 0))
    img.putalpha(alpha)
    if strong:
        edge = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(edge).rounded_rectangle((0, 0, W - 1, H - 1), r, outline=(255, 255, 255, 34), width=K)
        img = Image.alpha_composite(img, edge)
        bar = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        bw = int(4 * s * K)
        grad = ramp(bw, H - 2 * r, HOT, vertical=True).convert("RGBA")
        soft = Image.new("L", (W, H), 0)
        ImageDraw.Draw(soft).rounded_rectangle((0, r, bw * 3, H - r), bw, fill=150)
        halo = Image.new("RGBA", (W, H), B._rgb(B.ACCENT) + (0,))
        halo.putalpha(ImageChops.multiply(soft.filter(ImageFilter.GaussianBlur(bw * 1.6)), shape))
        img = Image.alpha_composite(img, halo)
        m = Image.new("L", (bw, H - 2 * r), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, bw - 1, H - 2 * r - 1), bw // 2, fill=255)
        bar.paste(grad, (0, r), m)
        img = Image.alpha_composite(img, bar)
    return img.resize((w, h), Image.LANCZOS)


def wordmark(s: float = 1.0, size: int = 17, bg: str | None = None, one_line: bool = False):
    """'Production' in white and 'Toolkit' in the brand gradient (two lines, or one)."""
    from PIL import Image, ImageDraw

    font = B._font(int(size * s * K), bold=True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    a = probe.textbbox((0, 0), "Production", font=font)
    b = probe.textbbox((0, 0), "Toolkit", font=font)
    asc, desc = font.getmetrics()
    line = int((asc + desc) * 1.02)
    gap = int(font.size * 0.28)
    if one_line:
        W, H = a[2] + gap + b[2] + 4, line
        at = (a[2] + gap, 0)
    else:
        W, H = max(a[2], b[2]) + 4, line * 2
        at = (0, line)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((0, 0), "Production", font=font, fill=B.INK)
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).text(at, "Toolkit", font=font, fill=255)
    hot = Image.new("RGB", (W, H))
    hot.paste(ramp(b[2] + 4, H, (B.ACCENT_2, B.ACCENT, B.PINK)), (at[0], 0))
    img.paste(hot, (0, 0), m)
    if bg:
        flat = Image.new("RGBA", (W, H), bg)
        img = Image.alpha_composite(flat, img)
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def dashed_box(w: int, h: int, bg: str, colour: str, s: float = 1.0, phase: float = 0, fill: str | None = None,
               lit: bool = False, solid: bool = False):
    """A rounded drop area: a dashed outline (solid once a file is in), optionally lit from inside."""
    import math

    from PIL import Image, ImageDraw

    k = 2
    W, H = w * k, h * k
    img = Image.new("RGB", (W, H), bg)
    r = int(14 * s * k)
    inset = int(2 * k)
    box = (inset, inset, W - inset - 1, H - inset - 1)
    if lit:
        light = glow(W, H, fill or bg, [(W * 0.04, H * 0.5, H * 2.4, B.ACCENT, 0.34),
                                        (W * 0.30, H * 1.0, H * 2.0, B.PINK, 0.16)], grain=0)
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).rounded_rectangle(box, r, fill=255)
        img.paste(light, (0, 0), m)
    elif fill:
        ImageDraw.Draw(img).rounded_rectangle(box, r, fill=fill)
    d = ImageDraw.Draw(img)
    width = max(2, int(1.5 * s * k))
    if solid:
        d.rounded_rectangle(box, r, outline=colour, width=width)
        return img.resize((w, h), Image.LANCZOS)
    # walk the outline and paint every other stretch
    x0, y0, x1, y1 = box
    pts: list[tuple[float, float]] = []
    step = 2.0

    def straight(ax, ay, bx, by):
        n = max(1, int(math.hypot(bx - ax, by - ay) / step))
        pts.extend((ax + (bx - ax) * i / n, ay + (by - ay) * i / n) for i in range(n))

    def corner(cx, cy, a0):
        n = max(2, int(r * math.pi / 2 / step))
        pts.extend((cx + r * math.cos(math.radians(a0 + 90 * i / n)), cy + r * math.sin(math.radians(a0 + 90 * i / n)))
                   for i in range(n))
    straight(x0 + r, y0, x1 - r, y0)
    corner(x1 - r, y0 + r, -90)
    straight(x1, y0 + r, x1, y1 - r)
    corner(x1 - r, y1 - r, 0)
    straight(x1 - r, y1, x0 + r, y1)
    corner(x0 + r, y1 - r, 90)
    straight(x0, y1 - r, x0, y0 + r)
    corner(x0 + r, y0 + r, 180)
    dash, gap = int(9 * s * k / step), int(7 * s * k / step)
    period = dash + gap
    start = int(phase * period) % period
    i = -start
    while i < len(pts):
        seg = pts[max(0, i):i + dash + 1]
        if len(seg) > 1:
            d.line(seg, fill=colour, width=width)
        i += period
    return img.resize((w, h), Image.LANCZOS)


def track(w: int, h: int, bg: str | None):
    """The empty groove of the progress line (see-through around it when bg is None)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (w * K, h * K), bg or (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle((0, 0, w * K - 1, h * K - 1), h * K // 2,
                                          fill=B.CARD_EDGE if bg else (255, 255, 255, 46))
    return img.resize((w, h), Image.LANCZOS)


def comet(w: int, h: int):
    """The bright streak that runs along the progress line: a fading tail and a hot head."""
    from PIL import Image, ImageChops, ImageDraw

    body = ramp(w * K, h * K, (B.ACCENT_2, B.ACCENT, B.PINK)).convert("RGBA")
    shape = Image.new("L", (w * K, h * K), 0)
    ImageDraw.Draw(shape).rounded_rectangle((0, 0, w * K - 1, h * K - 1), h * K // 2, fill=255)
    body.putalpha(ImageChops.multiply(shape, _fade(w * K, h * K, [(0, 0), (0.85, 255), (1, 255)], vertical=False)))
    return body.resize((w, h), Image.LANCZOS)


def filled(w: int, h: int, bg: str | None, part: float):
    """A progress line filled to `part` (0-1) with the brand gradient."""
    from PIL import Image, ImageDraw

    img = track(w, h, bg)
    n = int(w * max(0.0, min(1.0, part)))
    if n >= h:
        m = Image.new("L", (n * K, h * K), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, n * K - 1, h * K - 1), h * K // 2, fill=255)
        img.paste(ramp(w, h).crop((0, 0, n, h)), (0, 0), m.resize((n, h), Image.LANCZOS))
    return img


def splash(w: int, h: int, version: str, s: float = 1.0):
    """The opening card: the logo in a pool of light, the name, what the app does."""
    from PIL import Image, ImageDraw, ImageFilter

    img = glow(w, h, "#07080d", [
        (w * 0.02, h * 1.02, 440 * s, B.ACCENT, 0.62),
        (w * 0.42, h * 1.22, 380 * s, B.PINK, 0.46),
        (w * 1.00, h * -0.05, 460 * s, B.VIOLET, 0.60),
        (w * 0.50, h * 0.30, 260 * s, B.ACCENT, 0.26)], grain=3).convert("RGBA")
    # faint film perforations down both edges
    holes = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(holes)
    hw, hh, gap = round(9 * s), round(13 * s), round(26 * s)
    for y in range(round(14 * s), h, gap):
        for x in (round(14 * s), w - round(14 * s) - hw):
            hd.rounded_rectangle((x, y, x + hw, y + hh), round(2 * s), fill=(255, 255, 255, 20))
    img = Image.alpha_composite(img, holes)
    size = round(96 * s)
    mark = B.logo(size)
    lx, ly = (w - size) // 2, round(h * 0.17)
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((lx, ly + round(14 * s), lx + size, ly + size + round(14 * s)),
                                             round(size * 0.22), fill=B._rgb(B.ACCENT) + (150,))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(22 * s)))
    img.paste(mark, (lx, ly), mark)
    name = wordmark(s, size=34, one_line=True)
    img.paste(name, ((w - name.width) // 2, ly + size + round(26 * s)), name)
    d = ImageDraw.Draw(img)
    small = B._font(round(13 * s), bold=False)
    line = "Subtitles   ·   Breakdowns   ·   Schedules   ·   Coverage"
    tw = d.textlength(line, font=small)
    d.text(((w - tw) / 2, ly + size + round(26 * s) + name.height + round(12 * s)), line, font=small, fill="#c3c6d4")
    tiny = B._font(round(11 * s), bold=False)
    d.text((round(36 * s), h - round(30 * s)), f"Version {version}", font=tiny, fill="#8a8fa3")
    img = img.convert("RGB")
    ImageDraw.Draw(img).rectangle((0, 0, w - 1, h - 1), outline="#2c2f42")
    return img


def wave(w: int, h: int, phase: float, s: float = 1.0, bars: int = 44):
    """A sound wave of rounded bars in the brand gradient (see-through around it). phase 0-1 loops."""
    import math

    from PIL import Image, ImageDraw

    W, H = w * K, h * K
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    pitch = W / bars
    bw = pitch * 0.52
    t = phase * 2 * math.pi
    for i in range(bars):
        u = i / (bars - 1)
        v = (0.50 + 0.26 * math.sin(u * 9.0 - t) + 0.16 * math.sin(u * 21.0 + 2 * t) + 0.08 * math.sin(u * 37.0 - 3 * t))
        edge = math.sin(math.pi * u) ** 0.6  # quieter towards both ends
        tall = max(bw, H * max(0.06, min(1.0, v)) * (0.25 + 0.75 * edge))
        x = i * pitch + (pitch - bw) / 2
        d.rounded_rectangle((x, (H - tall) / 2, x + bw, (H + tall) / 2), bw / 2, fill=int(255 * (0.35 + 0.65 * edge)))
    img = ramp(W, H, HOT + (B.VIOLET,)).convert("RGBA")
    img.putalpha(m)
    return img.resize((w, h), Image.LANCZOS)
