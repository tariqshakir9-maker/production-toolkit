"""The app's look: logo, icon and the theme recoloured to the brand accent."""
from PIL import Image

from toolkit import brand


def test_logo_and_icon(tmp_path):
    img = brand.logo(64)
    assert img.size == (64, 64) and img.mode == "RGBA"
    assert img.getpixel((32, 2))[3] == 255 and img.getpixel((0, 0))[3] < 255  # rounded corners
    ico = brand.save_icon(tmp_path / "app.ico")
    assert Image.open(ico).format == "ICO"


def test_theme_recoloured(tmp_path):
    tcl = brand.themed_sv_ttk(tmp_path)
    assert tcl and tcl.is_file()
    dark = (tcl.parent / "theme" / "dark.tcl").read_text(encoding="utf-8")
    assert brand.ACCENT in dark and "#57c8ff" not in dark
    sheet = Image.open(tcl.parent / "theme" / "spritesheet_dark.png").convert("RGB")
    hsv = sheet.convert("HSV")
    w, h = hsv.size
    px = [hsv.getpixel((x, y)) for y in range(0, h, 2) for x in range(0, w, 2)]
    hues = [hh for hh, s, v in px if s > 120 and v > 120]
    assert hues and sum(1 for h in hues if 120 <= h <= 170) < len(hues) * 0.05  # no blue left
    assert brand.themed_sv_ttk(tmp_path) == tcl  # made once, then reused
