# Clearline: design contract (the sister app to Scriptline)

Clearline cleans up and upscales AI-generated or old footage (and stills) to 4K for
premium film/TV delivery. It is a SEPARATE desktop app (own installer, own Mac disk image,
own settings folder, own name in the Dock/Start menu) that lives in this repository and
reuses Scriptline's drawing code (`toolkit/art.py`, `toolkit/brand.py`, `toolkit/chrome.py`).
The owner is not technical and his bar is: "top notch, designed, no basic loaders or
Windows menus, no hard process, one click, its own thinking tool that learns".

## The one-click flow (what the person sees)
1. Drop a video or picture anywhere on the window (or click the drop area).
2. The app THINKS at once (a few seconds, on this computer): it measures the clip and
   writes, in plain English, what it found and what it will do, e.g.
   "720p, 24 fps, 8 s, made by an AI video model (soft detail, slight flicker).
    Plan: steady the flicker, light noise clean-up, AI upscale to 4K UHD, fine film grain,
    deliver as ProRes 422 HQ. About 6 minutes on this computer."
   A before/after comparison of one frame appears (drag the divider) as soon as it is ready.
3. One big button: "Make it 4K". Progress with steps, frames done, time left. Cancel works.
4. Results card: the finished file, open folder, before/after again, and two buttons
   "Looks great" / "Not quite" (the second offers the two or three settings that matter).
   Both teach the app.
Every option has a sensible automatic default; "Adjust" reveals the few settings that matter.

## Modules and who owns them (keep to your own files)
- `clearline/home.py`     settings folder: `app_home() -> Path`
  (`%APPDATA%/Clearline`, `~/Library/Application Support/Clearline`, `~/.config/Clearline`;
  env `CLEARLINE_HOME` overrides, for tests), `load_settings()`, `save_settings(d)`.
- `clearline/engine.py`   the local pipeline (ffmpeg + ONNX Runtime). No tkinter imports.
- `clearline/brain.py`    the thinking tool: analysis, plan suggestion, learning memory, speed learning.
- `clearline/cloud.py`    optional fal.ai cloud upscaling + `clearline/keys.py` (fal key in the OS keychain).
- `clearline/__main__.py` CLI: `python -m clearline think <file>`, `python -m clearline upscale <file> -o <dir> [--size 4k|1080p|2x|4x] [--deliver prores|h264|h265|png|tiff] [--engine local|cloud] ...`, `python -m clearline gui`.
- `clearline/look.py`     Clearline's own logo, wordmark, splash, icons (built on toolkit/art + brand).
- `clearline/gui.py`      the window: `main()`, `selftest(media, out, log_file) -> int`.
- `app/clearline.py`      packaged entry point (mirrors `app/scriptline.py`):
  `Clearline.exe --selftest <media> <outdir> <log>` runs `gui.selftest`, otherwise `gui.main()`.
- Tests: `tests/test_clearline_*.py` (must pass on Linux CPU, Windows and Mac; no network).

## Shared data types (engine.py defines them; everyone else imports them)
```python
@dataclass
class Media:
    path: str; kind: str            # "video" | "image"
    width: int; height: int
    fps: float                      # 0 for images
    frames: int                     # 1 for images (estimate is fine for video)
    duration: float                 # seconds, 0 for images
    has_audio: bool
    codec: str                      # e.g. "h264", "prores", "png"

@dataclass
class Plan:                         # everything the pipeline needs; all fields have defaults
    size: str = "4k"                # "4k" (3840x2160 box) | "1080p" (1920x1080 box) | "2x" | "4x"
    quality: str = "fast"           # "fast": model runs at target/4 | "best": model runs at source size (capped)
    model: str = "general"          # "general" (bundled realesr-general-x4v3) | "finest" (realesr x4plus, downloaded on first use)
    ai_strength: float = 0.85       # 0..1 blend of AI result over a plain Lanczos upscale (natural texture)
    denoise: int = 0                # 0 off, 1 light, 2 strong   (ffmpeg hqdn3d before the model)
    deblock: bool = False           # compression blocks (ffmpeg deblock)
    deflicker: bool = False         # AI-video flicker (ffmpeg deflicker)
    grain: int = 0                  # 0 off, 1 fine, 2 filmic   (added after upscaling, temporal)
    deliver: str = "prores"         # video: "prores" (ProRes 422 HQ .mov) | "h264" | "h265" (10-bit .mp4); image: "png" | "tiff"
    engine: str = "local"           # "local" | "cloud"
    cloud_model: str = ""           # an id from cloud.MODELS
    deinterlace: bool = False       # old interlaced tape/broadcast (ffmpeg bwdif); set by the thinking tool
    def to_dict(self) -> dict; @classmethod from_dict(cls, d) -> "Plan"   # unknown keys ignored, bad values -> defaults
```
`engine.target_size(media, plan) -> (w, h)`: fit inside the box keeping aspect ratio (a portrait
clip uses the box turned on its side), even numbers, never smaller than the source.

