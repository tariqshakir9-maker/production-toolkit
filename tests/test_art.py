"""The pictures the app draws for itself come out at the sizes the window asks for."""
import pytest

pytest.importorskip("PIL")
from toolkit import art, brand  # noqa: E402


def test_pictures_have_the_asked_size():
    assert art.rail(236, 400).size == (236, 400)
    assert art.hero(900, 108, clear_right=150).size == (900, 108)
    assert art.splash(640, 380, "1.2.3").size == (640, 380)
    assert art.dashed_box(500, 116, brand.BG, brand.ACCENT, lit=True, phase=0.4).size == (500, 116)
    assert art.dashed_box(500, 116, brand.BG, brand.GOOD, solid=True).size == (500, 116)
    assert art.wave(384, 56, 0.25).size == (384, 56)
    assert art.filled(240, 4, None, 0.5).size == (240, 4)
    assert art.badge("check", 68).size == (68, 68)
    assert art.nav_pill(216, 58).size == (216, 58)
    for kind in ("subtitles", "scripts", "settings", "film", "page", "check", "spark"):
        assert art.icon(kind, 22).size == (22, 22)


def test_button_states_differ_and_long_words_still_fit():
    normal = art.button(300, 64, "Start subtitles", brand.BG)
    hover = art.button(300, 64, "Start subtitles", brand.BG, "hover")
    assert normal.size == hover.size == (300, 64) and normal.tobytes() != hover.tobytes()
    assert art.button(120, 52, "A very long label that cannot fit at full size", None).mode == "RGBA"


def test_hero_is_plain_where_the_window_buttons_sit():
    img = art.hero(900, 108, clear_right=150)
    assert img.getpixel((895, 40)) == brand._rgb(brand.BG)


def test_theme_greys_become_midnight():
    assert brand._tint(28) == brand._rgb(brand.BG)
    assert brand._tint(64)[2] > brand._tint(64)[0]  # cooler, not neutral grey
