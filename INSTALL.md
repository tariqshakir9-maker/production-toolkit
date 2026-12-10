# Subtitle Maker for Windows: install and use

## Install (once)
1. Download **SubtitleMaker-Setup.exe** from the latest release on GitHub.
2. Double-click it. Windows may say "Windows protected your PC" because the app is
   new and not from a big company: click **More info**, then **Run anyway**.
3. Click through the installer. It adds **Subtitle Maker** to the Start menu and the desktop.

## Use
1. Open **Subtitle Maker**.
2. **Video**: click *Choose...* and pick the film or episode (`.mov`, `.mp4`, `.mxf` and others).
3. **Spoken language**: leave on *Detect automatically*, or pick it.
4. Tick **Also make SDH** for a deaf and hard of hearing version, and **Children's content**
   if it is for kids (slower reading speeds).
5. **Translate into**: tick the languages you need (needs a Claude API key).
6. **Character names**: type the cast's names so they are spelled right (needs a key).
7. **Claude API key**: optional. With it, Claude reviews every line and translates.
   Without it you get the machine draft and its check report.
   Get a key at console.anthropic.com (Settings, API keys). It usually costs a few
   cents to a dollar per episode, depending on length and languages.
8. **Save to**: the folder for the results. Click **Start**.

The first run downloads the speech models (about 2 GB), so it is slower. After that,
expect very roughly 1 to 2 minutes of work for every 5 minutes of video on a normal
laptop, plus a few minutes more for SDH. Keep the window open until it says **Done**.

## What you get
A folder named after the video with:
- the subtitles for each language as `.srt`, `.vtt` and `.ttml` (TTML is what streamers ingest);
- **READ ME FIRST.txt**, saying whether every file passed the checks;
- **QC report** files, one per language;
- **Review notes** (with a key): every change Claude made, with guesses marked *listen*.

Watch the final file once before it goes to a client. The machine can mishear words
shouted over music or action, and Claude cannot hear the audio.

## If something goes wrong
The window shows what happened, and the details are saved in
`%APPDATA%\SubtitleMaker\last_error.txt`. Send that file to Claude.
