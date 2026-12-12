"""The picture pipeline: clean up, AI upscale, finish and deliver (all on this computer).

For a video, two copies of ffmpeg do the reading and the writing while the AI
model works in between, so all three run at the same time:

    ffmpeg (decode + clean-up filters)        ->  raw 16-bit RGB frames over a pipe
    -> the upscaling model (ONNX Runtime, in tiles, always fed the source at its full size)
    -> ffmpeg (exact size, banding fix, film grain, colour tags, ProRes / H.264 / H.265, original sound)

Every step keeps 16 bits per colour, so a 10-bit ProRes master really holds 10 bits.
Pictures go the same way (Pillow or ffmpeg reads them, ffmpeg cleans and finishes single frames).

Two models are shipped in clearline/models (built by models/build_models.py):

    natural  2x, the default. Keeps skin, film grain and texture as they are and adds real detail.
             (2xNomosUni_span_multijpg by Philip Hofmann, CC BY 4.0)
    smooth   4x, for rough sources. Cleans noise and compression harder, at the price of a smoother look.
             (Real-ESRGAN realesr-general-x4v3 by Xintao Wang and others, BSD 3-Clause)

Both carry Clearline's "source lock" inside the model file: whatever the network does, the colours and
brightness of the result are pulled back onto the source, so the grade does not drift.

How much bigger the picture has to get decides the route (see route()): nothing to enlarge = no AI at
all; up to about 2.4 times = one pass; more = one pass and a plain enlargement for the rest, or a second
pass ("best") when the time allows. The model never gets a shrunken copy of the source: measured on
film frames, that was worse than no AI.

Nothing here draws on the screen: the window (gui.py) and the command line
(__main__.py) both call run(), preview() and probe().
"""
from __future__ import annotations

import hashlib
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, fields
from fractions import Fraction
from pathlib import Path

import numpy as np

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODELS = {
    "natural": {"file": "natural_x2.onnx", "scale": 2, "gpu_tile": 512, "cpu_tile": 640, "name": "Natural",
                "credit": "2xNomosUni_span_multijpg by Philip Hofmann (CC BY 4.0)"},
    "smooth": {"file": "smooth_x4.onnx", "scale": 4, "gpu_tile": 384, "cpu_tile": 512, "name": "Smooth",
               "credit": "Real-ESRGAN realesr-general-x4v3 by Xintao Wang and others (BSD 3-Clause)"},
}
ONE_PASS_UP_TO = 2.4           # enlargements up to this need one 2x pass (the rest is a plain resize)
NO_AI_UP_TO = 1.02             # nothing (worth mentioning) to enlarge: clean up and finish only

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
BOXES = {"4k": (3840, 2160), "1080p": (1920, 1080)}
SIZE_NAMES = {"4k": "4K UHD", "1080p": "HD 1080p", "2x": "twice the size", "4x": "four times the size"}
DELIVER_NAMES = {"prores": "ProRes 422 HQ", "h264": "H.264", "h265": "H.265 (10-bit)",
                 "png": "PNG", "tiff": "16-bit TIFF"}
DELIVER_EXT = {"prores": "mov", "h264": "mp4", "h265": "mp4", "png": "png", "tiff": "tif"}
PROVIDER_NAMES = {"DmlExecutionProvider": "graphics card (DirectML)",
                  "CoreMLExecutionProvider": "Apple chip (Core ML)",
                  "CUDAExecutionProvider": "graphics card (CUDA)",
                  "CPUExecutionProvider": "processor"}
GPU_PROVIDERS = ["DmlExecutionProvider", "CoreMLExecutionProvider", "CUDAExecutionProvider"]
CPU = "CPUExecutionProvider"


class Cancelled(RuntimeError):
    """The person pressed Cancel; nothing was saved."""


# ---------------------------------------------------------------- shared data types

@dataclass
class Media:
    path: str
    kind: str            # "video" | "image"
    width: int           # as it is shown (a phone clip filmed upright is taller than wide; old wide-screen
    height: int          # tape with stretched pixels counts at the width it is shown at)
    fps: float           # 0 for images
    frames: int          # 1 for images (an estimate for video)
    duration: float      # seconds, 0 for images
    has_audio: bool
    codec: str           # e.g. "h264", "prores", "png"


@dataclass
class Plan:
    """Everything the pipeline needs. Every field has a sensible default."""
    size: str = "4k"            # "4k" (3840x2160 box) | "1080p" (1920x1080 box) | "2x" | "4x"
    quality: str = "fast"       # "fast": one pass of the model | "best": a second pass when the picture
                                # has to grow more than about 2.4 times (5 times the work)
    model: str = "natural"      # "natural" | "smooth" (see MODELS)
    ai_strength: float = 1.0    # 0..1: how much of the AI's detail is kept over a plain enlargement
    denoise: int = 0            # 0 off, 1 light, 2 strong
    deblock: bool = False       # compression blocks
    deflicker: bool = False     # AI-video flicker
    grain: int = 0              # 0 off, 1 fine, 2 filmic
    deliver: str = "prores"     # "prores" | "h264" | "h265" | "png" | "tiff"
    engine: str = "local"       # "local" | "cloud"
    cloud_model: str = ""       # an id from cloud.MODELS
    deinterlace: bool = False   # old interlaced tape / broadcast footage
    deband: bool = False        # smooth colour banding in skies, walls and shadows
    steady: bool = True         # video: each frame is made with the frames beside it, so fine detail does
                                # not shimmer (steady.py); nothing to do for a single picture

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Plan":
        """Build a plan from saved settings; unknown keys are ignored and bad values fall back to defaults."""
        plan = cls()
        for f in fields(cls):
            if not d or f.name not in d:
                continue
            default = getattr(plan, f.name)
            try:
                value = d[f.name]
                if isinstance(default, bool):
                    value = value if isinstance(value, bool) else str(value).lower() in ("1", "true", "yes", "on")
                else:
                    value = type(default)(value)
            except (TypeError, ValueError):
                continue
            setattr(plan, f.name, value)
        plan.ai_strength = min(1.0, max(0.0, plan.ai_strength))
        plan.denoise = min(2, max(0, plan.denoise))
        plan.grain = min(2, max(0, plan.grain))
        if plan.model not in MODELS:
            plan.model = "natural"
        if plan.quality not in ("fast", "best"):
            plan.quality = "fast"
        return plan


@dataclass
class Route:
    """How a clip gets to its finished size (decided by route())."""
    model: str           # "natural" | "smooth"; "" when the AI is not needed
    passes: int          # times the model runs on each frame: 0, 1 or 2
    factor: int          # how many times bigger the model's result is than the source: 1, 2 or 4
    shrink: int          # the smooth model always makes 4x; 2 = it is halved on the way out
    need: float          # how many times bigger the finished picture is than the source

    @property
    def work(self) -> float:
        """Megapixels the model reads for each megapixel of source (a second pass reads the 2x result)."""
        return 0.0 if not self.passes else 1.0 + 4.0 * (self.passes - 1)


# ---------------------------------------------------------------- tools and reading

def ffmpeg_exe() -> str:
    """ffmpeg: the copy shipped next to the app, else the imageio-ffmpeg one, else whatever is installed."""
    name = "ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg"
    bases = []
    if getattr(sys, "_MEIPASS", None):
        bases.append(Path(sys._MEIPASS))  # type: ignore[attr-defined]
    if getattr(sys, "frozen", False):
        bases.append(Path(sys.executable).resolve().parent)
    for base in bases:
        if (base / "ffmpeg" / name).is_file():
            return str(base / "ffmpeg" / name)
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg") or "ffmpeg"


def is_image(path: str | Path) -> bool:
    return Path(path).suffix.lower() in IMAGE_EXTS


