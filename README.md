# Subtitle Toolkit

Makes professional subtitles for films and TV series, starting from the video
itself, and checks them against the streaming rules used for premium long-form
work. Claude runs these tools and reviews the results, so nobody has to learn
them by hand.

**What goes in:** a video file (any format ffmpeg reads, e.g. `.mov`, `.mp4`, `.mxf`),
or an existing subtitle file (`.srt`, `.vtt`, `.ass` and others) that needs checking,
fixing or translating.

**What comes out:** subtitle files in SRT, WebVTT and TTML (IMSC 1.1, the format
streamers ingest), a QC report for each language, a list of words to double-check,
and translations that fit the same timing.

**Windows and Mac app:** *Scriptline* does the whole job in a window. Subtitles tab:
pick a video, tick languages, press Start. Scripts tab: pick a screenplay and get the
breakdown, stripboard, draft shooting schedule, Day Out of Days (Excel and a printable
page) and coverage. The thinking steps run on Claude, on a free AI that the app sets up on the computer with one
press (Qwen 3.5, an open model, run by the open-source Ollama engine; no account needed), or not at
all, and the app learns from every correction so it relies on Claude less over time.
Download `Scriptline-Setup.exe` (Windows) or `Scriptline-Mac.dmg` (Mac with an Apple chip) from
the latest GitHub release; see [INSTALL.md](INSTALL.md). The installer is built and tested on
a real Windows machine by `.github/workflows/windows-app.yml` and the Mac disk image on a real
Mac by `.github/workflows/mac-app.yml` (push a `v*` tag to publish a new version of both).

See [`examples/tears_of_steel/`](examples/tears_of_steel/) for a real 12-minute
film done start to finish: the automatic draft, the final English and Spanish
files, and an SDH draft.

---

## How it works, in plain English

1. **Listen.** A speech-recognition model (Whisper large-v3-turbo, run on our own
   machine) writes down every word with its exact time. Lines the model tends to
   invent during silence ("Thanks for watching", "Subtitles by...") are removed.
2. **Find the cuts.** Every shot change in the picture is detected (PySceneDetect).
3. **Build subtitles.** Words are grouped into subtitles of at most 2 lines and
   42 characters a line, split at natural pauses and punctuation, with lines
   broken in the right places (never ending a line on "the" or "and").
4. **Time them like a professional.** Subtitles get enough time to read, a 2-frame
   gap or at least half a second between them, and in- and out-times move onto the
   shot changes the way the streaming timing guide describes.
5. **Check and fix.** The QC described below runs automatically. What's left
   (usually a line that must be shortened) is fixed by Claude, then checked again.
6. **SDH (deaf and hard of hearing) version.** A sound model suggests cues like
   `[music playing]` in the gaps between dialogue, for review.
7. **Translate.** Each subtitle gets a character budget so the translation fits
   the same timing; the result is checked again in the new language.
8. **Deliver** SRT, WebVTT and TTML for every language.

**Honest limits (tested on *Tears of Steel*, a real film with loud action):**
- About 1 word in 15 to 20 was misheard, nearly all shouted over music and
  explosions. Most of them land on the "unsure words" list, and Claude fixes the
  ones that context makes clear. A person should still watch the final file once.
- Two runs on the same video can differ by a few words (the speech model is not
  perfectly repeatable); the review pass evens this out.
- Names are spelled by sound. A character list from the client fixes this.
- Who is speaking is not detected automatically, so two speakers in one subtitle
  and SDH speaker labels are done by Claude or a person.
- The sound model reliably hears music but rarely picks out other effects in a
  full film mix, so most SDH sound cues are added by hand.
- Speed: on this cloud machine (no graphics card) a 12-minute film takes about
  3 minutes to transcribe, plus about 3 more for SDH sound cues.
- The first run downloads the models from huggingface.co.

