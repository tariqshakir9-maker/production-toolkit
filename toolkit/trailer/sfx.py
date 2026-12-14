"""Trailer sound design, made here from nothing (no sample library, nothing to license).

Professional trailers are half sound design: a hit lands on every title card, a riser climbs into the big
moment and resolves on an impact, the music cuts to silence on a final hit, and the title arrives on a
braam. Every sound below is synthesised with numpy (filtered noise, swept sines, detuned saws, a made
reverb), tuned to the key of the music under the cut, and placed by `design` on the cut's own moments.

Each sound comes back as stereo float32 at 48 kHz, peaking at about 0 dBFS; the mixer sets its level.
"""
from __future__ import annotations

import math

import numpy as np

SR = 48000
A4 = 440.0
NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


# ------------------------------------------------------------------ building blocks
def _t(seconds: float) -> np.ndarray:
    return np.arange(int(round(seconds * SR)), dtype=np.float64) / SR


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def _sweep(f0: float, f1: float, seconds: float, glide: float | None = None) -> np.ndarray:
    """Phase of a sine gliding from f0 to f1 (exponentially, over `glide` seconds, then holding f1)."""
    t = _t(seconds)
    g = seconds if glide is None else max(1e-3, glide)
    k = np.clip(t / g, 0.0, 1.0)
    f = f0 * (f1 / f0) ** k
    return 2 * np.pi * np.cumsum(f) / SR


def _stft_filter(x: np.ndarray, gain, n_fft: int = 2048) -> np.ndarray:
    """Filter a mono signal with a gain that may change over time: gain(times[:,None], freqs[None,:])."""
    hop = n_fft // 4
    win = np.hanning(n_fft)
    pad = np.concatenate([np.zeros(n_fft), x, np.zeros(n_fft)])
    n = 1 + (len(pad) - n_fft) // hop
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n)[:, None]
    frames = pad[idx] * win
    spec = np.fft.rfft(frames, axis=1)
    times = (np.arange(n) * hop + n_fft / 2 - n_fft) / SR
    freqs = np.fft.rfftfreq(n_fft, 1.0 / SR)
    spec *= gain(np.clip(times, 0, None)[:, None], freqs[None, :])
    out_frames = np.fft.irfft(spec, n=n_fft, axis=1) * win
    out = np.zeros(len(pad))
    norm = np.zeros(len(pad))
    np.add.at(out, idx, out_frames)          # overlap-add
    np.add.at(norm, idx, np.broadcast_to(win ** 2, out_frames.shape))
    out /= np.maximum(norm, 1e-6)
    return out[n_fft:n_fft + len(x)]


def _lowpass(fc, q: float = 0.0):
    """A soft low-pass at cutoff fc (a number or a function of time), with an optional bump at the cutoff."""
    def gain(t, f):
        c = fc(t) if callable(fc) else fc
        g = 1.0 / np.sqrt(1.0 + (f / c) ** 4)
        if q:
            g = g * (1.0 + q * np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / c) / 0.25) ** 2))
        return g
    return gain


def _bandpass(fc, octaves: float = 1.0):
    def gain(t, f):
        c = fc(t) if callable(fc) else fc
        return np.exp(-0.5 * (np.log2(np.maximum(f, 1.0) / c) / (octaves / 2)) ** 2)
    return gain


def _highpass(fc: float):
    def gain(t, f):
        return 1.0 / np.sqrt(1.0 + (fc / np.maximum(f, 1.0)) ** 4)
    return gain


def _fftconv(x: np.ndarray, h: np.ndarray) -> np.ndarray:
    n = len(x) + len(h) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(h, size), size)[:n]


def _room(seconds: float, seed: int, dark: float = 1.0) -> np.ndarray:
    """A made hall: decorrelated noise for each ear, dying away, its top end dying faster (stereo, 2 x n)."""
    rng = _rng(seed)
    t = _t(seconds)
    out = []
    for ch in range(2):
        n = rng.standard_normal(len(t)) * np.exp(-6.9 * t / seconds)        # -60 dB at the end
        n = _stft_filter(n, _lowpass(lambda tt: np.maximum(500.0, 9000.0 / dark * np.exp(-tt * 2.2 / seconds * 3)),
                                     0.0))
        n[: int(0.012 * SR)] *= np.linspace(0, 1, int(0.012 * SR))          # the first reflections arrive a little late
        out.append(n / (np.sqrt(np.sum(n ** 2)) + 1e-12))
    return np.stack(out)


