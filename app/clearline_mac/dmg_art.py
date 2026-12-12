"""The picture behind the icons in Clearline's Mac disk image (the window that says
"drag Clearline to Applications"). Same family as Scriptline's (app/mac/dmg_art.py), Clearline's mark.

    python app/clearline_mac/dmg_art.py app/art/clearline     -> dmg.png and dmg@2x.png
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from toolkit import art  # noqa: E402
from toolkit import brand as B  # noqa: E402

import clearline_installer_art as CI  # noqa: E402  (Clearline's mark, name and colours, with fallbacks)

W, H = 660, 420
ICONS = (170, 490)       # where create-dmg puts the app and the Applications link (centres, y = 215)


def background(scale: int = 1):
    from PIL import Image, ImageDraw, ImageFilter

    s = scale
    w, h = W * s, H * s
    hot = CI._hot()
    img = art.glow(w, h, "#06070c", [(w * 0.10, h * 0.02, h * 1.5, CI.COOL, 0.22),
                                     (w * 0.88, h * 0.00, h * 1.3, B.VIOLET, 0.26),
                                     (w * 0.95, h * 1.05, h * 1.5, hot[-1], 0.22),
                                     (w * 0.05, h * 1.05, h * 1.3, hot[1], 0.22)]).convert("RGBA")
    # the name, with the mark beside it, centred
    mark = CI._logo(34 * s)
    name = CI._wordmark(s, 28)
    gap = 12 * s
    total = mark.width + gap + name.width
    x = (w - total) // 2
    y = 30 * s
    halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(halo).rounded_rectangle((x, y + 6 * s, x + mark.width, y + mark.height + 6 * s), 8 * s,
                                           fill=B._rgb(hot[1]) + (120,))
    img = Image.alpha_composite(img, halo.filter(ImageFilter.GaussianBlur(9 * s)))
    img.alpha_composite(mark, (x, y))
    img.alpha_composite(name, (x + mark.width + gap, y + (mark.height - name.height) // 2))
    # a quiet before/after strip under the name, like the installer's
    sw, sh = 236 * s, 44 * s
    strip = CI._sweep(sw, sh, 0.42, s * 0.8)
    k = art.K
    m = Image.new("L", (sw * k, sh * k), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, sw * k - 1, sh * k - 1), 9 * s * k, fill=255)
    m = m.resize((sw, sh), Image.LANCZOS).point(lambda v: v * 0.9)
    img.paste(strip, ((w - sw) // 2, 82 * s), m)
    # Finder writes the two names itself, black on a light Mac and white on a dark one: a mid-tone
    # plate under each keeps both readable on the dark picture.
    plate = Image.new("RGBA", img.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    for cx in ICONS:
        pd.rounded_rectangle(((cx - 62) * s, 275 * s, (cx + 62) * s, 298 * s), radius=11 * s, fill=(124, 121, 146, 235))
    img = Image.alpha_composite(img, plate)
    # a soft ring of light where the app sits, a dashed landing spot where Applications sits
    rings = Image.new("RGBA", img.size, (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    cx, cy, r = ICONS[0] * s, 215 * s, 66 * s
    rd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=B._rgb(hot[1]) + (60,))
    img = Image.alpha_composite(img, rings.filter(ImageFilter.GaussianBlur(22 * s)))
    d = ImageDraw.Draw(img)
    text = "Drag Clearline onto Applications"
    f = B._font(15 * s, bold=False)
    d.text(((w - d.textlength(text, font=f)) // 2, 352 * s), text, font=f, fill=B.MUTE)
    small = "The first time it opens: System Settings  \u203a  Privacy & Security  \u203a  Open Anyway"
    f2 = B._font(11 * s, bold=False)
    d.text(((w - d.textlength(small, font=f2)) // 2, 378 * s), small, font=f2, fill="#6f7489")
    # an arrow of light between the two icons
    y, x0, x1 = 222 * s, 268 * s, 392 * s
    img.paste(art.ramp(x1 - x0, 4 * s, (CI.COOL,) + tuple(hot)), (x0, y - 2 * s))
    d.polygon([(x1 - 2 * s, y - 11 * s), (x1 + 14 * s, y), (x1 - 2 * s, y + 11 * s)], fill=hot[-1])
    return img.convert("RGB")


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "app/art/clearline")
    out.mkdir(parents=True, exist_ok=True)
    background(1).save(out / "dmg.png")
    background(2).save(out / "dmg@2x.png")
    print("wrote", out / "dmg.png", "and", out / "dmg@2x.png")
