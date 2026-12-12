"""Optional cloud upscaling on fal.ai (needs the person's own fal.ai key; pay per use).

The clip is sent to fal.ai AS IT IS (the original file): the cloud models do their own
clean-up, and sending the original keeps the best detail. The plan's local clean-up
settings (denoise, deblock, deflicker) are not applied on this route; film grain is
added afterwards, as on the local route. What comes
back is scaled to the exact delivery size on this computer when the model's own size
differs, re-encoded to the plan's delivery format (ProRes 422 HQ by default) and given
the source's sound again (most cloud upscalers drop the audio).

Facts about the models below (checked 2026-12-12 on the official fal.ai model pages:
the "llms.txt" pages are the machine-readable copies of each model page)
---------------------------------------------------------------------------------------
VIDEO
* topaz/upscale/video/generative  "Topaz Starlight" (diffusion; for soft AI video / old footage)
    inputs: video_url, model ("Starlight Precise 2.6" default | "Starlight HQ" | "Starlight Mini"
    | "Starlight Sharp" | "Starlight Fast 2"), upscale_factor 1-4 (default 2), target_fps 16-60
    (interpolates only if it differs from the source), softness 1-5 (Precise 2.6 only),
    H264_output (default false = H.265), enable_safety_checker.  output: {"video": {"url"}}
    price (30 fps; 60 fps doubles): Precise 2.6/HQ/Mini/Sharp $1.20 per 10 s up to 1080p,
    $2.60 per 10 s at 4K; Fast 2 $0.60 / $1.30.  No length/size limit stated.
    https://fal.ai/models/topaz/upscale/video/generative/llms.txt
* topaz/upscale/video/creative  "Topaz Astra 2" (generative; invents new detail)
    inputs: video_url, prompt (limits input to 450 frames), creativity 0-1 (0.5), realism 0-1,
    sharp 0-1, upscale_factor 1-4 (may be overridden, typically to 4K), target_fps, H264_output.
    price: $3.00 per 10 s up to 1080p, $5.00 per 10 s at 4K (30 fps; 60 fps doubles).
    https://fal.ai/models/topaz/upscale/video/creative/llms.txt
* topaz/upscale/video/precision  "Topaz Proteus" (classic Topaz Video AI models; faithful)
    inputs: video_url, model ("Proteus" default, "Iris", "Artemis High Quality", "Gaia HQ", ...
    21 options), upscale_factor 1-4, target_fps, compression/noise/halo 0-1, grain 0-0.1,
    recover_detail 0-1, H264_output.  price: $0.10 per 10 s at 720p, $0.20 at 1080p, $0.60 at
    4K (30 fps; a 1-minute 4K job is quoted at $3.10).
    https://fal.ai/models/topaz/upscale/video/precision/llms.txt
  (the older id fal-ai/topaz/upscale/video takes the same inputs plus all model families;
   $0.01 / $0.02 / $0.08 per second up to 720p / 1080p / above 1080p:
   https://fal.ai/models/fal-ai/topaz/upscale/video/llms.txt)
* blackforestlabs/flux-video-upscale  "FLUX Video Upscale"
    inputs: video_url (MP4, max 20 s and 50 MB), upscale_factor 1.5-3 (default 2),
    creativity 0 (source-faithful) | 1 (creative, default), prompt, safety_tolerance 0-4.
    price per second of output: precise $0.084 (1080p) / $0.15 (2K) / $0.33 (4K);
    creative $0.12 / $0.21 / $0.474.
    https://fal.ai/models/blackforestlabs/flux-video-upscale/llms.txt
* fal-ai/seedvr/upscale/video  "SeedVR2" (ByteDance one-step diffusion restorer)
    inputs: video_url, upscale_mode "factor" (default) | "target", upscale_factor 1-10 (2),
    target_resolution 720p/1080p/1440p/2160p, noise_scale 0-1 (0.1), seed, output_format
    "X264 (.mp4)" | "VP9 (.webm)" | "PRORES4444 (.mov)" | "GIF (.gif)", output_quality
    low/medium/high/maximum, output_write_mode.  output: {"video", "seed"}
    price: $0.001 per megapixel of video data (width x height x frames of the output);
    1920x1080 x 121 frames = $0.25.   https://fal.ai/models/fal-ai/seedvr/upscale/video/llms.txt
* fal-ai/video-upscaler  "Real-ESRGAN video" (cheap, quick fallback)
    inputs: video_url, scale 1-8 (default 2).  price: $0.0008 per megapixel.
    https://fal.ai/models/fal-ai/video-upscaler/llms.txt
  Also seen, not offered: fal-ai/bytedance-upscaler/upscale/video ($0.0288/s at 4K, but
  target_fps must be 24-120, so 23.976 fps film cannot keep its rate), fal-ai/flashvsr,
  clarityai/crystal-video-upscaler, bria/video/increase-resolution
  (https://fal.ai/learn/tools/video-to-video-upscalers).
IMAGES
* topaz/upscale/image/precision  "Topaz photo" (Standard V2 default, High Fidelity V3, CGI, ...)
    inputs: image_url, model, upscale_factor 1-4, output_format jpeg|png, face_enhancement (true),
    sharpen/denoise/fix_compression 0-1.  output: {"image": {"url", ...}}
    price: $0.08 per started 24 MP of output.
    https://fal.ai/models/topaz/upscale/image/precision/llms.txt
* fal-ai/seedvr/upscale/image  "SeedVR2 still": same controls as the video one, output_format
    png|jpg|webp; $0.001 per megapixel.  https://fal.ai/models/fal-ai/seedvr/upscale/image/llms.txt
* fal-ai/recraft/upscale/crisp  "Recraft Crisp": image_url (must be PNG) only, no size control;
    $0.004 per image.  https://fal.ai/models/fal-ai/recraft/upscale/crisp/llms.txt
  Others listed at https://fal.ai/learn/tools/image-to-image-upscalers (Topaz generative
  $0.24 per 24 MP, Clarity $0.03 per MP, ...).
KEY CHECK
* GET https://api.fal.ai/v1/account/billing?expand=credits with "Authorization: Key <key>"
  returns {"username", "credits": {"current_balance", "currency"}} (needs a key with billing
  permission); GET https://api.fal.ai/v1/models?limit=1 works with any API key; 401 = wrong key.
  https://fal.ai/docs/platform-apis/v1/account/billing.md ,
  https://fal.ai/docs/api-reference/platform-apis/authentication.md
Not verifiable without a real key: exact output sizes/codecs each model returns, how long
each takes, the wording of fal.ai's "out of credit" and "too long" errors (matched loosely
below), and whether cancelling a request that has already started is still billed.
"""
from __future__ import annotations

