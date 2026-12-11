"""The app's look: colours, fonts and the logo (drawn with Pillow, so no image files to ship)."""
from __future__ import annotations

from pathlib import Path

# Dark editing-suite palette (the Sun Valley dark theme underneath, with our own surfaces)
BG = "#1c1c1c"        # window (the Sun Valley dark background)
SIDEBAR = "#0d0e10"   # navigation rail
CARD = "#1d1f23"      # panels
CARD_EDGE = "#2b2e34"
INK = "#f2f2f2"
MUTE = "#9aa0a8"
ACCENT = "#ff5a3c"    # tally-light red-orange: the brand colour
ACCENT_2 = "#ffb02e"  # warm amber for the gradient
GOOD = "#3ecf8e"
WARN = "#ffb02e"
LOG_BG = "#0b0c0e"


def logo(size: int = 256):
    """A rounded tile with a film frame and two subtitle lines: pictures plus words."""
    from PIL import Image, ImageDraw

    s = size * 4  # draw big, then shrink for smooth edges
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    a, b = _rgb(ACCENT), _rgb(ACCENT_2)
    ramp = Image.linear_gradient("L").rotate(45, expand=True, resample=Image.BILINEAR)
    w = ramp.size[0]
    ramp = ramp.crop(((w - 181) // 2, (w - 181) // 2, (w + 181) // 2, (w + 181) // 2)).resize((s, s))
    grad = Image.composite(Image.new("RGBA", (s, s), b + (255,)), Image.new("RGBA", (s, s), a + (255,)), ramp)
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    dark = _rgb(SIDEBAR) + (255,)
    # film frame
    m, top, bot = int(s * 0.2), int(s * 0.2), int(s * 0.58)
    d.rounded_rectangle((m, top, s - m, bot), radius=int(s * 0.05), fill=dark)
    hole = int(s * 0.035)
    for i in range(5):
        x = m + int((s - 2 * m) * (i + 0.5) / 5) - hole // 2
        for y in (top + int(s * 0.04), bot - int(s * 0.04) - hole):
            d.rounded_rectangle((x, y, x + hole, y + hole), radius=hole // 4, fill=a + (255,))
    # play triangle in the frame
    cx, cy, r = s // 2, (top + bot) // 2, int(s * 0.07)
    d.polygon([(cx - r * 0.8, cy - r), (cx - r * 0.8, cy + r), (cx + r, cy)], fill=(255, 255, 255, 255))
    # two subtitle lines
    lh = int(s * 0.055)
    d.rounded_rectangle((int(s * 0.24), int(s * 0.66), int(s * 0.76), int(s * 0.66) + lh), radius=lh // 2,
                        fill=dark)
    d.rounded_rectangle((int(s * 0.32), int(s * 0.76), int(s * 0.68), int(s * 0.76) + lh), radius=lh // 2,
                        fill=dark)
    return img.resize((size, size), Image.LANCZOS)


def themed_sv_ttk(cache_dir: Path) -> Path | None:
    """A copy of the Sun Valley theme with its blue accent turned into the brand colour.

    Returns the path of the theme's sv.tcl (or None if sv_ttk is missing). The copy is
    made once per theme version and reused."""
    import importlib.util
    try:
        from PIL import Image
        spec = importlib.util.find_spec("sv_ttk")
    except ImportError:
        return None
    if not spec or not spec.submodule_search_locations:
        return None
    src = Path(list(spec.submodule_search_locations)[0])
    if not (src / "sv.tcl").is_file():
        return None
    try:
        from importlib.metadata import version
        ver = version("sv-ttk")
    except Exception:
        ver = "x"
    dst = Path(cache_dir) / f"theme-{ver}-{ACCENT.lstrip('#')}"
    if (dst / "sv.tcl").is_file():
        return dst / "sv.tcl"
    import shutil
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__", "*.py", "py.typed"))
    sheet = tmp / "theme" / "spritesheet_dark.png"
    img = Image.open(sheet).convert("RGBA")
    alpha = img.getchannel("A")
    h, sat, val = img.convert("RGB").convert("HSV").split()
    target = round(_hue(ACCENT) * 255)
    blue = Image.eval(h, lambda x: 255 if 120 <= x <= 170 else 0)
    vivid = Image.eval(sat, lambda x: 255 if x > 60 else 0)
    mask = Image.composite(blue, Image.new("L", img.size, 0), vivid)
    h = Image.composite(Image.new("L", img.size, target), h, mask)
    sat = Image.composite(Image.eval(sat, lambda x: min(255, int(x * 1.15))), sat, mask)
    out = Image.merge("HSV", (h, sat, val)).convert("RGB").convert("RGBA")
    out.putalpha(alpha)
    out.save(sheet)
    tcl = tmp / "theme" / "dark.tcl"
    tcl.write_text(tcl.read_text(encoding="utf-8").replace("#57c8ff", ACCENT).replace("#2f60d8", "#b8361f"),
                   encoding="utf-8")
    shutil.rmtree(dst, ignore_errors=True)
    tmp.rename(dst)
    return dst / "sv.tcl"


def _hue(hexcol: str) -> float:
    import colorsys
    r, g, b = (c / 255 for c in _rgb(hexcol))
    return colorsys.rgb_to_hsv(r, g, b)[0]


def save_icon(path: str | Path) -> Path:
    """Windows .ico with every size the shell asks for (used by the build)."""
    path = Path(path)
    logo(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


def _font(size: int, bold: bool = True):
    """The app's typeface where it exists (Segoe UI on Windows, Inter elsewhere)."""
    from PIL import ImageFont

    names = (["segoeuib.ttf", "C:/Windows/Fonts/segoeuib.ttf", "Inter-Bold.otf",
              "/usr/share/fonts/opentype/inter/Inter-Bold.otf", "DejaVuSans-Bold.ttf"] if bold else
             ["segoeui.ttf", "C:/Windows/Fonts/segoeui.ttf", "Inter-Regular.otf",
              "/usr/share/fonts/opentype/inter/Inter-Regular.otf", "DejaVuSans.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def installer_panel(width: int = 202):
    """The tall picture on the installer's first and last pages (Inno Setup keeps 164:314)."""
    from PIL import Image, ImageDraw, ImageFilter

    k = width / 202
    w, h = width, round(width * 314 / 164)
    img = Image.new("RGB", (w, h), _rgb("#0b0c0e"))
    top = Image.new("RGB", (w, h), _rgb("#17181c"))
    img = Image.composite(top, img, Image.linear_gradient("L").rotate(180).resize((w, h)))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-w * 0.9, h * 0.62, w * 0.9, h * 1.45), fill=_rgb(ACCENT) + (95,))
    gd.ellipse((w * 0.55, -h * 0.18, w * 1.6, h * 0.22), fill=_rgb(ACCENT_2) + (38,))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=48 * k))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    # film-strip holes down the right edge (drawn on their own layer so they blend in softly)
    holes = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(holes)
    x0, hole_w, hole_h, step = w - 15 * k, 7 * k, 10 * k, 19 * k
    y = 8 * k
    while y < h - hole_h:
        hd.rounded_rectangle((x0, y, x0 + hole_w, y + hole_h), radius=2 * k, fill=(255, 255, 255, 22))
        y += step
    img = Image.alpha_composite(img, holes)
    d = ImageDraw.Draw(img)
    mark = logo(round(60 * k))
    img.alpha_composite(mark, (round(22 * k), round(34 * k)))
    big, small = _font(round(25 * k)), _font(round(11.5 * k), bold=False)
    d.text((22 * k, 108 * k), "Production", font=big, fill=_rgb(INK))
    d.text((22 * k, 138 * k), "Toolkit", font=big, fill=_rgb(ACCENT))
    d.rounded_rectangle((22 * k, 178 * k, 52 * k, 181 * k), radius=1.5 * k, fill=_rgb(ACCENT_2))
    for i, line in enumerate(("Subtitles and SDH", "Script breakdowns", "Schedules", "Coverage")):
        yy = 198 * k + i * 22 * k
        d.ellipse((23 * k, yy + 5 * k, 29 * k, yy + 11 * k), fill=_rgb(ACCENT))
        d.text((37 * k, yy), line, font=small, fill=_rgb("#c9ccd1"))
    return img.convert("RGB")


def save_installer_art(folder: str | Path) -> list[Path]:
    """Pictures for the installer, at the sizes Inno Setup picks from for each screen scale."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for wdt in (202, 269, 336, 430):
        out.append(folder / f"wizard-{wdt}.bmp")
        installer_panel(wdt).save(out[-1])
    for s in (58, 73, 87, 102, 116):
        out.append(folder / f"small-{s}.png")
        logo(s).save(out[-1])
    return out


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


if __name__ == "__main__":
    import sys

    save_icon(sys.argv[1] if len(sys.argv) > 1 else "icon.ico")
    if len(sys.argv) > 2:  # folder for the installer's pictures
        save_installer_art(sys.argv[2])