def _verb(x: np.ndarray, seconds: float, mix: float, seed: int, dark: float = 1.0) -> np.ndarray:
    """Mono dry sound in, stereo out with its own hall added."""
    ir = _room(seconds, seed, dark)
    wet = np.stack([_fftconv(x, ir[0]), _fftconv(x, ir[1])])
    dry = np.zeros_like(wet)
    dry[:, : len(x)] = x
    return dry + mix * wet * (np.sqrt(np.mean(x ** 2)) / (np.sqrt(np.mean(wet ** 2)) + 1e-12))


def _env(seconds: float, attack: float, decay: float, hold: float = 0.0) -> np.ndarray:
    t = _t(seconds)
    e = np.where(t < attack, t / max(attack, 1e-6), 1.0)
    e = e * np.where(t < attack + hold, 1.0, np.exp(-(t - attack - hold) / max(decay, 1e-6)))
    return e


def _finish(st: np.ndarray, seconds: float | None = None, tail_fade: float = 0.05) -> np.ndarray:
    """Stereo (2 x n) to float32 (n x 2), peak at 0 dBFS, a short fade at the very end."""
    if st.ndim == 1:
        st = np.stack([st, st])
    if seconds is not None:
        n = int(round(seconds * SR))
        st = st[:, :n] if st.shape[1] >= n else np.pad(st, ((0, 0), (0, n - st.shape[1])))
    f = min(st.shape[1], int(tail_fade * SR))
    if f:
        st[:, -f:] *= np.linspace(1, 0, f) ** 2
    peak = float(np.max(np.abs(st))) or 1.0
    return (st / peak).T.astype(np.float32)


def _saw(phase: np.ndarray) -> np.ndarray:
    return 2.0 * ((phase / (2 * np.pi)) % 1.0) - 1.0


# ------------------------------------------------------------------ the sounds
def impact(seconds: float = 2.6, weight: float = 1.0, seed: int = 1) -> np.ndarray:
    """A trailer hit: a sharp crack, a body that thumps downwards, a sub that you feel, a hall behind."""
    rng = _rng(seed)
    t = _t(seconds)
    crack = rng.standard_normal(len(t)) * np.exp(-t / 0.004)
    crack = _stft_filter(crack, _highpass(1800.0), n_fft=512)
    body = np.sin(_sweep(140.0, 46.0, seconds, glide=0.16)) * np.exp(-t / (0.16 + 0.08 * weight))
    body = np.tanh(2.2 * body) / np.tanh(2.2)
    thud = rng.standard_normal(len(t)) * np.exp(-t / 0.09)
    thud = _stft_filter(thud, _lowpass(lambda tt: np.maximum(140.0, 1600.0 * np.exp(-tt / 0.05))))
    sub = np.sin(_sweep(62.0, 31.0, seconds, glide=1.1)) * _env(seconds, 0.004, 0.55 + 0.35 * weight)
    dry = 0.55 * crack / (np.max(np.abs(crack)) + 1e-9) + 0.9 * body + 0.5 * thud / (np.max(np.abs(thud)) + 1e-9)
    st = _verb(dry, 2.4 + 0.8 * weight, 0.55, seed + 11, dark=1.3)
    st = st[:, : len(t)] if st.shape[1] >= len(t) else np.pad(st, ((0, 0), (0, len(t) - st.shape[1])))
    st += 0.95 * sub
    return _finish(st, seconds, tail_fade=0.4)


def braam(root: float = 49.0, seconds: float = 4.5, seed: int = 2) -> np.ndarray:
    """The big brassy horn of a modern trailer: detuned saws on the root, its octave and fifth, driven hard,
    a filter that opens with a snarl and closes slowly, a sub beneath and a long hall behind."""
    rng = _rng(seed)
    t = _t(seconds)
    voices = np.zeros(len(t))
    for mult, amp in ((1.0, 1.0), (2.0, 0.8), (3.0, 0.45), (4.0, 0.3)):
        for cents in (-9.0, -3.0, 4.0, 10.0):
            f = root * mult * 2 ** (cents / 1200)
            voices += amp * _saw(2 * np.pi * f * t + rng.uniform(0, 2 * np.pi))
    voices /= np.max(np.abs(voices)) + 1e-9
    cutoff = lambda tt: 180.0 + 2600.0 * (1 - np.exp(-tt / 0.05)) * np.exp(-tt / 1.1)
    voices = _stft_filter(voices, _lowpass(cutoff, q=1.6), n_fft=4096)
    voices = np.tanh(3.0 * voices / (np.max(np.abs(voices)) + 1e-9)) / np.tanh(3.0)
    voices *= _env(seconds, 0.03, 1.5, hold=0.35)
    sub = np.sin(2 * np.pi * root * t) * _env(seconds, 0.02, 1.8, hold=0.3)
    st = _verb(voices, 3.4, 0.7, seed + 21, dark=1.6)
    st = st[:, : len(t)]
    st += 0.8 * sub
    return _finish(st, seconds, tail_fade=0.8)


