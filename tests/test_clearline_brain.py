"""Clearline's thinking tool: each detector reacts the right way, plans follow findings, memory learns."""
from __future__ import annotations

import io
import json
import subprocess

import numpy as np
import pytest
from PIL import Image, ImageFilter, PngImagePlugin

from clearline import brain, engine
from clearline.brain import Memory
from clearline.engine import Media, Plan


@pytest.fixture(autouse=True)
def _own_home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARLINE_HOME", str(tmp_path / "home"))


RNG = np.random.default_rng(7)


def scene(h=240, w=320):
    """A made-up picture: a smooth slope, two flat boxes and a patch of natural-looking texture."""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    g = 40 + 150 * x / w + 15 * np.sin(y / 29)
    g[60:140, 40:140] = 205
    g[150:210, 180:300] = 55
    tex = np.asarray(Image.fromarray(RNG.integers(0, 255, (h, w), dtype=np.uint8)).filter(
        ImageFilter.GaussianBlur(1.0))).astype(np.float32)
    g[:, : w // 4] = 60 + (tex[:, : w // 4] - 128) * 1.5
    return np.clip(g, 0, 255)


def u8(g):
    return np.clip(np.round(g), 0, 255).astype(np.uint8)


def jpeg(g, quality):
    buf = io.BytesIO()
    Image.fromarray(u8(g)).save(buf, "JPEG", quality=quality)
    return np.asarray(Image.open(buf).convert("L")).astype(np.float32)


def ffmpeg(*args):
    subprocess.run([engine.ffmpeg_exe(), "-v", "error", "-y", *args], check=True)


# ---------------------------------------------------------------- detectors on made-up pictures

def test_noise_follows_added_noise():
    base = scene()
    sig = [brain.noise_sigma(u8(base + RNG.normal(0, s, base.shape))) for s in (0, 1, 2, 4, 8)]
    assert sig == sorted(sig)
    assert sig[0] < 0.5
    assert abs(sig[2] - 2) < 0.6 and abs(sig[3] - 4) < 1.0 and abs(sig[4] - 8) < 1.6


def test_blockiness_sees_heavy_jpeg():
    noisy = scene() + RNG.normal(0, 3, (240, 320))
    clean_ratio = brain.blockiness_ratio(jpeg(noisy, 95))
    blocky_ratio = brain.blockiness_ratio(jpeg(noisy, 10))
    assert clean_ratio < 1.1 < 1.5 < blocky_ratio


def test_sharpness_falls_with_blur():
    img = Image.fromarray(u8(scene()))
    vals = [brain.sharpness_ratio(np.asarray(img.filter(ImageFilter.GaussianBlur(r))).astype(np.float32))
            if r else brain.sharpness_ratio(np.asarray(img).astype(np.float32)) for r in (0, 1, 2, 3)]
    assert vals == sorted(vals, reverse=True)
    assert vals[0] > 0.8 and vals[3] < 0.5
    upscaled = img.resize((160, 120), Image.LANCZOS).resize((320, 240), Image.LANCZOS)
    assert brain.sharpness_ratio(np.asarray(upscaled).astype(np.float32)) < vals[0] - 0.1


def test_banding_sees_posterised_slopes_only():
    base = scene()
    assert brain.banding_score(u8(np.round(base / 12) * 12)) > 0.6
    assert brain.banding_score(u8(base)) < 0.2
    assert brain.banding_score(u8(base + RNG.normal(0, 2, base.shape))) < 0.2


def test_comb_sees_interlacing_on_movement():
    def frame(shift):
        g = scene().copy()
        g[100:180, 60 + shift:150 + shift] = 235
        return g
    progressive = frame(0)
    woven = progressive.copy()
    woven[1::2] = frame(10)[1::2]          # the second field was filmed a moment later
    assert brain.comb_ratio(u8(progressive)) < 1.5
    assert brain.comb_ratio(u8(woven)) > 4
    assert brain.comb_ratio(u8(scene() + RNG.normal(0, 6, (240, 320)))) < 2


def test_flicker_ignores_fades_and_movement():
    base = scene()
    alternate = [u8(base + (3 if i % 2 else -3)) for i in range(5)]
    fade = [u8(base + 3 * i) for i in range(5)]
    moving = [u8(np.roll(base, 4 * i, axis=1)) for i in range(5)]
    assert brain.flicker_scores([alternate])[0] > 2.5
    assert brain.flicker_scores([fade])[0] < 0.1
    assert brain.flicker_scores([moving])[0] < 0.3


# ---------------------------------------------------------------- analyze() on real files

def test_analyze_clips(tmp_path):
    src = "testsrc2=s=320x240:r=25:d=2"
    enc = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", "-pix_fmt", "yuv420p"]
    ffmpeg("-f", "lavfi", "-i", src, *enc, str(tmp_path / "clean.mp4"))
    ffmpeg("-f", "lavfi", "-i", src, "-vf", "noise=alls=20:allf=t", *enc, str(tmp_path / "noisy.mp4"))
    ffmpeg("-f", "lavfi", "-i", src, "-vf", "eq=brightness='0.03*(mod(n,2)*2-1)':eval=frame", *enc,
           str(tmp_path / "flicker.mp4"))
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=50:d=2", "-vf", "tinterlace=mode=interleave_top", *enc,
           str(tmp_path / "interlaced.mp4"))
    ffmpeg("-f", "lavfi", "-i", src, "-vf", "gblur=sigma=3", *enc, str(tmp_path / "soft.mp4"))
    a = {n: brain.analyze(tmp_path / f"{n}.mp4") for n in ("clean", "noisy", "flicker", "interlaced", "soft")}
    assert a["noisy"]["noise"] > 0.55 > a["clean"]["noise"]
    assert a["flicker"]["flicker"] > 0.5 > 0.1 > a["clean"]["flicker"]
    assert a["interlaced"]["interlaced"] and not a["clean"]["interlaced"] and not a["noisy"]["interlaced"]
    assert a["soft"]["sharpness"] < 0.4 < a["clean"]["sharpness"]
    assert a["clean"]["raw"]["frames_measured"] >= 12
    assert any("noise" in n.lower() for n in a["noisy"]["notes"])
    assert any("interlaced" in n.lower() for n in a["interlaced"]["notes"])
    assert a["clean"]["media"]["width"] == 320


