"""CMF Watch BLE protocol: packet framing, AES encryption, CRC.

Ported from Gadgetbridge (AGPLv3) - CmfCharacteristic.java / CmfCommand.java.

Packet layout (big-endian):
  [0xF5][len:2][cmd1:2][chunk_count:2][chunk_index:2][cmd2:2][payload...]
Encrypted payload = AES-128-CBC-PKCS7( data + crc32_le(data) )
"""
from __future__ import annotations

import math
import struct
import zlib
from dataclasses import dataclass
from enum import Enum

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# --- BLE UUIDs ---
SVC_CMD = "0000fff0-0000-1000-8000-00805f9b34fb"
CHR_CMD_READ = "0000fff1-0000-1000-8000-00805f9b34fb"   # notify
CHR_CMD_WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"  # write
SVC_DATA = "02f00000-0000-0000-0000-00000000ffe0"
CHR_DATA_WRITE = "02f00000-0000-0000-0000-00000000ffe1"
CHR_DATA_READ = "02f00000-0000-0000-0000-00000000ffe2"
SVC_SHELL = "77d4e67c-2fe2-2334-0d35-9ccd078f529c"
CHR_SHELL_WRITE = "77d4ff01-2fe2-2334-0d35-9ccd078f529c"
CHR_SHELL_READ = "77d4ff02-2fe2-2334-0d35-9ccd078f529c"

AES_IV = bytes([0x50, 0x51, 0x52, 0x53, 0x54, 0x55, 0x56, 0x57,
                0x60, 0x61, 0x62, 0x63, 0x64, 0x65, 0x66, 0x5A])
HEADER = 0xF5
A5 = b"\xa5"  # "proof of encryption" byte used in many single payloads


