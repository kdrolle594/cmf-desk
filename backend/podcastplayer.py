"""Plays podcast audio in the background through a hidden Windows MediaPlayer."""
import asyncio
import logging
import sys
from typing import Callable

from .newsfeeds import is_public_host, is_web_url, resolve_media_url

log = logging.getLogger("podcastplayer")


def _check_uri(uri) -> None:
    """Raise ValueError unless a WinRT Uri is http(s) to a public host. Resolves DNS."""
    if (uri.scheme_name or "").lower() not in ("http", "https") or not is_public_host(uri.host):
        raise ValueError("refusing a URL that points at this PC or the local network")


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
        """Play url, refusing anything that reaches this PC or the local network.

        MediaPlayer follows redirects by itself, unchecked, so the chain is resolved first
        (every hop checked as public) and MediaPlayer is handed the final URL. Residual risks:
        if the server answers MediaPlayer differently (another redirect from the final URL),
        MediaPlayer follows it unchecked; and MediaPlayer resolves DNS itself, so its connection
        can't be pinned to the checked address without proxying the stream through us.
        """
        if not is_web_url(url):   # never hand file: or UNC paths to the media loader
            raise ValueError("podcast URLs must be http(s)")
        self._gen += 1   # the current source is being replaced: its events are stale from here
        gen = self._gen
        try:
            final = await asyncio.to_thread(resolve_media_url, url)   # every hop public (network)
            if not is_web_url(final):
                raise ValueError("podcast URL redirects to a URL that isn't plain http(s)")
            if gen != self._gen:
                return   # stopped or replaced while the redirects were followed
            if sys.platform != "win32":
                return
            uri = self._uri(final)
            # Check the host as WinRT parsed it, since that's what MediaPlayer fetches.
            await asyncio.to_thread(_check_uri, uri)
        except ValueError:
            if gen == self._gen:
                await self.stop()   # don't leave the old source playing with its events ignored
            raise
        if gen != self._gen:
            return   # stopped or replaced while the host was checked
        self._open(uri)

    @staticmethod
    def _uri(url: str):
        from winrt.windows.foundation import Uri
        try:
            return Uri(url)
        except Exception as e:   # winrt raises OSError for a malformed URI
            raise ValueError(f"not a valid podcast URL: {e}") from None

    def _open(self, uri) -> None:
        from winrt.windows.media.core import MediaSource
        player = self._ensure()
        player.source = MediaSource.create_from_uri(uri)   # the same Uri that was checked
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
