"""The picture pipeline: clean up, AI upscale, finish and deliver (all on this computer).

For a video, two copies of ffmpeg do the reading and the writing while the AI
model works in between, so all three run at the same time:

    ffmpeg (decode + clean-up filters + pre-scale)  ->  raw RGB frames over a pipe
    -> the upscaling model (ONNX Runtime, in tiles) -> blend with a plain Lanczos upscale
    -> ffmpeg (exact size, film grain, colour tags, ProRes / H.264 / H.265, original sound)

Pictures go the same way without ffmpeg (Pillow does the reading and writing).

The model is Real-ESRGAN "general x4v3" (BSD-3 licence, 5 MB, shipped in
clearline/models). The "finest" model (Real-ESRGAN x4plus, about 13 times slower)
is downloaded the first time someone asks for it.

Nothing here draws on the screen: the window (gui.py) and the command line
(__main__.py) both call run(), preview() and probe().
"""
from __future__ import annotations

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
GENERAL_MODEL = MODEL_DIR / "general_x4v3.onnx"
FINEST_NAME = "real_esrgan_x4plus.onnx"
FINEST_URL = ("https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-models/models/"
              "real_esrgan_x4plus/releases/v0.68.0/real_esrgan_x4plus-onnx-float.zip")
FINEST_MB = 62

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
BOXES = {"4k": (3840, 2160), "1080p": (1920, 1080)}
SIZE_NAMES = {"4k": "4K UHD", "1080p": "HD 1080p", "2x": "twice the size", "4x": "four times the size"}
DELIVER_NAMES = {"prores": "ProRes 422 HQ", "h264": "H.264", "h265": "H.265 (10-bit)",
                 "png": "PNG", "tiff": "16-bit TIFF"}
DELIVER_EXT = {"prores": "mov", "h264": "mp4", "h265": "mp4", "png": "png", "tiff": "tif"}
BEST_INPUT_CAP = 1920          # "best" quality: longest side the model is given
PROVIDER_NAMES = {"DmlExecutionProvider": "graphics card (DirectML)",
                  "CoreMLExecutionProvider": "Apple chip (Core ML)",
                  "CUDAExecutionProvider": "graphics card (CUDA)",
                  "CPUExecutionProvider": "processor"}
GPU_PROVIDERS = ["DmlExecutionProvider", "CoreMLExecutionProvider", "CUDAExecutionProvider"]


class Cancelled(RuntimeError):
    """The person pressed Cancel; nothing was saved."""


# ---------------------------------------------------------------- shared data types

@dataclass
class Media:
    path: str
    kind: str            # "video" | "image"
    width: int           # as it is shown (a phone clip filmed upright is taller than wide)
    height: int
    fps: float           # 0 for images
    frames: int          # 1 for images (an estimate for video)
    duration: float      # seconds, 0 for images
    has_audio: bool
    codec: str           # e.g. "h264", "prores", "png"


@dataclass
class Plan:
    """Everything the pipeline needs. Every field has a sensible default."""
    size: str = "4k"            # "4k" (3840x2160 box) | "1080p" (1920x1080 box) | "2x" | "4x"
    quality: str = "fast"       # "fast": model runs at target/4 | "best": model runs at source size (capped)
    model: str = "general"      # "general" (shipped) | "finest" (downloaded on first use)
    ai_strength: float = 0.85   # 0..1 blend of the AI result over a plain Lanczos upscale
    denoise: int = 0            # 0 off, 1 light, 2 strong
    deblock: bool = False       # compression blocks
    deflicker: bool = False     # AI-video flicker
    grain: int = 0              # 0 off, 1 fine, 2 filmic
    deliver: str = "prores"     # "prores" | "h264" | "h265" | "png" | "tiff"
    engine: str = "local"       # "local" | "cloud"
    cloud_model: str = ""       # an id from cloud.MODELS
    deinterlace: bool = False   # old interlaced tape / broadcast footage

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
        return plan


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
            w, h = v.codec_context.width or v.width, v.codec_context.height or v.height
            rotation = 0
            try:
                for frame in c.decode(video=0):
                    rotation = int(getattr(frame, "rotation", 0) or 0)
                    break
            except Exception:
                pass
            if rotation % 180:
                w, h = h, w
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


