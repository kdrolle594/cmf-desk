from backend.protocol import (Cmd, QuickReply, notification_payload, parse_quick_reply,
                              parse_quick_reply_list, quick_reply_list_payload)

# Payloads below are real captures from the user's watch (fw 1.0.1.77), 2026-12-10.


def test_cmd_codes():
    assert Cmd.from_codes(0xFFFF, 0xA06E) is Cmd.QUICK_REPLY
    assert Cmd.from_codes(0xFFFF, 0xA073) is Cmd.QUICK_REPLY_LIST_RET
    assert Cmd.QUICK_REPLY_RESULT.value == (0xFFFF, 0x906E)
    assert Cmd.QUICK_REPLY_LIST.value == (0xFFFF, 0x9073)


def test_notification_payload_reply_flag():
    p = notification_payload(255, b"Claude test 02", b"body", 0x6B1A5F8C, reply=True)
    assert p == bytes.fromhex("ff026b1a5f8c0e") + b"Claude test 02" + b"body"
    assert notification_payload(255, b"t", b"b", 1)[1] == 0x00


def test_parse_real_tap():
    p = bytes.fromhex("01ff006b1a5f8c0e436c617564652074657374203032416c6c6f77")
    assert parse_quick_reply(p) == QuickReply(ts=0x6B1A5F8C, title="Claude test 02", text="Allow")


def test_parse_tap_malformed():
    assert parse_quick_reply(b"") is None
    assert parse_quick_reply(bytes.fromhex("01ff006b1a")) is None            # cut in the timestamp
    assert parse_quick_reply(bytes.fromhex("01ff006b1a5f8c0e4141")) is None  # name shorter than nameLen


def test_list_payload_matches_watch():
    assert quick_reply_list_payload(["Allow", "Deny"]) == bytes.fromhex("0102010500416c6c6f7702040044656e79")


def test_parse_list():
    assert parse_quick_reply_list(bytes.fromhex("0102010500416c6c6f7702040044656e79")) == ["Allow", "Deny"]
    assert parse_quick_reply_list(bytes.fromhex("01020503005965730602004e6f")) == ["Yes", "No"]
    assert parse_quick_reply_list(b"\x00") is None                             # write ack
    assert parse_quick_reply_list(bytes.fromhex("010201050041")) is None      # truncated item
