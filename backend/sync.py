"""Runs health syncs through Watch and stores the packets in HealthDB.

Every data packet is written to raw_packet first, then parsed and upserted. A sync ends on
ACK_1=02 ("done"), on disconnect, after `timeout` seconds with no packet, or after `max_s` in
all; the last three keep what was stored and mark the sync "partial".
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import Counter
from pathlib import Path
from typing import Awaitable, Callable

from .healthdb import HealthDB
from .healthparse import parse, parse_log_lines
from .protocol import SYNC_DATA_CODES, Cmd

log = logging.getLogger("sync")


class Syncer:
    def __init__(self, watch, db: HealthDB) -> None:
        self.watch, self.db = watch, db
        self._lock = asyncio.Lock()
        self._sync_id: int | None = None
        self._since: int | None = None
        self._counts: Counter = Counter()
        self._packets = 0
        self._done: asyncio.Event | None = None
        self._finished_ok = False
        self.on_done: Callable[[dict], Awaitable[None]] | None = None  # after each real sync
        watch.on_packet = self.on_packet

    @property
    def running(self) -> bool:
        return self._lock.locked()

    # ---- inputs from Watch ----
    def _ingest(self, sync_id: int | None, cmd: Cmd | None, c1: int, c2: int,
                payload: bytes) -> dict[str, int]:
        self.db.add_raw(sync_id, c1, c2, payload)   # persist before parsing
        if cmd is None:
            return {}
        try:
            return self.db.store(parse(cmd, payload))
        except Exception:
            log.exception("storing %s failed (raw packet kept)", cmd.name)
            return {}

    def on_packet(self, cmd: Cmd | None, c1: int, c2: int, payload: bytes) -> None:
        """Called by Watch for every sync data packet, also ones outside a sync we started."""
        self._packets += 1
        self._counts.update(self._ingest(self._sync_id, cmd, c1, c2, payload))

    def handle_event(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "sync_since":
            self._since = event.get("ts")
        elif kind == "sync" and event.get("stage") == "done" and self._done:
            self._finished_ok = True
            self._done.set()
        elif kind == "state" and event.get("state") == "disconnected" and self._done:
            self._done.set()

    # ---- running ----
    async def run(self, timeout: float = 60, max_s: float = 900) -> dict:
        if self.watch.state != "connected":
            return {"status": "offline", "counts": {}}
        if self._lock.locked():
            return {"status": "busy", "counts": {}}
        async with self._lock:
            self._done = asyncio.Event()
            self._finished_ok = False
            self._since, self._counts, self._packets = None, Counter(), 0
            self._sync_id = self.db.start_sync()
            try:
                await self.watch.fetch_activity()
                await self._wait_done(timeout, max_s)
            except Exception as e:
                log.warning("sync failed: %s", e)
            status = "ok" if self._finished_ok else ("partial" if self._packets else "failed")
            counts = dict(self._counts)
            self.db.finish_sync(self._sync_id, status, self._since, counts)
            self._sync_id, self._done = None, None
        res = {"status": status, "counts": counts}
        if self.on_done:
            try:
                await self.on_done(res)
            except Exception:
                log.exception("on_done failed")
        return res

    async def _wait_done(self, idle: float, max_s: float) -> None:
        """Wait for the end of the sync; give up after `idle` s without a packet or `max_s`."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max_s
        seen = -1
        while not self._done.is_set():
            left = deadline - loop.time()
            if left <= 0:
                log.info("sync stopped after %ss with %d packets", max_s, self._packets)
                return
            if self._packets == seen:
                log.info("sync idle for %ss after %d packets", idle, self._packets)
                return
            seen = self._packets
            try:
                await asyncio.wait_for(self._done.wait(), min(idle, left))
            except asyncio.TimeoutError:
                pass

    async def scheduler(self, wake: asyncio.Event, every: float = 1800,
                        settle: float = 0) -> None:
        """Sync when woken (the server sets `wake` on connect) and every `every` seconds.
        `settle` waits a little after waking so post-connect commands go first."""
        while True:
            try:
                await asyncio.wait_for(wake.wait(), every)
            except asyncio.TimeoutError:
                pass
            wake.clear()
            if self.watch.state != "connected":
                continue
            await asyncio.sleep(settle)
            try:
                res = await self.run()
                log.info("sync %s %s", res["status"], res["counts"])
            except Exception:
                log.exception("scheduled sync crashed")

    # ---- import of debug logs (the first sync predates the database) ----
    def import_logs(self, folder: Path) -> int:
        folder = Path(folder)
        if not folder.is_dir():
            return 0
        done = set(json.loads(self.db.get_meta("imported_logs") or "[]"))
        created = 0
        for f in sorted(folder.glob("*.log")):
            if f.name in done:
                continue
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            since, counts, packets = None, Counter(), []
            for cmd, c1, c2, payload in parse_log_lines(lines):
                if cmd == Cmd.ACTIVITY_FETCH_ACK_2 and since is None and len(payload) >= 4:
                    since = int.from_bytes(payload[:4], "little")
                elif (c1, c2) in SYNC_DATA_CODES:
                    packets.append((cmd, c1, c2, payload))
            if packets:
                sid = self.db.start_sync()
                for pkt in packets:
                    counts.update(self._ingest(sid, *pkt))
                self.db.finish_sync(sid, "imported", since, dict(counts))
                created += 1
                log.info("imported %s: %s", f.name, dict(counts))
            done.add(f.name)
            self.db.set_meta("imported_logs", json.dumps(sorted(done)))
        return created