def _video_info(path: str) -> dict:
    """What the pipeline needs beyond Media: the exact rate, variable rate, colour tags."""
    import av
    with av.open(path) as c:
        v = c.streams.video[0]
        avg, base = v.average_rate, v.base_rate or v.guessed_rate
        vfr = bool(avg and base and abs(float(avg) - float(base)) > 0.01 * float(base))
        return {"rate": _rate_of(v), "vfr": vfr, "tagged": v.codec_context.colorspace not in (0, 2, None),
                "height": v.codec_context.height}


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


def model_input_size(media: Media, plan: Plan) -> tuple[int, int]:
    """The size the AI model is given. Fast: a quarter of the target (the 4x model lands on it). Best: the
    source itself, capped so the model's result is never more than twice the target (or 1920 long)."""
    tw, th = target_size(media, plan)
    w, h = media.width, media.height
    if plan.quality == "best":
        cap = min(BEST_INPUT_CAP, max(tw, th) / 2)
        s = min(1.0, cap / max(w, h))
    else:
        s = min(1.0, max(tw / 4 / w, th / 4 / h))
    return max(8, int(math.ceil(w * s))), max(8, int(math.ceil(h * s)))


def output_path(media: Media, plan: Plan, out_dir: str | Path) -> Path:
    tw, th = target_size(media, plan)
    return Path(out_dir) / f"{Path(media.path).stem} - Clearline {tw}x{th}.{DELIVER_EXT[_deliver(media, plan)]}"


def _deliver(media: Media, plan: Plan) -> str:
    """The delivery format that fits the source (a picture cannot become ProRes, a clip not a PNG)."""
    if media.kind == "image":
        return plan.deliver if plan.deliver in ("png", "tiff") else "png"
    return plan.deliver if plan.deliver in ("prores", "h264", "h265") else "prores"


# ---------------------------------------------------------------- the AI model

def finest_path() -> Path:
    from .home import app_home
    return app_home() / "models" / FINEST_NAME


def finest_ready() -> bool:
    return finest_path().is_file()


def ensure_finest(progress=None, log=print) -> Path:
    """Download the "finest" model the first time (62 MB), make it accept any picture size, keep it."""
    dest = finest_path()
    if dest.is_file():
        return dest
    import tempfile
    import urllib.request
    import zipfile
    dest.parent.mkdir(parents=True, exist_ok=True)
    log(f"Reading the clip: first use of the finest model, downloading it once ({FINEST_MB} MB)...")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        zpath = Path(tmp) / "model.zip"
        try:
            ctx = None
            try:  # the packaged Mac app has no system certificates for Python; certifi has them
                import ssl

                import certifi
                ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                pass
            with urllib.request.urlopen(FINEST_URL, timeout=60, context=ctx) as r, open(zpath, "wb") as f:
                total = int(r.headers.get("Content-Length") or FINEST_MB * 1_000_000)
                done, last = 0, 0.0
                while chunk := r.read(1 << 20):
                    f.write(chunk)
                    done += len(chunk)
                    if progress and time.monotonic() - last > 0.3:
                        last = time.monotonic()
                        progress(min(0.99, done / total), f"downloading the finest model, {done >> 20} of {total >> 20} MB")
        except OSError as e:
            raise RuntimeError("Could not download the finest model (is the internet connected?). "
                               "The standard model works without it.") from e
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if n.endswith(".onnx") or n.endswith(".data")]
            for n in names:
                (Path(tmp) / Path(n).name).write_bytes(z.read(n))
        onnx_file = next(Path(tmp).glob("*.onnx"), None)
        if onnx_file is None:
            raise RuntimeError("The finest model download was not what was expected; please try again later.")
        part = dest.with_suffix(".part")
        if not _make_dynamic(onnx_file, part):
            # keep the fixed-size model as it is (it is then run in 128-pixel tiles)
            for f in Path(tmp).iterdir():
                if f.suffix == ".data":
                    shutil.copy(f, dest.parent / f.name)
            shutil.copy(onnx_file, part)
        os.replace(part, dest)
    if progress:
        progress(1.0, "finest model ready")
    return dest