## engine.py API
- `probe(path) -> Media` (PyAV is available everywhere; no ffprobe on Mac).
- `ffmpeg_exe() -> str` (bundled `ffmpeg` folder next to the app, else `imageio_ffmpeg.get_ffmpeg_exe()`, else "ffmpeg" on PATH).
- `Upscaler(model="general")`: loads the ONNX model (`clearline/models/general_x4v3.onnx`, 5 MB, dynamic
  H/W, input "image" float32 NCHW RGB 0..1, output 4x); runs it in fixed-size tiles with overlap
  (one compiled shape, so GPU providers compile once); picks the fastest provider by timing one tile:
  DirectML on Windows (onnxruntime-directml), CoreML on Mac, else CPU; falls back to CPU on any GPU error.
  `.provider` (plain-English name, e.g. "graphics card (DirectML)" / "Apple chip (Core ML)" / "processor").
  `.upscale(rgb_uint8_array) -> rgb_uint8_array (4x)`.
- `run(path, plan, out_dir, log=print, progress=None, cancel=None, findings=None) -> dict` where
  `progress(part: float 0..1, detail: str)` (e.g. "frame 120 of 192, 1 min 10 s left"), `cancel` a
  `threading.Event`-like object with `.is_set()`. Video: ffmpeg decodes (with the clean-up filters and the
  pre-scale) to raw RGB over a pipe -> Upscaler -> blend -> a second ffmpeg scales to the exact target
  with Lanczos, adds grain, encodes, and copies the source audio. Image: same without ffmpeg (PIL).
  Output goes to `out_dir/<source name> - Clearline <W>x<H>.<ext>`; also writes `out_dir/Clearline report.txt`
  (what was found, what was done, time, device). Returns
  `{"folder", "output", "width", "height", "frames", "seconds", "provider", "plan": plan.to_dict()}`.
  The log lines it writes start with these phrases so the window can tick its steps:
  "Reading the clip", "Cleaning up", "Upscaling", "Finishing", "Done.".
  `findings` (from `brain.think`) only adds what was found to the report. Cancel raises `engine.Cancelled`
  (a RuntimeError, message "Stopped. Nothing was saved.") after killing both ffmpeg processes and deleting
  the partial file (written as a hidden `.<name>.part.<ext>` and renamed only when complete). At the end
  `run` tells `brain.Memory.record_speed` how fast this computer was. The report file is appended to.
- Helpers others may use: `model_input_size(media, plan) -> (w, h)`, `output_path(media, plan, out_dir)`,
  `get_upscaler(model)` (one cached Upscaler per model), `likely_provider() -> str` (plain name, no timing),
  `finest_ready() -> bool`, `ensure_finest(progress, log)` (download + make dynamic), `DELIVER_NAMES`.
  Env `CLEARLINE_CPU_ONLY=1` skips graphics providers.
- `preview(path, plan, at=None) -> (before: PIL.Image, after: PIL.Image)` one frame (middle of the
  clip if `at` is None) at the target size, before = plain Lanczos upscale of the source frame, after =
  the full treatment. Used by the before/after slider and by the cloud estimate.
- Errors raise exceptions with plain-English messages (the window shows `str(e)`).

## brain.py API (the "thinking tool"; no Claude needed, all on this computer)
- `analyze(path, media=None) -> dict` findings (numbers 0..1 unless stated), from ~12 sampled frames:
  `noise`, `blockiness`, `flicker`, `sharpness`, `banding`, `interlaced` (bool), `ai_generated` (likelihood),
  `dark` (share of crushed shadows), plus `media` (Media as dict) and `notes` (list of short plain-English
  observations, e.g. "Soft detail, typical of AI video models").
- `think(path) -> dict` = analyze + suggest: `{"findings", "plan": Plan, "reasons": [str], "summary": str,
  "estimate_s": float, "confidence": float, "learned_from": int}`; `summary` is the 2–3 sentence text shown in step 2.
- `Memory` (stored as JSON in `app_home()/memory.json`):
  `remember(findings, plan, verdict)` with verdict "kept" | "changed" | "redo";
  `suggest_adjustments(findings) -> (dict of Plan field overrides, n_similar)` from the nearest past clips
  (feature distance; only what was kept or changed-to counts; needs 2 similar cases before it overrides);
  `record_speed(provider, model, quality, megapixels_out_per_s)` and `speed(provider, model, quality)`
  (running average) so time estimates come from this computer's real speed;
  `count() -> int` lessons learned. Shipped starter knowledge in `clearline/lessons/starter.json`
  (sensible rules for common sources: AI video 720p, old SD tape, phone footage, compressed web video).
