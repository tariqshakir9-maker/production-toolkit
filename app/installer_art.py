"""Draws every picture the custom installer window shows (run by the Windows build).

The installer is a borderless window made of these pictures: Inno Setup only shows them,
moves the progress bar and reacts to clicks. `LAYOUT` is the single source of truth for
sizes and positions; `python app/installer_art.py app/art` also writes `layout.iss` so the
installer script uses the same numbers.

    python app/installer_art.py <folder> [--preview]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from toolkit import brand as B  # noqa: E402

W, H = 800, 480                      # window size at 100% screen scale
DPIS = (96, 120, 144, 168, 192)      # 100%, 125%, 150%, 175%, 200%
WAVES = 12                           # pictures in the moving sound wave
LAYOUT = {                           # x, y, width, height at 100% (buttons include room for their glow)
    "close": (754, 14, 32, 32),
    "install": (338, 250, 240, 72),
    "open": (338, 250, 290, 72),
    "later": (622, 250, 110, 72),
    "bar": (350, 238, 384, 10),
    "percent": (350, 256, 384, 22),
    "wave": (350, 356, 384, 56),
}
CARD = (318, 34, 768, 446)           # the frosted panel on the right
BASE = "#07080d"


def _px(v: float, dpi: int) -> int:
    return int(v * dpi) // 96


def _rect(name: str, dpi: int) -> tuple[int, int, int, int]:
    x, y, w, h = LAYOUT[name]
    return _px(x, dpi), _px(y, dpi), _px(x + w, dpi), _px(y + h, dpi)


_shared: dict = {}


def _stage_art(dpi: int, version: str):
    """What every screen shares: the light, the brand on the left, the frosted panel on the right.
    Drawn once per size and reused, so the buttons and the wave cut from it match it exactly."""
    if (dpi, version) not in _shared:
        _shared[dpi, version] = _draw_stage(dpi, version)
    return _shared[dpi, version].copy()


def _draw_stage(dpi: int, version: str):
    from PIL import Image, ImageDraw, ImageFilter

    from toolkit import art

    s = dpi / 96
    w, h = _px(W, dpi), _px(H, dpi)
    img = art.glow(w, h, BASE, [
        (w * 0.00, h * 1.05, 520 * s, B.ACCENT, 0.66),
        (w * 0.36, h * 1.25, 420 * s, B.PINK, 0.46),
        (w * 1.02, h * -0.08, 560 * s, B.VIOLET, 0.62),
        (w * 0.95, h * 1.05, 300 * s, "#2b6bff", 0.22),
        (w * 0.14, h * 0.22, 260 * s, B.ACCENT, 0.24)]).convert("RGBA")
    k = 3
    over = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    x0, y0, x1, y1 = (round(v * s * k) for v in CARD)
    od.rounded_rectangle((x0, y0, x1, y1), round(20 * s * k), fill=(8, 9, 16, 150), outline=(255, 255, 255, 40),
                         width=max(1, round(s * k)))
    img = Image.alpha_composite(img, over.resize((w, h), Image.LANCZOS))
    # the brand, in a pool of light
    size = round(76 * s)
    lx, ly = round(44 * s), round(52 * s)
    halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(halo).rounded_rectangle((lx, ly + round(12 * s), lx + size, ly + size + round(12 * s)),
                                           round(size * 0.22), fill=B._rgb(B.ACCENT) + (160,))
    img = Image.alpha_composite(img, halo.filter(ImageFilter.GaussianBlur(20 * s)))
    mark = B.logo(size)
    img.alpha_composite(mark, (lx, ly))
    name = art.wordmark(s, size=33)
    img.alpha_composite(name, (lx, ly + size + round(26 * s)))
    d = ImageDraw.Draw(img)
    top = ly + size + round(26 * s) + name.height + round(26 * s)
    for i, line in enumerate(("Subtitles and SDH", "Script breakdowns", "Shooting schedules", "Script coverage")):
        yy = top + round(i * 30 * s)
        spark = art.icon("spark", round(14 * s), (B.ACCENT_2, B.ACCENT, "#ff4a5a", B.PINK)[i])
        img.alpha_composite(spark, (lx, yy + round(3 * s)))
        d.text((lx + round(26 * s), yy), line, font=B._font(round(14.5 * s), False), fill="#e6e7f0")
    if version:
        d.text((lx, h - round(42 * s)), f"Version {version}", font=B._font(round(11.5 * s), False), fill="#8d91a8")
    d.rectangle((0, 0, w - 1, h - 1), outline=(44, 47, 66, 255))
    return img


def _frame(stage: str, dpi: int, hover: str = "", version: str = "", full_bar: bool = False, wave: int = 0):
    """One whole window picture. stage: welcome | installing | done | blank (just what all share)."""
    from PIL import ImageDraw

    from toolkit import art

    s = dpi / 96
    img = _stage_art(dpi, version)
    d = ImageDraw.Draw(img)

    def text(x, y, words, size, colour, bold=True):
        d.text((round(x * s), round(y * s)), words, font=B._font(round(size * s), bold), fill=colour)

    def eyebrow(words, colours=art.HOT):
        """Small spaced capitals in the brand gradient, above the headline."""
        from PIL import Image
        f = B._font(round(11.5 * s), True)
        spaced = "\u2009".join(words)
        tw = int(d.textlength(spaced, font=f)) + 4
        m = Image.new("L", (tw, round(20 * s)), 0)
        ImageDraw.Draw(m).text((0, 0), spaced, font=f, fill=255)
        img.paste(art.ramp(tw, m.height, colours).convert("RGBA"), (round(350 * s), round(74 * s)), m)

    def button(name, label, glass=False):
        x0, y0, x1, y1 = _rect(name, dpi)
        pic = art.button(x1 - x0, y1 - y0, label, None, "hover" if hover == name else "normal", pad=round(11 * s), s=s,
                         size=16, glass=glass)
        img.alpha_composite(pic, (x0, y0))

    # close cross (not while files are being copied)
    if stage != "installing":
        x0, y0, x1, y1 = _rect("close", dpi)
        if hover == "close":
            d.rounded_rectangle((x0, y0, x1, y1), radius=round(8 * s), fill=(255, 255, 255, 40))
        cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, 5.2 * s
        for dx in (1, -1):
            d.line((cx - r, cy - r * dx, cx + r, cy + r * dx), fill="#ffffff" if hover == "close" else "#a9adc2",
                   width=max(1, round(1.6 * s)))

    if stage == "welcome":
        eyebrow("SETUP")
        text(350, 98, "Install Production Toolkit", 27, B.INK)
        text(350, 150, "Subtitles from your videos, and breakdowns,", 14.5, "#c9cbdb", bold=False)
        text(350, 174, "schedules and coverage from your scripts.", 14.5, "#c9cbdb", bold=False)
        text(350, 214, "About a minute  ·  No administrator password needed", 12, "#8d91a8", bold=False)
        button("install", "Install")
    elif stage == "installing":
        eyebrow("INSTALLING")
        text(350, 98, "Setting things up", 27, B.INK)
        text(350, 150, "Copying the app and its speech tools.", 14.5, "#c9cbdb", bold=False)
        text(350, 174, "You can keep using the computer.", 14.5, "#c9cbdb", bold=False)
        x0, y0, x1, y1 = _rect("bar", dpi)
        img.alpha_composite(art.filled(x1 - x0, y1 - y0, None, 1.0 if full_bar else 0.0), (x0, y0))
    else:
        eyebrow("ALL SET", ("#3ecf8e", "#12b3a0"))
        medal = art.badge("check", round(54 * s), ("#3ecf8e", "#12b3a0"), pad=round(7 * s))
        img.alpha_composite(medal, (round(343 * s), round(92 * s)))
        text(404, 98, "Ready", 27, B.INK)
        text(350, 158, "Production Toolkit is installed. You'll find it in", 14.5, "#c9cbdb", bold=False)
        text(350, 182, "the Start menu and on the desktop.", 14.5, "#c9cbdb", bold=False)
        text(350, 218, "The first time it opens, it shows how to connect Claude.", 12, "#8d91a8", bold=False)
        button("open", "Open Production Toolkit")
        button("later", "Close", glass=True)
    x0, y0, x1, y1 = _rect("wave", dpi)
    sound = art.wave(x1 - x0, y1 - y0, wave / WAVES, s)
    if stage == "blank":
        img = img.crop((x0, y0, x1, y1))
        x0 = y0 = 0
    img.alpha_composite(sound, (x0, y0))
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
        keep(_frame("installing", dpi, version=version, full_bar=True).crop(_rect("bar", dpi)), f"barfull-{dpi}.bmp")
        for i in range(WAVES):  # the sound wave, one picture per moment
            keep(_frame("blank", dpi, version=version, wave=i), f"wave{i}-{dpi}.bmp")
    lines = ["; Written by app/installer_art.py: sizes and positions at 100% screen scale.",
             f"#define UiW {W}", f"#define UiH {H}", f"#define Waves {WAVES}"]
    for name, (x, y, w, h) in LAYOUT.items():
        n = name.capitalize()
        lines += [f"#define {n}X {x}", f"#define {n}Y {y}", f"#define {n}W {w}", f"#define {n}H {h}"]
    (folder / "layout.iss").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


if __name__ == "__main__":
    import os

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "app/art")
    made = save_all(target / "setup", os.environ.get("APP_VERSION", "").lstrip("v"))
    print(f"{len(made)} installer pictures in {target / 'setup'}")
    if "--preview" in sys.argv:  # PNG copies that are easy to look at
        for s in ("welcome", "installing", "done"):
            _frame(s, 192, version="1.2.0", full_bar=s == "installing", wave=3,
                   hover="install" if s == "welcome" else "").save(target / f"preview-{s}.png")
