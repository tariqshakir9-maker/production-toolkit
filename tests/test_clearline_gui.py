"""Clearline's window: the plain helpers it is built from, its pictures, and (where a screen exists) the window."""
from __future__ import annotations

import os
import time

import pytest

from clearline import gui


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARLINE_HOME", str(tmp_path / "home"))


def test_button_text_follows_the_size():
    assert gui.button_text("4k") == "Make it 4K"
    assert gui.button_text("1080p") == "Make it 1080p"
    assert gui.button_text("2x") == "Upscale 2×"
    assert gui.button_text("4x") == "Upscale 4×"
    assert gui.button_text("something else") == "Make it 4K"


def test_target_line():
    clip = {"kind": "video", "width": 1280, "height": 720, "fps": 24, "duration": 8, "frames": 192,
            "has_audio": True, "codec": "h264", "path": "a.mp4"}
    plan = dict(gui.DEFAULT_PLAN)
    assert gui.target_line(clip, plan) == ("4K UHD", "3840 × 2160 · ProRes 422 HQ")
    assert gui.target_line(clip, {**plan, "size": "1080p", "deliver": "h264"}) == ("HD 1080p", "1920 × 1080 · H.264")
    assert gui.target_line(clip, {**plan, "size": "2x"})[1].startswith("2560 × 1440")
    # a picture is never delivered as a video format
    still = {**clip, "kind": "image", "fps": 0, "frames": 1, "duration": 0, "codec": "png"}
    assert gui.target_line(still, plan)[1].endswith("PNG")
    # before a file is in, the line still says what will be made
    assert gui.target_line(None, plan) == ("4K UHD", "3840 × 2160 · ProRes 422 HQ")


def test_own_target_size_rule():
    assert gui._target_size(1280, 534, "4k") == (3840, 1602)
    assert gui._target_size(720, 1280, "4k") == (2160, 3840)          # portrait: the box turned on its side
    assert gui._target_size(4096, 2160, "1080p") == (4096, 2160)      # never smaller than the source
    assert gui._target_size(641, 361, "2x") == (1282, 722)
    assert gui._target_size(1280, 534, "1080p") == (1920, 802)


def test_own_target_size_matches_the_engine():
    from clearline import engine
    for w, h in ((1280, 534), (960, 400), (720, 1280), (1920, 1080), (4096, 2160), (641, 361), (500, 500)):
        for size in ("4k", "1080p", "2x", "4x"):
            m = engine.Media(path="x", kind="video", width=w, height=h, fps=24, frames=1, duration=1,
                             has_audio=False, codec="h264")
            assert gui._target_size(w, h, size) == tuple(engine.target_size(m, engine.Plan(size=size))), (w, h, size)


def test_durations_and_specs():
    assert gui.duration_text(4) == "About 4 s"
    assert gui.duration_text(41) == "About 40 s"
    assert gui.duration_text(360) == "About 6 min"
    assert gui.duration_text(4200) == "About 1 h 10 min"
    assert gui.clock_text(75) == "01:15"
    assert gui.clock_text(3725) == "1:02:05"
    spec = gui.spec_line({"kind": "video", "width": 960, "height": 400, "fps": 23.976, "duration": 4.0,
                          "codec": "h264", "has_audio": True})
    assert spec == "960 × 400 · 23.976 fps · 4.0 s · H.264 · sound"
    assert gui.size_text(2_500_000_000) == "2.5 GB"


def test_the_card_and_the_reasons_always_name_the_same_time():
    """Seen on a real Mac: the reasons said "about 7 minutes" and the card beside them "About 6 min" (an
    estimate of 6 and a half minutes, rounded two ways)."""
    import re
    from clearline import brain

    def minutes(text):
        h = re.search(r"(\d+) h", text)
        m = re.search(r"(\d+) min", text)
        return (int(h.group(1)) * 60 if h else 0) + (int(m.group(1)) if m else 0)
    for tenths in list(range(900, 80000, 7)) + [3900, 3904, 3300, 35700, 35850, 36000, 45000]:
        s = tenths / 10
        said, shown = brain.friendly_time(s), gui.duration_text(s)
        said_min = minutes(said.replace("hours", "h").replace("hour", "h").replace("minutes", "min"))
        assert said_min == minutes(shown), (s, said, shown)
    assert brain.friendly_time(390.4) == "About 7 minutes" and gui.duration_text(390.4) == "About 7 min"
    assert brain.friendly_time(3 * 3600 + 58 * 60) == "About 4 hours" and gui.duration_text(3 * 3600 + 58 * 60) == "About 4 h"


def test_step_index_reads_the_engine_log():
    assert gui.step_index("Reading the clip: 960x400, 24 fps") == 0
    assert gui.step_index("Cleaning up: nothing needed") == 1
    assert gui.step_index("Upscaling with the AI on the processor") == 2
    assert gui.step_index("Finishing: grain and ProRes") == 3
    assert gui.step_index("Done. Saved x.mov") == 4
    assert gui.step_index("frame 12 of 96") is None


