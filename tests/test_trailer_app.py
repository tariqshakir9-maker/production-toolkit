"""Cutline's window, pictures, stand-in engine, command line, self-test and installer pictures.

None of these need a screen except the last one, which is skipped without a display and tkinter."""
from __future__ import annotations

import importlib.util
import os
import queue
import shutil
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def demo(monkeypatch, tmp_path):
    """The stand-in engine, fast, with Cutline's settings in a temporary folder."""
    monkeypatch.setenv("CUTLINE_DEMO", "1")
    monkeypatch.setenv("CUTLINE_DEMO_SECONDS", "0.02")
    monkeypatch.setenv("CUTLINE_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CUTLINE_DEMO_WARN", raising=False)
    from toolkit.trailer import _demo
    return _demo


# ------------------------------------------------------------------ the stand-in engine

def test_demo_has_the_engine_interface(demo):
    from toolkit.trailer import app
    assert [k for k, _ in demo.STAGES] == ["listen", "watch", "music", "choose", "cut", "check"]
    assert all(label for _, label in demo.STAGES)
    eng, why = app.pick_engine()
    assert eng is demo and "CUTLINE_DEMO" in why
    for name in ("run", "feedback", "learn_from_timeline", "guess_title", "engine_name"):
        assert callable(getattr(demo, name))
    assert demo.engine_name() in ("Claude", "on its own")


def test_demo_run_makes_every_file(demo, tmp_path):
    seen = []
    result = demo.run(str(tmp_path / "missing film.mp4"), str(tmp_path / "out"), title="The Long Night",
                      progress=lambda stage, fraction, note, image: seen.append((stage, fraction, note, image)),
                      stop=threading.Event())
    stages = []
    for stage, *_ in seen:
        if not stages or stages[-1] != stage:
            stages.append(stage)
    assert stages == [k for k, _ in demo.STAGES]
    assert all(0 < f <= 1 for _, f, _, _ in seen)
    assert any(image and Path(image).is_file() for *_, image in seen), "it should show the moments it picks"
    assert Path(result["folder"]).is_dir() and result["title"] == "The Long Night"
    assert [c["kind"] for c in result["cuts"]] == ["teaser", "trailer", "phone"]
    for cut in result["cuts"]:
        for key in ("video", "poster", "timeline"):
            assert Path(cut[key]).is_file(), (cut["kind"], key)
        assert cut["seconds"] > 0 and cut["width"] and cut["height"] and cut["label"]
    phone = result["cuts"][2]
    assert phone["height"] > phone["width"]
    assert result["checks"]["passed"] and len(result["checks"]["items"]) >= 3
    assert Path(result["report"]).is_file()
    # a second run of the same title gets a folder of its own
    again = demo.run(str(tmp_path / "missing film.mp4"), str(tmp_path / "out"), title="The Long Night",
                     cuts=("teaser",))
    assert again["folder"] != result["folder"] and len(again["cuts"]) == 1


def test_demo_stops_when_asked(demo, tmp_path):
    stop = threading.Event()
    stop.set()
    with pytest.raises(demo.Stopped):
        demo.run(str(tmp_path / "f.mp4"), str(tmp_path / "out"), title="X", stop=stop)


def test_demo_warns_when_told(demo, tmp_path, monkeypatch):
    monkeypatch.setenv("CUTLINE_DEMO_WARN", "1")
    result = demo.run(str(tmp_path / "f.mp4"), str(tmp_path / "out"), title="X")
    assert not result["checks"]["passed"]


@pytest.mark.parametrize("name, title", [
    ("The.Long.Night.2024.1080p.BluRay.x264.mp4", "The Long Night"),
    ("LOW_TIDE_FINAL_v3.mov", "Low Tide"),
    ("a_quiet_place_in_the_woods (director's cut).mkv", "A Quiet Place in the Woods"),
    ("my-film.mp4", "My Film"),
])
def test_guess_title(demo, name, title):
    assert demo.guess_title(name) == title


def test_demo_feedback_and_learning(demo, tmp_path):
    result = demo.run(str(tmp_path / "f.mp4"), str(tmp_path / "out"), title="X")
    demo.feedback(result["folder"], "teaser", True)
    demo.feedback(result["folder"], "trailer", False, "Too slow")
    saved = (Path(result["folder"]) / "feedback.json").read_text(encoding="utf-8")
    assert "Too slow" in saved and "teaser" in saved
    said = demo.learn_from_timeline(result["folder"], result["cuts"][0]["timeline"])
    assert isinstance(said, str) and said.strip()


# ------------------------------------------------------------------ the window's helpers

