"""Finding the beat of music, so a trailer can be cut on it.

Needs nothing but numpy (the app has to stay small). The steps are the ones most beat trackers use:
  * `onset_envelope` listens for moments where new sound starts (a drum hit, a chord change),
  * `estimate_tempo` finds the gap at which those moments most often repeat, leaning a little to 120 BPM,
  * `track` lays the row of evenly spaced beats at that tempo that lands on the most new sound
    (Ellis, "Beat tracking by dynamic programming", 2007, which librosa also uses),
  * `bars` picks which beat of each bar is the first one (where cards go and the music may stop),
  * `steady_music` searches a whole film soundtrack for stretches of steady, beat-driven music
    (usually the end credits), so the film's own score can carry the trailer.
"""
from __future__ import annotations

import numpy as np

HOP_SECONDS = 0.01         # one onset value every 10 ms (fine enough to place a beat within a few ms)
WINDOW_SECONDS = 0.046     # each look at the sound covers 46 ms (1024 samples at 22050 Hz)
BANDS = 40                 # pitch bands from low to high, spaced the way the ear hears pitch (mel)
LOWEST_HZ, HIGHEST_HZ = 30.0, 8000.0
KICK_HZ = 150.0            # bands below this carry the kick drum, which usually marks the bar
KICK_WEIGHT = 2.0          # how much more the bass counts than all bands together when finding the bar
RANGE_DB = 50.0            # sound this far below a band's average level counts as silence
FLUX_LAG = 2               # compare each look with the one this many looks earlier
LOCAL_MEAN_SECONDS = 0.5   # onset strength is measured against the average of this much around it
FAVOURITE_BPM = 120.0      # tempos near this win when music could be counted at two speeds
FAVOURITE_WIDTH = 1.0      # how mild that preference is, in octaves (doublings of tempo)
QUIETEST_DB = -70.0        # sound quieter than this (dB below full scale) is treated as silence
TAME = 1.5                 # no onset counts for more than this many times the strongest 1% around it
CHUNK = 2048               # looks worked out at a time, so a whole film fits in little memory

STEADY_WINDOW = 8.0        # seconds of sound judged at once when searching a film for music
STEADY_STEP = 1.0          # how far that window moves each time
STEADY_SEED = 0.30         # how clearly a window must repeat at one tempo to start a stretch of music
STEADY_KEEP = 0.20         # ... and to carry one on, as long as the tempo stays the same
SAME_TEMPO = 0.02          # windows within 2% of each other are the same piece of music
GAP_WINDOWS = 3            # windows that may drop out inside a stretch (a fill, a break) before it ends
SUPPORT_MIN = 0.30         # how alike the sound around a beat must be to its neighbours' for steady music
BEAT_TOLERANCE = 0.06      # a beat more than 6% off the tempo is not part of the steady music
ON_BEAT = 0.1              # the strongest moment around a beat may be this share of a beat away from it
ON_BEAT_SHARE = 0.75       # ... or the beat itself must carry at least this share of that strongest moment
STEADY_TIGHTNESS = 400.0   # how strictly beats keep to the tempo in steady music (stricter than `track`)
GAP_BEATS = 8              # beats that may fail those tests in a row inside a stretch (a fill, a break)


# ---------------------------------------------------------------- public

def onset_envelope(y: np.ndarray, sr: int, hop: int = 512) -> tuple[np.ndarray, float]:
    """How strongly new sound starts at each step of `hop` samples, and the steps a second.

    Log-mel spectral flux: the rise in loudness of each pitch band since a moment before, averaged over the
    bands, measured against its local average (so a steady roar does not count) and scaled so its spread is 1.
    Value number i is for the moment i * hop / sr seconds. Silence gives all zeros.
    """
    y, sr = _mono(y), int(sr)
    hop = max(1, int(hop))
    full, _low = _flux(y, sr, hop)
    return full, sr / hop


def estimate_tempo(env: np.ndarray, fps: float, lo: float = 60.0, hi: float = 200.0) -> tuple[float, float]:
    """(beats a minute, confidence 0..1) at which the onset envelope best repeats itself.

    A true beat also repeats two, three and four beats later, so those gaps are counted too; music that could
    be counted at two speeds (say 75 or 150) gets the one nearer 120 BPM. Confidence is how alike the music is
    to itself one beat on (1: a metronome, about 0: noise or speech). (0.0, 0.0) when it cannot say.
    """
    env = np.asarray(env, dtype=np.float64).ravel()
    lo, hi = sorted((float(lo), float(hi)))
    fps = float(fps)
    if fps <= 0 or lo <= 0 or len(env) < 2:
        return 0.0, 0.0
    reach = int(np.ceil(4 * 60.0 * fps / lo)) + 2
    reach = min(reach, len(env) - 2)
    if reach < 60.0 * fps / hi:
        return 0.0, 0.0
    r = _autocorrelation(env[None, :], reach)[0]
    grid = _bpm_grid(lo, hi)
    strength = _comb(r[None, :], grid, fps)[0]
    best = int(np.argmax(strength * _preference(grid)))
    if not strength[best] > 0:
        return 0.0, 0.0
    bpm = _refine(r, fps, float(grid[best]))
    return float(np.clip(bpm, lo, hi)), float(np.clip(strength[best], 0.0, 1.0))