import base64
import math
import os
import re
import shutil
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

from clearline import keys

try:  # the shared types live in engine.py (see DESIGN.md)
    from clearline.engine import Media, Plan, target_size, probe, ffmpeg_exe
except Exception:  # pragma: no cover - engine.py not there yet (parallel work): same contract
    from dataclasses import dataclass, fields as _fields

    @dataclass
    class Media:
        path: str
        kind: str
        width: int
        height: int
        fps: float = 0.0
        frames: int = 1
        duration: float = 0.0
        has_audio: bool = False
        codec: str = ""

    @dataclass
    class Plan:
        size: str = "4k"
        quality: str = "fast"
        model: str = "general"
        ai_strength: float = 0.85
        denoise: int = 0
        deblock: bool = False
        deflicker: bool = False
        grain: int = 0
        deliver: str = "prores"
        engine: str = "local"
        cloud_model: str = ""

        def to_dict(self) -> dict:
            return asdict(self)

        @classmethod
        def from_dict(cls, d) -> "Plan":
            names = {f.name for f in _fields(cls)}
            return cls(**{k: v for k, v in (d or {}).items() if k in names})

    def target_size(media, plan):
        sw, sh = media.width, media.height
        if plan.size in ("2x", "4x"):
            k = int(plan.size[0])
            return sw * k // 2 * 2, sh * k // 2 * 2
        bw, bh = (1920, 1080) if plan.size == "1080p" else (3840, 2160)
        if sh > sw:
            bw, bh = bh, bw
        s = min(bw / sw, bh / sh)
        w, h = int(round(sw * s / 2)) * 2, int(round(sh * s / 2)) * 2
        return max(w, sw), max(h, sh)

    def probe(path):
        path = str(path)
        if Path(path).suffix.lower() in IMAGE_EXTS:
            from PIL import Image
            with Image.open(path) as im:
                return Media(path, "image", im.width, im.height, 0.0, 1, 0.0, False,
                             (im.format or "").lower())
        import av
        with av.open(path) as c:
            v = c.streams.video[0]
            fps = float(v.average_rate or v.guessed_rate or 0)
            dur = float(c.duration / 1e6) if c.duration else float(v.duration * v.time_base or 0)
            frames = v.frames or int(round(dur * fps))
            return Media(path, "video", v.codec_context.width, v.codec_context.height, fps,
                         frames, dur, bool(c.streams.audio), v.codec_context.name)

    def ffmpeg_exe():
        try:
            import imageio_ffmpeg
            return imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            return shutil.which("ffmpeg") or "ffmpeg"

try:
    from clearline.engine import Cancelled
except Exception:
    class Cancelled(RuntimeError):
        """The person pressed Cancel."""


class CloudError(RuntimeError):
    """Something went wrong on the cloud route; str(e) is plain English for the window."""


class _JobError(Exception):
    """fal.ai finished the job with an error (reported in the status, not as an HTTP error)."""
    status_code = 400

    def __init__(self, message, error_type=None):
        super().__init__(message)
        self.message = f"{message} ({error_type})" if error_type else str(message)


IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}
POLL_S = 2.0            # seconds between status checks (tests set 0)
REPORT = "Clearline report.txt"
BILLING_URL = "https://fal.ai/dashboard/billing"
KEYS_URL = "https://fal.ai/dashboard/keys"

# Price tiers by output pixel count.
P720, P1080, P2K, P4K = 1280 * 720, 1920 * 1080, 2560 * 1440, 3840 * 2160

MODELS: list[dict] = [
    # ---- video ----
    {"id": "topaz-starlight", "kind": "video", "recommended": True,
     "name": "Topaz Starlight (best)",
     "endpoint": "topaz/upscale/video/generative",
     "what": "Topaz's diffusion upscaler (Starlight Precise 2.6). Rebuilds real detail in soft "
             "AI video and old footage while staying true to the shot. The premium choice for 4K delivery.",
     "price_note": "$0.12 a second up to 1080p, $0.26 a second at 4K (double above 30 fps)",
     "usd_per_second": [(P1080, 0.12), (P4K, 0.26)], "fps_double_above": 30.5,
     "factor": (1.0, 4.0), "factor_arg": "upscale_factor",
     "args": {"model": "Starlight Precise 2.6", "H264_output": False},
     "max_output": "4x (up to 4K)", "max_seconds": None, "max_mb": None, "speed_hint": 30.0},
    {"id": "topaz-proteus", "kind": "video", "recommended": False,
     "name": "Topaz Proteus (good value)",
     "endpoint": "topaz/upscale/video/precision",
     "what": "Topaz Video AI's classic Proteus model. Faithful and clean, no invented detail. "
             "Best for footage that is already fairly sharp.",
     "price_note": "$0.01 a second at 720p, $0.02 at 1080p, $0.06 at 4K (double above 30 fps)",
     "usd_per_second": [(P720, 0.01), (P1080, 0.02), (P4K, 0.06)], "fps_double_above": 30.5,
     "factor": (1.0, 4.0), "factor_arg": "upscale_factor",
     "args": {"model": "Proteus", "H264_output": False},
     "max_output": "4x (up to 4K)", "max_seconds": None, "max_mb": None, "speed_hint": 4.0},
    {"id": "topaz-astra", "kind": "video", "recommended": False,
     "name": "Topaz Astra 2 (creative)",
     "endpoint": "topaz/upscale/video/creative",
     "what": "Topaz's most creative upscaler: invents new fine detail. Striking, but can change "
             "faces and textures; check every shot.",
     "price_note": "$0.30 a second up to 1080p, $0.50 a second at 4K (double above 30 fps)",
     "usd_per_second": [(P1080, 0.30), (P4K, 0.50)], "fps_double_above": 30.5,
     "factor": (1.0, 4.0), "factor_arg": "upscale_factor", "args": {"H264_output": False},
     "max_output": "usually 4K", "max_seconds": None, "max_mb": None, "speed_hint": 40.0},
    {"id": "flux-video", "kind": "video", "recommended": False,
     "name": "FLUX Video Upscale",
     "endpoint": "blackforestlabs/flux-video-upscale",
     "what": "Black Forest Labs' video upscaler in faithful mode. Very sharp; short clips only "
             "(20 seconds, 50 MB, MP4).",
     "price_note": "$0.084 a second at 1080p, $0.15 at 2K, $0.33 at 4K",
     "usd_per_second": [(P1080, 0.084), (P2K, 0.15), (P4K, 0.33)],
     "factor": (1.5, 3.0), "factor_arg": "upscale_factor", "args": {"creativity": 0},
     "max_output": "3x (up to 4K)", "max_seconds": 20, "max_mb": 50, "mp4_only": True,
     "speed_hint": 20.0},
    {"id": "seedvr2-video", "kind": "video", "recommended": False,
     "name": "SeedVR2",
     "endpoint": "fal-ai/seedvr/upscale/video",
     "what": "ByteDance's one-step restoring upscaler. Good detail for little money.",
     "price_note": "$0.001 per megapixel of output (about $0.20 a second of 4K at 24 fps)",
     "usd_per_megapixel": 0.001,
     "factor": (1.0, 10.0), "factor_arg": "upscale_factor",
     "args": {"upscale_mode": "factor", "output_format": "X264 (.mp4)", "output_quality": "maximum"},
     "max_output": "10x", "max_seconds": None, "max_mb": None, "speed_hint": 15.0},
    {"id": "realesrgan-video", "kind": "video", "recommended": False,
     "name": "Real-ESRGAN (cheapest)",
     "endpoint": "fal-ai/video-upscaler",
     "what": "The classic Real-ESRGAN upscaler (the same family as the free one on this computer), "
             "run on fal.ai's fast graphics cards. Cheap and quick.",
     "price_note": "$0.0008 per megapixel of output (about $0.16 a second of 4K at 24 fps)",
     "usd_per_megapixel": 0.0008,
     "factor": (1.0, 8.0), "factor_arg": "scale", "args": {},
     "max_output": "8x", "max_seconds": None, "max_mb": None, "speed_hint": 3.0},
    # ---- stills ----
    {"id": "topaz-image", "kind": "image", "recommended": True,
     "name": "Topaz photo upscale (best)",
     "endpoint": "topaz/upscale/image/precision",
     "what": "Topaz Gigapixel's Standard V2 model. Natural, faithful detail for stills and frames.",
     "price_note": "$0.08 per picture up to 24 megapixels (a 4K still is about 8)",
     "usd_per_24mp": 0.08,
     "factor": (1.0, 4.0), "factor_arg": "upscale_factor",
     "args": {"model": "Standard V2", "output_format": "png"},
     "max_output": "4x", "max_seconds": None, "max_mb": None, "speed_hint": 0.0},
    {"id": "seedvr2-image", "kind": "image", "recommended": False,
     "name": "SeedVR2 still",
     "endpoint": "fal-ai/seedvr/upscale/image",
     "what": "ByteDance's restoring upscaler for stills. Strong on soft AI pictures.",
     "price_note": "$0.001 per megapixel of output (under 1 cent for a 4K still)",
     "usd_per_megapixel": 0.001,
     "factor": (1.0, 10.0), "factor_arg": "upscale_factor",
     "args": {"upscale_mode": "factor", "output_format": "png"},
     "max_output": "10x", "max_seconds": None, "max_mb": None, "speed_hint": 0.0},
    {"id": "recraft-crisp", "kind": "image", "recommended": False,
     "name": "Recraft Crisp (cheapest)",
     "endpoint": "fal-ai/recraft/upscale/crisp",
     "what": "Recraft's crisp upscaler. Clean edges, fixed size step (Clearline sizes it to fit).",
     "price_note": "$0.004 per picture",
     "usd_per_image": 0.004,
     "factor": None, "factor_arg": None, "args": {}, "png_only": True,
     "max_output": "fixed step", "max_seconds": None, "max_mb": None, "speed_hint": 0.0},
]