## Subtitle QC, fixing and translation
**What it is:** Netflix rejects subtitle files that break its
[Timed Text Style Guide](https://partnerhelp.netflixstudios.com/hc/en-us/articles/215758617):
too many characters per line, more than 2 lines, text that's on screen too briefly
(under 5/6 of a second) or too long (over 7 seconds), reading too fast, subtitles
overlapping, and gaps between subtitles that are neither exactly 2 frames nor at
least half a second.

**What the tool does:**
- Checks every subtitle against those rules for the chosen language, with the numbers
  taken from each language's own Netflix guide (checked December 2026): English,
  Spanish, German, Italian, Portuguese (Portugal and Brazil), Dutch, Turkish, Russian,
  Arabic, Hindi, Korean, Chinese (simplified and traditional) and Japanese. Use `--kids`
  for children's content and `--sdh` for subtitles for the deaf and hard of hearing,
  which have different reading speeds. Polish was checked against its own guide. French uses the standard European
  numbers because its guide could not be reached; the report says so.
- Also checks two-speaker lines (English `-Text`, Spanish `- Text`), extra spaces,
  out-of-order subtitles and empty ones. Unneeded line breaks are reported as style
  notes, not failures. Shot-change timing is checked and fixed when the video's cut list is supplied
  (`--shots`, made automatically by `subs-from-video`).
- Fixes what can be fixed safely: re-breaks lines (never ending a line on "the",
  "and" and similar), extends or trims timing, closes overlaps and small gaps, keeps
  italics, and snaps every time to a whole frame. It never rewords anything.
- Lists what still needs a person (usually text that must be shortened), which Claude then condenses.
- Makes a translation worksheet with a character budget for every line, so the
  translation fits the timing, then builds the translated subtitle file and re-checks it.

**You get:** `qc_report.md` / `qc_report.csv`, a `.fixed.srt` file, translated subtitle files,
and SRT / WebVTT / TTML versions of each.


## Other tools in this repository (not the main service)

These were built first and still work, but the service offered is subtitles.

### Script breakdown and schedule
**What it is:** Before anything is filmed, the assistant director goes through the
script scene by scene and lists everything each scene needs: actors, extras,
props, costumes, makeup, stunts, effects, vehicles, animals, weapons. That list
drives the budget and the schedule.

**What the tool does:**
- Splits the script into scenes and reads each heading (inside or outside, place, day or night).
- Measures each scene in eighths of a page, the way ADs do.
- Finds the cast, extras, props and sound cues, and flags stunts, VFX, special effects,
  makeup, wardrobe, vehicles, animals and weapons, with the exact line that triggered each flag.
- Keeps the script's own scene numbers (for example `#12#` in Fountain or numbered PDFs).
- Builds a colour-coded stripboard and a draft shooting schedule: same location shot
  together, day and night work never mixed on one day, dawn and dusk scenes last,
  at most 5 pages and 3 locations per day by default (`--pages-per-day`, `--locations-per-day`).

**You get:** `breakdown.html` (sheets + stripboard to open in a browser), `breakdown.md`,
`breakdown.csv` (opens in Excel/Google Sheets), `schedule.csv` and `breakdown.json`.

**How Claude finishes it:** the automatic pass is a first draft. Claude reads the
script, corrects `breakdown.json` (anything missed or wrongly tagged), then rebuilds
the reports.

### Script coverage
**What it is:** The reader's report a producer or studio uses to decide whether a
script is worth pursuing: logline, synopsis, comments, grades and a verdict of
PASS, CONSIDER or RECOMMEND.

**What the tool does:** works out the hard numbers (length, running time, locations,
interior vs exterior, night shoots, who carries the dialogue, budget red flags) and
prepares a brief. Claude reads the script and writes the report.

**You get:** `coverage_stats.md`, `coverage_brief.md`, and the finished `coverage.md`.

### Storyboards, animatics, previs and trailers (fal.ai)
**What it is:** Pictures of each shot before filming (storyboards), those pictures
cut together to the script's timing (animatic), short moving test shots (previs),
and cut-downs for pitching (trailer/teaser).

**What the tool does:**
- Writes a shot list with a picture description (prompt) for every panel.
  Claude improves these prompts before any money is spent.
- Generates the panels with [fal.ai](https://fal.ai) image models and lays them out on a
  storyboard page. With the default model (FLUX dev) a widescreen panel costs about
  2.5 US cents; the tool says how many panels it is about to pay for before it starts.
- Cuts the panels into a timed animatic video with ffmpeg.
- Turns chosen panels into moving clips with a fal.ai image-to-video model.
- Assembles any images and clips, plus music, into one video.

**Until a fal.ai key is added**, the tool draws labelled placeholder panels so the
whole pipeline can still be tested. Nothing is charged.

---

## Setting up fal.ai (needed only for real storyboard art and previs)
1. Make an account at [fal.ai](https://fal.ai) and add credit (you pay per image/clip).
2. Create an API key in the fal.ai dashboard.
3. Give it to Claude as `FAL_KEY` (in the Claude environment's secrets). Never paste
   it into this repository.
4. Optional: choose models. `FAL_IMAGE_MODEL` defaults to `fal-ai/flux/dev`.
   `FAL_VIDEO_MODEL` must be set to an image-to-video model from
   [fal.ai/models](https://fal.ai/models) before making previs clips.

`ANTHROPIC_API_KEY` is optional: with it, coverage and translation can run
unattended. Without it, Claude does those steps directly in the chat.

---

## Commands (for Claude, or anyone technical)

```bash
pip install -r requirements.txt        # also needs ffmpeg installed

# subtitles from a video (first run downloads the speech model)
python -m toolkit subs-from-video film.mov -l en -o output/film     # add --sdh, --kids
python -m toolkit subs-from-video film.mov -l en -o output/film --transcript output/film/transcript.json  # re-run without re-transcribing

# check, fix, translate
python -m toolkit subs-qc    episode.en.srt -l en --fix --shots output/film/shots.json -o output/subs
python -m toolkit subs-export output/subs/episode.en.fixed.srt -l es -o output/subs/es.json
python -m toolkit subs-translate output/subs/es.json                  # needs ANTHROPIC_API_KEY
python -m toolkit subs-import output/subs/es.json -o output/subs/episode.es.srt
python -m toolkit subs-qc    output/subs/episode.es.srt -l es --fix --shots output/film/shots.json
python -m toolkit subs-formats output/subs/qc/episode.es.fixed.srt -l es --fps 24 -o output/deliver/episode.es

# other tools
python -m toolkit breakdown  script.fountain -o output/breakdown
python -m toolkit coverage   script.fountain -o output/coverage
python -m toolkit shotlist   script.fountain -o output/storyboard --panels 3

python -m pytest             # run the tests
```

## Clearline (the sister app: upscale and restore footage to 4K)

`clearline/` is a second desktop app in this repository, sharing Scriptline's look
(`toolkit/art.py`, `brand.py`, `chrome.py`). Drop in AI-generated or old footage, or a still;
it measures the clip on the computer itself (noise, compression blocks, flicker, softness, likely
AI source), proposes a plan in plain English, then cleans it up and upscales it to 4K with an
AI model run by ONNX Runtime (graphics card via DirectML on Windows, Core ML on a Mac), with the
colours locked to the source and the picture kept at 16 bits throughout, calms the shimmer a
frame-by-frame model leaves by making each frame with the frames beside it, adds fine grain and
delivers ProRes 422 HQ, H.264/H.265 or PNG/TIFF. The models (2xNomosUni span multijpg by Philip
Hofmann, CC BY 4.0; Real-ESRGAN general x4v3, BSD-3) are credited in `clearline/models/LICENSES.txt`. "Looks great" / "Not quite"
after each job teach it what you like. fal.ai cloud upscaling is optional. See
[`clearline/DESIGN.md`](clearline/DESIGN.md) and the Clearline part of [INSTALL.md](INSTALL.md).

- Windows: `.github/workflows/clearline-windows.yml` builds `Clearline-Setup.exe` (its own
  picture-made installer, `app/clearline.iss` + `app/clearline_installer_art.py`), self-tests the
  built app on a test clip and prints pictures of the window and installer into the log.
- Mac: `.github/workflows/clearline-mac.yml` (retries while GitHub has no Mac free) runs
  `clearline-mac-build.yml` and makes `Clearline-Mac.dmg`.
- Quick look on real Windows without a full build: `clearline-preview.yml`.
- Release: push (or publish on GitHub) a `clearline-vX.Y.Z` tag. Both files are attached to that
  release, and Scriptline's newest `vX.Y.Z` release is kept as the repository's "latest", so
  Scriptline's download links never change. Scriptline's `v*` tags never build Clearline, and
  `clearline-v*` tags never build Scriptline.

## Built on
[pysubs2](https://github.com/tkarabela/pysubs2) (subtitles),
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (speech to text),
[PySceneDetect](https://www.scenedetect.com/) (shot changes),
the [AST AudioSet model](https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593) via ONNX Runtime (sound cues),
[ttconv](https://github.com/sandflow/ttconv) (TTML checks),
[screenplain](https://github.com/vilcans/screenplain) (Fountain scripts),
[pypdf](https://github.com/py-pdf/pypdf) (PDF scripts),
[fal-client](https://github.com/fal-ai/fal) (fal.ai),
[Pillow](https://python-pillow.org/), [ffmpeg](https://ffmpeg.org/) and the
[Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python).

## Important
- Output is a professional first draft. A human (the subtitle lead, the 1st AD,
  the producer) signs off before anything is delivered.
- This project is not affiliated with Netflix. The subtitle rules follow Netflix's
  public style guides; check the current guide for each language before delivery.
- Keep client scripts out of this repository unless the client has agreed. Put them
  in `input/` and outputs in `output/`, which are ignored by git.