def riser(seconds: float = 3.0, seed: int = 3) -> np.ndarray:
    """Climbs into the moment it leads to: noise swept up through a narrowing band, three rising tones with
    a flutter that speeds up, louder and louder, ending at its peak (the hit or the silence takes over)."""
    rng = _rng(seed)
    t = _t(seconds)
    k = t / seconds
    out = []
    for ch in range(2):
        n = rng.standard_normal(len(t))
        n = _stft_filter(n, _bandpass(lambda tt: 350.0 * (9000.0 / 350.0) ** np.clip(tt / seconds, 0, 1), 1.4))
        out.append(n / (np.max(np.abs(n)) + 1e-9))
    noise = np.stack(out)
    tones = np.zeros(len(t))
    for f0 in (196.0, 293.7, 392.0):
        tones += np.sin(_sweep(f0, f0 * 2.0, seconds))
    flutter_rate = 4.0 + 14.0 * k ** 2
    flutter = 0.65 + 0.35 * np.sin(2 * np.pi * np.cumsum(flutter_rate) / SR)
    tones = tones / 3.0 * flutter
    swell = k ** 2.6
    st = (0.8 * noise + 0.45 * tones) * swell
    return _finish(st, seconds, tail_fade=0.004)


def whoosh(seconds: float = 0.9, seed: int = 4) -> np.ndarray:
    """Air rushing past, left to right: noise through a band that rises and falls, swelling and fading."""
    rng = _rng(seed)
    t = _t(seconds)
    k = t / seconds
    n = rng.standard_normal(len(t))
    n = _stft_filter(n, _bandpass(lambda tt: 300.0 + 2600.0 * np.sin(np.pi * np.clip(tt / seconds, 0, 1)) ** 2, 1.6),
                     n_fft=1024)
    n *= np.sin(np.pi * k) ** 2
    pan = np.clip(k, 0, 1)
    st = np.stack([n * np.cos(pan * np.pi / 2), n * np.sin(pan * np.pi / 2)])
    return _finish(st, seconds, tail_fade=0.01)


def swell(seconds: float = 1.2, seed: int = 5) -> np.ndarray:
    """A reversed hall: a bright burst's echo played backwards, sucking in towards the hit at its end."""
    rng = _rng(seed)
    burst = rng.standard_normal(int(0.03 * SR)) * np.hanning(int(0.03 * SR))
    st = _verb(burst, seconds, 6.0, seed + 31, dark=0.7)[:, : int(seconds * SR)]
    st = st[:, ::-1].copy()
    k = _t(st.shape[1] / SR) / seconds
    st *= k ** 1.5
    return _finish(st, seconds, tail_fade=0.003)


def subdrop(seconds: float = 1.8, seed: int = 6) -> np.ndarray:
    """A falling sine you feel more than hear, under the biggest hits."""
    t = _t(seconds)
    s = np.sin(_sweep(78.0, 26.0, seconds, glide=seconds * 0.8)) * _env(seconds, 0.008, seconds * 0.35)
    return _finish(np.stack([s, s]), seconds, tail_fade=0.3)


def ring(root: float = 98.0, seconds: float = 4.0, seed: int = 7) -> np.ndarray:
    """A struck metal sting for the very end: inharmonic partials ringing out over a soft hit."""
    t = _t(seconds)
    rng = _rng(seed)
    tone = np.zeros(len(t))
    for ratio, amp, dec in ((1.0, 1.0, 2.2), (2.756, 0.6, 1.5), (5.404, 0.35, 0.9), (8.933, 0.2, 0.5),
                            (13.34, 0.1, 0.3)):
        tone += amp * np.sin(2 * np.pi * root * 2 * ratio * t + rng.uniform(0, 6.28)) * np.exp(-t / dec)
    tone *= _env(seconds, 0.002, 10.0)
    st = _verb(tone, 3.5, 0.6, seed + 41, dark=1.0)[:, : len(t)]
    hit = impact(seconds, weight=0.5, seed=seed + 1).T * 0.6
    return _finish(st / (np.max(np.abs(st)) + 1e-9) + hit, seconds, tail_fade=0.6)