def model_by_id(model_id: str) -> dict:
    for m in MODELS:
        if m["id"] == model_id:
            return m
    raise CloudError(f"Clearline does not know the cloud model \"{model_id}\".")


def recommended(kind: str) -> dict:
    return next(m for m in MODELS if m["kind"] == kind and m.get("recommended"))


def choose_model(media, plan) -> dict:
    """The plan's cloud model when it suits this kind of file, otherwise the recommended one."""
    if plan.cloud_model:
        try:
            m = model_by_id(plan.cloud_model)
            if m["kind"] == media.kind:
                return m
        except CloudError:
            pass
    return recommended(media.kind)


# ------------------------------------------------------------------------- key
def available(settings: dict | None = None) -> bool:
    """True when a fal.ai key is saved."""
    try:
        return bool(keys.load_key(settings))
    except Exception:
        return False


def _http_get(url: str, key: str, timeout: float = 15.0):
    """(status code, parsed JSON or None). Raises on network trouble."""
    import httpx
    r = httpx.get(url, headers={"Authorization": f"Key {key}"}, timeout=timeout)
    try:
        body = r.json()
    except ValueError:
        body = None
    return r.status_code, body


def test_key(key: str) -> tuple[bool, str]:
    """Check a key with a free call to fal.ai (no upscaling, nothing billed)."""
    key = (key or "").strip()
    if not keys.looks_like_key(key):
        return False, ("That does not look like a fal.ai key. Copy it again from "
                       f"{KEYS_URL}: it looks like two parts joined by a colon.")
    try:
        code, body = _http_get("https://api.fal.ai/v1/account/billing?expand=credits", key)
        if code == 200:
            credits = (body or {}).get("credits") or {}
            bal = credits.get("current_balance")
            if isinstance(bal, (int, float)):
                if bal <= 0:
                    return True, ("The key works, but the fal.ai account has no credit left. "
                                  f"Add some at {BILLING_URL} before upscaling.")
                return True, f"The key works. Credit left on fal.ai: ${bal:,.2f}."
            return True, "The key works."
        if code == 401:
            return False, _bad_key_text()
        # 403 (a key without billing permission) or anything else: try the model list.
        code, _ = _http_get("https://api.fal.ai/v1/models?limit=1", key)
        if code == 200:
            return True, ("The key works. (fal.ai does not show this key the credit balance; "
                          f"you can see it at {BILLING_URL}.)")
        if code in (401, 403):
            return False, _bad_key_text()
        return False, f"fal.ai answered with an error ({code}). Try again in a minute."
    except Exception as e:  # network down, proxy, DNS...
        return False, explain(e)


def _bad_key_text() -> str:
    return ("fal.ai did not accept this key. Copy it again from "
            f"{KEYS_URL} (the whole key, both parts) and paste it into Settings.")