class Cmd(Enum):
    ACTIVITY_DATA = (0x0056, 0x0001)
    ACTIVITY_FETCH_1 = (0xFFFF, 0x8005)
    ACTIVITY_FETCH_2 = (0xFFFF, 0x9057)
    ACTIVITY_FETCH_ACK_1 = (0xFFFF, 0x0005)
    ACTIVITY_FETCH_ACK_2 = (0xFFFF, 0xA057)
    HEART_RATE_WORKOUT = (0x00E0, 0x0001)
    LANGUAGE_RET = (0xFFFF, 0xA06B)
    WORKOUT_GPS = (0xFFFF, 0xA05A)
    WEATHER_SET_1 = (0xFFFF, 0x906B)
    WORKOUT_SUMMARY = (0x0057, 0x0001)
    WORKOUT_SUMMARY_V3 = (0x0160, 0x0001)
    ALARMS_SET = (0x0063, 0x0001)
    APP_NOTIFICATION = (0x0065, 0x0001)
    AUTH_NONCE_REPLY = (0xFFFF, 0x004C)
    AUTH_NONCE_REQUEST = (0xFFFF, 0x804B)
    AUTH_PAIR_REPLY = (0xFFFF, 0x0048)
    AUTH_PAIR_REQUEST = (0xFFFF, 0x8047)
    AUTH_PHONE_NAME = (0xFFFF, 0x8049)
    AUTH_WATCH_MAC = (0xFFFF, 0x0049)
    AUTH_FAILED = (0xFFFF, 0xA061)
    AUTHENTICATED_CONFIRM_REPLY = (0xFFFF, 0x0004)
    AUTHENTICATED_CONFIRM_REQUEST = (0xFFFF, 0x804D)
    BATTERY = (0x005C, 0x0001)
    TRIGGER_SYNC = (0x005C, 0x0002)
    DO_NOT_DISTURB = (0x0099, 0x0001)
    FIND_PHONE = (0x005B, 0x0001)
    FIND_WATCH = (0x005D, 0x0001)
    FIRMWARE_VERSION_GET = (0xFFFF, 0x8006)
    FIRMWARE_VERSION_RET = (0xFFFF, 0x0006)
    HEART_RATE_MANUAL_AUTO = (0x0053, 0x0001)
    HEART_RATE_RESTING = (0x00DA, 0x0001)
    MUSIC_BUTTON = (0xFFFF, 0xA05D)
    MUSIC_INFO_ACK = (0xFFFF, 0xA05C)
    MUSIC_INFO_SET = (0xFFFF, 0x905C)
    NEWS_REQUEST = (0xFFFF, 0xA0D5)
    NEWS_CONTROL = (0xFFFF, 0xA0D6)
    NEWS_HEADSET_ACK = (0xFFFF, 0xA0D7)
    NEWS_STATE = (0xFFFF, 0x90D5)
    NEWS_VOLUME = (0xFFFF, 0x90D6)
    NEWS_HEADSET = (0xFFFF, 0x90D7)
    RECORDING_ANNOUNCE = (0xFFFF, 0xA097)     # watch -> PC: [state][len LE32][name]
    RECORDING_NEGOTIATE = (0xFFFF, 0x9097)    # PC -> watch: [00 accept | 01 reject | 02 have it]
    RECORDING_DATA = (0xFFFF, 0xA098)         # watch -> PC: file bytes + 4 trailing bytes
    RECORDING_DATA_REQ = (0xFFFF, 0x9098)     # PC -> watch: [offset LE32][length LE32]
    RECORDING_END = (0xFFFF, 0x9099)          # PC -> watch: [00 ok | 01 cancel | 02 fail | 03 busy]
    RECORDING_END_ACK = (0xFFFF, 0xA099)
    QUICK_REPLY = (0xFFFF, 0xA06E)            # watch -> PC: a quick reply was tapped
    QUICK_REPLY_RESULT = (0xFFFF, 0x906E)     # PC -> watch: [REPLY_OK | REPLY_FAIL]
    QUICK_REPLY_LIST = (0xFFFF, 0x9073)       # PC -> watch: read ([00]) or write the phrase list
    QUICK_REPLY_LIST_RET = (0xFFFF, 0xA073)   # watch -> PC: the list, or [00] after a write
    SERIAL_NUMBER_GET = (0x00DE, 0x0002)
    SERIAL_NUMBER_RET = (0x00DE, 0x0001)
    SLEEP_DATA = (0x0058, 0x0001)
    SPO2 = (0x0055, 0x0001)
    STRESS = (0x009D, 0x0001)
    TIME = (0xFFFF, 0x8004)

    @classmethod
    def from_codes(cls, c1: int, c2: int) -> "Cmd | None":
        for c in cls:
            if c.value == (c1, c2):
                return c
        return None


PLAINTEXT_CMDS = {Cmd.AUTH_PAIR_REQUEST, Cmd.AUTH_PAIR_REPLY}

# Health-sync data packets: persisted raw (and parsed where known). Includes two codes
# whose meaning is still unknown (0155/0001 maybe goals, ffff/a0c1) so they can be re-parsed later.
SYNC_DATA_CODES = frozenset(c.value for c in (
    Cmd.ACTIVITY_DATA, Cmd.HEART_RATE_MANUAL_AUTO, Cmd.HEART_RATE_RESTING, Cmd.HEART_RATE_WORKOUT,
    Cmd.SPO2, Cmd.STRESS, Cmd.SLEEP_DATA, Cmd.WORKOUT_GPS, Cmd.WORKOUT_SUMMARY,
    Cmd.WORKOUT_SUMMARY_V3)) | {(0x0155, 0x0001), (0xFFFF, 0xA0C1)}

# Notification icon codes (subset)
ICON = {"sms": 0, "whatsapp": 8, "telegram": 12, "messenger": 13, "facebook": 17,
        "instagram": 18, "discord": 21, "gmail": 27, "outlook": 29, "unknown": 255}

# Music button codes from the watch
MUSIC_BUTTONS = {0x0001: "pause", 0x0101: "play", 0x0102: "next",
                 0x0002: "previous", 0x0003: "volume_down", 0x0103: "volume_up"}

# Essential News playback status codes (NEWS_STATE byte 1)
NEWS_STATUS = {"idle": 0, "loaded": 1, "preparing": 2, "playing": 3, "pause": 4,
               "ending": 5, "preparingPause": 6, "end": 7}