def track(y: np.ndarray, sr: int, bpm: float | None = None, tightness: float = 100.0) -> dict:
    """Beat times of a piece of music, its tempo, how sure we are, and the first beat of every bar.

    Returns {"bpm", "beats" (seconds), "confidence" (0..1), "downbeats" (seconds)}. Takes mono or stereo
    ((samples, 2)) sound at any sample rate; `bpm` forces the tempo; `tightness` is how strictly beats keep
    to it. Weak beats at the very start and end (a silent lead-in, a fade) are left out, and inside steady
    music a beat the tracker let a drum fill pull off the grid is put back on it. Silence or sound too short
    to hold a few beats gives no beats. Beats sit where each hit starts (librosa's sit 20-30 ms later), so a
    picture cut on a beat lands with the sound, never after it.
    """
    nothing = {"bpm": 0.0, "beats": [], "confidence": 0.0, "downbeats": []}
    y, sr = _mono(y), int(sr)
    if sr <= 0 or len(y) < 2 * sr or _peak_db(y) < QUIETEST_DB:
        return nothing
    hop = _hop(sr)
    fps = sr / hop
    full, low = _flux(y, sr, hop)
    if not full.any():
        return nothing
    if bpm is not None and bpm > 0:
        tempo = float(bpm)
        confidence = _strength_at(full, fps, tempo)
    else:
        tempo, confidence = estimate_tempo(full, fps)
    if tempo <= 0:
        return nothing
    period = 60.0 * fps / tempo
    env = _tame(full)
    env = env / float(env.std())
    if period < 2 or len(env) < 2 * period:
        return nothing
    score = _local_score(env, period)
    places = _trim(_best_row(score, period, float(tightness)), score)
    if len(places) < 2:
        return nothing
    beats = (places + _between(score, places)) / fps
    beats, trusted = _steady_grid(beats, _good_beats(env, places, period), places, period, 60.0 / tempo)
    downbeats = bars(list(beats), full, fps, low=low, trusted=trusted)
    return {"bpm": float(tempo), "beats": [float(b) for b in beats],
            "confidence": float(confidence), "downbeats": downbeats}


def bars(beats: list[float], env: np.ndarray, fps: float, per_bar: int = 4, *,
         low: np.ndarray | None = None, trusted: np.ndarray | None = None) -> list[float]:
    """The first beat of every bar: the one beat in `per_bar` that lands on the most new sound.

    `low` is an optional onset envelope of the bass alone (as `track` makes it): the kick drum and the bass
    usually fall on the first beat, while the snare (heard in every band) falls on the second and fourth, so
    the bass counts double. `trusted` optionally marks the beats to judge by (those inside steady music).
    Fewer beats than one bar give no downbeats.
    """
    beats = [float(b) for b in beats]
    per_bar = max(1, int(per_bar))
    if len(beats) < per_bar or fps <= 0:
        return []
    if per_bar == 1:
        return beats
    times = np.asarray(beats)
    use = np.ones(len(times), dtype=bool)
    if trusted is not None and int(np.count_nonzero(trusted)) >= 2 * per_bar:
        use = np.asarray(trusted, dtype=bool)
    phases = np.arange(len(times)) % per_bar
    score = np.zeros(per_bar)
    for cue, weight in ((env, 1.0), (low, KICK_WEIGHT)):
        if cue is None:
            continue
        at = _at_beats(np.asarray(cue, dtype=np.float64).ravel(), times, float(fps))
        usual = float(np.median(at[use]))
        if not usual > 0:
            continue
        at = np.minimum(at, 2.0 * usual)               # one gunshot on a beat must not decide the bar
        means = np.array([at[use & (phases == p)].mean() if np.any(use & (phases == p)) else 0.0
                          for p in range(per_bar)])
        if means.mean() > 0:
            score += weight * means / means.mean()
    first = int(np.argmax(score))
    return beats[first::per_bar]


def steady_music(y: np.ndarray, sr: int, min_seconds: float = 20.0) -> list[dict]:
    """Stretches of steady, beat-driven music in a whole soundtrack, best first.

    Each is {"start", "end" (seconds), "bpm", "steadiness" (0..1), "loudness_db" (dB below full scale),
    "beats", "downbeats"}. A window of a few seconds slides along the sound; where it repeats clearly at one
    tempo, and the next windows agree on that tempo, the music is steady. Speech, noise, silence and odd
    sound effects do not repeat like that, so they are left out. Stretches shorter than `min_seconds` are
    dropped; the rest are ranked by length, steadiness and loudness.
    """
    y, sr = _mono(y), int(sr)
    if sr <= 0 or len(y) < STEADY_WINDOW * sr:
        return []
    hop = _hop(sr)
    fps = sr / hop
    full, low = _flux(y, sr, hop)
    power = _hop_power(y, hop, len(full))
    if not full.any():
        return []
    starts, tempos, strengths = _windows(full, fps)
    stretches = []
    for run in _runs(tempos, strengths):
        stretches += _stretches(full, low, power, fps, starts, run, float(min_seconds))
    stretches = _settle(stretches, _tame(full), fps, float(min_seconds))
    if not stretches:
        return []
    loudest = max(s["loudness_db"] for s in stretches)
    ranked = sorted(stretches, key=lambda s: -(s["end"] - s["start"]) * s["steadiness"]
                    * 10.0 ** ((s["loudness_db"] - loudest) / 40.0))
    stretches = []
    for s in ranked:                                   # a stretch mostly inside a better one is the same music
        if all(min(s["end"], t["end"]) - max(s["start"], t["start"]) < 0.5 * (s["end"] - s["start"])
               for t in stretches):
            stretches.append(s)
    return stretches


