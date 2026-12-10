import asyncio
import os
import sys
import time

import pytest

from backend.approvals import Approvals, notice_body


class Fake:
    """Controls the Approvals callbacks from a test."""

    def __init__(self):
        self.sent: list[tuple[str, str]] = []
        self.ts: list[int] = []      # timestamp of each notice, as the watch would echo it back
        self.sent_at: float | None = None
        self.enabled = True
        self.connected = True
        self.input_ts = 0.0          # last keyboard/mouse input (unix seconds)

    async def notify(self, title, body, ts):
        self.sent.append((title, body))
        self.ts.append(ts)
        if self.sent_at is None:
            self.sent_at = time.time()

    def make(self, **kw):
        return Approvals(notify=self.notify, enabled=lambda: self.enabled,
                         connected=lambda: self.connected, last_input=lambda: self.input_ts,
                         window=kw.get("window", 0.3), grace=kw.get("grace", 0.05), poll=0.01)


async def _after(delay, fn):
    await asyncio.sleep(delay)
    return fn()


def _tap(f, a, text, delay=0.1, ts_shift=0):
    return asyncio.create_task(_after(delay, lambda: a.on_quick_reply(f.ts[-1] + ts_shift, text)))


def test_off():
    f = Fake()
    f.enabled = False
    assert asyncio.run(f.make().request("Bash", "ls")) == {"decision": "none", "reason": "off"}
    assert f.sent == []


def test_offline():
    f = Fake()
    f.connected = False
    assert asyncio.run(f.make().request("Bash", "ls"))["reason"] == "offline"
    assert f.sent == []


def _run_with_tap(text, ts_shift=0):
    f = Fake()
    a = f.make()

    async def go():
        async def tap():
            await asyncio.sleep(0.1)
            return a.on_quick_reply(f.ts[-1] + ts_shift, text)
        t = asyncio.create_task(tap())
        res = await a.request("Bash", "git push")
        return res, await t

    res, taken = asyncio.run(go())
    return f, res, taken


def test_allow_tap_allows():
    f, res, taken = _run_with_tap("Allow")
    assert taken is True
    assert res == {"decision": "allow", "reason": "allowed"}
    assert f.sent == [("Claude Code", "git push")]          # no follow-up notice


def test_deny_tap_denies():
    f, res, taken = _run_with_tap("Deny")
    assert taken is True
    assert res == {"decision": "deny", "reason": "denied"}


def test_wrong_ts_fails():
    _, res, taken = _run_with_tap("Allow", ts_shift=-1)
    assert taken is False and res["reason"] == "timeout"


def test_unknown_text_fails():
    _, res, taken = _run_with_tap("Yes")
    assert taken is False and res["reason"] == "timeout"


def test_second_tap_fails():
    f = Fake()
    a = f.make()

    async def go():
        async def taps():
            await asyncio.sleep(0.1)
            first = a.on_quick_reply(f.ts[-1], "Allow")
            second = a.on_quick_reply(f.ts[-1], "Allow")
            return first, second
        t = asyncio.create_task(taps())
        res = await a.request("Bash", "ls")
        return res, await t

    res, (first, second) = asyncio.run(go())
    assert (first, second) == (True, False)
    assert res["decision"] == "allow"


def test_tap_when_idle_fails():
    assert Fake().make().on_quick_reply(1000, "Allow") is False


def test_late_tap_after_touch_fails():
    f = Fake()
    a = f.make()

    async def go():
        async def touch():
            await asyncio.sleep(0.1)
            f.input_ts = time.time()
        t = asyncio.create_task(touch())
        res = await a.request("Bash", "ls")
        await t
        return res, a.on_quick_reply(f.ts[-1], "Allow")

    res, late = asyncio.run(go())
    assert res["reason"] == "touched" and late is False


def test_timestamps_strictly_increase():
    # two prompts in the same second: a tap meant for the first must not answer the second
    f = Fake()
    a = f.make(window=0.05)
    a._last_ts = int(time.time()) + 100          # as if the clock's second were already used

    async def go():
        await a.request("Bash", "one")
        second = asyncio.create_task(a.request("Bash", "two"))
        await asyncio.sleep(0.01)
        stale = a.on_quick_reply(f.ts[0], "Allow")
        return stale, await second

    stale, res = asyncio.run(go())
    assert f.ts[1] == f.ts[0] + 1
    assert stale is False and res["reason"] == "timeout"


