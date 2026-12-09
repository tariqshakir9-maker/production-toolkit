# Production Toolkit

A set of tools that turn a film or TV script (and its subtitle files) into the
paperwork a professional production needs. Claude runs these tools and checks
the results, so nobody has to learn them by hand.

**What goes in:** a script (Fountain `.fountain`, plain text, Final Draft `.fdx` or PDF),
and/or subtitle files (`.srt`, `.vtt`, `.ass` and others). PDFs are read by their
layout: US and UK formats (scene numbers like `12A` or `1/10`, headings like
`INT. TOWER BLOCK. STAIRWELL. DAWN. DAY 1.` with story days), side-by-side dialogue,
running headers, and as-broadcast scripts with timecodes and music notes in the
margins. Scene lengths are measured on the PDF's real pages. Tested on real BBC
shooting scripts. A scanned PDF needs OCR first, and text extraction can very
occasionally join two words, so Claude checks PDF output.

**What comes out:** breakdown sheets, a stripboard, a draft shooting schedule,
subtitle QC reports with fixed files, translations, script coverage,
storyboards, animatics, previs clips and trailers.

See the [`examples/`](examples/) folder for real output made from two scripts:
a short scene of Edgar Allan Poe's *The Tell-Tale Heart* (public domain), and
*Low Tide*, an original 12-scene crime thriller written as a hard test (numbered
scenes, dual dialogue, voice-over, a car stunt, VFX, dawn scenes, extras, an
animal, and a subtitle file with 17 planted mistakes).

---

## The four services, in plain English

### 1. Script breakdown and schedule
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

### 2. Subtitle QC, fixing and translation (Netflix rules)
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
  which have different reading speeds. French and Polish use the standard European
  numbers because their guides could not be reached; the report says so.
- Also checks two-speaker lines (English `-Text`, Spanish `- Text`), extra spaces,
  out-of-order subtitles and empty ones. Unneeded line breaks are reported as style
  notes, not failures. Shot-change timing is not checked (that needs the video).
- Fixes what can be fixed safely: re-breaks lines (never ending a line on "the",
  "and" and similar), extends or trims timing, closes overlaps and small gaps, keeps
  italics, and snaps every time to a whole frame. It never rewords anything.
- Lists what still needs a person (usually text that must be shortened), which Claude then condenses.
- Makes a translation worksheet with a character budget for every line, so the
  translation fits the timing, then builds the translated subtitle file and re-checks it.

**You get:** `qc_report.md` / `qc_report.csv`, a `.fixed.srt` file, translated subtitle files.

### 3. Script coverage
**What it is:** The reader's report a producer or studio uses to decide whether a
script is worth pursuing: logline, synopsis, comments, grades and a verdict of
PASS, CONSIDER or RECOMMEND.

**What the tool does:** works out the hard numbers (length, running time, locations,
interior vs exterior, night shoots, who carries the dialogue, budget red flags) and
prepares a brief. Claude reads the script and writes the report.

**You get:** `coverage_stats.md`, `coverage_brief.md`, and the finished `coverage.md`.

### 4. Storyboards, animatics, previs and trailers (fal.ai)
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

python -m toolkit breakdown  script.fountain -o output/breakdown
python -m toolkit render-breakdown output/breakdown/breakdown.json --pages-per-day 5   # after editing the JSON

python -m toolkit subs-qc    episode.en.srt -l en --fix -o output/subs   # add --kids / --sdh if needed
python -m toolkit subs-export output/subs/episode.en.fixed.srt -l es -o output/subs/es.json
python -m toolkit subs-translate output/subs/es.json                  # needs ANTHROPIC_API_KEY
python -m toolkit subs-import output/subs/es.json -o output/subs/episode.es.srt
python -m toolkit subs-qc    output/subs/episode.es.srt -l es

python -m toolkit coverage   script.fountain -o output/coverage

python -m toolkit shotlist   script.fountain -o output/storyboard --panels 3
python -m toolkit board      output/storyboard/shotlist.json
python -m toolkit animatic   output/storyboard/shotlist.json --audio temp_score.mp3
python -m toolkit previs     output/storyboard/shotlist.json --ids 1.1 1.2
python -m toolkit assemble   a.png:2 clip.mp4 b.png:3 -o teaser.mp4 --audio music.mp3

python -m pytest             # run the tests
```

## Built on
[pysubs2](https://github.com/tkarabela/pysubs2) (subtitles),
[screenplain](https://github.com/vilcans/screenplain) (Fountain scripts),
[pypdf](https://github.com/py-pdf/pypdf) (PDF scripts),
[fal-client](https://github.com/fal-ai/fal) (fal.ai),
[Pillow](https://python-pillow.org/), [ffmpeg](https://ffmpeg.org/) and the
[Anthropic SDK](https://github.com/anthropics/anthropic-sdk-python).

## Important
- Output is a professional first draft. A human (the 1st AD, the subtitle lead,
  the producer) signs off before anything is delivered.
- This project is not affiliated with Netflix. The subtitle rules follow Netflix's
  public style guides; check the current guide for each language before delivery.
- Keep client scripts out of this repository unless the client has agreed. Put them
  in `input/` and outputs in `output/`, which are ignored by git.
