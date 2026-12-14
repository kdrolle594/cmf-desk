"""Pure parsers for health packets from the watch. No I/O, no watch access.

Layouts for activity records, workouts (0160) and the active score (0155) follow Nothing X's own
parsers (StepReportDbModel, SportReportDbModel.v3FromHexList, ViiReportDbModel in the decompiled
app; see docs/superpowers/specs/2026-12-13-health-section-design.md), checked against real
synced data."""
from __future__ import annotations

import logging
import re
import struct
from dataclasses import dataclass, field
from typing import Iterable

from .protocol import Cmd

log = logging.getLogger("healthparse")


@dataclass
class ParsedRows:
    # (ts, steps, distance_m, active kcal, exercise min, stand hours, total kcal)
    activity: list[tuple[int, int, int, int, int, int, int]] = field(default_factory=list)
    heart_rate: list[tuple[int, int]] = field(default_factory=list)
    resting_hr: list[tuple[int, int]] = field(default_factory=list)
    spo2: list[tuple[int, int]] = field(default_factory=list)
    stress: list[tuple[int, int]] = field(default_factory=list)
    sleep_sessions: list[tuple[int, int, bytes]] = field(default_factory=list)
    sleep_stages: list[tuple[int, int, int, int]] = field(default_factory=list)
    workouts: list[dict] = field(default_factory=list)
    # (ts at the end of the day, total, low, medium, high, low min, medium min, high min)
    active_score: list[tuple[int, ...]] = field(default_factory=list)


# time, steps, distance m, active kcal (u16), exercise minutes (u16), stand hours (u8),
# total kcal (u16); the last 13 bytes are unused.
_ACT = struct.Struct("<IiiHHBH")
_ACT_LEN = 32
# time, total, low, medium and high (each x1000), then minutes at low, medium and high intensity.
_VII = struct.Struct("<IIIIIHHH")
_VII_LEN = 32
_WK_HEAD = struct.Struct("<IIIBBHBBHHHHHHHHHIH")   # the 42 fixed bytes of a workout summary
# Sport types (Nothing X's NtSportConfig) whose feature list holds steps, distance, pace, ...
WALK_RUN_SPORTS = {1, 2, 3, 25, 26, 27, 39}
SPORTS = {
    1: "Outdoor walk", 2: "Outdoor run", 3: "Indoor run", 4: "Mountaineering", 5: "Outdoor cycling",
    6: "Jump rope", 7: "Football", 8: "Basketball", 9: "Badminton", 10: "Table tennis",
    11: "Cricket", 12: "Tennis", 13: "Spinning", 14: "Rowing machine", 15: "Yoga",
    16: "Free training", 17: "Sit-ups", 19: "Strength training", 20: "Treadmill",
    21: "Stair climbing", 24: "Elliptical", 25: "Indoor walk", 26: "Hiking",
    27: "Cross-country run", 31: "Tai chi", 33: "Boxing", 34: "Skiing", 39: "Athletics",
    43: "Cross training", 44: "Pilates", 46: "Functional training", 47: "Physical training",
    49: "Flexibility", 50: "Aerobics", 63: "Recreational activity", 69: "Golf", 73: "Volleyball",
    75: "Core training", 92: "HIIT", 102: "Pull-ups", 103: "Push-ups", 104: "Plank",
    114: "Indoor cycling", 115: "Treadmill", 116: "CrossFit", 146: "Cool-down", 148: "Aerobics",
    151: "Mind and body", 155: "Zumba", 159: "Dumbbell", 161: "Stair stepper",
    163: "Circuit training", 165: "Kettlebell", 167: "Strength training",
    249: "Stretching", 255: "Workout",
}


def sport_name(sport: int) -> str:
    return SPORTS.get(sport, "Workout")
_PAIR = struct.Struct("<Ii")
_SLEEP_HDR = 18  # <I start, I wake, 10 bytes meta>
_STAGE = struct.Struct("<Ihh")


def _records(cmd: Cmd, payload: bytes, size: int):
    """Yield offsets of whole records; log and drop any trailing remainder."""
    n = len(payload) // size
    if len(payload) % size:
        log.warning("%s: dropping %d trailing bytes of %d", cmd.name,
                    len(payload) % size, len(payload))
    return range(0, n * size, size)


def _pairs(cmd: Cmd, payload: bytes) -> list[tuple[int, int]]:
    return [_PAIR.unpack_from(payload, o) for o in _records(cmd, payload, 8)]


