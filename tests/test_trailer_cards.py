"""Trailer cards: the approved look, kept inside title-safe, with the right frames in the file."""
from __future__ import annotations

import shutil
import subprocess

import numpy as np
import pytest
from PIL import ImageFont

from toolkit.trailer import cards

SUB = "Test trailer · not an official release"
CREDIT = "(CC) Blender Foundation | mango.blender.org"
LONG = {
    "line": "Every family has its secrets, and this one is about to come out of hiding",
    "title": "The Girl Who Kicked the Hornet's Nest and Lived to Tell the Tale",
    "credit": ("Written and directed by Alexandra Montgomery-Fitzgerald | Produced by Northern Lights "
               "Pictures | www.northernlightspictures.com"),
}
SIZES = [(1920, 1080), (1080, 1920), (1280, 720)]
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _safe(size):
    w, h = size
    return 0.05 * w, 0.05 * h, 0.95 * w, 0.95 * h


def _inside(box, size):
    sx0, sy0, sx1, sy1 = _safe(size)
    x0, y0, x1, y1 = box
    return x0 >= sx0 and y0 >= sy0 and x1 <= sx1 and y1 <= sy1


def _ink_box(img):
    """Where the words actually are: the bright pixels (the glow and haze stay far darker)."""
    a = np.asarray(img).astype(int)[..., 0]
    if a.max() == 0:
        return None
    ys, xs = np.where(a > 0.5 * a.max())
    return xs.min(), ys.min(), xs.max() + 1, ys.max() + 1


def test_font_is_bundled_and_loads():
    path = cards.font_path()
    assert path.is_file() and path.parent.name == "fonts"
    assert (path.parent / "OFL.txt").is_file()
    assert ImageFont.truetype(str(path), 40).getname()[0] == "Inter Display"


@pytest.mark.parametrize("kind", cards.KINDS)
@pytest.mark.parametrize("size", SIZES)
def test_frames_are_rgb_at_the_frame_size(kind, size):
    img = cards.card_frame(kind, "Tears of Steel", 0.5, size, SUB if kind == "credit" else None)
    assert img.mode == "RGB" and img.size == size


def test_card_frames_gives_every_frame():
    frames = list(cards.card_frames("line", "The world is ending", 9, (640, 360)))
    assert len(frames) == 9
    assert all(f.mode == "RGB" and f.size == (640, 360) for f in frames)


@pytest.mark.skipif(not HAVE_FFMPEG, reason="needs ffmpeg and ffprobe")
def test_write_card_writes_exactly_the_frames(tmp_path):
    out = cards.write_card(tmp_path / "card.mp4", "title", "Tears of Steel", 13, fps=24, size=(640, 360))
    probe = subprocess.run(["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
                            "-show_entries", "stream=nb_read_frames,r_frame_rate,pix_fmt,width,height",
                            "-of", "default=nw=1", str(out)], capture_output=True, text=True, check=True).stdout
    info = dict(line.split("=", 1) for line in probe.split())
    assert info["nb_read_frames"] == "13"
    assert info["r_frame_rate"] == "24/1"
    assert info["pix_fmt"] == "yuv420p"
    assert (info["width"], info["height"]) == ("640", "360")


def test_write_card_refuses_an_odd_frame_size(tmp_path):
    with pytest.raises(ValueError):
        cards.write_card(tmp_path / "odd.mp4", "line", "Hello", 4, size=(641, 360))


@pytest.mark.parametrize("kind", cards.KINDS)
@pytest.mark.parametrize("size", [(1920, 1080), (1080, 1920)])
def test_long_text_stays_title_safe_all_through(kind, size):
    sub = SUB if kind == "credit" else None
    assert _inside(cards.layout(kind, LONG[kind], size, sub)["box"], size)
    for t in (0.0, 0.5, 1.0):
        assert _inside(cards.text_box(kind, LONG[kind], t, size, sub), size), t
    last = 0.85 if kind == "credit" else 1.0     # t=0, and the credit's last frames, are black
    for t in (0.1, 0.5, last):                   # so check the pixels themselves where they show
        box = _ink_box(cards.card_frame(kind, LONG[kind], t, size, sub, frames=48))
        assert box is not None and _inside(box, size), (t, box)


def test_a_long_line_card_wraps_onto_balanced_lines():
    lay = cards.layout("line", LONG["line"], (1920, 1080))
    assert 2 <= len(lay["lines"]) <= 3
    assert lay["font_px"] >= 0.6 * 74
    lengths = [len(line) for line in lay["lines"]]
    assert max(lengths) - min(lengths) <= 12


def test_a_short_line_card_keeps_one_line_and_full_size():
    lay = cards.layout("line", "The world is ending", (1920, 1080))
    assert lay["lines"] == ["THE WORLD IS ENDING"]
    assert lay["font_px"] == 74


def test_words_are_capitals_but_the_credit_keeps_its_case():
    assert cards.layout("title", "tears of steel")["lines"] == ["TEARS OF STEEL"]
    assert cards.layout("credit", CREDIT)["lines"] == [CREDIT]


def test_a_credit_breaks_at_its_separator_on_a_phone():
    lay = cards.layout("credit", CREDIT, (1080, 1920), SUB)
    assert lay["lines"] == ["(CC) Blender Foundation", "mango.blender.org"]


def test_same_input_same_pixels():
    a = cards.card_frame("title", "Tears of Steel", 0.4, (960, 540)).tobytes()
    cards._card.cache_clear()
    cards._layout.cache_clear()
    b = cards.card_frame("title", "Tears of Steel", 0.4, (960, 540)).tobytes()
    assert a == b


def test_the_card_fades_in_from_black():
    frames = [np.asarray(f).astype(float) for f in cards.card_frames("line", "The world is ending", 24, (640, 360))]
    assert frames[0].max() == 0
    assert frames[0].mean() < frames[2].mean() < frames[12].mean()


def test_the_words_glow_blue():
    img = cards.still("title", "Tears of Steel")
    x0, y0, x1, y1 = _ink_box(img)
    band = np.asarray(img).astype(float)[y0 - 30:y0 - 6, x0:x1].reshape(-1, 3).mean(axis=0)
    r, g, b = band
    assert b > g > r and b > 12                  # a blue glow above the letters, not plain black


def test_the_title_has_its_pink_to_blue_rule():
    img = np.asarray(cards.still("title", "Tears of Steel")).astype(int)
    pinkish = (img[..., 0] > 150) & (img[..., 1] < 110) & (img[..., 2] > 100)
    blueish = (img[..., 2] > 150) & (img[..., 0] < 130) & (img[..., 1] > 120)
    assert pinkish.sum() > 50 and blueish.sum() > 50


def test_matches_the_approved_sample_geometry():
    """The sample trailer's frames (cards drawn by a browser) put the ink exactly here."""
    line = _ink_box(cards.card_frame("line", "The world is ending", 24 / 47, frames=48))
    title = _ink_box(cards.card_frame("title", "Tears of Steel", 60 / 98, frames=99))
    for got, want in ((line, (228, 511, 1691, 568)), (title, (250, 478, 1670, 628))):
        assert all(abs(g - w) <= 3 for g, w in zip(got, want)), (got, want)


def test_bad_input_is_refused_clearly():
    with pytest.raises(ValueError):
        cards.card_frame("poster", "Hello", 0.5)
    with pytest.raises(ValueError):
        cards.layout("line", "   ")