def crc32_le(data: bytes) -> bytes:
    return struct.pack("<I", zlib.crc32(data) & 0xFFFFFFFF)


def aes_encrypt(data: bytes, key: bytes) -> bytes:
    p = padding.PKCS7(128).padder()
    padded = p.update(data) + p.finalize()
    enc = Cipher(algorithms.AES(key), modes.CBC(AES_IV)).encryptor()
    return enc.update(padded) + enc.finalize()


def aes_decrypt(data: bytes, key: bytes) -> bytes:
    dec = Cipher(algorithms.AES(key), modes.CBC(AES_IV)).decryptor()
    padded = dec.update(data) + dec.finalize()
    u = padding.PKCS7(128).unpadder()
    return u.update(padded) + u.finalize()


def build_packets(cmd: Cmd, payload: bytes, key: bytes | None, mtu: int = 247) -> list[bytes]:
    """Split payload into one or more BLE write packets."""
    encrypted = cmd not in PLAINTEXT_CMDS
    chunks: list[bytes] = []

    if encrypted:
        if key is None:
            raise ValueError(f"{cmd.name} needs a session key")
        if not payload:
            chunks = [b""]
        else:
            max_enc = ((mtu - 11) // 16) * 16
            max_plain = max_enc - 4 - 1
            n = math.ceil(len(payload) / max_plain)
            for i in range(n):
                part = payload[i * max_plain:(i + 1) * max_plain]
                chunks.append(aes_encrypt(part + crc32_le(part), key))
    else:
        size = mtu - 20
        n = max(1, math.ceil(len(payload) / size))
        for i in range(n):
            part = payload[i * size:(i + 1) * size]
            chunks.append(part + crc32_le(part))

    c1, c2 = cmd.value
    return [
        struct.pack(">BHHHHH", HEADER, len(ch), c1, len(chunks), i + 1, c2) + ch
        for i, ch in enumerate(chunks)
    ]


class Reassembler:
    """Parses incoming notify packets and joins multi-chunk messages."""

    def __init__(self) -> None:
        self.key: bytes | None = None
        self._buf: dict[Cmd, tuple[int, bytearray]] = {}

    def feed(self, data: bytes) -> tuple[Cmd | None, bytes, tuple[int, int]] | None:
        """Returns (cmd, payload, raw_codes) when a full message is ready, else None."""
        if len(data) < 11 or data[0] != HEADER:
            return None
        length, c1, count, idx, c2 = struct.unpack(">HHHHH", data[1:11])
        cmd = Cmd.from_codes(c1, c2)
        body = data[11:]

        payload = b""
        if length > 0:
            if cmd is None or cmd not in PLAINTEXT_CMDS:
                if self.key is None:
                    return None
                try:
                    dec = aes_decrypt(body[:length], self.key)
                except ValueError:
                    if cmd == Cmd.AUTH_FAILED:
                        return (cmd, b"", (c1, c2))
                    return None
                payload, crc = dec[:-4], dec[-4:]
                if crc32_le(payload) != crc:
                    return None
            else:
                payload = body

        if count <= 1:
            return (cmd, payload, (c1, c2))

        if cmd is None:
            return None
        expected, buf = self._buf.get(cmd, (1, bytearray()))
        if idx != expected:
            if idx != 1:
                return None
            buf = bytearray()
        buf += payload
        if idx != count:
            self._buf[cmd] = (idx + 1, buf)
            return None
        self._buf.pop(cmd, None)
        return (cmd, bytes(buf), (c1, c2))


def _fixed(text: str, size: int) -> bytes:
    """UTF-8, cut to size-1 bytes without splitting a character, zero-padded to size."""
    b = text.encode()[:size - 1].decode(errors="ignore").encode()
    return b.ljust(size, b"\0")


def music_info_payload(playing: bool | None, volume: int = 0, volume_max: int = 15,
                       track: str = "", artist: str = "") -> bytes:
    """MUSIC_INFO_SET body (from Gadgetbridge): state, volume, max volume, track[64], artist[64].
    state: 0x02 playing, 0x01 paused, 0x00 nothing playing."""
    state = 0x00 if playing is None else (0x02 if playing else 0x01)
    return bytes([state, volume & 0xFF, volume_max & 0xFF]) + _fixed(track, 64) + _fixed(artist, 64)


def _clamp(v: int, hi: int) -> int:
    return max(0, min(int(v), hi))


def news_state_payload(status: int, index: int, total_s: int, pos_s: int) -> bytes:
    """NEWS_STATE body: 01, status, track index, total seconds u16 LE, position seconds u16 LE, 00."""
    return (bytes([1, _clamp(status, 255), _clamp(index, 255)])
            + struct.pack("<HH", _clamp(total_s, 0xFFFF), _clamp(pos_s, 0xFFFF)) + b"\x00")


def news_volume_payload(volume: int, volume_max: int) -> bytes:
    """NEWS_VOLUME body: 01, 04, volume, max volume, 00."""
    return bytes([1, 4, _clamp(volume, 255), _clamp(volume_max, 255), 0])


def news_headset_payload(n: int = 1) -> bytes:
    """NEWS_HEADSET body: 01, number of headsets."""
    return bytes([1, _clamp(n, 255)])


REPLY_OK = 0x00          # QUICK_REPLY_RESULT: the watch shows "successful"
REPLY_FAIL = 0x03        # QUICK_REPLY_RESULT: replyFail
NOTIFY_REPLY_FLAG = 0x02  # APP_NOTIFICATION flags byte: offer the watch's quick replies


@dataclass(frozen=True)
class QuickReply:
    ts: int       # the replied notification's own timestamp
    title: str
    text: str     # the phrase that was tapped


def notification_payload(icon: int, title: bytes, body: bytes, ts: int, reply: bool = False) -> bytes:
    """APP_NOTIFICATION body: [icon][flags][ts 4B BE][titleLen][title][body]."""
    flags = NOTIFY_REPLY_FLAG if reply else 0
    return struct.pack(">BBIB", icon, flags, ts, len(title)) + title + body


def parse_quick_reply(p: bytes) -> QuickReply | None:
    """QUICK_REPLY body: [state][source][bits][ts 4B BE][nameLen][name][reply text]."""
    if len(p) < 8:
        return None
    ts, name_len = struct.unpack_from(">IB", p, 3)
    if len(p) < 8 + name_len:
        return None
    title = p[8:8 + name_len].decode("utf-8", errors="replace")
    return QuickReply(ts, title, p[8 + name_len:].decode("utf-8", errors="replace"))


def quick_reply_list_payload(phrases: list[str]) -> bytes:
    """QUICK_REPLY_LIST write body: [01][count] then [id 1..n][len LE16][UTF-8] per phrase."""
    out = bytearray([1, len(phrases)])
    for i, phrase in enumerate(phrases, 1):
        text = phrase.encode("utf-8")
        out += struct.pack("<BH", i, len(text)) + text
    return bytes(out)


def parse_quick_reply_list(p: bytes) -> list[str] | None:
    """QUICK_REPLY_LIST_RET list answer (same layout as the write); None for the write ack or junk."""
    if len(p) < 2 or p[0] != 1:
        return None
    phrases, pos = [], 2
    for _ in range(p[1]):
        if pos + 3 > len(p):
            return None
        _id, n = struct.unpack_from("<BH", p, pos)
        pos += 3
        if pos + n > len(p):
            return None
        phrases.append(p[pos:pos + n].decode("utf-8", errors="replace"))
        pos += n
    return phrases


def parse_news_control(p: bytes) -> tuple[str, int] | None:
    """NEWS_CONTROL body [01][sub][arg]: sub 1 = play (arg 1) / pause (arg 0), sub 3 = volume."""
    if len(p) < 3:
        return None
    sub, arg = p[1], p[2]
    if sub == 1:
        return ("play", 1) if arg else ("pause", 0)
    if sub == 3:
        return ("volume", arg)
    return None