# ---------------------------------------------------------------- listening

def _mono(y: np.ndarray) -> np.ndarray:
    """The sound as one row of float numbers: channels averaged, whole numbers scaled to -1..1."""
    y = np.asarray(y)
    if np.issubdtype(y.dtype, np.integer):
        y = y.astype(np.float32) / float(np.iinfo(y.dtype).max)
    elif y.dtype not in (np.float32, np.float64):
        y = y.astype(np.float32)
    if y.ndim == 2:                                   # (samples, channels) as soundfile reads it, or the other way
        axis = 1 if y.shape[0] >= y.shape[1] else 0
        y = y.mean(axis=axis, dtype=np.float64).astype(np.float32) if y.shape[axis] > 1 else y.reshape(-1)
    y = y.reshape(-1)
    if len(y) and not np.isfinite(y.sum(dtype=np.float64)):   # one bad sample would spoil every sum after it
        y = np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)
    return y


def _hop(sr: int) -> int:
    """Samples between two onset values at this sample rate."""
    return max(1, int(round(HOP_SECONDS * sr)))


def _peak_db(y: np.ndarray) -> float:
    """The loudest sample in dB below full scale (-inf for silence)."""
    if not len(y):
        return float("-inf")
    peak = float(max(abs(float(y.max())), abs(float(y.min()))))
    return 20.0 * np.log10(peak) if peak > 0 else float("-inf")


def _flux(y: np.ndarray, sr: int, hop: int) -> tuple[np.ndarray, np.ndarray]:
    """(all bands, bass bands) onset envelopes of one-channel sound, one value per hop, both scaled to spread 1."""
    count = 1 + len(y) // hop
    if sr <= 0 or len(y) < 2:
        return np.zeros(count if len(y) else 0), np.zeros(count if len(y) else 0)
    width = max(16, int(round(WINDOW_SECONDS * sr)))
    size = _quick_size(width)
    shape = np.hanning(width + 1)[:-1]
    shape = (shape / shape.sum()).astype(np.float32)
    bank, centres = _mel_bank(sr, size)
    floor = _band_floor(y, hop, width, size, shape, bank, count)
    lag = FLUX_LAG
    full = np.zeros(count)
    low = np.zeros(count)
    bass = centres < KICK_HZ
    if bass.sum() < 2:
        bass = np.arange(len(centres)) < 2
    previous = None
    for start in range(0, count, CHUNK):
        stop = min(count, start + CHUNK)
        level = np.log(_band_power(y, start, stop, hop, width, size, shape, bank) + floor)
        if previous is None:
            previous = np.repeat(level[:1], lag, axis=0)
        both = np.concatenate([previous, level])
        rise = np.maximum(both[lag:] - both[:-lag], 0.0)
        full[start:stop] = rise.mean(axis=1)
        low[start:stop] = rise[:, bass].mean(axis=1)
        previous = both[-lag:]
    fps = sr / hop
    return _clean(full, fps), _clean(low, fps)


def _clean(flux: np.ndarray, fps: float) -> np.ndarray:
    """Take away the flux's local average (so a steady roar does not count), keep only rises, scale to spread 1.

    No shift is needed: measured on clicks and drums, the onsets come out within 5 ms of where the hits start.
    """
    width = max(1, int(round(LOCAL_MEAN_SECONDS * fps)) | 1)
    if len(flux) > width:
        total = np.concatenate([[0.0], np.cumsum(flux)])
        half = width // 2
        lo = np.clip(np.arange(len(flux)) - half, 0, len(flux))
        hi = np.clip(np.arange(len(flux)) + half + 1, 0, len(flux))
        flux = flux - (total[hi] - total[lo]) / (hi - lo)
    env = np.maximum(flux, 0.0)
    spread = float(env.std())
    if not np.isfinite(spread) or spread <= 1e-12:
        return np.zeros(len(env))
    return env / spread


def _frames(y: np.ndarray, start: int, stop: int, hop: int, width: int) -> np.ndarray:
    """Looks number start..stop-1, each `width` samples centred on look * hop (zeros beyond the ends)."""
    first = start * hop - width // 2
    last = (stop - 1) * hop - width // 2 + width
    piece = y[max(0, first):max(0, min(len(y), last))]
    if first < 0 or last > len(y):
        piece = np.concatenate([np.zeros(max(0, -first), y.dtype), piece,
                                np.zeros(max(0, last - max(first, len(y))), y.dtype)])
        piece = piece[:last - first]
    return np.lib.stride_tricks.sliding_window_view(piece, width)[::hop][:stop - start]


def _band_power(y: np.ndarray, start: int, stop: int, hop: int, width: int, size: int,
                shape: np.ndarray, bank: np.ndarray) -> np.ndarray:
    """Power in each mel band for looks start..stop-1: one row per look."""
    looks = _frames(y, start, stop, hop, width) * shape
    spectrum = np.fft.rfft(looks, n=size, axis=1)[:, :bank.shape[0]]
    power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32)
    return (power @ bank).astype(np.float64)