# ------------------------------------------------------------- sizes and costs
def plan_factor(media, plan, model: dict) -> dict:
    """How to reach the delivery size with this model.
    Returns {"target": (w, h), "need": float, "factor": float or None, "model_size": (w, h),
             "local_step": "" | "down" | "up"}: `model_size` is what the model should deliver;
    `local_step` says whether this computer then scales down (the model overshoots) or up (the
    model's largest step is not enough) to reach the exact delivery size."""
    tw, th = target_size(media, plan)
    sw, sh = max(1, media.width), max(1, media.height)
    need = max(tw / sw, th / sh)
    rng = model.get("factor")
    if rng is None:          # fixed step (e.g. Recraft Crisp): assume it doubles
        factor = None
        mw, mh = sw * 2, sh * 2
    else:
        lo, hi = rng
        factor = min(max(math.ceil(need * 100 - 1e-6) / 100, lo), hi)
        mw, mh = int(round(sw * factor)), int(round(sh * factor))
    if (mw, mh) == (tw, th):
        step = ""
    elif mw >= tw and mh >= th:
        step = "down"
    else:
        step = "up"
    return {"target": (tw, th), "need": need, "factor": factor, "model_size": (mw, mh),
            "local_step": step}


def _tier_price(tiers, pixels: int) -> float:
    for limit, usd in tiers:
        if pixels <= limit * 1.02:      # a little slack: 3840x2076 is still "4K"
            return usd
    return tiers[-1][1] * pixels / tiers[-1][0]   # bigger than the top tier: pro rata


def _frames(media) -> int:
    if media.kind != "video":
        return 1
    return int(media.frames or round(media.duration * media.fps) or 1)


def estimate_cost(media, model_id: str, plan) -> float:
    """Expected fal.ai price in US dollars for this file with this model (from fal's published
    prices; fal bills on what it delivers, so the real figure can differ by a few cents)."""
    m = model_by_id(model_id)
    if m["kind"] != media.kind:
        raise CloudError(f"{m['name']} is for {m['kind']}s, not {media.kind}s.")
    mw, mh = plan_factor(media, plan, m)["model_size"]
    pixels = mw * mh
    if "usd_per_second" in m:
        usd = _tier_price(m["usd_per_second"], pixels) * max(media.duration, 1.0)
        if media.fps > m.get("fps_double_above", 1e9):
            usd *= 2
    elif "usd_per_megapixel" in m:
        usd = m["usd_per_megapixel"] * pixels * _frames(media) / 1e6
    elif "usd_per_24mp" in m:
        usd = m["usd_per_24mp"] * max(1, math.ceil(pixels / 24e6))
    else:
        usd = m["usd_per_image"]
    return round(usd, 2) if usd >= 0.01 else round(usd, 4)


def _arguments(model: dict, url: str, factor) -> dict:
    args = dict(model.get("args") or {})
    args["image_url" if model["kind"] == "image" else "video_url"] = url
    if model.get("factor_arg") and factor is not None:
        args[model["factor_arg"]] = factor
    return args


def _check_limits(media, model: dict) -> None:
    name = model["name"]
    lim = model.get("max_seconds")
    if lim and media.duration > lim:
        raise CloudError(f"{name} takes clips up to {lim} seconds and this one is "
                         f"{media.duration:.0f} s. Pick another cloud model or trim the clip.")
    mb = model.get("max_mb")
    size_mb = os.path.getsize(media.path) / 1e6
    if mb and size_mb > mb:
        raise CloudError(f"{name} takes files up to {mb} MB and this one is {size_mb:.0f} MB. "
                         "Pick another cloud model (Topaz Starlight has no such limit).")


# ------------------------------------------------------------------ errors
def explain(exc: BaseException, model: dict | None = None) -> str:
    """A plain-English sentence for anything fal.ai or the network threw."""
    if isinstance(exc, (CloudError, Cancelled)):
        return str(exc)
    name = model["name"] if model else "The cloud model"
    status = getattr(exc, "status_code", None)
    raw = getattr(exc, "message", None) or str(exc)
    if isinstance(raw, (list, tuple)):  # validation errors come as a list of {"msg": ...}
        raw = "; ".join(str(i.get("msg", i)) if isinstance(i, dict) else str(i) for i in raw)
    raw = str(raw)
    low = raw.lower()
    if status is not None:
        if status == 402 or any(w in low for w in ("balance", "credit", "locked", "payment",
                                                   "billing", "insufficient funds")):
            return ("Your fal.ai account has run out of credit. Top it up at "
                    f"{BILLING_URL}, then press the button again.")
        if status == 401 or (status == 403 and "safety" not in low):
            return _bad_key_text()
        if "safety" in low or "nsfw" in low or "content policy" in low:
            return (f"fal.ai's content filter refused this {'picture' if model and model['kind'] == 'image' else 'clip'}. "
                    "Use the free upscaler on this computer for it.")
        if status == 413 or "too large" in low or "file size" in low:
            return f"The file is too big for {name}. Try a shorter clip or another cloud model."
        if any(w in low for w in ("duration", "too long", "frames", "length", "resolution")):
            return (f"{name} cannot take this clip ({_short(raw)}). Try a shorter or smaller "
                    "clip, or another cloud model.")
        if status == 429:
            return "fal.ai is busy right now (too many requests). Wait a minute and try again."
        if status >= 500:
            return "fal.ai is having trouble at the moment. Try again in a few minutes."
        return f"fal.ai could not use this file: {_short(raw)}"
    cls = type(exc).__name__
    if "Timeout" in cls or isinstance(exc, TimeoutError):
        return "fal.ai took too long to answer. Check the internet connection and try again."
    if isinstance(exc, OSError) or any(w in cls for w in ("Connect", "Network", "Proxy",
                                                           "Transport", "Remote")):
        return "Could not reach fal.ai. Check the internet connection and try again."
    return f"The cloud upscale failed: {_short(raw) or cls}"


