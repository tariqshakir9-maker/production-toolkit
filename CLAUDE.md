# How Claude runs this toolkit

The owner (riq) is not technical. Claude does all the work and reports back in
plain English, attaching the finished files. Never ask riq to run commands.

Setup each session: `pip install -r requirements.txt` (ffmpeg must be installed).
Client material goes in `input/`, results in `output/` (both git-ignored).

## Service workflows

**Breakdown**
1. `python -m toolkit breakdown input/<script> -o output/<job>/breakdown`
2. Read the whole script yourself and fix `breakdown.json`: missing props, wardrobe
   changes, makeup continuity, extras counts, stunts/VFX the keywords missed, false
   flags (e.g. a "beetle" that is only a sound). Write synopses as one clear sentence.
   For a PDF script, compare the scene list and dialogue against the PDF itself:
   text extraction can occasionally glue two words together.
3. `python -m toolkit render-breakdown output/<job>/breakdown/breakdown.json --pages-per-day 5`
   (TV drama is often 5–8 pages/day; ask if the client gave a number).

**Subtitles**
1. `subs-qc <file> -l <lang> --fix` on the source language first. Add `--kids` for
   children's content and `--sdh` for SDH files; their reading speeds differ.
   "Style notes" (e.g. unneeded line breaks) do not fail QC but fix them if easy.
2. For anything left in "Still needs attention", condense the text yourself in the
   fixed file (keep meaning, follow the language guide), then re-run QC until PASS.
3. Translation: `subs-export` the clean file, fill every `translation` yourself
   within `max_total_characters` (or `subs-translate` if ANTHROPIC_API_KEY is set),
   `subs-import`, then `subs-qc --fix` in the target language until PASS.
4. Check the current Netflix language guide on the web before delivery; update
   `LANGUAGE_RULES` in `toolkit/subtitles.py` if a number changed.

**Coverage**
1. `python -m toolkit coverage input/<script> -o output/<job>/coverage`
2. Follow `coverage_brief.md` and write `coverage.md` yourself (or it is written
   automatically when ANTHROPIC_API_KEY is set; review it either way).

**Storyboards / previs**
1. `shotlist` then improve every prompt in `shotlist.json` (character look, lens,
   framing, lighting, consistent descriptions of recurring characters) before spending.
2. `board` (uses fal.ai only if FAL_KEY is set; otherwise placeholders). Tell riq the
   cost estimate before generating more than ~20 images or any video (FLUX dev is
   about 2.5 US cents per 16:9 panel; check fal.ai pricing for video models).
3. `animatic`, `previs --ids ...`, `assemble` as needed.

Always run `python -m pytest -q` after changing code.
