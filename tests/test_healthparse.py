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
        "2026-11-26 19:07:48,285 watch DEBUG rx ffff/a0c1 aabb",
        "2026-11-26 19:07:48,285 watch DEBUG rx SPO2 01",
        "garbage line",
    ]
    got = parse_log_lines(lines)
    assert got == [(None, 0xFFFF, 0xA0C1, b"\xaa\xbb"), (Cmd.SPO2, 0x55, 1, b"\x01")]


def test_activity():
    rows = _rows(Cmd.ACTIVITY_DATA, "activity")
    assert len(rows) == 20
    # active kcal, exercise minutes, stand hours and total kcal are separate fields
    assert rows[0][1:] == (2222, 1500, 210, 5, 0, 0)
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


# Real packets from a CMF Watch 3 Pro (Nothing X's parsers give the layout).
ACT_REC = bytes.fromhex("10531a6b" "59180000" "f80f0000" "c800" "3200" "02" "b102" + "00" * 13)
WORKOUT = bytes.fromhex(
    "4cd91a6bd1e51a6b830c000001611c0001000f006e00000085008f010000000000000000b90c0000000003"
    "6100000000000000000000000ea1030000d0020000eb050000d0010000840300009b0f00006c0000004b00"
    "0000700000000000000000000000000000000000000000000000")
ACTIVE_DAY = bytes.fromhex("4be0186b30f20000204e0000204e0000f05500003c002c001700000000000000")


def test_activity_record_splits_kcal_exercise_stand_total():
    (r,) = parse(Cmd.ACTIVITY_DATA, ACT_REC).activity
    assert r[1:] == (6233, 4088, 200, 50, 2, 689)


def test_workout_summary_v3():
    (w,) = parse(Cmd.WORKOUT_SUMMARY_V3, WORKOUT).workouts
    assert w["end"] - w["start"] == 3205 and w["duration_s"] == 3203
    assert (w["sport"], w["avg_hr"], w["kcal"], w["load"], w["total_kcal"]) == (1, 97, 28, 15, 97)
    assert (w["steps"], w["distance_m"], w["pace_s_km"], w["speed_m_h"]) == (929, 720, 900, 3995)
    assert (w["cadence"], w["stride_cm"], w["vo2max"]) == (108, 75, None)


def test_workout_two_records_in_one_packet_and_cut_short():
    two = parse(Cmd.WORKOUT_SUMMARY_V3, WORKOUT + WORKOUT).workouts
    assert len(two) == 2
    assert parse(Cmd.WORKOUT_SUMMARY_V3, WORKOUT[:60]).workouts == []


def test_workout_other_sport_has_no_step_fields():
    other = bytearray(WORKOUT)
    other[12] = 5                       # outdoor cycling: its feature list is laid out differently
    (w,) = parse(Cmd.WORKOUT_SUMMARY_V3, bytes(other)).workouts
    assert w["steps"] is None and w["distance_m"] is None and w["kcal"] == 28


def test_active_score_day():
    (r,) = parse(Cmd.ACTIVE_SCORE_DAY, ACTIVE_DAY).active_score
    assert r[1:] == (62, 20, 20, 22, 60, 44, 23)
