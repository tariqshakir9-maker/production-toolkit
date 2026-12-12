# Scriptline for Windows and Mac: install and use

One program with two tabs: **Subtitles** (from a video) and **Script breakdown,
schedule & coverage** (from a screenplay).

## Install on Windows (once)
1. Download **Scriptline-Setup.exe** from the latest release on GitHub.
2. Double-click it. Windows may say "Windows protected your PC" because the app is
   new and not from a big company: click **More info**, then **Run anyway**.
3. Press **Install**, then **Open Scriptline** when it finishes. It adds **Scriptline**
   to the Start menu and the desktop.

## Install on a Mac (once)
For Macs with an Apple chip (M1 or newer, which is every Mac sold since 2020-2021) running
macOS 14 (Sonoma) or newer.
1. Download **Scriptline-Mac.dmg** from the latest release on GitHub and double-click it.
2. In the window that opens, drag **Scriptline** onto **Applications**.
3. Open **Scriptline** from Applications (or Launchpad). The first time, the Mac says it
   *could not verify* the app, because it is new and not yet registered with Apple. Press
   **Done**, then open **System Settings > Privacy & Security**, scroll down to *Security*
   and press **Open Anyway** next to the line about Scriptline. Press **Open Anyway** once
   more and type the Mac's password. This is needed only once.
4. If the Mac instead says the app *is damaged and should be moved to the Trash*, it is not
   damaged: it is the same check, worded differently on some Macs. Open **Terminal**, paste
   `xattr -dr com.apple.quarantine /Applications/Scriptline.app`, press Return, and open
   Scriptline again.

On a Mac the Claude key is kept in the Mac's Keychain, the shortcuts use the Command key
instead of Ctrl, and the app's own files are in `~/Library/Application Support/Scriptline`
(where this guide says `%APPDATA%\Scriptline`).

## Subtitles
1. Open **Scriptline** and stay on the **Subtitles** tab.
2. **Video**: click *Choose...* and pick the film or episode (`.mov`, `.mp4`, `.mxf` and others).
3. **Spoken language**: leave on *Detect automatically*, or pick it.
4. Tick **Also make SDH** for a deaf and hard of hearing version, and **Children's content**
   if it is for kids (slower reading speeds).
5. **Translate into**: tick the languages you need (needs Claude or the free AI).
6. **Character names**: type the cast's names so they are spelled right (needs Claude or the free AI).
7. **Connect Claude** (one time, under Settings): press **Get my key**, create a key on the
   page that opens (name it Scriptline), copy it, then press **Paste key**. The app
   checks it, keeps it in Windows Credential Manager and switches to Claude; it never asks
   again. Usage comes out of your Claude account's API credit (Max plans include monthly
   credit). No Claude account? Press **Set up free AI** instead: see *Thinking engine* below.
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

## Thinking engine and learning
At the bottom of the window, **Thinking engine** chooses who does the reviewing and writing:
- **Claude** (best): needs the Claude API key. A feature script or an episode usually costs well
  under a few dollars.
- **Free AI on this computer** (no account, no cost, works offline): press **Set up free AI**
  once, on the first-start screen or under Settings. The app downloads it by itself (about
  3.4 GB on most computers, more with an NVIDIA graphics card, which makes it much faster) and
  from then on it just works. It is the engine the app uses when no Claude key is connected.
  It is slower and less sharp than Claude, so check its work. Remove it again under Settings.
- **None**: the machine drafts only.

**The app learns.** Every time Claude corrects a breakdown or a subtitle draft, the app saves
what was wrong and fixes it by itself next time, whatever engine you choose. You can teach it
too: correct the *Breakdown* tab of a results Excel file, then click **Teach from my
corrections...** on the Scripts tab and choose that results folder. A lesson is only used once
it has been seen at least twice, so one odd correction never changes later jobs. Lessons are
kept in `%APPDATA%\Scriptline\lessons`, and each new version of the app ships with
the lessons Claude has learned on our own jobs.

## Script breakdown, schedule and coverage
1. Open the **Script breakdown, schedule & coverage** tab.
2. **Script**: click *Choose...* and pick the screenplay: PDF, Final Draft (`.fdx`), Fountain or text.
3. **Make**: tick the breakdown (with stripboard, shooting schedule and Day Out of Days),
   the coverage, or both.
4. **Pages per shoot day**: TV drama is usually 5 to 8, feature films 2 to 4. Use the
   client's number if they gave one. **Locations per day** limits company moves (3 is normal).
5. **Thinking engine**: Claude or the free AI checks the breakdown scene by scene against
   the script and writes the coverage. With *None* you get the machine breakdown (plus learned
   lessons) and the script's numbers only.
6. Click **Start**. With no engine it takes seconds; with Claude, a few minutes.

You get a folder named after the script with:
- **Breakdown and schedule.xlsx** for Excel: the coloured stripboard / shooting schedule,
  every scene's breakdown (cast, extras, props, wardrobe, makeup, stunts, effects, vehicles,
  animals, weapons, sound), **Day out of days** (which actor works which shoot day) and the cast list;
