"""Run: python -m pytest tests"""
import asyncio, hashlib, os, struct
from backend.protocol import Cmd, Reassembler, build_packets, crc32_le
from backend import watch as wmod

KEY = bytes(range(16))

def test_roundtrip_encrypted():
    rx = Reassembler(); rx.key = KEY
    payload = os.urandom(600)  # forces multiple chunks
    pkts = build_packets(Cmd.APP_NOTIFICATION, payload, KEY, mtu=247)
    assert len(pkts) > 1
    out = [rx.feed(p) for p in pkts]
    assert out[:-1] == [None] * (len(pkts) - 1)
    assert out[-1][0] == Cmd.APP_NOTIFICATION and out[-1][1] == payload

def test_plaintext_header():
    p = build_packets(Cmd.AUTH_PAIR_REQUEST, b"\x01" * 48, None)[0]
    assert p[0] == 0xF5
    ln, c1, n, i, c2 = struct.unpack(">HHHHH", p[1:11])
    assert (c1, c2) == Cmd.AUTH_PAIR_REQUEST.value and ln == 52 and (n, i) == (1, 1)
    assert p[-4:] == crc32_le(b"\x01" * 48)

def test_crc_matches_java_style():
    # java.util.zip.CRC32 of "123456789" = 0xCBF43926, sent little-endian
    assert crc32_le(b"123456789") == bytes.fromhex("2639f4cb")


class FakeWatch:
    """Simulates the watch side of the CMF auth handshake."""
    def __init__(self):
        self.secret = os.urandom(16); self.k1 = None; self.session = None
        self.tx_key = None; self.out = []
        self.rx = Reassembler()

    def reply(self, cmd, payload):
        self.out += build_packets(cmd, payload, self.tx_key)

    def shell(self, data):
        assert data == b"AT GETSECRET"
        return f"GETSECRET:{self.secret.hex()},OK".encode()

    def on_write(self, data):
        cmd, p, _ = self.rx.feed(data)
        sha = lambda *x: hashlib.sha256(b"".join(x)).digest()
        if cmd == Cmd.AUTH_PAIR_REQUEST:
            r1, sig = p[:16], p[16:48]
            assert sha(r1, self.secret) == sig
            r2 = os.urandom(16)
            self.k1 = sha(r1, r2, self.secret)[:16]
            self.reply(Cmd.AUTH_PAIR_REPLY, r2 + sha(r2, self.secret))
            self.rx.key = self.tx_key = self.k1
        elif cmd == Cmd.AUTH_PHONE_NAME:
            assert p[0] == 0xA5
            self.reply(Cmd.AUTH_WATCH_MAC, b"\xaa" * 6)
        elif cmd == Cmd.AUTH_NONCE_REQUEST:
            nonce = os.urandom(16)
            self.reply(Cmd.AUTH_NONCE_REPLY, nonce)
            self.rx.key = self.tx_key = sha(nonce, self.k1)[:16]
        elif cmd == Cmd.AUTHENTICATED_CONFIRM_REQUEST:
            self.reply(Cmd.AUTHENTICATED_CONFIRM_REPLY, b"\xa5")
            self.reply(Cmd.BATTERY, b"\x57\x00")
        elif cmd == Cmd.TIME:
            assert len(p) == 8


def test_full_pairing(tmp_path, monkeypatch):
    monkeypatch.setattr(wmod.config, "FILE", tmp_path / "c.json")
    monkeypatch.setattr(wmod.config, "DIR", tmp_path)
    fw = FakeWatch(); events = []

    async def on_event(e): events.append(e)

    class Client:
        address = "AA:BB"; is_connected = True; mtu_size = 247

    async def main():
        w = wmod.Watch(on_event); w.client = Client()
        async def write(uuid, data, response=True):
            if uuid == wmod.CHR_SHELL_WRITE:
                await w._handle_shell(fw.shell(data))
            else:
                fw.on_write(data)
                while fw.out:
                    msg = w.rx.feed(fw.out.pop(0))
                    if msg: await w._handle(*msg)
        Client.write_gatt_char = staticmethod(write)
        await write(wmod.CHR_SHELL_WRITE, b"AT GETSECRET")
        return w

    w = asyncio.run(main())
    assert w.state == "connected"
    assert w.info["battery"] == 0x57
    assert wmod.config.load()["devices"]["AA:BB"] == fw.k1.hex()


def test_music_info_payload_layout():
    from backend.protocol import music_info_payload
    p = music_info_payload(playing=True, volume=7, volume_max=15, track="Song", artist="Band")
    assert len(p) == 131
    assert p[:3] == bytes([0x02, 7, 15])
    assert p[3:67] == b"Song".ljust(64, b"\0")
    assert p[67:131] == b"Band".ljust(64, b"\0")


def test_music_info_payload_paused_idle_and_truncation():
    from backend.protocol import music_info_payload
    assert music_info_payload(playing=False, track="x")[0] == 0x01
    assert music_info_payload(playing=None)[0] == 0x00   # nothing playing
    long = music_info_payload(playing=True, track="é" * 40)  # 80 bytes of UTF-8
    track = long[3:67]
    assert track[63] == 0 and track.rstrip(b"\0").decode() == "é" * 31


def test_connect_disconnects_existing_client(monkeypatch):
    class Old:
        is_connected = True
        closed = False
        async def disconnect(self):
            Old.closed = True

    class Failing:
        def __init__(self, *a, **k): pass
        async def connect(self, timeout=20):
            raise OSError("not found")

    async def noop(_e): pass
    w = wmod.Watch(noop)
    w.client = Old()
    monkeypatch.setattr(wmod, "BleakClient", Failing)
    try:
        asyncio.run(w.connect("AA:BB"))
    except OSError:
        pass
    assert Old.closed


def test_second_connect_while_connecting_is_rejected(monkeypatch):
    gate = None
    made = []

    class Slow:
        is_connected = False
        def __init__(self, *a, **k):
            self.disconnected = False
            made.append(self)
        async def connect(self, timeout=20):
            await gate.wait()
            raise OSError("not found")
        async def disconnect(self):
            self.disconnected = True

    async def noop(_e): pass

    async def main():
        nonlocal gate
        gate = asyncio.Event()
        w = wmod.Watch(noop)
        monkeypatch.setattr(wmod, "BleakClient", Slow)
        first = asyncio.create_task(w.connect("AA"))
        await asyncio.sleep(0)
        try:
            await w.connect("AA")
            assert False, "second connect should be rejected"
        except RuntimeError as e:
            assert "already connecting" in str(e)
        assert len(made) == 1 and not made[0].disconnected
        gate.set()
        try:
            await first
        except OSError:
            pass
        assert w.state == "disconnected"
    asyncio.run(main())
