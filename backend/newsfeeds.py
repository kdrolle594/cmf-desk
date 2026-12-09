"""Feed parsing for Essential News: YouTube Atom feeds, podcast RSS, Shorts check, channel lookup."""
import asyncio
import re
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


def is_web_url(url: str, https_only: bool = False) -> bool:
    """True for an absolute http(s) URL with a host (never file:, UNC paths or other schemes)."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    schemes = ("https",) if https_only else ("http", "https")
    return u.scheme.lower() in schemes and bool(u.hostname)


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
        url = enc.get("url", "") if enc is not None else ""
        if not is_web_url(url):   # feeds are third-party: no file:, UNC or other schemes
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
def _web_opener(redirects: urllib.request.HTTPRedirectHandler) -> urllib.request.OpenerDirector:
    """An opener with only HTTP(S) handlers: no file:, ftp: or data: URLs, even via redirects."""
    opener = urllib.request.OpenerDirector()
    for h in (urllib.request.ProxyHandler(), urllib.request.UnknownHandler(),
              urllib.request.HTTPHandler(), urllib.request.HTTPSHandler(),
              urllib.request.HTTPDefaultErrorHandler(), redirects,
              urllib.request.HTTPErrorProcessor()):
        opener.add_handler(h)
    return opener


def _check(url: str) -> None:
    if not is_web_url(url):
        raise ValueError("only http(s) URLs can be fetched")


def _fetch_text(url: str) -> str:
    _check(url)
    req = urllib.request.Request(url, headers=_UA)
    with _web_opener(urllib.request.HTTPRedirectHandler()).open(req, timeout=15) as r:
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


async def fetch_text(url: str) -> str:
    return await asyncio.to_thread(_fetch_text, url)


async def head_status(url: str) -> int:
    return await asyncio.to_thread(_head_status, url)
