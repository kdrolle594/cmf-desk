"""Rep counting for dumbbell curls from the watch accelerometer. Pure logic, no I/O.

The signal is the forearm angle: how far the gravity direction, as the watch sees it, has turned
away from where it was with the arm straight at the start of the set. It needs no axis or wrist
setting. A curl swings it about 100 to 150 degrees, which a 5 Hz reading follows easily.
"""
from __future__ import annotations

import math
from collections import deque

Vec = tuple[float, float, float]


def angle_between(a: Vec, b: Vec) -> float:
    """Angle in degrees between two vectors (0 if either is zero)."""
    na = math.sqrt(sum(v * v for v in a))
    nb = math.sqrt(sum(v * v for v in b))
    if na == 0 or nb == 0:
        return 0.0
    cos = sum(x * y for x, y in zip(a, b)) / (na * nb)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


class RepCounter:
    """Counts full trips of an angle signal: start side -> far side -> back.

    Hysteresis: the signal has to pass `high` to reach the far side and drop below `low` to come
    back, so jitter around one line never counts. `smooth` averages that many readings; it is off
    (1) by default because the watch sometimes slows to ~2 readings a second, and then a curl can
    show as a single reading at the top, which an average would flatten below `high`. After the first rep the lines move to 30% and
    70% of the range that rep covered (if it covered at least `min_range`).
    """

    def __init__(self, low: float = 50.0, high: float = 90.0, min_rep_s: float = 0.6,
                 min_range: float = 40.0, smooth: int = 1, calibrate: bool = True):
        self.low, self.high = low, high
        self.min_rep_s = min_rep_s
        self.min_range = min_range
        self.calibrate = calibrate
        self._win: deque[float] = deque(maxlen=max(1, smooth))
        self.reps = 0
        self.last_rep_s: float | None = None
        self._far = False              # currently on the far side (arm curled)
        self._rep_start: float | None = None
        self._lo = math.inf            # range seen during the current rep
        self._hi = -math.inf
        self.value: float | None = None

    def feed(self, t: float, value: float) -> bool:
        """Add one reading at time `t` (seconds). True when it completes a rep."""
        self._win.append(value)
        v = sum(self._win) / len(self._win)
        self.value = v
        if self._rep_start is None:
            self._rep_start = t
        self._lo, self._hi = min(self._lo, v), max(self._hi, v)
        if not self._far:
            if v > self.high:
                self._far = True
            return False
        if v >= self.low:
            return False
        # back on the start side: one full trip
        self._far = False
        took = t - self._rep_start
        lo, hi = self._lo, self._hi
        self._rep_start, self._lo, self._hi = t, v, v
        if took < self.min_rep_s or hi - lo < self.min_range:
            return False
        self.reps += 1
        self.last_rep_s = took
        if self.calibrate and self.reps == 1:
            rng = hi - lo
            self.low, self.high = lo + 0.3 * rng, lo + 0.7 * rng
        return True


class CurlCounter:
    """Feeds raw accelerometer readings into a RepCounter. The first `ref_samples` readings
    (arm straight, still) set the reference gravity direction."""

    def __init__(self, ref_samples: int = 3, **counter_kw):
        self.ref_samples = ref_samples
        self._ref: list[Vec] = []
        self.ref: Vec | None = None
        self.counter = RepCounter(**counter_kw)

    @property
    def reps(self) -> int:
        return self.counter.reps

    def feed(self, t: float, x: float, y: float, z: float) -> tuple[float | None, bool]:
        """Returns (forearm angle or None while setting the reference, rep completed)."""
        if self.ref is None:
            self._ref.append((x, y, z))
            if len(self._ref) < self.ref_samples:
                return None, False
            n = len(self._ref)
            self.ref = tuple(sum(v[i] for v in self._ref) / n for i in range(3))
        ang = angle_between((x, y, z), self.ref)
        return ang, self.counter.feed(t, ang)
