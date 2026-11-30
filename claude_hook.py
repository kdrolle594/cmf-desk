"""Claude Code PermissionRequest hook: lets one Find phone press on the watch approve a prompt.

Registered in ~/.claude/settings.json (exec form, stdlib only). It posts a short summary to the
local CMF Desk server and waits. Only an explicit "allow" prints a decision; anything else
(no answer, CMF Desk not running, an error) exits 0 silently, so the normal prompt handles it.
It never denies.
"""
from __future__ import annotations

import json
import sys
import urllib.request
from typing import Callable, TextIO
from urllib.parse import urlparse

URL = "http://127.0.0.1:8765/api/approvals"
TIMEOUT = 80
SKIP = {"AskUserQuestion", "ExitPlanMode"}    # questions, not approve/deny prompts
ALLOW = {"hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                "decision": {"behavior": "allow"}}}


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


def _post(body: dict) -> dict:
    req = urllib.request.Request(URL, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read())


def main(stdin: TextIO, stdout: TextIO, post: Callable[[dict], dict] = _post) -> int:
    try:
        event = json.loads(stdin.read())
        summary = summarize(event)
        if summary is None:
            return 0
        answer = post({"tool": event.get("tool_name") or "", "summary": summary})
        if isinstance(answer, dict) and answer.get("decision") == "allow":
            stdout.write(json.dumps(ALLOW))
            stdout.flush()
    except Exception:
        pass        # never block or deny: the normal prompt handles it
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.stdin, sys.stdout))
