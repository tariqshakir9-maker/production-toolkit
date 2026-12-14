"""Makes the small orchestra Cutline's own score plays (toolkit/trailer/orchestra/). Run once by Claude, not by the app.

The notes are real recorded instruments, played one at a time out of the MuseScore General soundfont (MIT;
its ensemble strings are the Versilian Studios Chamber Orchestra 2 Community Edition recordings, CC0, and its
grand piano is public domain), so there is nothing to license and nothing to credit. Each instrument becomes
one Opus file of equal slots, one note a slot, and orchestra.json says which note is in which slot.

Needs FluidSynth, pyfluidsynth and the soundfont (Ubuntu: apt-get install fluidsynth musescore-general-soundfont;
pip install pyfluidsynth), and ffmpeg with libopus.

    python app/make_orchestra.py [instrument ...]      (all of them when none is named)
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

SF = "/usr/share/sounds/sf3/MuseScore_General_Full.sf3"
SR = 48000
OUT = Path(__file__).resolve().parent.parent / "toolkit" / "trailer" / "orchestra"
BITRATE = "160k"

# D minor and its neighbours: every note the score's chords, lines and ostinatos can ask for
BASS = [33, 34, 36, 38, 40, 41, 43]                       # A1 Bb1 C2 D2 E2 F2 G2
LOW = [45, 46, 48, 49, 50, 52, 53, 55]                     # A2 .. G3
MID = [57, 58, 60, 61, 62, 64, 65]                          # A3 .. F4
HIGH = [67, 69, 70, 72, 73, 74, 76, 77, 79]                # G4 .. G5
TOP = [81, 82, 84, 85, 86, 88, 89]                          # A5 .. F6

# name: (bank, program, notes, velocities, slot seconds, key held for (None: the whole slot), what it is)
INSTRUMENTS = {
    "strings":   (0, 49, BASS + LOW + MID + HIGH, [100], 7.0, None, "string section, long notes (VSCO 2 CE)"),
    "tremolo":   (0, 44, LOW + MID + HIGH, [100], 7.0, None, "string section, tremolo (VSCO 2 CE)"),
    "spiccato":  (0, 48, BASS + LOW + MID + HIGH, [72, 116], 0.9, 0.14, "string section, short notes (VSCO 2 CE)"),
    "horns":     (0, 60, LOW + MID + [67, 69], [80], 7.0, None, "French horns"),
    "brass":     (0, 61, LOW + MID + [67, 69], [124], 7.0, None, "brass section, loud"),
    "trombones": (0, 57, BASS[3:] + LOW, [124], 5.0, None, "trombones, loud"),
    "choir":     (0, 52, LOW + MID + HIGH, [100], 7.0, None, "choir, ah"),
    "piano":     (8, 0, [26, 29, 31] + BASS + [50, 57, 62] + HIGH + TOP, [56, 90], 6.0, None, "grand piano, mellow"),
    "timpani":   (0, 47, [33, 34, 36, 38, 41, 43, 45], [70, 124], 3.0, 0.25, "timpani"),
    "taiko":     (0, 116, [52, 55, 60], [96, 127], 2.0, 0.25, "taiko drum"),
    "bassdrum":  (128, 48, [35], [96, 127], 3.0, 0.25, "orchestral bass drum"),
    "cymbal":    (128, 48, [49, 57], [90, 124], 4.5, 0.25, "crash cymbals"),
    "revcymbal": (0, 119, [60], [110], 3.2, None, "reversed cymbal"),
}


def main() -> None:
    import fluidsynth
    OUT.mkdir(parents=True, exist_ok=True)
    only = set(sys.argv[1:])
    old = OUT / "orchestra.json"
    index = json.loads(old.read_text()) if only and old.is_file() else {"sr": SR, "instruments": {}}
    for name, (bank, prog, notes, vels, secs, hold, what) in INSTRUMENTS.items():
        if only and name not in only:
            continue
        def render(gain: float) -> list[np.ndarray]:
            fs = fluidsynth.Synth(gain=gain, samplerate=SR, **{"synth.reverb.active": 0, "synth.chorus.active": 0,
                                                               "synth.polyphony": 512})
            sid = fs.sfload(SF)
            fs.program_select(0, sid, bank, prog)
            fs.get_samples(SR)
            got = []
            for key in notes:
                for vel in vels:
                    fs.noteon(0, key, vel)
                    h = secs if hold is None else hold
                    a = fs.get_samples(int(round(h * SR)))
                    fs.noteoff(0, key)
                    b = fs.get_samples(int(round((secs - h) * SR))) if secs > h else np.zeros(0, np.int16)
                    x = np.concatenate([a, b]).reshape(-1, 2).astype(np.float32) / 32768.0
                    fs.get_samples(SR * 4)                    # let it die away before the next note
                    fs.all_notes_off(0) if hasattr(fs, "all_notes_off") else None
                    got.append(x)
            fs.delete()
            return got
        probe = render(0.4)
        peak = max(float(np.abs(x).max()) for x in probe) or 1e-3
        gain = min(9.0, 0.4 * 10 ** (-3.0 / 20) / peak)          # loudest note of the instrument near -3 dBFS
        xs = render(gain)
        top = max(float(np.abs(x).max()) for x in xs)
        if top >= 0.999:
            sys.exit(f"{name}: clipped while rendering")
        slots = np.concatenate(xs)
        fade = int(0.004 * SR)                                       # each slot closes at silence
        n = int(round(secs * SR))
        for i in range(len(xs)):
            slots[(i + 1) * n - fade:(i + 1) * n] *= np.linspace(1, 0, fade)[:, None]
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "x.f32"
            raw.write_bytes(np.ascontiguousarray(slots, dtype=np.float32).tobytes())
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2",
                            "-i", str(raw), "-c:a", "libopus", "-b:a", BITRATE, "-application", "audio",
                            str(OUT / f"{name}.opus")], check=True)
        index["instruments"][name] = {"file": f"{name}.opus", "slot": secs, "what": what,
                                      "notes": [[k, v] for k in notes for v in vels]}
        print(f"{name:10s} {len(xs):3d} notes  peak {20 * np.log10(top):5.1f} dBFS  "
              f"{(OUT / f'{name}.opus').stat().st_size / 1e6:5.2f} MB")
    index["instruments"] = {k: index["instruments"][k] for k in INSTRUMENTS if k in index["instruments"]}
    (OUT / "orchestra.json").write_text(json.dumps(index, indent=1))


if __name__ == "__main__":
    main()