def probe(path: str | Path) -> Media:
    """Measure a video or picture (size as shown, frame rate, length, sound) with PyAV / Pillow."""
    path = str(path)
    if not Path(path).is_file():
        raise FileNotFoundError(f"Cannot find the file {Path(path).name}.")
    if is_image(path):
        from PIL import Image
        try:
            with Image.open(path) as im:
                fmt = (im.format or Path(path).suffix.lstrip(".")).lower()
                w, h = (im.height, im.width) if im.getexif().get(0x0112, 1) in (5, 6, 7, 8) else im.size
        except Exception as e:
            raise ValueError(f"{Path(path).name} is not a picture Clearline can read ({e}).") from None
        return Media(path, "image", w, h, 0.0, 1, 0.0, False, fmt)
    import av
    try:
        with av.open(path) as c:
            if not c.streams.video:
                raise ValueError(f"{Path(path).name} has no picture in it.")
            v = c.streams.video[0]
            rate = _rate_of(v)
            duration = 0.0
            if v.duration and v.time_base:
                duration = float(v.duration * v.time_base)
            elif c.duration:
                duration = c.duration / 1_000_000
            frames = int(v.frames or 0) or int(round(duration * float(rate)))
            (w, h), sar = _stored_size(c, v), _pixel_shape(v)
            if sar != 1:
                w = _even_up(w * sar)                # shown wider (or narrower) than it is stored
            return Media(path, "video", int(w), int(h), round(float(rate), 3), max(1, frames), round(duration, 3),
                         bool(c.streams.audio), v.codec_context.name or "")
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"{Path(path).name} is not a video Clearline can read ({e}).") from None


def _rate_of(stream) -> Fraction:
    """The clip's frame rate as an exact fraction (24000/1001 stays exact)."""
    for r in (stream.average_rate, stream.base_rate, stream.guessed_rate):
        if r and float(r) > 0:
            return Fraction(r.numerator, r.denominator).limit_denominator(1001 * 1000)
    return Fraction(24)


def _stored_size(container, stream) -> tuple[int, int]:
    """The picture's size in stored pixels, turned the way it is shown."""
    w = stream.codec_context.width or stream.width
    h = stream.codec_context.height or stream.height
    rotation = 0
    try:
        for frame in container.decode(video=0):
            rotation = int(getattr(frame, "rotation", 0) or 0)
            break
    except Exception:
        pass
    return (int(h), int(w)) if rotation % 180 else (int(w), int(h))


def _pixel_shape(stream) -> Fraction:
    """Width of one stored pixel compared with its height (1 for nearly everything; old tape and DVD differ)."""
    for src in (stream, stream.codec_context):
        try:
            sar = getattr(src, "sample_aspect_ratio", None)
            if sar and 0.5 < float(sar) < 2.5 and abs(float(sar) - 1) > 0.01:
                return Fraction(sar.numerator, sar.denominator)
        except Exception:
            pass
    return Fraction(1)


# ffmpeg's numbers for the colour tags Clearline keeps (wide colour and HDR)
_TRC_NAMES = {16: "smpte2084", 18: "arib-std-b67", 14: "bt2020-10", 15: "bt2020-12"}


def _video_info(path: str) -> dict:
    """What the pipeline needs beyond Media: the exact rate, variable rate, stored size, colour, sync."""
    import av
    with av.open(path) as c:
        v = c.streams.video[0]
        cc = v.codec_context
        avg, base = v.average_rate, v.base_rate or v.guessed_rate
        vfr = bool(avg and base and abs(float(avg) - float(base)) > 0.01 * float(base))
        primaries, trc = int(getattr(cc, "color_primaries", 2) or 2), int(getattr(cc, "color_trc", 2) or 2)
        wide = primaries == 9 or trc in (16, 18)
        offset = 0.0
        try:  # the picture starts later (or earlier) than the sound in some files: keep them together
            if c.streams.audio and v.start_time is not None and c.streams.audio[0].start_time is not None:
                a = c.streams.audio[0]
                offset = float(v.start_time * v.time_base) - float(a.start_time * a.time_base)
        except Exception:
            pass
        info = {"rate": _rate_of(v), "vfr": vfr, "tagged": cc.colorspace not in (0, 2, None), "height": cc.height,
                "wide": wide, "hdr": trc in (16, 18), "trc": _TRC_NAMES.get(trc, "bt709"),
                "offset": offset if 0.001 < abs(offset) < 10 else 0.0}
        if c.streams.audio:
            info["audio_codec"] = c.streams.audio[0].codec_context.name or ""
        info["stored"] = _stored_size(c, v)
        return info


def _colour(info: dict | None) -> dict:
    """How colour is written in the finished file: HD colour (BT.709) for everything, except wide-colour
    and HDR clips, which keep their own (BT.2020, PQ or HLG) untouched."""
    if info and info.get("wide"):
        return {"matrix": "bt2020", "tags": ("bt2020", info.get("trc", "bt709"), "bt2020nc"),
                "hdr": bool(info.get("hdr"))}
    return {"matrix": "bt709", "tags": ("bt709", "bt709", "bt709"), "hdr": False}


def _even_up(x: float) -> int:
    return max(2, int(math.ceil(x / 2 - 1e-9)) * 2)


def target_size(media: Media, plan: Plan) -> tuple[int, int]:
    """The finished size: fit inside the box keeping the shape (an upright clip uses the box turned on its
    side), even numbers, never smaller than the source."""
    w, h = media.width, media.height
    if plan.size in ("2x", "4x"):
        scale = 2.0 if plan.size == "2x" else 4.0
    else:
        bw, bh = BOXES.get(plan.size, BOXES["4k"])
        if h > w:
            bw, bh = bh, bw
        scale = max(1.0, min(bw / w, bh / h))
    return _even_up(w * scale), _even_up(h * scale)


