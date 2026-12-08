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