def test_touch_cancels():
    f = Fake()
    a = f.make()

    async def go():
        async def touch():
            await asyncio.sleep(0.1)
            f.input_ts = time.time()          # after send + grace (0.05)
        t = asyncio.create_task(touch())
        res = await a.request("Bash", "ls")
        await t
        return res

    assert asyncio.run(go())["reason"] == "touched"


def test_input_within_grace_ignored():
    f = Fake()
    a = f.make(grace=0.2)

    async def go():
        async def touch():
            await asyncio.sleep(0.02)
            f.input_ts = f.sent_at + 0.01      # inside the grace
        t = asyncio.create_task(touch())
        res = await a.request("Bash", "ls")
        await t
        return res

    assert asyncio.run(go())["reason"] == "timeout"


def test_busy():
    f = Fake()
    a = f.make()

    async def go():
        first = asyncio.create_task(a.request("Bash", "one"))
        await asyncio.sleep(0.08)
        assert a.pending
        second = await a.request("Bash", "two")
        a.on_quick_reply(f.ts[0], "Allow")
        return second, await first

    second, first = asyncio.run(go())
    assert second == {"decision": "none", "reason": "busy"}
    assert first["decision"] == "allow"
    assert len(f.sent) == 1


def test_client_gone_ends_and_frees():
    f = Fake()
    a = f.make()
    gone = {"v": False}

    async def is_gone():
        return gone["v"]

    async def go():
        async def leave():
            await asyncio.sleep(0.05)
            gone["v"] = True
        t = asyncio.create_task(leave())
        res = await a.request("Bash", "ls", gone=is_gone)
        await t
        return res, a.pending, await a.request("Bash", "again")

    res, pending, nxt = asyncio.run(go())
    assert res["reason"] == "ended"
    assert pending is False
    assert nxt["reason"] == "timeout"


def test_disconnect_ends():
    f = Fake()
    a = f.make()

    async def go():
        async def drop():
            await asyncio.sleep(0.05)
            f.connected = False
        t = asyncio.create_task(drop())
        res = await a.request("Bash", "ls")
        await t
        return res

    assert asyncio.run(go())["reason"] == "ended"


def test_notice_body():
    assert notice_body("", "a  b\n c") == "a b c"
    body = notice_body("", "é" * 300)
    raw = body.encode("utf-8")
    assert len(raw) <= 128
    assert body.endswith("…")
    assert raw.decode("utf-8") == body


def test_notice_body_drops_control_and_bidi():
    # U+202E flips text direction; \x1b and \x00 are control characters
    assert notice_body("P ", "rm\u202e x\x1b[31m\x00y") == "P rm x [31m y"


def test_key_created_once_and_reused(tmp_path):
    from backend.approvals import load_key
    path = tmp_path / "sub" / "approval.key"
    k = load_key(path)
    assert len(k) == 32 and path.exists()
    assert load_key(path) == k


def test_sign_matches_hook():
    import claude_hook
    from backend.approvals import sign
    key = b"k" * 32
    for d in ("allow", "deny"):
        assert sign(key, "abc", d) == claude_hook.expected_proof(key, "abc", d)
    assert sign(key, "abc", "allow") != sign(key, "abd", "allow")
    assert sign(key, "abc", "allow") != sign(key, "abc", "deny")


def test_too_open_modes():
    from backend.approvals import too_open
    assert too_open(0o600) is False
    assert too_open(0o644) is True
    assert too_open(0o640) is True
    assert too_open(0o602) is True


def test_new_key_is_restricted_before_written(tmp_path, monkeypatch):
    from backend import approvals
    seen = []
    monkeypatch.setattr(approvals, "_restrict", lambda p: seen.append(p.read_bytes()))
    approvals.load_key(tmp_path / "approval.key")
    assert seen == [b""]                      # locked down while still empty


def test_exposed_key_is_replaced(tmp_path, monkeypatch):
    from backend import approvals
    path = tmp_path / "approval.key"
    old = approvals.load_key(path)
    monkeypatch.setattr(approvals, "_exposed", lambda p: True)
    assert approvals.load_key(path) != old    # a key others could read may have leaked


@pytest.mark.skipif(sys.platform != "win32", reason="Windows ACL")
def test_windows_key_acl_owner_only(tmp_path):
    import subprocess
    from backend.approvals import load_key
    path = tmp_path / "approval.key"
    load_key(path)
    acl = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout
    entries = [l for l in acl.splitlines() if ":(" in l]
    assert len(entries) == 1, acl
    assert os.environ["USERNAME"].lower() in entries[0].lower() and "(I)" not in entries[0]