def _band_floor(y: np.ndarray, hop: int, width: int, size: int, shape: np.ndarray, bank: np.ndarray,
                count: int) -> np.ndarray:
    """The level in each band below which sound counts as silence: RANGE_DB under the band's average.

    The average comes from a sample of about 2000 looks spread over the whole sound, so it costs little.
    """
    picks = np.unique(np.linspace(0, count - 1, min(count, 2000)).astype(np.int64))
    where = picks[:, None] * hop - width // 2 + np.arange(width)[None, :]
    inside = (where >= 0) & (where < len(y))
    looks = np.where(inside, y[np.clip(where, 0, len(y) - 1)], 0.0).astype(np.float32) * shape
    spectrum = np.fft.rfft(looks, n=size, axis=1)[:, :bank.shape[0]]
    mean = ((spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float32) @ bank).astype(np.float64).mean(axis=0)
    tiny = 10.0 ** (2 * QUIETEST_DB / 10.0) * bank.sum(axis=0) * float((shape ** 2).sum())
    return np.maximum(mean * 10.0 ** (-RANGE_DB / 10.0), tiny) + 1e-30


def _hop_power(y: np.ndarray, hop: int, count: int) -> np.ndarray:
    """Mean square of the sound in each hop (for loudness), one value per onset value."""
    n = len(y) // hop
    power = np.zeros(count)
    for start in range(0, n, CHUNK):
        stop = min(n, start + CHUNK)
        block = y[start * hop:stop * hop].reshape(stop - start, hop).astype(np.float64)
        power[start:stop] = np.einsum("ij,ij->i", block, block) / hop
    if n < count and len(y) > n * hop:
        tail = y[n * hop:].astype(np.float64)
        power[n] = float(np.dot(tail, tail)) / len(tail)
    return power


def _quick_size(n: int) -> int:
    """The next size from n up that the Fourier transform is quick at (only 2s, 3s and 5s multiplied)."""
    while True:
        m = n
        for p in (2, 3, 5):
            while m % p == 0:
                m //= p
        if m == 1:
            return n
        n += 1


