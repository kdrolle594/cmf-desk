"""The watch accelerometer, read with the read-only factory-shell query `AT GETGSENSOR`.

There is no motion stream: each query returns one reading, and the reading itself refreshes at
only about 5 Hz (Stage 1 notes). The reply format is not confirmed yet, so `parse` takes the
first three numbers after the command word. `gsensor_probe.py` records real replies.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Awaitable, Callable

log = logging.getLogger("gsensor")

QUERY = "GETGSENSOR"
MIN_INTERVAL = 0.2        # never more than 5 queries a second: the reading doesn't refresh faster
ERROR_BACKOFF = 1.0
_NUM = re.compile(r"[-+]?\d+(?:\.\d+)?")


def parse(reply: str) -> tuple[float, float, float] | None:
    """`(x, y, z)` from a GETGSENSOR reply, or None if it holds fewer than three numbers."""
    if not reply:
        return None
    text = reply.replace(QUERY, " ").replace("OK", " ")
    nums = _NUM.findall(text)
    if len(nums) < 3:
        return None
    x, y, z = (float(n) for n in nums[:3])
    if x == y == z == 0:
        return None           # no gravity at all: not a real reading
    return x, y, z


Sample = tuple[float, float, float, float]   # (t, x, y, z)
STOP_WAIT = 1.0


class Poller:
    """Polls GETGSENSOR while started, one query in flight at a time, and hands each reading to
    `on_sample`. Errors (watch offline, timeout) back off and retry until stopped."""

    def __init__(self, query: Callable[[str], Awaitable[str]], on_sample: Callable[[Sample], None],
                 on_status: Callable[[str], None] | None = None,
                 interval: float = MIN_INTERVAL, clock: Callable[[], float] = time.monotonic):
        self._query = query
        self._on_sample = on_sample
        self._on_status = on_status or (lambda _s: None)
        self.interval = max(interval, MIN_INTERVAL)
        self._clock = clock
        self._task: asyncio.Task | None = None
        self.status = "stopped"        # stopped | reading | waiting (no reply / watch offline)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.running:
            self._task = asyncio.create_task(self._run())

    async def stop(self, wait: float = STOP_WAIT) -> None:
        """Stop polling. Waits at most `wait` seconds for a query in flight to give up, so a
        Bluetooth write that won't cancel quickly can't hold up the caller."""
        t, self._task = self._task, None
        if t:
            t.cancel()
            await asyncio.wait({t}, timeout=wait)
        self._set("stopped")

    def _set(self, status: str) -> None:
        if status != self.status:
            self.status = status
            self._on_status(status)

    async def _run(self) -> None:
        while True:
            began = self._clock()
            try:
                xyz = parse(await self._query(QUERY))
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.debug("GETGSENSOR failed: %s", e)
                xyz = None
            if xyz is None:
                self._set("waiting")
                await asyncio.sleep(ERROR_BACKOFF)
                continue
            self._set("reading")
            self._on_sample((self._clock(), *xyz))
            await asyncio.sleep(max(0.0, self.interval - (self._clock() - began)))
