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


# ---------- Strict URL syntax: nothing two URL parsers could read differently ----------
@pytest.mark.parametrize("url", [
    "https://example.com\\@127.0.0.1/a.mp3", "https://example.com\\a.mp3", "https://exa mple.com/a",
    "https://example.com/a b.mp3", "https://example.com/a\tb", "https://example.com/a\x01",
    "https://example.com/a\x7f", "https://example.com/a\x85", "https://example.com/a\u3000",
    " https://example.com/a", "https://user@example.com/a.mp3", "https://u:p@example.com/a",
    "https://example.com@127.0.0.1/a",
])
def test_ambiguous_urls_are_refused(monkeypatch, url):
    _resolve_to(monkeypatch, "93.184.216.34")
    assert not nf.is_web_url(url)
    with pytest.raises(ValueError):
        nf.check_public_url(url)


def test_percent_escapes_are_still_allowed(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    nf.check_public_url("https://example.com/a%20b%00.mp3?x=1@2")


def test_podcast_feed_drops_ambiguous_enclosures():
    xml = _rss("https://user@example.com/a.mp3", "https://example.com\\a.mp3", "https://example.com/ok.mp3")
    assert [i.url for i in nf.parse_podcast_feed(xml, "P")] == ["https://example.com/ok.mp3"]


# ---------- Pinning: the peer we actually connected to must be public ----------
import http.client
import urllib.request as urllib_request


class _PeerSock:
    def __init__(self, ip):
        self.ip, self.closed = ip, False

    def getpeername(self):
        return (self.ip, 443, 0, 0) if ":" in self.ip else (self.ip, 443)

    def close(self):
        self.closed = True


def _fake_connect(ip):
    def connect(self):
        self.sock = _PeerSock(ip)
    return connect


@pytest.mark.parametrize("cls, base", [("_PinnedHTTPConnection", http.client.HTTPConnection),
                                       ("_PinnedHTTPSConnection", http.client.HTTPSConnection)])
def test_pinned_connection_refuses_a_private_peer(monkeypatch, cls, base):
    monkeypatch.setattr(base, "connect", _fake_connect("10.0.0.5"))
    conn = getattr(nf, cls)("feeds.example.com")
    with pytest.raises(ValueError):
        conn.connect()
    assert conn.sock is None or conn.sock.closed


@pytest.mark.parametrize("ip", ["127.0.0.1", "::1", "::ffff:192.168.1.1", "fe80::1%5"])
def test_pinned_connection_refuses_local_peers(monkeypatch, ip):
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _fake_connect(ip))
    with pytest.raises(ValueError):
        nf._PinnedHTTPSConnection("feeds.example.com").connect()


@pytest.mark.parametrize("cls, base", [("_PinnedHTTPConnection", http.client.HTTPConnection),
                                       ("_PinnedHTTPSConnection", http.client.HTTPSConnection)])
def test_pinned_connection_allows_a_public_peer(monkeypatch, cls, base):
    monkeypatch.setattr(base, "connect", _fake_connect("93.184.216.34"))
    conn = getattr(nf, cls)("feeds.example.com")
    conn.connect()
    assert not conn.sock.closed


def test_web_opener_uses_pinned_handlers():
    opener = nf._web_opener(nf._PublicRedirect())
    kinds = {type(h) for h in opener.handlers}
    assert nf._PinnedHTTPHandler in kinds and nf._PinnedHTTPSHandler in kinds
    assert urllib_request.HTTPHandler not in kinds and urllib_request.HTTPSHandler not in kinds


# ---------- Resolving podcast redirect chains (fake connections, no network) ----------
class _FakeSock:
    def __init__(self, data):
        import io
        self._f = io.BytesIO(data)

    def makefile(self, *a, **k):
        return self._f


