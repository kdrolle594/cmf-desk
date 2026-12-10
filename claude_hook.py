"""Claude Code PermissionRequest hook: lets an Allow or Deny quick reply on the watch answer a prompt.

Registered in ~/.claude/settings.json (exec form, stdlib only). It posts a short summary to the
local CMF Desk server and waits. Only an "allow" or "deny" signed by CMF Desk for that exact
decision prints it; anything else (no answer, CMF Desk not running, an error) exits 0 silently,
so the normal prompt handles it.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sys
import urllib.request
from pathlib import Path
from typing import Callable, TextIO
from urllib.parse import urlparse

URL = "http://127.0.0.1:8765/api/approvals"
TIMEOUT = 80
# CMF Desk signs each decision with this key, so nothing else listening on the port can approve.
KEY_FILE = Path(os.getenv("APPDATA", Path.home())) / "CMFDesk" / "approval.key"
SKIP = {"AskUserQuestion", "ExitPlanMode"}    # questions, not approve/deny prompts
ALLOW = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                "decision": {"behavior": "allow"}}}
DENY = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                               "decision": {"behavior": "deny", "message": "Denied from the watch"}}}
OUTPUT = {"allow": ALLOW, "deny": DENY}


def _name(path: str) -> str:
    return path.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def summarize(event: dict) -> str | None:
    """What the watch shows for this prompt; None means don't use the watch."""
    tool = event.get("tool_name") or ""
    args = event.get("tool_input") or {}
    if tool in SKIP:
        return None
    if tool in ("Bash", "PowerShell") and args.get("command"):
        text = str(args["command"])
    elif tool in ("Edit", "Write", "NotebookEdit") and (args.get("file_path") or args.get("notebook_path")):
        text = "Edit " + _name(str(args.get("file_path") or args.get("notebook_path")))
    elif tool == "WebFetch" and args.get("url"):
        text = "Fetch " + (urlparse(str(args["url"])).hostname or str(args["url"]))
    elif tool.startswith("mcp__") and tool.count("__") >= 2:
        _, server, name = tool.split("__", 2)
        text = f"{server}: {name}"
    else:
        text = tool
    return " ".join(text.split()) or None


def expected_proof(key: bytes, nonce: str, decision: str) -> str:
    return hmac.new(key, f"{decision}:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()


def too_open(mode: int) -> bool:
    """POSIX: group or others have any access (same rule as backend.approvals)."""
    return bool(mode & 0o077)


def _exposed(path: Path) -> bool:
    # On Windows CMF Desk sets an owner-only ACL when it makes the key.
    return os.name != "nt" and too_open(path.stat().st_mode)


def _read_key() -> bytes:
    if _exposed(KEY_FILE):
        raise PermissionError("approval.key is readable by other users")
    return KEY_FILE.read_bytes()


def _post(body: dict) -> dict:
    req = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read())


def main(stdin: TextIO, stdout: TextIO, post: Callable[[dict], dict] = _post,
         key: Callable[[], bytes] = _read_key) -> int:
    try:
        event = json.loads(stdin.read())
        summary = summarize(event)
        if summary is None:
            return 0
        nonce = secrets.token_hex(16)
        answer = post({"tool": event.get("tool_name") or "", "summary": summary, "nonce": nonce})
        decision = answer.get("decision") if isinstance(answer, dict) else None
        if (decision in OUTPUT and hmac.compare_digest(
                str(answer.get("proof", "")), expected_proof(key(), nonce, decision))):
            stdout.write(json.dumps(OUTPUT[decision]))
            stdout.flush()
    except Exception:
        pass        # never block: the normal prompt handles it
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin, sys.stdout))