def test_formatting():
    from toolkit.trailer import app
    assert app.fmt_length(6720) == "1 h 52 min"
    assert app.fmt_length(1440) == "24 min"
    assert app.fmt_length(45) == "45 s"
    assert app.fmt_length(None) == ""
    assert app.fmt_cut(74.2) == "1:14" and app.fmt_cut(31) == "0:31"
    assert app.fmt_clock(65) == "01:05" and app.fmt_clock(3725) == "1:02:05"
    assert app.fmt_size(1_200_000) == "1.2 MB" and app.fmt_size(0) == ""


def test_overall_progress_only_goes_forward():
    from toolkit.trailer import app, _demo
    stages = _demo.STAGES
    last = -1.0
    for key, _ in stages:
        for f in (0.0, 0.5, 1.0):
            now = app.overall(stages, key, f)
            assert now >= last - 1e-9
            last = now
    assert app.overall(stages, "listen", 0.0) == 0.0
    assert app.overall(stages, "check", 1.0) == pytest.approx(1.0)
    assert app.overall(stages, "nonsense", 0.5) == 0.0


def test_estimate_is_calm():
    from toolkit.trailer import app
    e = app.Estimate()
    assert "feel" in e.update(0.01, 2, now=100)
    first = e.update(0.25, 60, now=100)        # 3 minutes left by the raw numbers
    assert "min" in first
    assert e.say(10) == "Almost there"
    assert e.say(30) == "Less than a minute left"
    assert e.say(3 * 3600) == "About 3 h 00 min left"


def test_fit_geometry():
    from toolkit.trailer import app
    assert app.fit_geometry("1200x800+50+40", 1920, 1080) == "1200x800+50+40"
    assert app.fit_geometry("1200x800+3000+40", 1920, 1080) == "1180x760+370+106"   # off screen: centred
    assert app.fit_geometry(None, 1280, 720) == "1180x640+50+26"                    # a small screen
    assert app.fit_geometry("garbage", 1920, 1080).startswith("1180x760")


def test_friendly_errors():
    from toolkit.trailer import app
    assert "full" in app.friendly_error(OSError(28, "No space left on device"))
    assert "ffmpeg" not in app.friendly_error(FileNotFoundError("ffmpeg not found")).lower()
    assert "can't be read" in app.friendly_error(RuntimeError("moov atom not found"))
    assert "memory" in app.friendly_error(MemoryError())
    assert app.friendly_error(ValueError("plain words")) == "plain words"


def test_child_reports_through_the_queue(demo, tmp_path):
    """The function the window starts in its own process, run here in a thread with a plain queue."""
    from toolkit.trailer import app
    q, stop = queue.Queue(), threading.Event()
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q", "cuts": ["teaser", "phone"]},
               {"CUTLINE_DEMO": "1"}, q, stop)
    msgs = []
    while not q.empty():
        msgs.append(q.get())
    kinds = [m[0] for m in msgs]
    assert kinds[-1] == "done" and "progress" in kinds
    assert [c["kind"] for c in msgs[-1][1]["cuts"]] == ["teaser", "phone"]


def test_child_reports_a_stop(demo, tmp_path):
    from toolkit.trailer import app
    q, stop = queue.Queue(), threading.Event()
    stop.set()
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q"}, {}, q, stop)
    assert q.get()[0] == "stopped"


def test_settings_round_trip(demo):
    from toolkit.trailer import app
    app.save_settings({"cuts": ["teaser"], "outdir": "x"})
    assert app.load_settings() == {"cuts": ["teaser"], "outdir": "x"}
    assert app.default_outdir().name == app.APP_NAME


# ------------------------------------------------------------------ pictures

def test_pictures_come_out_the_size_asked(demo):
    from toolkit.trailer import look
    assert look.NAME and look.NAME[0].isupper()
    assert look.logo(64).size == (64, 64)
    assert look.backdrop(400, 260, 1.0, "work", 40).size == (400, 260)
    for state in ("normal", "hover", "down"):
        for kind in ("hot", "glass", "line"):
            assert look.button(200, 56, "Make trailers", 1.0, state, kind, icon="spark").size == (200, 56)
    assert look.chip(150, 76, "Teaser", "30 s", 1.0, True, False, pad=4).size == (150, 76)
    assert look.option(400, 70, "The film's own score", "sub", 1.0, True, True, pad=4).size == (400, 70)
    for st in ("idle", "hot", "busy", "full", "full-hot"):
        assert look.drop_zone(500, 280, 1.0, st, 0.3, demo.still(320, 180, 1) if st.startswith("full") else None).size \
            == (500, 280)
    still = demo.still(320, 180, 2)
    assert look.monitor(600, 340, 1.0, still, demo.still(320, 180, 3), 0.5, pad=14).size == (600, 340)
    assert look.monitor(600, 340, 1.0, None, None, 1.0, pad=14).size == (600, 340)
    assert look.film_strip(600, 86, 1.0, [still] * 9, 0.4).size == (600, 86)
    assert look.tile(420, 236, 1.0, still, portrait=True, hover=True, badge="0:30", tag="9:16").size == (420, 236)
    for state in ("todo", "run", "done", "fail"):
        assert look.stage_medal("choose", 48, state, 1.0).width >= 48
    assert look.splash(560, 340, "1.0.0", 1.0).size == (560, 340)
    for kind in ("play", "folder", "timeline", "check", "gear", "drop", "music", "inspect", "spark"):
        assert look.glyph(kind, 16, "#ffffff").size == (16, 16)


