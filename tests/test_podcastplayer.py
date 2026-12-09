import asyncio

import pytest

from backend.podcastplayer import PodcastPlayer


@pytest.mark.parametrize("url", ["file:///C:/x.mp3", r"\host\share\x.mp3", "smb://h/x.mp3", ""])
def test_play_refuses_non_http(url):
    with pytest.raises(ValueError):
        asyncio.run(PodcastPlayer().play(url))
