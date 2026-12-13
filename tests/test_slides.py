import pytest

from backend import slides
from backend.protocol import MUSIC_BUTTONS
from backend.slides import VK_B, VK_LEFT, VK_NEXT, VK_PRIOR, VK_RIGHT, SlideRemote


def remote(on=True):
    sent = []
    r = SlideRemote(send_key=sent.append)
    r.set(on)
    return r, sent


def test_every_watch_button_has_an_action():
    assert set(slides.ACTIONS) == set(MUSIC_BUTTONS.values())


@pytest.mark.parametrize("button, keys, vk", [
    ("next", "page", VK_NEXT), ("volume_up", "page", VK_NEXT),
    ("previous", "page", VK_PRIOR), ("volume_down", "page", VK_PRIOR),
    ("next", "arrows", VK_RIGHT), ("volume_up", "arrows", VK_RIGHT),
    ("previous", "arrows", VK_LEFT), ("volume_down", "arrows", VK_LEFT),
])
def test_directions(button, keys, vk):
    r, sent = remote()
    assert r.handle(button, keys) in ("next", "previous")
    assert sent == [vk]


def test_unknown_key_setting_uses_page_keys():
    r, sent = remote()
    r.handle("next", "bogus")
    assert sent == [VK_NEXT]


def test_off_sends_nothing():
    r, sent = remote(on=False)
    assert all(r.handle(b) is None for b in MUSIC_BUTTONS.values())
    assert sent == []


def test_unknown_button_sends_nothing():
    r, sent = remote()
    assert r.handle("shuffle") is None and sent == []


def test_play_pause_toggles_black_screen():
    r, sent = remote()
    assert r.handle("pause") == "blank" and r.blank is True
    assert r.screen() == {"playing": False, "track": "Slide remote", "artist": "Screen is black",
                          "volume": slides.VOLUME_MID}
    assert r.handle("play") == "blank" and r.blank is False
    assert sent == [VK_B, VK_B]


def test_moving_on_clears_black_screen():
    r, sent = remote()
    r.handle("pause")
    r.handle("next")
    assert r.blank is False and sent == [VK_B, VK_NEXT]
    assert r.screen()["artist"] == slides.HINT and r.screen()["playing"] is True


def test_set_resets_black_screen():
    r, _ = remote()
    r.handle("pause")
    r.set(False)
    assert r.state() == {"on": False, "blank": False}


def test_starts_off():
    assert SlideRemote(send_key=lambda vk: None).state() == {"on": False, "blank": False}


def test_screen_text_fits_the_watch():
    # MUSIC_INFO_SET keeps 63 bytes of track and artist
    for text in (slides.TITLE, slides.HINT, slides.BLANK_HINT):
        assert len(text.encode()) <= 63
    assert 0 < slides.VOLUME_MID < 15


def test_send_key_is_a_no_op_off_windows(monkeypatch):
    monkeypatch.setattr(slides.sys, "platform", "linux")
    slides.send_key(VK_NEXT)   # must not touch ctypes.windll


def test_send_key_uses_extended_flag_for_page_and_arrows(monkeypatch):
    import ctypes
    import types
    calls = []
    user32 = types.SimpleNamespace(keybd_event=lambda vk, scan, flags, extra: calls.append((vk, flags)))
    monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=user32), raising=False)
    monkeypatch.setattr(slides.sys, "platform", "win32")
    slides.send_key(VK_NEXT)
    slides.send_key(VK_B)
    assert calls == [(VK_NEXT, 0x1), (VK_NEXT, 0x3), (VK_B, 0x0), (VK_B, 0x2)]