def parse(cmd: Cmd, payload: bytes) -> ParsedRows:
    rows = ParsedRows()
    try:
        if cmd == Cmd.ACTIVITY_DATA:
            rows.activity = [_ACT.unpack_from(payload, o)
                             for o in _records(cmd, payload, _ACT_LEN)]
        elif cmd in (Cmd.HEART_RATE_MANUAL_AUTO, Cmd.HEART_RATE_WORKOUT):
            rows.heart_rate = _pairs(cmd, payload)
        elif cmd == Cmd.HEART_RATE_RESTING:
            rows.resting_hr = [(struct.unpack_from("<I", payload, o)[0], payload[o + 4])
                               for o in _records(cmd, payload, 5)]
        elif cmd == Cmd.SPO2:
            rows.spo2 = _pairs(cmd, payload)
        elif cmd == Cmd.STRESS:
            rows.stress = _pairs(cmd, payload)
        elif cmd == Cmd.SLEEP_DATA:
            _parse_sleep(payload, rows)
        elif cmd == Cmd.ACTIVE_SCORE_DAY:
            for o in _records(cmd, payload, _VII_LEN):
                ts, total, lo, mid, hi, lo_m, mid_m, hi_m = _VII.unpack_from(payload, o)
                rows.active_score.append((ts, total // 1000, lo // 1000, mid // 1000, hi // 1000,
                                          lo_m, mid_m, hi_m))
        elif cmd == Cmd.WORKOUT_SUMMARY_V3:
            rows.workouts = _parse_workouts(payload)
    except Exception:  # never let a bad packet break the sync
        log.exception("failed to parse %s (%d bytes)", cmd.name, len(payload))
    return rows


def _parse_sleep(payload: bytes, rows: ParsedRows) -> None:
    if len(payload) < _SLEEP_HDR:
        log.warning("SLEEP_DATA: short payload (%d bytes)", len(payload))
        return
    start, wake = struct.unpack_from("<II", payload, 0)
    rows.sleep_sessions.append((start, wake, bytes(payload[8:_SLEEP_HDR])))
    body = payload[_SLEEP_HDR:]
    if len(body) % 8:
        log.warning("SLEEP_DATA: dropping %d trailing bytes", len(body) % 8)
    for o in range(0, len(body) - len(body) % 8, 8):
        ts, dur, stage = _STAGE.unpack_from(body, o)
        rows.sleep_stages.append((start, ts, dur, stage))


def _parse_workouts(payload: bytes) -> list[dict]:
    """WORKOUT_SUMMARY_V3: 42 fixed bytes, then [n] n x u32 "bases", then [m] m x u32 "features".
    Records follow each other; a short or broken record ends the packet."""
    out, o = [], 0
    while o + _WK_HEAD.size + 1 <= len(payload):
        f = _WK_HEAD.unpack_from(payload, o)
        start, end, duration, sport, avg_hr, kcal = f[:6]
        load, vo2max = f[8], f[18]         # exerciseLoad (training load), maxOxygen (VO2max)
        p = o + _WK_HEAD.size
        lists = []
        for _ in range(2):
            if p >= len(payload):
                break
            n = payload[p]
            if p + 1 + 4 * n > len(payload):
                log.warning("WORKOUT_SUMMARY_V3: list of %d runs past the end", n)
                return out
            lists.append(list(struct.unpack_from(f"<{n}I", payload, p + 1)))
            p += 1 + 4 * n
        if len(lists) < 2:
            log.warning("WORKOUT_SUMMARY_V3: record at %d is cut short", o)
            return out
        bases, feats = lists
        w = {"start": start, "end": end, "duration_s": duration, "sport": sport,
             "avg_hr": avg_hr or None, "kcal": kcal, "load": load,
             "total_kcal": bases[0] if bases else None,
             "vo2max": vo2max or None,
             "steps": None, "distance_m": None, "pace_s_km": None, "speed_m_h": None,
             "cadence": None, "stride_cm": None}
        if sport in WALK_RUN_SPORTS:
            ft = feats + [None] * 9
            w.update(steps=ft[0], distance_m=ft[1], pace_s_km=ft[4] or None,
                     speed_m_h=ft[5] or None, cadence=ft[6] or None, stride_cm=ft[7] or None)
        out.append(w)
        o = p
    return out


_RX = re.compile(r"watch DEBUG rx (\S+) ([0-9a-fA-F]*)\s*$")
_CODES = re.compile(r"^([0-9a-fA-F]{4})/([0-9a-fA-F]{4})$")


def parse_log_lines(lines: Iterable[str]) -> list[tuple[Cmd | None, int, int, bytes]]:
    """Parse `watch DEBUG rx <NAME or c1/c2> <hex>` log lines into packets."""
    out: list[tuple[Cmd | None, int, int, bytes]] = []
    for line in lines:
        m = _RX.search(line)
        if not m:
            continue
        name, hexs = m.groups()
        try:
            payload = bytes.fromhex(hexs)
        except ValueError:
            continue
        cm = _CODES.match(name)
        if cm:
            c1, c2 = int(cm[1], 16), int(cm[2], 16)
            out.append((Cmd.from_codes(c1, c2), c1, c2, payload))
        elif name in Cmd.__members__:
            cmd = Cmd[name]
            out.append((cmd, cmd.value[0], cmd.value[1], payload))
    return out
