"""Plays podcast audio in the background through a hidden Windows MediaPlayer."""
import asyncio
import logging
import sys
from typing import Callable

from .newsfeeds import is_web_url

log = logging.getLogger("podcastplayer")


class PodcastPlayer:
    def __init__(self) -> None:
        self.on_ended: Callable[[], None] | None = None
        self._player = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _ensure(self):
        if self._player is None:
            from winrt.windows.media.playback import MediaPlayer
            self._loop = asyncio.get_running_loop()
            self._player = MediaPlayer()
            self._player.command_manager.is_enabled = False  # keep out of Windows' media controls
            self._player.volume = 1.0  # master volume sets the loudness
            self._player.add_media_ended(self._media_ended)
        return self._player

    def _media_ended(self, sender, args) -> None:
        # Raised on a winrt thread.
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._fire_ended)

    def _fire_ended(self) -> None:
        if self.on_ended:
            self.on_ended()

    async def play(self, url: str) -> None:
        if not is_web_url(url):   # never hand file: or UNC paths to the media loader
            raise ValueError("podcast URLs must be http(s)")
        if sys.platform != "win32":
            return
        from winrt.windows.foundation import Uri
        from winrt.windows.media.core import MediaSource
        player = self._ensure()
        player.source = MediaSource.create_from_uri(Uri(url))
        player.play()

    async def pause(self) -> None:
        if self._player is not None:
            self._player.pause()

    async def resume(self) -> None:
        if self._player is not None:
            self._player.play()

    async def stop(self) -> None:
        if self._player is not None:
            self._player.pause()
            self._player.source = None

    def position(self) -> float:
        if self._player is None:
            return 0.0
        try:
            return self._player.position.total_seconds()
        except Exception:
            return 0.0

    def duration(self) -> float | None:
        if self._player is None:
            return None
        try:
            session = self._player.playback_session
            total = session.natural_duration.total_seconds()
            return total if total > 0 else None
        except Exception:
            return None
