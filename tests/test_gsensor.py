import asyncio
import time

import pytest

from backend import gsensor


@pytest.mark.parametrize("reply,want", [
    ("GETGSENSOR:12,-340,1010,OK", (12.0, -340.0, 1010.0)),
    ("GETGSENSOR,0.01,-0.33,0.98,OK", (0.01, -0.33, 0.98)),
    ("x=5 y=-6 z=1000\r\nOK", (5.0, -6.0, 1000.0)),
    ("GETGSENSOR 1 2 3 4 OK", (1.0, 2.0, 3.0)),
])
def test_parse(reply, want):
    assert gsensor.parse(reply) == want


@pytest.mark.parametrize("reply", ["", "OK", "GETGSENSOR,ERROR", "GETGSENSOR:1,2,OK", "0,0,0,OK"])
def test_parse_rejects(reply):
    assert gsensor.parse(reply) is None


def test_poller_reads_until_stopped_with_one_query_in_flight():
    async def run():
        inflight, peak, asked, samples = 0, 0, [], []

        async def query(cmd):
            nonlocal inflight, peak
            inflight += 1; peak = max(peak, inflight)
            asked.append(cmd)
            await asyncio.sleep(0)
            inflight -= 1
            return "GETGSENSOR:1,2,1000,OK"

        p = gsensor.Poller(query, samples.append, interval=0.2)
        p.interval = 0.01                     # speed the test up (bypasses the 5 Hz floor)
        p.start()
        await asyncio.sleep(0.1)
        await p.stop()
        n = len(samples)
        await asyncio.sleep(0.05)
        return peak, asked, samples, n, p.status

    peak, asked, samples, n, status = asyncio.run(run())
    assert peak == 1
    assert set(asked) == {"GETGSENSOR"}
    assert len(samples) >= 3 and len(samples) == n      # nothing after stop
    assert samples[0][1:] == (1.0, 2.0, 1000.0)
    assert status == "stopped"


def test_poller_never_faster_than_5_hz():
    p = gsensor.Poller(lambda _c: None, lambda _s: None, interval=0.01)
    assert p.interval == gsensor.MIN_INTERVAL


def test_poller_waits_on_errors(monkeypatch):
    monkeypatch.setattr(gsensor, "ERROR_BACKOFF", 0.01)

    async def run():
        statuses, samples = [], []

        async def query(_cmd):
            raise RuntimeError("watch not connected")

        p = gsensor.Poller(query, samples.append, statuses.append)
        p.start()
        await asyncio.sleep(0.05)
        running = p.running
        await p.stop()
        return statuses, samples, running

    statuses, samples, running = asyncio.run(run())
    assert running and samples == []
    assert statuses == ["waiting", "stopped"]


def test_stop_does_not_wait_on_a_stuck_query():
    async def slow_to_cancel(_cmd):
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await asyncio.sleep(1.5)     # a Bluetooth write that takes a while to give up
            raise

    async def go():
        p = gsensor.Poller(slow_to_cancel, lambda s: None)
        p.start()
        await asyncio.sleep(0.05)
        began = time.monotonic()
        await p.stop(wait=0.2)
        return time.monotonic() - began, p.status

    took, status = asyncio.run(go())
    assert took < 1 and status == "stopped"
