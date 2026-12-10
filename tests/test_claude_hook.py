import io
import json
from urllib.error import URLError

import pytest

import claude_hook
from claude_hook import ALLOW, DENY, expected_proof, main, summarize

KEY = b"s" * 32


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


def _signed(posted=None, key=KEY):
    def post(body):
        if posted is not None:
            posted.append(body)
        return {"decision": "allow", "proof": expected_proof(key, body["nonce"], "allow")}
    return post


def _answer(decision, proof_for):
    """Server answer with `decision`, signed as if for `proof_for` (None = unsigned)."""
    def post(body):
        a = {"decision": decision}
        if proof_for:
            a["proof"] = expected_proof(KEY, body["nonce"], proof_for)
        return a
    return post


def test_deny_prints_decision():
    out = io.StringIO()
    assert main(_event(), out, _answer("deny", "deny"), key=lambda: KEY) == 0
    assert json.loads(out.getvalue()) == DENY
    assert DENY["hookSpecificOutput"]["decision"] == {"behavior": "deny",
                                                      "message": "Denied from the watch"}


def test_unsigned_deny_is_silent():
    out = io.StringIO()
    main(_event(), out, _answer("deny", None), key=lambda: KEY)
    assert out.getvalue() == ""


def test_allow_proof_cannot_deny():
    out = io.StringIO()
    main(_event(), out, _answer("deny", "allow"), key=lambda: KEY)
    assert out.getvalue() == ""


def test_deny_proof_cannot_allow():
    out = io.StringIO()
    main(_event(), out, _answer("allow", "deny"), key=lambda: KEY)
    assert out.getvalue() == ""


def test_allow_prints_decision():
    posted, out = [], io.StringIO()
    assert main(_event(), out, _signed(posted), key=lambda: KEY) == 0
    assert out.getvalue() == json.dumps(ALLOW)
    assert len(posted) == 1
    assert {k: posted[0][k] for k in ("tool", "summary")} == {"tool": "Bash", "summary": "git push"}
    assert len(posted[0]["nonce"]) >= 32


def test_fresh_nonce_each_time():
    posted = []
    main(_event(), io.StringIO(), _signed(posted), key=lambda: KEY)
    main(_event(), io.StringIO(), _signed(posted), key=lambda: KEY)
    assert posted[0]["nonce"] != posted[1]["nonce"]


def test_unsigned_allow_is_silent():
    out = io.StringIO()
    assert main(_event(), out, lambda b: {"decision": "allow"}, key=lambda: KEY) == 0
    assert out.getvalue() == ""


def test_wrong_key_allow_is_silent():
    out = io.StringIO()
    assert main(_event(), out, _signed(key=b"x" * 32), key=lambda: KEY) == 0
    assert out.getvalue() == ""


def test_replayed_proof_is_silent():
    out = io.StringIO()
    old = expected_proof(KEY, "old-nonce", "allow")
    assert main(_event(), out, lambda b: {"decision": "allow", "proof": old}, key=lambda: KEY) == 0
    assert out.getvalue() == ""


def test_missing_key_file_is_silent():
    def no_key():
        raise FileNotFoundError("approval.key")
    out = io.StringIO()
    assert main(_event(), out, _signed(), key=no_key) == 0
    assert out.getvalue() == ""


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


def test_hook_too_open_matches_server():
    from backend.approvals import too_open
    for mode in (0o600, 0o400, 0o640, 0o644, 0o666, 0o604):
        assert claude_hook.too_open(mode) == too_open(mode)


def test_exposed_key_is_not_trusted(tmp_path, monkeypatch):
    path = tmp_path / "approval.key"
    path.write_bytes(KEY)
    monkeypatch.setattr(claude_hook, "KEY_FILE", path)
    monkeypatch.setattr(claude_hook, "_exposed", lambda p: True)
    out = io.StringIO()
    assert main(_event(), out, _signed()) == 0
    assert out.getvalue() == ""
    monkeypatch.setattr(claude_hook, "_exposed", lambda p: False)
    assert main(_event(), out, _signed()) == 0
    assert out.getvalue() == json.dumps(ALLOW)