def test_analyze_reads_how_hard_the_encoder_squeezed(tmp_path):
    """H.264 smooths its own block edges, so no grid shows; the encoder's own figure says how hard it squeezed."""
    src = "testsrc2=s=320x240:r=25:d=2"
    for name, crf in (("fine", "12"), ("squeezed", "44")):
        ffmpeg("-f", "lavfi", "-i", src, "-c:v", "libx264", "-preset", "medium", "-crf", crf, "-pix_fmt", "yuv420p",
               str(tmp_path / f"{name}.mp4"))
    fine, squeezed = (brain.analyze(tmp_path / f"{n}.mp4") for n in ("fine", "squeezed"))
    assert fine["raw"]["encoder_qp"] < 24 < 36 < squeezed["raw"]["encoder_qp"]
    assert fine["blockiness"] < 0.5 and squeezed["blockiness"] > 0.9   # (the test pattern has a grid of its own)
    assert squeezed["flicker"] < 0.3                       # its shimmer is compression, not flicker
    assert any("compressed" in n.lower() for n in squeezed["notes"])
    plan = brain.suggest(squeezed, Memory())["plan"]
    assert plan.deblock and plan.denoise == 0 and not plan.deflicker   # compression is not noise: nothing is blurred
    Image.fromarray(u8(scene())).save(tmp_path / "p.png")  # a format that tells nothing: no figure, no harm
    assert brain.analyze(tmp_path / "p.png")["raw"]["encoder_qp"] is None


def test_analyze_sees_banding_in_a_sky(tmp_path):
    y, x = np.mgrid[0:240, 0:480].astype(np.float32)
    sky = 40 + 50 * y / 240 + 12 * x / 480                  # a slow slope
    for name, img in (("banded", np.floor(sky / 2) * 2), ("smooth", sky + RNG.uniform(-0.5, 0.5, sky.shape))):
        Image.fromarray(u8(img)).save(tmp_path / f"{name}.png")
    banded, smooth = (brain.analyze(tmp_path / f"{n}.png") for n in ("banded", "smooth"))
    assert banded["banding"] >= 0.4 and smooth["banding"] < 0.15
    assert any("banding" in n.lower() for n in banded["notes"])
    assert brain.suggest(banded, Memory())["plan"].deband and not brain.suggest(smooth, Memory())["plan"].deband


