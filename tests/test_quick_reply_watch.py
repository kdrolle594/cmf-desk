import asyncio

from backend.protocol import Cmd, Reassembler, quick_reply_list_payload
from backend.watch import Watch

KEY = bytes(range(16))
ALLOW_DENY = bytes.fromhex("0102010500416c6c6f7702040044656e79")
YES_NO = bytes.fromhex("01020503005965730602004e6f")
TAP = bytes.fromhex("01ff006b1a5f8c0e436c617564652074657374203032416c6c6f77")


class Rig:
    """A Watch wired to a fake BLE client: records what it sends, answers list reads/writes."""

    def __init__(self, answers=()):
        self.events: list[dict] = []
        self.sent: list[tuple[Cmd, bytes]] = []
        self.answers = list(answers)     # LIST_RET payloads, one per QUICK_REPLY_LIST sent
        self.rx = Reassembler()
        self.rx.key = KEY

        async def on_event(e):
            self.events.append(e)

        self.w = Watch(on_event)
        self.w.rx.key = KEY
        rig = self

        class Client:
            is_connected = True
            mtu_size = 247

            @staticmethod
            async def write_gatt_char(uuid, data, response=True):
                msg = rig.rx.feed(data)
                if msg:
                    cmd, p, codes = msg
                    rig.sent.append((cmd, p))
                    if cmd == Cmd.QUICK_REPLY_LIST and rig.answers:
                        await rig.w._handle(Cmd.QUICK_REPLY_LIST_RET, rig.answers.pop(0),
                                            Cmd.QUICK_REPLY_LIST_RET.value)

        self.w.client = Client()

    def sent_of(self, cmd):
        return [p for c, p in self.sent if c == cmd]


def test_notify_reply_sets_flag_and_returns_ts():
    r = Rig()
    assert asyncio.run(r.w.notify("Claude Code", "ls", reply=True, ts=1000)) == 1000
    (p,) = r.sent_of(Cmd.APP_NOTIFICATION)
    assert p[1] == 0x02 and p[2:6] == (1000).to_bytes(4, "big")


def test_plain_notify_unchanged():
    r = Rig()
    ts = asyncio.run(r.w.notify("App", "hi"))
    (p,) = r.sent_of(Cmd.APP_NOTIFICATION)
    assert p[1] == 0x00 and int.from_bytes(p[2:6], "big") == ts


def test_quick_reply_event():
    r = Rig()
    asyncio.run(r.w._handle(Cmd.QUICK_REPLY, TAP, Cmd.QUICK_REPLY.value))
    assert r.events == [{"type": "quick_reply", "ts": 0x6B1A5F8C, "title": "Claude test 02", "text": "Allow"}]


def test_malformed_tap_emits_nothing():
    r = Rig()
    asyncio.run(r.w._handle(Cmd.QUICK_REPLY, b"\x01\xff", Cmd.QUICK_REPLY.value))
    assert r.events == []


def test_reply_result_bytes():
    r = Rig()

    async def go():
        await r.w.reply_result(True)
        await r.w.reply_result(False)

    asyncio.run(go())
    assert r.sent_of(Cmd.QUICK_REPLY_RESULT) == [b"\x00", b"\x03"]


def test_list_already_right_reads_only():
    r = Rig(answers=[ALLOW_DENY])
    assert asyncio.run(r.w.ensure_quick_replies(["Allow", "Deny"])) is False
    assert r.sent_of(Cmd.QUICK_REPLY_LIST) == [b"\x00"]
    assert r.events == []          # list answers are not broadcast


def test_list_differs_is_written():
    r = Rig(answers=[YES_NO, b"\x00"])
    assert asyncio.run(r.w.ensure_quick_replies(["Allow", "Deny"])) is True
    assert r.sent_of(Cmd.QUICK_REPLY_LIST) == [b"\x00", quick_reply_list_payload(["Allow", "Deny"])]


def test_list_read_timeout_writes_nothing():
    r = Rig()
    assert asyncio.run(r.w.ensure_quick_replies(["Allow", "Deny"], timeout=0.05)) is False
    assert r.sent_of(Cmd.QUICK_REPLY_LIST) == [b"\x00"]


def test_list_write_not_acked_returns_false():
    r = Rig(answers=[YES_NO])
    assert asyncio.run(r.w.ensure_quick_replies(["Allow", "Deny"], timeout=0.05)) is False


def test_unreadable_list_read_writes_nothing():
    r = Rig(answers=[b"\x00"])          # not a list: don't guess, leave stored settings alone
    assert asyncio.run(r.w.ensure_quick_replies(["Allow", "Deny"], timeout=0.05)) is False
    assert r.sent_of(Cmd.QUICK_REPLY_LIST) == [b"\x00"]


def test_concurrent_checks_do_not_cross():
    r = Rig()
    answers = [YES_NO, b"\x00", ALLOW_DENY]

    async def go():
        async def answer_later():
            # the watch answers each list command after a short delay, in order
            sent = 0
            while answers:
                await asyncio.sleep(0.02)
                n = len(r.sent_of(Cmd.QUICK_REPLY_LIST))
                if n > sent:
                    sent += 1
                    await r.w._handle(Cmd.QUICK_REPLY_LIST_RET, answers.pop(0),
                                      Cmd.QUICK_REPLY_LIST_RET.value)
        feeder = asyncio.create_task(answer_later())
        res = await asyncio.gather(r.w.ensure_quick_replies(["Allow", "Deny"], timeout=1),
                                   r.w.ensure_quick_replies(["Allow", "Deny"], timeout=1))
        feeder.cancel()
        return res

    assert asyncio.run(go()) == [True, False]
    assert r.sent_of(Cmd.QUICK_REPLY_LIST) == [b"\x00", ALLOW_DENY, b"\x00"]
