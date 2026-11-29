"""Writes sync_sample.txt: a made-up sync in the watch's packet formats (no real health data).

    python tests/fixtures/make_sync_sample.py

Times are in UTC-5 (tests open the database with that zone). The night's last snapshot revises
an earlier one (two light stages merged into one), as the real watch does.
"""
import math
import struct
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=-5))
OUT = Path(__file__).with_name("sync_sample.txt")
SINCE = 1795737608


def t(d, h, m=0, s=0):
    return int(datetime(2026, 11, d, h, m, s, tzinfo=TZ).timestamp())


def line(name, payload: bytes) -> str:
    return f"2026-11-26 19:00:00,000 watch DEBUG rx {name} {payload.hex()}"


def activity():
    recs = [(t(25, 23, 59, 55), 2222, 1500, (5 << 16) | 210)]   # the stale end-of-day record
    steps = 0
    for h in range(1, 19):
        steps += [0, 0, 0, 0, 0, 0, 40, 380, 520, 150, 90, 260, 610, 140, 120, 300, 700, 410][h - 1]
        recs.append((t(26, h), steps, steps * 7 // 10, (h // 6 << 16) | (h * 9)))
    recs.append((t(26, 18, 47, 12), steps + 85, (steps + 85) * 7 // 10, (3 << 16) | 170))
    return [struct.pack("<Iiii", *r) + bytes(16) for r in recs]


def pairs(start, n, every, f):
    return b"".join(struct.pack("<Ii", start + i * every, f(i)) for i in range(n))


# (stage, minutes) for the whole night; stage 1 deep, 2 light, 3 REM, 4 awake.
NIGHT = [(2, 20), (1, 45), (2, 30), (3, 20), (2, 25), (1, 30), (2, 35), (3, 25), (4, 5), (2, 30),
         (1, 15), (2, 25), (3, 30), (2, 20), (4, 5), (2, 25), (3, 20), (2, 15), (1, 10), (4, 5)]
START = t(25, 23, 20)


def stages(n, split_last_light=False):
    out, ts = [], START
    for i, (st, mins) in enumerate(NIGHT[:n]):
        if split_last_light and i == n - 1 and st == 2:       # older view: one light block in two
            out += [(ts, mins * 40, 2), (ts + mins * 40, mins * 20, 2)]
        else:
            out.append((ts, mins * 60, st))
        ts += mins * 60
    return out


def sleep(stg):
    wake = stg[-1][0] + stg[-1][1]
    body = b"".join(struct.pack("<Ihh", *s) for s in stg)
    return struct.pack("<II", START, wake) + bytes(range(10)) + body


def main():
    lines = [line("ACTIVITY_FETCH_ACK_1", b"\x01"),
             line("ACTIVITY_FETCH_ACK_2", struct.pack("<II", SINCE, 77)),
             line("BATTERY", b"\x4b\x00"), line("MUSIC_INFO_ACK", b"\x01")]
    lines += [line("ACTIVITY_DATA", p) for p in activity()]
    lines.append(line("HEART_RATE_MANUAL_AUTO",
                      pairs(t(26, 8), 120, 300, lambda i: round(80 + 25 * math.sin(i / 9)))))
    lines.append(line("HEART_RATE_RESTING", struct.pack("<IB", t(26, 7), 58)))
    lines.append(line("SPO2", pairs(t(26, 1), 32, 1800, lambda i: 94 + i % 5)))
    lines.append(line("STRESS", pairs(t(26, 9), 22, 1800, lambda i: 30 + i % 11)))
    for stg in (stages(1), stages(10, split_last_light=True), stages(14), stages(20)):
        lines.append(line("SLEEP_DATA", sleep(stg)))
    lines += [line("0155/0001", bytes(16)), line("ffff/a0c1", bytes(17))]
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
