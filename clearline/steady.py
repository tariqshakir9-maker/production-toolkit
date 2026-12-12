"""Steady detail: each frame is made from the frames beside it too.

A model that enlarges one picture at a time guesses the fine detail of every frame afresh, so in a
moving clip that detail shimmers a little from frame to frame (and whatever the compression left in
each frame shimmers with it). Here every finished frame of the model is joined with its two
neighbours: the neighbours are moved onto it (the motion between the frames is measured), and
wherever a neighbour then shows the same thing, the three are averaged. Where it does not (something
came into view, a cut, motion that could not be followed) that neighbour is left out at that spot, so
nothing ghosts.

Measured on film with a known answer (2x from H.264, people, street, foliage, action, 2026-12-12):
closer to the real picture in every scene (0.3 dB on lightly compressed clips) and about a fifth to a
quarter less shimmer where the picture moves (half on a clean test pan). A refinement, not a
transformation. Heavier still-picture models were tried first and did not do this: they invent
detail instead.

Needs OpenCV (`cv2`); `available()` says whether it is there. All of it runs on the processor.
"""
from __future__ import annotations

import time

import numpy as np

TOLERANCE = 8.0        # how far (in 8-bit levels) a neighbour may differ and still count fully as "the same thing"
FLOW_WIDTH = 960       # the motion is measured on a copy no wider than this (finer does not help, and costs)
_SPEED: list[float] = []


def available() -> bool:
    try:
        import cv2  # noqa: F401
        return hasattr(cv2, "DISOpticalFlow_create")
    except Exception:  # noqa: BLE001
        return False


def version() -> str:
    try:
        import cv2
        return cv2.__version__
    except Exception:  # noqa: BLE001
        return ""


class Steady:
    """Feed the model's frames in order with `push`; it gives back the finished ones (one frame behind),
    and `flush` gives the last. Frames are 16-bit RGB arrays (height x width x 3), all the same size."""

    def __init__(self, tolerance: float = TOLERANCE):
        import cv2
        self.cv2 = cv2
        self.flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self.sigma2 = float(tolerance * 257.0) ** 2
        self.frames: list[np.ndarray] = []        # up to three: before, this one, after
        self.first_given = False                  # the oldest frame held has already been given back
        self.small: list[np.ndarray] = []         # their small grey copies, for measuring the motion
        self.grid: tuple[np.ndarray, np.ndarray] | None = None
        self.seconds = 0.0
        self.count = 0

    # -- the stream
    def push(self, frame: np.ndarray) -> list[np.ndarray]:
        frame = np.ascontiguousarray(frame, dtype=np.uint16)
        self.frames.append(frame)
        self.small.append(self._grey(frame))
        if len(self.frames) == 1:
            return []
        if len(self.frames) == 2:                 # the first frame has only the one after it
            out = self._join(0, [1])
            self.first_given = True
            return [out]
        out = self._join(1, [0, 2])
        del self.frames[0], self.small[0]
        return [out]

    def flush(self) -> list[np.ndarray]:
        out: list[np.ndarray] = []
        if len(self.frames) == 1:                 # a clip of one frame
            out = [self.frames[0]]
        elif len(self.frames) >= 2:               # the last frame has only the one before it
            out = [self._join(len(self.frames) - 1, [len(self.frames) - 2])]
        self.frames, self.small, self.first_given = [], [], False
        return out

    def held(self) -> list[np.ndarray]:
        """The frames taken in but not given back yet, as they came (for a caller that has to stop using
        this part way through a clip and must not lose a frame)."""
        return self.frames[1:] if self.first_given else list(self.frames)

    # -- one frame
    def _grey(self, frame: np.ndarray) -> np.ndarray:
        cv2 = self.cv2
        h, w = frame.shape[:2]
        grey = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        if w > FLOW_WIDTH:
            grey = cv2.resize(grey, (FLOW_WIDTH, max(2, round(h * FLOW_WIDTH / w))), interpolation=cv2.INTER_AREA)
        return cv2.convertScaleAbs(grey, alpha=1 / 257.0)

    def _join(self, i: int, others: list[int]) -> np.ndarray:
        """Frame `i` joined with the frames `others` (all held). Every step is one of OpenCV's own
        whole-picture operations: the same sums in numpy took twice as long on a 4K frame."""
        cv2 = self.cv2
        t0 = time.perf_counter()
        base = self.frames[i]
        h, w = base.shape[:2]
        if self.grid is None or self.grid[0].shape != (h, w):
            self.grid = tuple(np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32)))
        acc = base.astype(np.float32)
        total = np.ones((h, w), np.float32)
        for j in others:
            flow = self.flow.calc(self.small[i], self.small[j], None)
            grow = 1.0
            if flow.shape[:2] != (h, w):          # measured on the small copy: bring it up to the frame
                grow = w / flow.shape[1]
                flow = cv2.resize(flow, (w, h), interpolation=cv2.INTER_LINEAR)
            dx, dy = cv2.split(flow)
            moved = cv2.remap(self.frames[j], cv2.addWeighted(self.grid[0], 1.0, dx, grow, 0.0),
                              cv2.addWeighted(self.grid[1], 1.0, dy, grow, 0.0),
                              cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
            r, g, b = cv2.split(cv2.absdiff(moved, base))
            off = cv2.blur(cv2.max(cv2.max(r, g), b), (5, 5))
            weight = cv2.exp(cv2.multiply(off, off, scale=-1.0 / self.sigma2, dtype=cv2.CV_32F))
            cv2.add(acc, cv2.multiply(moved, cv2.merge([weight, weight, weight]), dtype=cv2.CV_32F), dst=acc)
            cv2.add(total, weight, dst=total)
        out = cv2.divide(acc, cv2.merge([total, total, total]), dtype=cv2.CV_16U)
        self.seconds += time.perf_counter() - t0
        self.count += 1
        return out


def speed() -> float:
    """Megapixels of small frames the processor steadies a second (timed once, on a small test)."""
    if not _SPEED:
        if not available():
            _SPEED.append(0.0)
        else:
            rng = np.random.default_rng(0)
            base = (rng.random((270, 480, 3)) * 65535).astype(np.uint16)
            s = Steady()
            t0 = time.perf_counter()
            for k in range(4):
                s.push(np.roll(base, k, axis=1))
            s.flush()
            _SPEED.append(4 * 480 * 270 / 1e6 / max(time.perf_counter() - t0, 1e-6))
    return _SPEED[0]


FLOW_SHARE = 0.64      # of the time for a small frame, the part that measures the motion (the rest joins the pixels)


def frame_seconds(width: int, height: int) -> float:
    """About how long one frame of this size takes on this processor. Measuring the motion costs by the
    size of the small copy, which stops growing at FLOW_WIDTH; joining the pixels costs by the frame.
    (Checked against timed frames from 960x540 to 3840x2160: within a tenth.)"""
    rate = speed()
    if rate <= 0:
        return 0.0
    whole = width * height / 1e6
    small = whole if width <= FLOW_WIDTH else FLOW_WIDTH * round(height * FLOW_WIDTH / width) / 1e6
    return (FLOW_SHARE * small + (1 - FLOW_SHARE) * whole) / rate
