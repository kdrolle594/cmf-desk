import asyncio
from backend import nowplaying as np

A = np.Snapshot(True, "Song", "Band", 8)
B = np.Snapshot(False, "Song", "Band", 8)


def _reader(seq):
    it = iter(seq)

    async def read():
        v = next(it, None)
        if v is None:
            raise asyncio.CancelledError
        if isinstance(v, Exception):
            raise v
        return v
    return read


def _collect(seq):
    got = []

    async def cb(s):
        got.append(s)

    async def main():
        try:
            await np.run(cb, read=_reader(seq), interval=0)
        except asyncio.CancelledError:
            pass
    asyncio.run(main())
    return got


def test_run_calls_back_only_on_change():
    assert _collect([A, A, B]) == [A, B]


def test_run_survives_read_errors():
    assert _collect([RuntimeError("boom"), OSError("gone"), A]) == [A]


def test_wake_triggers_immediate_reread():
    seq = iter([A, B])
    got = []
    wake = asyncio.Event()

    async def read():
        return next(seq, B)

    async def cb(s):
        got.append(s)
        if s == A:
            wake.set()

    async def main():
        t = asyncio.create_task(np.run(cb, read=read, interval=100, wake=wake))
        for _ in range(50):
            if len(got) == 2:
                break
            await asyncio.sleep(0.01)
        t.cancel()
    asyncio.run(main())
    assert got == [A, B]


def test_volume_step_moves_one_watch_level_and_clamps():
    assert np.stepped_level(11 / 15, +1) == 12 / 15
    assert np.stepped_level(0.71, -1) == 10 / 15     # 10.65 -> level 11 -> 10
    assert np.stepped_level(0.73, +1) == 12 / 15     # off-grid 10.95 -> 11 -> 12
    assert np.stepped_level(1.0, +1) == 1.0
    assert np.stepped_level(0.0, -1) == 0.0


class _FakeSession:
    def __init__(self, title, playing):
        self.title, self.playing, self.paused = title, playing, False

    async def try_get_media_properties_async(self):
        return type("P", (), {"title": self.title})()

    def get_playback_info(self):
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
        status = Status.PLAYING if self.playing else Status.PAUSED
        return type("I", (), {"playback_status": status})()

    async def try_pause_async(self):
        self.paused = True
        return True


def test_pause_others_pauses_playing_sessions():
    a, b, c = _FakeSession("A", True), _FakeSession("B", True), _FakeSession("C", False)
    n = asyncio.run(np.pause_others(sessions=[a, b, c]))
    assert n == 2
    assert (a.paused, b.paused, c.paused) == (True, True, False)


def test_pause_others_skips_matching_title():
    a, b = _FakeSession("Own video", True), _FakeSession("Other", True)
    n = asyncio.run(np.pause_others(skip_title="Own video", sessions=[a, b]))
    assert n == 1
    assert (a.paused, b.paused) == (False, True)
