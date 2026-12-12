"""Calm shimmer: every frame the model makes is joined with the frames beside it (clearline/steady.py)."""
from __future__ import annotations

import numpy as np
import pytest

from clearline import brain, engine, steady
from clearline.engine import Media, Plan

cv2 = pytest.importorskip("cv2")


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARLINE_HOME", str(tmp_path / "home"))


def scene(h=180, w=320, seed=3):
    """A picture with shapes and texture that motion can be followed on (16-bit, wider than it is shown)."""
    rng = np.random.default_rng(seed)
    pic = cv2.resize(rng.random((h // 12, (w + 80) // 12, 3)).astype(np.float32), (w + 80, h),
                     interpolation=cv2.INTER_CUBIC)
    pic += 0.15 * cv2.GaussianBlur(rng.random((h, w + 80, 3)).astype(np.float32), (0, 0), 1.2)
    return (np.clip(pic, 0, 1) * 60000).astype(np.uint16)


def pan(n=6, step=3, noise=600, seed=5):
    """The truth (a slow pan across the scene) and the same frames with fresh noise on each one, which is
    what a model that makes every frame on its own leaves behind."""
    wide = scene()
    rng = np.random.default_rng(seed)
    truth = [np.ascontiguousarray(wide[:, k * step:k * step + 320]) for k in range(n)]
    noisy = [np.clip(t.astype(np.float32) + rng.normal(0, noise, t.shape), 0, 65535).astype(np.uint16) for t in truth]
    return truth, noisy


def through(frames, **kw):
    s = steady.Steady(**kw)
    out = []
    for f in frames:
        out += s.push(f)
    return out + s.flush(), s


def err(a, b):
    return float(np.sqrt(np.mean((a.astype(np.float64) - b.astype(np.float64)) ** 2)))


def test_it_is_there():
    assert steady.available() and steady.version()
    assert steady.speed() > 0.5                        # megapixels a second, even on a slow machine


def test_time_for_a_frame_follows_its_size(monkeypatch):
    monkeypatch.setattr(steady, "_SPEED", [8.0])       # megapixels of small frames a second
    small = steady.frame_seconds(480, 270)
    assert small == pytest.approx(480 * 270 / 1e6 / 8.0)
    hd, uhd = steady.frame_seconds(1920, 1080), steady.frame_seconds(3840, 2160)
    # the motion is measured on a copy that stops growing, so big frames cost less per pixel than small ones
    assert small / (480 * 270) > hd / (1920 * 1080) > uhd / (3840 * 2160)
    assert 0.3 < uhd < 0.5 and 0.1 < hd < 0.16         # timed on 4 cores at this rate: 0.42 and 0.12 seconds
    monkeypatch.setattr(steady, "_SPEED", [0.0])       # OpenCV not there
    assert steady.frame_seconds(1920, 1080) == 0.0


def test_a_pan_comes_out_closer_to_the_truth_and_steadier():
    truth, noisy = pan()
    out, s = through(noisy)
    assert len(out) == len(noisy) and s.count == len(noisy)
    assert all(o.dtype == np.uint16 and o.shape == noisy[0].shape for o in out)
    for t, n, o in zip(truth, noisy, out):
        assert err(o, t) < 0.82 * err(n, t)            # every frame, the first and the last too
    mid = slice(1, -1)
    assert np.mean([err(o, t) for o, t in zip(out[mid], truth[mid])]) < \
        0.68 * np.mean([err(n, t) for n, t in zip(noisy[mid], truth[mid])])   # two neighbours: noise down by ~√3

    def shimmer(frames):                               # what changes from frame to frame beyond the pan itself
        return np.mean([err(frames[k + 1][:, :-3], frames[k][:, 3:]) for k in range(len(frames) - 1)])
    assert shimmer(out) < 0.6 * shimmer(noisy)


def test_frames_that_do_not_move_are_only_averaged_where_they_agree():
    still = scene()[:, :320]
    out, _ = through([still, still, still, still])
    assert all(np.array_equal(o, still) for o in out)  # a clip that stands still comes back as it went in


def test_a_cut_does_not_ghost():
    a, b = scene(seed=1)[:, :320], scene(seed=2)[:, :320]
    out, _ = through([a, a, b, b])
    for o, t in zip(out, [a, a, b, b]):                # nothing of the other shot leaks across the cut
        assert np.percentile(np.abs(o.astype(np.int32) - t.astype(np.int32)), 99.9) < 6 * 257
        assert err(o, t) < 1.5 * 257


def test_something_new_in_the_picture_is_left_alone():
    """A bright thing that is in one frame only (a flash, something coming into view) stays in that frame
    and is not smeared into the frames beside it."""
    base = scene()[:, :320]
    flash = base.copy()
    flash[60:110, 120:200] = 65000
    out, _ = through([base, flash, base])
    box = (slice(70, 100), slice(130, 190))
    assert np.abs(out[1][box].astype(np.int32) - 65000).mean() < 2 * 257        # still there, at full strength
    for k in (0, 2):
        assert np.abs(out[k][box].astype(np.int32) - base[box].astype(np.int32)).mean() < 2 * 257


def test_short_clips():
    one = scene()[:, :320]
    out, _ = through([one])
    assert len(out) == 1 and np.array_equal(out[0], one)       # a single frame: nothing to join with
    truth, noisy = pan(n=2)
    out, _ = through(noisy)
    assert len(out) == 2 and all(err(o, t) < err(n, t) for o, t, n in zip(out, truth, noisy))


def test_big_frames_measure_motion_on_a_small_copy(monkeypatch):
    monkeypatch.setattr(steady, "FLOW_WIDTH", 160)             # the 320-wide frames now count as big
    truth, noisy = pan()
    assert steady.Steady()._grey(noisy[0]).shape == (90, 160)
    out, _ = through(noisy)
    assert np.mean([err(o, t) for o, t in zip(out, truth)]) < 0.8 * np.mean([err(n, t) for n, t in zip(noisy, truth)])


def test_held_gives_back_every_frame_not_yet_given():
    """If the step has to stop part way, the frames it holds are written as they came: none is lost."""
    _, noisy = pan(n=5)
    for stop_after in range(1, 6):
        s = steady.Steady()
        given = []
        for f in noisy[:stop_after]:
            given += s.push(f)
        rest = s.held()
        assert len(given) + len(rest) == stop_after
        assert all(np.array_equal(r, n) for r, n in zip(rest, noisy[len(given):stop_after]))


# ---------------------------------------------------------------- in the engine

def clip(tmp_path, name="c.mp4", frames=6, size="96x64"):
    import subprocess
    path = tmp_path / name
    subprocess.run([engine.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=24",
                    "-frames:v", str(frames), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    str(path)], check=True)
    return path


def count_frames(path):
    import av
    with av.open(str(path)) as c:
        return sum(1 for _ in c.decode(video=0))


@pytest.mark.parametrize("frames", [1, 2, 3, 7])
def test_a_job_keeps_every_frame(tmp_path, frames):
    src = clip(tmp_path, frames=frames)
    lines = []
    res = engine.run(src, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lines.append)
    assert count_frames(res["output"]) == frames
    assert res["steady"] is (frames > 1)
    assert any(m.startswith("Calming shimmer") for m in lines) is (frames > 1)
    report = (tmp_path / "out" / "Clearline report.txt").read_text(encoding="utf-8")
    assert ("shimmer calmed" in report) is (frames > 1)


def test_switched_off_or_nothing_to_enlarge_means_no_calming(tmp_path):
    src = clip(tmp_path)
    res = engine.run(src, Plan(size="2x", deliver="h264", steady=False), tmp_path / "off", log=lambda m: None)
    assert res["steady"] is False and count_frames(res["output"]) == 6
    assert "shimmer" not in (tmp_path / "off" / "Clearline report.txt").read_text(encoding="utf-8")
    big = clip(tmp_path, "big.mp4", frames=3, size="3840x2160")        # already 4K: the frames are its own
    m = engine.probe(big)
    assert engine._steadier(m, Plan(), engine.route(m, Plan())) is None
    assert engine._steadier(Media("p.png", "image", 64, 48, 0.0, 1, 0.0, False, "png"), Plan(),
                            engine.route(m, Plan(size="2x"))) is None


def test_without_opencv_the_job_runs_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(steady, "available", lambda: False)
    src = clip(tmp_path)
    res = engine.run(src, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lambda m: None)
    assert res["steady"] is False and count_frames(res["output"]) == 6
    m = engine.probe(src)
    assert not brain.steadies(m, Plan(size="2x"))


def test_a_failure_part_way_loses_no_frame(tmp_path, monkeypatch):
    calls = {"n": 0}
    real = steady.Steady._join

    def flaky(self, i, others):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("out of memory")
        return real(self, i, others)
    monkeypatch.setattr(steady.Steady, "_join", flaky)
    src = clip(tmp_path, frames=8)
    lines = []
    res = engine.run(src, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lines.append)
    assert count_frames(res["output"]) == 8
    assert res["steady"] is False
    assert any("stopped part way" in m for m in lines)
    assert "shimmer calmed" not in (tmp_path / "out" / "Clearline report.txt").read_text(encoding="utf-8")


def test_preview_is_the_calmed_frame_and_shows_the_plain_one_first(tmp_path):
    src = clip(tmp_path, frames=6)
    plan = Plan(size="2x", deliver="h264")
    seen = []
    before, after = engine.preview(src, plan, first=lambda b, a: seen.append((b, a)))
    assert before.size == after.size == (192, 128)
    assert len(seen) == 1 and seen[0][1].size == after.size
    plain = engine.preview(src, Plan(size="2x", deliver="h264", steady=False), first=lambda b, a: seen.append("no"))[1]
    assert len(seen) == 1                                     # nothing to show first when the frame is made alone
    assert np.array_equal(np.asarray(seen[0][1]), np.asarray(plain))    # the first look is the frame on its own
    assert np.asarray(before).tobytes() == np.asarray(seen[0][0]).tobytes()
    for at in (0.0, 0.1, 10.0):                               # the first frame, the middle, past the end
        assert engine.preview(src, plan, at=at)[1].size == (192, 128)


def test_preview_can_be_let_go(tmp_path, monkeypatch):
    import threading
    src = clip(tmp_path, frames=6, size="640x360")
    stop = threading.Event()
    stop.set()
    monkeypatch.setattr(engine.Upscaler, "_tile_size", lambda self: 128)   # several tiles, so there is a place to stop
    with pytest.raises(engine.Cancelled):
        engine.preview(src, Plan(size="2x"), cancel=stop)


# ---------------------------------------------------------------- in the thinking tool and on the command line

def video(w=1280, h=720, frames=120):
    return Media("x.mp4", "video", w, h, 24.0, frames, frames / 24.0, False, "h264")


def test_the_thinking_tool_says_so_and_counts_its_time(monkeypatch):
    monkeypatch.setattr(steady, "frame_seconds", lambda w, h: w * h / 1e6 / 5.0)   # 5 megapixels a second
    monkeypatch.setattr(brain, "speed_for", lambda model, memory=None: ("processor", 0.2, "measured"))
    m = video()
    on, off = Plan(), Plan(steady=False)
    assert brain.steadies(m, on) and not brain.steadies(m, off)
    assert not brain.steadies(m, Plan(engine="cloud"))                  # the cloud has its own way
    assert not brain.steadies(video(3840, 2160), on)                    # nothing for the model to enlarge
    assert not brain.steadies(Media("p.png", "image", 1280, 720, 0.0, 1, 0.0, False, "png"), on)
    made = 120 * 1280 * 720 * 4 / 1e6                                   # megapixels the model makes (2x each way)
    assert brain.estimate(m, on) - brain.estimate(m, off) == pytest.approx(made / 5.0, rel=0.01)
    # beside a graphics device the two run at the same time: the slower of them sets the pace
    monkeypatch.setattr(brain, "speed_for", lambda model, memory=None: ("graphics card", 50.0, "measured"))
    ai = 120 * 1280 * 720 / 1e6 / 50.0
    assert brain.estimate(m, on) - brain.estimate(m, off) == pytest.approx(made / 5.0 - ai, rel=0.01)
    # a speed learned from finished jobs already has the calming in it
    monkeypatch.setattr(brain, "speed_for", lambda model, memory=None: ("processor", 0.2, "learned"))
    assert brain.estimate(m, on) == brain.estimate(m, off)


def test_reason_summary_and_words(tmp_path):
    src = clip(tmp_path, frames=12, size="320x180")
    r = brain.think(src)
    assert r["plan"].steady is True
    assert any(line.startswith("Calms shimmer") for line in r["reasons"])
    assert "calm shimmer" in r["summary"]
    assert brain.FIELD_WORDS["steady"][False] == "no shimmer calming"
    assert "steady" in brain.LEARNED_FIELDS


def test_turning_it_off_is_learned_like_any_other_choice(tmp_path):
    src = clip(tmp_path, frames=12, size="320x180")
    memory = brain.Memory()
    findings = brain.think(src, memory)["findings"]
    off = Plan.from_dict({**brain.suggest(findings, memory)["plan"].to_dict(), "steady": False})
    memory.remember(findings, off, "changed")
    memory.remember(findings, off, "changed")
    again = brain.suggest(findings, memory)
    assert again["plan"].steady is False
    assert any("no shimmer calming" in line for line in again["reasons"])
    assert not any(line.startswith("Calms shimmer") for line in again["reasons"])


def test_command_line_can_switch_it_off(tmp_path, capsys):
    from clearline.__main__ import main
    src = clip(tmp_path)
    assert main(["upscale", str(src), "--size", "2x", "--deliver", "h264", "-o", str(tmp_path / "a")]) == 0
    assert "shimmer calmed" in (tmp_path / "a" / "Clearline report.txt").read_text(encoding="utf-8")
    assert main(["upscale", str(src), "--size", "2x", "--deliver", "h264", "--no-steady", "-o", str(tmp_path / "b")]) == 0
    assert "shimmer" not in (tmp_path / "b" / "Clearline report.txt").read_text(encoding="utf-8")
