import math

from backend.reps import CurlCounter, RepCounter, angle_between

G = 1000.0   # gravity in made-up units: the counter only uses directions


def arm(deg: float) -> tuple[float, float, float]:
    """Accelerometer reading with the forearm turned `deg` degrees from hanging straight."""
    r = math.radians(deg)
    return (G * math.sin(r), 0.0, -G * math.cos(r))


def curl_trace(reps=10, rep_s=2.5, top=130.0, hz=5.0, hold_s=1.0, noise=0.0, seed=1):
    """(t, x, y, z) samples: still for hold_s, then `reps` smooth curls, then still again."""
    import random
    rnd = random.Random(seed)
    out, t, dt = [], 0.0, 1 / hz
    def add(deg):
        nonlocal t
        x, y, z = arm(deg + rnd.uniform(-noise, noise))
        out.append((t, x, y, z)); t += dt
    for _ in range(int(hold_s * hz)):
        add(0)
    for _ in range(reps):
        n = max(2, round(rep_s * hz))
        for i in range(n):
            add(top * (1 - math.cos(2 * math.pi * i / n)) / 2)
    for _ in range(int(hold_s * hz) + 2):
        add(0)
    return out


def count(trace, **kw):
    c = CurlCounter(**kw)
    for s in trace:
        c.feed(*s)
    return c.reps


def test_angle_between():
    assert angle_between((0, 0, -1), (0, 0, -1)) == 0
    assert round(angle_between(arm(90), arm(0))) == 90
    assert round(angle_between(arm(130), arm(0))) == 130
    assert angle_between((0, 0, 0), (1, 0, 0)) == 0


def test_ten_normal_curls():
    assert count(curl_trace(10)) == 10


def test_slow_and_fast_curls():
    assert count(curl_trace(8, rep_s=4.0)) == 8
    assert count(curl_trace(8, rep_s=1.2)) == 8


def test_noisy_curls():
    assert count(curl_trace(12, noise=8.0)) == 12


def test_short_range_curls_still_count():
    assert count(curl_trace(6, top=100.0)) == 6


def test_standing_still_counts_nothing():
    assert count(curl_trace(0, hold_s=10, noise=5.0)) == 0


def test_hysteresis_rejects_jitter():
    rc = RepCounter(low=50, high=90, smooth=1)
    t = 0.0
    for v in [0, 85, 95, 89, 91, 88, 92]:     # crosses high, wobbles, never drops below low
        assert rc.feed(t, v) is False
        t += 0.2
    assert rc.reps == 0


def test_too_fast_is_not_a_rep():
    rc = RepCounter(smooth=1, min_rep_s=0.6)
    assert [rc.feed(t, v) for t, v in [(0, 0), (0.1, 120), (0.2, 0)]] == [False, False, False]
    assert rc.reps == 0


def test_half_reps_do_not_count():
    rc = RepCounter(low=50, high=90, smooth=1, calibrate=False)
    t = 0.0
    for v in [0, 60, 80, 60, 20, 70, 30] * 3:  # never past high
        rc.feed(t, v); t += 0.3
    assert rc.reps == 0


def test_calibration_after_first_rep():
    rc = RepCounter(smooth=1)
    for t, v in [(0, 0), (0.5, 60), (1.0, 120), (1.5, 60), (2.0, 10)]:
        rc.feed(t, v)
    assert rc.reps == 1
    assert round(rc.low) == 36 and round(rc.high) == 84
    assert rc.last_rep_s == 2.0


def test_reference_from_first_readings():
    c = CurlCounter(ref_samples=3)
    assert c.feed(0, *arm(0)) == (None, False)
    assert c.feed(0.2, *arm(0)) == (None, False)
    ang, rep = c.feed(0.4, *arm(0))
    assert ang == 0 and rep is False
    ang, _ = c.feed(0.6, *arm(45))
    assert round(ang) == 45


def replay(name):
    """Real sets logged from the watch: lines of `t x y z angle reps`."""
    from pathlib import Path
    c = CurlCounter()
    for line in (Path(__file__).parent / "fixtures" / "curls" / name).read_text().splitlines():
        if line and not line.startswith("#"):
            c.feed(*map(float, line.split()[:4]))
    return c.reps


def test_real_sets_steady_readings():
    assert replay("set1-steady.log") == 10
    assert replay("set2-steady.log") == 10


def test_real_set_patchy_readings_keeps_a_one_reading_peak():
    # The watch slowed to ~2.4 readings/s; one curl (at 18 s) peaked in a single 99 degree reading.
    assert replay("set3-patchy.log") == 11
