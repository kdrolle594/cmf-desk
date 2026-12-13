import socket
from datetime import datetime, timedelta, timezone

import pytest

from backend import pcactivity, tray
from backend.healthdb import HealthDB

H = 3600


def test_second_instance_detected():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    try:
        assert tray.is_running(port) is True
    finally:
        s.close()
    assert tray.is_running(port) is False


class FakeKey:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ, KEY_SET_VALUE, REG_SZ = 1, 2, 1

    def __init__(self):
        self.values: dict[tuple[str, str], str] = {}

    def OpenKey(self, root, path, reserved=0, access=0):
        assert root == "HKCU" and path == tray.RUN_KEY
        return FakeKey(self.values)

    def SetValueEx(self, key, name, reserved, typ, value):
        key.store[(tray.RUN_KEY, name)] = value

    def QueryValueEx(self, key, name):
        try:
            return key.store[(tray.RUN_KEY, name)], 1
        except KeyError:
            raise FileNotFoundError(name)

    def DeleteValue(self, key, name):
        try:
            del key.store[(tray.RUN_KEY, name)]
        except KeyError:
            raise FileNotFoundError(name)


def test_autostart_roundtrip(monkeypatch):
    fake = FakeWinreg()
    monkeypatch.setattr(tray, "winreg", fake)
    assert tray.autostart_enabled() is False
    tray.set_autostart(True)
    assert tray.autostart_enabled() is True
    cmd = fake.values[(tray.RUN_KEY, "CMFDesk")]
    assert cmd.startswith('"') and "pythonw.exe" in cmd
    assert cmd.endswith('run.py" --tray --no-browser')
    tray.set_autostart(False)
    assert tray.autostart_enabled() is False
    assert fake.values == {}
    tray.set_autostart(False)          # already off: no error


def test_stale_notice_once_per_day():
    now = [1_000_000.0]
    last = [now[0] - 47 * H]
    sent = []
    n = tray.StaleNotifier(sent.append, lambda: last[0], clock=lambda: now[0])
    n.check()
    assert sent == []                  # 47 h: still fine
    now[0] += 2 * H                    # 49 h
    n.check()
    assert sent == [tray.STALE_MESSAGE]
    now[0] += 23 * H
    n.check()
    assert len(sent) == 1              # at most once a day
    now[0] += 1 * H
    n.check()
    assert len(sent) == 2
    last[0] = now[0]                   # a sync happened
    now[0] += 30 * H
    n.check()
    assert len(sent) == 2


def test_stale_notice_never_synced_is_quiet():
    sent = []
    tray.StaleNotifier(sent.append, lambda: None, clock=lambda: 1e9).check()
    assert sent == []


def test_stale_message_copy():
    assert tray.STALE_MESSAGE == ("Your watch hasn't synced in 2 days. Bring it near the PC so "
                                  "it doesn't run out of storage.")


TZ = timezone(timedelta(hours=-5))


def _ts(*a):
    return datetime(*a, tzinfo=TZ).timestamp()


@pytest.mark.parametrize("when,night", [
    ((2026, 11, 26, 17, 59), None),
    ((2026, 11, 26, 18, 0), "2026-11-27"),
    ((2026, 11, 26, 23, 30), "2026-11-27"),
    ((2026, 11, 27, 0, 30), "2026-11-27"),
    ((2026, 11, 27, 3, 59), "2026-11-27"),
    ((2026, 11, 27, 4, 0), None),
])
def test_pc_night_window(when, night):
    assert pcactivity.night_for(_ts(*when), tz=TZ) == night


def test_pc_record_keeps_latest(tmp_path):
    db = HealthDB(tmp_path / "h.db", tz=TZ)
    pcactivity.record(db, _ts(2026, 11, 26, 23, 30), tz=TZ)
    pcactivity.record(db, _ts(2026, 11, 26, 22, 0), tz=TZ)     # idle reading: older input
    pcactivity.record(db, _ts(2026, 11, 26, 12, 0), tz=TZ)     # outside the window
    assert db.pc_activity() == {"2026-11-27": int(_ts(2026, 11, 26, 23, 30))}
    db.close()


def test_last_input_ts_is_recent():
    import time
    t = pcactivity.last_input_ts()
    assert t <= time.time() + 1
    assert t > time.time() - 30 * 24 * H


def test_plain_start_refuses_when_already_running(monkeypatch):
    # A second `python run.py` must not start the server: its lifespan would open the DB
    # and begin a second BLE connect to the watch before the port bind fails.
    import socket
    import run
    started = []
    monkeypatch.setattr(run.uvicorn, "run", lambda *a, **k: started.append(a))
    monkeypatch.setattr(run.webbrowser, "open", lambda url: None)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        assert run.main(["--no-browser"], port=s.getsockname()[1]) == 1
    assert started == []


def test_stale_notice_retries_after_a_failed_notify():
    calls = []

    def notify(msg):
        calls.append(msg)
        if len(calls) == 1:
            raise RuntimeError("icon not ready")

    n = tray.StaleNotifier(notify, lambda: 0.0, clock=lambda: 1e6)
    with pytest.raises(RuntimeError):
        n.check()
    n.check()                           # not silenced for 24 h by the failure
    assert len(calls) == 2


def test_stale_notice_waits_for_the_startup_grace():
    now, sent = [1e6], []
    n = tray.StaleNotifier(sent.append, lambda: 0.0, clock=lambda: now[0], grace=600)
    n.check()
    assert sent == []                   # the on-connect sync may still fix it
    now[0] += 601
    n.check()
    assert sent == [tray.STALE_MESSAGE]


@pytest.mark.parametrize("detail,expect", [("A sync is already running", "A sync is already running."),
                                           ("Watch not connected", "Watch not connected.")])
def test_sync_now_409_messages(monkeypatch, detail, expect):
    import io
    import json
    import urllib.error

    def boom(req, timeout):
        body = io.BytesIO(json.dumps({"detail": detail}).encode())
        raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, body)

    monkeypatch.setattr(tray.urllib.request, "urlopen", boom)
    assert tray._post_sync() == expect


def test_approvals_toggle(tmp_path, monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "DIR", tmp_path)
    monkeypatch.setattr(config, "FILE", tmp_path / "config.json")
    media = config.load()["media_control"]
    assert tray.approvals_enabled() is True
    tray.set_approvals(False)
    assert tray.approvals_enabled() is False
    assert config.load()["watch_approvals"] is False
    assert config.load()["media_control"] == media


def test_slides_toggle_talks_to_the_server(monkeypatch):
    import io
    import json
    seen = []

    def urlopen(req, timeout):
        if isinstance(req, str):              # GET /api/status
            seen.append(("GET", req))
            return io.BytesIO(json.dumps({"slides": {"on": True, "blank": False}}).encode())
        seen.append((req.get_method(), req.full_url, json.loads(req.data)))
        return io.BytesIO(b'{"on": false, "blank": false}')

    monkeypatch.setattr(tray.urllib.request, "urlopen", urlopen)
    assert tray.slides_enabled() is True
    tray.set_slides(False)
    assert seen == [("GET", f"{tray.API}/api/status"),
                    ("POST", f"{tray.API}/api/slides", {"on": False})]


def test_slides_enabled_is_false_when_the_server_is_down(monkeypatch):
    def down(req, timeout):
        raise OSError("refused")
    monkeypatch.setattr(tray.urllib.request, "urlopen", down)
    assert tray.slides_enabled() is False
