from backend.protocol import (Cmd, NEWS_STATUS, news_state_payload, news_volume_payload,
                              news_headset_payload, parse_news_control)


def test_state_payload_layout():
    assert news_state_payload(NEWS_STATUS["playing"], 2, 300, 61) == bytes([1, 3, 2, 0x2C, 0x01, 61, 0, 0])


def test_state_payload_caps_values():
    p = news_state_payload(3, 999, 100_000, 70_000)
    assert p[2] == 255 and p[3:5] == b"\xff\xff" and p[5:7] == b"\xff\xff"


def test_volume_and_headset_payloads():
    assert news_volume_payload(7, 15) == bytes([1, 4, 7, 15, 0])
    assert news_headset_payload() == bytes([1, 1])


def test_parse_control():
    assert parse_news_control(bytes([1, 1, 1])) == ("play", 1)
    assert parse_news_control(bytes([1, 1, 0])) == ("pause", 0)
    assert parse_news_control(bytes([1, 3, 9])) == ("volume", 9)
    assert parse_news_control(bytes([1])) is None          # acknowledgement
    assert parse_news_control(bytes([1, 2, 0])) is None    # unknown sub


def test_cmd_codes():
    assert Cmd.from_codes(0xFFFF, 0xA0D5) is Cmd.NEWS_REQUEST
    assert Cmd.NEWS_STATE.value == (0xFFFF, 0x90D5)