def test_analyze_picture_and_jpeg_blocks(tmp_path):
    noisy = scene(480, 640) + RNG.normal(0, 3, (480, 640))
    Image.fromarray(u8(noisy)).convert("RGB").save(tmp_path / "good.jpg", quality=95)
    Image.fromarray(u8(noisy)).convert("RGB").save(tmp_path / "bad.jpg", quality=10)
    good, bad = brain.analyze(tmp_path / "good.jpg"), brain.analyze(tmp_path / "bad.jpg")
    assert bad["blockiness"] > 0.35 > 0.1 > good["blockiness"]
    t = brain.think(tmp_path / "bad.jpg")
    assert t["plan"].deblock and t["plan"].deliver == "png"


def test_ai_likelihood_is_a_weighing_of_clues():
    soft_clean = {"noise": 0.02, "sharpness": 0.3, "flicker": 0.15, "interlaced": False}
    gritty = {"noise": 0.5, "sharpness": 0.8, "flicker": 0.0, "interlaced": True}
    no = {"camera": False, "generator": False, "c2pa": False, "prompt": False}
    ai_clip = Media("a.mp4", "video", 1280, 720, 24.0, 192, 8.0, False, "h264")
    tape = Media("t.mp4", "video", 720, 576, 25.0, 3000, 120.0, True, "mpeg2video")
    p_ai, why = brain._ai_likelihood(ai_clip, soft_clean, no)
    p_tape, _ = brain._ai_likelihood(tape, gritty, no)
    assert p_ai > 0.65 > 0.2 > p_tape
    assert why
    p_phone, _ = brain._ai_likelihood(ai_clip, soft_clean, {**no, "camera": True})
    assert p_phone < p_ai - 0.3
    p_signed, why = brain._ai_likelihood(tape, gritty, {**no, "generator": True})
    assert p_signed > p_tape and "AI generator" in why[0]


def test_png_prompt_counts_as_ai(tmp_path):
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a castle at dusk, Steps: 30")
    Image.fromarray(u8(scene())).convert("RGB").save(tmp_path / "gen.png", pnginfo=info)
    Image.fromarray(u8(scene())).convert("RGB").save(tmp_path / "plain.png")
    assert brain.analyze(tmp_path / "gen.png")["ai_generated"] > brain.analyze(tmp_path / "plain.png")["ai_generated"] + 0.3


# ---------------------------------------------------------------- planning

def findings(**kw):
    m = kw.pop("media", None) or Media("c.mp4", "video", 1280, 720, 24.0, 192, 8.0, True, "h264").__dict__
    base = {"noise": 0.05, "blockiness": 0.0, "flicker": 0.0, "sharpness": 0.6, "banding": 0.0,
            "interlaced": False, "dark": 0.05, "ai_generated": 0.2, "camera": False, "media": m,
            "notes": [], "raw": {"frames_measured": 20}}
    base.update(kw)
    return base


def test_rules_follow_findings():
    mem = Memory()
    p = brain.suggest(findings(noise=0.7, blockiness=0.5, flicker=0.5), mem)["plan"]
    assert p.denoise == 2 and p.deblock and p.deflicker and p.grain >= 1
    p = brain.suggest(findings(noise=0.3), mem)["plan"]
    assert p.denoise == 1 and not p.deblock and not p.deflicker
    s = brain.suggest(findings(ai_generated=0.85, flicker=0.2, sharpness=0.2), mem)
    assert s["plan"].deflicker and s["plan"].grain == 1 and s["plan"].ai_strength == 1.0
    assert s["plan"].model == "natural" and any("AI" in r for r in s["reasons"])
    old_tape = Media("t.mp4", "video", 720, 576, 25.0, 3000, 120.0, True, "mpeg2video").__dict__
    p = brain.suggest(findings(media=old_tape, interlaced=True, noise=0.35), mem)["plan"]
    assert p.deinterlace and p.denoise >= 1
    p = brain.suggest(findings(noise=0.02, sharpness=0.9), mem)["plan"]
    assert p.denoise == 0 and p.grain == 0 and not p.deband and p.model == "natural"
    s = brain.suggest(findings(banding=0.6), mem)
    assert s["plan"].deband and s["plan"].grain >= 1 and any("banding" in r for r in s["reasons"])
    rough = brain.suggest(findings(noise=0.8, blockiness=0.6), mem)
    assert rough["plan"].model == "smooth" and any("smooth model" in r for r in rough["reasons"])