def route(media: Media, plan: Plan, stored: tuple[int, int] | None = None) -> Route:
    """How this clip gets to its finished size. `stored` is the size in stored pixels when that differs
    from the size shown (old tape with stretched pixels): the model works on the stored pixels."""
    w, h = stored or (media.width, media.height)
    tw, th = target_size(media, plan)
    need = max(tw / max(1, w), th / max(1, h))
    if need <= NO_AI_UP_TO:
        return Route("", 0, 1, 1, need)
    if plan.model == "smooth":
        factor = 2 if need <= ONE_PASS_UP_TO else 4
        return Route("smooth", 1, factor, 4 // factor, need)
    passes = 2 if plan.quality == "best" and need > ONE_PASS_UP_TO else 1
    return Route("natural", passes, 2 ** passes, 1, need)


def output_path(media: Media, plan: Plan, out_dir: str | Path) -> Path:
    tw, th = target_size(media, plan)
    return Path(out_dir) / f"{Path(media.path).stem} - Clearline {tw}x{th}.{DELIVER_EXT[_deliver(media, plan)]}"


def _deliver(media: Media, plan: Plan, hdr: bool = False) -> str:
    """The delivery format that fits the source (a picture cannot become ProRes, a clip not a PNG, and
    8-bit H.264 cannot carry HDR, so an HDR clip asked for as H.264 is written as 10-bit H.265)."""
    if media.kind == "image":
        return plan.deliver if plan.deliver in ("png", "tiff") else "png"
    deliver = plan.deliver if plan.deliver in ("prores", "h264", "h265") else "prores"
    return "h265" if hdr and deliver == "h264" else deliver


# ---------------------------------------------------------------- the AI model

def likely_provider() -> str:
    """The plain name of the fastest device ONNX Runtime offers here (no timing, for estimates)."""
    try:
        import onnxruntime as ort
        avail = ort.get_available_providers()
    except Exception:
        return "processor"
    if os.environ.get("CLEARLINE_CPU_ONLY"):
        return "processor"
    for p in GPU_PROVIDERS:
        if p in avail:
            return PROVIDER_NAMES[p]
    return "processor"


class Upscaler:
    """Runs one of the shipped models in tiles on the fastest device this computer has.

    A picture is cut into tiles of one size, fitted to the picture so they cover it with just the overlap
    they need; the tiles are blended with soft edges, so no seams show. A graphics device prepares
    (compiles) the model once for each tile size, so every frame of a clip uses the same prepared model.
    A graphics device is used only if a timed tile shows it beats the processor and gives the same
    picture, and if it fails at any point the job carries on on the processor.

    `speed` is what was measured on that timed tile: megapixels of source the model reads a second.
    """

    OVERLAP = 32
    TIMING_TILE = 256

    def __init__(self, model: str = "natural", providers: list[str] | None = None):
        import onnxruntime as ort
        self._ort = ort
        self.model = model if model in MODELS else "natural"
        spec = MODELS[self.model]
        self.scale: int = spec["scale"]
        self.path = str(MODEL_DIR / spec["file"])
        if not Path(self.path).is_file():
            raise RuntimeError("The upscaling model is missing from the app; please reinstall Clearline.")
        avail = ort.get_available_providers()
        wanted = providers if providers is not None else [p for p in GPU_PROVIDERS if p in avail]
        if os.environ.get("CLEARLINE_CPU_ONLY"):
            wanted = []
        self.session = self._session(CPU)                  # the processor's, always there to fall back on
        self.provider_id = CPU
        self._shaped: dict[tuple[int, int], object] = {}   # a graphics device's prepared models, by tile size
        self._gpu_way: str | None = None
        self._key = hashlib.sha1(Path(self.path).read_bytes()).hexdigest()[:10]   # names the prepared copies
        self.gpu_tile: int = spec["gpu_tile"]
        self.cpu_tile: int = spec["cpu_tile"]
        self.notes: list[str] = [f"devices offered: {', '.join(avail)}"]   # how the device was chosen (for the logs)
        t = self.TIMING_TILE
        self._test = self._test_picture(max(t, self.gpu_tile))
        self._cpu_time, self._cpu_out = self._time(self.session, np.ascontiguousarray(self._test[:, :, :t, :t]))
        self.speed = t * t / 1e6 / max(self._cpu_time, 1e-6)
        self.notes.append(f"processor: {self._cpu_time * 1000:.0f} ms a {t}x{t} tile "
                          f"({self.speed:.2f} megapixels a second)")
        for gpu in wanted:
            if gpu in avail and self._try_gpu(gpu):
                break
        self._test = self._cpu_out = None                  # only needed for the comparison above

    # -- sessions
    def _session(self, provider: str, shape: tuple[int, int] | None = None, options: dict | None = None):
        ort = self._ort
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        if provider == CPU:
            return ort.InferenceSession(self.path, so, providers=[CPU])
        if shape:  # one known tile size: graphics cards and Apple chips are far quicker when they know it
            so.add_free_dimension_override_by_name("h", int(shape[0]))
            so.add_free_dimension_override_by_name("w", int(shape[1]))
        if provider == "DmlExecutionProvider":
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return ort.InferenceSession(self.path, so, providers=[(provider, options or {}), CPU])

    # Apple chips: every part first, then without the Neural Engine, then Apple's own maths on the processor
    # (measured on a real Mac, even that last one runs the model several times faster than the plain processor)
    COREML_WAYS = ("ALL", "CPUAndGPU", "CPUOnly")
    MAX_SHAPES = 4             # prepared tile sizes kept at once (a clip needs one, two with a second pass)

    def _gpu_session(self, provider: str, shape: tuple[int, int], way: str | None = None):
        if provider != "CoreMLExecutionProvider":
            return self._session(provider, shape)
        full = {"MLComputeUnits": way or "ALL", "ModelFormat": "MLProgram", "RequireStaticInputShapes": "1"}
        try:  # keep Apple's prepared copy, so only the first clip of a size waits for it. One folder for each
            # model file and tile size: a copy prepared for another size or an older model must never be reused.
            from .home import app_home
            cache = app_home() / "cache" / "coreml" / f"{self.model}-{self._key}" / f"{shape[0]}x{shape[1]}"
            cache.mkdir(parents=True, exist_ok=True)
            return self._session(provider, shape, {**full, "ModelCacheDirectory": str(cache)})
        except Exception:
            pass
        return self._session(provider, shape, full)

    def _for_shape(self, th: int, tw: int):
        """The graphics device's session for tiles of this size (prepared on first use, then kept)."""
        got = self._shaped.get((th, tw))
        if got is None:
            t0 = time.perf_counter()
            got = self._gpu_session(self.provider_id, (th, tw), self._gpu_way)
            if self.provider_id not in got.get_providers():
                raise RuntimeError("the graphics device did not take this tile size")
            self.notes.append(f"{self.provider_id}: prepared for {tw}x{th} tiles in {time.perf_counter() - t0:.1f} s")
            while len(self._shaped) >= self.MAX_SHAPES:
                self._shaped.pop(next(iter(self._shaped)))
            self._shaped[(th, tw)] = got
        return got

    # a graphics device must give the processor's picture: at most this far off, in 8-bit levels
    MAX_MEAN_ERROR = 0.35
    MAX_WORST_ERROR = 6.0
    CHECK_MARGIN = 48          # source pixels next to the timing tile's far edges left out (as far as the model reaches)

    @staticmethod
    def _test_picture(t: int) -> np.ndarray:
        """A smooth picture with some texture (pure noise would hide small errors in flat colour)."""
        yy, xx = np.mgrid[0:t, 0:t].astype(np.float32) / t
        ramp = np.stack([yy, xx, (yy + xx) / 2])[None]
        return (0.75 * ramp + 0.25 * np.random.default_rng(0).random((1, 3, t, t), dtype=np.float32)).astype(np.float32)

    def _try_gpu(self, provider: str) -> bool:
        """Use the graphics provider only if it works, gives the same picture as the processor and beats it
        on a warm tile. (Clearline cannot be tried on every graphics card there is, so it checks for itself.)

        The processor has already made the top left corner of the same test picture when it was timed; away
        from that corner's far edges the two pictures must agree, so the check costs the processor nothing more."""
        t = self.gpu_tile
        x = np.ascontiguousarray(self._test[:, :, :t, :t])
        k = (self.TIMING_TILE - self.CHECK_MARGIN) * self.scale
        want = self._cpu_out[:, :, :k, :k].astype(np.float64)
        cpu_time = self._cpu_time * (t / self.TIMING_TILE) ** 2      # the processor's time grows with the area
        for way in (self.COREML_WAYS if provider == "CoreMLExecutionProvider" else (None,)):
            name = provider + (f" ({way})" if way else "")
            try:
                gpu = self._gpu_session(provider, (t, t), way)
                if provider not in gpu.get_providers():
                    self.notes.append(f"{provider}: not usable on this computer")
                    return False
                gpu_time, out = self._time(gpu, x)
            except Exception as e:  # noqa: BLE001 (any driver trouble means: try the next way, or the processor)
                self.notes.append(f"{name}: failed ({type(e).__name__}: {str(e)[:200]})")
                continue
            speed = t * t / 1e6 / max(gpu_time, 1e-6)
            off = np.abs(out[:, :, :k, :k].astype(np.float64) - want) * 255
            mean, worst = (float(off.mean()), float(off.max())) if np.isfinite(out).all() else (float("inf"),) * 2
            self.notes.append(f"{name}: {gpu_time * 1000:.0f} ms a {t}x{t} tile ({speed:.2f} megapixels a second), "
                              f"processor about {cpu_time * 1000:.0f} ms; picture differs by {mean:.3f} levels on "
                              f"average, {worst:.2f} at most")
            if mean > self.MAX_MEAN_ERROR or worst > self.MAX_WORST_ERROR:
                self.notes.append(f"{name}: not used, its picture is not the processor's")
                continue
            if gpu_time < cpu_time * 0.9:
                self.provider_id, self.speed, self._gpu_way = provider, speed, way
                self._shaped = {(t, t): gpu}
                return True
            self.notes.append(f"{name}: not used, the processor is as fast")
        return False

    @staticmethod
    def _time(session, x) -> tuple[float, np.ndarray]:
        """(seconds for a warm run, its picture)."""
        feed = {"image": x, "strength": np.ones(1, np.float32)}
        session.run(None, feed)
        t0 = time.perf_counter()
        out = session.run(None, feed)[0]
        return time.perf_counter() - t0, out

    @property
    def provider(self) -> str:
        return PROVIDER_NAMES.get(self.provider_id, "processor")

    @property
    def on_gpu(self) -> bool:
        return self.provider_id != CPU

    def _run(self, x: np.ndarray, strength: np.ndarray) -> np.ndarray:
        feed = {"image": x, "strength": strength}
        if self.on_gpu:
            try:
                return self._for_shape(x.shape[2], x.shape[3]).run(None, feed)[0]
            except Exception as e:  # noqa: BLE001
                # the graphics device failed (driver, memory, a size it will not take): carry on on the processor
                self.notes.append(f"{self.provider_id}: stopped working during the job ({type(e).__name__}: "
                                  f"{str(e)[:120]}); carried on on the processor")
                self.provider_id, self._shaped = CPU, {}
                self.speed = self.TIMING_TILE ** 2 / 1e6 / max(self._cpu_time, 1e-6)
        return self.session.run(None, feed)[0]

    # -- tiles
    def _tile_size(self) -> int:
        """The longest side a tile may have on the device in use."""
        return self.gpu_tile if self.on_gpu else self.cpu_tile

    def upscale(self, rgb: np.ndarray, strength: float = 1.0, shrink: int = 1, cancel=None,
                on_tile=None) -> np.ndarray:
        """A picture (height x width x 3; 8-bit or 16-bit, the result is the same kind) made
        `scale / shrink` times bigger. `strength` is the AI strength (1 = all of the model's detail,
        0 = a plain enlargement). `on_tile(done, total)` is called as the work goes."""
        h, w = rgb.shape[:2]
        top = 255.0 if rgb.dtype == np.uint8 else 65535.0
        tile = self._tile_size()
        overlap = min(self.OVERLAP, max(0, tile // 4))
        ys, th = _grid(h, tile, overlap)
        xs, tw = _grid(w, tile, overlap)
        s = self.scale // shrink
        k = np.array([min(1.0, max(0.0, float(strength)))], np.float32)
        total = len(ys) * len(xs)
        if total == 1:
            out = self._tile(rgb, top, k, 0, 0, h, w, th, tw, shrink)
            if on_tile:
                on_tile(1, 1)
        else:
            out = np.zeros((h * s, w * s, 3), np.float32)
            wsum = np.zeros((h * s, w * s, 1), np.float32)
            done = 0
            for y in ys:
                for x in xs:
                    if cancel is not None and cancel.is_set():
                        raise Cancelled("Stopped. Nothing was saved.")
                    ph, pw = min(th, h - y), min(tw, w - x)
                    piece = self._tile(rgb, top, k, y, x, ph, pw, th, tw, shrink)
                    wy = _ramp(ph * s, overlap * s, y > 0, y + ph < h)
                    wx = _ramp(pw * s, overlap * s, x > 0, x + pw < w)
                    weight = (wy[:, None] * wx[None, :])[..., None]
                    piece *= weight
                    out[y * s:(y + ph) * s, x * s:(x + pw) * s] += piece
                    wsum[y * s:(y + ph) * s, x * s:(x + pw) * s] += weight
                    done += 1
                    if on_tile:
                        on_tile(done, total)
            np.maximum(wsum, 1e-6, out=wsum)
            out /= wsum
        out *= top
        out += 0.5
        np.clip(out, 0, top, out=out)
        return out.astype(rgb.dtype)

    def _tile(self, rgb: np.ndarray, top: float, k: np.ndarray, y: int, x: int, ph: int, pw: int, th: int,
              tw: int, shrink: int) -> np.ndarray:
        """Run one tile (0..1 numbers out). Every tile of a picture has the same size; should a piece ever
        be smaller, it is padded by mirroring and the padding cut off after."""
        x_in = rgb[y:y + ph, x:x + pw].transpose(2, 0, 1)[None].astype(np.float32)
        x_in *= np.float32(1.0 / top)
        if (ph, pw) != (th, tw):
            x_in = np.pad(x_in, ((0, 0), (0, 0), (0, th - ph), (0, tw - pw)),
                          mode="reflect" if min(ph, pw) > 1 else "edge")
        out = self._run(np.ascontiguousarray(x_in), k)[0, :, :ph * self.scale, :pw * self.scale]
        if shrink > 1:
            c, oh, ow = out.shape
            out = out.reshape(c, oh // shrink, shrink, ow // shrink, shrink).mean(axis=(2, 4))
        return np.ascontiguousarray(out.transpose(1, 2, 0), dtype=np.float32)


def _grid(n: int, tile: int, overlap: int) -> tuple[list[int], int]:
    """Where tiles start along one side, and their length: equal tiles, no longer than `tile`, that cover
    the side with at least `overlap` between neighbours and nothing left over."""
    if n <= tile:
        return [0], n
    k = math.ceil((n - overlap) / (tile - overlap))
    size = math.ceil((n + (k - 1) * overlap) / k)
    return [round(i * (n - size) / (k - 1)) for i in range(k)], size


def _ramp(n: int, width: int, fade_start: bool, fade_end: bool) -> np.ndarray:
    """Weights along one side of a tile: soft edges where it overlaps a neighbour, full weight elsewhere."""
    r = np.ones(n, np.float32)
    width = min(width, n // 2)
    if width > 0:
        # the outer third of the overlap gets almost no weight: the model sees least context there
        margin = width / 3
        edge = np.clip((np.arange(width, dtype=np.float32) + 0.5 - margin) / (width - margin), 1e-3, 1.0)
        if fade_start:
            r[:width] = np.minimum(r[:width], edge)
        if fade_end:
            r[n - width:] = np.minimum(r[n - width:], edge[::-1])
    return r


_UPSCALERS: dict[str, Upscaler] = {}
_UPSCALER_LOCK = threading.Lock()


def get_upscaler(model: str = "natural") -> Upscaler:
    """One Upscaler per model, kept for the life of the program (choosing the device takes a second)."""
    key = model if model in MODELS else "natural"
    with _UPSCALER_LOCK:
        if key not in _UPSCALERS:
            _UPSCALERS[key] = Upscaler(key)
        return _UPSCALERS[key]


def measured_speed(model: str = "natural", measure: bool = False) -> tuple[str, float] | None:
    """(device name, megapixels of source a second) as timed on this computer, or None when the model has
    not been started yet in this run of the program and `measure` is False (starting it takes a moment)."""
    key = model if model in MODELS else "natural"
    if key not in _UPSCALERS and not measure:
        return None
    try:
        up = get_upscaler(key)
    except Exception:
        return None
    return up.provider, up.speed


# ---------------------------------------------------------------- treatment of one frame

DEBAND = "deband=1thr=0.012:2thr=0.012:3thr=0.012:range=22:blur=1"   # gentle: only near-flat steps are smoothed


def _treat(frame: np.ndarray, up: Upscaler | None, r: Route, plan: Plan, cancel=None, on_part=None) -> np.ndarray:
    """The AI part for one frame: the route's passes of the model. `on_part(0..1)` follows the work."""
    if not r.passes or up is None:
        return frame
    shares = [1.0, 4.0][:r.passes]            # the second pass reads four times the pixels
    total, before, out = sum(shares), 0.0, frame
    for share in shares:
        tick = None
        if on_part is not None:
            tick = lambda done, of, b=before, s=share: on_part((b + s * done / of) / total)  # noqa: E731
        out = up.upscale(out, plan.ai_strength, r.shrink, cancel, tick)
        before += share
    return out


def to_rgb(im):
    """Any picture as 8-bit RGB (16-bit and 32-bit greyscale scaled down, not clipped to white)."""
    from PIL import Image
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        a = np.asarray(im).astype(np.float32)
        im = Image.fromarray(np.clip(a / _grey_top(im.mode, a) * 255 + 0.5, 0, 255).astype(np.uint8))
    return im.convert("RGB")


def _grey_top(mode: str, a: np.ndarray) -> float:
    """The number that means white in a deep greyscale picture."""
    peak = float(a.max()) if a.size else 0.0
    if mode == "F" and peak <= 1.0:
        return 1.0
    return 65535.0 if mode.startswith("I;16") or peak > 255 else 255.0


def to_rgb16(im) -> np.ndarray:
    """Any Pillow picture as 16-bit RGB numbers (an 8-bit picture fills the 16 bits exactly)."""
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        a = np.asarray(im).astype(np.float32)
        g = np.clip(a / _grey_top(im.mode, a) * 65535 + 0.5, 0, 65535).astype(np.uint16)
        return np.dstack([g, g, g])
    return np.asarray(im.convert("RGB")).astype(np.uint16) * np.uint16(257)


def _to8(a: np.ndarray) -> np.ndarray:
    """16-bit numbers rounded to 8-bit."""
    if a.dtype == np.uint8:
        return a
    return ((a.astype(np.uint32) + 128) // 257).astype(np.uint8)


def _is_deep(path: str | Path) -> bool:
    """Does the picture file hold 16 bits per colour? (PNG and TIFF can.)"""
    try:
        ext = Path(path).suffix.lower()
        if ext == ".png":
            with open(path, "rb") as f:
                head = f.read(26)
            return len(head) >= 25 and head[:8] == b"\x89PNG\r\n\x1a\n" and head[24] == 16
        if ext in (".tif", ".tiff"):
            from PIL import Image
            with Image.open(path) as im:
                bits = im.tag_v2.get(258)
                return bool(bits) and max(bits if isinstance(bits, tuple) else (bits,)) == 16
    except Exception:
        pass
    return False


def _no_window() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0  # type: ignore[attr-defined]


def _load_image(path: str):
    """(16-bit RGB numbers, the transparency as a Pillow picture or None, was the file 16 bits per colour?)"""
    from PIL import Image, ImageOps
    deep = _is_deep(path)
    with Image.open(path) as im:
        size, mode = im.size, im.mode
        turned = im.getexif().get(0x0112, 1) not in (1, None)
        im = ImageOps.exif_transpose(im)
        alpha = im.getchannel("A") if "A" in im.getbands() else None
        rgb = None
        if deep and not turned and not mode.startswith(("I", "F")):
            # Pillow drops 16-bit colour to 8 bits; ffmpeg keeps all of it
            r = subprocess.run([ffmpeg_exe(), "-nostdin", "-v", "error", "-noautorotate", "-f", "image2",
                                "-pattern_type", "none", "-i", path, "-frames:v", "1", "-f", "rawvideo",
                                "-pix_fmt", "rgb48le", "-"], capture_output=True, creationflags=_no_window())
            if r.returncode == 0 and len(r.stdout) == size[0] * size[1] * 6:
                rgb = np.frombuffer(r.stdout, "<u2").reshape(size[1], size[0], 3)
        if rgb is None:
            rgb = to_rgb16(im)
    return rgb, alpha, deep


def _through_ffmpeg(frame: np.ndarray, vf: list[str], out_size: tuple[int, int] | None = None,
                    out_fmt: str = "rgb48le") -> np.ndarray:
    """One 16-bit frame through ffmpeg filters and back (16-bit, or 8-bit with out_fmt "rgb24")."""
    h, w = frame.shape[:2]
    ow, oh = out_size or (w, h)
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{w}x{h}",
           "-i", "-", "-vf", ",".join(vf), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", out_fmt, "-"]
    r = subprocess.run(cmd, input=np.ascontiguousarray(frame, dtype="<u2").tobytes(), capture_output=True,
                       creationflags=_no_window())
    deep = out_fmt == "rgb48le"
    need = ow * oh * (6 if deep else 3)
    if r.returncode != 0 or len(r.stdout) < need:
        raise RuntimeError("Could not finish the picture: " + _last_line(r.stderr))
    return np.frombuffer(r.stdout[:need], "<u2" if deep else np.uint8).reshape(oh, ow, 3)


def _cleanup_filters(plan: Plan, still: bool = False) -> list[str]:
    """ffmpeg filters that run on the source before the model. They work in 16 bits, so what they smooth
    comes out as fine steps, not as new banding. Interlacing is undone first, on the lines as stored."""
    first, f = [], []
    if plan.deinterlace and not still:
        first.append("bwdif=mode=send_frame:deint=all")
    if plan.deblock:
        f.append("deblock=filter=strong:block=8")
    if plan.denoise == 1:
        f.append("hqdn3d=2:1.5:4:3")
    elif plan.denoise >= 2:
        f.append("hqdn3d=5:4:9:7")
    if plan.deflicker and not still:
        f.append("deflicker=size=7:mode=pm")
    return first + (["format=yuv444p16le"] + f if f else [])


def _clean_still(rgb: np.ndarray, plan: Plan) -> np.ndarray:
    """The clean-up filters for a single picture (the same ones a video gets, minus those that need time)."""
    vf = _cleanup_filters(plan, still=True)
    if not vf:
        return rgb
    vf = ["scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int"] + vf + \
         ["scale=in_color_matrix=bt709:in_range=tv:out_range=pc:flags=accurate_rnd+full_chroma_int",
          "format=rgb48le"]
    return _through_ffmpeg(rgb, vf)


def _cleanup_words(plan: Plan) -> list[str]:
    words = []
    if plan.deinterlace:
        words.append("remove interlacing")
    if plan.deflicker:
        words.append("steady the flicker")
    if plan.deblock:
        words.append("smooth compression blocks")
    if plan.denoise:
        words.append("light noise clean-up" if plan.denoise == 1 else "strong noise clean-up")
    return words


def _steadier(media: Media, plan: Plan, r: Route):
    """The shimmer-calming step for this job, or None (a picture, switched off, nothing for the model to
    enlarge, or OpenCV is not there). It is for the detail the model makes: a clip that is only cleaned
    keeps its own frames."""
    if media.kind != "video" or not plan.steady or media.frames < 2 or not r.passes:
        return None
    from . import steady
    return steady.Steady() if steady.available() else None


def _finish_words(plan: Plan) -> list[str]:
    words = []
    if plan.deband:
        words.append("smooth colour banding")
    if plan.grain:
        words.append("fine film grain" if plan.grain == 1 else "filmic grain")
    return words


def _decode_cmd(media: Media, plan: Plan, info: dict, at: float | None = None, count: int = 1) -> list[str]:
    """ffmpeg reading the clip: clean-up filters, then every frame as 16-bit RGB at the stored size
    (with `at`: `count` frames from that moment on)."""
    w, h = info["stored"]
    vf = _cleanup_filters(plan)
    if info.get("vfr") and at is None:
        vf.append(f"fps={info['rate']}")
    if info.get("tagged"):
        matrix = ""
    elif info.get("wide"):
        matrix = ":in_color_matrix=bt2020"
    else:
        # nothing in the file says which: HD colour for HD-sized pictures, SD colour below (as players do)
        matrix = ":in_color_matrix=bt709" if w >= 1280 or h > 576 else ":in_color_matrix=bt601"
    vf += [f"scale={w}:{h}:flags=lanczos+accurate_rnd+full_chroma_int{matrix}", "setsar=1", "format=rgb48le"]
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error"]
    if at is not None:
        cmd += ["-ss", f"{max(0.0, at - 1.0):.3f}"]
    cmd += ["-i", media.path, "-map", "0:v:0", "-an", "-sn", "-vf", ",".join(vf)]
    if at is not None:
        cmd += ["-ss", f"{min(1.0, at):.3f}", "-frames:v", str(max(1, count))]
    return cmd + ["-f", "rawvideo", "-pix_fmt", "rgb48le", "-"]


def _finish_filters(plan: Plan, target: tuple[int, int], colour: dict, seed: int | None = None) -> list[str]:
    """ffmpeg filters after the model: the exact size, then, in 16-bit YUV, the banding fix and the grain
    (grain goes on the brightness only; in 16 bits it lies on top of the picture's fine steps)."""
    tw, th = target
    f = [f"scale={tw}:{th}:flags=lanczos+accurate_rnd+full_chroma_int:out_color_matrix={colour['matrix']}"
         ":out_range=tv", "setsar=1", "format=yuv444p16le"]
    if plan.deband:
        f.append(DEBAND)
    if plan.grain:
        strength = 5 if plan.grain == 1 else 10
        f.append(f"noise=c0s={strength}:c0f=t" + (f":c0_seed={seed}" if seed is not None else ""))
    return f


def _finish_frame(frame: np.ndarray, plan: Plan, target: tuple[int, int], colour: dict | None = None,
                  deep: bool = True, seed: int | None = None) -> np.ndarray:
    """One frame finished the way the video encoder finishes every frame: exact size, banding fix, grain.
    16-bit numbers back, or 8-bit when `deep` is False (for showing on screen)."""
    colour = colour or _colour(None)
    h, w = frame.shape[:2]
    if plan.deband or plan.grain:
        vf = _finish_filters(plan, target, colour, seed)
        vf += [f"scale=in_color_matrix={colour['matrix']}:in_range=tv:out_range=pc"
               ":flags=accurate_rnd+full_chroma_int", "format=rgb48le"]
        frame = _through_ffmpeg(frame, vf, target)
    elif (w, h) != tuple(target):
        frame = _through_ffmpeg(frame, [f"scale={target[0]}:{target[1]}:flags=lanczos+accurate_rnd",
                                        "format=rgb48le"], target)
    return frame if deep else _to8(frame)


def _encode_cmd(media: Media, plan: Plan, src: tuple[int, int], target: tuple[int, int], rate: Fraction,
                out: Path, info: dict | None = None) -> list[str]:
    """ffmpeg writing the finished file from 16-bit RGB frames (`src` is their size)."""
    info = info or {}
    colour = _colour(info)
    deliver = _deliver(media, plan, colour["hdr"])
    sw, sh = src
    pix = {"prores": "yuv422p10le", "h264": "yuv420p", "h265": "yuv420p10le"}[deliver]
    primaries, trc, space = colour["tags"]
    # the colour tags go on the frames themselves: ffmpeg writes what the frames say into the file
    vf = _finish_filters(plan, target, colour) + [
        f"format={pix}", f"setparams=color_primaries={primaries}:color_trc={trc}:colorspace={space}:range=tv"]
    offset = float(info.get("offset") or 0.0)
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-y"]
    if offset > 0:
        cmd += ["-itsoffset", f"{offset:.4f}"]
    cmd += ["-f", "rawvideo", "-pix_fmt", "rgb48le", "-s", f"{sw}x{sh}", "-r", str(rate), "-i", "-"]
    if media.has_audio:
        if offset < 0:
            cmd += ["-itsoffset", f"{-offset:.4f}"]
        cmd += ["-i", media.path, "-map", "0:v:0", "-map", "1:a?"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += ["-vf", ",".join(vf), "-color_primaries", primaries, "-color_trc", trc, "-colorspace", space,
            "-color_range", "tv"]
    keep_sound = ["-c:a", "copy"] if info.get("audio_codec") == "aac" else ["-c:a", "aac", "-b:a", "320k"]
    if deliver == "prores":
        cmd += ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", pix]
        cmd += ["-c:a", "pcm_s24le"] if media.has_audio else []
        cmd += ["-f", "mov"]
    elif deliver == "h264":
        cmd += ["-c:v", "libx264", "-crf", "14", "-preset", "slow", "-pix_fmt", pix, "-movflags", "+faststart"]
        cmd += keep_sound if media.has_audio else []
        cmd += ["-f", "mp4"]
    else:
        x265 = "log-level=error" + (":hdr-opt=1:repeat-headers=1" if colour["hdr"] else "")
        cmd += ["-c:v", "libx265", "-crf", "16", "-preset", "medium", "-pix_fmt", pix, "-tag:v", "hvc1",
                "-x265-params", x265, "-movflags", "+faststart"]
        cmd += keep_sound if media.has_audio else []
        cmd += ["-f", "mp4"]
    return cmd + ["-r", str(rate), str(out)]


def _hms(seconds: float) -> str:
    """'1 min 10 s', '45 s', '1 h 5 min'."""
    s = int(round(max(0.0, seconds)))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min {s % 60} s" if s < 600 else f"{round(s / 60)} min"
    return f"{s // 3600} h {(s % 3600) // 60} min"


class _Ticker:
    """Calls progress at most ~3 times a second, with frames done and time left."""

    def __init__(self, progress, total: int):
        self.progress, self.total = progress, max(1, total)
        self.last = 0.0
        self.start = None

    def tick(self, done: float, force: bool = False) -> None:
        """`done` may carry a fraction: the part of the frame being worked on (slow computers)."""
        if not self.progress:
            return
        now = time.monotonic()
        if self.start is None:
            self.start = now
        if not force and now - self.last < 0.3:
            return
        self.last = now
        total = max(self.total, int(done))
        left = ""
        if done >= 0.5 and now - self.start > 1:
            left = f", {_hms((now - self.start) / done * (total - done))} left"
        self.progress(min(1.0, done / total), f"frame {min(total, int(done) + 1)} of {total}{left}")


# ---------------------------------------------------------------- the whole job

def _route_words(r: Route, src: tuple[int, int]) -> str:
    w, h = src
    return (f"{w}x{h} to {w * r.factor}x{h * r.factor}, {MODELS[r.model]['name'].lower()} model"
            + (", two passes" if r.passes == 2 else ""))


def run(path: str | Path, plan: Plan, out_dir: str | Path, log=print, progress=None, cancel=None,
        findings: dict | None = None) -> dict:
    """Clean up, upscale and deliver one video or picture. See DESIGN.md for the result's shape.
    `findings` (from brain.think) only adds what was found to the report."""
    plan = plan if isinstance(plan, Plan) else Plan.from_dict(plan)
    started = time.monotonic()
    media = probe(path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tw, th = target_size(media, plan)
    info = _video_info(media.path) if media.kind == "video" else {}
    r = route(media, plan, info.get("stored"))
    if media.kind == "image":
        log(f"Reading the clip: a {media.width}x{media.height} picture.")
    else:
        log(f"Reading the clip: {media.width}x{media.height}, {media.fps:g} fps, {media.frames} frames, "
            f"{_hms(media.duration)}{', with sound' if media.has_audio else ''}"
            f"{', HDR' if info.get('hdr') else ''}.")
    up = get_upscaler(r.model) if r.passes else None
    if media.kind == "image":
        result = _run_image(media, plan, r, out_dir, up, log, progress, cancel)
    else:
        result = _run_video(media, plan, r, info, out_dir, up, log, progress, cancel)
    seconds = time.monotonic() - started
    provider = up.provider if up else "processor"
    result.update({"folder": str(out_dir), "width": tw, "height": th, "seconds": round(seconds, 1),
                   "provider": provider, "plan": plan.to_dict(), "model": r.model, "passes": r.passes})
    _learn_speed(up, r, result)
    _write_report(media, plan, r, result, findings, info)
    log(f"Done. Saved {Path(result['output']).name} ({tw}x{th}) in {_hms(seconds)} on the {provider}.")
    return result


def _learn_speed(up: Upscaler | None, r: Route, result: dict) -> None:
    """Tell the thinking tool how fast this computer really was, so its time estimates improve."""
    busy = result.pop("_busy", 0.0)
    work = result.pop("_work", 0.0)
    if up is None or busy <= 0.2 or work <= 0:
        return
    try:
        from .brain import Memory
        Memory().record_speed(up.provider, r.model, work / busy)
    except Exception:
        pass


def _write_report(media: Media, plan: Plan, r: Route, result: dict, findings: dict | None,
                  info: dict | None = None) -> None:
    info = info or {}
    lines = [f"=== {Path(media.path).name}  ({time.strftime('%Y-%m-%d %H:%M')})",
             f"Source: {media.width}x{media.height}" + (f", {media.fps:g} fps, {media.frames} frames, "
                                                       f"{_hms(media.duration)}" if media.kind == "video" else "")]
    if findings:
        for note in findings.get("notes", []):
            lines.append(f"Found: {note}")
    done = _cleanup_words(plan) or ["no clean-up needed"]
    if r.passes:
        ai = (f"AI upscale ({MODELS[r.model]['name'].lower()} model, "
              f"{'two passes' if r.passes == 2 else 'one pass'}, AI strength {plan.ai_strength:.2f})")
    else:
        ai = "no AI upscale needed (already at the finished size)"
    lines.append("Done: " + ", ".join(done) + "; " + ai + (", shimmer calmed (each frame made with the frames "
                 "beside it)" if result.get("steady") else "") + "".join(", " + w for w in _finish_words(plan)))
    deliver = _deliver(media, plan, bool(info.get("hdr")))
    lines.append(f"Delivered: {Path(result['output']).name}, {result['width']}x{result['height']}, "
                 f"{DELIVER_NAMES[deliver]}")
    if info.get("wide"):
        lines.append("Colour: kept as in the source (" + ("HDR, " if info.get("hdr") else "wide colour, ")
                     + f"BT.2020 {info.get('trc', '')}); mastering details of the source file are not copied")
    if deliver != plan.deliver and media.kind == "video" and plan.deliver == "h264":
        lines.append("Note: H.264 cannot carry HDR well, so this was written as 10-bit H.265")
    lines.append(f"Time: {_hms(result['seconds'])} on the {result['provider']}")
    try:
        with open(Path(result["folder"]) / "Clearline report.txt", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n")
    except OSError:
        pass


def _run_image(media, plan, r, out_dir, up, log, progress, cancel) -> dict:
    from PIL import Image
    tw, th = target_size(media, plan)
    rgb, alpha, deep = _load_image(media.path)
    words = [w for w in _cleanup_words(plan) if w not in ("steady the flicker", "remove interlacing")]
    log("Cleaning up: " + (", ".join(words) or "nothing needed") + ".")
    rgb = _clean_still(rgb, plan)
    if cancel is not None and cancel.is_set():
        raise Cancelled("Stopped. Nothing was saved.")
    h, w = rgb.shape[:2]
    if r.passes:
        log(f"Upscaling with the AI on the {up.provider} ({_route_words(r, (w, h))})...")
    else:
        log("Upscaling: not needed, the picture is already this size.")
    if progress:
        progress(0.03, "upscaling the picture")
    t0 = time.monotonic()
    big = _treat(rgb, up, r, plan, cancel,
                 (lambda part: progress(0.03 + 0.9 * part, "upscaling the picture")) if progress else None)
    busy = time.monotonic() - t0
    if cancel is not None and cancel.is_set():
        raise Cancelled("Stopped. Nothing was saved.")
    log("Finishing: final size, " + "".join(w + ", " for w in _finish_words(plan)) + "saving.")
    done = _finish_frame(big, plan, (tw, th))
    if alpha is not None and alpha.size != (tw, th):
        alpha = alpha.resize((tw, th), Image.LANCZOS)
    out = output_path(media, plan, out_dir)
    part = out.with_name(f".{out.stem}.part{out.suffix}")
    try:
        _save_image(done, alpha, part, _deliver(media, plan), deep)
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    if progress:
        progress(1.0, "picture done")
    return {"output": str(out), "frames": 1, "_busy": busy, "_work": w * h / 1e6 * r.work}


def _save_image(rgb: np.ndarray, alpha, path: Path, fmt: str, deep: bool) -> None:
    """Write the finished picture: a 16-bit TIFF, or a PNG with as many bits as the source had."""
    from PIL import Image
    if fmt != "tiff" and not deep:
        img = Image.fromarray(_to8(rgb))
        if alpha is not None:
            img.putalpha(alpha)
        img.save(path, format="PNG", compress_level=4)
        return
    h, w = rgb.shape[:2]
    data, in_fmt = np.ascontiguousarray(rgb, dtype="<u2"), "rgb48le"
    if alpha is not None:
        a = np.asarray(alpha.convert("L")).astype(np.uint16) * np.uint16(257)
        data, in_fmt = np.ascontiguousarray(np.dstack([data, a]), dtype="<u2"), "rgba64le"
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", in_fmt, "-s", f"{w}x{h}",
           "-i", "-", "-frames:v", "1", "-update", "1", "-f", "image2"]
    if fmt == "tiff":
        cmd += ["-pix_fmt", in_fmt, "-compression_algo", "deflate", "-c:v", "tiff"]
    else:
        cmd += ["-pix_fmt", "rgba64be" if alpha is not None else "rgb48be", "-c:v", "png"]
    r = subprocess.run(cmd + [str(path)], input=data.tobytes(), capture_output=True, creationflags=_no_window())
    if r.returncode != 0:
        raise RuntimeError("Could not write the picture file: " + _last_line(r.stderr))


def _last_line(err: bytes) -> str:
    lines = [x for x in err.decode(errors="replace").splitlines() if x.strip()]
    return lines[-1].strip() if lines else "unknown error"


def _popen(cmd: list[str], **kw) -> subprocess.Popen:
    return subprocess.Popen(cmd, creationflags=_no_window(), **kw)


def _run_video(media, plan, r, info, out_dir, up, log, progress, cancel) -> dict:
    rate = info["rate"]
    tw, th = target_size(media, plan)
    sw, sh = info["stored"]
    ow, oh = sw * r.factor, sh * r.factor
    hdr = bool(info.get("hdr"))
    deliver = _deliver(media, plan, hdr)
    out = output_path(media, plan, out_dir)
    part = out.with_name(f".{out.stem}.part{out.suffix}")
    words = _cleanup_words(plan)
    log("Cleaning up: " + (", ".join(words) or "nothing needed") + ".")
    if r.passes:
        log(f"Upscaling with the AI on the {up.provider} ({_route_words(r, (sw, sh))})...")
    else:
        log("Upscaling: not needed, the clip is already this size.")
    steadier = _steadier(media, plan, r)
    calm = {"on": steadier is not None, "note": ""}
    if steadier is not None:
        log("Calming shimmer: each frame is made with the frames beside it.")
    dec = _popen(_decode_cmd(media, plan, info), stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
    enc = _popen(_encode_cmd(media, plan, (ow, oh), (tw, th), rate, part, info), stdin=subprocess.PIPE,
                 stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
    stop = threading.Event()
    q_in: queue.Queue = queue.Queue(maxsize=2)
    q_out: queue.Queue = queue.Queue(maxsize=2)
    errors: list[str] = []
    dec_err, enc_err = bytearray(), bytearray()
    frame_bytes = sw * sh * 6

    def drain(stream, buf):
        for chunk in iter(lambda: stream.read(4096), b""):
            buf.extend(chunk[-8192:])
            del buf[:-8192]

    def put(q, item, consumer=None) -> bool:
        while not stop.is_set() and (consumer is None or consumer.is_alive()):
            try:
                q.put(item, timeout=0.1)
                return True
            except queue.Full:
                pass
        return False

    def reader():
        try:
            while not stop.is_set():
                buf = bytearray(frame_bytes)
                view, got = memoryview(buf), 0
                while got < frame_bytes:
                    n = dec.stdout.readinto(view[got:])
                    if not n:
                        break
                    got += n
                if got < frame_bytes:
                    break
                if not put(q_in, np.frombuffer(buf, "<u2").reshape(sh, sw, 3)):
                    return
        except Exception as e:  # noqa: BLE001
            errors.append(f"reading failed ({e})")
        put(q_in, None)

    def writer():
        def write(a):
            enc.stdin.write(memoryview(np.ascontiguousarray(a, dtype="<u2")).cast("B"))

        def steadied(item) -> list:
            """The frames ready to write once `item` has come (None: the clip has ended). If the step fails
            part way, the job carries on without it and no frame is lost."""
            if not calm["on"]:
                return [] if item is None else [item]
            try:
                return steadier.flush() if item is None else steadier.push(item)
            except Exception as e:  # noqa: BLE001
                calm["on"], calm["note"] = False, str(e)[:200]
                return steadier.held()

        try:
            while True:
                try:
                    item = q_out.get(timeout=0.1)
                except queue.Empty:
                    if stop.is_set():
                        return
                    continue
                for frame in steadied(item):
                    write(frame)
                if item is None:
                    break
        except (BrokenPipeError, OSError, ValueError):
            if not stop.is_set():
                errors.append("the encoder stopped early")
        finally:
            try:
                enc.stdin.close()
            except OSError:
                pass

    threads = [threading.Thread(target=reader, daemon=True), threading.Thread(target=writer, daemon=True),
               threading.Thread(target=drain, args=(dec.stderr, dec_err), daemon=True),
               threading.Thread(target=drain, args=(enc.stderr, enc_err), daemon=True)]
    for t in threads:
        t.start()
    ticker = _Ticker(progress, media.frames)
    done, busy_from = 0, None
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Stopped. Nothing was saved.")
            if errors or enc.poll() is not None:
                break
            try:
                frame = q_in.get(timeout=0.2)
            except queue.Empty:
                continue
            if frame is None:
                break
            if busy_from is None:
                busy_from = time.monotonic()
            frame = _treat(frame, up, r, plan, cancel, lambda part, n=done: ticker.tick(n + part * 0.999))
            if not put(q_out, frame, threads[1]):
                break
            done += 1
            ticker.tick(done)
        put(q_out, None, threads[1])
        log("Finishing: " + "".join(w + ", " for w in _finish_words(plan)) +
            f"writing {DELIVER_NAMES[deliver]}" + (" with the original sound." if media.has_audio else "."))
        while enc.poll() is None:
            if cancel is not None and cancel.is_set():
                raise Cancelled("Stopped. Nothing was saved.")
            time.sleep(0.05)
        dec.wait(timeout=10)
        threads[1].join(timeout=5)
    except BaseException:
        stop.set()
        for p in (dec, enc):
            try:
                p.kill()
            except OSError:
                pass
        for p in (dec, enc):
            try:
                p.wait(timeout=5)
            except Exception:
                pass
        part.unlink(missing_ok=True)
        raise
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)
    if done == 0 or enc.returncode != 0 or errors:
        part.unlink(missing_ok=True)
        why = (_last_line(bytes(dec_err)) if dec_err and done == 0 else "") or \
            (_last_line(bytes(enc_err)) if enc.returncode and enc_err else "") or \
            "; ".join(errors) or "no frames could be read"
        raise RuntimeError(f"Could not make the video: {why}.")
    os.replace(part, out)
    ticker.tick(done, force=True)
    busy = time.monotonic() - (busy_from or time.monotonic())
    if calm["note"]:
        log(f"Calming shimmer stopped part way ({calm['note']}); the rest of the clip was made without it.")
    return {"output": str(out), "frames": done, "_busy": busy, "_work": done * sw * sh / 1e6 * r.work,
            "steady": steadier is not None and not calm["note"]}


# ---------------------------------------------------------------- before / after

def _frames_at(media: Media, plan: Plan, info: dict, at: float | None,
               beside: bool = False) -> tuple[list[np.ndarray], int]:
    """The frame of a clip at `at` as 16-bit RGB at its stored size, through the plan's clean-up filters;
    with `beside`, the frame before it and the frame after it too. Gives the frames and which one was
    asked for."""
    t = media.duration / 2 if at is None else max(0.0, min(float(at), max(0.0, media.duration - 0.05)))
    w, h = info["stored"]
    need = w * h * 6
    step = 1.0 / float(info["rate"]) if beside and info.get("rate") else 0.0
    start, count = (max(0.0, t - step), 3) if beside else (t, 1)
    want = 1 if beside and t > 0 else 0
    r = subprocess.run(_decode_cmd(media, plan, info, at=start, count=count), capture_output=True,
                       creationflags=_no_window())
    data = r.stdout
    if len(data) < need:  # very near the end: take the first frame instead
        r = subprocess.run(_decode_cmd(media, plan, info, at=0.0, count=count), capture_output=True,
                           creationflags=_no_window())
        data, want = r.stdout, 0
    if len(data) < need:
        raise RuntimeError("Could not read a frame from the clip: " + _last_line(r.stderr))
    frames = [np.frombuffer(data[i * need:(i + 1) * need], "<u2").reshape(h, w, 3) for i in range(len(data) // need)]
    return frames, min(want, len(frames) - 1)


def _frame_at(media: Media, plan: Plan, info: dict, at: float | None) -> np.ndarray:
    """One frame of a clip as 16-bit RGB at its stored size, through the plan's clean-up filters."""
    frames, want = _frames_at(media, plan, info, at)
    return frames[want]


def preview(path: str | Path, plan: Plan | None = None, at: float | None = None, first=None, cancel=None):
    """(before, after) of one frame at the finished size: before is a plain Lanczos upscale of the
    source, after is the full treatment, finished exactly as the file will be (banding fix and grain
    included). The middle of the clip when `at` is None.

    When shimmer is being calmed the frame is made three times over (itself and the two beside it), so
    `first(before, after)` is called as soon as the frame made on its own is ready: a window can show
    that and swap the finished one in. `cancel` (an Event) stops the work between the model's tiles."""
    from PIL import Image
    plan = plan or Plan()
    media = probe(path)
    tw, th = target_size(media, plan)
    steadier = None
    if media.kind == "image":
        info: dict = {}
        src = _load_image(media.path)[0]
        clean, want = [_clean_still(src, plan)], 0
        r = route(media, plan)
    else:
        info = _video_info(media.path)
        r = route(media, plan, info.get("stored"))
        steadier = _steadier(media, plan, r)
        raw, want = _frames_at(media, Plan(), info, at, beside=steadier is not None)
        src = raw[want]
        clean = _frames_at(media, plan, info, at, beside=steadier is not None)[0] if _cleanup_filters(plan) else raw
        want = min(want, len(clean) - 1)
    up = get_upscaler(r.model) if r.passes else None

    def finished(frame16: np.ndarray):
        return Image.fromarray(_finish_frame(frame16, plan, (tw, th), _colour(info), deep=False, seed=1))
    before = Image.fromarray(_to8(src)).resize((tw, th), Image.LANCZOS)
    alone = _treat(clean[want], up, r, plan, cancel)
    if steadier is None or len(clean) < 2:
        return before, finished(alone)
    if first is not None:
        first(before, finished(alone))
    made: list[np.ndarray] = []
    for i, frame in enumerate(clean):
        made += steadier.push(alone if i == want else _treat(frame, up, r, plan, cancel))
    return before, finished((made + steadier.flush())[want])
