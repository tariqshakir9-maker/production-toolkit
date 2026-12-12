"""Clearline's fal.ai route, fully offline: fal_client and the downloader are faked."""
from __future__ import annotations

import shutil
import threading
from pathlib import Path

import fal_client
import pytest

from clearline import cloud, keys

Media, Plan = cloud.Media, cloud.Plan


def _video(w=1280, h=720, fps=24.0, seconds=10.0, audio=False, path="clip.mp4"):
    return Media(path=path, kind="video", width=w, height=h, fps=fps,
                 frames=int(round(fps * seconds)), duration=seconds, has_audio=audio, codec="h264")


def _image(w=1024, h=576, path="still.png"):
    return Media(path=path, kind="image", width=w, height=h, fps=0.0, frames=1, duration=0.0,
                 has_audio=False, codec="png")


@pytest.fixture(autouse=True)
def _fast(monkeypatch, tmp_path):
    monkeypatch.setattr(cloud, "POLL_S", 0)
    monkeypatch.setenv("CLEARLINE_HOME", str(tmp_path / "home"))


# ------------------------------------------------------------------ catalogue
def test_catalogue_is_complete():
    ids = [m["id"] for m in cloud.MODELS]
    assert len(ids) == len(set(ids))
    for kind in ("video", "image"):
        assert sum(1 for m in cloud.MODELS if m["kind"] == kind and m["recommended"]) == 1
    for m in cloud.MODELS:
        for f in ("id", "name", "endpoint", "kind", "what", "price_note", "max_output"):
            assert m[f], (m["id"], f)
        assert any(k in m for k in ("usd_per_second", "usd_per_megapixel", "usd_per_24mp",
                                    "usd_per_image"))
    assert cloud.recommended("video")["endpoint"] == "topaz/upscale/video/generative"


# ---------------------------------------------------------------- costs
def test_cost_estimates_follow_fal_prices():
    v = _video()                                   # 720p, 24 fps, 10 s -> 4K is 3x
    p = Plan()
    assert cloud.estimate_cost(v, "topaz-starlight", p) == pytest.approx(2.60)
    assert cloud.estimate_cost(v, "topaz-proteus", p) == pytest.approx(0.60)
    assert cloud.estimate_cost(v, "topaz-astra", p) == pytest.approx(5.00)
    assert cloud.estimate_cost(v, "flux-video", p) == pytest.approx(3.30)
    # megapixel pricing: 3840x2160 x 240 frames
    assert cloud.estimate_cost(v, "seedvr2-video", p) == pytest.approx(3840 * 2160 * 240 / 1e6 * 0.001, abs=0.01)
    assert cloud.estimate_cost(v, "realesrgan-video", p) == pytest.approx(3840 * 2160 * 240 / 1e6 * 0.0008, abs=0.01)
    # 1080p delivery is the cheaper tier; 60 fps doubles
    assert cloud.estimate_cost(v, "topaz-starlight", Plan(size="1080p")) == pytest.approx(1.20)
    assert cloud.estimate_cost(_video(fps=60), "topaz-starlight", p) == pytest.approx(5.20)
    # stills
    assert cloud.estimate_cost(_image(), "topaz-image", p) == pytest.approx(0.08)
    assert cloud.estimate_cost(_image(), "recraft-crisp", p) == pytest.approx(0.004)
    assert cloud.estimate_cost(_image(), "seedvr2-image", p) < 0.01
    with pytest.raises(cloud.CloudError):
        cloud.estimate_cost(_image(), "topaz-starlight", p)


# ------------------------------------------------------------ factor mapping
def test_factor_reaches_the_delivery_size():
    star = cloud.model_by_id("topaz-starlight")
    fit = cloud.plan_factor(_video(), Plan(), star)
    assert fit["target"] == (3840, 2160) and fit["factor"] == 3.0
    assert fit["model_size"] == (3840, 2160) and fit["local_step"] == ""
    # odd source: asks a touch more and lets this computer scale down
    fit = cloud.plan_factor(_video(w=1000, h=562), Plan(), star)
    assert fit["model_size"][0] >= fit["target"][0] and fit["model_size"][1] >= fit["target"][1]
    # SD to 4K needs 4.5x: Topaz stops at 4x, the last step is done here
    fit = cloud.plan_factor(_video(w=640, h=480), Plan(), star)
    assert fit["factor"] == 4.0 and fit["local_step"] == "up"
    # FLUX's smallest step is 1.5x: a 1080p -> 1080p-box job overshoots, then scales down
    fit = cloud.plan_factor(_video(w=1280, h=720), Plan(size="1080p"), cloud.model_by_id("flux-video"))
    assert fit["factor"] == 1.5 and fit["local_step"] == ""
    # SeedVR's 2x plan, portrait clip
    fit = cloud.plan_factor(_video(w=720, h=1280), Plan(), cloud.model_by_id("seedvr2-video"))
    assert fit["target"] == (2160, 3840) and fit["factor"] == 3.0
    args = cloud._arguments(cloud.model_by_id("realesrgan-video"), "https://x/v.mp4", 3.0)
    assert args == {"video_url": "https://x/v.mp4", "scale": 3.0}


