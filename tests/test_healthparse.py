from collections import defaultdict
from pathlib import Path

from backend.healthparse import ParsedRows, parse, parse_log_lines
from backend.protocol import Cmd

FIXTURE = Path(__file__).parent / "fixtures" / "sync_sample.txt"   # made up by make_sync_sample.py


def _parse_all() -> dict[Cmd, list[ParsedRows]]:
    out: dict[Cmd, list[ParsedRows]] = defaultdict(list)
    for cmd, _c1, _c2, payload in parse_log_lines(FIXTURE.read_text().splitlines()):
        if cmd is not None:
            out[cmd].append(parse(cmd, payload))
    return out


def _rows(cmd: Cmd, field: str) -> list:
    return [r for p in _parse_all()[cmd] for r in getattr(p, field)]


def test_parse_log_lines_unknown_code():
    lines = [
        "2026-11-26 19:07:48,285 watch DEBUG rx 0155/0001 aabb",
        "2026-11-26 19:07:48,285 watch DEBUG rx SPO2 01",
        "garbage line",
    ]
    got = parse_log_lines(lines)
    assert got == [(None, 0x155, 1, b"\xaa\xbb"), (Cmd.SPO2, 0x55, 1, b"\x01")]


def test_activity():
    rows = _rows(Cmd.ACTIVITY_DATA, "activity")
    assert len(rows) == 20
    assert rows[0][1:] == (2222, 1500, (5 << 16) | 210)
    assert rows[-1][1] == 3805


def test_heart_rate():
    rows = _rows(Cmd.HEART_RATE_MANUAL_AUTO, "heart_rate")
    assert len(rows) == 120
    bpm = [r[1] for r in rows]
    assert (min(bpm), max(bpm)) == (55, 105)


def test_resting():
    rows = _rows(Cmd.HEART_RATE_RESTING, "resting_hr")
    assert rows == [(1795694400, 58)]   # 2026-11-26 07:00 UTC-5


def test_spo2_stress():
    spo2 = _rows(Cmd.SPO2, "spo2")
    stress = _rows(Cmd.STRESS, "stress")
    assert len(spo2) == 32 and all(94 <= r[1] <= 98 for r in spo2)
    assert len(stress) == 22 and all(30 <= r[1] <= 40 for r in stress)


def test_sleep():
    snaps = [p for p in _parse_all()[Cmd.SLEEP_DATA]]
    sessions = [s for p in snaps for s in p.sleep_sessions]
    assert len(sessions) == 4
    assert len({s[0] for s in sessions}) == 1
    last = snaps[-1]
    assert len(last.sleep_stages) == 20
    totals: dict[int, int] = defaultdict(int)
    for _start, _ts, dur, stage in last.sleep_stages:
        totals[stage] += dur
    assert dict(totals) == {1: 6000, 2: 13500, 3: 5700, 4: 900}


def test_short_payload_safe():
    r = parse(Cmd.HEART_RATE_MANUAL_AUTO, b"\x01\x02\x03")
    assert r == ParsedRows()
    assert parse(Cmd.BATTERY, b"\x01") == ParsedRows()
