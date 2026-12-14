"""health_check.py: the read-only report of what the watch synced."""
import io
import sqlite3
import struct
from datetime import datetime

import pytest

import health_check
from backend.healthdb import HealthDB


@pytest.fixture
def dbfile(tmp_path):
    path = tmp_path / "health.db"
    db = HealthDB(path)
    sid = db.start_sync()
    ts = int(datetime(2026, 12, 12, 9, 0).timestamp())
    rec = struct.pack("<Iiii", ts, 1234, 900, (7 << 16) | 56) + bytes(range(16))
    other_day = struct.pack("<Iiii", ts - 86400, 10, 1, 2) + bytes(16)
    db.add_raw(sid, 0x0056, 0x0001, rec + other_day)
    db.add_raw(sid, 0x0155, 0x0001, bytes.fromhex("88130000"))
    db.add_raw(sid, 0xFFFF, 0xA0C1, bytes.fromhex("01990000"))
    db.close()
    return path


def run(*args):
    out = io.StringIO()
    code = health_check.main(list(args), out)
    return code, out.getvalue()


def test_report(dbfile):
    code, text = run(str(dbfile), "--date", "2026-12-12")
    assert code == 0
    assert "ACTIVITY_DATA" in text and "ACTIVE_SCORE_DAY" in text
    assert "01990000" in text                      # undecoded packet hex
    assert "88130000" not in text                  # 0155 is decoded now, so not dumped
    assert "09:00    1234     900    56  00070038" in text   # kcal is the low 16 bits
    assert "00 01 02 03 04 05 06 07 08 09 0a 0b 0c 0d 0e 0f" in text
    assert text.count("09:00") == 1                # the other day's record is left out


def test_opens_read_only(dbfile):
    con = health_check.connect(dbfile)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM raw_packet")
    con.close()


def test_missing_db(tmp_path):
    code, text = run(str(tmp_path / "nope.db"))
    assert code == 1 and "No database" in text


def test_default_path_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CMFDESK_DB", str(tmp_path / "x.db"))
    assert health_check.default_db() == tmp_path / "x.db"
