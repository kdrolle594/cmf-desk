"""Read-only look at what the watch has synced into CMF Desk's health database.

Usage:  python health_check.py [path\\to\\health.db] [--date YYYY-MM-DD] [--max N]

Prints, per watch command, how many packets were stored and their first and last dates;
the hex of packets CMF Desk keeps but does not decode yet (old-style workouts, GPS, a0c1); and
the day's ACTIVITY_DATA records with their extra bytes. It opens the database read-only and never
talks to the watch, so it is safe to run while CMF Desk is running. Nothing is sent anywhere.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import struct
import sys
from datetime import date as Date, datetime
from pathlib import Path

NAMES = {
    (0x0056, 0x0001): "ACTIVITY_DATA",
    (0x0057, 0x0001): "WORKOUT_SUMMARY",
    (0x0160, 0x0001): "WORKOUT_SUMMARY_V3",
    (0xFFFF, 0xA05A): "WORKOUT_GPS",
    (0x00E0, 0x0001): "HEART_RATE_WORKOUT",
    (0x0155, 0x0001): "ACTIVE_SCORE_DAY",
    (0xFFFF, 0xA0C1): "ffff/a0c1",
}
# Not decoded by CMF Desk yet (0160 workouts and 0155 active score are, since schema 3).
UNDECODED = [(0x0057, 0x0001), (0xFFFF, 0xA05A), (0xFFFF, 0xA0C1)]
ACT = struct.Struct("<Iiii")
ACT_LEN = 32


def default_db() -> Path:
    if os.getenv("CMFDESK_DB"):
        return Path(os.environ["CMFDESK_DB"])
    return Path(os.getenv("APPDATA", Path.home())) / "CMFDesk" / "health.db"


def connect(path: Path) -> sqlite3.Connection:
    # mode=ro: sqlite refuses every write, so this tool can't change the database.
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def name(c1: int, c2: int) -> str:
    return NAMES.get((c1, c2)) or _cmd_name(c1, c2) or f"{c1:04x}/{c2:04x}"


def _cmd_name(c1: int, c2: int) -> str | None:
    try:
        from backend.protocol import Cmd
        return Cmd((c1, c2)).name
    except Exception:
        return None


def day(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M")


def counts(con: sqlite3.Connection, out) -> None:
    print("== Stored packets per command ==", file=out)
    rows = con.execute("SELECT cmd1, cmd2, COUNT(*), MIN(received_at), MAX(received_at), SUM(LENGTH(payload)) "
                       "FROM raw_packet GROUP BY cmd1, cmd2 ORDER BY cmd1, cmd2").fetchall()
    if not rows:
        print("  none yet. Sync the watch in CMF Desk first.", file=out)
    for c1, c2, n, lo, hi, size in rows:
        print(f"  {c1:04x}/{c2:04x} {name(c1, c2):28} {n:6} packets  {size or 0:8} bytes  "
              f"{day(lo)} .. {day(hi)}", file=out)
    print("\n== Decoded rows ==", file=out)
    for table, col in [("activity", "ts"), ("heart_rate", "ts"), ("resting_hr", "ts"), ("spo2", "ts"),
                       ("stress", "ts"), ("sleep_session", "start"), ("sleep_stage", "ts")]:
        n, lo, hi = con.execute(f"SELECT COUNT(*), MIN({col}), MAX({col}) FROM {table}").fetchone()
        span = f"{day(lo)} .. {day(hi)}" if n else "-"
        print(f"  {table:14} {n:7} rows  {span}", file=out)


def undecoded(con: sqlite3.Connection, out, limit: int) -> None:
    print(f"\n== Packets not decoded yet (newest {limit} of each) ==", file=out)
    for c1, c2 in UNDECODED:
        rows = con.execute("SELECT received_at, payload FROM raw_packet WHERE cmd1=? AND cmd2=? "
                           "ORDER BY id DESC LIMIT ?", (c1, c2, limit)).fetchall()
        print(f"-- {name(c1, c2)}: {len(rows)} shown", file=out)
        for t, p in rows:
            p = bytes(p or b"")
            print(f"  {day(t)}  {len(p):4} bytes  {p.hex()}", file=out)


def activity(con: sqlite3.Connection, out, on: Date) -> None:
    lo = datetime(on.year, on.month, on.day).timestamp()
    hi = lo + 86400
    print(f"\n== ACTIVITY_DATA records for {on.isoformat()} ==", file=out)
    print("  time   steps  dist_m  kcal  calories(hex)  unknown 16 bytes", file=out)
    seen = 0
    for (p,) in con.execute("SELECT payload FROM raw_packet WHERE cmd1=0x0056 AND cmd2=0x0001 ORDER BY id"):
        p = bytes(p or b"")
        for o in range(0, len(p) - len(p) % ACT_LEN, ACT_LEN):
            ts, steps, dist, cal = ACT.unpack_from(p, o)
            if not lo <= ts < hi:
                continue
            seen += 1
            print(f"  {datetime.fromtimestamp(ts):%H:%M}  {steps:6}  {dist:6}  {cal & 0xFFFF:4}  "
                  f"{cal & 0xFFFFFFFF:08x}       {p[o + 16:o + 32].hex(' ')}", file=out)
    if not seen:
        print("  none for this day.", file=out)


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db", nargs="?", type=Path, default=None, help="health.db (default: CMF Desk's)")
    ap.add_argument("--date", default=None, help="day for the activity records (default: today)")
    ap.add_argument("--max", type=int, default=5, help="packets shown per undecoded command")
    a = ap.parse_args(argv)
    path = a.db or default_db()
    if not path.exists():
        print(f"No database at {path}. Run CMF Desk and sync the watch first.", file=out)
        return 1
    on = Date.fromisoformat(a.date) if a.date else Date.today()
    con = connect(path)
    try:
        print(f"Database: {path} (read-only)\n", file=out)
        counts(con, out)
        undecoded(con, out, a.max)
        activity(con, out, on)
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