def test_passes_follow_how_far_the_picture_grows(monkeypatch):
    mem = Memory()
    monkeypatch.setattr(brain, "speed_for", lambda model, memory: ("processor", 0.3, "measured"))
    hd = Media("c.mp4", "video", 1920, 1080, 24.0, 48, 2.0, True, "h264").__dict__
    s = brain.suggest(findings(media=hd), mem)
    assert s["plan"].quality == "fast" and not any("pass" in r for r in s["reasons"])   # twice: one pass is all
    tiny = Media("c.mp4", "video", 640, 360, 24.0, 24, 1.0, True, "h264").__dict__
    s = brain.suggest(findings(media=tiny), mem)                 # six times, and short: the second pass is worth it
    assert s["plan"].quality == "best" and any("Two passes" in r for r in s["reasons"])
    assert any("cloud engine" in r for r in s["reasons"])        # and it says honestly what 6x cannot do
    long_tiny = Media("c.mp4", "video", 640, 360, 24.0, 2400, 100.0, True, "h264").__dict__
    s = brain.suggest(findings(media=long_tiny), mem)            # six times, but long: one pass, and it says why
    assert s["plan"].quality == "fast" and any("a second pass would take" in r for r in s["reasons"])
    still = Media("p.png", "image", 640, 360, 0.0, 1, 0.0, False, "png").__dict__
    assert brain.suggest(findings(media=still), mem)["plan"].quality == "best"
    uhd = Media("c.mp4", "video", 3840, 2160, 24.0, 48, 2.0, True, "h264").__dict__
    s = brain.suggest(findings(media=uhd), mem)
    assert any("no AI upscale needed" in r for r in s["reasons"])
    assert "no upscale needed" in brain.summary(findings(media=uhd), s["plan"], s["estimate_s"])


def test_starter_rules_are_valid():
    rules = json.loads(brain.STARTER.read_text(encoding="utf-8"))["rules"]
    plan_fields = set(Plan().to_dict())
    assert len(rules) >= 6
    for r in rules:
        assert r["reason"] and r["when"]
        assert set(r.get("set", {})) | set(r.get("min", {})) <= plan_fields


def test_think_summary_and_estimate(tmp_path):
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=160x90:r=24:d=1", "-f", "lavfi", "-i", "sine=d=1",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(tmp_path / "c.mp4"))
    t = brain.think(tmp_path / "c.mp4")
    assert isinstance(t["plan"], Plan) and t["plan"].deliver == "prores"
    assert "Plan:" in t["summary"] and "on this computer" in t["summary"]
    assert t["summary"].startswith("160x90, 24 fps, 1 s")
    assert t["estimate_s"] > 0 and 0.3 <= t["confidence"] <= 0.95 and t["learned_from"] == 0
    assert t["reasons"]


def test_friendly_time():
    assert brain.friendly_time(20) == "Under a minute"
    assert brain.friendly_time(70) == "About a minute"
    assert brain.friendly_time(6 * 60 + 10) == "About 6 minutes"
    assert brain.friendly_time(80 * 60) == "About 1 hour 20 minutes"
    assert brain.friendly_time(2 * 3600) == "About 2 hours"


# ---------------------------------------------------------------- memory

def test_two_agreeing_similar_clips_override():
    mem = Memory()
    f = findings(ai_generated=0.8, sharpness=0.3)
    first = brain.suggest(f, mem)["plan"]
    assert first.grain == 1
    mem.remember(findings(ai_generated=0.78, sharpness=0.32), Plan(grain=2, ai_strength=0.7), "changed")
    assert brain.suggest(f, mem)["plan"].grain == 1          # one case is not enough
    mem.remember(findings(ai_generated=0.82, sharpness=0.28), Plan(grain=2, ai_strength=0.7), "kept")
    over, n = mem.suggest_adjustments(f)
    assert n == 2 and over["grain"] == 2 and over["ai_strength"] == 0.7
    s = brain.suggest(f, Memory())                           # also read back from disk
    assert s["plan"].grain == 2 and s["plan"].ai_strength == 0.7 and s["learned_from"] == 2
    assert any("Learned from 2 similar clips" in r for r in s["reasons"])


def test_dissimilar_clips_do_not_override():
    mem = Memory()
    for _ in range(3):
        mem.remember(findings(noise=0.9, blockiness=0.8, ai_generated=0.05, sharpness=0.9), Plan(grain=2), "kept")
    over, n = mem.suggest_adjustments(findings(ai_generated=0.8, sharpness=0.3))
    assert n == 0 and "grain" not in over


def test_redo_counts_against():
    mem = Memory()
    f = findings(noise=0.4)
    mem.remember(f, Plan(denoise=2), "kept")
    mem.remember(f, Plan(denoise=2), "kept")
    mem.remember(f, Plan(denoise=2), "redo")
    mem.remember(f, Plan(denoise=2), "redo")
    mem.remember(f, Plan(denoise=2), "redo")
    over, _ = mem.suggest_adjustments(f)
    assert over.get("denoise") != 2