def test_limits_are_checked_before_sending(tmp_path):
    f = tmp_path / "long.mp4"
    f.write_bytes(b"0" * 10)
    with pytest.raises(cloud.CloudError, match="20 seconds"):
        cloud._check_limits(_video(seconds=45, path=str(f)), cloud.model_by_id("flux-video"))
    cloud._check_limits(_video(seconds=45, path=str(f)), cloud.model_by_id("topaz-starlight"))


# --------------------------------------------------------------- fake fal
class FakeHandle:
    def __init__(self, statuses, result):
        self.statuses = list(statuses)
        self.result = result
        self.cancelled = False

    def status(self, with_logs=False):
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def get(self):
        return self.result

    def cancel(self):
        self.cancelled = True


class FakeClient:
    def __init__(self, handle, upload_error=None, on_upload=None):
        self.handle, self.upload_error, self.on_upload = handle, upload_error, on_upload
        self.submitted = None
        self.uploaded = None

    def upload_file(self, path):
        if self.upload_error:
            raise self.upload_error
        self.uploaded = Path(path)
        if self.on_upload:
            self.on_upload()
        return "https://fal.media/files/up/" + Path(path).name

    def submit(self, endpoint, arguments):
        self.submitted = (endpoint, arguments)
        return self.handle


def _statuses():
    return [fal_client.Queued(position=2),
            fal_client.InProgress(logs=[{"message": "Upscaling frames 40%"}]),
            fal_client.InProgress(logs=[{"message": "Upscaling frames 90%"}]),
            fal_client.Completed(logs=None, metrics={})]


def _write_video(path: Path, w, h, frames=6, fps=24, audio=False):
    import av
    import numpy as np
    with av.open(str(path), "w") as c:
        s = c.add_stream("mpeg4", rate=fps)
        s.width, s.height, s.pix_fmt = w, h, "yuv420p"
        a = None
        if audio:
            a = c.add_stream("aac", rate=48000)
        for i in range(frames):
            img = np.full((h, w, 3), (i * 30) % 255, dtype=np.uint8)
            for p in s.encode(av.VideoFrame.from_ndarray(img, format="rgb24")):
                c.mux(p)
        for p in s.encode():
            c.mux(p)
        if a is not None:
            frame = av.AudioFrame.from_ndarray(np.zeros((1, 1024 * 12), dtype=np.float32),
                                               format="fltp", layout="mono")
            frame.sample_rate = 48000
            for p in a.encode(frame):
                c.mux(p)
            for p in a.encode():
                c.mux(p)


def _have_ffmpeg():
    exe = cloud.ffmpeg_exe()
    return bool(exe and (Path(exe).exists() or shutil.which(exe)))


def _setup(monkeypatch, client, served: Path):
    monkeypatch.setattr(cloud, "_make_client", lambda key: client)
    fetched = []

    def fake_download(url, dest):
        fetched.append(url)
        shutil.copy(served, dest)
    monkeypatch.setattr(cloud, "_download", fake_download)
    return fetched


@pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg not available")
def test_full_video_flow(tmp_path, monkeypatch):
    src = tmp_path / "shot.mp4"
    _write_video(src, 320, 180, audio=True)
    served = tmp_path / "served.mp4"
    _write_video(served, 640, 360)              # the "model" made 2x, no sound
    handle = FakeHandle(_statuses(), {"video": {"url": "https://fal.media/files/out/v.mp4"}})
    client = FakeClient(handle)
    fetched = _setup(monkeypatch, client, served)
    logs, steps = [], []
    plan = Plan(size="2x", deliver="h264", engine="cloud", cloud_model="topaz-proteus")
    res = cloud.upscale(src, plan, tmp_path / "out", log=logs.append,
                        progress=lambda p, d: steps.append((p, d)), key="k-id-1234:abcdefabcdefabcdef")
    assert client.submitted[0] == "topaz/upscale/video/precision"
    assert client.submitted[1]["upscale_factor"] == 2.0 and client.submitted[1]["model"] == "Proteus"
    assert fetched == ["https://fal.media/files/out/v.mp4"]
    out = Path(res["output"])
    assert out.name == "shot - Clearline 640x360 (cloud).mp4" and out.exists()
    assert (res["width"], res["height"]) == (640, 360)
    assert res["provider"].startswith("fal.ai cloud") and res["model"] == "topaz-proteus"
    assert res["plan"]["cloud_model"] == "topaz-proteus"
    info = cloud._video_info(out)
    assert info["audio"] and info["codec"] == "h264"       # the source's sound came back
    # progress moved forward, showed the queue and fal's own percentage
    parts = [p for p, _ in steps]
    assert parts == sorted(parts) and parts[-1] == 1.0
    assert any("queue (position 3)" in d for _, d in steps)
    for phrase in ("Reading the clip", "Cleaning up", "Upscaling", "Finishing", "Done."):
        assert any(l.startswith(phrase) for l in logs), phrase
    report = (tmp_path / "out" / "Clearline report.txt").read_text(encoding="utf-8")
    assert "Topaz Proteus" in report and "640x360" in report
    assert not list((tmp_path / "out").glob("*cloud download*"))


