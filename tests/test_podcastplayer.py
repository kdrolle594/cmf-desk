import asyncio
from urllib.parse import urlsplit

import pytest

from backend import podcastplayer
from backend.podcastplayer import PodcastPlayer


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    """No real DNS in tests: every hostname resolves to a public address unless a test says otherwise."""
    import socket
    from backend import newsfeeds
    monkeypatch.setattr(newsfeeds.socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))])


class FakeUri:
    """Stands in for winrt's Uri; by default parses like urlsplit."""
    def __init__(self, url, host=None, scheme=None):
        u = urlsplit(url)
        self.absolute_uri = url
        self.host = u.hostname if host is None else host
        self.scheme_name = u.scheme if scheme is None else scheme


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No real HTTP and no winrt Uri: the resolver only runs the public-URL check."""
    from backend import newsfeeds

    def resolve(url):
        newsfeeds.check_public_url(url)
        return url
    monkeypatch.setattr(podcastplayer, "resolve_media_url", resolve)
    monkeypatch.setattr(PodcastPlayer, "_uri", staticmethod(FakeUri))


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
        monkeypatch.setattr(p, "_open", lambda uri: got.append(("open", uri.absolute_uri)))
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


@pytest.mark.parametrize("url", ["http://192.168.1.1/a.mp3", "http://127.0.0.1:8765/api/x",
                                 "http://169.254.169.254/", "http://lan-host.example/a.mp3"])
def test_play_refuses_local_network_urls(monkeypatch, url):
    import socket
    from backend import newsfeeds
    monkeypatch.setattr(newsfeeds.socket, "getaddrinfo",
                        lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.7", 0))])
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", lambda url: pytest.fail("opened a local URL"))
    with pytest.raises(ValueError):
        asyncio.run(p.play(url))


def test_play_checks_the_host_winrt_parses(monkeypatch):
    """urlsplit says public, but the Uri MediaPlayer would fetch names this PC: refuse."""
    monkeypatch.setattr(PodcastPlayer, "_uri", staticmethod(lambda url: FakeUri(url, host="127.0.0.1")))
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", lambda uri: pytest.fail("opened a local URL"))
    with pytest.raises(ValueError):
        asyncio.run(p.play("https://media.example.com/a.mp3"))


def test_play_checks_the_scheme_winrt_parses(monkeypatch):
    monkeypatch.setattr(PodcastPlayer, "_uri", staticmethod(lambda url: FakeUri(url, scheme="file")))
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", lambda uri: pytest.fail("opened a non-web URL"))
    with pytest.raises(ValueError):
        asyncio.run(p.play("https://media.example.com/a.mp3"))


def test_play_opens_the_final_redirect_target_with_the_checked_uri(monkeypatch):
    seen, opened = [], []

    def make(url):
        seen.append(FakeUri(url))
        return seen[-1]
    monkeypatch.setattr(podcastplayer, "resolve_media_url", lambda url: "https://cdn.example.com/final.mp3")
    monkeypatch.setattr(PodcastPlayer, "_uri", staticmethod(make))
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", opened.append)
    asyncio.run(p.play("https://pfx.example.com/a.mp3"))
    assert [u.absolute_uri for u in seen] == ["https://cdn.example.com/final.mp3"]
    assert opened == seen   # the very Uri object that was checked


def test_play_fails_when_redirects_cannot_be_resolved(monkeypatch):
    def refuse(url):
        raise ValueError("redirects to this PC")
    monkeypatch.setattr(podcastplayer, "resolve_media_url", refuse)
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", lambda uri: pytest.fail("opened an unresolved URL"))
    with pytest.raises(ValueError):
        asyncio.run(p.play("https://pfx.example.com/a.mp3"))


def test_play_refuses_a_redirect_target_winrt_would_read_differently(monkeypatch):
    monkeypatch.setattr(podcastplayer, "resolve_media_url", lambda url: "https://cdn.example.com\\@10.0.0.1/a")
    p = PodcastPlayer()
    monkeypatch.setattr(p, "_open", lambda uri: pytest.fail("opened an ambiguous URL"))
    with pytest.raises(ValueError):
        asyncio.run(p.play("https://pfx.example.com/a.mp3"))
