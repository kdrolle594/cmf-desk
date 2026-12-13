"""Pulls AI Recording memos from the watch (mapped from Nothing X, see tools/re/watch-command-catalog.md).

The user presses upload on the watch, which announces the file with RECORDING_ANNOUNCE state 0.
We accept (NEGOTIATE [00]), ask for the file in CHUNK-byte slices (DATA_REQ [offset LE32][length LE32]),
collect RECORDING_DATA messages until each slice is full, then send END [00].
The watch keeps its copy after a transfer, so a file we already have is answered with NEGOTIATE [02].
Each RECORDING_DATA ends with 4 extra bytes that the app drops; we drop them too and record whether
they are a CRC32 of the data.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

from .protocol import Cmd, crc32_le

log = logging.getLogger("recording")

CHUNK = 2048
ACCEPT, REJECT, ALREADY = 0x00, 0x01, 0x02
END_OK = 0x00
STATE_UPLOAD, STATE_RECORDING, STATE_STOPPED = 0, 3, 4

Send = Callable[[Cmd, bytes], Awaitable[None]]
Emit = Callable[[dict], Awaitable[None]]


@dataclass
class Announce:
    state: int
    length: int
    name: str


def parse_announce(p: bytes) -> Announce:
    """[state][total length LE32][file name UTF-8]; state-only events carry just the first byte."""
    length = int.from_bytes(p[1:5], "little") if len(p) >= 5 else 0
    return Announce(p[0] if p else -1, length, p[5:].decode("utf-8", errors="replace"))


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w.-]", "_", name) or time.strftime("rec_%Y%m%d_%H%M%S")


class RecordingPull:
    def __init__(self, send: Send, out_dir: Path, emit: Emit,
                 chunk_timeout: float = 5.0, retries: int = 3, settle: float = 1.0) -> None:
        self.send = send
        self.out_dir = Path(out_dir)
        self.emit = emit
        self.chunk_timeout = chunk_timeout
        self.retries = retries
        self.settle = settle            # pause after NEGOTIATE, in case the watch answers first
        self._q: asyncio.Queue[tuple[Cmd, bytes]] = asyncio.Queue()
        self._task: asyncio.Task | None = None

    @property
    def busy(self) -> bool:
        return self._task is not None and not self._task.done()

    def feed(self, cmd: Cmd, p: bytes) -> None:
        """Called by Watch for every RECORDING_* message."""
        if cmd == Cmd.RECORDING_ANNOUNCE and not self.busy:
            a = parse_announce(p)
            log.info("announce state=%s length=%s name=%r", a.state, a.length, a.name)
            if a.state == STATE_UPLOAD and a.length > 0:
                self._task = asyncio.get_event_loop().create_task(self._run(a))
            return
        self._q.put_nowait((cmd, p))

    async def wait_idle(self) -> None:
        await asyncio.sleep(0)
        if self._task:
            await self._task

    async def _note(self, stage: str, **data) -> None:
        try:
            await self.emit({"type": "recording", "stage": stage, **data})
        except Exception:
            log.exception("recording event failed")

    async def _run(self, a: Announce) -> None:
        name = _safe_name(a.name)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        path, meta_path = self.out_dir / f"{name}.bin", self.out_dir / f"{name}.json"
        if path.exists() and path.stat().st_size == a.length:
            await self.send(Cmd.RECORDING_NEGOTIATE, bytes([ALREADY]))
            await self._note("already", name=name)
            return

        meta: dict = {"name": a.name, "length": a.length, "started": time.time(),
                      "replies": [], "trailers": [], "ok": False}
        data = bytearray()
        try:
            while not self._q.empty():
                self._q.get_nowait()
            await self.send(Cmd.RECORDING_NEGOTIATE, bytes([ACCEPT]))
            await self._note("start", name=name, length=a.length)
            await asyncio.sleep(self.settle)
            while not self._q.empty():             # whatever the watch said to NEGOTIATE
                cmd, p = self._q.get_nowait()
                meta["replies"].append([cmd.name, p.hex()])
                if cmd == Cmd.RECORDING_DATA:      # data already flowing: keep it
                    self._q.put_nowait((cmd, p))
                    break

            while len(data) < a.length:
                want = min(CHUNK, a.length - len(data))
                chunk = await self._fetch(len(data), want, meta)
                data += chunk
                await self._note("progress", name=name, got=len(data), length=a.length)

            path.write_bytes(bytes(data))
            await self.send(Cmd.RECORDING_END, bytes([END_OK]))
            try:
                cmd, p = await asyncio.wait_for(self._next(Cmd.RECORDING_END_ACK), self.chunk_timeout)
                meta["end_ack"] = p.hex()
            except asyncio.TimeoutError:
                meta["end_ack"] = None
            meta["ok"] = True
            await self._note("done", name=name, length=len(data), file=str(path))
        except Exception as e:
            log.exception("recording pull failed")
            meta["error"] = repr(e)
            if data:
                path.with_suffix(".partial").write_bytes(bytes(data))
            await self._note("failed", name=name, error=str(e), got=len(data))
        finally:
            t = meta["trailers"]
            meta["trailer_is_crc32"] = bool(t) and all(x["crc32"] for x in t)
            meta["head_hex"] = bytes(data[:64]).hex()
            meta["finished"] = time.time()
            meta_path.write_text(json.dumps(meta, indent=1))

    async def _next(self, want: Cmd) -> tuple[Cmd, bytes]:
        while True:
            cmd, p = await self._q.get()
            if cmd == want:
                return cmd, p
            log.info("ignored %s %s while waiting for %s", cmd.name, p.hex(), want.name)

    async def _fetch(self, offset: int, length: int, meta: dict) -> bytes:
        for attempt in range(1, self.retries + 1):
            await self.send(Cmd.RECORDING_DATA_REQ, struct.pack("<II", offset, length))
            buf = bytearray()
            try:
                while len(buf) < length:
                    _, p = await asyncio.wait_for(self._next(Cmd.RECORDING_DATA), self.chunk_timeout)
                    body, trailer = p[:-4], p[-4:]
                    if len(meta["trailers"]) < 50:
                        meta["trailers"].append({"offset": offset + len(buf), "len": len(body),
                                                 "hex": trailer.hex(),
                                                 "crc32": crc32_le(body) == trailer})
                    buf += body
            except asyncio.TimeoutError:
                log.warning("chunk @%d timed out (attempt %d, had %d/%d)", offset, attempt, len(buf), length)
                continue
            if len(buf) == length:
                return bytes(buf)
            log.warning("chunk @%d overran: %d > %d", offset, len(buf), length)
        raise TimeoutError(f"no data for chunk at {offset} after {self.retries} tries")