def _short(text: str, n: int = 160) -> str:
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text if len(text) <= n else text[: n - 1] + "…"


# --------------------------------------------------------------- the job
def _make_client(key: str):
    import fal_client
    return fal_client.SyncClient(key=key)


def _download(url: str, dest: Path) -> None:
    """Fetch the finished file (fal.ai's file links need no key)."""
    if url.startswith("data:"):
        dest.write_bytes(base64.b64decode(url.split(",", 1)[1]))
        return
    import httpx
    part = dest.with_name(dest.name + ".part")
    with httpx.stream("GET", url, timeout=httpx.Timeout(60.0, read=300.0),
                      follow_redirects=True) as r:
        r.raise_for_status()
        with open(part, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    part.replace(dest)


def _result_url(result) -> str:
    if isinstance(result, dict):
        for k in ("video", "image"):
            v = result.get(k)
            if isinstance(v, dict) and v.get("url"):
                return v["url"]
        imgs = result.get("images")
        if isinstance(imgs, list) and imgs and isinstance(imgs[0], dict) and imgs[0].get("url"):
            return imgs[0]["url"]
    raise CloudError("fal.ai finished but sent no file back. Nothing was saved; try again.")


def _clock(s: float) -> str:
    s = int(round(s))
    if s < 60:
        return f"{s} s"
    return f"{s // 60} min {s % 60} s" if s < 3600 else f"{s // 3600} h {s % 3600 // 60} min"


def _log_text(logs) -> str:
    if not logs:
        return ""
    last = logs[-1]
    return _short(last.get("message", "") if isinstance(last, dict) else str(last), 90)


def _percent(logs) -> float | None:
    for entry in reversed(logs or []):
        msg = entry.get("message", "") if isinstance(entry, dict) else str(entry)
        m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%", msg)
        if m:
            return min(float(m.group(1)), 100.0) / 100
    return None


def _wait(cancel, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cancel is not None and cancel.is_set():
            return
        time.sleep(min(0.2, max(0.0, end - time.monotonic())))


def _video_args(deliver: str) -> tuple[list[str], str]:
    if deliver == "h264":
        return (["-c:v", "libx264", "-preset", "slow", "-crf", "14", "-pix_fmt", "yuv420p",
                 "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart"], ".mp4")
    if deliver == "h265":
        return (["-c:v", "libx265", "-preset", "medium", "-crf", "14", "-pix_fmt", "yuv420p10le",
                 "-tag:v", "hvc1", "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart"], ".mp4")
    return (["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0", "-pix_fmt", "yuv422p10le",
             "-c:a", "pcm_s16le"], ".mov")


def _video_info(path: Path) -> dict:
    import av
    with av.open(str(path)) as c:
        v = c.streams.video[0]
        fps = float(v.average_rate or v.guessed_rate or 0)
        dur = float(c.duration / 1e6) if c.duration else 0.0
        return {"width": v.codec_context.width, "height": v.codec_context.height,
                "codec": v.codec_context.name, "audio": bool(c.streams.audio),
                "frames": v.frames or int(round(dur * fps))}


def _finish_video(got: Path, media, target, deliver: str, out: Path, log, grain: int = 0) -> dict:
    """Scale to the exact delivery size, encode the delivery format and put the source's sound
    back, in one ffmpeg pass; skipped when the file is already right."""
    info = _video_info(got)
    tw, th = target
    venc, ext = _video_args(deliver)
    out = out.with_suffix(ext)
    same_codec = {"h264": "h264", "h265": "hevc"}.get(deliver) == info["codec"]
    if ((info["width"], info["height"]) == (tw, th) and same_codec and not grain
            and (info["audio"] or not media.has_audio)):
        shutil.move(str(got), out)
        return {**info, "output": out}
    what = []
    if (info["width"], info["height"]) != (tw, th):
        what.append(f"sizing {info['width']}x{info['height']} to {tw}x{th}")
    what.append({"prores": "ProRes 422 HQ", "h264": "H.264", "h265": "H.265 10-bit"}.get(deliver, deliver))
    if grain:
        what.append("film grain")
    if media.has_audio:
        what.append("putting the original sound back")
    vf = f"scale={tw}:{th}:flags=lanczos,setsar=1"
    if grain:
        vf += f",format=yuv444p,noise=c0s={5 if grain == 1 else 10}:c0f=t"
    log("Finishing: " + ", ".join(what) + ".")
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(got),
           "-i", str(media.path), "-map", "0:v:0", "-map", "1:a?" if media.has_audio else "0:a?",
           "-vf", vf,
           "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
           *venc, str(out)]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0 or not out.exists():
        raise CloudError("The cloud file came back but could not be finished on this computer: "
                         + _short(p.stderr or "ffmpeg failed"))
    got.unlink(missing_ok=True)
    return {**_video_info(out), "output": out}


def _finish_image(got: Path, target, deliver: str, out: Path, log) -> dict:
    from PIL import Image
    ext = ".tiff" if deliver == "tiff" else ".png"
    out = out.with_suffix(ext)
    with Image.open(got) as im:
        im.load()
        if im.size != tuple(target):
            log(f"Finishing: sizing {im.width}x{im.height} to {target[0]}x{target[1]}.")
            im = im.resize(tuple(target), Image.LANCZOS)
        else:
            log("Finishing: saving the picture.")
        if im.mode not in ("RGB", "RGBA", "I;16", "L"):
            im = im.convert("RGB")
        im.save(out)
    got.unlink(missing_ok=True)
    with Image.open(out) as im:
        return {"width": im.width, "height": im.height, "frames": 1, "output": out}


def _png_copy(path: Path, folder: Path) -> Path:
    from PIL import Image
    dest = folder / (path.stem + " (for upload).png")
    with Image.open(path) as im:
        im.save(dest)
    return dest


def upscale(path, plan, out_dir, log=print, progress=None, cancel=None, *,
            key: str | None = None, media=None) -> dict:
    """Upscale one file on fal.ai. Same contract as `engine.run`: returns
    {"folder", "output", "width", "height", "frames", "seconds", "provider", "plan"} plus
    "model" (the cloud model id) and "cost_usd" (the estimate). The ORIGINAL file is sent
    (no local clean-up first; the cloud models restore on their own)."""
    t0 = time.monotonic()
    path = Path(path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    say = progress or (lambda part, detail: None)
    key = (key or keys.load_key() or "").strip()
    if not key:
        raise CloudError("No fal.ai key is saved. Add one in Settings, or use the free "
                         "upscaler on this computer.")

    log("Reading the clip…")
    say(0.0, "Reading the clip")
    media = media or probe(str(path))
    model = choose_model(media, plan)
    fit = plan_factor(media, plan, model)
    tw, th = fit["target"]
    cost = estimate_cost(media, model["id"], plan)
    _check_limits(media, model)
    log(f"Reading the clip: {media.width}x{media.height}"
        + (f", {media.fps:.3g} fps, {media.duration:.1f} s" if media.kind == "video" else "")
        + f". Cloud model: {model['name']}, about ${cost:.2f}.")
    log("Cleaning up: left to the cloud model (the original file is sent).")

    upload_path = path
    temp_upload = None
    if (model.get("png_only") and path.suffix.lower() != ".png") or \
            (model.get("mp4_only") and path.suffix.lower() != ".mp4"):
        if model.get("png_only"):
            temp_upload = upload_path = _png_copy(path, out_dir)
        else:
            raise CloudError(f"{model['name']} takes MP4 files only. Pick another cloud model "
                             "(Topaz Starlight takes any video).")

    client = _make_client(key)
    handle = None
    try:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled.")
        mb = os.path.getsize(upload_path) / 1e6
        log(f"Upscaling on fal.ai with {model['name']}: sending the file ({mb:.0f} MB)…")
        say(0.02, f"Sending the file to fal.ai ({mb:.0f} MB)")
        url = client.upload_file(upload_path)
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled.")
        handle = client.submit(model["endpoint"], arguments=_arguments(model, url, fit["factor"]))
        log("Upscaling: fal.ai has the job"
            + (f" ({fit['factor']:g}x, to {fit['model_size'][0]}x{fit['model_size'][1]})."
               if fit["factor"] else "."))
        say(0.10, "Waiting for fal.ai")
        result = _poll(client, handle, model, media, log, say, cancel)
    except Cancelled:
        if handle is not None:
            try:
                handle.cancel()
                log("Cancelled. fal.ai was asked to stop the job (a job that had already started "
                    "may still be charged).")
            except Exception:
                log("Cancelled. (fal.ai had already started the job, so it may still be charged.)")
        else:
            log("Cancelled before anything was sent to fal.ai.")
        raise
    except Exception as e:
        raise CloudError(explain(e, model)) from e
    finally:
        if temp_upload is not None:
            temp_upload.unlink(missing_ok=True)

    log("Finishing: bringing the result back from fal.ai…")
    say(0.88, "Downloading the result")
    res_url = _result_url(result)
    ext = Path(res_url.split("?")[0]).suffix.lower() if not res_url.startswith("data:") else ""
    got = out_dir / (path.stem + " - cloud download" + (ext or (".png" if media.kind == "image" else ".mp4")))
    try:
        _download(res_url, got)
    except Exception as e:
        raise CloudError("The upscaled file is ready on fal.ai but could not be downloaded: "
                         + explain(e, model)) from e
    if cancel is not None and cancel.is_set():
        got.unlink(missing_ok=True)
        log("Cancelled.")
        raise Cancelled("Cancelled.")

    say(0.94, "Finishing")
    final = out_dir / f"{path.stem} - Clearline {tw}x{th} (cloud)"
    try:
        if media.kind == "image":
            info = _finish_image(got, (tw, th), plan.deliver, final, log)
        else:
            info = _finish_video(got, media, (tw, th), plan.deliver, final, log, plan.grain)
    except CloudError:
        raise
    except Exception as e:
        raise CloudError("The file fal.ai sent back could not be opened. Nothing was saved; "
                         f"try again. ({_short(str(e), 100)})") from e
    output = Path(info["output"])
    seconds = time.monotonic() - t0
    provider = f"fal.ai cloud ({model['name']})"
    _write_report(out_dir, path, media, plan, model, fit, cost, output, info, seconds)
    say(1.0, "Done")
    log(f"Done. {output.name} ({info['width']}x{info['height']}) in {_clock(seconds)}.")
    return {"folder": str(out_dir), "output": str(output), "width": info["width"],
            "height": info["height"], "frames": info.get("frames") or _frames(media),
            "seconds": round(seconds, 1), "provider": provider, "plan": plan.to_dict(),
            "model": model["id"], "cost_usd": cost}


def _poll(client, handle, model, media, log, say, cancel):
    import fal_client
    expected = max(20.0, (media.duration or 1.0) * model.get("speed_hint", 10.0))
    started = None
    last_line = ""
    while True:
        if cancel is not None and cancel.is_set():
            raise Cancelled("Cancelled.")
        st = handle.status(with_logs=True)
        if isinstance(st, fal_client.Queued):
            pos = getattr(st, "position", 0) or 0
            say(0.10, f"Waiting in fal.ai's queue (position {pos + 1})" if pos else
                "Next in fal.ai's queue")
        elif isinstance(st, fal_client.InProgress):
            started = started or time.monotonic()
            took = time.monotonic() - started
            logs = getattr(st, "logs", None) or []
            pct = _percent(logs)
            part = pct if pct is not None else 1 - math.exp(-took / expected)
            line = _log_text(logs)
            if line and line != last_line:
                log(f"Upscaling: {line}")
                last_line = line
            say(0.12 + 0.74 * min(part, 0.99),
                f"fal.ai is upscaling ({_clock(took)} so far)" + (f": {line}" if line else ""))
        elif isinstance(st, fal_client.Completed):
            if getattr(st, "error", None):
                raise _JobError(st.error, getattr(st, "error_type", None))
            break
        _wait(cancel, POLL_S)
    return handle.get()


def _write_report(out_dir, path, media, plan, model, fit, cost, output, info, seconds):
    lines = [
        "Clearline report (cloud upscale)",
        "",
        f"Source:   {path.name}",
        f"Found:    {media.width}x{media.height}"
        + (f", {media.fps:.3g} fps, {media.duration:.1f} s, {_frames(media)} frames"
           + (", with sound" if media.has_audio else ", no sound") if media.kind == "video" else ", still picture"),
        f"Model:    {model['name']} on fal.ai ({model['endpoint']})"
        + (f", {fit['factor']:g}x" if fit["factor"] else ""),
        f"Cost:     about ${cost:.2f} (fal.ai's published price; the bill is on fal.ai)",
        "Clean-up: none locally; the original file was sent to the cloud model."
        + (" Film grain added afterwards." if plan.grain and media.kind == "video" else ""),
        f"Result:   {output.name}, {info['width']}x{info['height']}"
        + (f", {plan.deliver}" if media.kind == "video" else ""),
        f"Time:     {_clock(seconds)}",
    ]
    if fit["local_step"] == "down":
        lines.append(f"Note:     the model delivered {fit['model_size'][0]}x{fit['model_size'][1]}; "
                     "this computer scaled it to the exact delivery size.")
    elif fit["local_step"] == "up":
        lines.append(f"Note:     the model's largest step gave {fit['model_size'][0]}x{fit['model_size'][1]}; "
                     "this computer did the last step with a plain (Lanczos) scale.")
    (out_dir / REPORT).write_text("\n".join(lines) + "\n", encoding="utf-8")
