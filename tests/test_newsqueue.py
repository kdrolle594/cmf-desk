from backend.newsfeeds import Item
from backend.newsqueue import build_queue, next_playable

NOW = 1_000_000.0
H = 3600.0


def pod(src, id_, age_h, kind="podcast"):
    return Item(id_, src, kind, id_, f"http://a/{id_}.mp3", NOW - age_h * H, 600)


def yt(src, id_, age_h, short):
    return Item(id_, src, "youtube", id_, id_, NOW - age_h * H, 60, short)


def ids(q):
    return [i.id for i in q]


def test_one_episode_per_podcast():
    src = {"P": [pod("P", "old", 5), pod("P", "new", 1)]}
    assert ids(build_queue(src, {}, set(), NOW)) == ["new"]


def test_youtube_mode_filters():
    items = [yt("Y", "s", 1, True), yt("Y", "f", 2, False), yt("Y", "u", 3, None)]
    src = {"Y": items}
    assert ids(build_queue(src, {"Y": "shorts"}, set(), NOW)) == ["s"]
    assert ids(build_queue(src, {"Y": "full"}, set(), NOW)) == ["f"]
    assert ids(build_queue(src, {"Y": "mixed"}, set(), NOW)) == ["s", "f", "u"]
    assert ids(build_queue(src, {}, set(), NOW)) == ["s", "f", "u"]


def test_per_channel_cap_and_age():
    items = [yt("Y", f"v{i}", i + 1, False) for i in range(8)]
    items.append(yt("Y", "stale", 30, False))
    q = build_queue({"Y": items}, {}, set(), NOW)
    assert ids(q) == ["v0", "v1", "v2", "v3", "v4"]
    q = build_queue({"Y": items}, {}, set(), NOW, per_channel=2)
    assert ids(q) == ["v0", "v1"]
    assert build_queue({"P": [pod("P", "old", 25)]}, {}, set(), NOW) == []


def test_round_robin_interleaves():
    cnn = [yt("CNN", f"c{i}", i + 1, False) for i in range(5)]
    zns = [yt("ZNS", f"z{i}", i + 1.5, False) for i in range(2)]
    q = build_queue({"ZNS": zns, "CNN": cnn}, {}, set(), NOW)
    assert ids(q) == ["c0", "z0", "c1", "z1", "c2", "c3", "c4"]


def test_played_items_dropped():
    src = {"P": [pod("P", "new", 1), pod("P", "old", 5)]}
    assert build_queue(src, {}, {"new"}, NOW) == []
    cnn = [yt("CNN", "a", 1, False), yt("CNN", "b", 2, False)]
    assert ids(build_queue({"CNN": cnn}, {}, {"a"}, NOW)) == ["b"]


def test_next_playable_skips_video_without_page():
    q = [yt("Y", "v", 1, False), pod("P", "p", 2)]
    assert next_playable(q, True).id == "v"
    assert next_playable(q, False).id == "p"
    assert next_playable([q[0]], False) is None
    assert next_playable([], True) is None