def test_delivery_habit():
    mem = Memory()
    for i in range(3):
        mem.remember(findings(noise=0.1 * i), Plan(deliver="h264"), "kept")
    assert brain.suggest(findings(noise=0.6), mem)["plan"].deliver == "h264"
    image = Media("p.png", "image", 1024, 1024, 0.0, 1, 0.0, False, "png").__dict__
    assert brain.suggest(findings(media=image), mem)["plan"].deliver == "png"   # pictures keep their own


def test_corrupted_memory_starts_fresh(tmp_path):
    path = tmp_path / "home" / "memory.json"
    path.parent.mkdir(parents=True)
    path.write_text("{ this is not json", encoding="utf-8")
    mem = Memory()
    assert mem.count() == 0
    assert (tmp_path / "home" / "memory.json.bak").read_text(encoding="utf-8").startswith("{ this")
    mem.remember(findings(), Plan(), "kept")
    assert Memory().count() == 1
    path.write_text(json.dumps({"cases": "nonsense"}), encoding="utf-8")
    assert Memory().count() == 0
    with pytest.raises(ValueError):
        mem.remember(findings(), Plan(), "maybe")


def test_memory_is_capped(monkeypatch):
    monkeypatch.setattr(brain, "MAX_CASES", 5)
    mem = Memory()
    for i in range(8):
        mem.remember(findings(noise=i / 10), Plan(), "kept")
    assert Memory().count() == 5


def test_speed_learning_feeds_the_estimate(monkeypatch):
    monkeypatch.setattr(brain, "measured_speed", lambda model="natural", measure=False: None)   # model not started
    from clearline import steady
    monkeypatch.setattr(steady, "frame_seconds", lambda w, h: 0.0)   # calming shimmer has its own tests
    mem = Memory()
    m = Media("c.mp4", "video", 1280, 720, 24.0, 240, 10.0, True, "h264")
    plan = Plan()
    provider = engine.likely_provider()
    work = 240 * 1280 * 720 / 1e6                      # megapixels of source the model reads (one pass)
    finish = 240 * 3840 * 2160 / 1e6 * brain.FINISH_S_PER_MP
    assert brain.estimate(m, plan, mem) == pytest.approx(
        brain.OVERHEAD_S + work / brain.default_speed(provider, "natural") + finish, rel=0.01)
    mem.record_speed(provider, "natural", 2.0)
    learned = brain.estimate(m, plan, Memory())
    assert learned == pytest.approx(brain.OVERHEAD_S + work / 2.0, rel=0.01)   # whole-job speed: nothing to add
    mem.record_speed(provider, "natural", 1.0)         # running average
    assert Memory().speed(provider, "natural") == pytest.approx(1.5)
    assert Memory().speed(provider, "smooth") == pytest.approx(1.5 / brain.MODEL_COST["smooth"])  # a fair guess
    assert brain.estimate(m, Plan(quality="best"), mem) > learned * 4          # the second pass is 4x more work
    assert brain.estimate(m, Plan(model="smooth"), mem) > learned * 2
    big = Media("c.mp4", "video", 3840, 2160, 24.0, 240, 10.0, True, "h264")
    assert brain.estimate(big, plan, mem) < learned                           # nothing to enlarge: no AI time


def test_a_timed_tile_beats_a_guess(monkeypatch):
    """Before any job has run, the estimate uses the speed the model measured on this computer."""
    m = Media("c.mp4", "video", 1280, 720, 24.0, 240, 10.0, True, "h264")
    monkeypatch.setattr(brain, "measured_speed",
                        lambda model="natural", measure=False: ("processor", 0.05) if model == "natural" else None)
    assert brain.speed_for("natural", Memory()) == ("processor", pytest.approx(0.05 * brain.MEASURED_SHARE), "measured")
    assert brain.speed_for("smooth", Memory())[1] == pytest.approx(0.05 * brain.MEASURED_SHARE / brain.MODEL_COST["smooth"])
    slow = brain.estimate(m, Plan(), Memory())
    assert slow > 240 * 1280 * 720 / 1e6 / 0.05                               # a slow computer is told the truth
    mem = Memory()
    mem.record_speed("processor", "natural", 0.5)                              # a finished job knows better still
    assert brain.speed_for("natural", mem) == ("processor", 0.5, "learned")
