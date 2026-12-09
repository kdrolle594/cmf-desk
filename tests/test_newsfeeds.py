from datetime import datetime, timezone
from pathlib import Path

from backend import newsfeeds as nf

FIX = Path(__file__).parent / "fixtures"


def _read(name):
    return (FIX / name).read_text(encoding="utf-8")


def test_parse_youtube_feed():
    items = nf.parse_youtube_feed(_read("yt_feed.xml"), "Chan")
    assert [i.id for i in items] == ["yt:vidC", "yt:vidB", "yt:vidA"]
    top = items[0]
    assert top.kind == "youtube" and top.source == "Chan" and top.url == "vidC"
    assert top.title == "Newest video" and top.duration is None and top.is_short is None
    assert top.published == datetime(2026, 12, 5, 12, 30, tzinfo=timezone.utc).timestamp()


def test_parse_podcast_feed():
    items = nf.parse_podcast_feed(_read("podcast_feed.xml"), "Pod")
    assert [i.title for i in items] == ["Episode three", "Episode two", "Episode one"]
    by = {i.title: i for i in items}
    assert by["Episode one"].url == "https://example.com/ep1.mp3"
    assert by["Episode one"].duration == 299
    assert by["Episode two"].duration == 300
    assert by["Episode three"].duration is None
    assert by["Episode one"].id == "pod:guid-1"
    assert by["Episode three"].id == "pod:https://example.com/ep3.mp3"
    assert by["Episode one"].kind == "podcast"
    assert by["Episode one"].published == datetime(2026, 12, 1, 6, tzinfo=timezone.utc).timestamp()


def test_bad_xml_returns_empty():
    assert nf.parse_youtube_feed("<oops", "x") == []
    assert nf.parse_podcast_feed("<oops", "x") == []


def test_is_short_uses_status_and_cache():
    calls = []

    def head(url):
        calls.append(url)
        return 200 if url.endswith("/a") else 303

    cache = {}
    assert nf.is_short("a", head, cache) is True
    assert nf.is_short("b", head, cache) is False
    assert nf.is_short("a", head, cache) is True
    assert calls == ["https://www.youtube.com/shorts/a", "https://www.youtube.com/shorts/b"]


def test_channel_id_from_html():
    assert nf.channel_id_from_html('x "channelId":"UCabc123_-" y') == "UCabc123_-"
    assert nf.channel_id_from_html('<meta itemprop="identifier" content="UCxyz789">') == "UCxyz789"
    assert nf.channel_id_from_html("<html>nothing</html>") is None


def _rss(*urls):
    items = "".join(f"<item><title>E{n}</title><guid>g{n}</guid>"
                    f"<pubDate>Tue, 08 Dec 2026 10:00:00 GMT</pubDate>"
                    f'<enclosure url="{u}"/></item>' for n, u in enumerate(urls))
    return f"<rss><channel>{items}</channel></rss>"


def test_podcast_feed_keeps_only_http_urls():
    xml = _rss("file:///C:/secret.mp3", r"\host\share\a.mp3", "//host/share/a.mp3",
               "smb://host/a.mp3", "http://x/a.mp3", "https://x/b.mp3")
    assert [i.url for i in nf.parse_podcast_feed(xml, "P")] == ["http://x/a.mp3", "https://x/b.mp3"]


def test_fetch_text_refuses_non_http(tmp_path):
    import asyncio
    import pytest
    f = tmp_path / "x.txt"
    f.write_text("secret")
    for url in (f.as_uri(), "data:text/plain,secret", "ftp://127.0.0.1/x"):
        with pytest.raises(Exception) as e:
            asyncio.run(nf.fetch_text(url))
        assert "secret" not in str(e.value)
        with pytest.raises(Exception):
            asyncio.run(nf.head_status(url))


# ---------- SSRF: feeds must not make this PC fetch local/LAN addresses ----------
import socket

import pytest