SOUNDS = {"impact": impact, "braam": braam, "riser": riser, "whoosh": whoosh, "swell": swell,
          "subdrop": subdrop, "ring": ring}


def render(name: str, seconds: float, **kw) -> np.ndarray:
    return SOUNDS[name](seconds=seconds, **kw)


# ------------------------------------------------------------------ the key of the music
def key_root(x: np.ndarray, sr: int = SR) -> tuple[float, str]:
    """The strongest pitch class of a piece of music, as a low note for the braam (41 to 78 Hz) and its name."""
    mono = x.mean(axis=1) if x.ndim == 2 else x
    if len(mono) < sr:
        return 49.0, "G"
    n_fft = 8192
    hop = n_fft // 2
    chroma = np.zeros(12)
    win = np.hanning(n_fft)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / sr)
    ok = (freqs >= 55) & (freqs <= 2000)
    pc = (np.round(12 * np.log2(freqs[ok] / A4)) + 9) % 12
    for i in range(0, len(mono) - n_fft, hop):
        mag = np.abs(np.fft.rfft(mono[i:i + n_fft] * win))[ok]
        chroma += np.bincount(pc.astype(int), weights=mag ** 2, minlength=12)
    if not chroma.any():
        return 49.0, "G"
    k = int(np.argmax(chroma))
    f = A4 * 2 ** ((k - 9) / 12)
    while f > 78.0:
        f /= 2
    while f < 41.0:
        f *= 2
    return float(f), NOTE_NAMES[k]


