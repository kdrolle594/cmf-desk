import asyncio

import pytest

from backend.podcastplayer import PodcastPlayer


@pytest.mark.parametrize("url", ["file:///C:/x.mp3", r"\host\share\x.mp3", "smb://h/x.mp3", ""])
def test_play_refuses_non_http(url):
    with pytest.raises(ValueError):
        asyncio.run(PodcastPlayer().play(url))


class FailArgs:
    error_message = "404"


def test_media_failed_reaches_on_failed_on_the_loop():
    got = []

    async def go():
        p = PodcastPlayer()
        p._loop = asyncio.get_running_loop()   # as _ensure() would
        p.on_failed = lambda: got.append("failed")
        p.on_ended = lambda: got.append("ended")
        p._media_failed(None, FailArgs())       # winrt calls these on its own thread
        p._media_ended(None, None)
        assert got == []                         # nothing runs until the loop does
        await asyncio.sleep(0)
    asyncio.run(go())
    assert got == ["failed", "ended"]


def test_events_from_a_replaced_or_stopped_source_are_ignored(monkeypatch):
    got = []

    async def go():
        p = PodcastPlayer()
        p._loop = asyncio.get_running_loop()
        monkeypatch.setattr(p, "_open", lambda url: got.append(("open", url)))
        p.on_failed = lambda: got.append("failed")
        p.on_ended = lambda: got.append("ended")
        await p.play("https://x/1.mp3")
        p._media_ended(None, None)              # the first source ends ...
        await p.play("https://x/2.mp3")         # ... just as the next one is set
        await asyncio.sleep(0)
        p._media_failed(None, FailArgs())
        await p.stop()
        await asyncio.sleep(0)
        p._media_ended(None, None)              # an event for the current source still counts
        await asyncio.sleep(0)
    asyncio.run(go())
    assert got == [("open", "https://x/1.mp3"), ("open", "https://x/2.mp3"), "ended"]