@pytest.mark.skipif(not _have_ffmpeg(), reason="ffmpeg not available")
def test_video_is_sized_and_delivered_as_prores(tmp_path, monkeypatch):
    src = tmp_path / "ai.mp4"
    _write_video(src, 320, 180)
    served = tmp_path / "served.mp4"
    _write_video(served, 1000, 562)             # a model that overshoots oddly
    handle = FakeHandle([fal_client.Completed(logs=None, metrics={})],
                        {"video": {"url": "https://fal.media/files/out/v.mp4"}})
    _setup(monkeypatch, FakeClient(handle), served)
    logs = []
    res = cloud.upscale(src, Plan(size="1080p", grain=1), tmp_path / "out", log=logs.append,
                        key="k-id-1234:abcdefabcdefabcdef")
    assert Path(res["output"]).suffix == ".mov"
    info = cloud._video_info(Path(res["output"]))
    assert (info["width"], info["height"]) == (1920, 1080) and info["codec"] == "prores"
    assert any("film grain" in l for l in logs)


def test_image_flow(tmp_path, monkeypatch):
    from PIL import Image
    src = tmp_path / "frame.jpg"
    Image.new("RGB", (960, 540), (40, 80, 120)).save(src)
    served = tmp_path / "served.png"
    Image.new("RGB", (1920, 1080), (40, 80, 120)).save(served)
    handle = FakeHandle([fal_client.Completed(logs=None, metrics={})],
                        {"image": {"url": "https://fal.media/files/out/i.png"}})
    client = FakeClient(handle)
    _setup(monkeypatch, client, served)
    res = cloud.upscale(src, Plan(deliver="png", cloud_model="recraft-crisp"), tmp_path / "out",
                        log=lambda s: None, key="k-id-1234:abcdefabcdefabcdef")
    assert client.submitted[0] == "fal-ai/recraft/upscale/crisp"
    assert client.uploaded.suffix == ".png"                 # Recraft takes PNG only
    assert not client.uploaded.exists()                     # the temporary copy is gone
    out = Path(res["output"])
    assert out.name == "frame - Clearline 3840x2160 (cloud).png"
    with Image.open(out) as im:
        assert im.size == (3840, 2160)
    # a video model in the plan falls back to the recommended still model
    assert cloud.choose_model(_image(), Plan(cloud_model="topaz-starlight"))["id"] == "topaz-image"


# ----------------------------------------------------------------- cancel
def test_cancel_while_waiting_asks_fal_to_stop(tmp_path, monkeypatch):
    from PIL import Image
    src = tmp_path / "frame.png"
    Image.new("RGB", (64, 36)).save(src)
    stop = threading.Event()

    class Handle(FakeHandle):
        def status(self, with_logs=False):
            stop.set()                                    # the person presses Cancel
            return fal_client.InProgress(logs=[])
    handle = Handle([], {})
    _setup(monkeypatch, FakeClient(handle), src)
    logs = []
    with pytest.raises(cloud.Cancelled):
        cloud.upscale(src, Plan(), tmp_path / "out", log=logs.append, cancel=stop,
                      key="k-id-1234:abcdefabcdefabcdef")
    assert handle.cancelled
    assert any(l.startswith("Cancelled") for l in logs)


def test_cancel_before_upload_sends_nothing(tmp_path, monkeypatch):
    from PIL import Image
    src = tmp_path / "frame.png"
    Image.new("RGB", (64, 36)).save(src)
    stop = threading.Event()
    stop.set()
    client = FakeClient(FakeHandle([], {}))
    _setup(monkeypatch, client, src)
    with pytest.raises(cloud.Cancelled):
        cloud.upscale(src, Plan(), tmp_path / "out", log=lambda s: None, cancel=stop,
                      key="k-id-1234:abcdefabcdefabcdef")
    assert client.uploaded is None and client.submitted is None


# ----------------------------------------------------------------- errors
class FakeHTTPError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status_code, self.message = status, message