def test_not_quite_changes_the_plan():
    base = dict(gui.DEFAULT_PLAN, ai_strength=0.85, denoise=1, grain=0)
    p = gui.not_quite_plan(base, {"plastic"})
    assert p["ai_strength"] == 0.65 and p["grain"] == 1 and p["denoise"] == 0
    p = gui.not_quite_plan(dict(base, model="smooth"), {"plastic"})
    assert p["model"] == "natural" and p["ai_strength"] == 0.85     # the smooth model was the cause: change that first
    p = gui.not_quite_plan(base, {"noisy"})
    assert p["denoise"] == 2 and p["ai_strength"] < 0.85
    p = gui.not_quite_plan(base, {"blocky"})
    assert p["deblock"] and p["model"] == "smooth"
    p = gui.not_quite_plan(base, {"banding"})
    assert p["deband"] and p["grain"] == 1
    assert gui.not_quite_plan(base, {"flicker"})["deflicker"] is True
    assert gui.not_quite_plan(base, {"flicker"}, kind="image")["deflicker"] is False
    assert gui.not_quite_plan({**base, "deliver": "h264"}, {"colour"})["deliver"] == "prores"
    # never below the floor, and nothing changes when nothing was picked
    assert gui.not_quite_plan(dict(base, ai_strength=0.3), {"plastic"})["ai_strength"] == 0.3
    assert gui.not_quite_plan(base, set()) == {**gui.DEFAULT_PLAN, **base}
    assert {k for k, _, _ in gui.NOT_QUITE} == {"plastic", "noisy", "blocky", "flicker", "banding", "colour"}


def test_plan_changes_in_words():
    old = dict(gui.DEFAULT_PLAN)
    new = gui.not_quite_plan(old, {"plastic"})
    words = gui.plan_changes(old, new)
    assert "AI strength 100% → 80%" in words
    assert "Grain off → fine" in words
    words = gui.plan_changes(old, dict(old, model="smooth", quality="best", deband=True))
    assert words == ["AI passes one → two", "Model Natural → Smooth", "Smooth banding off → on"]
    assert gui.plan_changes(old, old) == []
    assert gui.plan_changes(old, dict(old, steady=False)) == ["Calm shimmer on → off"]
    older = {k: v for k, v in old.items() if k != "steady"}       # a plan saved before the switch existed
    assert gui.plan_changes(older, old) == []


def test_friendly_error():
    assert "read-only" in gui.friendly_error(PermissionError("denied"))
    assert "memory" in gui.friendly_error(MemoryError())
    assert "Reinstall" in gui.friendly_error(FileNotFoundError("ffmpeg not found"))
    assert gui.friendly_error(RuntimeError("Plain words.")) == "Plain words."


def test_remove_partial(tmp_path):
    since = time.time()
    keep = tmp_path / "Other.mov"
    keep.write_bytes(b"x")
    half = tmp_path / ".Clip - Clearline 3840x2160.part.mov"
    half.write_bytes(b"x")
    done = tmp_path / "Clip - Clearline 3840x2160.mov"
    done.write_bytes(b"x")
    old = tmp_path / "Clip - Clearline 1920x1080.mov"
    old.write_bytes(b"x")
    os.utime(old, (since - 3600, since - 3600))
    gone = gui.remove_partial(tmp_path, "Clip", since)
    assert sorted(gone) == sorted([half.name, done.name])
    assert keep.exists() and old.exists()


def test_results_folder_default():
    p = gui.default_results_folder()
    assert p.name == "Clearline"
    assert p.parent.name in ("Movies", "Documents")


def test_grab_frame_of_a_picture(tmp_path):
    from PIL import Image
    p = tmp_path / "still.png"
    Image.new("RGB", (64, 36), "#336699").save(p)
    img = gui.grab_frame(str(p))
    assert img.size == (64, 36) and img.mode == "RGB"


def test_pictures():
    from clearline import look
    assert look.logo(64).size == (64, 64)
    assert look.splash(320, 190, "1.0").size == (320, 190)
    for kind in ("upscale", "results", "settings", "folder", "compare", "picture", "cloud", "chip"):
        assert look.icon(kind, 22).size == (22, 22)
    assert look.segmented(200, 30, ["4K", "1080p"], 0).size == (200, 30)
    assert look.filmstrip(240, 36, 0.4, 0.2).size == (240, 36)
    assert look.divider(200).size[1] == 200
    assert look.chip("Soft detail").size[1] > 10
    assert look.toast(380, 90, "Clearline learned something", "x").size == (380, 90)


def test_save_icon(tmp_path):
    from clearline import look
    ico = look.save_icon(tmp_path / "clearline.ico")
    assert ico.stat().st_size > 1000
    icns = look.save_icon(tmp_path / "clearline.icns")
    assert icns.stat().st_size > 1000


def test_child_reports_errors_through_the_queue(tmp_path):
    import queue
    q = queue.Queue()
    gui._child(str(tmp_path / "missing.mp4"), dict(gui.DEFAULT_PLAN), str(tmp_path / "out"), {}, q)
    kind, *rest = q.get_nowait()
    assert kind == "error" and rest[0] and "Traceback" in rest[1]


def _display() -> bool:
    if os.name == "nt" or os.environ.get("DISPLAY") or os.uname().sysname == "Darwin":
        try:
            import tkinter
            r = tkinter.Tk()
            r.destroy()
            return True
        except Exception:
            return False
    return False


@pytest.mark.skipif(not _display(), reason="no screen for a window here")
def test_window_opens_and_takes_a_picture(tmp_path, monkeypatch):
    shot = tmp_path / "shot.png"
    monkeypatch.setenv("CLEARLINE_GUI_SHOT", str(shot))
    monkeypatch.setenv("CLEARLINE_GUI_SHOT_MS", "600")
    monkeypatch.setenv("CLEARLINE_GUI_SIZE", "1140x720+0+0")
    monkeypatch.setenv("CLEARLINE_GUI_PAGE", "settings")
    gui.main()
    assert shot.is_file() and shot.stat().st_size > 10_000
