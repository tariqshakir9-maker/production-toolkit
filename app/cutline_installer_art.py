"""Draws every picture Cutline's installer window shows (run by .github/workflows/cutline-app.yml).

Like Scriptline's installer, it is one borderless window made of pictures: Inno Setup only shows them, moves
the progress bar and reacts to clicks. `LAYOUT` is the single source of truth for sizes and positions;
running this also writes `layout.iss` (with the app's name, from toolkit/trailer/look.py) so
app/cutline_installer.iss uses the same numbers and name.

    python app/cutline_installer_art.py <folder> [--preview]     (pictures go in <folder>/cutline-setup)
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from toolkit import brand as B  # noqa: E402
from toolkit.trailer import look  # noqa: E402

NAME = look.NAME
W, H = 800, 480                      # window size at 100% screen scale
DPIS = (96, 120, 144, 168, 192)      # 100%, 125%, 150%, 175%, 200%
REELS = 24                           # pictures in the rolling film strip
STILLS = 3                           # different moments on the strip (it repeats after these)
LAYOUT = {                           # x, y, width, height at 100% (buttons include room for their glow)
    "close": (754, 14, 32, 32),
    "install": (338, 250, 240, 72),
    "open": (338, 250, 230, 72),
    "later": (562, 250, 110, 72),
    "bar": (350, 238, 384, 10),
    "percent": (350, 256, 384, 22),
    "reel": (350, 352, 384, 64),
}
CARD = (318, 34, 768, 446)           # the frosted panel on the right
FEATURES = ("A teaser, a trailer and a phone cut", "Cut to the beat of the film's music",
            "Title cards and a poster frame", "Timelines for Premiere and Resolve")


def _px(v: float, dpi: int) -> int:
    return int(v * dpi) // 96


def _rect(name: str, dpi: int) -> tuple[int, int, int, int]:
    x, y, w, h = LAYOUT[name]
    return _px(x, dpi), _px(y, dpi), _px(x + w, dpi), _px(y + h, dpi)


_shared: dict = {}


def _stage_art(dpi: int, version: str):
    """What every screen shares: the light, the brand on the left, the frosted panel on the right.
    Drawn once per size and reused, so the buttons and the film strip cut from it match it exactly."""
    if (dpi, version) not in _shared:
        _shared[dpi, version] = _draw_stage(dpi, version)
    return _shared[dpi, version].copy()


def _draw_stage(dpi: int, version: str):
    from PIL import Image, ImageDraw, ImageFilter

    from toolkit import art

    s = dpi / 96
    w, h = _px(W, dpi), _px(H, dpi)
    img = look.backdrop(w, h, s, "home", line_y=-40 * s).convert("RGBA")   # the light line just above the top edge
    pools = art.glow(w, h, "#000000", [(w * 0.02, h * 1.05, 470 * s, B.ACCENT, 0.55),
                                       (w * 0.30, h * 1.20, 380 * s, B.PINK, 0.38),
                                       (w * 1.02, h * -0.05, 520 * s, B.VIOLET, 0.50)]).convert("RGBA")
    pools.putalpha(pools.convert("L").point(lambda v: min(255, v * 2)))
    img = Image.alpha_composite(img, pools)
    k = 3
    over = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    x0, y0, x1, y1 = (round(v * s * k) for v in CARD)
    od.rounded_rectangle((x0, y0, x1, y1), round(20 * s * k), fill=(8, 9, 15, 168), outline=(255, 255, 255, 38),
                         width=max(1, round(s * k)))
    img = Image.alpha_composite(img, over.resize((w, h), Image.LANCZOS))
    # the brand, in a pool of light
    size = round(76 * s)
    lx, ly = round(44 * s), round(52 * s)
    halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(halo).rounded_rectangle((lx, ly + round(12 * s), lx + size, ly + size + round(12 * s)),
                                           round(size * 0.24), fill=B._rgb(B.ACCENT) + (150,))
    img = Image.alpha_composite(img, halo.filter(ImageFilter.GaussianBlur(20 * s)))
    img.alpha_composite(look.logo(size), (lx, ly))
    name = look.wordmark(46, s)
    img.alpha_composite(name, (lx, ly + size + round(24 * s)))
    d = ImageDraw.Draw(img)
    top = ly + size + round(24 * s) + name.height + round(28 * s)
    f = look.font(round(14 * s), "regular")
    for i, line in enumerate(FEATURES):
        yy = top + round(i * 30 * s)
        mark = look.glyph(("film", "music", "spark", "timeline")[i], round(15 * s),
                          (B.ACCENT_2, B.ACCENT, "#ff4a5a", B.PINK)[i])
        img.alpha_composite(mark, (lx, yy + round(2 * s)))
        d.text((lx + round(26 * s), yy), line, font=f, fill="#e3e4ee")
    if version:
        d.text((lx, h - round(42 * s)), f"Version {version}", font=look.font(round(11.5 * s), "regular"),
               fill="#8a8fa3")
    d.rectangle((0, 0, w - 1, h - 1), outline=(44, 47, 66, 255))
    return img


_STILLS: dict = {}


def _reel(w: int, h: int, s: float, offset: float):
    """A strip of film rolling to the left: sprocket holes and a few moments, `offset` (0-1) through one
    repeat of the strip, so the last picture leads straight back into the first."""
    from PIL import Image, ImageChops, ImageDraw

    from toolkit import art
    from toolkit.trailer import _demo

    k = 2
    WW, HH = w * k, h * k
    band = round(13 * s * k)
    slot_h = HH - 2 * band
    slot_w = int(slot_h * 16 / 9)
    gap = round(6 * s * k)
    pitch = slot_w + gap
    period = pitch * STILLS
    shift = int(offset * period)
    img = Image.new("RGBA", (WW, HH), (0, 0, 0, 0))
    body = Image.new("L", (WW, HH), 0)
    ImageDraw.Draw(body).rounded_rectangle((0, 0, WW - 1, HH - 1), round(9 * s * k), fill=255)
    img.alpha_composite(look._layer((WW, HH), (5, 6, 10), body.point(lambda v: v * 235 // 255)))
    d = ImageDraw.Draw(img)
    hole_w, hole_h, hole_gap = round(7 * s * k), round(5 * s * k), pitch / 4
    x = -(shift % hole_gap)
    while x < WW:
        for y in (band // 2 - hole_h // 2, HH - band // 2 - hole_h // 2):
            d.rounded_rectangle((x, y, x + hole_w, y + hole_h), max(1, round(1.5 * s * k)), fill=(255, 255, 255, 40))
        x += hole_gap
    key = (slot_w, slot_h)
    if key not in _STILLS:
        _STILLS[key] = [look.cover(_demo.still(640, 360, n, letterbox=False), slot_w, slot_h).convert("RGBA")
                        for n in (1, 5, 3)]
    mask = Image.new("L", (slot_w, slot_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, slot_w - 1, slot_h - 1), max(1, round(3 * s * k)), fill=255)
    i = 0
    x = -shift
    while x < WW:
        if x + slot_w > 0:
            pic = _STILLS[key][i % STILLS].copy()
            pic.putalpha(mask)
            img.alpha_composite(pic, (int(x), band)) if x >= 0 else img.alpha_composite(pic.crop((-int(x), 0, slot_w, slot_h)), (0, band))
        x += pitch
        i += 1
    # the ends melt into the panel
    edge = art._fade(WW, HH, [(0, 255), (0.12, 0), (0.88, 0), (1, 255)], vertical=False)
    img.alpha_composite(look._layer((WW, HH), (9, 10, 16), ImageChops.multiply(edge, body)))
    # a soft playhead glow over the middle
    glow = Image.new("L", (WW, HH), 0)
    ImageDraw.Draw(glow).rectangle((WW // 2 - round(0.6 * s * k), 0, WW // 2 + round(0.6 * s * k), HH), fill=255)
    img.alpha_composite(look._layer((WW, HH), B.ACCENT, look._soft(glow, 1.5 * s * k).point(lambda v: min(150, v * 2))))
    a = img.getchannel("A")
    img.putalpha(ImageChops.multiply(a, body))
    return img.resize((w, h), Image.LANCZOS)


def _frame(stage: str, dpi: int, hover: str = "", version: str = "", full_bar: bool = False, reel: int = 0):
    """One whole window picture. stage: welcome | installing | done | blank (just what all share)."""
    from PIL import ImageDraw

    s = dpi / 96
    img = _stage_art(dpi, version)
    d = ImageDraw.Draw(img)

    def text(x, y, words, size, colour, weight="medium"):
        d.text((round(x * s), round(y * s)), words, font=look.font(round(size * s), weight), fill=colour)

    def eyebrow(words, colours=look.HOT):
        pic = look.eyebrow(words, s, colours=colours, size=11.5)
        img.alpha_composite(pic, (round(350 * s), round(74 * s)))

    def button(name, label, kind="hot"):
        x0, y0, x1, y1 = _rect(name, dpi)
        pic = look.button(x1 - x0, y1 - y0, label, s, "hover" if hover == name else "normal", kind, size=16,
                          pad=round(11 * s) if kind == "hot" else round(11 * s))
        img.alpha_composite(pic, (x0, y0))

    if stage != "installing":   # the close cross (not while files are being copied)
        x0, y0, x1, y1 = _rect("close", dpi)
        if hover == "close":
            d.rounded_rectangle((x0, y0, x1, y1), radius=round(8 * s), fill=(255, 255, 255, 40))
        cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, 5.2 * s
        for dx in (1, -1):
            d.line((cx - r, cy - r * dx, cx + r, cy + r * dx), fill="#ffffff" if hover == "close" else "#a9adc2",
                   width=max(1, round(1.6 * s)))

    if stage == "welcome":
        eyebrow("Setup")
        text(350, 96, f"Install {NAME}", 28, B.INK)
        text(350, 150, "Trailers from your finished film: a teaser,", 14.5, "#c9cbdb", "regular")
        text(350, 174, "a trailer and a phone cut, ready to post.", 14.5, "#c9cbdb", "regular")
        text(350, 214, "About a minute  ·  No administrator password needed", 12, "#8d91a8", "regular")
        button("install", "Install")
    elif stage == "installing":
        eyebrow("Installing")
        text(350, 96, "Setting things up", 28, B.INK)
        text(350, 150, "Copying the app and its video tools.", 14.5, "#c9cbdb", "regular")
        text(350, 174, "You can keep using the computer.", 14.5, "#c9cbdb", "regular")
        x0, y0, x1, y1 = _rect("bar", dpi)
        img.alpha_composite(look.meter(x1 - x0, y1 - y0, 1.0 if full_bar else 0.0), (x0, y0))
    elif stage == "done":
        eyebrow("All set", look.GREEN)
        medal = look.stage_medal("check", round(62 * s), "done", s)
        img.alpha_composite(medal, (round(342 * s) - (medal.width - round(50 * s)) // 2,
                                    round(118 * s) - medal.height // 2))
        text(404, 96, "Ready", 28, B.INK)
        text(350, 158, f"{NAME} is installed. You'll find it in the", 14.5, "#c9cbdb", "regular")
        text(350, 182, "Start menu and on the desktop.", 14.5, "#c9cbdb", "regular")
        text(350, 218, "Drop a film on it and press Make trailers.", 12, "#8d91a8", "regular")
        button("open", f"Open {NAME}")
        button("later", "Close", "glass")
    x0, y0, x1, y1 = _rect("reel", dpi)
    strip = _reel(x1 - x0, y1 - y0, s, reel / REELS)
    if stage == "blank":
        img = img.crop((x0, y0, x1, y1))
        x0 = y0 = 0
    img.alpha_composite(strip, (x0, y0))
    return img.convert("RGB")


def save_all(folder: str | Path, version: str = "") -> list[Path]:
    """Every picture at every screen scale, plus layout.iss."""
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
        keep(_frame("installing", dpi, version=version, full_bar=True).crop(_rect("bar", dpi)), f"barfull-{dpi}.bmp")
        for i in range(REELS):   # the film strip, one picture per moment
            keep(_frame("blank", dpi, version=version, reel=i), f"reel{i}-{dpi}.bmp")
    lines = ["; Written by app/cutline_installer_art.py: the app's name, and sizes and positions at 100% scale.",
             f'#define AppName "{NAME}"', f'#define AppExe "{NAME}.exe"',
             f"#define UiW {W}", f"#define UiH {H}", f"#define Reels {REELS}"]
    for name, (x, y, w, h) in LAYOUT.items():
        n = name.capitalize()
        lines += [f"#define {n}X {x}", f"#define {n}Y {y}", f"#define {n}W {w}", f"#define {n}H {h}"]
    (folder / "layout.iss").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    import os

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "app/art")
    version = os.environ.get("APP_VERSION", "")
    for prefix in ("cutline-v", "v"):
        if version.startswith(prefix):
            version = version[len(prefix):]
    if "--preview" in sys.argv:   # PNG copies that are easy to look at, and nothing else
        target.mkdir(parents=True, exist_ok=True)
        for st in ("welcome", "installing", "done"):
            _frame(st, 192, version=version or "1.0.0", full_bar=st == "installing", reel=5,
                   hover="install" if st == "welcome" else "").save(target / f"cutline-preview-{st}.png")
        print(f"previews in {target}")
    else:
        made = save_all(target / "cutline-setup", version)
        print(f"{len(made)} installer pictures in {target / 'cutline-setup'}")
