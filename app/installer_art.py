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

W, H = 720, 440                      # window size at 100% screen scale
DPIS = (96, 120, 144, 168, 192)      # 100%, 125%, 150%, 175%, 200%
LAYOUT = {                           # x, y, width, height at 100%
    "close": (676, 12, 32, 32),
    "install": (336, 268, 200, 46),
    "open": (336, 268, 250, 46),
    "later": (598, 268, 78, 46),
    "bar": (336, 232, 340, 8),
    "percent": (336, 252, 340, 22),
}
BG, BG2, LINE = "#0b0c0e", "#15161a", "#24262b"
SS = 3  # everything is drawn 3x too big, then shrunk, for smooth edges


def _px(v: float, dpi: int) -> int:
    return int(v * dpi) // 96


def _rect(name: str, dpi: int) -> tuple[int, int, int, int]:
    x, y, w, h = LAYOUT[name]
    return _px(x, dpi), _px(y, dpi), _px(x + w, dpi), _px(y + h, dpi)


def _frame(stage: str, dpi: int, hover: str = "", version: str = "", full_bar: bool = False):
    """One whole window picture. stage: welcome | installing | done."""
    from PIL import Image, ImageDraw, ImageFilter

    k = dpi / 96 * SS
    w, h = _px(W, dpi) * SS, _px(H, dpi) * SS
    rgb = B._rgb
    img = Image.new("RGB", (w, h), rgb(BG))
    img = Image.composite(Image.new("RGB", (w, h), rgb(BG2)), img, Image.linear_gradient("L").rotate(180).resize((w, h)))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((-260 * k, 250 * k, 330 * k, 640 * k), fill=rgb(B.ACCENT) + (110,))
    gd.ellipse((520 * k, -170 * k, 860 * k, 70 * k), fill=rgb(B.ACCENT_2) + (34,))
    img = Image.alpha_composite(img.convert("RGBA"), glow.filter(ImageFilter.GaussianBlur(radius=70 * k)))
    over = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(over)
    y = 10 * k
    while y < h - 12 * k:  # film-strip holes between the two halves
        od.rounded_rectangle((286 * k, y, 293 * k, y + 10 * k), radius=2 * k, fill=(255, 255, 255, 20))
        y += 19 * k
    od.rectangle((0, 0, w - 1, h - 1), outline=(255, 255, 255, 26), width=max(1, round(k / SS)))
    img = Image.alpha_composite(img, over)
    d = ImageDraw.Draw(img)

    def text(x, y, s, size, colour, bold=True):
        d.text((x * k, y * k), s, font=B._font(round(size * k), bold), fill=rgb(colour))

    def button(name, label, primary=True):
        x0, y0, x1, y1 = (v * SS for v in _rect(name, dpi))
        on = hover == name
        if primary:
            fill = rgb("#ff7a5c") if on else rgb(B.ACCENT)
            d.rounded_rectangle((x0, y0, x1, y1), radius=9 * k, fill=fill)
            ink = "#140d0a"
        else:
            d.rounded_rectangle((x0, y0, x1, y1), radius=9 * k, fill=rgb("#2a2c32") if on else rgb("#1c1d22"),
                                outline=rgb("#3a3d44"), width=max(1, round(k / SS)))
            ink = B.INK
        f = B._font(round(14.5 * k), True)
        tw = d.textlength(label, font=f)
        box = f.getbbox(label)
        d.text(((x0 + x1 - tw) / 2, (y0 + y1) / 2 - (box[1] + box[3]) / 2), label, font=f, fill=rgb(ink))

    # left half: the brand
    img.alpha_composite(B.logo(round(64 * k)), (round(40 * k), round(44 * k)))
    text(40, 128, "Production", 30, B.INK)
    text(40, 164, "Toolkit", 30, B.ACCENT)
    d.rounded_rectangle((40 * k, 214 * k, 72 * k, 217 * k), radius=1.5 * k, fill=rgb(B.ACCENT_2))
    for i, line in enumerate(("Subtitles and SDH", "Script breakdowns", "Shooting schedules", "Script coverage")):
        yy = 240 + i * 26
        d.ellipse((41 * k, (yy + 7) * k, 47 * k, (yy + 13) * k), fill=rgb(B.ACCENT))
        text(57, yy, line, 13, "#c9ccd1", bold=False)
    if version:
        text(40, 398, f"Version {version}", 11, "#6b7078", bold=False)

    # close cross (not while files are being copied)
    if stage != "installing":
        x0, y0, x1, y1 = (v * SS for v in _rect("close", dpi))
        if hover == "close":
            d.rounded_rectangle((x0, y0, x1, y1), radius=7 * k, fill=rgb("#2a2c32"))
        cx, cy, r = (x0 + x1) / 2, (y0 + y1) / 2, 5.2 * k
        for dx in (1, -1):
            d.line((cx - r, cy - r * dx, cx + r, cy + r * dx), fill=rgb("#d6d9de" if hover == "close" else "#8a9098"),
                   width=max(1, round(1.6 * k)))

    # right half: what is happening
    if stage == "welcome":
        text(336, 92, "Install Production Toolkit", 23, B.INK)
        text(336, 136, "Subtitles from your videos, and breakdowns,", 13.5, "#aeb3bb", bold=False)
        text(336, 158, "schedules and coverage from your scripts.", 13.5, "#aeb3bb", bold=False)
        text(336, 202, "Takes about a minute. Installs for you only,", 12, "#7d838c", bold=False)
        text(336, 221, "so no administrator password is needed.", 12, "#7d838c", bold=False)
        button("install", "Install")
    elif stage == "installing":
        text(336, 92, "Installing", 23, B.INK)
        text(336, 136, "Copying the app and its speech tools.", 13.5, "#aeb3bb", bold=False)
        text(336, 158, "You can keep using the computer.", 13.5, "#aeb3bb", bold=False)
        x0, y0, x1, y1 = (v * SS for v in _rect("bar", dpi))
        d.rounded_rectangle((x0, y0, x1, y1), radius=(y1 - y0) / 2, fill=rgb("#26282e"))
        if full_bar:
            grad = Image.linear_gradient("L").rotate(90).resize((x1 - x0, y1 - y0))
            fill = Image.composite(Image.new("RGB", grad.size, rgb(B.ACCENT_2)), Image.new("RGB", grad.size, rgb(B.ACCENT)), grad)
            mask = Image.new("L", grad.size, 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, grad.size[0] - 1, grad.size[1] - 1), radius=(y1 - y0) / 2, fill=255)
            img.paste(fill, (x0, y0), mask)
    else:
        d.ellipse((336 * k, 86 * k, 372 * k, 122 * k), fill=rgb(B.GOOD))
        d.line((346 * k, 104.5 * k, 352 * k, 110.5 * k, 362.5 * k, 98 * k), fill=rgb("#07130d"), width=round(3.2 * k),
               joint="curve")
        text(386, 90, "Ready", 23, B.INK)
        text(336, 146, "Production Toolkit is installed. You'll find it", 13.5, "#aeb3bb", bold=False)
        text(336, 168, "in the Start menu and on the desktop.", 13.5, "#aeb3bb", bold=False)
        text(336, 208, "The first time it opens, it shows how to", 12, "#7d838c", bold=False)
        text(336, 227, "connect Claude. You only do that once.", 12, "#7d838c", bold=False)
        button("open", "Open Production Toolkit")
        button("later", "Close", primary=False)
    return img.convert("RGB").resize((w // SS, h // SS), Image.LANCZOS)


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
        keep(_frame("installing", dpi, full_bar=True).crop(_rect("bar", dpi)), f"barfull-{dpi}.bmp")
    lines = ["; Written by app/installer_art.py: sizes and positions at 100% screen scale.",
             f"#define UiW {W}", f"#define UiH {H}"]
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
            _frame(s, 192, version="1.2.0", full_bar=s == "installing").save(target / f"preview-{s}.png")
