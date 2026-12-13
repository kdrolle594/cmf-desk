"""Connects to the CMF watch over BLE, runs the auth handshake, sends/receives commands."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import struct
import time
from typing import Awaitable, Callable

from bleak import BleakClient, BleakScanner

from . import config
from .protocol import (A5, CHR_CMD_READ, CHR_CMD_WRITE, CHR_DATA_READ, CHR_SHELL_READ,
                       CHR_SHELL_WRITE, ICON, MUSIC_BUTTONS, REPLY_FAIL, REPLY_OK, SVC_CMD,
                       SYNC_DATA_CODES, Cmd, Reassembler, build_packets, music_info_payload,
                       notification_payload, parse_quick_reply, parse_quick_reply_list,
                       quick_reply_list_payload)

log = logging.getLogger("watch")
RECORDING_CMDS = (Cmd.RECORDING_ANNOUNCE, Cmd.RECORDING_DATA, Cmd.RECORDING_END_ACK)
EventCb = Callable[[dict], Awaitable[None]]
PacketCb = Callable[[Cmd | None, int, int, bytes], None]


def sha256(*parts: bytes) -> bytes:
    h = hashlib.sha256()
    for p in parts:
        h.update(p)
    return h.digest()


def _trunc(text: str, max_bytes: int) -> bytes:
    """UTF-8 encode without cutting a character in half."""
    return text.encode()[:max_bytes].decode(errors="ignore").encode()


class Watch:
    def __init__(self, on_event: EventCb) -> None:
        self.on_event = on_event
        self.client: BleakClient | None = None
        self.rx = Reassembler()
        self.k1: bytes | None = None          # long-term key from pairing
        self._rand1 = b""
        self._app_secret = b""
        self.state = "disconnected"
        self.info: dict = {}
        self._connecting = asyncio.Lock()
        self._shell_q: asyncio.Queue[str] = asyncio.Queue()
        self._shell_lock = asyncio.Lock()
        self._list_q: asyncio.Queue[bytes] = asyncio.Queue()   # QUICK_REPLY_LIST_RET payloads
        self._list_lock = asyncio.Lock()
        self._write_response = True
        self.on_packet: PacketCb | None = None   # health-sync data packets (see sync.Syncer)
        self.on_recording: Callable[[Cmd, bytes], None] | None = None   # see recording.RecordingPull

    # ---------- helpers ----------
    async def _emit(self, kind: str, **data) -> None:
        await self.on_event({"type": kind, **data})

    async def _set_state(self, s: str) -> None:
        self.state = s
        await self._emit("state", state=s)

    @property
    def mtu(self) -> int:
        try:
            return self.client.mtu_size if self.client else 247
        except Exception:
            return 247

    async def send(self, cmd: Cmd, payload: bytes = b"") -> None:
        if not self.client or not self.client.is_connected:
            raise RuntimeError("watch not connected")
        for pkt in build_packets(cmd, payload, self.rx.key, self.mtu):
            await self.client.write_gatt_char(CHR_CMD_WRITE, pkt, response=self._write_response)

    # ---------- connect ----------
    @staticmethod
    async def scan(timeout: float = 8.0) -> list[dict]:
        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for dev, adv in found.values():
            name = dev.name or adv.local_name or ""
            uuids = [u.lower() for u in adv.service_uuids]
            if "cmf" in name.lower() or "watch" in name.lower() or SVC_CMD in uuids:
                out.append({"address": dev.address, "name": name, "rssi": adv.rssi})
        return sorted(out, key=lambda d: -d["rssi"])

    async def connect(self, address: str) -> None:
        if self._connecting.locked():
            raise RuntimeError("already connecting")
        async with self._connecting:
            try:
                await self._connect(address)
            except BaseException:
                await self._set_state("disconnected")
                raise

    async def _connect(self, address: str) -> None:
        if self.client:  # never leave an old link open: it hides the watch from new scans
            old, self.client = self.client, None
            try:
                await old.disconnect()
            except Exception:
                pass
        await self._set_state("connecting")
        self.client = BleakClient(address, disconnected_callback=self._on_disconnect)
        await self.client.connect(timeout=20)

        ch = self.client.services.get_characteristic(CHR_CMD_WRITE)
        if ch is None:
            raise RuntimeError("This device has no CMF command service")
        self._write_response = "write" in ch.properties

        await self.client.start_notify(CHR_CMD_READ, self._on_notify)
        try:
            await self.client.start_notify(CHR_DATA_READ, self._on_notify)
        except Exception:
            pass
        has_shell = self.client.services.get_characteristic(CHR_SHELL_READ) is not None
        if has_shell:
            await self.client.start_notify(CHR_SHELL_READ, self._on_shell)

        await self._set_state("authenticating")
        saved = config.load().get("devices", {}).get(address)
        if saved:
            self.k1 = bytes.fromhex(saved)
            self.rx.key = self.k1
            await self._send_phone_name()
        elif has_shell:
            # First-time pairing: ask watch for its app secret
            sh = self.client.services.get_characteristic(CHR_SHELL_WRITE)
            await self.client.write_gatt_char(CHR_SHELL_WRITE, b"AT GETSECRET",
                                              response="write" in sh.properties)
        else:
            raise RuntimeError("No saved key and no pairing shell - can't authenticate")

    async def disconnect(self) -> None:
        if self.client:
            await self.client.disconnect()

    def _on_disconnect(self, client) -> None:
        if client is not self.client:  # a link we already replaced
            return
        self.state = "disconnected"
        asyncio.get_event_loop().create_task(self._emit("state", state="disconnected"))

    # ---------- auth ----------
    def _on_shell(self, _ch, data: bytearray) -> None:
        asyncio.get_event_loop().create_task(self._handle_shell(bytes(data)))

    async def _handle_shell(self, data: bytes) -> None:
        text = data.decode(errors="ignore").strip()
        log.debug("shell: %s", text)
        if not text.startswith("GETSECRET"):
            self._shell_q.put_nowait(text)   # reply to a read-only probe
            return
        if not text.endswith(",OK"):
            await self._emit("error", message=f"Pairing failed: {text}")
            return
        self._app_secret = bytes.fromhex(text[10:42])
        self._rand1 = os.urandom(16)
        await self.send(Cmd.AUTH_PAIR_REQUEST, self._rand1 + sha256(self._rand1, self._app_secret))

    async def _send_phone_name(self) -> None:
        name = f"{platform.node() or 'PC'}"[:20].encode()
        await self.send(Cmd.AUTH_PHONE_NAME, A5 + name)

    # ---------- incoming ----------
    def _on_notify(self, _ch, data: bytearray) -> None:
        msg = self.rx.feed(bytes(data))
        if msg:
            asyncio.get_event_loop().create_task(self._handle(*msg))

    async def _handle(self, cmd: Cmd | None, p: bytes, codes: tuple[int, int]) -> None:
        log.debug("rx %s %s", cmd.name if cmd else f"{codes[0]:04x}/{codes[1]:04x}", p.hex())

        if codes in SYNC_DATA_CODES:
            if self.on_packet:
                try:
                    self.on_packet(cmd, codes[0], codes[1], p)
                except Exception:
                    log.exception("on_packet failed for %04x/%04x", *codes)
            return   # hundreds per sync: not broadcast as "raw" events

        if cmd == Cmd.AUTH_PAIR_REPLY:
            rand2, signed2 = p[:16], p[16:48]
            if sha256(rand2, self._app_secret) != signed2:
                await self._emit("error", message="Pairing signature mismatch")
                return
            self.k1 = sha256(self._rand1, rand2, self._app_secret)[:16]
            self.rx.key = self.k1
            cfg = config.load()
            cfg.setdefault("devices", {})[self.client.address] = self.k1.hex()
            cfg["last_address"] = self.client.address
            config.save(cfg)
            await self._send_phone_name()

        elif cmd == Cmd.AUTH_WATCH_MAC:
            await self.send(Cmd.AUTH_NONCE_REQUEST, A5)

        elif cmd == Cmd.AUTH_NONCE_REPLY:
            self.rx.key = sha256(p, self.k1)[:16]   # session key
            await self.send(Cmd.AUTHENTICATED_CONFIRM_REQUEST, A5)

        elif cmd == Cmd.AUTHENTICATED_CONFIRM_REPLY:
            cfg = config.load()
            cfg["last_address"] = self.client.address
            config.save(cfg)
            await self._set_state("connected")
            await self.set_time()
            await self.send(Cmd.FIRMWARE_VERSION_GET)
            await self.send(Cmd.SERIAL_NUMBER_GET)

        elif cmd == Cmd.AUTH_FAILED:
            await self._emit("error", message="Auth failed. Delete the saved key and pair again.")
            await self.disconnect()

        elif cmd == Cmd.BATTERY:
            self.info["battery"] = p[0]
            self.info["charging"] = len(p) > 1 and p[1] == 1
            await self._emit("battery", level=p[0], charging=self.info["charging"])

        elif cmd == Cmd.FIRMWARE_VERSION_RET:
            self.info["firmware"] = ".".join(str(b) for b in p)
            await self._emit("info", **self.info)

        elif cmd == Cmd.SERIAL_NUMBER_RET and p and len(p) == p[0] + 1:
            self.info["serial"] = p[1:].decode(errors="ignore")
            await self._emit("info", **self.info)

        elif cmd == Cmd.FIND_PHONE:
            await self._emit("find_phone", active=bool(p and p[0] == 1))

        elif cmd == Cmd.ACTIVITY_FETCH_ACK_1 and p:
            if p[0] == 0x01:
                await self.send(Cmd.ACTIVITY_FETCH_2, A5)
                await self._emit("sync", stage="receiving")
            elif p[0] == 0x02:
                await self._emit("sync", stage="done")

        elif cmd == Cmd.ACTIVITY_FETCH_ACK_2 and len(p) >= 4:
            await self._emit("sync_since", ts=int.from_bytes(p[:4], "little"))

        elif cmd == Cmd.MUSIC_BUTTON and len(p) >= 2:
            btn = MUSIC_BUTTONS.get(struct.unpack("<H", p[:2])[0])
            if btn:
                await self._emit("music_button", button=btn)

        elif cmd == Cmd.QUICK_REPLY:
            reply = parse_quick_reply(p)
            if reply:
                await self._emit("quick_reply", ts=reply.ts, title=reply.title, text=reply.text)
            else:
                log.warning("unreadable quick reply %s", p.hex())

        elif cmd == Cmd.QUICK_REPLY_LIST_RET:
            self._list_q.put_nowait(p)      # read by ensure_quick_replies

        elif cmd in RECORDING_CMDS:
            if self.on_recording:
                self.on_recording(cmd, p)
            if cmd != Cmd.RECORDING_DATA:      # data comes in hundreds: not broadcast
                await self._emit("raw", cmd=cmd.name,
                                 codes=[f"{codes[0]:04x}", f"{codes[1]:04x}"], payload=p.hex())

        elif cmd in (Cmd.NEWS_REQUEST, Cmd.NEWS_CONTROL, Cmd.NEWS_HEADSET_ACK):
            await self._emit("news", cmd=cmd.name, payload=p.hex())

        else:
            await self._emit("raw", cmd=cmd.name if cmd else None,
                             codes=[f"{codes[0]:04x}", f"{codes[1]:04x}"], payload=p.hex())

    # ---------- outgoing features ----------
    async def set_time(self) -> None:
        now = time.time()
        offset_ms = int((time.mktime(time.localtime(now)) - time.mktime(time.gmtime(now))) * 1000)
        await self.send(Cmd.TIME, struct.pack(">Ii", int(now), offset_ms))

    async def set_music(self, playing: bool | None, track: str = "", artist: str = "",
                        volume: int = 0, volume_max: int = 15) -> None:
        await self.send(Cmd.MUSIC_INFO_SET,
                        music_info_payload(playing, volume, volume_max, track, artist))

    async def fetch_activity(self) -> None:
        """Ask the watch for stored health data (Gadgetbridge flow: FETCH_1 -> ACK_1(1) -> FETCH_2 -> data -> ACK_1(2))."""
        await self.send(Cmd.ACTIVITY_FETCH_1, A5)

    # Read-only factory-shell queries. SET* commands are deliberately impossible to send.
    SAFE_SHELL = {"GETVERSION", "GETGSENSOR", "GETBATLV", "GETSN"}

    async def shell_query(self, cmd: str, timeout: float = 2.0) -> str:
        if cmd not in self.SAFE_SHELL:
            raise ValueError(f"{cmd} is not an allowed read-only command")
        if not self.client or not self.client.is_connected:
            raise RuntimeError("watch not connected")
        async with self._shell_lock:
            while not self._shell_q.empty():
                self._shell_q.get_nowait()
            sh = self.client.services.get_characteristic(CHR_SHELL_WRITE)
            await self.client.write_gatt_char(CHR_SHELL_WRITE, f"AT {cmd}".encode(),
                                              response="write" in sh.properties)
            out = ""
            loop = asyncio.get_running_loop(); end = loop.time() + timeout
            while not out.endswith("OK") and loop.time() < end:
                try:
                    out += await asyncio.wait_for(self._shell_q.get(), end - loop.time())
                except asyncio.TimeoutError:
                    break
            return out

    async def set_weather(self, payload: bytes) -> None:
        await self.send(Cmd.WEATHER_SET_1, payload)

    async def find_watch(self) -> None:
        await self.send(Cmd.FIND_WATCH)

    async def notify(self, title: str, body: str, app: str = "unknown", reply: bool = False,
                     ts: int | None = None) -> int:
        """Show a notification; `reply` offers the watch's quick replies. Returns its timestamp,
        which a quick reply to it carries back."""
        ts = int(time.time()) if ts is None else ts
        payload = notification_payload(ICON.get(app, 255), _trunc(title, 20), _trunc(body, 128),
                                       ts, reply)
        await self.send(Cmd.APP_NOTIFICATION, payload)
        return ts

    async def reply_result(self, ok: bool) -> None:
        """Tell the watch whether a quick reply counted ("successful") or not."""
        await self.send(Cmd.QUICK_REPLY_RESULT, bytes([REPLY_OK if ok else REPLY_FAIL]))

    async def ensure_quick_replies(self, phrases: list[str], timeout: float = 5.0) -> bool:
        """Make the watch's quick-reply list exactly `phrases`; writes only when it differs.

        True when it was written. Never raises: a watch that doesn't answer is left alone.
        """
        async with self._list_lock:          # two checks would take each other's answers
            return await self._ensure_quick_replies(phrases, timeout)

    async def _ensure_quick_replies(self, phrases: list[str], timeout: float) -> bool:
        while not self._list_q.empty():
            self._list_q.get_nowait()
        try:
            await self.send(Cmd.QUICK_REPLY_LIST, b"\x00")
            current = parse_quick_reply_list(await asyncio.wait_for(self._list_q.get(), timeout))
            if current is None:
                log.warning("unreadable quick-reply list; leaving it alone")
                return False
            if current == phrases:
                return False
            log.info("quick replies were %s; setting %s", current, phrases)
            await self.send(Cmd.QUICK_REPLY_LIST, quick_reply_list_payload(phrases))
            if await asyncio.wait_for(self._list_q.get(), timeout) != b"\x00":
                log.warning("watch didn't confirm the quick-reply list")
                return False
            return True
        except Exception as e:
            log.warning("quick-reply list check failed: %r", e)
            return False
