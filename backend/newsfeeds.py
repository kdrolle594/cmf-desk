"""Feed parsing for Essential News: YouTube Atom feeds, podcast RSS, Shorts check, channel lookup."""
import asyncio
import http.client
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Callable

_UA = {"User-Agent": "cmf-desk"}
YT_FEED = "https://www.youtube.com/feeds/videos.xml?channel_id={}"
_ATOM = "{http://www.w3.org/2005/Atom}"
_YT = "{http://www.youtube.com/xml/schemas/2015}"
_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"


@dataclass(frozen=True)
class Item:
    id: str
    source: str
    kind: str                  # "podcast" | "youtube"
    title: str
    url: str                   # audio URL or video id
    published: float           # epoch seconds
    duration: int | None
    is_short: bool | None = None


# Characters that different URL parsers (urllib, WinRT's Uri, WinINet) treat differently:
# backslashes, any whitespace, raw control characters. Percent-escapes such as %00 are fine.
_AMBIGUOUS = re.compile(r"[\\\s\x00-\x1f\x7f-\x9f]")


def is_web_url(url: str, https_only: bool = False) -> bool:
    """True for an absolute http(s) URL with a host (never file:, UNC paths or other schemes).

    Also strict about syntax, so every parser agrees on the host: no backslash, whitespace,
    control character or userinfo (user:pass@) anywhere.
    """
    if not isinstance(url, str) or _AMBIGUOUS.search(url):
        return False
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    schemes = ("https",) if https_only else ("http", "https")
    return u.scheme.lower() in schemes and bool(u.hostname) and "@" not in u.netloc


# ---------- Public-host check (feeds are third-party: keep them off this PC and the LAN) ----------
_LOCAL_NAMES = ("localhost",)
_LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa")
_CGNAT = ipaddress.ip_network("100.64.0.0/10")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NUM = re.compile(r"(0x[0-9a-f]*|[0-9]+)\Z")


def is_public_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        inner = (ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
                 or (ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF) if ip in _NAT64 else None))
        if inner is not None and not is_public_ip(inner):
            return False
    return not (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified or ip in _CGNAT) and ip.is_global


def _ipv4_number(host: str) -> ipaddress.IPv4Address | None:
    """Parse inet_aton-style forms (2130706433, 0x7f000001, 0x7f.1, 0177.0.0.1, 127.1); None if invalid."""
    parts = host.split(".")
    if len(parts) > 4 or not all(_NUM.match(p) for p in parts):
        return None
    try:
        nums = [int(p, 16) if p.startswith("0x") else int(p, 8) if len(p) > 1 and p[0] == "0" else int(p)
                for p in (q if q != "0x" else "0x0" for q in parts)]
    except ValueError:
        return None
    *head, last = nums
    if any(n > 255 for n in head) or last >= 256 ** (5 - len(nums)):
        return None
    value = 0
    for n in head:
        value = value * 256 + n
    return ipaddress.IPv4Address(value * 256 ** (5 - len(nums)) + last)


def _literal_ip(host: str):
    """The address an IP-literal host names; False if it looks numeric but is not a valid address; None for names."""
    try:
        return ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        pass
    if _NUM.match(host.rsplit(".", 1)[-1]):   # a numeric last label means an IPv4 address to browsers/WinINet
        return _ipv4_number(host) or False
    return None


def is_public_host(host: str, resolve: bool = True) -> bool:
    """False for IP literals and names that point at this PC or the local network.

    With resolve, a hostname must also resolve, and every address it resolves to must be public.
    """
    host = (host or "").strip().strip("[]").lower().rstrip(".")
    if not host:
        return False
    ip = _literal_ip(host)
    if ip is False:
        return False
    if ip is not None:
        return is_public_ip(ip)
    if host in _LOCAL_NAMES or host.endswith(_LOCAL_SUFFIXES):
        return False
    if not resolve:
        return True
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return False
    addrs = set()
    for info in infos:
        try:
            addrs.add(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]))
        except ValueError:
            return False
    return bool(addrs) and all(is_public_ip(a) for a in addrs)


