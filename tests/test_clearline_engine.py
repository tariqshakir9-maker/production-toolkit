"""Clearline's pipeline: sizes, plans, pictures and videos end to end, cancel, before/after."""
from __future__ import annotations

import subprocess
import threading

import av
import numpy as np
import pytest
from PIL import Image

from clearline import engine
from clearline.engine import Media, Plan, target_size


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARLINE_HOME", str(tmp_path / "home"))


def make_clip(path, size="64x48", seconds=1, rate=24, audio=True, extra_vf="", pix="yuv420p"):
    """A tiny test clip made by ffmpeg (moving test pattern, optional sine sound)."""
    cmd = [engine.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate}:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}"]
    if extra_vf:
        cmd += ["-vf", extra_vf]
    cmd += ["-c:v", "libx264", "-pix_fmt", pix, "-preset", "ultrafast"]
    cmd += ["-c:a", "aac", "-shortest"] if audio else []
    subprocess.run(cmd + [str(path)], check=True)
    return path


def media(w, h, kind="video"):
    return Media("x.mp4", kind, w, h, 24.0, 24, 1.0, False, "h264")


def count_frames(path):
    with av.open(str(path)) as c:
        return sum(1 for _ in c.decode(video=0))


# ---------------------------------------------------------------- sizes and plans

@pytest.mark.parametrize("w,h,size,expect", [
    (1280, 720, "4k", (3840, 2160)),        # landscape fills the box
    (720, 1280, "4k", (2160, 3840)),        # portrait uses the box on its side
    (1080, 1080, "4k", (2160, 2160)),       # square
    (640, 360, "1080p", (1920, 1080)),
    (1280, 534, "4k", (3840, 1602)),        # scope: width-limited, even height
    (5000, 3000, "4k", (5000, 3000)),       # never smaller than the source
    (64, 48, "2x", (128, 96)),
    (64, 48, "4x", (256, 192)),
    (63, 47, "2x", (126, 94)),              # odd source -> even result
    (321, 241, "4k", (2878, 2160)),
])
def test_target_size(w, h, size, expect):
    tw, th = target_size(media(w, h), Plan(size=size))
    assert (tw, th) == expect
    assert tw % 2 == 0 and th % 2 == 0


def test_route():
    """How much the picture grows decides how the AI is used; it always reads the source at full size."""
    hd, small, big = media(1920, 1080), media(1280, 720), media(3840, 2160)
    r = engine.route(hd, Plan())
    assert (r.model, r.passes, r.factor, r.shrink, r.work) == ("natural", 1, 2, 1, 1.0) and r.need == 2.0
    assert engine.route(small, Plan()).passes == 1                       # 3 times: one pass and a plain resize
    r = engine.route(small, Plan(quality="best"))
    assert (r.passes, r.factor, r.work) == (2, 4, 5.0)                   # or a second pass on request
    assert engine.route(hd, Plan(quality="best")).passes == 1            # twice: a second pass would add nothing
    r = engine.route(big, Plan())
    assert (r.model, r.passes, r.factor, r.work) == ("", 0, 1, 0.0)      # already 4K: no AI at all
    r = engine.route(hd, Plan(model="smooth"))
    assert (r.model, r.passes, r.factor, r.shrink) == ("smooth", 1, 2, 2)  # the 4x model, halved on the way out
    r = engine.route(small, Plan(model="smooth"))
    assert (r.factor, r.shrink) == (4, 1)
    wide_tape = engine.route(media(1024, 576), Plan(), stored=(720, 576))  # stretched pixels: stored size counts
    assert abs(wide_tape.need - 3840 / 720) < 1e-6


def test_plan_round_trip():
    p = Plan(size="1080p", quality="best", model="smooth", ai_strength=0.6, denoise=2, deblock=True, deband=True,
             grain=1, deliver="h265")
    d = p.to_dict()
    assert Plan.from_dict(d) == p
    assert Plan.from_dict({**d, "unknown": 1}) == p
    q = Plan.from_dict({"denoise": "7", "ai_strength": 3, "deblock": "true", "grain": "x"})
    assert q.denoise == 2 and q.ai_strength == 1.0 and q.deblock is True and q.grain == 0
    assert Plan.from_dict(None) == Plan()
    old = Plan.from_dict({"model": "finest", "quality": "ultra"})      # names from an earlier version
    assert (old.model, old.quality) == ("natural", "fast")


