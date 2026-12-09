"""Reads what Windows is playing (any app using the system media controls) and the master volume."""
import asyncio
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Awaitable, Callable

log = logging.getLogger("nowplaying")
logging.getLogger("comtypes").setLevel(logging.WARNING)
VOLUME_MAX = 15


@dataclass(frozen=True)
class Snapshot:
    playing: bool | None   # None = nothing playing
    track: str
    artist: str
    volume: int            # 0..VOLUME_MAX


def _com_init() -> None:
    import comtypes
    comtypes.CoInitialize()


# pycaw/comtypes put the thread that imports them into COM "GUI" mode, which breaks Bleak's
# Bluetooth callbacks on the event-loop thread. So all volume reads live on this one thread.
_com_thread = ThreadPoolExecutor(max_workers=1, initializer=_com_init)


def _read_volume() -> int:
    from pycaw.pycaw import AudioUtilities
    level = AudioUtilities.GetSpeakers().EndpointVolume.GetMasterVolumeLevelScalar()
    return round(level * VOLUME_MAX)


def stepped_level(scalar: float, delta: int) -> float:
    """Windows volume scalar after moving `delta` watch levels from the nearest level."""
    level = min(VOLUME_MAX, max(0, round(scalar * VOLUME_MAX) + delta))
    return level / VOLUME_MAX


def _step_volume(delta: int) -> None:
    from pycaw.pycaw import AudioUtilities
    ev = AudioUtilities.GetSpeakers().EndpointVolume
    ev.SetMasterVolumeLevelScalar(stepped_level(ev.GetMasterVolumeLevelScalar(), delta), None)


async def step_volume(delta: int) -> None:
    """Move the PC volume by whole watch levels, so the watch's bar and Windows agree."""
    await asyncio.get_running_loop().run_in_executor(_com_thread, _step_volume, delta)


def _set_volume(level: int) -> None:
    from pycaw.pycaw import AudioUtilities
    level = min(VOLUME_MAX, max(0, int(level)))
    AudioUtilities.GetSpeakers().EndpointVolume.SetMasterVolumeLevelScalar(level / VOLUME_MAX, None)


async def get_volume() -> int:
    """The PC master volume on the watch's 0..VOLUME_MAX scale."""
    return await asyncio.get_running_loop().run_in_executor(_com_thread, _read_volume)


async def set_volume(level: int) -> None:
    """Sets the PC master volume to a watch level (0..VOLUME_MAX)."""
    await asyncio.get_running_loop().run_in_executor(_com_thread, _set_volume, level)


async def _volume() -> int:
    try:
        return await asyncio.get_running_loop().run_in_executor(_com_thread, _read_volume)
    except Exception:
        return 0


async def snapshot() -> Snapshot:
    if sys.platform != "win32":
        return Snapshot(None, "", "", 0)
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as Manager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
    vol = await _volume()
    session = (await Manager.request_async()).get_current_session()
    if session is None:
        return Snapshot(None, "", "", vol)
    props = await session.try_get_media_properties_async()
    playing = session.get_playback_info().playback_status == Status.PLAYING
    return Snapshot(playing, props.title or "", props.artist or "", vol)


async def pause_others(skip_title: str | None = None, sessions=None) -> int:
    """Pauses every playing media session except the one titled `skip_title`. Returns how many."""
    if sessions is None:
        if sys.platform != "win32":
            return 0
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
        sessions = list((await Manager.request_async()).get_sessions())
    from winrt.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
    paused = 0
    for session in sessions:
        try:
            if session.get_playback_info().playback_status != Status.PLAYING:
                continue
            props = await session.try_get_media_properties_async()
            if skip_title and (props.title or "") == skip_title:
                continue
            await session.try_pause_async()
            paused += 1
        except Exception as e:
            log.debug("pausing a media session failed: %s", e)
    return paused


async def run(cb: Callable[[Snapshot], Awaitable[None]], read=snapshot, interval: float = 1.0,
              wake: asyncio.Event | None = None) -> None:
    """Polls `read` and calls `cb` whenever the snapshot changes. Setting `wake` polls right away.
    This is the only path that pushes to the watch, so updates never race each other."""
    wake = wake or asyncio.Event()
    last = None
    while True:
        try:
            s = await read()
            if s != last:
                last = s
                await cb(s)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.debug("now-playing read failed: %s", e)
        try:
            await asyncio.wait_for(wake.wait(), interval)
        except asyncio.TimeoutError:
            pass
        wake.clear()
