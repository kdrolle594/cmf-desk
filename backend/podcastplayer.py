"""Plays podcast audio in the background through a hidden Windows MediaPlayer."""
import asyncio
import logging
import sys
from typing import Callable

from .newsfeeds import check_public_url, is_web_url

log = logging.getLogger("podcastplayer")


class PodcastPlayer:
    def __init__(self) -> None:
        self.on_ended: Callable[[], None] | None = None
        self.on_failed: Callable[[], None] | None = None
        self._player = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._gen = 0   # bumped by play() and stop(); events from an older source are ignored

    def _ensure(self):
        if self._player is None:
            from winrt.windows.media.playback import MediaPlayer
            self._loop = asyncio.get_running_loop()
            self._player = MediaPlayer()
            self._player.command_manager.is_enabled = False  # keep out of Windows' media controls
            self._player.volume = 1.0  # master volume sets the loudness
            self._player.add_media_ended(self._media_ended)
            self._player.add_media_failed(self._media_failed)   # 404, lost network, bad codec
        return self._player

    # MediaEnded / MediaFailed are raised on a winrt thread: note which source they belong
    # to (the generation now) and hand them to the event loop.

    def _media_ended(self, sender, args) -> None:
        self._post("on_ended", self._gen)

    def _media_failed(self, sender, args) -> None:
        try:
            why = args.error_message
        except Exception:
            why = ""
        log.warning("podcast stream failed: %s", why)
        self._post("on_failed", self._gen)

    def _post(self, kind: str, gen: int) -> None:
        if self._loop is not None:
            self._loop.call_soon_threadsafe(self._fire, kind, gen)

    def _fire(self, kind: str, gen: int) -> None:
        if gen != self._gen:
            return   # the source it came from has been replaced or stopped since
        cb = getattr(self, kind)
        if cb:
            cb()

    async def play(self, url: str) -> None:
        if not is_web_url(url):   # never hand file: or UNC paths to the media loader
            raise ValueError("podcast URLs must be http(s)")
        self._gen += 1   # the current source is being replaced: its events are stale from here
        gen = self._gen
        try:
            await asyncio.to_thread(check_public_url, url)   # no local/LAN hosts (resolves DNS)
        except ValueError:
            await self.stop()   # don't leave the old source playing with its events ignored
            raise
        if gen != self._gen:
            return   # stopped or replaced while the host was checked
        if sys.platform != "win32":
            return
        self._open(url)

    def _open(self, url: str) -> None:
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
        self._gen += 1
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