def test_grid_covers_with_overlap():
    for n, tile in ((100, 384), (1000, 384), (961, 720), (5000, 256), (1280, 512), (720, 512), (513, 512)):
        starts, size = engine._grid(n, tile, 32)
        covered = np.zeros(n, bool)
        for s in starts:
            covered[s:s + size] = True
        assert covered.all() and starts[0] == 0 and starts[-1] + size == n and size <= tile
        assert all(a + size - b >= 32 for a, b in zip(starts, starts[1:]))      # neighbours overlap enough
        # equal tiles fitted to the side: little is worked on twice (fixed 512 tiles on 1280 would redo 20%)
        assert len(starts) * size <= n + len(starts) * 33


# ---------------------------------------------------------------- probe

def test_probe_video_and_image(tmp_path):
    clip = make_clip(tmp_path / "c.mp4", size="160x90")
    m = engine.probe(clip)
    assert (m.kind, m.width, m.height, m.fps, m.frames, m.has_audio, m.codec) == ("video", 160, 90, 24.0, 24, True, "h264")
    assert abs(m.duration - 1.0) < 0.1
    Image.new("RGB", (50, 30), "red").save(tmp_path / "p.png")
    m = engine.probe(tmp_path / "p.png")
    assert (m.kind, m.width, m.height, m.frames, m.fps) == ("image", 50, 30, 1, 0.0)
    with pytest.raises(FileNotFoundError):
        engine.probe(tmp_path / "missing.mp4")
    (tmp_path / "junk.mp4").write_bytes(b"not a video")
    with pytest.raises(ValueError):
        engine.probe(tmp_path / "junk.mp4")


def test_probe_rotated_clip_reports_shown_size(tmp_path):
    clip = make_clip(tmp_path / "c.mp4", size="64x48", audio=False)
    rot = tmp_path / "r.mp4"
    subprocess.run([engine.ffmpeg_exe(), "-v", "error", "-y", "-display_rotation", "90", "-i", str(clip),
                    "-c", "copy", str(rot)], check=True)
    m = engine.probe(rot)
    assert (m.width, m.height) == (48, 64)


# ---------------------------------------------------------------- the model