def _resolve_to(monkeypatch, *addrs):
    def fake(host, *a, **k):
        if not addrs:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (ip, 0, 0, 0) if ":" in ip else (ip, 0)) for ip in addrs]
    monkeypatch.setattr(nf.socket, "getaddrinfo", fake)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/a", "http://10.1.2.3/a", "http://192.168.1.1/a", "http://172.16.0.9/a",
    "http://169.254.169.254/latest/meta-data", "http://100.64.0.1/a", "http://0.0.0.0/a",
    "http://224.0.0.251/a", "http://[::1]/a", "http://[::ffff:127.0.0.1]/a", "http://[fe80::1]/a",
    "http://[fd00::1]/a", "http://2130706433/a", "http://0x7f000001/a", "http://0x7f.1/a",
    "http://0177.0.0.1/a", "http://127.1/a", "http://localhost:8765/api", "http://LOCALHOST./a",
    "http://a.localhost/a", "http://foo.local/a", "http://router.lan/a", "http://db.internal/a",
    "http://nas.home.arpa/a",
])
def test_non_public_urls_are_refused(monkeypatch, url):
    _resolve_to(monkeypatch, "93.184.216.34")   # even if DNS would say public
    assert not nf.is_public_url(url, resolve=False)
    with pytest.raises(ValueError):
        nf.check_public_url(url)


def test_hostname_resolving_to_lan_is_refused(monkeypatch):
    _resolve_to(monkeypatch, "192.168.1.5")
    with pytest.raises(ValueError):
        nf.check_public_url("https://evil.example.com/feed")


def test_hostname_with_any_private_address_is_refused(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34", "127.0.0.1")
    with pytest.raises(ValueError):
        nf.check_public_url("https://evil.example.com/feed")


def test_hostname_resolving_to_public_is_allowed(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34", "2606:2800:220:1:248:1893:25c8:1946")
    nf.check_public_url("http://example.com/ep.mp3")
    nf.check_public_url("https://93.184.216.34/ep.mp3")


def test_dns_failure_is_refused(monkeypatch):
    _resolve_to(monkeypatch)
    with pytest.raises(ValueError):
        nf.check_public_url("https://nope.example.com/feed")


def test_fetch_text_checks_host_before_opening(monkeypatch):
    _resolve_to(monkeypatch, "10.0.0.1")
    monkeypatch.setattr(nf, "_web_opener", lambda *a: pytest.fail("opened a non-public URL"))
    with pytest.raises(ValueError):
        nf._fetch_text("https://feeds.example.com/rss")
    with pytest.raises(ValueError):
        nf._head_status("https://feeds.example.com/rss")


def test_redirect_to_local_address_is_refused(monkeypatch):
    import urllib.request
    _resolve_to(monkeypatch, "93.184.216.34")
    handler = nf._PublicRedirect()
    req = urllib.request.Request("https://feeds.example.com/rss")
    for target in ("http://127.0.0.1/", "http://192.168.1.1/admin", "http://localhost:8765/api/x"):
        with pytest.raises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, target)
    ok = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.example.com/rss")
    assert ok.full_url == "https://cdn.example.com/rss"


def test_fetch_text_uses_the_checking_redirect_handler(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    seen = []

    class Opener:
        def open(self, *a, **k):
            raise RuntimeError("stop")

    monkeypatch.setattr(nf, "_web_opener", lambda h: seen.append(h) or Opener())
    with pytest.raises(RuntimeError):
        nf._fetch_text("https://feeds.example.com/rss")
    assert isinstance(seen[0], nf._PublicRedirect)


def test_podcast_feed_drops_local_enclosures():
    xml = _rss("http://192.168.1.5/a.mp3", "http://127.0.0.1:8765/api/x", "http://localhost/a.mp3",
               "http://[::1]/a.mp3", "http://2130706433/a.mp3", "http://media.example.com/ep.mp3")
    assert [i.url for i in nf.parse_podcast_feed(xml, "P")] == ["http://media.example.com/ep.mp3"]