def test_errors_in_plain_english():
    e = cloud.explain
    assert "did not accept" in e(FakeHTTPError(401, "Invalid key"))
    assert "run out of credit" in e(FakeHTTPError(403, "User is locked. Reason: Exhausted balance."))
    assert "run out of credit" in e(FakeHTTPError(402, "Payment required"))
    assert "cannot take this clip" in e(FakeHTTPError(422, [{"msg": "Video duration exceeds 20 seconds"}]))
    assert "too big" in e(FakeHTTPError(413, "Request entity too large"))
    assert "busy" in e(FakeHTTPError(429, "Too many requests"))
    assert "trouble" in e(FakeHTTPError(503, "Service unavailable"))
    assert "content filter" in e(FakeHTTPError(400, "Safety checker flagged the input"))
    assert "Could not reach fal.ai" in e(ConnectionError("Name or service not known"))
    import httpx
    assert "Could not reach fal.ai" in e(httpx.ConnectError("boom"))
    assert "too long to answer" in e(httpx.ReadTimeout("slow"))


def test_upscale_turns_api_errors_into_plain_english(tmp_path, monkeypatch):
    from PIL import Image
    src = tmp_path / "frame.png"
    Image.new("RGB", (64, 36)).save(src)
    client = FakeClient(FakeHandle([], {}), upload_error=FakeHTTPError(403, "Exhausted balance"))
    _setup(monkeypatch, client, src)
    with pytest.raises(cloud.CloudError, match="run out of credit"):
        cloud.upscale(src, Plan(), tmp_path / "out", log=lambda s: None,
                      key="k-id-1234:abcdefabcdefabcdef")
    # a job that ends with an error in its status
    bad = FakeHandle([fal_client.Completed(logs=None, metrics={}, error="Video too long",
                                           error_type="input_error")], {})
    _setup(monkeypatch, FakeClient(bad), src)
    with pytest.raises(cloud.CloudError, match="cannot take"):
        cloud.upscale(src, Plan(), tmp_path / "out", log=lambda s: None,
                      key="k-id-1234:abcdefabcdefabcdef")


def test_no_key_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(cloud.keys, "load_key", lambda settings=None: "")
    with pytest.raises(cloud.CloudError, match="No fal.ai key"):
        cloud.upscale(tmp_path / "x.png", Plan(), tmp_path / "out", log=lambda s: None)


# ----------------------------------------------------------------- key check
GOOD = "1a2b3c4d-1111-2222-3333-444455556666:0123456789abcdef0123456789abcdef"


def test_test_key(monkeypatch):
    assert cloud.test_key("sk-ant-nope")[0] is False
    calls = []

    def fake_get(answers):
        def get(url, key, timeout=15.0):
            calls.append(url)
            return answers.pop(0)
        return get
    monkeypatch.setattr(cloud, "_http_get", fake_get([(200, {"credits": {"current_balance": 24.5}})]))
    ok, msg = cloud.test_key(GOOD)
    assert ok and "$24.50" in msg
    monkeypatch.setattr(cloud, "_http_get", fake_get([(401, None)]))
    ok, msg = cloud.test_key(GOOD)
    assert not ok and "did not accept" in msg
    monkeypatch.setattr(cloud, "_http_get", fake_get([(403, None), (200, {"models": []})]))
    ok, msg = cloud.test_key(GOOD)
    assert ok and "works" in msg and calls[-1].startswith("https://api.fal.ai/v1/models")

    def down(url, key, timeout=15.0):
        raise ConnectionError("offline")
    monkeypatch.setattr(cloud, "_http_get", down)
    ok, msg = cloud.test_key(GOOD)
    assert not ok and "internet" in msg


# ------------------------------------------------------------------- keys
def test_keys_fall_back_to_settings_without_a_keyring(monkeypatch):
    monkeypatch.setattr(keys, "_keyring", lambda: None)
    assert not keys.secure_store_available()
    s = {}
    keys.save_key(GOOD, s)
    assert s["fal_key"] == GOOD and keys.load_key(s) == GOOD
    assert cloud.available(s)
    keys.save_key("", s)
    assert "fal_key" not in s and keys.load_key(s) == ""
    assert not cloud.available(s)


def test_keys_use_the_keyring_and_move_old_copies(monkeypatch):
    store = {}

    class KR:
        def set_password(self, service, account, value):
            store[(service, account)] = value

        def get_password(self, service, account):
            return store.get((service, account))

        def delete_password(self, service, account):
            store.pop((service, account))
    monkeypatch.setattr(keys, "_keyring", lambda: KR())
    s = {"fal_key": GOOD}
    assert keys.load_key(s) == GOOD and "fal_key" not in s
    assert store[("Clearline", "fal.ai key")] == GOOD
    keys.save_key("", s)
    assert store == {}


def test_looks_like_key():
    assert keys.looks_like_key(GOOD)
    assert not keys.looks_like_key("sk-ant-api03-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")
    assert not keys.looks_like_key("hello world")
    assert not keys.looks_like_key("")