def natural_picture(w=96, h=72, seed=3):
    """A soft picture with some detail (random blobs enlarged), 8-bit."""
    rng = np.random.default_rng(seed)
    return np.asarray(Image.fromarray(rng.integers(0, 255, (h // 6, w // 6, 3), dtype=np.uint8)).resize((w, h), Image.BICUBIC))


def test_upscaler_doubles_and_keeps_colour_order():
    up = engine.get_upscaler("natural")
    img = np.zeros((40, 52, 3), np.uint8)
    img[:, :, 0] = 220                      # red picture
    out = up.upscale(img)
    assert out.shape == (80, 104, 3) and out.dtype == np.uint8
    assert out[..., 0].mean() > 200 and out[..., 2].mean() < 20
    deep = up.upscale(img.astype(np.uint16) * 257)
    assert deep.dtype == np.uint16 and deep.shape == (80, 104, 3)
    assert abs(deep[..., 0].mean() / 257 - out[..., 0].mean()) < 1
    # (on a machine whose graphics device passes the checks, as a real Mac's does, that device is in use)
    assert up.provider in engine.PROVIDER_NAMES.values() or up.provider == "processor"
    assert up.scale == 2 and (up.provider == "processor") == (not up.on_gpu)
    assert up.speed > 0 and any("megapixels a second" in n for n in up.notes)   # it timed itself
    assert engine.measured_speed("natural") == (up.provider, up.speed)


def test_smooth_model_is_4x_or_halved():
    up = engine.get_upscaler("smooth")
    img = natural_picture(48, 36)
    assert up.upscale(img).shape == (144, 192, 3)
    half = up.upscale(img, shrink=2)
    assert half.shape == (72, 96, 3)
    assert abs(half.mean() - img.mean()) < 1.0


@pytest.mark.parametrize("model", ["natural", "smooth"])
def test_source_lock_keeps_colour_and_brightness(model):
    """Whatever the network does, the result averaged back down is the source (the grade does not drift)."""
    up = engine.get_upscaler(model)
    img = natural_picture()
    deep = img.astype(np.uint16) * 257
    out = up.upscale(deep).astype(np.float64)
    k = up.scale
    back = out.reshape(img.shape[0], k, img.shape[1], k, 3).mean(axis=(1, 3)) / 257
    assert abs(back.mean() - img.mean()) < 0.15                       # overall level, in 8-bit steps
    for c in range(3):
        assert abs(back[..., c].mean() - img[..., c].mean()) < 0.2     # and each colour
    if model == "natural":
        inner = np.abs(back - img)[4:-4, 4:-4]
        assert inner.mean() < 4                                        # locally close too (the lock is soft on purpose)


def test_strength_mixes_with_a_plain_enlargement():
    up = engine.get_upscaler("natural")
    img = natural_picture().astype(np.uint16) * 257
    full, half, none = (up.upscale(img, strength=k).astype(np.float64) for k in (1.0, 0.5, 0.0))
    plain = np.dstack([np.asarray(Image.fromarray(img[..., c].astype(np.float32), "F").resize(
        (img.shape[1] * 2, img.shape[0] * 2), Image.BILINEAR)) for c in range(3)])
    assert np.abs(none - plain)[4:-4, 4:-4].mean() < 40                # strength 0 is the plain enlargement
    assert np.abs(full - none).mean() > 50                             # strength 1 is not
    assert np.abs(half - (full + none) / 2).mean() < 2                 # and 0.5 lies exactly between


def test_tiles_leave_no_seams(monkeypatch):
    """Tiled (as on a graphics card: small tiles of one size, prepared once) and whole-picture results match."""
    base = natural_picture(200, 150).astype(np.uint16) * 257
    up = engine.Upscaler("natural", providers=[])
    whole = up.upscale(base).astype(int)
    prepared = []

    def pretend(self, provider, shape, way=None):
        prepared.append(tuple(shape))
        return _PretendCard(self.session, provider, 0.0)
    monkeypatch.setattr(engine.Upscaler, "_gpu_session", pretend)
    monkeypatch.setattr(up, "gpu_tile", 96)
    monkeypatch.setattr(up, "provider_id", "DmlExecutionProvider")
    assert up._tile_size() == 96
    calls = []
    tiled = up.upscale(base, on_tile=lambda done, total: calls.append((done, total))).astype(int)
    assert calls and calls[-1][0] == calls[-1][1] and calls[-1][1] > 1
    assert len(prepared) == 1 and max(prepared[0]) <= 96 and up.on_gpu      # one tile size for the whole picture
    up.upscale(base)
    assert len(prepared) == 1                                             # ...and it is kept for the next frame
    diff = np.abs(whole - tiled) / 257
    assert diff.mean() < 0.5 and np.percentile(diff, 99.5) <= 3


def test_a_graphics_card_that_fails_mid_job_hands_over_to_the_processor(monkeypatch):
    up = engine.Upscaler("natural", providers=[])

    def broken(self, provider, shape, way=None):
        raise RuntimeError("driver lost")
    monkeypatch.setattr(engine.Upscaler, "_gpu_session", broken)
    monkeypatch.setattr(up, "provider_id", "DmlExecutionProvider")
    out = up.upscale(natural_picture(120, 90))
    assert out.shape == (180, 240, 3) and not up.on_gpu and any("carried on" in n for n in up.notes)


def test_cancel_between_tiles(monkeypatch):
    up = engine.Upscaler("natural", providers=[])
    monkeypatch.setattr(up, "cpu_tile", 64)
    stop = threading.Event()
    with pytest.raises(engine.Cancelled):
        up.upscale(natural_picture(200, 150), cancel=stop, on_tile=lambda done, total: stop.set())


# ---------------------------------------------------------------- finishing

def ramp16(w=640, h=64, lo=0.0, hi=1.0):
    x = np.linspace(lo * 65535, hi * 65535, w)[None, :, None] * np.ones((h, 1, 3))
    return x.astype(np.uint16)


class _PretendCard:
    """Stands in for a graphics card: the processor's own picture (shifted by `shift`), instant when warm."""

    def __init__(self, real, provider: str, shift: float):
        self.real, self.provider, self.shift, self.warm = real, provider, shift, {}

    def get_providers(self):
        return [self.provider, "CPUExecutionProvider"]

    def run(self, names, feed):
        key = (feed["image"].shape, hash(feed["image"].tobytes()), float(feed["strength"][0]))
        if key not in self.warm:
            self.warm[key] = self.real.run(names, feed)[0] + np.float32(self.shift)
        return [self.warm[key]]


@pytest.mark.parametrize("shift, used", [(0.0, True), (0.0008, True), (0.05, False), (float("nan"), False)])
def test_a_graphics_card_is_used_only_if_its_picture_is_the_processors(monkeypatch, shift, used):
    """Clearline cannot be tried on every graphics card, so it compares one tile with the processor's."""
    import onnxruntime as ort
    card = "DmlExecutionProvider"
    monkeypatch.setattr(ort, "get_available_providers", lambda: [card, "CPUExecutionProvider"])
    monkeypatch.setattr(engine.Upscaler, "_gpu_session",
                        lambda self, provider, shape, way=None: _PretendCard(self.session, provider, shift))
    up = engine.Upscaler("natural", providers=[card])
    assert up.on_gpu is used, up.notes
    if used:
        out = up.upscale(np.full((40, 60, 3), 128, np.uint8))      # the job runs on the card, at the picture's size
        assert out.shape == (80, 120, 3) and up.on_gpu and (40, 60) in up._shaped
    if not used:
        assert up.provider == "processor" and any("not the processor's" in n for n in up.notes)
        out = up.upscale(np.full((40, 40, 3), 128, np.uint8))      # and the job still runs, on the processor
        assert out.shape == (80, 80, 3) and abs(int(out.mean()) - 128) <= 1


def test_an_apple_chip_is_tried_in_gentler_ways_until_one_gives_the_right_picture(monkeypatch):
    import onnxruntime as ort
    chip = "CoreMLExecutionProvider"
    asked = []

    def pretend(self, provider, shape, way=None):
        asked.append(way)
        if way == "ALL":
            raise RuntimeError("could not compile")
        return _PretendCard(self.session, provider, 0.05 if way == "CPUAndGPU" else 0.0)
    monkeypatch.setattr(ort, "get_available_providers", lambda: [chip, "CPUExecutionProvider"])
    monkeypatch.setattr(engine.Upscaler, "_gpu_session", pretend)
    up = engine.Upscaler("natural", providers=[chip])
    assert asked == ["ALL", "CPUAndGPU", "CPUOnly"] and up.on_gpu and up.provider == "Apple chip (Core ML)", up.notes


@pytest.mark.parametrize("plan", [Plan(grain=1), Plan(deband=True), Plan(grain=2, deband=True), Plan()])
def test_finishing_keeps_levels(plan):
    """Size, banding fix and grain must not shift brightness or colour (a wrong range would lift the blacks)."""
    frame = ramp16(lo=0.1, hi=0.9)
    for target in ((640, 64), (1280, 128)):
        out = engine._finish_frame(frame, plan, target).astype(np.float64)
        assert out.shape == (target[1], target[0], 3)
        ref = np.linspace(0.1 * 65535, 0.9 * 65535, target[0])
        err = (out.mean(axis=(0, 2)) - ref)[16:-16] / 257
        assert abs(err.mean()) < 0.15 and np.abs(err).max() < (4.5 if plan.grain else 1.0)   # grain is random
    patch = np.zeros((32, 96, 3), np.uint16)
    patch[:, :32], patch[:, 32:64], patch[:, 64:] = (60000, 5000, 5000), (5000, 60000, 5000), (5000, 5000, 60000)
    out = engine._finish_frame(patch, Plan(deband=True), (96, 32)).astype(int)
    for i, colour in enumerate(((60000, 5000, 5000), (5000, 60000, 5000), (5000, 5000, 60000))):
        assert np.abs(out[16, i * 32 + 16] - colour).max() < 40       # strong colours come back the same


def test_grain_is_fine_and_on_brightness_only():
    frame = ramp16(lo=0.4, hi=0.6, h=128)
    clean = engine._finish_frame(frame, Plan(), (640, 128)).astype(np.float64)
    fine = engine._finish_frame(frame, Plan(grain=1), (640, 128), seed=1).astype(np.float64)
    filmic = engine._finish_frame(frame, Plan(grain=2), (640, 128), seed=1).astype(np.float64)
    n1, n2 = (fine - clean) / 257, (filmic - clean) / 257
    assert 1.5 < n1.std() < 5 and n2.std() > n1.std() * 1.6
    assert np.abs(n1[..., 0] - n1[..., 1]).mean() < 0.1 and np.abs(n1[..., 1] - n1[..., 2]).mean() < 0.1  # no colour speckle
    assert len(np.unique(fine[..., 1])) > 2000                        # the grain lies on 16-bit steps, not 8-bit ones
    again = engine._finish_frame(frame, Plan(grain=1), (640, 128), seed=1)
    assert np.array_equal(again, fine.astype(np.uint16))              # the same seed, the same grain (previews)


def test_banding_fix_softens_steps():
    x = (np.linspace(60, 80, 640) // 2 * 2)                           # a slope made of 2-level steps, 64 px wide
    frame = (x[None, :, None] * np.ones((96, 1, 3)) * 257).astype(np.uint16)
    plain = engine._finish_frame(frame, Plan(), (640, 96)).astype(np.float64).mean(axis=(0, 2)) / 257
    fixed = engine._finish_frame(frame, Plan(deband=True), (640, 96)).astype(np.float64).mean(axis=(0, 2)) / 257
    assert np.abs(np.diff(plain)).max() > 1.9                         # the hard steps
    assert np.abs(np.diff(fixed)).max() < 1.0                         # are ramps now
    assert abs(fixed.mean() - plain.mean()) < 0.1


# ---------------------------------------------------------------- whole jobs

def test_image_end_to_end(tmp_path):
    src = tmp_path / "still.png"
    rng = np.random.default_rng(0)
    Image.fromarray(rng.integers(0, 255, (30, 40, 3), dtype=np.uint8)).save(src)
    logs = []
    r = engine.run(src, Plan(size="2x", deliver="png", denoise=1, grain=1), tmp_path / "out", log=logs.append)
    out = Image.open(r["output"])
    assert out.size == (80, 60) and (r["width"], r["height"]) == (80, 60)
    assert r["output"].endswith("still - Clearline 80x60.png")
    assert [line.split(":")[0].split(" ")[0] for line in logs][:2] == ["Reading", "Cleaning"]
    assert logs[-1].startswith("Done.")
    assert any(line.startswith("Upscaling") for line in logs) and any(line.startswith("Finishing") for line in logs)
    assert (tmp_path / "out" / "Clearline report.txt").is_file()
    # 16-bit TIFF
    r = engine.run(src, Plan(size="2x", deliver="tiff"), tmp_path / "out", log=lambda s: None)
    assert r["output"].endswith(".tif")
    with av.open(r["output"]) as c:
        s = c.streams.video[0]
        assert s.codec_context.pix_fmt.startswith("rgb48") and (s.width, s.height) == (80, 60)
    deep, _, was_deep = engine._load_image(r["output"])
    assert was_deep and (deep % 257 != 0).mean() > 0.5                # real 16-bit numbers, not 8-bit ones padded


def test_16_bit_pictures_stay_16_bit(tmp_path):
    src = tmp_path / "deep.png"
    frame = ramp16(w=80, h=40, lo=0.30, hi=0.32)                      # a slope of 80 steps inside 5 8-bit levels
    engine._save_image(frame, None, src, "png", deep=True)
    assert engine._is_deep(src) and not engine._is_deep(__file__)
    back, alpha, deep = engine._load_image(str(src))
    assert deep and alpha is None and np.array_equal(back, frame)     # read without losing a bit
    r = engine.run(src, Plan(size="2x", deliver="png"), tmp_path / "out", log=lambda s: None)
    out, _, deep = engine._load_image(r["output"])
    assert deep and out.shape == (80, 160, 3)
    assert len(np.unique(out[40, :, 1])) > 60                         # the slope is still smooth, not 5 flat bands


def test_picture_with_transparency_keeps_it(tmp_path):
    src = tmp_path / "logo.png"
    im = Image.fromarray(natural_picture(40, 30)).convert("RGBA")
    im.putalpha(Image.linear_gradient("L").resize((40, 30)))
    im.save(src)
    for deliver in ("png", "tiff"):
        r = engine.run(src, Plan(size="2x", deliver=deliver), tmp_path / "out", log=lambda s: None)
        with av.open(r["output"]) as c:
            assert "a" in c.streams.video[0].codec_context.pix_fmt     # rgba / rgba64
    out = Image.open(tmp_path / "out" / "logo - Clearline 80x60.png")
    a = np.asarray(out.getchannel("A")).astype(int)
    assert a[2].mean() < 30 and a[-3].mean() > 225                     # the fade is still there


def test_nothing_to_enlarge_means_no_ai(tmp_path, monkeypatch):
    monkeypatch.setitem(engine.BOXES, "1080p", (64, 48))               # pretend 64x48 is the finished size
    clip = make_clip(tmp_path / "c.mp4", size="64x48", audio=False)
    logs = []
    r = engine.run(clip, Plan(size="1080p", deliver="h264", deband=True), tmp_path / "out", log=logs.append)
    assert (r["passes"], r["model"], r["provider"]) == (0, "", "processor")
    assert (r["width"], r["height"], r["frames"]) == (64, 48, 24)
    assert any(line.startswith("Upscaling: not needed") for line in logs)
    assert "no AI upscale needed" in (tmp_path / "out" / "Clearline report.txt").read_text()


@pytest.mark.parametrize("deliver,codec,pix", [("prores", "prores", "yuv422p10le"), ("h264", "h264", "yuv420p"),
                                               ("h265", "hevc", "yuv420p10le")])
def test_video_end_to_end(tmp_path, deliver, codec, pix):
    clip = make_clip(tmp_path / "clip.mp4", size="64x48", rate=25)
    seen = []
    logs = []
    r = engine.run(clip, Plan(size="2x", deliver=deliver, grain=1 if deliver == "h264" else 0,
                              deflicker=deliver == "prores", denoise=1),
                   tmp_path / "out", log=logs.append, progress=lambda p, d: seen.append((p, d)))
    assert r["frames"] == 25 and (r["width"], r["height"]) == (128, 96)
    with av.open(r["output"]) as c:
        v = c.streams.video[0]
        assert v.codec_context.name == codec and v.codec_context.pix_fmt == pix
        assert (v.width, v.height) == (128, 96)
        assert float(v.average_rate) == 25
        assert len(c.streams.audio) == 1
    assert count_frames(r["output"]) == 25
    assert seen and seen[-1][0] == 1.0 and "frame 25 of 25" in seen[-1][1]
    starts = [line.split()[0].rstrip(":") for line in logs]
    for word in ("Reading", "Cleaning", "Upscaling", "Finishing"):
        assert word in starts
    assert logs[-1].startswith("Done.")
    assert r["output"].endswith(".mov" if deliver == "prores" else ".mp4")
    assert not list((tmp_path / "out").glob(".*part*"))


def test_video_without_sound_and_odd_size(tmp_path):
    clip = make_clip(tmp_path / "odd.mp4", size="66x50", audio=False, rate=24, extra_vf="scale=65:49", pix="yuv444p")
    r = engine.run(clip, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lambda s: None)
    assert (r["width"], r["height"]) == (130, 98)
    with av.open(r["output"]) as c:
        assert not c.streams.audio and (c.streams.video[0].width, c.streams.video[0].height) == (130, 98)


def test_cancel_stops_and_cleans_up(tmp_path):
    clip = make_clip(tmp_path / "long.mp4", size="160x90", seconds=4)
    cancel = threading.Event()

    def progress(part, detail):
        if part > 0.05:
            cancel.set()
    with pytest.raises(engine.Cancelled):
        engine.run(clip, Plan(size="2x", deliver="prores"), tmp_path / "out", log=lambda s: None,
                   progress=progress, cancel=cancel)
    assert list((tmp_path / "out").iterdir()) == []


def test_run_records_speed(tmp_path):
    from clearline.brain import Memory
    clip = make_clip(tmp_path / "c.mp4", size="160x90", audio=False)
    r = engine.run(clip, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lambda s: None)
    assert Memory().speed(r["provider"], "natural") > 0      # whichever device did the work


def test_preview_sizes(tmp_path):
    clip = make_clip(tmp_path / "c.mp4", size="64x48")
    before, after = engine.preview(clip, Plan(size="2x", grain=1))
    assert before.size == after.size == (128, 96)
    assert np.asarray(after).std() > 5
    before, after = engine.preview(clip, Plan(size="4x"), at=0.2)
    assert before.size == after.size == (256, 192)
    Image.new("RGB", (40, 30), "blue").save(tmp_path / "p.png")
    before, after = engine.preview(tmp_path / "p.png", Plan(size="2x"))
    assert before.size == after.size == (80, 60)
    assert np.asarray(after)[..., 2].mean() > 200


def test_cli_think_and_upscale(tmp_path, capsys):
    from clearline.__main__ import main
    clip = make_clip(tmp_path / "c.mp4", size="64x48")
    assert main(["think", str(clip)]) == 0
    assert "Plan:" in capsys.readouterr().out
    assert main(["upscale", str(clip), "-o", str(tmp_path / "o"), "--auto", "--size", "2x", "--deliver", "h264"]) == 0
    assert list((tmp_path / "o").glob("c - Clearline 128x96.mp4"))
    assert main(["preview", str(clip), "-o", str(tmp_path / "p.png"), "--size", "2x"]) == 0
    assert Image.open(tmp_path / "p.png").size[1] == 96
    assert main(["upscale", str(tmp_path / "nothing.mp4"), "-o", str(tmp_path / "o")]) == 1


def colour_tags(path):
    with av.open(str(path)) as c:
        cc = c.streams.video[0].codec_context
        return cc.color_primaries, cc.color_trc, cc.colorspace, cc.color_range


@pytest.mark.parametrize("deliver", ["prores", "h264", "h265"])
def test_colour_tags_are_complete(tmp_path, deliver):
    """A master with 'unknown' colour is flagged at quality control and shown wrongly by some players."""
    clip = make_clip(tmp_path / "c.mp4", size="64x48", audio=False)
    r = engine.run(clip, Plan(size="2x", deliver=deliver), tmp_path / "out", log=lambda s: None)
    assert colour_tags(r["output"]) == (1, 1, 1, 1)                    # BT.709 primaries, curve, matrix; video range


def test_prores_is_really_10_bit(tmp_path):
    clip = make_clip(tmp_path / "c.mp4", size="96x64", audio=False)
    r = engine.run(clip, Plan(size="2x", deliver="prores"), tmp_path / "out", log=lambda s: None)
    with av.open(r["output"]) as c:
        frame = next(c.decode(video=0))
        y = frame.to_ndarray(format="yuv422p10le")[:frame.height]
    assert (y % 4 != 0).mean() > 0.4                                   # 8-bit data in a 10-bit file would be 0


def test_hdr_colour_is_kept(tmp_path):
    hdr = tmp_path / "hdr.mp4"
    subprocess.run([engine.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x48:r=24:d=0.5",
                    "-vf", "format=yuv420p10le,setparams=color_primaries=bt2020:color_trc=smpte2084:colorspace=bt2020nc",
                    "-c:v", "libx265", "-x265-params", "log-level=error", "-preset", "ultrafast", str(hdr)], check=True)
    info = engine._video_info(str(hdr))
    assert info["wide"] and info["hdr"] and info["trc"] == "smpte2084"
    logs = []
    r = engine.run(hdr, Plan(size="2x", deliver="h264"), tmp_path / "out", log=logs.append)
    with av.open(r["output"]) as c:
        assert c.streams.video[0].codec_context.name == "hevc"         # 8-bit H.264 cannot carry HDR
    assert colour_tags(r["output"])[:3] == (9, 16, 9)                  # BT.2020, PQ, BT.2020 matrix
    assert "HDR" in logs[0] and "HDR" in (tmp_path / "out" / "Clearline report.txt").read_text()
    r = engine.run(hdr, Plan(size="2x", deliver="prores"), tmp_path / "out", log=lambda s: None)
    assert colour_tags(r["output"])[:3] == (9, 16, 9)


def test_stretched_pixels_come_out_square(tmp_path):
    """Old wide-screen tape stores narrow pixels: the result has the shape it is shown at, in square pixels."""
    tape = tmp_path / "tape.mp4"
    subprocess.run([engine.ffmpeg_exe(), "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=72x58:r=25:d=0.4",
                    "-vf", "setsar=64/45", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    str(tape)], check=True)
    m = engine.probe(tape)
    assert (m.width, m.height) == (104, 58)                            # 72 x 64/45 = 102.4, rounded up to even
    assert engine._video_info(str(tape))["stored"] == (72, 58)
    r = engine.run(tape, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lambda s: None)
    assert (r["width"], r["height"]) == (208, 116)
    with av.open(r["output"]) as c:
        v = c.streams.video[0]
        assert (v.width, v.height) == (208, 116) and v.sample_aspect_ratio in (None, 1)
    before, after = engine.preview(tape, Plan(size="2x"))
    assert before.size == after.size == (208, 116)


def test_shipped_models_are_there_and_small():
    for name, spec in engine.MODELS.items():
        f = engine.MODEL_DIR / spec["file"]
        assert f.is_file() and f.stat().st_size < 8_000_000, name
        assert spec["credit"]