def _fake_web(monkeypatch, routes, log):
    """routes: {(method, 'host/path'): (status, {headers})}; log collects (method, url, headers)."""
    class Conn:
        def __init__(self, host, timeout=None, **kw):
            self.host, self.sock = host, None

        def set_debuglevel(self, *a):
            pass

        def set_tunnel(self, *a, **k):
            pass

        def request(self, method, selector, body=None, headers=None, **kw):
            self.method, self.key = method, self.host + selector
            log.append((method, self.key, dict(headers or {})))

        def getresponse(self):
            status, headers = routes.get((self.method, self.key), (404, {}))
            raw = f"HTTP/1.1 {status} X\r\n" + "".join(f"{k}: {v}\r\n" for k, v in headers.items())
            raw += "Content-Length: 0\r\n\r\n"
            r = http.client.HTTPResponse(_FakeSock(raw.encode()), method=self.method)
            r.begin()
            return r

        def close(self):
            pass

    monkeypatch.setattr(nf, "_PinnedHTTPConnection", Conn)
    monkeypatch.setattr(nf, "_PinnedHTTPSConnection", Conn)


def test_resolve_follows_public_redirects_to_the_final_url(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    log = []
    _fake_web(monkeypatch, {
        ("HEAD", "pfx.example/e/media.example/ep.mp3"): (302, {"Location": "https://media.example/ep.mp3"}),
        ("HEAD", "media.example/ep.mp3"): (301, {"Location": "https://cdn.example/x/ep.mp3?t=1"}),
        ("HEAD", "cdn.example/x/ep.mp3?t=1"): (200, {}),
    }, log)
    chain = nf._resolve_redirects("https://pfx.example/e/media.example/ep.mp3")
    assert chain == ["https://pfx.example/e/media.example/ep.mp3", "https://media.example/ep.mp3",
                     "https://cdn.example/x/ep.mp3?t=1"]
    assert nf.resolve_media_url("https://pfx.example/e/media.example/ep.mp3") == "https://cdn.example/x/ep.mp3?t=1"
    assert all(m == "HEAD" for m, _, _ in log)


def test_resolve_refuses_a_redirect_to_this_pc(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    log = []
    _fake_web(monkeypatch, {("HEAD", "pfx.example/ep.mp3"): (302, {"Location": "http://127.0.0.1:8765/api/x"})}, log)
    with pytest.raises(ValueError):
        nf.resolve_media_url("https://pfx.example/ep.mp3")
    assert [k for _, k, _ in log] == ["pfx.example/ep.mp3"]


def test_resolve_falls_back_to_a_ranged_get_when_head_is_refused(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    log = []
    _fake_web(monkeypatch, {
        ("HEAD", "pfx.example/ep.mp3"): (405, {}),
        ("GET", "pfx.example/ep.mp3"): (302, {"Location": "https://cdn.example/ep.mp3"}),
        ("GET", "cdn.example/ep.mp3"): (206, {"Content-Range": "bytes 0-0/1000"}),
    }, log)
    assert nf.resolve_media_url("https://pfx.example/ep.mp3") == "https://cdn.example/ep.mp3"
    gets = [h for m, _, h in log if m == "GET"]
    assert len(gets) == 2 and all(h.get("Range") == "bytes=0-0" for h in gets)


def test_resolve_refuses_more_than_ten_hops(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    routes = {("HEAD", f"r.example/{n}"): (302, {"Location": f"https://r.example/{n + 1}"}) for n in range(11)}
    routes[("HEAD", "r.example/11")] = (200, {})
    _fake_web(monkeypatch, routes, [])
    with pytest.raises(ValueError):
        nf.resolve_media_url("https://r.example/0")
    del routes[("HEAD", "r.example/10")]
    routes[("HEAD", "r.example/10")] = (200, {})
    assert nf.resolve_media_url("https://r.example/0") == "https://r.example/10"


def test_resolve_reports_http_errors_as_value_error(monkeypatch):
    _resolve_to(monkeypatch, "93.184.216.34")
    _fake_web(monkeypatch, {}, [])   # everything 404s
    with pytest.raises(ValueError):
        nf.resolve_media_url("https://pfx.example/ep.mp3")


def test_resolve_checks_the_first_url(monkeypatch):
    _resolve_to(monkeypatch, "10.0.0.1")
    _fake_web(monkeypatch, {}, [])
    monkeypatch.setattr(nf, "_web_opener", lambda *a: pytest.fail("opened a non-public URL"))
    with pytest.raises(ValueError):
        nf.resolve_media_url("https://pfx.example/ep.mp3")
