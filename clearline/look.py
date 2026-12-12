"""Clearline's own pictures: the mark, the name, the opening card, rail icons and the small drawn controls.

Built on Scriptline's drawing code (toolkit/art.py and toolkit/brand.py), so the two apps are one family:
the same midnight surfaces and amber, orange and pink light. Clearline adds a cool cyan and violet glow
(the colour of a clean, sharp picture) so it is easy to tell the two apart in the Dock or the taskbar.
Everything is drawn with Pillow at the size the window needs; nothing here is a shipped image file.
"""
from __future__ import annotations

from pathlib import Path

from toolkit import art
from toolkit import brand as B

CYAN = "#3ad8ff"      # Clearline's cool light: clean picture
ICE = "#b9f3ff"       # the bright core of the sweep line
COOL = (B.VIOLET, "#4b7bff", CYAN)        # cool gradient: violet, blue, cyan
MARK = (B.VIOLET, B.PINK, B.ACCENT, B.ACCENT_2)  # the logo tile: violet into the family's hot colours
GOOD2 = ("#3ecf8e", "#12b3a0")
K = art.K


def _rgb(h: str) -> tuple[int, int, int]:
    return B._rgb(h)


def _diagonal(s: int, colours) -> "object":
    """A square gradient running from the top left corner to the bottom right one."""
    from PIL import Image

    ramp = Image.linear_gradient("L").rotate(45, expand=True, resample=Image.BILINEAR)
    w = ramp.size[0]
    ramp = ramp.crop(((w - 181) // 2, (w - 181) // 2, (w + 181) // 2, (w + 181) // 2)).resize((s, s))
    strip = art.ramp(256, 1, colours)
    lut = [strip.getpixel((i, 0)) for i in range(256)]
    return Image.merge("RGB", [ramp.point([c[i] for c in lut]) for i in range(3)])


def logo(size: int = 256):
    """Clearline's mark: a gradient tile holding a picture frame. Its lower left half is coarse pixels,
    its upper right half is the same picture sharp and clean, and a bright sweep line divides them."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    s = size * 4
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    tile = _diagonal(s, MARK)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.23), fill=255)
    img.paste(tile, (0, 0), mask)
    # a soft sheen over the top of the tile
    sheen = art._fade(s, s, [(0, 70), (0.45, 0), (1, 0)])
    img.paste(Image.new("RGBA", (s, s), (255, 255, 255, 255)), (0, 0), ImageChops.multiply(sheen, mask))
    # the dark picture frame
    m = int(s * 0.17)
    fx0, fy0, fx1, fy1 = m, m, s - m, s - m
    d = ImageDraw.Draw(img)
    dark = _rgb("#0b0c14") + (255,)
    d.rounded_rectangle((fx0, fy0, fx1, fy1), radius=int(s * 0.10), fill=dark)
    fw = fx1 - fx0
    # the picture: a sun over two hills, drawn once sharp ...
    pic = Image.new("RGBA", (fw, fw), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pic)
    sky = art.ramp(fw, fw, ("#1d1f3a", "#2b2350", "#4a2a5c"), vertical=True).convert("RGBA")
    pic.paste(sky, (0, 0))
    r = int(fw * 0.15)
    cx, cy = int(fw * 0.64), int(fw * 0.36)
    sun_glow = Image.new("L", (fw, fw), 0)
    ImageDraw.Draw(sun_glow).ellipse((cx - r * 2.2, cy - r * 2.2, cx + r * 2.2, cy + r * 2.2), fill=150)
    pic.paste(Image.new("RGBA", (fw, fw), _rgb(B.ACCENT_2) + (255,)), (0, 0),
              sun_glow.filter(ImageFilter.GaussianBlur(r * 0.9)))
    pd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=_rgb("#ffd37a") + (255,))
    pd.polygon([(0, fw * 0.78), (fw * 0.30, fw * 0.52), (fw * 0.62, fw * 0.80), (fw, fw * 0.62), (fw, fw), (0, fw)],
               fill=_rgb("#7a4dff") + (255,))
    pd.polygon([(0, fw * 0.92), (fw * 0.42, fw * 0.66), (fw, fw * 0.90), (fw, fw), (0, fw)],
               fill=_rgb("#ff2e7e") + (255,))
    # ... and once coarse (blocky, as a small old picture would be)
    coarse = pic.resize((12, 12), Image.BOX).resize((fw, fw), Image.NEAREST)
    coarse = Image.blend(coarse, Image.new("RGBA", (fw, fw), (20, 20, 30, 255)), 0.22)
    # the diagonal split: lower left coarse, upper right sharp
    split = Image.new("L", (fw, fw), 0)
    ImageDraw.Draw(split).polygon([(0, 0), (fw * 0.30, 0), (fw * 0.70, fw), (0, fw)], fill=255)
    pic = Image.composite(coarse, pic, split)
    fm = Image.new("L", (fw, fw), 0)
    ImageDraw.Draw(fm).rounded_rectangle((0, 0, fw - 1, fw - 1), radius=int(s * 0.085), fill=255)
    inset = int(s * 0.018)
    pic = pic.resize((fw - 2 * inset, fw - 2 * inset), Image.LANCZOS)
    fm = fm.resize(pic.size, Image.LANCZOS)
    img.paste(pic, (fx0 + inset, fy0 + inset), fm)
    # the sweep line, with its glow, along the split
    line = Image.new("L", (s, s), 0)
    a0 = (fx0 + inset + (fw - 2 * inset) * 0.30 - s * 0.012, fy0 - s * 0.03)
    a1 = (fx0 + inset + (fw - 2 * inset) * 0.70 + s * 0.012, fy1 + s * 0.03)
    ImageDraw.Draw(line).line([a0, a1], fill=255, width=int(s * 0.05))
    halo = Image.new("RGBA", (s, s), _rgb(CYAN) + (0,))
    halo.putalpha(line.filter(ImageFilter.GaussianBlur(s * 0.035)).point(lambda v: min(255, int(v * 1.6))))
    img = Image.alpha_composite(img, halo)
    core = Image.new("L", (s, s), 0)
    ImageDraw.Draw(core).line([a0, a1], fill=255, width=int(s * 0.016))
    img.paste(Image.new("RGBA", (s, s), _rgb(ICE) + (255,)), (0, 0), core)
    # keep everything inside the tile's rounded shape
    img.putalpha(ImageChops.multiply(img.getchannel("A"), mask))
    return img.resize((size, size), Image.LANCZOS)


def save_icon(path: str | Path) -> Path:
    """Windows .ico with every size the shell asks for, or a Mac .icns (inside the Dock's usual margin)."""
    from PIL import Image

    path = Path(path)
    if path.suffix.lower() == ".icns":
        canvas = Image.new("RGBA", (1024, 1024), (0, 0, 0, 0))
        mark = logo(824).convert("RGBA")
        canvas.paste(mark, (100, 100), mark)
        canvas.save(path)
        return path
    if path.suffix.lower() == ".png":
        logo(512).save(path)
        return path
    logo(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


def wordmark(s: float = 1.0, size: int = 17, bg: str | None = None):
    """The name: 'Clear' in white and 'line' in light running from the family's pink into cool cyan."""
    from PIL import Image, ImageDraw

    font = B._font(int(size * s * K), bold=True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    whole = probe.textlength("Clearline", font=font)
    asc, desc = font.getmetrics()
    W, H = int(whole) + 4, int((asc + desc) * 1.02)
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((0, 0), "Clear", font=font, fill=B.INK)
    start = int(whole - probe.textlength("line", font=font))
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).text((start, 0), "line", font=font, fill=255)
    hot = Image.new("RGB", (W, H))
    hot.paste(art.ramp(W - start, H, (B.PINK, B.VIOLET, CYAN)), (start, 0))
    img.paste(hot, (0, 0), m)
    if bg:
        img = Image.alpha_composite(Image.new("RGBA", (W, H), bg), img)
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def rail(w: int, h: int, s: float = 1.0):
    """The navigation rail: warm light behind the mark, cool cyan and violet light at the foot."""
    return art.glow(w, h, B.SIDEBAR, [
        (w * 0.10, 10 * s, 250 * s, B.PINK, 0.26),
        (w * 0.95, 120 * s, 200 * s, B.ACCENT, 0.12),
        (w * 0.9, h - 20 * s, 300 * s, B.VIOLET, 0.32),
        (w * 0.05, h - 110 * s, 200 * s, CYAN, 0.12)])


def hero(w: int, h: int, s: float = 1.0, clear_right: int = 0):
    """The band of light behind the page title (Scriptline's, with a cool cyan pool at the right)."""
    from PIL import Image, ImageChops

    light = art.glow(w, h, B.BG, [
        (w * 0.06, -40 * s, 460 * s, B.PINK, 0.34),
        (w * 0.30, -70 * s, 520 * s, B.ACCENT, 0.24),
        (w * 0.62, -60 * s, 560 * s, B.VIOLET, 0.38),
        (w * 0.92, -50 * s, 420 * s, CYAN, 0.20)])
    mask = art._fade(w, h, [(0, 255), (0.25, 215), (1, 0)])
    if clear_right:
        side = art._fade(w, h, [(0, 255), (max(0.0, 1 - 2.2 * clear_right / w), 255),
                                (max(0.01, 1 - clear_right / w), 0), (1, 0)], vertical=False)
        mask = ImageChops.multiply(mask, side)
    img = Image.composite(light, Image.new("RGB", (w, h), B.BG), mask)
    line_h = max(2, round(2 * s))
    line = art.ramp(w, line_h, art.HOT + (B.VIOLET, CYAN))
    edge = art._fade(w, line_h, [(0, 255), (0.6, 255), (max(0.61, 1 - clear_right / w), 0), (1, 0)], vertical=False)
    img.paste(line, (0, 0), edge)
    return img


def icon(kind: str, size: int, colour: str = "#ffffff"):
    """Rail and button icons: upscale, results, settings, open, folder, compare, spark, check, picture."""
    from PIL import Image, ImageDraw

    if kind in ("settings", "check", "spark", "film"):
        return art.icon(kind, size, colour)
    n = size * 4
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    c = _rgb(colour) + (255,)
    t = max(2, n // 11)

    def u(v: float) -> int:
        return int(n * v)
    if kind == "upscale":   # a small frame growing into a big one
        d.rounded_rectangle((u(.08), u(.08), u(.92), u(.92)), u(.14), outline=c, width=t)
        d.rounded_rectangle((u(.08), u(.50), u(.50), u(.92)), u(.10), fill=c)
        d.line([(u(.58), u(.42)), (u(.76), u(.24))], fill=c, width=t)
        d.line([(u(.56), u(.24)), (u(.77), u(.24)), (u(.77), u(.45))], fill=c, width=t, joint="curve")
    elif kind == "results":   # a stack of finished pictures
        d.rounded_rectangle((u(.20), u(.08), u(.92), u(.62)), u(.10), outline=c, width=t)
        d.rounded_rectangle((u(.08), u(.30), u(.80), u(.92)), u(.10), fill=(0, 0, 0, 0), outline=c, width=t)
        d.polygon([(u(.18), u(.82)), (u(.38), u(.56)), (u(.52), u(.72)), (u(.60), u(.64)), (u(.72), u(.82))], fill=c)
    elif kind == "open":   # a play triangle in a frame
        return art.icon("film", size, colour)
    elif kind == "folder":
        d.rounded_rectangle((u(.08), u(.24), u(.92), u(.84)), u(.10), outline=c, width=t)
        d.rounded_rectangle((u(.08), u(.16), u(.42), u(.32)), u(.06), fill=c)
    elif kind == "compare":   # a frame split by a line with a handle
        d.rounded_rectangle((u(.08), u(.18), u(.92), u(.82)), u(.10), outline=c, width=t)
        d.line([(u(.5), u(.06)), (u(.5), u(.94))], fill=c, width=t)
        d.ellipse((u(.38), u(.38), u(.62), u(.62)), fill=c)
    elif kind == "picture":
        d.rounded_rectangle((u(.08), u(.16), u(.92), u(.84)), u(.10), outline=c, width=t)
        d.ellipse((u(.58), u(.28), u(.74), u(.44)), fill=c)
        d.polygon([(u(.18), u(.74)), (u(.40), u(.46)), (u(.58), u(.66)), (u(.66), u(.58)), (u(.82), u(.74))], fill=c)
    elif kind == "plus":
        d.line([(u(.5), u(.18)), (u(.5), u(.82))], fill=c, width=t)
        d.line([(u(.18), u(.5)), (u(.82), u(.5))], fill=c, width=t)
    elif kind == "cloud":
        d.ellipse((u(.14), u(.40), u(.46), u(.72)), outline=c, width=t)
        d.ellipse((u(.32), u(.24), u(.70), u(.62)), outline=c, width=t)
        d.ellipse((u(.54), u(.40), u(.86), u(.72)), outline=c, width=t)
        d.rectangle((u(.20), u(.50), u(.80), u(.70)), fill=(0, 0, 0, 0))
        d.line([(u(.30), u(.72)), (u(.70), u(.72))], fill=c, width=t)
    elif kind == "chip":   # a processor
        d.rounded_rectangle((u(.22), u(.22), u(.78), u(.78)), u(.08), outline=c, width=t)
        d.rounded_rectangle((u(.38), u(.38), u(.62), u(.62)), u(.04), fill=c)
        for v in (.36, .5, .64):
            for a, b in (((u(v), u(.06)), (u(v), u(.20))), ((u(v), u(.80)), (u(v), u(.94))),
                         ((u(.06), u(v)), (u(.20), u(v))), ((u(.80), u(v)), (u(.94), u(v)))):
                d.line([a, b], fill=c, width=max(2, t // 2))
    return img.resize((size, size), Image.LANCZOS)


def badge(kind: str, size: int, colours=None, pad: int = 8):
    """A round gradient medallion with one of Clearline's icons in it (see art.badge)."""
    from PIL import Image, ImageDraw, ImageFilter

    colours = colours or art.HOT
    n, p = size * K, pad * K
    body = art.ramp(n, n, colours).convert("RGBA")
    halo = Image.new("L", (n, n), 0)
    ImageDraw.Draw(halo).ellipse((p * 1.1, p * 1.5, n - p * 1.1, n - p * 0.6), fill=150)
    img = body.copy()
    img.putalpha(halo.filter(ImageFilter.GaussianBlur(p * 0.5)))
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).ellipse((p, p, n - p, n - p), fill=255)
    img.paste(body, (0, 0), m)
    inner = int((n - 2 * p) * 0.52)
    pic = icon(kind, inner)
    img.alpha_composite(pic, ((n - inner) // 2, (n - inner) // 2))
    return img.resize((size, size), Image.LANCZOS)


def splash(w: int, h: int, version: str, s: float = 1.0):
    """The opening card: the mark in a pool of light, the name, and what the app does."""
    from PIL import Image, ImageDraw, ImageFilter

    img = art.glow(w, h, "#07080d", [
        (w * 0.02, h * 1.02, 420 * s, B.PINK, 0.50),
        (w * 0.40, h * 1.25, 380 * s, B.ACCENT, 0.40),
        (w * 1.00, h * -0.05, 460 * s, B.VIOLET, 0.62),
        (w * 0.86, h * 0.95, 300 * s, CYAN, 0.30),
        (w * 0.50, h * 0.30, 260 * s, B.VIOLET, 0.24)], grain=3).convert("RGBA")
    # a fine scan grid at the edges: the picture being read
    grid = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    step = round(22 * s)
    for x in range(step // 2, w, step):
        for y in range(step // 2, h, step):
            edge = min(x, w - x) / (w * 0.5)
            a = int(26 * max(0.0, 1 - edge * 2.4))
            if a:
                gd.ellipse((x - 1, y - 1, x + 1, y + 1), fill=(255, 255, 255, a))
    img = Image.alpha_composite(img, grid)
    size = round(100 * s)
    mark = logo(size)
    lx, ly = (w - size) // 2, round(h * 0.15)
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((lx, ly + round(14 * s), lx + size, ly + size + round(14 * s)),
                                             round(size * 0.23), fill=_rgb(B.VIOLET) + (170,))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(24 * s)))
    img.paste(mark, (lx, ly), mark)
    name = wordmark(s, size=46)
    ny = ly + size + round(24 * s)
    img.paste(name, ((w - name.width) // 2, ny), name)
    d = ImageDraw.Draw(img)
    small = B._font(round(14 * s), bold=False)
    line = "Upscale   ·   Restore"
    tw = d.textlength(line, font=small)
    d.text(((w - tw) / 2, ny + name.height + round(10 * s)), line, font=small, fill="#c9cde0")
    tiny = B._font(round(11 * s), bold=False)
    d.text((round(30 * s), h - round(30 * s)), f"Version {version}", font=tiny, fill="#8a8fa3")
    right = "4K for film and TV"
    d.text((w - round(30 * s) - d.textlength(right, font=tiny), h - round(30 * s)), right, font=tiny, fill="#8a8fa3")
    img = img.convert("RGB")
    ImageDraw.Draw(img).rectangle((0, 0, w - 1, h - 1), outline="#2c2f42")
    return img


# ------------------------------------------------------------------ small drawn controls
def segmented(w: int, h: int, options, chosen: int, hover: int = -1, bg: str = B.BG, s: float = 1.0,
              size: int = 10, off: bool = False):
    """A row of choices in a rounded groove; the chosen one sits in a glowing gradient pill."""
    from PIL import Image, ImageDraw

    W, H = w * K, h * K
    img = Image.new("RGBA", (W, H), bg)
    d = ImageDraw.Draw(img)
    r = H // 2
    d.rounded_rectangle((0, 0, W - 1, H - 1), r, fill="#0c0d15", outline="#2a2d3d", width=K)
    n = max(1, len(options))
    cell = (W - 2 * K * 2) / n
    font = B._font(int(size * s * K), bold=True)
    for i, text in enumerate(options):
        x0 = 2 * K + i * cell
        box = (int(x0 + K), 2 * K + K, int(x0 + cell - K), H - 3 * K)
        if i == chosen:
            pill = art.ramp(box[2] - box[0], box[3] - box[1], COOL if off else art.HOT).convert("RGBA")
            m = Image.new("L", pill.size, 0)
            ImageDraw.Draw(m).rounded_rectangle((0, 0, pill.size[0] - 1, pill.size[1] - 1),
                                                (box[3] - box[1]) // 2, fill=255)
            img.paste(pill, box[:2], m)
            ink = "#ffffff"
        elif i == hover:
            d.rounded_rectangle(box, (box[3] - box[1]) // 2, fill="#1f2232")
            ink = "#ffffff"
        else:
            ink = "#aeb3c6"
        f = font
        tw = d.textlength(text, font=f)
        while tw > cell - 10 * K and f.size > 7 * K:
            f = B._font(f.size - K, bold=True)
            tw = d.textlength(text, font=f)
        x_, y0, x1, y1 = d.textbbox((0, 0), text, font=f)
        ty = (H - (y1 - y0)) / 2 - y0
        if i == chosen:
            d.text((x0 + (cell - tw) / 2, ty + K * 0.7), text, font=f, fill=(110, 20, 40))
        d.text((x0 + (cell - tw) / 2, ty), text, font=f, fill=ink)
    return img.convert("RGB").resize((w, h), Image.LANCZOS)


def chip(text: str, s: float = 1.0, tone: str = "cool", bg: str = B.BG, size: int = 9, on: bool = False,
         hover: bool = False, mark: str = ""):
    """A small rounded tag: tone cool (what was found), hot (what will be done), good, quiet or choice."""
    from PIL import Image, ImageDraw

    font = B._font(int(size * s * K), bold=True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    tw = probe.textlength(text, font=font)
    padx, tall = int(11 * s * K), int((size * 2.5) * s * K)
    dot = int(6 * s * K) if mark else 0
    W, H = int(tw + 2 * padx + (dot + 7 * s * K if dot else 0)), tall
    img = Image.new("RGBA", (W, H), bg)
    d = ImageDraw.Draw(img)
    edge, fill, ink = {
        "cool": ("#2e3d63", "#121a2c", "#bfe9ff"),
        "hot": ("#5a2a2a", "#22141a", "#ffd2b8"),
        "good": ("#1f5a43", "#0f2219", "#b8f5d7"),
        "quiet": ("#2a2d3d", "#12131c", "#aeb3c6"),
        "choice": ("#3a3e55", "#12131c", "#d6d9e6"),
    }.get(tone, ("#2a2d3d", "#12131c", "#d6d9e6"))
    if on:
        body = art.ramp(W, H, art.HOT).convert("RGBA")
        m = Image.new("L", (W, H), 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, W - 1, H - 1), H // 2, fill=255)
        img.paste(body, (0, 0), m)
        ink = "#ffffff"
    else:
        d.rounded_rectangle((0, 0, W - 1, H - 1), H // 2, fill=fill if not hover else "#1d2030",
                            outline=edge if not hover else B.ACCENT, width=K)
    x = padx
    if dot:
        col = {"cool": CYAN, "hot": B.ACCENT, "good": B.GOOD}.get(tone, B.MUTE) if not on else "#ffffff"
        cy = H // 2
        d.ellipse((x, cy - dot // 2, x + dot, cy + dot // 2), fill=col)
        x += dot + int(7 * s * K)
    _, y0, _, y1 = d.textbbox((0, 0), text, font=font)
    d.text((x, (H - (y1 - y0)) / 2 - y0), text, font=font, fill=ink)
    return img.convert("RGB").resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def slider(w: int, h: int, part: float, bg: str = B.BG, s: float = 1.0, hot: bool = False):
    """A thin groove filled with the brand light up to `part`, with a round glowing knob."""
    from PIL import Image, ImageDraw, ImageFilter

    W, H = w * K, h * K
    img = Image.new("RGBA", (W, H), bg)
    r = int(H * 0.30)
    th = max(K * 2, int(4 * s * K))
    y = H // 2
    x0, x1 = r + K, W - r - K
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((x0, y - th // 2, x1, y + th // 2), th // 2, fill="#2a2d3d")
    kx = x0 + (x1 - x0) * max(0.0, min(1.0, part))
    if kx - x0 > th:
        fill = art.ramp(int(kx - x0), th, art.HOT).convert("RGBA")
        m = Image.new("L", fill.size, 0)
        ImageDraw.Draw(m).rounded_rectangle((0, 0, fill.size[0] - 1, th - 1), th // 2, fill=255)
        img.paste(fill, (x0, y - th // 2), m)
    halo = Image.new("L", (W, H), 0)
    ImageDraw.Draw(halo).ellipse((kx - r * 1.6, y - r * 1.6, kx + r * 1.6, y + r * 1.6), fill=150 if hot else 90)
    img.paste(Image.new("RGBA", (W, H), _rgb(B.PINK) + (255,)), (0, 0), halo.filter(ImageFilter.GaussianBlur(r * 0.6)))
    d = ImageDraw.Draw(img)
    d.ellipse((kx - r, y - r, kx + r, y + r), fill="#ffffff")
    d.ellipse((kx - r * 0.42, y - r * 0.42, kx + r * 0.42, y + r * 0.42), fill=B.ACCENT)
    return img.convert("RGB").resize((w, h), Image.LANCZOS)


def switch(on: bool, s: float = 1.0, bg: str = B.BG, hover: bool = False):
    """An on/off switch: a gradient lozenge with a white knob when on, a dark one when off."""
    from PIL import Image, ImageDraw

    w, h = round(38 * s), round(22 * s)
    W, H = w * K, h * K
    img = Image.new("RGBA", (W, H), bg)
    m = Image.new("L", (W, H), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, W - 1, H - 1), H // 2, fill=255)
    if on:
        img.paste(art.ramp(W, H, art.HOT).convert("RGBA"), (0, 0), m)
    else:
        ImageDraw.Draw(img).rounded_rectangle((0, 0, W - 1, H - 1), H // 2, fill="#0c0d15",
                                              outline=B.ACCENT if hover else "#3a3e55", width=K)
    d = ImageDraw.Draw(img)
    r = H // 2 - 3 * K
    cx = W - H // 2 if on else H // 2
    d.ellipse((cx - r, H // 2 - r, cx + r, H // 2 + r), fill="#ffffff" if on else "#8a8fa3")
    return img.convert("RGB").resize((w, h), Image.LANCZOS)


def filmstrip(w: int, h: int, part: float, phase: float = 0.0, bg: str = B.BG, s: float = 1.0,
              done: bool = False):
    """The progress picture: a strip of film whose frames fill with light as the job goes on.
    The frame being worked on glows and shimmers (phase 0-1 loops)."""
    import math

    from PIL import Image, ImageDraw, ImageFilter

    W, H = w * K, h * K
    img = Image.new("RGBA", (W, H), bg)
    d = ImageDraw.Draw(img)
    r = int(8 * s * K)
    d.rounded_rectangle((0, 0, W - 1, H - 1), r, fill="#0b0c13", outline="#262938", width=K)
    hole_h, hole_w = int(H * 0.11), int(5 * s * K)
    band = int(H * 0.22)
    pitch = int(14 * s * K)
    off = int(phase * pitch) if not done else 0
    for x in range(int(6 * s * K) - off, W, pitch):
        if x < r // 2 or x + hole_w > W - r // 2:
            continue
        for y in ((band - hole_h) // 2, H - band + (band - hole_h) // 2):
            d.rounded_rectangle((x, y, x + hole_w, y + hole_h), K * 2, fill="#22253a")
    n = max(6, int(w / (34 * s)))
    gap = int(4 * s * K)
    fx0, fx1 = int(8 * s * K), W - int(8 * s * K)
    cell = (fx1 - fx0 - gap * (n - 1)) / n
    fy0, fy1 = band, H - band
    part = max(0.0, min(1.0, part))
    lit = part * n
    light = art.ramp(W, H, art.HOT + (B.VIOLET,) if not done else GOOD2).convert("RGBA")
    for i in range(n):
        x0 = fx0 + i * (cell + gap)
        box = (int(x0), fy0, int(x0 + cell), fy1)
        d.rounded_rectangle(box, K * 3, fill="#151724")
        f = max(0.0, min(1.0, lit - i))
        if f <= 0:
            continue
        m = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(m)
        if f >= 1:
            md.rounded_rectangle(box, K * 3, fill=235)
        else:
            md.rounded_rectangle((box[0], box[1], int(box[0] + (box[2] - box[0]) * f), box[3]), K * 3,
                                 fill=int(150 + 80 * (0.5 + 0.5 * math.sin(phase * 2 * math.pi))))
        img.paste(light, (0, 0), m)
    if 0 < part < 1 and not done:  # a soft glow around the frame being worked on
        i = min(n - 1, int(lit))
        x0 = fx0 + i * (cell + gap)
        g = Image.new("L", (W, H), 0)
        ImageDraw.Draw(g).rounded_rectangle((int(x0 - gap), fy0 - gap, int(x0 + cell + gap), fy1 + gap), K * 4,
                                            fill=110)
        img.paste(Image.new("RGBA", (W, H), _rgb(B.PINK) + (255,)), (0, 0), g.filter(ImageFilter.GaussianBlur(5 * s * K)))
    return img.convert("RGB").resize((w, h), Image.LANCZOS)


def sweep(w: int, h: int, s: float = 1.0):
    """The scanning band that sweeps over a picture while Clearline reads it (see-through around it):
    a bright cyan line with a soft violet wake trailing to its left."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    wake = art._fade(w, 1, [(0, 0), (0.75, 70), (0.97, 150), (1, 0)], vertical=False).resize((w, h))
    col = art.ramp(w, h, (B.VIOLET, "#6a6dff", CYAN)).convert("RGBA")
    col.putalpha(wake)
    img = Image.alpha_composite(img, col)
    d = ImageDraw.Draw(img)
    lw = max(2, round(2 * s))
    d.rectangle((w - lw - round(3 * s), 0, w - round(3 * s), h), fill=_rgb(ICE) + (255,))
    return img


def scan_grid(w: int, h: int, s: float = 1.0):
    """Faint measuring marks laid over a picture while it is read (see-through)."""
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    step = round(28 * s)
    for x in range(step, w, step):
        for y in range(step, h, step):
            d.line([(x - 2, y), (x + 2, y)], fill=(185, 243, 255, 46))
            d.line([(x, y - 2), (x, y + 2)], fill=(185, 243, 255, 46))
    c, L = (185, 243, 255, 200), round(18 * s)
    m = round(12 * s)
    lw = max(1, round(1.5 * s))
    for (x, y, dx, dy) in ((m, m, 1, 1), (w - m, m, -1, 1), (m, h - m, 1, -1), (w - m, h - m, -1, -1)):
        d.line([(x, y), (x + dx * L, y)], fill=c, width=lw)
        d.line([(x, y), (x, y + dy * L)], fill=c, width=lw)
    return img


def divider(h: int, s: float = 1.0):
    """The before/after divider: a bright line with a glow and a round handle with two arrows."""
    from PIL import Image, ImageDraw, ImageFilter

    w = round(44 * s)
    W, H = w * 2, h * 2
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).rectangle((W // 2 - 3 * 2, 0, W // 2 + 3 * 2, H), fill=120)
    halo = Image.new("RGBA", (W, H), _rgb(CYAN) + (0,))
    halo.putalpha(glow.filter(ImageFilter.GaussianBlur(6 * s * 2)))
    img = Image.alpha_composite(img, halo)
    d = ImageDraw.Draw(img)
    lw = max(2, round(1.5 * s * 2))
    d.rectangle((W // 2 - lw // 2, 0, W // 2 + lw // 2, H), fill=(255, 255, 255, 255))
    r = round(17 * s * 2)
    cy = H // 2
    shadow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(shadow).ellipse((W // 2 - r - 6, cy - r - 2, W // 2 + r + 6, cy + r + 10), fill=160)
    img.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (0, 0), shadow.filter(ImageFilter.GaussianBlur(8 * s)))
    d = ImageDraw.Draw(img)
    body = art.ramp(2 * r, 2 * r, art.HOT).convert("RGBA")
    m = Image.new("L", (2 * r, 2 * r), 0)
    ImageDraw.Draw(m).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
    img.paste(body, (W // 2 - r, cy - r), m)
    d.ellipse((W // 2 - r, cy - r, W // 2 + r, cy + r), outline=(255, 255, 255, 200), width=max(2, round(1.5 * s * 2)))
    a = r * 0.34
    for sign in (-1, 1):
        x = W // 2 + sign * r * 0.36
        d.polygon([(x + sign * a, cy), (x, cy - a), (x, cy + a)], fill="#ffffff")
    return img.resize((w, h), Image.LANCZOS)


def tag(text: str, s: float = 1.0, hot: bool = False):
    """A small dark glass label for a picture's corner: BEFORE / AFTER (see-through around it)."""
    from PIL import Image, ImageDraw

    font = B._font(int(9 * s * K), bold=True)
    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    spaced = "  ".join(text) if len(text) < 3 else " ".join(text)
    tw = probe.textlength(spaced, font=font)
    padx, H = int(10 * s * K), int(22 * s * K)
    W = int(tw + 2 * padx + (10 * s * K if hot else 0))
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), H // 2, fill=(8, 9, 14, 190), outline=(255, 255, 255, 50), width=K)
    x = padx
    if hot:
        dd = int(6 * s * K)
        cy = H // 2
        ImageDraw.Draw(img).ellipse((x, cy - dd // 2, x + dd, cy + dd // 2), fill=_rgb(CYAN) + (255,))
        x += int(10 * s * K)
    _, y0, _, y1 = d.textbbox((0, 0), spaced, font=font)
    d.text((x, (H - (y1 - y0)) / 2 - y0), spaced, font=font, fill="#ffffff")
    return img.resize((max(1, W // K), max(1, H // K)), Image.LANCZOS)


def toast(w: int, h: int, title: str, text: str, s: float = 1.0):
    """'Clearline learned something': a small floating card with a glowing spark (own drawn, not a system one)."""
    from PIL import Image, ImageDraw, ImageFilter

    pad = round(14 * s)
    W, H = w, h
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh = Image.new("L", (W, H), 0)
    ImageDraw.Draw(sh).rounded_rectangle((pad, pad + round(4 * s), W - pad, H - pad + round(6 * s)), round(14 * s),
                                         fill=170)
    img.paste(Image.new("RGBA", (W, H), (0, 0, 0, 255)), (0, 0), sh.filter(ImageFilter.GaussianBlur(10 * s)))
    body = art.glow(W - 2 * pad, H - 2 * pad, "#171a28", [(0, (H - 2 * pad) / 2, 200 * s, B.VIOLET, 0.45),
                                                          (W, 0, 180 * s, CYAN, 0.18)], grain=0).convert("RGBA")
    m = Image.new("L", body.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, body.size[0] - 1, body.size[1] - 1), round(14 * s), fill=255)
    img.paste(body, (pad, pad), m)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((pad, pad, W - pad - 1, H - pad - 1), round(14 * s), outline=(255, 255, 255, 40), width=1)
    bsize = round(40 * s)
    b = badge("spark", bsize, (B.VIOLET, B.PINK, B.ACCENT_2), pad=round(4 * s))
    img.alpha_composite(b, (pad + round(12 * s), (H - bsize) // 2))
    tx = pad + round(12 * s) + bsize + round(12 * s)
    f1, f2 = B._font(round(13 * s), True), B._font(round(11 * s), False)
    d.text((tx, H / 2 - round(19 * s)), title, font=f1, fill="#ffffff")
    d.text((tx, H / 2 + round(2 * s)), text, font=f2, fill="#c3c7da")
    return img


def thinking_wave(w: int, h: int, phase: float, s: float = 1.0):
    """The thinking line: Scriptline's wave in Clearline's cool light (see-through around it)."""
    from PIL import Image

    img = art.wave(w, h, phase, s, bars=max(16, int(w / (7 * s))))
    tint = art.ramp(w, h, (B.PINK, B.VIOLET, CYAN)).convert("RGBA")
    tint.putalpha(img.getchannel("A"))
    return tint if isinstance(tint, Image.Image) else img


def dot(size: int, bg: str = B.BG, colours=None):
    """A small round bullet in the brand gradient, on the colour bg."""
    from PIL import Image, ImageDraw

    n = size * K
    img = Image.new("RGB", (n, n), bg)
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).ellipse((0, 0, n - 1, n - 1), fill=255)
    img.paste(art.ramp(n, n, colours or (B.ACCENT_2, B.ACCENT, B.PINK)), (0, 0), m)
    return img.resize((size, size), Image.LANCZOS)


def fit_cover(pic, w: int, h: int):
    """A picture scaled and cropped to fill w x h exactly (for thumbnails)."""
    from PIL import Image

    pw, ph = pic.size
    k = max(w / pw, h / ph)
    nw, nh = max(1, round(pw * k)), max(1, round(ph * k))
    big = pic.resize((nw, nh), Image.LANCZOS)
    x, y = (nw - w) // 2, (nh - h) // 2
    return big.crop((x, y, x + w, y + h))


def rounded(pic, r: int, bg: str = B.BG, ring: bool = False):
    """A picture with rounded corners, on the colour bg (ring: a glowing brand-gradient edge, for 'chosen')."""
    from PIL import Image, ImageDraw

    W, H = pic.size
    m = Image.new("L", (W * 2, H * 2), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, W * 2 - 1, H * 2 - 1), r * 2, fill=255)
    m = m.resize((W, H), Image.LANCZOS)
    out = Image.new("RGB", (W, H), bg)
    out.paste(pic.convert("RGB"), (0, 0), m)
    if ring:
        e = Image.new("L", (W * 2, H * 2), 0)
        ImageDraw.Draw(e).rounded_rectangle((1, 1, W * 2 - 2, H * 2 - 2), r * 2, outline=255, width=5)
        out.paste(art.ramp(W, H, art.HOT + (B.VIOLET,)), (0, 0), e.resize((W, H), Image.LANCZOS))
    return out


if __name__ == "__main__":
    import sys

    save_icon(sys.argv[1] if len(sys.argv) > 1 else "clearline.ico")
