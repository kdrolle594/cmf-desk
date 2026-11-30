import io
import json
from urllib.error import URLError

import pytest

import claude_hook
from claude_hook import ALLOW, main, summarize


@pytest.mark.parametrize("tool, tool_input, expected", [
    ("Bash", {"command": "git push"}, "git push"),
    ("PowerShell", {"command": "ls"}, "ls"),
    ("Edit", {"file_path": "C:\\a\\b\\x.py"}, "Edit x.py"),
    ("Write", {"file_path": "/a/y.md"}, "Edit y.md"),
    ("NotebookEdit", {"notebook_path": "/p/q/n.ipynb"}, "Edit n.ipynb"),
    ("WebFetch", {"url": "https://example.com/p"}, "Fetch example.com"),
    ("mcp__gmail__send", {}, "gmail: send"),
    ("Glob", {}, "Glob"),
    ("AskUserQuestion", {}, None),
    ("ExitPlanMode", {}, None),
])
def test_summarize(tool, tool_input, expected):
    assert summarize({"tool_name": tool, "tool_input": tool_input}) == expected


def _event(tool="Bash", tool_input=None):
    return io.StringIO(json.dumps({"hook_event_name": "PermissionRequest", "tool_name": tool,
                                   "tool_input": tool_input or {"command": "git push"}}))


def test_allow_prints_decision():
    posted, out = [], io.StringIO()

    def post(body):
        posted.append(body)
        return {"decision": "allow"}

    assert main(_event(), out, post) == 0
    assert out.getvalue() == json.dumps(ALLOW)
    assert posted == [{"tool": "Bash", "summary": "git push"}]


def test_none_is_silent():
    out = io.StringIO()
    assert main(_event(), out, lambda b: {"decision": "none", "reason": "timeout"}) == 0
    assert out.getvalue() == ""


def test_server_down_is_silent():
    def post(body):
        raise URLError("refused")
    out = io.StringIO()
    assert main(_event(), out, post) == 0
    assert out.getvalue() == ""


def test_bad_input_is_silent():
    posted, out = [], io.StringIO()
    assert main(io.StringIO("not json"), out, lambda b: posted.append(b)) == 0
    assert out.getvalue() == "" and posted == []


def test_skipped_tool_not_posted():
    posted, out = [], io.StringIO()
    assert main(_event("AskUserQuestion", {}), out, lambda b: posted.append(b)) == 0
    assert out.getvalue() == "" and posted == []


def test_junk_reply_is_silent():
    out = io.StringIO()
    assert main(_event(), out, lambda b: ["allow"]) == 0
    assert out.getvalue() == ""


def test_post_targets_local_server(monkeypatch):
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"decision": "none"}'

    def fake_urlopen(req, timeout):
        seen.update(url=req.full_url, timeout=timeout, data=json.loads(req.data))
        return Resp()

    monkeypatch.setattr(claude_hook.urllib.request, "urlopen", fake_urlopen)
    assert claude_hook._post({"tool": "Bash", "summary": "ls"}) == {"decision": "none"}
    assert seen == {"url": "http://127.0.0.1:8765/api/approvals", "timeout": 80,
                    "data": {"tool": "Bash", "summary": "ls"}}