# ------------------------------------------------------------------ placing it on a cut
def design(plan: dict) -> list[dict]:
    """Where each sound goes on a cut, read from its pieces: a list of {"at" (seconds, where the sound's
    moment lands), "sound", "seconds", "lead" (how long before `at` it starts), "db", "why"}.

    The moments, as trailer editors place them:
      - the music slamming in after the opening: a reversed swell sucking into an impact;
      - every title card in the body: an impact on its first frame;
      - the turn into the fast part: a riser climbing over the shots before, resolving on a braam and impact;
      - the fast part: lighter hits on its bar lines, a whoosh into each held shot;
      - the end of the fast part: a big impact as the music stops, ringing out into the black;
      - the title: braam, impact and a sub drop together;
      - the last card: a struck metal sting.
    Nothing new starts while someone is speaking (the mixer also tucks the design under every line).
    """
    fps = float(plan["fps"])
    ev = plan["events"]
    out: list[dict] = []
    speech: list[tuple[float, float]] = []
    for e in ev:
        if e["type"] == "film" and e.get("sound") and e.get("speech"):
            a0 = e["rec"] / fps + (e["speech"][0] - e["src"] / fps)
            a1 = e["rec"] / fps + (e["speech"][1] - e["src"] / fps)
            speech.append((a0, a1))

    def talking(t0: float, t1: float) -> bool:
        return any(a < t1 and b > t0 for a, b in speech)

    def free_before(t: float, want: float) -> float:
        """How long before t the sound may start without starting on top of a word."""
        lead = want
        for a, b in speech:
            if a < t and b > t - lead:
                lead = max(0.0, t - b - 0.05)
        return lead

    def add(at: float, sound: str, seconds: float, db: float, why: str, lead: float = 0.0) -> None:
        out.append({"at": round(at, 4), "sound": sound, "seconds": round(seconds, 3), "lead": round(lead, 4),
                    "db": db, "why": why})

    body = [e for e in ev if e.get("beat") is not None]
    roles = [e.get("role") or e.get("kind") for e in ev]
    first_body = next((e for e in ev if e.get("beat") is not None), None)
    if first_body is not None and any(r == "cold" for r in roles):
        t = first_body["rec"] / fps
        lead = free_before(t, 1.1)
        if lead >= 0.35:
            add(t, "swell", lead, -9.0, "the music slams in", lead=lead)
        add(t, "impact", 2.4, -4.0, "the music slams in")
    elif first_body is not None:
        add(first_body["rec"] / fps, "impact", 2.4, -6.0, "the music comes in")

    for e in body:
        if e["type"] == "card":
            t = e["rec"] / fps
            if first_body is not None and e is first_body:
                continue
            add(t, "impact", 2.0, -7.0, "a title card")

    # a long stretch of pictures with no card or line (a film told without words) still needs its pulse:
    # a soft hit every two bars, and halfway through a riser into a firmer hit (the waves trailers build in)
    run: list[dict] = []
    for e in body + [None]:
        if e is not None and e["type"] == "film" and e.get("role") == "big" and not e.get("sound"):
            run.append(e)
            continue
        if len(run) >= 6:
            t0 = run[0]["rec"] / fps
            t1 = (run[-1]["rec"] + run[-1]["frames"]) / fps
            mid = min(run[2:-1], key=lambda x: abs(x["rec"] / fps - (t0 + t1) / 2))
            last = t0
            for x in run[1:]:
                t = x["rec"] / fps
                if x is mid:
                    lead = min(2.4, t - last - 0.2)
                    if lead >= 1.0:
                        add(t, "riser", lead, -13.0, "the middle of a long run of pictures", lead=lead)
                    add(t, "impact", 2.2, -7.0, "the middle of a long run of pictures")
                    last = t
                elif t - last >= 3.4 and not talking(t - 0.03, t + 0.35):
                    add(t, "impact", 1.4, -14.0, "a beat in a long run of pictures")
                    last = t
        run = []

    rush = [e for e in body if e.get("role") in ("rush", "shout")]
    if rush:
        t_rush = rush[0]["rec"] / fps
        lead = min(3.6, max(0.0, t_rush - (first_body["rec"] / fps if first_body else 0.0) - 0.5))
        if lead >= 1.0:
            add(t_rush, "riser", lead, -10.0, "the climb into the fast part", lead=lead)
        add(t_rush, "braam", 3.2, -6.0, "the fast part begins")
        add(t_rush, "impact", 2.4, -3.0, "the fast part begins")
        last_bar = None
        last_whoosh = -10.0
        for prev, e in zip(rush, rush[1:]):
            t = e["rec"] / fps
            beat = e.get("beat") or 0
            if e.get("role") == "rush" and beat % 4 == 0 and beat != last_bar and not talking(t - 0.03, t + 0.35):
                add(t, "impact", 1.2, -12.0, "a bar line in the fast part")
                last_bar = beat
            held = (e.get("beats") or 1) >= 2 and (prev.get("beats") or 1) < (e.get("beats") or 1)
            if e.get("role") == "rush" and held and t - last_whoosh >= 1.8:     # fast shots, then one held
                lead = free_before(t, 0.45)
                if lead >= 0.3:
                    add(t, "whoosh", lead + 0.25, -14.0, "into a held shot", lead=lead)
                    last_whoosh = t

    stop = next((e for e in ev if e["type"] == "black" and body and e["rec"] >= body[-1]["rec"]), None)
    if stop is not None and body:
        t = stop["rec"] / fps
        add(t, "impact", 2.6, -2.0, "the music stops")
        add(t, "subdrop", 1.6, -8.0, "the music stops")

    title = next((e for e in ev if e["type"] == "card" and e.get("kind") == "title"), None)
    if title is not None:
        t = title["rec"] / fps
        lead = free_before(t, 0.8)
        if lead >= 0.3:
            add(t, "swell", lead, -11.0, "into the title", lead=lead)
        add(t, "braam", 4.5, -3.5, "the title")
        add(t, "impact", 2.8, -2.0, "the title")
        add(t, "subdrop", 2.0, -6.0, "the title")
    credit = next((e for e in ev if e["type"] == "card" and e.get("kind") == "credit"), None)
    if credit is not None:
        add(credit["rec"] / fps, "ring", 3.5, -12.0, "the last card")
    out.sort(key=lambda s: s["at"] - s["lead"])
    return out


def bus(plan: dict, root: float, total_samples: int, cache: dict | None = None) -> tuple[np.ndarray, list[dict]]:
    """The whole design track of a cut (n x 2), and the list of what was placed where."""
    cache = {} if cache is None else cache
    out = np.zeros((total_samples, 2), dtype=np.float32)
    placed = design(plan)
    for i, s in enumerate(placed):
        kw = {"root": root} if s["sound"] in ("braam",) else {"root": root * 2} if s["sound"] == "ring" else {}
        key = (s["sound"], round(s["seconds"], 3), round(root, 2), i % 3 if s["sound"] in ("impact",) else 0)
        if key not in cache:
            seed = {"impact": 11 + key[3]}.get(s["sound"], 0)
            cache[key] = render(s["sound"], s["seconds"], **kw, **({"seed": seed} if seed else {}))
        x = cache[key] * np.float32(10 ** (s["db"] / 20))
        at = int(round((s["at"] - s["lead"]) * SR))
        if at < 0:
            x, at = x[-at:], 0
        seg = out[at:at + len(x)]
        seg += x[: len(seg)]
    return out, placed


def note_name(root: float) -> str:
    k = int(round(12 * math.log2(root / A4))) + 9
    return NOTE_NAMES[k % 12]