- `estimate(media, plan, memory) -> seconds`.
- Also: `think(path, memory=None)`, `suggest(findings, memory=None) -> {"plan", "reasons", "learned_from",
  "confidence", "estimate_s"}`, `summary(findings, plan, estimate_s) -> str`, `friendly_time(s) -> str`
  ("About 6 minutes"), `is_supported(path) -> bool`. Findings also carry `camera` (bool, the file names a
  camera/phone), `ai_clues` (short phrases), `raw` (unnormalised measurements, `frames_measured`).
  Order of decisions: built-in rules -> `lessons/starter.json` rules -> quality choice (Best when Fast
  would throw away source detail and Best fits in 12 minutes) -> Memory overrides (2+ similar agreeing
  clips; "redo" verdicts count against a value; delivery format/size follow the last 3 jobs if all equal).

## cloud.py API (optional; works only with a fal.ai key)
Prices, ids and sources (checked 2026-12-12) are in the comment block at the top of cloud.py.
- `MODELS`: list of dicts `{"id", "kind": "video"|"image", "recommended": bool, "name", "endpoint", "what",
  "price_note", one price field, "factor": (min, max) or None, "factor_arg", "args", "max_output",
  "max_seconds", "max_mb"}`. Price fields: `"usd_per_second": [(max_output_pixels, usd), ...]` (tiers by
  output size; `"fps_double_above"` doubles it), `"usd_per_megapixel"` (output w*h*frames), `"usd_per_24mp"`
  (per started 24 MP, Topaz stills) or `"usd_per_image"`.
  Video: `topaz-starlight` (recommended; Starlight Precise 2.6), `topaz-proteus`, `topaz-astra`, `flux-video`
  (max 20 s / 50 MB, MP4), `seedvr2-video`, `realesrgan-video`. Stills: `topaz-image` (recommended),
  `seedvr2-image`, `recraft-crisp`. `model_by_id(id)`, `recommended(kind)`, `choose_model(media, plan)`
  (plan.cloud_model if it suits the file's kind, else the recommended one).
- `available(settings=None) -> bool` (a key is saved), `test_key(key) -> (ok, message)` (free call:
  `api.fal.ai/v1/account/billing?expand=credits`, shows the credit left; falls back to `/v1/models`),
  `estimate_cost(media, model_id, plan) -> float USD`, `plan_factor(media, plan, model) -> dict`
  (`target`, `factor` asked of the model, `model_size`, `local_step` "" | "down" | "up"),
  `explain(exc) -> str` (plain English: bad key, out of credit, too long/big, content filter, busy, offline).
- `upscale(path, plan, out_dir, log, progress, cancel, *, key=None, media=None) -> dict` same shape as
  `engine.run` plus `"model"` and `"cost_usd"`. Sends the ORIGINAL file (no local clean-up); the result is
  scaled to the exact target on this computer when needed, encoded to `plan.deliver`, given the source's
  sound back and plan.grain, in one ffmpeg pass. Output `out_dir/<source name> - Clearline <W>x<H> (cloud).<ext>`,
  report in `Clearline report.txt`. Log lines use the same five step phrases as `engine.run`.
  Raises `CloudError` (plain-English message) or `engine.Cancelled` (fal.ai is asked to cancel the job).
- `keys.py`: `load_key(settings=None)`, `save_key(key, settings=None)`, `secure_store_available()`,
  `looks_like_key(text)`; keyring service "Clearline", account "fal.ai key"; without a keyring the key is
  kept in settings `"fal_key"` (settings omitted = Clearline's own settings file via home.py).

## Look
Same family as Scriptline (midnight background, tally-light red-orange/amber/pink gradients, glowing
buttons, the app's own title bar on Windows, own dialogs: never `messagebox`, never a stock progress bar).
Clearline's mark: its own logo (a lens/aperture or frame with a "sharpening" sweep), wordmark "Clearline",
tagline "Upscale · Restore". Rail pages: Upscale (main), Results (recent jobs + before/after), Settings
(engine: free on this computer / fal.ai cloud; delivery defaults; results folder; what it has learned).

## Settings folder contents
`settings.json`, `memory.json`, `models/` (downloaded "finest" model), `last_error.txt`.

## Packaging (owned by the packaging work)
Workflows `clearline-windows.yml`, `clearline-mac.yml` (+ `clearline-mac-build.yml` with retries like
mac-app.yml), `clearline-preview.yml` (screenshots on real Windows), installer `app/clearline.iss` with
pictures from `app/clearline_installer_art.py`. Release tag `clearline-vX.Y.Z` attaches
`Clearline-Setup.exe` and `Clearline-Mac.dmg`, then makes the newest Scriptline `v*` release the
"latest" again so Scriptline's always-latest download links keep working.