- **Breakdown and schedule.html**: the same as a printable page, with a sheet per scene;
- **Coverage.html** (with a key): logline, synopsis, comments, grades and a
  PASS / CONSIDER / RECOMMEND verdict, plus the script's numbers;
- **Breakdown notes.txt**: what Claude corrected and which learned lessons were applied;
- **READ ME FIRST.txt**.

The schedule is a first draft for the 1st AD: it does not know actor availability,
location access or weather.

## If something goes wrong
The window shows what happened, and the details are saved in
`%APPDATA%\Scriptline\last_error.txt`. Send that file to Claude.

## Handy extras

- **Several files at once**: choose or drop several videos or scripts; they run one after
  another with the same settings, and each appears under **Recent jobs**.
- **Shortcuts**: Ctrl+O choose a file, Ctrl+Enter start, Ctrl+1/2/3 switch pages.
- **Cancel** stops a job straight away; files already written are kept.
- Running a script again keeps a copy of a workbook you corrected by hand.
- Each results folder has `working files/Activity log.txt` if something needs explaining.

---

# Clearline for Windows and Mac: install and use

**Clearline** is Scriptline's sister app: it cleans up and upscales AI-generated or old footage
(and stills) to 4K for film and TV delivery. It is a separate program with its own installer,
its own place in the Start menu or Applications, and its own settings. Installing or removing
one never touches the other.

Downloads for version 1.0.0 (each new version has its own link: change the number):
- Windows: https://github.com/tariqshakir9-maker/production-toolkit/releases/download/clearline-v1.0.0/Clearline-Setup.exe
- Mac (Apple chip): https://github.com/tariqshakir9-maker/production-toolkit/releases/download/clearline-v1.0.0/Clearline-Mac.dmg

(The repository's "latest release" is always Scriptline, so these links name the Clearline version.)

## Install Clearline on Windows (once)
1. Download **Clearline-Setup.exe** and double-click it. If Windows says "Windows protected your
   PC" (the app is new and not from a big company), click **More info**, then **Run anyway**.
2. Windows asks "Do you want to allow this app to make changes to your device?": press **Yes**.
   Clearline installs for everyone on the computer, in `Program Files\Clearline`.
3. Press **Install** (leave **Desktop shortcut** ticked if you want one), then **Open Clearline**.
   Clearline is in the Start menu from then on.

## Install Clearline on a Mac (once)
For Macs with an Apple chip (M1 or newer) running macOS 14 (Sonoma) or newer.
1. Download **Clearline-Mac.dmg** and double-click it.
2. In the window that opens, drag **Clearline** onto **Applications**.
3. Open **Clearline** from Applications. The first time, the Mac says it *could not verify* the
   app, because it is new and not yet registered with Apple. Press **Done**, open **System
   Settings > Privacy & Security**, scroll down to *Security* and press **Open Anyway** next to
   the line about Clearline. Press **Open Anyway** once more and type the Mac's password. This is
   needed only once.
4. If the Mac instead says the app *is damaged and should be moved to the Trash*, it is not
   damaged: it is the same check, worded differently. Open **Terminal**, paste
   `xattr -dr com.apple.quarantine /Applications/Clearline.app`, press Return, and open it again.

## Using Clearline
1. Drop a video or a picture anywhere on the window (or click the drop area to choose one).
2. Clearline looks at it for a few seconds and says, in plain English, what it found and what it
   will do (for example: light noise clean-up, AI upscale to 4K, calm shimmer, fine film
   grain, deliver as ProRes 422 HQ) and roughly how long it will take on this computer. Drag the
   line across the before/after picture to compare. (Calm shimmer makes each frame of a video
   with the frames beside it, so fine detail flickers less as the picture moves; the preview shows
   the frame at once and then again with that done.)
3. Press **Make it 4K**. The window shows each step, the frames done and the time left. Cancel
   stops it at once.
4. When it finishes, press **Looks great** or **Not quite** (which offers the two or three
   settings that matter). Both teach Clearline, so its next suggestion for a similar clip is closer
   to what you like. **Adjust** shows those settings before you start, if you want them.

It works on the computer itself, for free, with no account. A graphics card (Windows) or the
Apple chip (Mac) makes it much faster; it picks the fastest by itself. An optional cloud engine
(fal.ai, paid per clip) can be connected under **Settings**; Clearline shows the price first.

What to expect: colours and brightness stay exactly as in the source (the AI adds detail, it does
not regrade), the picture is worked on at 16 bits, and the sound is kept. A clip that has to grow
four times or more (for example 480p to 4K) comes out clean and natural, but not as crisp as
footage shot in 4K: no upscaler can invent detail that was never there. The two AI models inside
are 2xNomosUni span multijpg by Philip Hofmann (CC BY 4.0) and Real-ESRGAN general x4v3 (BSD-3);
their licences are in the app's `clearline/models/LICENSES.txt`.

Clearline's own files (settings and what it has learned) are in
`%APPDATA%\Clearline` on Windows and `~/Library/Application Support/Clearline` on a Mac. If
something goes wrong, the window says what happened and the details are in `last_error.txt` in
that folder: send that file to Claude. To remove Clearline on Windows: **Settings > Apps >
Installed apps > Clearline > Uninstall**; on a Mac, drag it from Applications to the Bin.
