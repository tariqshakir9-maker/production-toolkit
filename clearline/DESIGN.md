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
    Plan: steady the flicker, light noise clean-up, AI upscale to 4K UHD, calm shimmer, fine film
    grain, deliver as ProRes 422 HQ. About 6 minutes on this computer."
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
- `clearline/steady.py`   calm shimmer: every frame the model makes is joined with the frames beside it
  (OpenCV; see "How the picture is made").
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
    quality: str = "fast"           # "fast": one AI pass | "best": a second AI pass when the picture grows more than 2.4 times (natural model)
    model: str = "natural"          # "natural" (2x, keeps real texture; the default) | "smooth" (4x, cleans rough footage, can look painted)
    ai_strength: float = 1.0        # 0..1: how much of the AI's added detail over a plain enlargement (mixed inside the model file)
    denoise: int = 0                # 0 off, 1 light, 2 strong   (ffmpeg hqdn3d before the model)
    deblock: bool = False           # compression blocks (ffmpeg deblock)
    deflicker: bool = False         # AI-video flicker (ffmpeg deflicker)
    grain: int = 0                  # 0 off, 1 fine, 2 filmic   (added after upscaling, new on every frame, brightness only)
    deliver: str = "prores"         # video: "prores" (ProRes 422 HQ .mov) | "h264" | "h265" (10-bit .mp4); image: "png" | "tiff"
    engine: str = "local"           # "local" | "cloud"
    cloud_model: str = ""           # an id from cloud.MODELS
    deinterlace: bool = False       # old interlaced tape/broadcast (ffmpeg bwdif); set by the thinking tool
    deband: bool = False            # smooth stepped skies and gradients after upscaling (ffmpeg deband at 16 bits)
    steady: bool = True             # video: calm shimmer, each frame made with the frames beside it (steady.py)
    def to_dict(self) -> dict; @classmethod from_dict(cls, d) -> "Plan"   # unknown keys ignored, bad values -> defaults
