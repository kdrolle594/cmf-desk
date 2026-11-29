import asyncio
import shutil
from datetime import timedelta, timezone
from pathlib import Path

from backend.healthdb import HealthDB
from backend.healthparse import parse_log_lines
from backend.protocol import SYNC_DATA_CODES, Cmd
from backend.sync import Syncer

FIXTURE = Path(__file__).parent / "fixtures" / "sync_sample.txt"   # made-up data
TZ = timezone(timedelta(hours=-5))                                   # the fixture's zone


def _data_packets():
    return [(cmd, c1, c2, p) for cmd, c1, c2, p in parse_log_lines(FIXTURE.read_text().splitlines())
            if (c1, c2) in SYNC_DATA_CODES]


class FakeWatch:
    """Replays the fixture's data packets through on_packet, then (optionally) a 'done' event."""

    def __init__(self, send_done=True, delay=0.0, gap=0.0):
        self.state = "connected"
        self.on_packet = None
        self.on_event = None          # set by the test to syncer.handle_event
        self.send_done = send_done
        self.delay = delay
        self.gap = gap                # pause between packets (a slow catch-up)
        self.fetches = 0

    async def fetch_activity(self):
        self.fetches += 1
        asyncio.get_running_loop().create_task(self._replay())

    async def _replay(self):
        await asyncio.sleep(self.delay)
        self.on_event({"type": "sync_since", "ts": 1795737608})
        for pkt in _data_packets():
            if self.gap:
                await asyncio.sleep(self.gap)
            self.on_packet(*pkt)
        if self.send_done:
            self.on_event({"type": "sync", "stage": "done"})


def _setup(tmp_path, **kw):
    w = FakeWatch(**kw)
    db = HealthDB(tmp_path / "h.db", tz=TZ)
    s = Syncer(w, db)
    w.on_event = s.handle_event
    return w, db, s


def test_sync_stores_rows(tmp_path):
    w, db, s = _setup(tmp_path)
    res = asyncio.run(s.run(timeout=5))
    assert res["status"] == "ok"
    assert res["counts"]["activity"] == 19   # 20 minus the stale 23:59:55 record
    assert res["counts"]["heart_rate"] > 0
    assert db.day("2026-11-26")["steps"] == 3805
    # The revised snapshot replaced the older view: totals are the last snapshot's.
    assert db.night("2026-11-26")["totals"] == {1: 6000, 2: 13500, 3: 5700, 4: 900}
    raw = db._q("SELECT COUNT(*) FROM raw_packet")[0][0]
    assert raw == len(_data_packets())
    st, since = db._q("SELECT status, since_ts FROM sync")[0]
    assert st == "ok" and since == 1795737608
    assert db.last_sync() is not None


def test_sync_timeout_marks_partial_and_keeps_rows(tmp_path):
    w, db, s = _setup(tmp_path, send_done=False)
    res = asyncio.run(s.run(timeout=0.2))
    assert res["status"] == "partial"
    assert db._q("SELECT COUNT(*) FROM activity")[0][0] == 19
    assert db._q("SELECT status FROM sync")[0][0] == "partial"
    # the next sync works
    w.send_done = True
    assert asyncio.run(s.run(timeout=5))["status"] == "ok"


def test_sync_busy_when_running(tmp_path):
    w, db, s = _setup(tmp_path, delay=0.3)

    async def go():
        first = asyncio.create_task(s.run(timeout=5))
        await asyncio.sleep(0.05)
        second = await s.run(timeout=5)
        return await first, second

    first, second = asyncio.run(go())
    assert first["status"] == "ok"
    assert second["status"] == "busy"
    assert w.fetches == 1


def test_sync_offline(tmp_path):
    w, db, s = _setup(tmp_path)
    w.state = "disconnected"
    assert asyncio.run(s.run())["status"] == "offline"
    assert not db.has_syncs()


def test_sync_disconnect_ends_early_as_partial(tmp_path):
    w, db, s = _setup(tmp_path, send_done=False)

    async def go():
        t = asyncio.create_task(s.run(timeout=30))
        await asyncio.sleep(0.1)
        s.handle_event({"type": "state", "state": "disconnected"})
        return await asyncio.wait_for(t, 2)

    assert asyncio.run(go())["status"] == "partial"


def test_import_logs_once(tmp_path):
    folder = tmp_path / "raw-sync"
    folder.mkdir()
    shutil.copy(FIXTURE, folder / "2026-11-26-first-sync.log")
    w, db, s = _setup(tmp_path)
    assert s.import_logs(folder) == 1
    assert db._q("SELECT status, since_ts FROM sync")[0] == ("imported", 1795737608)
    assert db.day("2026-11-26")["steps"] == 3805
    assert db.night("2026-11-26") is not None
    assert s.import_logs(folder) == 0
    assert db._q("SELECT COUNT(*) FROM sync")[0][0] == 1


def test_import_logs_missing_folder(tmp_path):
    w, db, s = _setup(tmp_path)
    assert s.import_logs(tmp_path / "nope") == 0


def test_scheduler_syncs_on_wake_and_skips_offline(tmp_path):
    w, db, s = _setup(tmp_path)

    async def go():
        wake = asyncio.Event()
        task = asyncio.create_task(s.scheduler(wake, every=3600))
        w.state = "disconnected"
        wake.set()
        await asyncio.sleep(0.1)
        assert w.fetches == 0
        w.state = "connected"
        wake.set()
        for _ in range(50):
            await asyncio.sleep(0.05)
            if db.has_syncs() and db._q("SELECT status FROM sync")[0][0] == "ok":
                break
        task.cancel()

    asyncio.run(go())
    assert w.fetches == 1


def test_watch_routes_data_packets_and_ack2():
    from backend.watch import Watch

    events, packets = [], []

    async def on_event(e):
        events.append(e)

    async def go():
        w = Watch(on_event)
        w.on_packet = lambda *a: packets.append(a)
        await w._handle(Cmd.SPO2, b"\x01\x02", Cmd.SPO2.value)
        await w._handle(None, b"\xaa", (0x0155, 0x0001))
        await w._handle(Cmd.ACTIVITY_FETCH_ACK_2, bytes.fromhex("08c8086b4d000000"),
                        Cmd.ACTIVITY_FETCH_ACK_2.value)

    asyncio.run(go())
    assert packets == [(Cmd.SPO2, 0x55, 1, b"\x01\x02"), (None, 0x155, 1, b"\xaa")]
    assert events == [{"type": "sync_since", "ts": 1795737608}]


def test_sync_timeout_is_idle_time_not_total_time(tmp_path):
    # A long catch-up keeps sending: it must finish "ok", not be cut off as "partial".
    n = len(_data_packets())
    w, db, s = _setup(tmp_path, gap=0.6 / n)
    assert asyncio.run(s.run(timeout=0.3))["status"] == "ok"


def test_sync_has_an_overall_cap(tmp_path):
    w, db, s = _setup(tmp_path, send_done=False, gap=0.02)
    assert asyncio.run(s.run(timeout=5, max_s=0.2))["status"] == "partial"
