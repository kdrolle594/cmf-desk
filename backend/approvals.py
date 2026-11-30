"""Approve Claude Code permission prompts with one Find phone press on the watch.

One request waits at a time. A press (Find phone start) while it waits allows it; touching the
PC, the watch dropping, the hook going away or the window running out ends it with no decision,
so Claude Code's normal prompt answers it.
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
ASK = "Find phone = allow. "
DONE = "Allowed: "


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
    """The secret that proves to the hook an allow really came from CMF Desk (made once).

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


def sign(key: bytes, nonce: str) -> str:
    """Proof for an allow of the request carrying `nonce` (checked by claude_hook.py)."""
    return hmac.new(key, f"allow:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()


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
    def __init__(self, notify: Callable[[str, str], Awaitable[None]], enabled: Callable[[], bool],
                 connected: Callable[[], bool], last_input: Callable[[], float],
                 window: float = 60.0, grace: float = 1.0, poll: float = 0.5,
                 clock: Callable[[], float] = time.time):
        self._notify, self._enabled, self._connected = notify, enabled, connected
        self._last_input, self._clock = last_input, clock
        self.window, self.grace, self.poll = window, grace, poll
        self._pressed: asyncio.Event | None = None
        self._armed_at = float("inf")     # presses count only from here (sent + grace)

    @property
    def pending(self) -> bool:
        return self._pressed is not None

    def on_find_phone(self, active: bool) -> bool:
        """True when a waiting request took this press (the caller must not ring).

        Stops always pass through, so a laptop already beeping can still be silenced. A press
        arriving before sent + grace was made before the watch showed the request: it's taken
        (no beep) but doesn't allow.
        """
        if self._pressed is None or not active:
            return False
        if self._clock() >= self._armed_at:
            self._pressed.set()
        return True

    async def request(self, tool: str, summary: str,
                      gone: Callable[[], Awaitable[bool]] | None = None) -> dict:
        if not self._enabled():
            return self._result(tool, "off", 0)
        if not self._connected():
            return self._result(tool, "offline", 0)
        if self._pressed is not None:
            return self._result(tool, "busy", 0)
        pressed = self._pressed = asyncio.Event()
        start = self._clock()
        try:
            try:
                await self._notify(TITLE, notice_body(ASK, summary))
            except Exception as e:
                log.warning("approval notice failed: %s", e)
                return self._result(tool, "offline", 0)
            sent_at = self._clock()
            self._armed_at = sent_at + self.grace
            reason = "timeout"
            while self._clock() - sent_at < self.window:
                try:
                    await asyncio.wait_for(pressed.wait(), self.poll)
                except asyncio.TimeoutError:
                    pass
                if pressed.is_set():
                    reason = "allowed"
                    break
                if self._last_input() > sent_at + self.grace:
                    reason = "touched"
                    break
                if not self._connected() or (gone is not None and await gone()):
                    reason = "ended"
                    break
        finally:
            self._pressed = None
            self._armed_at = float("inf")
        if reason == "allowed":
            try:
                await self._notify(TITLE, notice_body(DONE, summary))
            except Exception as e:
                log.warning("approval confirmation failed: %s", e)
        return self._result(tool, reason, self._clock() - start)

    @staticmethod
    def _result(tool: str, reason: str, waited: float) -> dict:
        log.info("approval %s: %s after %.1fs", tool, reason, waited)
        return {"decision": "allow" if reason == "allowed" else "none", "reason": reason}
