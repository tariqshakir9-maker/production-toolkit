"""The picture behind the icons in the Mac disk image (the window that says "drag Scriptline to Applications")."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from toolkit import art  # noqa: E402
from toolkit import brand as B  # noqa: E402

W, H = 660, 420


def background(scale: int = 1):
    from PIL import ImageDraw

    s = scale
    w, h = W * s, H * s
    img = art.glow(w, h, "#07080d", [(w * 0.12, h * 0.05, h * 1.5, B.VIOLET, 0.30),
                                     (w * 0.95, h * 1.0, h * 1.5, B.PINK, 0.24),
                                     (w * 0.5, h * 0.55, h * 0.9, B.ACCENT, 0.10)]).convert("RGB")
    d = ImageDraw.Draw(img)
    mark = art.wordmark(s, 30).convert("RGBA")
    img.paste(mark, ((W * s - mark.width) // 2, 34 * s), mark)
    # Finder writes the two names itself, black on a light Mac and white on a dark one: a mid-tone
    # plate under each keeps both readable on the dark picture.
    from PIL import Image
    plate = Image.new("RGBA", img.size, (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    for cx in (170, 490):
        pd.rounded_rectangle(((cx - 62) * s, 275 * s, (cx + 62) * s, 298 * s), radius=11 * s, fill=(124, 121, 146, 235))
    img = Image.alpha_composite(img.convert("RGBA"), plate).convert("RGB")
    d = ImageDraw.Draw(img)
    text = "Drag Scriptline onto Applications"
    f = B._font(15 * s, bold=False)
    d.text(((W * s - d.textlength(text, font=f)) // 2, 352 * s), text, font=f, fill=B.MUTE)
    # an arrow of light between where the two icons sit
    y, x0, x1 = 222 * s, 268 * s, 392 * s
    img.paste(art.ramp(x1 - x0, 4 * s, (B.ACCENT_2, B.ACCENT, B.PINK)), (x0, y - 2 * s))
    d.polygon([(x1 - 2 * s, y - 11 * s), (x1 + 14 * s, y), (x1 - 2 * s, y + 11 * s)], fill=B.PINK)
    return img


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "app/art")
    out.mkdir(parents=True, exist_ok=True)
    background(1).save(out / "dmg.png")
    background(2).save(out / "dmg@2x.png")
    print("wrote", out / "dmg.png")
