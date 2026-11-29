"""Pure parsers for health packets from the watch. No I/O, no watch access."""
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
    activity: list[tuple[int, int, int, int]] = field(default_factory=list)
    heart_rate: list[tuple[int, int]] = field(default_factory=list)
    resting_hr: list[tuple[int, int]] = field(default_factory=list)
    spo2: list[tuple[int, int]] = field(default_factory=list)
    stress: list[tuple[int, int]] = field(default_factory=list)
    sleep_sessions: list[tuple[int, int, bytes]] = field(default_factory=list)
    sleep_stages: list[tuple[int, int, int, int]] = field(default_factory=list)


_ACT = struct.Struct("<Iiii")  # + 16 unknown bytes
_ACT_LEN = 32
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
