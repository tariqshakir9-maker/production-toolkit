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


def test_model_input_size():
    m = media(1280, 720)
    assert engine.model_input_size(m, Plan(quality="fast")) == (960, 540)       # 4x lands on 4K
    assert engine.model_input_size(m, Plan(quality="best")) == (1280, 720)      # the source itself
    assert engine.model_input_size(media(3840, 2160), Plan(quality="best"))[0] <= 1920  # capped
    assert engine.model_input_size(media(64, 48), Plan(size="2x")) == (32, 24)


def test_plan_round_trip():
    p = Plan(size="1080p", quality="best", ai_strength=0.6, denoise=2, deblock=True, grain=1, deliver="h265")
    d = p.to_dict()
    assert Plan.from_dict(d) == p
    assert Plan.from_dict({**d, "unknown": 1}) == p
    q = Plan.from_dict({"denoise": "7", "ai_strength": 3, "deblock": "true", "grain": "x"})
    assert q.denoise == 2 and q.ai_strength == 1.0 and q.deblock is True and q.grain == 0
    assert Plan.from_dict(None) == Plan()


def test_grid_covers_with_overlap():
    for n, tile, same in ((100, 384, True), (1000, 384, True), (961, 720, False), (5000, 256, True)):
        starts, size = engine._grid(n, tile, 32, same)
        covered = np.zeros(n, bool)
        for s in starts:
            covered[s:s + size] = True
        assert covered.all() and starts[0] == 0
        if same:
            assert size == tile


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

def test_upscaler_is_4x_and_keeps_colour_order():
    up = engine.get_upscaler("general")
    img = np.zeros((40, 52, 3), np.uint8)
    img[:, :, 0] = 220                      # red picture
    out = up.upscale(img)
    assert out.shape == (160, 208, 3)
    assert out[..., 0].mean() > 150 and out[..., 2].mean() < 60
    assert up.provider == "processor"


def test_tiles_leave_no_seams(monkeypatch):
    """Tiled (as on a graphics card: fixed tiles) and whole-picture results match closely."""
    rng = np.random.default_rng(3)
    base = np.asarray(Image.fromarray(rng.integers(0, 255, (24, 36, 3), dtype=np.uint8)).resize((200, 150), Image.BICUBIC))
    up = engine.Upscaler("general")
    whole = up.upscale(base).astype(int)
    monkeypatch.setitem(engine.Upscaler.GPU_TILE, "general", 128)
    monkeypatch.setattr(up, "provider_id", "FakeGPU")       # fixed-size tiles path
    monkeypatch.setattr(up, "_run", lambda x: up.session.run(None, {"image": x})[0])
    tiled = up.upscale(base).astype(int)
    diff = np.abs(whole - tiled)
    assert diff.mean() < 0.5 and np.percentile(diff, 99.5) <= 3


def test_blend_strength():
    ai = np.full((8, 8, 3), 200, np.uint8)
    small = np.full((2, 2, 3), 100, np.uint8)
    assert engine.blend(ai, small, 1.0) is ai
    mid = engine.blend(ai, small, 0.5)
    assert abs(int(mid.mean()) - 150) <= 1
    assert abs(int(engine.blend(ai, small, 0.0).mean()) - 100) <= 1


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
    engine.run(clip, Plan(size="2x", deliver="h264"), tmp_path / "out", log=lambda s: None)
    assert Memory().speed("processor", "general", "fast") > 0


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


def _tiny_fixed_model(path, size=16):
    """A stand-in 4x model with a fixed 16x16 input (like the downloaded "finest" one before conversion)."""
    onnx = pytest.importorskip("onnx")
    from onnx import TensorProto, helper
    x = helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, size, size])
    y = helper.make_tensor_value_info("upscaled_image", TensorProto.FLOAT, [1, 3, size * 4, size * 4])
    scales = helper.make_tensor("scales", TensorProto.FLOAT, [4], [1, 1, 4, 4])
    node = helper.make_node("Resize", ["image", "", "scales"], ["upscaled_image"], mode="nearest")
    model = helper.make_model(helper.make_graph([node], "tiny", [x], [y], [scales]),
                              opset_imports=[helper.make_opsetid("", 13)], ir_version=8)
    onnx.save(model, str(path))
    return path


def test_fixed_size_model_runs_in_tiles_and_can_be_made_dynamic(tmp_path, monkeypatch):
    fixed = _tiny_fixed_model(tmp_path / "fixed.onnx")
    monkeypatch.setattr(engine, "GENERAL_MODEL", fixed)
    up = engine.Upscaler("general")
    assert up.fixed == 16
    img = np.random.default_rng(1).integers(0, 255, (30, 41, 3), dtype=np.uint8)
    out = up.upscale(img)
    expect = img.repeat(4, axis=0).repeat(4, axis=1)
    assert out.shape == expect.shape and np.abs(out.astype(int) - expect).max() <= 1
    assert engine._make_dynamic(fixed, tmp_path / "dynamic.onnx")
    monkeypatch.setattr(engine, "GENERAL_MODEL", tmp_path / "dynamic.onnx")
    assert engine.Upscaler("general").fixed is None