```
`engine.target_size(media, plan) -> (w, h)`: fit inside the box keeping aspect ratio (a portrait
clip uses the box turned on its side), even numbers, never smaller than the source.

## How the picture is made (read this before changing engine.py)
- **Two shipped models**, built by `clearline/models/build_models.py` (downloads pinned by sha256) and
  committed as `clearline/models/natural_x2.onnx` (2xNomosUni span multijpg by Philip Hofmann, CC BY 4.0)
  and `smooth_x4.onnx` (Real-ESRGAN realesr-general-x4v3, BSD-3). Credits and licence texts are in
  `clearline/models/LICENSES.txt` and at the foot of the Settings page; keep both when a model changes.
- **Source lock.** Each model file ends with Clearline's own steps: the AI picture is shrunk back to the
  source size, compared with the source, and the softened difference is added back, so colours and
  brightness cannot drift (raw model: about 4.6 levels of drift; locked: under 0.02). Then
  `upscaled = plain + strength x (locked - plain)`, plain being a plain enlargement of the same tile.
  Inputs `image` [1,3,h,w] float 0..1 and `strength` [1]; output `upscaled`.
- **Route** (`engine.route`). need = how many times the picture must grow. Up to 1.02: no AI at all
  (clean-up and finishing only). Natural model: one 2x pass, or two when `quality == "best"` and need is
  over 2.4. Smooth model: one pass; when need is 2.4 or less each tile is box-averaged to half first, so
  the model still reads every source pixel. The model always reads the source at full size; ffmpeg's
  Lanczos does the rest of the way to the exact target.
- **16 bits from end to end.** ffmpeg decodes to `rgb48le` at the stored size, the model works in float,
  the finishing ffmpeg reads `rgb48le`. Finishing order: scale to target (Lanczos) -> `yuv444p16le` ->
  deband -> grain -> delivery pixel format -> colour tags. Every YUV step uses TV range and names its
  matrix (full-range YUV gave a half-level brightness error; a back-conversion without `out_range=pc`
  came out hazy). 8-bit stills are rounded in numpy (`_to8`), not by ffmpeg.
- **Colour.** Everything is tagged BT.709 except wide-colour/HDR sources (BT.2020 primaries, PQ or HLG),
  which keep their tags and are delivered as 10-bit H.265 even when H.264 was asked. Untagged sources
  are read as BT.709 when at least 1280 wide or over 576 high, else BT.601.
- **Calm shimmer** (`steady.py`, `Plan.steady`, on by default; "Calm shimmer" under Adjust; not the
  same thing as "Steady flicker", which evens out brightness before the model). The model makes every
  frame on its own, so the detail it adds, and whatever the compression left, changes a little from
  frame to frame. Each frame the model made is joined with the one before and the one after: the
  motion between them is measured (OpenCV's DIS optical flow on a grey copy at most 960 wide), the
  neighbours are moved onto the frame (bicubic) and averaged in wherever they then show the same thing
  (weight `exp(-(d / 8 levels)²)`, d = the softened largest difference of the three colours), so a cut,
  something coming into view or motion that could not be followed leaves that neighbour out at that
  spot and nothing ghosts. First and last frames have one neighbour; a still clip comes back bit for
  bit. It runs in the writer thread of `_run_video`, after the model and before finishing, only when the
  model enlarges the clip (`_steadier`; `brain.steadies` is the same rule for the plan and the time).
  If it fails part way the frames it holds are written as they are (`Steady.held`), the job carries on
  without it and the report does not claim it.
  Measured 2026-12-12 on film with a known answer (Tears of Steel, 2x from H.264, five scenes with
  people, street, foliage, action and a close-up): closer to the real picture in every scene (+0.28 dB
  on lightly squeezed clips, +0.12 on heavily squeezed ones); shimmer 24% and 19% lower (the error
  against the real picture, moved from one frame onto the next with the real picture's own motion, and
  compared where that motion could be followed; 14 to 32% across the scenes), about half on a clean
  test pan; worst extra error 3.6 levels (no ghosting). A refinement, not a transformation: a clip
  whose background the encoder already holds still (a locked-off shot) gains little. A wider
  tolerance (12, 16, 24 levels) lowers shimmer no further and hurts fast action. Cost: about 0.4 s for a 4K frame on 4 processor
  cores, a tenth to a sixth more time for a job the processor does alone; beside a graphics device it
  runs while the model makes the next frame. Radius 2 (two neighbours each side) was not reliably
  better and worse on fast action; sharpening afterwards hurt.
- **Tried and left out (same film frames, 2026-12-12).** Seven heavier free models: 2xNomosUni ESRGAN
  (no better than the SPAN one at 9 times the time), 1xDeH264 RealPLKSR as a first pass (invents skin
  texture and shifts colour; locked and at half strength a small gain on heavy compression only, 20
  times slower), and for 4x from small sources RealPLKSR web, ESRGAN otf, DAT2 hq and DAT2 web (about
  3 dB further from the real picture than the natural model: eyes and fabric deformed, blocks
  sharpened). ffmpeg's deblock before the model is neutral to slightly worse on clips that are not
  blocky. A sharper result from small sources needs a video model that reads many frames at once (the
  cloud path) or a much bigger local download; nothing free and small was found that adds true detail.
- **Stretched pixels.** `probe` reports the size as shown; the model works on the stored size
  (`_video_info()["stored"]`) and the finishing scale sets square pixels.
- **Sound.** Every sound track is kept: ProRes gets 24-bit PCM, MP4 copies AAC or encodes AAC at
  320 kb/s; the picture/sound offset of the source is kept.

## engine.py API
- `probe(path) -> Media` (PyAV is available everywhere; no ffprobe on Mac).
- `ffmpeg_exe() -> str` (bundled `ffmpeg` folder next to the app, else `imageio_ffmpeg.get_ffmpeg_exe()`, else "ffmpeg" on PATH).
- `route(media, plan, stored=None) -> Route` (`ai`, `passes`, `shrink`, `factor`, `work` = megapixels
  the model reads for each megapixel of source: 0, 1 or 5).
- `Upscaler(model="natural", providers=None)`: runs the model in overlapping tiles with feathered joins.
  Every picture is cut into equal tiles fitted to it (`_grid`: no longer than 640 / 512 on the processor,
  512 / 384 on a graphics device, at least 32 pixels of overlap, nothing left over), so little is worked
  on twice: fixed 512 tiles would redo half of a 720p or 1080p frame. A graphics device prepares the
  model once per tile size (`_for_shape`; a clip has one size, two with a second pass; Core ML's prepared
  copy is kept in `cache/coreml/<model>-<hash of the file>/<height>x<width>`, never shared between sizes
  or model versions). It always times a 256x256 tile on the processor
  (`.speed`, megapixels of source a second) and uses DirectML (Windows) or Core ML (Mac) only when a
  warm tile there beats the processor AND gives the processor's picture (within 0.35 levels on average
  and 6 at most, of 255: Clearline cannot be tried on every graphics card there is, so it checks for
  itself, against the corner of the test picture the processor already made when it was timed). On a Mac
  it tries Core ML with every part of the chip, then without the Neural Engine, then Apple's own maths
  on the processor, and keeps the first that passes (on GitHub's virtual M1 even the last is about four
  times the plain processor). Core ML needs every Conv in the model file to spell out its pads, strides,
  dilations and group (`build_models.py` does). Any graphics error mid-job falls back to the processor
  and the job carries on. `.provider` is the plain-English name ("graphics card (DirectML)", "Apple chip (Core
  ML)", "processor"), `.notes` what it measured (shown in the self-test log).
  `.upscale(rgb, strength=1.0, shrink=1, cancel=None, on_tile=None)` takes and returns uint8 or uint16.
- `run(path, plan, out_dir, log=print, progress=None, cancel=None, findings=None) -> dict` where
  `progress(part: float 0..1, detail: str)` (e.g. "frame 120 of 192, 1 min 10 s left"), `cancel` a
  `threading.Event`-like object with `.is_set()` (checked between tiles, so Cancel answers in a second
  or two even on a 4K frame). Output goes to `out_dir/<source name> - Clearline <W>x<H>.<ext>`; also
  appends to `out_dir/Clearline report.txt` (what was found, what was done, time, device). Returns
  `{"folder", "output", "width", "height", "frames", "seconds", "provider", "model", "passes", "plan"}`,
  and for a video `"steady"` (whether shimmer was calmed for the whole clip).
  The log lines it writes start with these phrases so the window can tick its steps:
  "Reading the clip", "Cleaning up", "Upscaling", "Finishing", "Done.".
  `findings` (from `brain.think`) only adds what was found to the report. Cancel raises `engine.Cancelled`
  (a RuntimeError, message "Stopped. Nothing was saved.") after killing both ffmpeg processes and deleting
  the partial file (written as a hidden `.<name>.part.<ext>` and renamed only when complete). At the end
  `run` tells `brain.Memory.record_speed` how fast this computer really was.
- Stills: PNG/TIFF with 16 bits stay 16 bits, transparency is kept (enlarged plainly), JPEG/WebP in,
  PNG or TIFF out.
- Helpers others may use: `output_path(media, plan, out_dir)`, `get_upscaler(model)` (one cached
  Upscaler per model), `measured_speed(model, measure=False)`, `likely_provider() -> str` (plain name,
  no timing), `MODELS`, `ONE_PASS_UP_TO`, `DELIVER_NAMES`. Env `CLEARLINE_CPU_ONLY=1` skips graphics
  providers.
- `preview(path, plan, at=None, first=None, cancel=None) -> (before: PIL.Image, after: PIL.Image)` one
  frame (middle of the clip if `at` is None) at the target size, before = plain Lanczos upscale of the
  source frame, after = the full treatment. When shimmer is calmed the frames beside it go through the
  model too (three times the work), so `first(before, after)` is called as soon as the frame made on its
  own is ready: the window shows that and swaps the finished one in. `cancel` (an Event) lets a preview
  for an older plan go. Used by the before/after slider and by the cloud estimate.
- Errors raise exceptions with plain-English messages (the window shows `str(e)`).

## brain.py API (the "thinking tool"; no Claude needed, all on this computer)
- `analyze(path, media=None) -> dict` findings (numbers 0..1 unless stated), from ~12 sampled frames:
  `noise`, `blockiness`, `flicker`, `sharpness`, `banding`, `interlaced` (bool), `ai_generated` (likelihood),
  `dark` (share of crushed shadows), plus `media` (Media as dict) and `notes` (list of short plain-English
  observations, e.g. "Soft detail, typical of AI video models"). `blockiness` is the larger of what the
  picture shows (an 8-pixel grid) and what the file says: for H.264 and VP9 the encoder's own quantiser is
  read from each frame (`_frame_qp`; 26 and under is clean, 38 and over is heavy), because modern
  encoders smooth their blocks away and leave smeared detail instead. Shimmer from heavy compression is
  not counted as flicker.
- `think(path) -> dict` = analyze + suggest: `{"findings", "plan": Plan, "reasons": [str], "summary": str,
  "estimate_s": float, "confidence": float, "learned_from": int}`; `summary` is the 2–3 sentence text shown in step 2.
- `Memory` (stored as JSON in `app_home()/memory.json`):
  `remember(findings, plan, verdict)` with verdict "kept" | "changed" | "redo";
  `suggest_adjustments(findings) -> (dict of Plan field overrides, n_similar)` from the nearest past clips
  (feature distance; only what was kept or changed-to counts; needs 2 similar cases before it overrides);
  `record_speed(provider, model, megapixels_in_per_s)` and `speed(provider, model)` (running average,
  in megapixels of SOURCE a second, which is the same whatever the output size) so time estimates come
  from this computer's real speed. Before the first job, `think` times one small tile
  (`engine.measured_speed`) instead of guessing;
  `count() -> int` lessons learned. Shipped starter knowledge in `clearline/lessons/starter.json`
  (sensible rules for common sources: AI video 720p, old SD tape, phone footage, compressed web video).
- `estimate(media, plan, memory) -> seconds`. Calming shimmer is counted from `steady.frame_seconds(w, h)`
  (a small test timed once on this processor, scaled to the frame size): added to the model's time when the processor does both, the longer of the two
  beside a graphics device, nothing extra once a finished job has taught the real speed.
  `steadies(media, plan) -> bool` says whether a job calms shimmer; `steady` is a learned field, so two
  similar clips finished with it off turn it off for the next one.
- Also: `think(path, memory=None)`, `suggest(findings, memory=None) -> {"plan", "reasons", "learned_from",
  "confidence", "estimate_s"}`, `summary(findings, plan, estimate_s) -> str`, `friendly_time(s) -> str`
  ("About 6 minutes"), `is_supported(path) -> bool`. Findings also carry `camera` (bool, the file names a
  camera/phone), `ai_clues` (short phrases), `raw` (unnormalised measurements, `frames_measured`).
  Order of decisions: built-in rules -> `lessons/starter.json` rules -> second AI pass (only for stills,
  or when the picture grows 3.5 times or more and the whole job stays under 5 minutes) -> Memory overrides
  (2+ similar agreeing clips; "redo" verdicts count against a value; delivery format/size follow the last
  3 jobs if all equal). Rules worth knowing: banding 0.4+ turns on `deband`; the smooth model is chosen
  only for footage that is both noisy (0.55+) and blocky (0.35+); when the picture must grow 3.5 times or
  more the summary says honestly that it will be clean and natural but not as crisp as true 4K.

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
`settings.json`, `memory.json`, `last_error.txt`, and on a Mac `cache/coreml/` (the model as compiled for the Apple chip). Both models ship inside the app; nothing is downloaded.

## Packaging (owned by the packaging work)
Workflows `clearline-windows.yml`, `clearline-mac.yml` (+ `clearline-mac-build.yml` with retries like
mac-app.yml), `clearline-preview.yml` (screenshots on real Windows), installer `app/clearline.iss` with
pictures from `app/clearline_installer_art.py`. Release tag `clearline-vX.Y.Z` attaches
`Clearline-Setup.exe` and `Clearline-Mac.dmg`, then makes the newest Scriptline `v*` release the
"latest" again so Scriptline's always-latest download links keep working.
Both builds ship OpenCV (`opencv-python-headless`, below 5.1 because 5.1 needs macOS 15) for
`steady.py`, with its licence texts in `licences/opencv` inside the app; on Windows its video-reading
plug-in (30 MB, never used: Clearline reads video with ffmpeg) is taken out. The self-test fails a build
whose test clip did not have its shimmer calmed. The entry script ends the process with `gui.leave()`
once the window has closed: a preview may still be inside the model on another thread, and an ordinary
exit then ends in a crash report.