def _mel_bank(sr: int, size: int) -> tuple[np.ndarray, np.ndarray]:
    """Weights that add the fine pitch steps of a transform of `size` into BANDS mel bands, and band centres."""
    def mel(hz):
        return 2595.0 * np.log10(1.0 + np.asarray(hz, dtype=np.float64) / 700.0)

    top = min(HIGHEST_HZ, 0.47 * sr)
    bottom = min(LOWEST_HZ, 0.25 * top)
    edges = 700.0 * (10.0 ** (np.linspace(mel(bottom), mel(top), BANDS + 2) / 2595.0) - 1.0)
    used = min(size // 2 + 1, int(np.ceil(edges[-1] * size / sr)) + 2)
    hz = np.arange(used) * (sr / size)
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.clip(np.minimum((hz - lo) / (mid - lo), (hi - hz) / (hi - mid)), 0.0, 1.0).T
    empty = ~bank.any(axis=0)                          # a band narrower than one pitch step: take the nearest
    bank[np.minimum(used - 1, np.round(edges[1:-1][empty] * size / sr).astype(int)), np.flatnonzero(empty)] = 1.0
    return bank.astype(np.float32), edges[1:-1]


# ---------------------------------------------------------------- tempo

def _tame(env: np.ndarray) -> np.ndarray:
    """The envelope (each row of it) with lone huge onsets cut down to a little above its usual strong ones.

    One gunshot, or sound starting after dead silence, can rise ten times higher than any drum hit; left as it
    is, it would outweigh all the beats around it when looking for repeats or placing beats.
    """
    env = np.asarray(env, dtype=np.float64)
    if env.shape[-1] < 20:
        return env
    rank = int(0.99 * (env.shape[-1] - 1))
    ceiling = TAME * np.partition(env, rank, axis=-1)[..., rank:rank + 1]
    return np.minimum(env, np.where(ceiling > 0, ceiling, np.inf))


def _autocorrelation(env: np.ndarray, reach: int) -> np.ndarray:
    """Likeness of each row to itself moved on by 0..reach steps, 1.0 at no move.

    The mean is taken away first, and each gap is scaled up for the fewer values it has to compare.
    """
    n = env.shape[1]
    x = _tame(env)
    x = x - x.mean(axis=1, keepdims=True)
    size = _quick_size(n + reach + 1)
    spectrum = np.fft.rfft(x, n=size, axis=1)
    r = np.fft.irfft(spectrum.real ** 2 + spectrum.imag ** 2, n=size, axis=1)[:, :reach + 1]
    r *= n / (n - np.arange(reach + 1))
    zero = r[:, :1]
    with np.errstate(invalid="ignore", divide="ignore"):
        r = np.where(zero > 1e-12, r / np.where(zero > 1e-12, zero, 1.0), 0.0)
    return r


def _bpm_grid(lo: float, hi: float) -> np.ndarray:
    """Tempos from lo to hi, 0.25% apart."""
    count = max(2, int(np.ceil(np.log(hi / lo) / np.log(1.0025))) + 1)
    return lo * (hi / lo) ** np.linspace(0.0, 1.0, count)


def _preference(grid: np.ndarray) -> np.ndarray:
    """The gentle lean towards 120 BPM: 1 there, falling off by octaves."""
    return np.exp(-0.5 * (np.log2(grid / FAVOURITE_BPM) / FAVOURITE_WIDTH) ** 2)


def _comb(r: np.ndarray, grid: np.ndarray, fps: float) -> np.ndarray:
    """How strongly each row of autocorrelation repeats at each tempo: one, two, three and four beats on.

    Rows are windows (or one whole piece); the answer has one column per tempo in `grid`.
    """
    reach = r.shape[1] - 1
    period = 60.0 * fps / grid
    total = np.zeros((r.shape[0], len(grid)))
    weights = np.zeros(len(grid))
    for times, weight in ((1, 1.0), (2, 0.5), (3, 1.0 / 3.0), (4, 0.25)):
        gap = period * times
        ok = gap <= reach
        if not ok.any():
            continue
        at = np.clip(gap, 0, reach)
        left = np.floor(at).astype(int)
        right = np.minimum(left + 1, reach)
        part = at - left
        value = r[:, left] * (1 - part) + r[:, right] * part
        total += np.where(ok, weight * value, 0.0)
        weights += np.where(ok, weight, 0.0)
    return total / np.maximum(weights, 1e-12)


def _refine(r: np.ndarray, fps: float, bpm: float) -> float:
    """The tempo more exactly than the grid it was found on: the tops of the repeats one to four beats on,
    each found between steps, give the beat length (a straight line through them and zero)."""
    period = 60.0 * fps / bpm
    reach = len(r) - 1
    lags, counts, weights = [], [], []
    for times in (1, 2, 3, 4):
        centre = period * times
        side = max(1, int(np.ceil(0.03 * centre)))
        lo, hi = int(np.floor(centre)) - side, int(np.ceil(centre)) + side
        if lo < 1 or hi + 1 > reach:
            break
        k = lo + int(np.argmax(r[lo:hi + 1]))
        a, b, c = r[k - 1], r[k], r[k + 1]
        bend = a - 2 * b + c
        if not (b > 0 and bend < 0 and lo < k < hi):
            continue                                   # no clear top inside the search: leave this one out
        lags.append(k + 0.5 * (a - c) / bend)
        counts.append(times)
        weights.append(b)
    if not lags:
        return bpm
    lags, counts, weights = np.array(lags), np.array(counts, dtype=float), np.array(weights)
    found = float((weights * lags * counts).sum() / (weights * counts * counts).sum())
    return 60.0 * fps / found if abs(found / period - 1.0) < 0.03 else bpm


def _strength_at(env: np.ndarray, fps: float, bpm: float) -> float:
    """How alike the envelope is to itself one beat (and two to four beats) on, at a given tempo."""
    reach = min(len(env) - 2, int(np.ceil(4 * 60.0 * fps / bpm)) + 2)
    if reach < 60.0 * fps / bpm:
        return 0.0
    r = _autocorrelation(np.asarray(env, dtype=np.float64)[None, :], reach)
    return float(np.clip(_comb(r, np.array([float(bpm)]), fps)[0, 0], 0.0, 1.0))


# ---------------------------------------------------------------- beats

def _steady_grid(beats: np.ndarray, good: np.ndarray, places: np.ndarray, period: float,
                 seconds: float) -> tuple[np.ndarray, np.ndarray]:
    """(beats, trusted): inside each run of steady music, beats the tracker wandered off after a fill are put
    back on the grid between the good beats either side; beats outside steady music are left as found.
    `trusted` marks the beats that are inside steady music."""
    out: list[float] = []
    trusted: list[bool] = []
    done = 0
    for i, j in _good_runs(good, places, period):
        if j - i < 3:
            continue
        out += list(beats[done:i])
        trusted += [False] * (i - done)
        even = _even_gaps(beats[i:j + 1], good[i:j + 1], seconds)
        out += list(even)
        trusted += [True] * len(even)
        done = j + 1
    out += list(beats[done:])
    trusted += [False] * (len(beats) - done)
    return np.asarray(out, dtype=np.float64), np.asarray(trusted, dtype=bool)


def _local_score(env: np.ndarray, period: float) -> np.ndarray:
    """The envelope blurred very slightly (a 32nd of a beat), so a hit split over two values counts once."""
    reach = max(1, int(round(period)))
    bell = np.exp(-0.5 * (np.arange(-reach, reach + 1) * 32.0 / period) ** 2)
    return np.convolve(env, bell, mode="same")


def _best_row(score: np.ndarray, period: float, tightness: float) -> np.ndarray:
    """The row of places, about `period` apart, that collects the most onset strength (dynamic programming).

    The beat before place i lies between half and two periods earlier; straying from one period costs
    `tightness` times the square of the log of the ratio. Places less than half a period apart cannot depend
    on each other, so they are worked out together in one step.
    """
    n = len(score)
    near = max(1, int(round(period / 2)))
    far = max(near + 1, int(round(2 * period)))
    gaps = np.arange(near, far + 1)
    cost = -tightness * np.log(gaps / period) ** 2
    total = np.zeros(n)
    link = np.full(n, -1, dtype=np.int64)
    strong = np.flatnonzero(score >= 0.01 * float(score.max()))
    first = int(strong[0]) if len(strong) else n
    for start in range(0, n, near):
        here = np.arange(start, min(n, start + near))
        before = here[:, None] - gaps[None, :]
        options = np.where(before >= 0, total[np.maximum(before, 0)] + cost, -np.inf)
        pick = np.argmax(options, axis=1)
        best = options[np.arange(len(here)), pick]
        found = np.isfinite(best)
        follow = found & (best > 0) & (here >= first)   # otherwise a row starting here does better
        total[here] = score[here] + np.where(follow, best, 0.0)
        link[here] = np.where(follow, before[np.arange(len(here)), pick], -1)
    place = _last_beat(total)
    row = []
    while place >= 0:
        row.append(place)
        place = int(link[place])
    return np.array(row[::-1], dtype=np.int64)


def _last_beat(total: np.ndarray) -> int:
    """Where the best row ends: the last clear peak of the running total."""
    if len(total) < 3:
        return int(np.argmax(total)) if len(total) else -1
    peaks = np.flatnonzero((total[1:-1] > total[:-2]) & (total[1:-1] >= total[2:])) + 1
    if not len(peaks):
        return int(np.argmax(total))
    good = peaks[2 * total[peaks] > np.median(total[peaks])]
    return int(good[-1]) if len(good) else int(peaks[-1])


def _trim(places: np.ndarray, score: np.ndarray) -> np.ndarray:
    """Drop beats at the very start and end that fall on next to no sound (a silent lead-in, a fade)."""
    if len(places) < 3:
        return places
    bell = np.hanning(7)[1:-1]
    strength = np.convolve(score[places], bell / bell.sum(), mode="same")
    keep = np.flatnonzero(strength > 0.5 * np.sqrt(np.mean(strength ** 2)))
    return places[keep[0]:keep[-1] + 1] if len(keep) else places[:0]


def _between(score: np.ndarray, places: np.ndarray) -> np.ndarray:
    """A finer position for each beat (-0.5 to 0.5 of a step), from the shape of the peak it sits on."""
    inner = np.clip(places, 1, len(score) - 2)
    before, here, after = score[inner - 1], score[inner], score[inner + 1]
    bend = before - 2.0 * here + after
    peak = (inner == places) & (here >= before) & (here >= after) & (bend < 0)
    shift = np.zeros(len(places))
    shift[peak] = np.clip(0.5 * (before[peak] - after[peak]) / bend[peak], -0.5, 0.5)
    return shift


def _bpm_of(beats: np.ndarray, guess: float) -> float:
    """The tempo the beats actually keep: a straight line through beat number against time."""
    beats = np.asarray(beats, dtype=np.float64)
    if len(beats) < 4:
        return float(guess)
    gaps = np.diff(beats)
    usual = float(np.median(gaps))
    count = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(gaps / usual)))])
    slope = np.polyfit(count, beats, 1)[0]
    return float(60.0 / slope) if slope > 0 else float(guess)


