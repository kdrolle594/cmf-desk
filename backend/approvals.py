"""Approve or deny Claude Code permission prompts with a quick reply on the watch.

One request waits at a time. Its notification offers the watch's quick replies (Allow, Deny); a
tap on that notification answers it. Touching the PC, the watch dropping, the hook going away or
the window running out ends it with no decision, so Claude Code's normal prompt answers it.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
import secrets
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("approvals")
TITLE = "Claude Code"
PHRASES = ["Allow", "Deny"]                 # the watch's quick replies, set on connect
DECISIONS = {"Allow": ("allow", "allowed"), "Deny": ("deny", "denied")}


def too_open(mode: int) -> bool:
    """POSIX: group or others have any access (a key must be owner-only)."""
    return bool(mode & 0o077)


def _exposed(path: Path) -> bool:
    """Whether other users could read the key. On Windows the owner-only ACL is set when the
    key is made (_restrict), so only POSIX modes are checked here."""
    return os.name != "nt" and too_open(path.stat().st_mode)


def _restrict(path: Path) -> None:
    """Make `path` readable and writable by the current user only."""
    if os.name == "nt":
        user = os.environ["USERDOMAIN"] + "\\" + os.environ["USERNAME"]
        # drop inherited entries; grant only this user
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                       check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.chmod(path, 0o600)


def load_key(path: Path) -> bytes:
    """The secret that proves to the hook a decision really came from CMF Desk (made once).

    A key others could read may have leaked, so it is replaced.
    """
    try:
        key = path.read_bytes()
        if len(key) == 32 and not _exposed(path):
            return key
    except FileNotFoundError:
        pass
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _restrict(path)                      # lock it down while still empty, then write
    key = secrets.token_bytes(32)
    with open(path, "wb") as f:
        f.write(key)
    return key


def sign(key: bytes, nonce: str, decision: str) -> str:
    """Proof of `decision` ("allow" or "deny") for the request carrying `nonce` (checked by
    claude_hook.py); a proof for one decision is useless for the other."""
    return hmac.new(key, f"{decision}:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()


def notice_body(prefix: str, summary: str, limit: int = 128) -> str:
    """prefix + summary within `limit` UTF-8 bytes; only the summary is shortened (ending in …)."""
    # control and format (bidi, zero-width) characters could hide or reorder what's shown
    summary = "".join(" " if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in summary)
    summary = re.sub(r"\s+", " ", summary).strip()
    body = prefix + summary
    if len(body.encode("utf-8")) <= limit:
        return body
    while summary and len((prefix + summary + "…").encode("utf-8")) > limit:
        summary = summary[:-1]
    return prefix + summary + "…"


class Approvals:
    def __init__(self, notify: Callable[[str, str, int], Awaitable[None]], enabled: Callable[[], bool],
                 connected: Callable[[], bool], last_input: Callable[[], float],
                 window: float = 60.0, grace: float = 1.0, poll: float = 0.5,
                 clock: Callable[[], float] = time.time):
        """`notify(title, body, ts)` must show a notification offering quick replies, with `ts`
        as its timestamp (a tap on it carries `ts` back)."""
        self._notify, self._enabled, self._connected = notify, enabled, connected
        self._last_input, self._clock = last_input, clock
        self.window, self.grace, self.poll = window, grace, poll
        self._answered: asyncio.Event | None = None
        self._ts: int | None = None           # timestamp of the waiting request's notice
        self._answer: str | None = None       # the phrase tapped for it
        self._last_ts = 0                     # each notice gets a later timestamp than the last

    @property
    def pending(self) -> bool:
        return self._answered is not None

    def on_quick_reply(self, ts: int, text: str) -> bool:
        """Whether this tap answered the waiting request (the watch is told success or failure).

        Only the first Allow/Deny on the waiting request's own notification counts.
        """
        if (self._answered is None or self._answered.is_set() or ts != self._ts
                or text not in DECISIONS):
            return False
        self._answer = text
        self._answered.set()
        return True

    async def request(self, tool: str, summary: str,
                      gone: Callable[[], Awaitable[bool]] | None = None) -> dict:
        if not self._enabled():
            return self._result(tool, "off", 0)
        if not self._connected():
            return self._result(tool, "offline", 0)
        if self._answered is not None:
            return self._result(tool, "busy", 0)
        answered = self._answered = asyncio.Event()
        self._answer = None
        start = self._clock()
        ts = self._last_ts = max(int(start), self._last_ts + 1)
        try:
            try:
                await self._notify(TITLE, notice_body("", summary), ts)
            except Exception as e:
                log.warning("approval notice failed: %s", e)
                return self._result(tool, "offline", 0)
            self._ts = ts                     # taps count from here on
            sent_at = self._clock()
            reason = "timeout"
            while self._clock() - sent_at < self.window:
                try:
                    await asyncio.wait_for(answered.wait(), self.poll)
                except asyncio.TimeoutError:
                    pass
                if answered.is_set():
                    reason = DECISIONS[self._answer][1]
                    break
                if self._last_input() > sent_at + self.grace:
                    reason = "touched"
                    break
                if not self._connected() or (gone is not None and await gone()):
                    reason = "ended"
                    break
        finally:
            self._answered = None
            self._ts = None
        return self._result(tool, reason, self._clock() - start)

    @staticmethod
    def _result(tool: str, reason: str, waited: float) -> dict:
        log.info("approval %s: %s after %.1fs", tool, reason, waited)
        decision = {"allowed": "allow", "denied": "deny"}.get(reason, "none")
        return {"decision": decision, "reason": reason}