def is_public_url(url: str, resolve: bool = True) -> bool:
    """An http(s) URL whose host is public (see is_public_host). Blocking when resolve is True."""
    if not is_web_url(url):
        return False
    try:
        host = urllib.parse.urlsplit(url).hostname
    except ValueError:
        return False
    return is_public_host(host, resolve=resolve)


def check_public_url(url: str) -> None:
    """Raise ValueError unless url is http(s) to a public host. Resolves DNS: call off the event loop."""
    if not is_public_url(url):
        raise ValueError("refusing a URL that points at this PC or the local network")


def _text(el, tag: str) -> str:
    child = el.find(tag)
    return (child.text or "").strip() if child is not None else ""


def parse_youtube_feed(xml: str, source: str) -> list[Item]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    items = []
    for e in root.iter(_ATOM + "entry"):
        vid = _text(e, _YT + "videoId")
        if not vid:
            continue
        try:
            ts = datetime.fromisoformat(_text(e, _ATOM + "published")).timestamp()
        except ValueError:
            continue
        items.append(Item(f"yt:{vid}", source, "youtube", _text(e, _ATOM + "title"), vid, ts, None))
    return sorted(items, key=lambda i: i.published, reverse=True)


def _duration(s: str) -> int | None:
    try:
        parts = [int(p) for p in s.strip().split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3:
        return None
    total = 0
    for p in parts:
        total = total * 60 + p
    return total


def parse_podcast_feed(xml: str, source: str) -> list[Item]:
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return []
    items = []
    for e in root.iter("item"):
        enc = e.find("enclosure")
        url = (enc.get("url") or "").strip() if enc is not None else ""
        if not is_public_url(url, resolve=False):   # third-party: no file:/UNC, no local/LAN hosts
            continue
        try:
            dt = parsedate_to_datetime(_text(e, "pubDate"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ts = dt.timestamp()
        except (TypeError, ValueError):
            continue
        guid = _text(e, "guid") or url
        dur = _duration(_text(e, _ITUNES + "duration")) if e.find(_ITUNES + "duration") is not None else None
        items.append(Item(f"pod:{guid}", source, "podcast", _text(e, "title"), url, ts, dur))
    return sorted(items, key=lambda i: i.published, reverse=True)


def is_short(video_id: str, head: Callable[[str], int], cache: dict[str, bool]) -> bool:
    """A video is a Short when /shorts/<id> answers 200 itself (non-Shorts redirect to /watch)."""
    if video_id not in cache:
        cache[video_id] = head(f"https://www.youtube.com/shorts/{video_id}") == 200
    return cache[video_id]


_CHANNEL_RES = (re.compile(r'"channelId":"(UC[\w-]+)"'),
                re.compile(r'<meta\s+itemprop="identifier"\s+content="(UC[\w-]+)"'))


def channel_id_from_html(html: str) -> str | None:
    hits = [m for m in (r.search(html) for r in _CHANNEL_RES) if m]
    return min(hits, key=lambda m: m.start()).group(1) if hits else None


# ---------- HTTP (blocking; run in a thread) ----------
def _check_peer(conn: http.client.HTTPConnection) -> None:
    """Pin to what we checked: the address actually connected to must be public.

    The hostname check resolves DNS once and the connection resolves it again, so a rebinding
    name could answer public then private; checking the connected socket closes that gap.
    """
    if conn._tunnel_host:   # CONNECT through a proxy: the peer is the proxy (see _PinnedHandler)
        return
    try:
        ip = ipaddress.ip_address(str(conn.sock.getpeername()[0]).split("%", 1)[0])
        ok = is_public_ip(ip)
    except (OSError, ValueError, AttributeError, IndexError):
        ok = False
    if not ok:
        conn.close()
        raise ValueError("refusing a connection to this PC or the local network")


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        _check_peer(self)


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        super().connect()   # TCP + TLS with the original hostname for SNI and certificate checks
        _check_peer(self)


def _via_proxy(req: urllib.request.Request) -> bool:
    return req.has_proxy() or bool(req._tunnel_host)


# With a system proxy the connection goes to the proxy, which often lives on the LAN or this PC,
# and the proxy resolves the target itself. There the peer check can't apply: only the hostname
# check (_check, every hop) protects, and DNS rebinding through the proxy remains possible.
class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        cls = http.client.HTTPConnection if _via_proxy(req) else _PinnedHTTPConnection
        return self.do_open(cls, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        cls = http.client.HTTPSConnection if _via_proxy(req) else _PinnedHTTPSConnection
        return self.do_open(cls, req, context=self._context)


def _web_opener(redirects: urllib.request.HTTPRedirectHandler) -> urllib.request.OpenerDirector:
    """An opener with only HTTP(S) handlers: no file:, ftp: or data: URLs, even via redirects.

    Direct connections are pinned to public peers (_check_peer).
    """
    opener = urllib.request.OpenerDirector()
    for h in (urllib.request.ProxyHandler(), urllib.request.UnknownHandler(),
              _PinnedHTTPHandler(), _PinnedHTTPSHandler(),
              urllib.request.HTTPDefaultErrorHandler(), redirects,
              urllib.request.HTTPErrorProcessor()):
        opener.add_handler(h)
    return opener


def _check(url: str) -> None:
    if not is_web_url(url):
        raise ValueError("only http(s) URLs can be fetched")
    check_public_url(url)


_MAX_HOPS = 10


class _PublicRedirect(urllib.request.HTTPRedirectHandler):
    """Follows redirects only to public http(s) hosts, checked on every hop; at most _MAX_HOPS."""
    max_redirections = _MAX_HOPS

    def __init__(self) -> None:
        super().__init__()
        self.hops: list[str] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            self.hops.append(new.full_url)
        return new


def _fetch_text(url: str) -> str:
    _check(url)
    req = urllib.request.Request(url, headers=_UA)
    with _web_opener(_PublicRedirect()).open(req, timeout=15) as r:
        return r.read().decode("utf-8", errors="replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _head_status(url: str) -> int:
    _check(url)
    opener = _web_opener(_NoRedirect())
    try:
        with opener.open(urllib.request.Request(url, headers=_UA, method="HEAD"), timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


_NO_HEAD = (403, 405, 501)   # servers (and GET-signed CDN links) that refuse HEAD


def _resolve_redirects(url: str) -> list[str]:
    """Follow url's redirect chain ourselves, checking every hop; returns [url, hop1, ..., final].

    HEAD first; if the server refuses HEAD, a GET for one byte whose body is never read.
    Raises ValueError on a non-public hop, too many hops, or any HTTP/network failure.
    """
    _check(url)
    for method, extra in (("HEAD", {}), ("GET", {"Range": "bytes=0-0"})):
        redirects = _PublicRedirect()
        req = urllib.request.Request(url, headers={**_UA, **extra}, method=method)
        try:
            with _web_opener(redirects).open(req, timeout=15) as r:
                final = r.geturl()   # closing without reading drops the connection
        except urllib.error.HTTPError as e:
            e.close()
            if method == "HEAD" and e.code in _NO_HEAD:
                continue
            raise ValueError(f"podcast URL answered HTTP {e.code}") from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise ValueError(f"could not reach the podcast URL: {e}") from None
        _check(final)
        return [url, *redirects.hops]
    raise AssertionError("unreachable")


def resolve_media_url(url: str) -> str:
    """The URL url finally redirects to, every hop checked as public (blocking: run in a thread)."""
    return _resolve_redirects(url)[-1]


async def fetch_text(url: str) -> str:
    return await asyncio.to_thread(_fetch_text, url)


async def head_status(url: str) -> int:
    return await asyncio.to_thread(_head_status, url)