def _at_beats(env: np.ndarray, beats: np.ndarray, fps: float) -> np.ndarray:
    """The strongest onset value within 30 ms of each beat."""
    reach = max(1, int(round(0.03 * fps)))
    centre = np.round(beats * fps).astype(int)
    offsets = np.arange(-reach, reach + 1)
    places = np.clip(centre[:, None] + offsets[None, :], 0, max(0, len(env) - 1))
    return env[places].max(axis=1) if len(env) else np.zeros(len(beats))


# ---------------------------------------------------------------- finding music in a film

def _windows(env: np.ndarray, fps: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """For each window of STEADY_WINDOW seconds, STEADY_STEP apart: its start (s), best tempo, and strength."""
    width = int(round(STEADY_WINDOW * fps))
    step = max(1, int(round(STEADY_STEP * fps)))
    if len(env) < width:
        return np.zeros(0), np.zeros(0), np.zeros(0)
    grid = _bpm_grid(60.0, 200.0)
    lean = _preference(grid)
    reach = min(width - 2, int(np.ceil(4 * 60.0 * fps / 60.0)) + 2)
    views = np.lib.stride_tricks.sliding_window_view(env, width)[::step]
    tempos = np.zeros(len(views))
    strengths = np.zeros(len(views))
    for start in range(0, len(views), 256):
        block = views[start:start + 256]
        comb = _comb(_autocorrelation(block, reach), grid, fps)
        best = np.argmax(comb * lean, axis=1)
        tempos[start:start + len(block)] = grid[best]
        strengths[start:start + len(block)] = np.clip(comb[np.arange(len(block)), best], 0.0, 1.0)
    return np.arange(len(views)) * step / fps, tempos, strengths


def _same(a: float, b: float) -> float | None:
    """`a` moved by an octave if need be to match tempo `b` within SAME_TEMPO, or None if it does not match."""
    for factor in (1.0, 2.0, 0.5):
        if abs(np.log(a * factor / b)) <= np.log(1.0 + SAME_TEMPO):
            return a * factor
    return None


def _runs(tempos: np.ndarray, strengths: np.ndarray) -> list[tuple[int, int, float]]:
    """(first, last window, tempo) of each run of windows that repeat at one tempo.

    A run starts at a window that repeats clearly (STEADY_SEED) and carries on through windows that repeat
    at least a little (STEADY_KEEP) at the same tempo; up to GAP_WINDOWS windows in a row may disagree.
    """
    runs: list[tuple[int, int, float]] = []
    n = len(tempos)
    i = 0
    while i < n:
        if strengths[i] < STEADY_SEED:
            i += 1
            continue
        members = [float(tempos[i])]
        first = last = i
        j = i + 1
        while j < n and j - last <= GAP_WINDOWS + 1:
            if strengths[j] >= STEADY_KEEP:
                folded = _same(float(tempos[j]), float(np.median(members)))
                if folded is not None:
                    members.append(folded)
                    last = j
            j += 1
        tempo = float(np.median(members))
        floor = runs[-1][1] + 1 if runs else 0
        j = first - 1
        while j >= floor and first - j <= GAP_WINDOWS + 1:   # weaker windows just before, at the same tempo
            if strengths[j] >= STEADY_KEEP and _same(float(tempos[j]), tempo) is not None:
                first = j
            j -= 1
        runs.append((first, last, tempo))
        i = last + 1
    return runs


def _stretches(full: np.ndarray, low: np.ndarray, power: np.ndarray, fps: float, starts: np.ndarray,
               run: tuple[int, int, float], min_seconds: float) -> list[dict]:
    """The music inside one run of windows, cut to the beats that are really there (none if too short)."""
    first, last, window_tempo = run
    if (last - first) * STEADY_STEP + STEADY_WINDOW < min_seconds:
        return []
    a = max(0, int(round((starts[first] - 1.0) * fps)))
    b = min(len(full), int(round((starts[last] + STEADY_WINDOW + 1.0) * fps)))
    env = full[a:b]
    tempo, _ = estimate_tempo(env, fps, 60.0, 200.0)
    if tempo <= 0 or _same(tempo, window_tempo) is None:
        tempo, _ = estimate_tempo(env, fps, window_tempo / 1.03, window_tempo * 1.03)
        tempo = tempo if tempo > 0 else window_tempo
    period = 60.0 * fps / tempo
    env = _tame(env)
    spread = float(env.std())
    if not spread > 0:
        return []
    score = _local_score(env / spread, period)
    places = _best_row(score, period, STEADY_TIGHTNESS)
    if len(places) < 4:
        return []
    good = _good_beats(env / spread, places, period)
    found = []
    for i, j in _good_runs(good, places, period):
        row = places[i:j + 1]
        beats = _even_gaps((row + _between(score, row) + a) / fps, good[i:j + 1], 60.0 / tempo)
        start, end = float(beats[0]), min(float(beats[-1] + 60.0 / tempo), len(full) / fps)
        if end - start < min_seconds:
            continue
        lo, hi = int(round(start * fps)), int(round(end * fps))
        bpm = _bpm_of(beats, tempo)
        found.append({"start": start, "end": end, "bpm": bpm,
                      "steadiness": _strength_at(full[lo:hi], fps, bpm),
                      "loudness_db": float(10.0 * np.log10(max(float(power[lo:max(hi, lo + 1)].mean()), 1e-12))),
                      "beats": [float(t) for t in beats], "downbeats": bars(list(beats), full, fps, low=low)})
    return found


def _settle(stretches: list[dict], env: np.ndarray, fps: float, min_seconds: float) -> list[dict]:
    """Where two stretches overlap (one piece of music running into the next), give the overlap to the one
    whose beats land on more sound, take those beats off the other, and drop it if it is now too short."""
    stretches = sorted(stretches, key=lambda s: s["start"])
    for _ in range(len(stretches)):
        changed = False
        for a, b in zip(stretches[:-1], stretches[1:]):
            if not a["beats"] or not b["beats"] or a["end"] <= b["start"]:
                continue
            lo, hi = b["start"], a["end"]
            in_a = [t for t in a["beats"] if lo - 0.05 <= t <= hi]
            in_b = [t for t in b["beats"] if lo - 0.05 <= t <= hi]
            score_a = float(_at_beats(env, np.array(in_a), fps).mean()) if in_a else 0.0
            score_b = float(_at_beats(env, np.array(in_b), fps).mean()) if in_b else 0.0
            if score_a >= score_b:
                cut = a["beats"][-1] + 0.25 * 60.0 / b["bpm"]
                _keep(b, lambda t, cut=cut: t > cut, b["end"])
            else:
                cut = b["start"]
                _keep(a, lambda t, cut=cut: t < cut - 0.05, cut)
            changed = True
        stretches = [s for s in stretches if s["beats"] and s["end"] - s["start"] >= min_seconds]
        if not changed:
            break
    return stretches


def _keep(stretch: dict, wanted, end: float) -> None:
    """Keep only the beats (and downbeats) of a stretch that pass `wanted`; its start and end follow them."""
    stretch["beats"] = [t for t in stretch["beats"] if wanted(t)]
    stretch["downbeats"] = [t for t in stretch["downbeats"] if wanted(t)]
    if stretch["beats"]:
        stretch["start"] = stretch["beats"][0]
        stretch["end"] = min(end, stretch["beats"][-1] + 60.0 / stretch["bpm"])


def _good_beats(env: np.ndarray, places: np.ndarray, period: float) -> np.ndarray:
    """Which beats really belong to steady music.

    Three tests, each judged over the beat and its two neighbours on either side: the sound around the beat
    repeats one and two beats on (music, not speech or noise); the beat sits on the strongest moment of its
    beat-long stretch, on average (the grid has not slipped off the music, say after an edit in the score);
    and it keeps to the tempo (a beat tracker will happily follow noise, speech or the next piece of music).
    """
    half = max(1, int(round(period / 2)))
    bell = np.exp(-0.5 * (np.arange(-4, 5) / 1.5) ** 2)
    soft = np.convolve(env, bell / bell.sum(), mode="same")
    where = places[:, None] + np.arange(-half, half)[None, :]
    inside = (where >= 0) & (where < len(soft))
    pieces = np.where(inside, soft[np.clip(where, 0, len(soft) - 1)], 0.0)
    profile = _around(pieces)                                           # the usual shape around each beat
    reach = max(1, int(round(ON_BEAT * period)))
    on_beat = profile[:, half - reach:half + reach + 1].max(axis=1) >= ON_BEAT_SHARE * profile.max(axis=1)
    pieces = pieces - pieces.mean(axis=1, keepdims=True)
    size = np.sqrt((pieces ** 2).sum(axis=1))
    unit = pieces / np.where(size > 1e-12, size, 1.0)[:, None]
    alike = np.zeros(len(places))
    count = np.zeros(len(places))
    for d in (1, 2):
        if len(places) > d:
            pair = (unit[d:] * unit[:-d]).sum(axis=1)
            alike[d:] += pair
            alike[:-d] += pair
            count[d:] += 1
            count[:-d] += 1
    alike = _around(alike / np.maximum(count, 1))
    gaps = np.diff(places) / period
    even = np.abs(gaps - 1.0) <= BEAT_TOLERANCE
    kept = np.zeros(len(places), dtype=bool)
    kept[1:] |= even
    kept[:-1] |= even
    return kept & on_beat & (alike >= SUPPORT_MIN)


def _around(values: np.ndarray) -> np.ndarray:
    """Each beat's value (or row of values) averaged with its two neighbours on either side, nearer ones
    counting more; beats at the ends average what neighbours they have."""
    values = np.asarray(values, dtype=np.float64)
    total = np.zeros_like(values)
    weight = np.zeros(len(values))
    for offset, w in zip(range(-2, 3), np.hanning(7)[1:-1]):
        lo, hi = max(0, -offset), min(len(values), len(values) - offset)
        if lo < hi:
            total[lo:hi] += w * values[lo + offset:hi + offset]
            weight[lo:hi] += w
    return total / np.maximum(weight, 1e-12).reshape((-1,) + (1,) * (values.ndim - 1))


def _even_gaps(beats: np.ndarray, good: np.ndarray, period: float) -> np.ndarray:
    """Beats with each stretch of doubtful ones (a drum fill the tracker wandered after) replaced by evenly
    spaced beats between the good beats on either side, so the grid inside steady music stays steady."""
    keep = np.flatnonzero(good)
    if len(keep) < 2:
        return beats
    out = [beats[keep[0]]]
    for i, j in zip(keep[:-1], keep[1:]):
        if j - i > 1 or abs(beats[j] - beats[i] - period) > BEAT_TOLERANCE * period:
            count = max(1, int(round((beats[j] - beats[i]) / period)))
            out += list(beats[i] + (beats[j] - beats[i]) * np.arange(1, count) / count)
        out.append(beats[j])
    return np.asarray(out)


def _good_runs(good: np.ndarray, places: np.ndarray, period: float) -> list[tuple[int, int]]:
    """(first, last) beat numbers of each run of good beats.

    Up to GAP_BEATS doubtful beats in a row may pass, as long as the good beats on either side are still a
    whole number of beats apart (the music carried on in time through the fill, rather than starting again).
    """
    runs: list[tuple[int, int]] = []
    keep = np.flatnonzero(good)
    if not len(keep):
        return runs
    first = prev = int(keep[0])
    for p in keep[1:]:
        p = int(p)
        beats = (places[p] - places[prev]) / period
        if p - prev > GAP_BEATS + 1 or abs(beats - round(beats)) > 2 * BEAT_TOLERANCE:
            runs.append((first, prev))
            first = p
        prev = p
    runs.append((first, prev))
    return runs


# ---------------------------------------------------------------- older names

def track_beats(y: np.ndarray, sr: int, bpm_range: tuple[float, float] = (70.0, 180.0)) -> tuple[float, np.ndarray]:
    """(beats a minute, beat times as an array): `track` for callers that only want those two, with the
    tempo moved by octaves into `bpm_range` if it fell outside (the beats are then tracked at that tempo)."""
    found = track(y, sr)
    low, high = sorted(float(b) for b in bpm_range)
    bpm = float(found["bpm"])
    if bpm > 0 and low > 0 and not low <= bpm <= high:
        while bpm < low:
            bpm *= 2.0
        while bpm > high:
            bpm /= 2.0
        if low <= bpm <= high:
            found = track(y, sr, bpm=bpm)
    return float(found["bpm"]), np.asarray(found["beats"], dtype=np.float64)


def steadiness(beats: np.ndarray) -> float:
    """1.0 for perfectly even beats, falling towards 0 as the gaps between beats vary."""
    gaps = np.diff(np.asarray(beats, dtype=np.float64).ravel())
    if len(gaps) < 2:
        return 0.0
    middle = float(np.median(gaps))
    if not np.isfinite(middle) or middle <= 0:
        return 0.0
    wobble = float(np.sqrt(np.mean((gaps - middle) ** 2))) / middle
    return float(1.0 / (1.0 + 10.0 * wobble))