def _make_dynamic(src: Path, dst: Path) -> bool:
    """Rewrite a fixed-size model so it accepts any height and width (needs the onnx package)."""
    try:
        import onnx
    except ImportError:
        return False
    try:
        m = onnx.load(str(src))  # also loads the weights kept beside it (.data)
        for value, (hn, wn) in ((m.graph.input[0], ("h", "w")), (m.graph.output[0], ("H", "W"))):
            dims = value.type.tensor_type.shape.dim
            dims[2].ClearField("dim_value"); dims[2].dim_param = hn
            dims[3].ClearField("dim_value"); dims[3].dim_param = wn
        del m.graph.value_info[:]
        onnx.save(m, str(dst))
        return True
    except Exception:
        return False


def likely_provider() -> str:
    """The plain name of the fastest device ONNX Runtime offers here (no timing, for estimates)."""
    try:
        import onnxruntime as ort
        avail = ort.get_available_providers()
    except Exception:
        return "processor"
    for p in GPU_PROVIDERS:
        if p in avail:
            return PROVIDER_NAMES[p]
    return "processor"


class Upscaler:
    """Runs the 4x model in tiles on the fastest device this computer has.

    On a graphics card every tile has the same size, so the card prepares (compiles) the model once;
    tiles overlap and are blended with soft edges, so no seams show. On the processor the model takes
    big tiles of any size. If the graphics card fails at any point, the job carries on on the processor.
    """

    GPU_TILE = {"general": 384, "finest": 256}
    CPU_TILE = {"general": 720, "finest": 384}
    OVERLAP = 32

    def __init__(self, model: str = "general", providers: list[str] | None = None, progress=None, log=print):
        import onnxruntime as ort
        self._ort = ort
        self.model = "finest" if model == "finest" else "general"
        self.path = str(ensure_finest(progress, log) if self.model == "finest" else GENERAL_MODEL)
        if not Path(self.path).is_file():
            raise RuntimeError("The upscaling model is missing from the app; please reinstall Clearline.")
        avail = ort.get_available_providers()
        wanted = providers if providers is not None else [p for p in GPU_PROVIDERS if p in avail]
        if os.environ.get("CLEARLINE_CPU_ONLY"):
            wanted = []
        self.session = self._session("CPUExecutionProvider")
        self.fixed = self._fixed_tile(self.session)
        self.provider_id = "CPUExecutionProvider"
        self.notes: list[str] = [f"devices offered: {', '.join(avail)}"]   # how the device was chosen (for the logs)
        for gpu in wanted:
            if gpu in avail and self._try_gpu(gpu):
                break

    # -- sessions
    def _session(self, provider: str):
        ort = self._ort
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        so.log_severity_level = 3
        if provider == "CPUExecutionProvider":
            so.intra_op_num_threads = max(1, os.cpu_count() or 1)
            return ort.InferenceSession(self.path, so, providers=["CPUExecutionProvider"])
        options = {}
        if provider == "CoreMLExecutionProvider":
            options = {"MLComputeUnits": "ALL", "ModelFormat": "MLProgram"}
        if provider == "DmlExecutionProvider":
            so.enable_mem_pattern = False
            so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        return ort.InferenceSession(self.path, so, providers=[(provider, options), "CPUExecutionProvider"])

    @staticmethod
    def _fixed_tile(session) -> int | None:
        shape = session.get_inputs()[0].shape
        return shape[2] if isinstance(shape[2], int) else None

    def _try_gpu(self, provider: str) -> bool:
        """Use the graphics provider only if it works and beats the processor on a warm tile."""
        t = self.fixed or self.GPU_TILE[self.model]
        x = np.random.default_rng(0).random((1, 3, t, t), dtype=np.float32)
        try:
            gpu = self._session(provider)
            if provider not in gpu.get_providers():
                self.notes.append(f"{provider}: not usable on this computer")
                return False
            gpu_time = self._time(gpu, x)
            cpu_time = self._time(self.session, x)
        except Exception as e:  # noqa: BLE001 (any driver trouble means: use the processor)
            self.notes.append(f"{provider}: failed ({type(e).__name__}: {str(e)[:200]})")
            return False
        self.notes.append(f"{provider}: {gpu_time * 1000:.0f} ms a {t}x{t} tile, processor {cpu_time * 1000:.0f} ms")
        if gpu_time < cpu_time * 0.9:
            self.session, self.provider_id = gpu, provider
            return True
        return False

    @staticmethod
    def _time(session, x) -> float:
        name = session.get_inputs()[0].name
        session.run(None, {name: x})
        t0 = time.perf_counter()
        session.run(None, {name: x})
        return time.perf_counter() - t0

    @property
    def provider(self) -> str:
        return PROVIDER_NAMES.get(self.provider_id, "processor")

    @property
    def on_gpu(self) -> bool:
        return self.provider_id != "CPUExecutionProvider"

    def _run(self, x: np.ndarray) -> np.ndarray:
        name = self.session.get_inputs()[0].name
        try:
            return self.session.run(None, {name: x})[0]
        except Exception:
            if not self.on_gpu:
                raise
            # the graphics card failed (driver, memory): carry on on the processor
            self.session, self.provider_id = self._session("CPUExecutionProvider"), "CPUExecutionProvider"
            return self.session.run(None, {self.session.get_inputs()[0].name: x})[0]

    # -- tiles
    def _tile_size(self) -> tuple[int, bool]:
        """(tile size, every tile the same size?)"""
        if self.fixed:
            return self.fixed, True
        if self.on_gpu:
            return self.GPU_TILE[self.model], True
        return self.CPU_TILE[self.model], False

    def upscale(self, rgb: np.ndarray) -> np.ndarray:
        """A picture (height x width x 3, uint8) four times bigger."""
        h, w = rgb.shape[:2]
        tile, same = self._tile_size()
        overlap = min(self.OVERLAP, max(0, tile // 4))
        ys, th = _grid(h, tile, overlap, same)
        xs, tw = _grid(w, tile, overlap, same)
        src = rgb.astype(np.float32) * (1 / 255)
        if len(ys) == 1 and len(xs) == 1:
            return self._tile(src, 0, 0, h, w, th, tw)
        acc = np.zeros((h * 4, w * 4, 3), np.float32)
        wsum = np.zeros((h * 4, w * 4, 1), np.float32)
        for y in ys:
            for x in xs:
                ph, pw = min(th, h - y), min(tw, w - x)
                out = self._tile(src, y, x, ph, pw, th, tw).astype(np.float32)
                wy = _ramp(ph * 4, overlap * 4, y > 0, y + ph < h)
                wx = _ramp(pw * 4, overlap * 4, x > 0, x + pw < w)
                weight = (wy[:, None] * wx[None, :])[..., None]
                acc[y * 4:(y + ph) * 4, x * 4:(x + pw) * 4] += out * weight
                wsum[y * 4:(y + ph) * 4, x * 4:(x + pw) * 4] += weight
        return np.clip(acc / np.maximum(wsum, 1e-6) + 0.5, 0, 255).astype(np.uint8)

    def _tile(self, src: np.ndarray, y: int, x: int, ph: int, pw: int, th: int, tw: int) -> np.ndarray:
        """Run one tile; a piece smaller than the tile is padded by mirroring and the padding cut off after."""
        piece = src[y:y + ph, x:x + pw]
        if (ph, pw) != (th, tw) and self._tile_size()[1]:
            piece = np.pad(piece, ((0, th - ph), (0, tw - pw), (0, 0)), mode="reflect" if min(ph, pw) > 1 else "edge")
        x_in = np.ascontiguousarray(piece.transpose(2, 0, 1)[None])
        out = self._run(x_in)[0, :, :ph * 4, :pw * 4]
        return np.clip(out.transpose(1, 2, 0) * 255 + 0.5, 0, 255).astype(np.uint8)


def _grid(n: int, tile: int, overlap: int, same: bool) -> tuple[list[int], int]:
    """Where tiles start along one side, and the tile length, so they cover it with at least `overlap`."""
    if n <= tile:
        return [0], (tile if same else n)
    k = math.ceil((n - overlap) / (tile - overlap))
    size = tile if same else math.ceil((n + (k - 1) * overlap) / k)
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


def get_upscaler(model: str = "general", progress=None, log=print) -> Upscaler:
    """One Upscaler per model, kept for the life of the program (choosing the device takes a second)."""
    key = "finest" if model == "finest" else "general"
    if key not in _UPSCALERS:
        _UPSCALERS[key] = Upscaler(key, progress=progress, log=log)
    return _UPSCALERS[key]


# ---------------------------------------------------------------- treatment of one frame

def blend(ai: np.ndarray, small: np.ndarray, strength: float) -> np.ndarray:
    """Mix the AI result with a plain Lanczos upscale of the same frame (keeps natural texture)."""
    if strength >= 0.995:
        return ai
    from PIL import Image
    plain = np.asarray(Image.fromarray(small).resize((ai.shape[1], ai.shape[0]), Image.LANCZOS))
    a = int(round(strength * 256))
    out = ai.astype(np.uint16) * a
    out += plain.astype(np.uint16) * (256 - a)
    out += 128
    return (out >> 8).astype(np.uint8)


def _treat(small: np.ndarray, up: Upscaler, plan: Plan) -> np.ndarray:
    return blend(up.upscale(small), small, plan.ai_strength)


def _add_grain(rgb: np.ndarray, level: int, seed: int | None = None) -> np.ndarray:
    """Fine (1) or filmic (2) grain on the brightness only, like the film grain on the video path."""
    if not level:
        return rgb
    sigma = 2.2 if level == 1 else 4.5
    noise = np.random.default_rng(seed).normal(0, sigma, rgb.shape[:2]).astype(np.float32)
    return np.clip(rgb.astype(np.float32) + noise[..., None] + 0.5, 0, 255).astype(np.uint8)


def to_rgb(im):
    """Any picture as 8-bit RGB (16-bit and 32-bit greyscale scaled down, not clipped to white)."""
    from PIL import Image
    if im.mode in ("I;16", "I;16B", "I;16L", "I", "F"):
        a = np.asarray(im).astype(np.float32)
        top = 65535.0 if im.mode.startswith("I;16") or a.max() > 255 else 255.0
        im = Image.fromarray(np.clip(a / top * 255 + 0.5, 0, 255).astype(np.uint8))
    return im.convert("RGB")


def _pil_cleanup(img, plan: Plan):
    """The picture equivalents of the video clean-up filters (gentle: the AI model cleans up too)."""
    from PIL import Image, ImageFilter
    if plan.deblock:
        img = Image.blend(img, img.filter(ImageFilter.GaussianBlur(0.8)), 0.45)
    if plan.denoise:
        smooth = img.filter(ImageFilter.MedianFilter(3))
        if plan.denoise >= 2:
            smooth = smooth.filter(ImageFilter.GaussianBlur(0.6))
        img = Image.blend(img, smooth, 0.5 if plan.denoise == 1 else 0.8)
    return img


def _cleanup_filters(plan: Plan, info: dict | None = None) -> list[str]:
    """ffmpeg filters that run on the source before the model."""
    f = []
    if plan.deinterlace:
        f.append("bwdif=mode=send_frame:deint=all")
    if plan.deblock:
        f.append("deblock=filter=strong:block=8")
    if plan.denoise == 1:
        f.append("hqdn3d=2:1.5:4:3")
    elif plan.denoise >= 2:
        f.append("hqdn3d=5:4:9:7")
    if plan.deflicker:
        f.append("deflicker=size=7:mode=pm")
    return f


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


def _decode_cmd(media: Media, plan: Plan, size: tuple[int, int], info: dict, at: float | None = None) -> list[str]:
    mw, mh = size
    vf = _cleanup_filters(plan, info)
    if info.get("vfr") and at is None:
        vf.append(f"fps={info['rate']}")
    matrix = "" if info.get("tagged") else (":in_color_matrix=bt709" if (info.get("height") or 0) >= 720
                                             else ":in_color_matrix=bt601")
    vf.append(f"scale={mw}:{mh}:flags=lanczos+accurate_rnd+full_chroma_int{matrix},format=rgb24")
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error"]
    if at is not None:
        cmd += ["-ss", f"{max(0.0, at - 1.0):.3f}"]
    cmd += ["-i", media.path, "-map", "0:v:0", "-an", "-sn", "-vf", ",".join(vf)]
    if at is not None:
        cmd += ["-ss", f"{min(1.0, at):.3f}", "-frames:v", "1"]
    return cmd + ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]


def _encode_cmd(media: Media, plan: Plan, src: tuple[int, int], target: tuple[int, int], rate: Fraction,
                out: Path) -> list[str]:
    deliver = _deliver(media, plan)
    sw, sh = src
    tw, th = target
    vf = [f"scale={tw}:{th}:flags=lanczos+accurate_rnd+full_chroma_int:out_color_matrix=bt709:out_range=tv"]
    pix = {"prores": "yuv422p10le", "h264": "yuv420p", "h265": "yuv420p10le"}[deliver]
    if plan.grain:
        strength = 5 if plan.grain == 1 else 10
        vf += ["format=yuv444p", f"noise=c0s={strength}:c0f=t"]
    vf.append(f"format={pix}")
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{sw}x{sh}", "-r", str(rate), "-i", "-"]
    if media.has_audio:
        cmd += ["-i", media.path, "-map", "0:v:0", "-map", "1:a:0?"]
    else:
        cmd += ["-map", "0:v:0"]
    cmd += ["-vf", ",".join(vf), "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-color_range", "tv"]
    if deliver == "prores":
        cmd += ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", pix]
        cmd += ["-c:a", "pcm_s16le"] if media.has_audio else []
        cmd += ["-f", "mov"]
    elif deliver == "h264":
        cmd += ["-c:v", "libx264", "-crf", "14", "-preset", "slow", "-pix_fmt", pix, "-movflags", "+faststart"]
        cmd += ["-c:a", "aac", "-b:a", "320k"] if media.has_audio else []
        cmd += ["-f", "mp4"]
    else:
        cmd += ["-c:v", "libx265", "-crf", "16", "-preset", "medium", "-pix_fmt", pix, "-tag:v", "hvc1",
                "-x265-params", "log-level=error", "-movflags", "+faststart"]
        cmd += ["-c:a", "aac", "-b:a", "320k"] if media.has_audio else []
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

    def tick(self, done: int, force: bool = False) -> None:
        if not self.progress:
            return
        now = time.monotonic()
        if self.start is None:
            self.start = now
        if not force and now - self.last < 0.3:
            return
        self.last = now
        total = max(self.total, done)
        left = ""
        if done and now - self.start > 1:
            left = f", {_hms((now - self.start) / done * (total - done))} left"
        self.progress(min(1.0, done / total), f"frame {done} of {total}{left}")


# ---------------------------------------------------------------- the whole job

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
    if media.kind == "image":
        log(f"Reading the clip: a {media.width}x{media.height} picture.")
    else:
        log(f"Reading the clip: {media.width}x{media.height}, {media.fps:g} fps, {media.frames} frames, "
            f"{_hms(media.duration)}{', with sound' if media.has_audio else ''}.")
    up = get_upscaler(plan.model, progress=progress, log=log)
    if media.kind == "image":
        result = _run_image(media, plan, out_dir, up, log, progress, cancel)
    else:
        result = _run_video(media, plan, out_dir, up, log, progress, cancel)
    seconds = time.monotonic() - started
    result.update({"folder": str(out_dir), "width": tw, "height": th, "seconds": round(seconds, 1),
                   "provider": up.provider, "plan": plan.to_dict()})
    _learn_speed(up, plan, result)
    _write_report(media, plan, result, findings)
    log(f"Done. Saved {Path(result['output']).name} ({tw}x{th}) in {_hms(seconds)} on the {up.provider}.")
    return result


def _learn_speed(up: Upscaler, plan: Plan, result: dict) -> None:
    """Tell the thinking tool how fast this computer really was, so its time estimates improve."""
    busy = result.pop("_busy", 0.0)
    mpx = result.pop("_mpx", 0.0)
    if busy <= 0.2 or mpx <= 0:
        return
    try:
        from .brain import Memory
        Memory().record_speed(up.provider, plan.model, plan.quality, mpx / busy)
    except Exception:
        pass


def _write_report(media: Media, plan: Plan, result: dict, findings: dict | None) -> None:
    lines = [f"=== {Path(media.path).name}  ({time.strftime('%Y-%m-%d %H:%M')})",
             f"Source: {media.width}x{media.height}" + (f", {media.fps:g} fps, {media.frames} frames, "
                                                       f"{_hms(media.duration)}" if media.kind == "video" else "")]
    if findings:
        for note in findings.get("notes", []):
            lines.append(f"Found: {note}")
    done = _cleanup_words(plan) or ["no clean-up needed"]
    lines.append("Done: " + ", ".join(done) + f"; AI upscale ({plan.model} model, {plan.quality} quality, "
                 f"AI strength {plan.ai_strength:.2f})" + (", fine film grain" if plan.grain == 1 else
                                                           ", filmic grain" if plan.grain == 2 else ""))
    lines.append(f"Delivered: {Path(result['output']).name}, {result['width']}x{result['height']}, "
                 f"{DELIVER_NAMES[_deliver(media, plan)]}")
    lines.append(f"Time: {_hms(result['seconds'])} on the {result['provider']}")
    try:
        with open(Path(result["folder"]) / "Clearline report.txt", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n")
    except OSError:
        pass


def _run_image(media, plan, out_dir, up, log, progress, cancel) -> dict:
    from PIL import Image, ImageOps
    tw, th = target_size(media, plan)
    mw, mh = model_input_size(media, plan)
    with Image.open(media.path) as im:
        im = ImageOps.exif_transpose(im)
        alpha = im.getchannel("A") if "A" in im.getbands() else None
        rgb = to_rgb(im)
    words = _cleanup_words(plan)
    log("Cleaning up: " + (", ".join(w for w in words if w != "steady the flicker") or "nothing needed") + ".")
    rgb = _pil_cleanup(rgb, plan)
    if (mw, mh) != rgb.size:
        rgb = rgb.resize((mw, mh), Image.LANCZOS)
    if cancel is not None and cancel.is_set():
        raise Cancelled("Stopped. Nothing was saved.")
    log(f"Upscaling with the AI on the {up.provider}...")
    if progress:
        progress(0.05, "upscaling the picture")
    t0 = time.monotonic()
    small = np.asarray(rgb)
    big = _treat(small, up, plan)
    busy = time.monotonic() - t0
    if cancel is not None and cancel.is_set():
        raise Cancelled("Stopped. Nothing was saved.")
    log("Finishing: final size, " + ("grain, " if plan.grain else "") + "saving.")
    img = Image.fromarray(big)
    if img.size != (tw, th):
        img = img.resize((tw, th), Image.LANCZOS)
    img = Image.fromarray(_add_grain(np.asarray(img), plan.grain))
    out = output_path(media, plan, out_dir)
    part = out.with_name(f".{out.stem}.part{out.suffix}")
    try:
        if _deliver(media, plan) == "tiff":
            _save_tiff16(np.asarray(img), alpha.resize((tw, th), Image.LANCZOS) if alpha else None, part)
        else:
            if alpha is not None:
                img.putalpha(alpha.resize((tw, th), Image.LANCZOS))
            img.save(part, format="PNG", compress_level=4)
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    if progress:
        progress(1.0, "picture done")
    return {"output": str(out), "frames": 1, "_busy": busy, "_mpx": big.shape[0] * big.shape[1] / 1e6}


def _save_tiff16(rgb: np.ndarray, alpha, path: Path) -> None:
    """A 16-bit TIFF (Pillow cannot write 16-bit colour, so ffmpeg does)."""
    h, w = rgb.shape[:2]
    data, fmt = rgb, "rgb24"
    if alpha is not None:
        data, fmt = np.dstack([rgb, np.asarray(alpha)]), "rgba"
    out_fmt = "rgba64le" if alpha is not None else "rgb48le"
    cmd = [ffmpeg_exe(), "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", fmt, "-s", f"{w}x{h}",
           "-i", "-", "-frames:v", "1", "-pix_fmt", out_fmt, "-compression_algo", "deflate", "-f", "image2",
           "-c:v", "tiff", str(path)]
    r = subprocess.run(cmd, input=np.ascontiguousarray(data).tobytes(), capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("Could not write the TIFF file: " + _last_line(r.stderr))


def _last_line(err: bytes) -> str:
    lines = [x for x in err.decode(errors="replace").splitlines() if x.strip()]
    return lines[-1].strip() if lines else "unknown error"


def _popen(cmd: list[str], **kw) -> subprocess.Popen:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0  # type: ignore[attr-defined]
    return subprocess.Popen(cmd, creationflags=flags, **kw)


def _run_video(media, plan, out_dir, up, log, progress, cancel) -> dict:
    info = _video_info(media.path)
    rate = info["rate"]
    tw, th = target_size(media, plan)
    mw, mh = model_input_size(media, plan)
    ow, oh = mw * 4, mh * 4
    out = output_path(media, plan, out_dir)
    part = out.with_name(f".{out.stem}.part{out.suffix}")
    words = _cleanup_words(plan)
    log("Cleaning up: " + (", ".join(words) or "nothing needed") + ".")
    log(f"Upscaling with the AI on the {up.provider} ({mw}x{mh} to {ow}x{oh}, {plan.model} model)...")
    dec = _popen(_decode_cmd(media, plan, (mw, mh), info), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                 bufsize=0)
    enc = _popen(_encode_cmd(media, plan, (ow, oh), (tw, th), rate, part), stdin=subprocess.PIPE,
                 stderr=subprocess.PIPE, stdout=subprocess.DEVNULL)
    stop = threading.Event()
    q_in: queue.Queue = queue.Queue(maxsize=3)
    q_out: queue.Queue = queue.Queue(maxsize=3)
    errors: list[str] = []
    dec_err, enc_err = bytearray(), bytearray()
    frame_bytes = mw * mh * 3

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
                if not put(q_in, np.frombuffer(buf, np.uint8).reshape(mh, mw, 3)):
                    return
        except Exception as e:  # noqa: BLE001
            errors.append(f"reading failed ({e})")
        put(q_in, None)

    def writer():
        try:
            while True:
                try:
                    item = q_out.get(timeout=0.1)
                except queue.Empty:
                    if stop.is_set():
                        return
                    continue
                if item is None:
                    break
                enc.stdin.write(item.tobytes())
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
                small = q_in.get(timeout=0.2)
            except queue.Empty:
                continue
            if small is None:
                break
            if busy_from is None:
                busy_from = time.monotonic()
            frame = _treat(small, up, plan)
            if not put(q_out, frame, threads[1]):
                break
            done += 1
            ticker.tick(done)
        put(q_out, None, threads[1])
        log("Finishing: " + ("adding fine grain, " if plan.grain else "") +
            f"writing {DELIVER_NAMES[_deliver(media, plan)]}" + (" with the original sound." if media.has_audio else "."))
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
    return {"output": str(out), "frames": done, "_busy": busy, "_mpx": done * ow * oh / 1e6}


# ---------------------------------------------------------------- before / after

def _frame_at(media: Media, plan: Plan, size: tuple[int, int], at: float | None, clean: bool) -> np.ndarray:
    """One frame as RGB at `size` (with the clean-up filters when `clean`)."""
    if media.kind == "image":
        from PIL import Image, ImageOps
        with Image.open(media.path) as im:
            img = to_rgb(ImageOps.exif_transpose(im))
        if clean:
            img = _pil_cleanup(img, plan)
        if img.size != size:
            img = img.resize(size, Image.LANCZOS)
        return np.asarray(img)
    info = _video_info(media.path)
    t = media.duration / 2 if at is None else max(0.0, min(float(at), max(0.0, media.duration - 0.05)))
    p = plan if clean else Plan()
    r = subprocess.run(_decode_cmd(media, p, size, info, at=t), capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW if sys.platform.startswith("win") else 0)
    data = r.stdout
    need = size[0] * size[1] * 3
    if len(data) < need:  # very near the end: take the first frame instead
        r = subprocess.run(_decode_cmd(media, p, size, info, at=0.0), capture_output=True)
        data = r.stdout
    if len(data) < need:
        raise RuntimeError("Could not read a frame from the clip: " + _last_line(r.stderr))
    return np.frombuffer(data[:need], np.uint8).reshape(size[1], size[0], 3)


def preview(path: str | Path, plan: Plan | None = None, at: float | None = None):
    """(before, after) of one frame at the finished size: before is a plain Lanczos upscale of the
    source, after is the full treatment. The middle of the clip when `at` is None."""
    from PIL import Image
    plan = plan or Plan()
    media = probe(path)
    tw, th = target_size(media, plan)
    src = _frame_at(media, plan, (media.width, media.height), at, clean=False)
    before = Image.fromarray(src).resize((tw, th), Image.LANCZOS)
    small = _frame_at(media, plan, model_input_size(media, plan), at, clean=True)
    up = get_upscaler(plan.model)
    after = Image.fromarray(_treat(small, up, plan))
    if after.size != (tw, th):
        after = after.resize((tw, th), Image.LANCZOS)
    after = Image.fromarray(_add_grain(np.asarray(after), plan.grain, seed=1))
    return before, after