def test_bundled_fonts_are_used():
    from PIL import ImageFont

    from toolkit.trailer import look
    assert sorted(p.name for p in Path(look.FONTS).glob("*.ttf")) == ["Cinzel-Medium.ttf", "Cinzel-SemiBold.ttf",
                                                                      "Inter-ExtraBold.ttf",
                                                                      "InterDisplay-Medium.ttf",
                                                                      "InterDisplay-Regular.ttf"]
    assert isinstance(look.font(20), ImageFont.FreeTypeFont)


def test_icon_file(tmp_path):
    from toolkit.trailer import look
    out = look.save_icon(tmp_path / "cutline.ico")
    assert out.is_file() and out.stat().st_size > 1000


# ------------------------------------------------------------------ the command line and the self-test

def test_make_command(demo, tmp_path, capsys):
    from toolkit.trailer import cli
    code = cli.main(["make", str(tmp_path / "The Long Night.mp4"), "-o", str(tmp_path / "out"), "--cuts",
                     "teaser,phone"])
    out = capsys.readouterr().out
    assert code == 0
    assert "Listening to the film" in out and "Checking every cut" in out
    assert len(list((tmp_path / "out" / "The Long Night").glob("*.mp4"))) == 2


def test_make_command_refuses_unknown_cuts(demo, tmp_path):
    from toolkit.trailer import cli
    with pytest.raises(SystemExit):
        cli.main(["make", "film.mp4", "-o", str(tmp_path), "--cuts", "teaser,blooper"])


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg for the sample film")
def test_self_test_passes_with_the_stand_in(demo, tmp_path, capsys):
    entry = _load(ROOT / "app" / "cutline.py", "cutline_entry")
    log = tmp_path / "log.txt"
    code = entry.self_test(["--allow-demo", "--teach", "--out", str(tmp_path / "st"), "--log", str(log),
                            "--minutes", "3"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "SELFTEST OK" in out and "SELFTEST OK" in log.read_text(encoding="utf-8")


def test_self_test_refuses_a_build_without_the_engine(demo, tmp_path, capsys):
    entry = _load(ROOT / "app" / "cutline.py", "cutline_entry")
    assert entry.self_test(["--out", str(tmp_path / "st")]) == 1
    assert "SELFTEST FAILED" in capsys.readouterr().out


# ------------------------------------------------------------------ the installer

def test_installer_pictures_and_layout(tmp_path, monkeypatch):
    art = _load(ROOT / "app" / "cutline_installer_art.py", "cutline_installer_art")
    monkeypatch.setattr(art, "DPIS", (96,))
    monkeypatch.setattr(art, "REELS", 2)
    made = art.save_all(tmp_path, "1.0.0")
    names = {p.name for p in made}
    for n in ("welcome-96.bmp", "installing-96.bmp", "done-96.bmp", "install-hover-96.bmp", "open-96.bmp",
              "later-hover-96.bmp", "close-96.bmp", "barfull-96.bmp", "reel0-96.bmp", "reel1-96.bmp"):
        assert n in names
    from PIL import Image
    assert Image.open(tmp_path / "welcome-96.bmp").size == (art.W, art.H)
    layout = (tmp_path / "layout.iss").read_text(encoding="utf-8")
    from toolkit.trailer import look
    assert f'#define AppName "{look.NAME}"' in layout and f'#define AppExe "{look.NAME}.exe"' in layout
    assert "#define Reels 2" in layout and "#define ReelX" in layout
    iss = (ROOT / "app" / "cutline_installer.iss").read_text(encoding="utf-8")
    for name in ("Install", "Open", "Later", "Close", "Bar", "Percent", "Reel"):
        assert f"{{#{name}X}}" in iss, name
    assert "art\\cutline-setup\\layout.iss" in iss and "{#AppExe}" in iss


def test_installer_film_strip_loops_smoothly():
    art = _load(ROOT / "app" / "cutline_installer_art.py", "cutline_installer_art")
    from PIL import ImageChops
    first, after_loop = art._reel(384, 64, 1.0, 0.0), art._reel(384, 64, 1.0, 1.0)
    assert ImageChops.difference(first, after_loop).getbbox() is None
    assert ImageChops.difference(first, art._reel(384, 64, 1.0, 1 / art.REELS)).getbbox() is not None


# ------------------------------------------------------------------ the window itself (needs a screen)

def _have_screen() -> bool:
    if sys.platform != "win32" and not os.environ.get("DISPLAY"):
        return False
    return importlib.util.find_spec("tkinter") is not None


@pytest.mark.skipif(not _have_screen(), reason="needs a display and tkinter")
def test_window_opens_and_changes_screens(demo, monkeypatch):
    monkeypatch.setenv("CUTLINE_SPLASH", "0")
    monkeypatch.setenv("CUTLINE_SIZE", "1180x760+20+20")
    from toolkit.trailer import app
    a = app.App()
    try:
        a.root.deiconify()
        for _ in range(5):
            a.root.update()
        assert a.screen is a.home
        a.show(a.working, animate=False)
        a.root.update()
        a.show(a.home, animate=False)
        a.root.update()
        a.toast("Hello")
        a.root.update()
    finally:
        a.root.destroy()


def test_checks_are_grouped_by_what_was_checked():
    from toolkit.trailer.app import group_checks
    items = [{"name": "Teaser: Loudness", "ok": True, "note": "-15.0 LUFS"},
             {"name": "Trailer: Loudness", "ok": False, "note": "-16.4 LUFS"},
             {"name": "Teaser: Length", "ok": True, "note": "30 s"},
             {"name": "Trailer: Length", "ok": True, "note": "60 s"},
             {"name": "Phone: Length", "ok": True, "note": "25 s"},
             {"name": "Old style check", "ok": True, "note": "fine"}]
    g = {x["name"]: x for x in group_checks(items)}
    assert list(g) == ["Loudness", "Length", "Old style check"]
    assert not g["Loudness"]["ok"] and g["Loudness"]["note"] == "Trailer: -16.4 LUFS"
    assert g["Length"]["ok"] and g["Length"]["note"] == "Passed on the teaser, the trailer and the phone."
    assert g["Old style check"]["note"] == "fine"


def test_the_last_card_line_reaches_the_engine(demo, tmp_path, monkeypatch):
    """The optional last card typed in Settings goes to the engine with every run."""
    from toolkit.trailer import app
    seen = {}

    class Engine:
        @staticmethod
        def run(film, out_dir, **kw):
            seen.update(kw)
            return {"folder": out_dir, "cuts": [], "checks": {}}
    monkeypatch.setattr(app, "pick_engine", lambda: (Engine, ""))
    q, stop = queue.Queue(), threading.Event()
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q", "credit": "A film by Q"}, {}, q, stop)
    assert seen["credit"] == "A film by Q"
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q"}, {}, q, stop)
    assert seen["credit"] is None and seen["cards"] is None
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q", "cards": "One village / one llama"},
               {}, q, stop)
    assert seen["cards"] == "One village / one llama"
    assert "masters" not in seen                     # an engine that predates masters still works
    app._child(str(tmp_path / "f.mp4"), str(tmp_path / "out"), {"title": "Q", "masters": True}, {}, q, stop)
    assert seen["masters"] is True


def test_card_words_are_kept_for_their_own_film():
    from toolkit.trailer import app
    settings = {"card_words": {"/films/a.mp4": "One village / one llama"}}
    assert app.card_words(settings, "/films/a.mp4") == "One village / one llama"
    assert app.card_words(settings, "/films/b.mp4") == "" and app.card_words({}, None) == ""


@pytest.mark.skipif(not _have_screen(), reason="needs a display and tkinter")
def test_settings_keep_the_last_card_line(demo, monkeypatch):
    monkeypatch.setenv("CUTLINE_SPLASH", "0")
    monkeypatch.setenv("CUTLINE_SIZE", "1180x760+20+20")
    from toolkit.trailer import app
    try:
        a = app.App()
    except __import__("tkinter").TclError as e:      # GitHub's Windows machines cannot always start a second Tk in one run
        pytest.skip(f"Tk could not start again: {e}")
    try:
        a.root.deiconify()
        for _ in range(5):
            a.root.update()
        a.settings["credit"] = "A film by Q"
        a.settings_dialog()
        for _ in range(10):
            a.root.update()
        def every(w):
            yield w
            for c in w.winfo_children():
                yield from every(c)
        boxes = [w for w in every(a.root) if isinstance(w, a.tk.Entry)]
        box = next(b for b in boxes if b.get() == "A film by Q")
        box.focus_force()
        a.root.update()
        box.delete(0, "end")
        box.insert(0, "  In cinemas this spring ")
        box.event_generate("<KeyRelease>", when="now")
        a.root.update()
        assert a.settings["credit"] == "In cinemas this spring"
        assert app.load_settings().get("credit") == "In cinemas this spring"
    finally:
        a.root.destroy()
