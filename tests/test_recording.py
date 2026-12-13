import asyncio
import json
import struct

from backend.protocol import Cmd, crc32_le
from backend.recording import CHUNK, RecordingPull, parse_announce

# Captured from the watch 2026-12-13 (upload pressed on a 13 s memo).
ANNOUNCE = bytes.fromhex("004ae0000032303236313231335f303932373030")


def test_parse_announce_upload():
    a = parse_announce(ANNOUNCE)
    assert (a.state, a.length, a.name) == (0, 57418, "20261213_092700")


def test_parse_announce_state_only():
    a = parse_announce(bytes([3]))
    assert (a.state, a.length, a.name) == (3, 0, "")


class FakeWatch:
    """Answers each chunk request with the matching slice of FILE, plus a 4-byte trailer."""

    def __init__(self, data: bytes, split: int = 3, drop_first: bool = False):
        self.data = data
        self.split = split            # deliver each chunk in this many a098 messages
        self.drop_first = drop_first  # ignore the first chunk request (forces a retry)
        self.sent: list[tuple[Cmd, bytes]] = []
        self.pull: RecordingPull | None = None

    async def send(self, cmd: Cmd, payload: bytes = b"") -> None:
        self.sent.append((cmd, payload))
        if cmd == Cmd.RECORDING_DATA_REQ:
            if self.drop_first:
                self.drop_first = False
                return
            off, ln = struct.unpack("<II", payload)
            part = self.data[off:off + ln]
            step = max(1, -(-len(part) // self.split))
            for i in range(0, len(part), step):
                piece = part[i:i + step]
                self.pull.feed(Cmd.RECORDING_DATA, piece + crc32_le(piece))
        elif cmd == Cmd.RECORDING_END:
            self.pull.feed(Cmd.RECORDING_END_ACK, b"\x00")


def run_pull(tmp_path, data: bytes, **kw):
    async def go():
        fw = FakeWatch(data, **kw)
        events = []

        async def emit(e):
            events.append(e)

        pull = RecordingPull(fw.send, tmp_path, emit, chunk_timeout=0.2, settle=0.0)
        fw.pull = pull
        name = "20261213_092700"
        pull.feed(Cmd.RECORDING_ANNOUNCE, bytes([0]) + struct.pack("<I", len(data)) + name.encode())
        await pull.wait_idle()
        return fw, events

    return asyncio.run(go())


def test_pull_whole_file(tmp_path):
    data = bytes(range(256)) * 20 + b"tail"          # 5124 B = 2 full chunks + 1 short
    fw, events = run_pull(tmp_path, data)
    assert (tmp_path / "20261213_092700.bin").read_bytes() == data
    cmds = [c for c, _ in fw.sent]
    assert cmds[0] == Cmd.RECORDING_NEGOTIATE and fw.sent[0][1] == b"\x00"
    reqs = [struct.unpack("<II", p) for c, p in fw.sent if c == Cmd.RECORDING_DATA_REQ]
    assert reqs == [(0, CHUNK), (CHUNK, CHUNK), (2 * CHUNK, len(data) - 2 * CHUNK)]
    assert fw.sent[-1] == (Cmd.RECORDING_END, b"\x00")
    meta = json.loads((tmp_path / "20261213_092700.json").read_text())
    assert meta["ok"] and meta["length"] == len(data)
    assert meta["trailer_is_crc32"] is True
    assert events[-1]["stage"] == "done"


def test_pull_retries_a_lost_chunk(tmp_path):
    data = b"x" * 3000
    fw, _ = run_pull(tmp_path, data, drop_first=True)
    assert (tmp_path / "20261213_092700.bin").read_bytes() == data
    reqs = [struct.unpack("<II", p) for c, p in fw.sent if c == Cmd.RECORDING_DATA_REQ]
    assert reqs[0] == reqs[1] == (0, CHUNK)


def test_already_have_it_answers_02(tmp_path):
    data = b"y" * 100
    run_pull(tmp_path, data)
    fw, events = run_pull(tmp_path, data)
    assert fw.sent == [(Cmd.RECORDING_NEGOTIATE, b"\x02")]
    assert events[-1]["stage"] == "already"


def test_state_events_do_not_start_a_pull(tmp_path):
    async def go():
        sent = []

        async def send(cmd, payload=b""):
            sent.append(cmd)

        async def emit(e):
            pass

        pull = RecordingPull(send, tmp_path, emit)
        pull.feed(Cmd.RECORDING_ANNOUNCE, b"\x03")
        pull.feed(Cmd.RECORDING_ANNOUNCE, b"\x04")
        await pull.wait_idle()
        return sent

    assert asyncio.run(go()) == []
