# Quick-reply Approvals Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Claude Code approval notifications offer **Allow** / **Deny** quick replies on the watch; a tap answers the prompt, replacing the Find phone press.

**Architecture:** The watch layer learns the quick-reply packets (repliable notification flag, a06e tap, 906e result, 9073/a073 phrase list). `Approvals` matches a tap to the waiting request by the notification's timestamp and ends it as allowed or denied. The server routes taps to `Approvals`, answers the watch, and checks the phrase list on connect. The hook prints a signed allow **or deny**.

**Tech Stack:** Python 3, asyncio, Bleak, FastAPI, pytest (run with `.venv\Scripts\python.exe -m pytest`).

**Spec:** `docs/superpowers/specs/2026-12-10-quick-reply-approvals-design.md` (protocol facts: `tools/re/quick-reply-protocol.md`, not in git).

## Global Constraints

- Repliable notification: `APP_NOTIFICATION` (0065/0001) payload `[icon][flags][ts 4B BE][titleLen][title][body]`, flags `0x02` = supports reply, `0x00` otherwise. Title ≤ 20 bytes, body ≤ 128 bytes (existing `_trunc`).
- Tap: `ffff/a06e` payload `[state][source][bits][ts 4B BE][nameLen][name UTF-8][reply text UTF-8]`.
- Result: `ffff/906e` payload one byte: `0x00` success, `0x03` replyFail.
- Phrase list: read = send `ffff/9073 [00]`, answer `ffff/a073 [01][count]{[id][len LE16][UTF-8]}`; write = send `ffff/9073` with the same layout (ids 1..n), answer `ffff/a073 [00]`.
- Phrases are exactly `["Allow", "Deny"]` (case-sensitive, in that order).
- Never send any other new command to the watch. Rewrite the list only when the read shows it differs.
- Hook output on deny: `{"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "deny", "message": "Denied from the watch"}}}`; only when the proof is valid, like allow.
- Unchanged: 60 s window, touch-to-cancel (with grace), one request at a time, `off`/`offline`/`busy`/`timeout`/`touched`/`ended` reasons, AskUserQuestion/ExitPlanMode skipped.
- Find phone never approves; it always goes to `media.ring`.
- No "Allowed: …" follow-up notification.

## Review Focus

1. A tap from an earlier approval arriving after a new one started in the **same second** must not answer the new one → `Approvals` gives each notice a timestamp strictly greater than the last (Task 3 test `test_timestamps_strictly_increase`).
2. Tapping **Allow twice** → the first counts, the second gets fail and changes nothing (Task 3 `test_second_tap_fails`).
3. A tap whose text isn't exactly Allow/Deny (e.g. list reset to the factory "Yes") → fail, request keeps waiting (Task 3 `test_unknown_text_fails`).
4. Watch never answers the phrase-list read → `ensure_quick_replies` gives up after its timeout without raising, nothing written (Task 2 `test_list_read_timeout_writes_nothing`).
5. Short or malformed a06e / a073 payloads → parsers return `None`, no crash (Task 1 tests).

---

### Task 1: Protocol packets and parsers

**Files:**
- Modify: `backend/protocol.py` (Cmd enum, new helpers next to the news helpers)
- Test: `tests/test_quick_reply_protocol.py` (new)

**Interfaces:**
- Produces:
  - `Cmd.QUICK_REPLY = (0xFFFF, 0xA06E)`, `Cmd.QUICK_REPLY_RESULT = (0xFFFF, 0x906E)`, `Cmd.QUICK_REPLY_LIST = (0xFFFF, 0x9073)`, `Cmd.QUICK_REPLY_LIST_RET = (0xFFFF, 0xA073)`
  - `REPLY_OK = 0x00`, `REPLY_FAIL = 0x03`, `NOTIFY_REPLY_FLAG = 0x02`
  - `@dataclass(frozen=True) class QuickReply: ts: int; title: str; text: str`
  - `notification_payload(icon: int, title: bytes, body: bytes, ts: int, reply: bool = False) -> bytes`
  - `parse_quick_reply(p: bytes) -> QuickReply | None`
  - `quick_reply_list_payload(phrases: list[str]) -> bytes`
  - `parse_quick_reply_list(p: bytes) -> list[str] | None` (None for the write ack `00` or anything malformed)

- [ ] **Step 1: Write the failing tests** (values are the real watch captures from 2026-12-10)

```python
from backend.protocol import (Cmd, QuickReply, notification_payload, parse_quick_reply,
                              quick_reply_list_payload, parse_quick_reply_list)

def test_cmd_codes():
    assert Cmd.from_codes(0xFFFF, 0xA06E) is Cmd.QUICK_REPLY
    assert Cmd.from_codes(0xFFFF, 0xA073) is Cmd.QUICK_REPLY_LIST_RET
    assert Cmd.QUICK_REPLY_RESULT.value == (0xFFFF, 0x906E)
    assert Cmd.QUICK_REPLY_LIST.value == (0xFFFF, 0x9073)

def test_notification_payload_reply_flag():
    p = notification_payload(255, b"Claude test 02", b"body", 0x6B1A5F8C, reply=True)
    assert p == bytes.fromhex("ff026b1a5f8c0e") + b"Claude test 02" + b"body"
    assert notification_payload(255, b"t", b"b", 1)[1] == 0x00

def test_parse_real_tap():
    p = bytes.fromhex("01ff006b1a5f8c0e436c617564652074657374203032416c6c6f77")
    assert parse_quick_reply(p) == QuickReply(ts=0x6B1A5F8C, title="Claude test 02", text="Allow")

def test_parse_tap_malformed():
    assert parse_quick_reply(b"") is None
    assert parse_quick_reply(bytes.fromhex("01ff006b1a")) is None          # cut in the timestamp
    assert parse_quick_reply(bytes.fromhex("01ff006b1a5f8c0e4141")) is None  # name shorter than nameLen

def test_list_payload_matches_watch():
    assert quick_reply_list_payload(["Allow", "Deny"]) == bytes.fromhex("0102010500416c6c6f7702040044656e79")

def test_parse_list():
    assert parse_quick_reply_list(bytes.fromhex("0102010500416c6c6f7702040044656e79")) == ["Allow", "Deny"]
    factory = bytes.fromhex("0102050300596573060200" + "4e6f")
    assert parse_quick_reply_list(factory) == ["Yes", "No"]
    assert parse_quick_reply_list(b"\x00") is None        # write ack
    assert parse_quick_reply_list(bytes.fromhex("010201050041")) is None   # truncated item
```

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_quick_reply_protocol.py -v`
Expected: FAIL (ImportError).

- [ ] **Step 3: Implement the four Cmd entries, constants, `QuickReply` and the four functions in `backend/protocol.py`**

Parsers use bounds checks and return `None` rather than raising; UTF-8 decoded with `errors="replace"`.

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_quick_reply_protocol.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/protocol.py tests/test_quick_reply_protocol.py
git commit -m "feat(approvals): quick-reply packets and parsers"
```

### Task 2: Watch support

**Files:**
- Modify: `backend/watch.py` (`notify`, `_handle`, new methods)
- Test: `tests/test_quick_reply_watch.py` (new; fake `client` with `is_connected = True`, `mtu_size = 247`, `write_gatt_char` that decodes with `Reassembler` keyed like `test_protocol.py` does, and feeds scripted answers back via `w._handle`)

**Interfaces:**
- Consumes: Task 1 names.
- Produces:
  - `Watch.notify(title: str, body: str, app: str = "unknown", reply: bool = False, ts: int | None = None) -> int` returns the timestamp sent (`int(time.time())` when `ts` is None). Existing callers keep working.
  - `_handle`: `Cmd.QUICK_REPLY` → emits `{"type": "quick_reply", "ts": int, "title": str, "text": str}` (malformed → nothing emitted); `Cmd.QUICK_REPLY_LIST_RET` → put the payload on an internal `asyncio.Queue` read by `ensure_quick_replies`, not broadcast.
  - `async Watch.reply_result(ok: bool) -> None` sends `QUICK_REPLY_RESULT` with `REPLY_OK` / `REPLY_FAIL`.
  - `async Watch.ensure_quick_replies(phrases: list[str], timeout: float = 5.0) -> bool`: drain the queue, send `QUICK_REPLY_LIST [00]`, wait for a read answer; equal → `False`; different → send `quick_reply_list_payload(phrases)`, wait for the ack, return `True`. No answer in time or a send error → log a warning, return `False`, never raise.

- [ ] **Step 1: Write the failing tests**
  - `test_notify_reply_sets_flag_and_returns_ts`: `await w.notify("Claude Code", "ls", reply=True, ts=1000)` returns `1000`; decoded APP_NOTIFICATION payload byte 1 == `0x02`, bytes 2..6 == `(1000).to_bytes(4, "big")`.
  - `test_quick_reply_event`: feeding the real tap from Task 1 emits `{"type": "quick_reply", "ts": 0x6B1A5F8C, "title": "Claude test 02", "text": "Allow"}`.
  - `test_reply_result_bytes`: `reply_result(True)` sends 906e `00`; `reply_result(False)` sends `03`.
  - `test_list_already_right_reads_only`: fake answers the read with the Allow/Deny list → returns `False`, exactly one 9073 write (payload `00`).
  - `test_list_differs_is_written`: fake answers the read with the factory Yes/No list, then `00` → returns `True`; second 9073 payload == `quick_reply_list_payload(["Allow", "Deny"])`.
  - `test_list_read_timeout_writes_nothing`: fake never answers, `timeout=0.05` → returns `False`, only the read was sent.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_quick_reply_watch.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement in `backend/watch.py`** (build the notification with `notification_payload`)

- [ ] **Step 4: Run to verify they pass, and the old protocol tests still pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_quick_reply_watch.py tests/test_protocol.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/watch.py tests/test_quick_reply_watch.py
git commit -m "feat(approvals): watch sends repliable notices, reports taps, keeps the Allow/Deny list"
```

### Task 3: Approvals answered by quick reply

**Files:**
- Modify: `backend/approvals.py` (module docstring, `ASK`/`DONE`, `Approvals`)
- Test: `tests/test_approvals.py` (rewrite the Find-phone tests; keep key/notice/sign tests)

**Interfaces:**
- Consumes: nothing from Tasks 1–2 directly (the callback hides the watch).
- Produces:
  - `PHRASES = ["Allow", "Deny"]`
  - `Approvals(notify: Callable[[str, str, int], Awaitable[None]], enabled, connected, last_input, window=60.0, grace=1.0, poll=0.5, clock=time.time)`: `notify(title, body, ts)` must send a repliable notice with that `ts`.
  - `Approvals.on_quick_reply(ts: int, text: str) -> bool`: True only when a request waits, `ts` equals its notice's ts, it hasn't been answered yet, and `text` is in `PHRASES`. Removes `on_find_phone`.
  - `request(...)` results: `{"decision": "allow", "reason": "allowed"}`, `{"decision": "deny", "reason": "denied"}`, else `{"decision": "none", "reason": <existing reasons>}`.
  - Notice body = `notice_body("", summary)` (no "Find phone" prefix); `TITLE` stays `"Claude Code"`. No follow-up notice.
  - Timestamps: `max(int(clock()), last_ts + 1)`.

- [ ] **Step 1: Write the failing tests** (reuse the `Fake`; its `notify(title, body, ts)` records `ts`)
  - `test_allow_tap_allows`: tap `on_quick_reply(f.ts, "Allow")` after 0.1 s → returns True; result `{"decision": "allow", "reason": "allowed"}`; exactly one notice sent.
  - `test_deny_tap_denies`: same with `"Deny"` → `{"decision": "deny", "reason": "denied"}`.
  - `test_wrong_ts_fails`: `on_quick_reply(f.ts - 1, "Allow")` → False, request ends `timeout`.
  - `test_unknown_text_fails`: `"Yes"` → False, request ends `timeout`.
  - `test_second_tap_fails`: two Allow taps 0.01 s apart → first True, second False; result allowed.
  - `test_tap_when_idle_fails`: no request → False.
  - `test_late_tap_after_touch_fails`: input after grace ends it `touched`; a tap afterwards → False.
  - `test_timestamps_strictly_increase`: frozen `clock` (same second) for two sequential requests → second notice's ts == first + 1; a tap with the first ts during the second request → False.
  - `test_notice_has_no_find_phone_text`: body == `"git push"` for summary `"git push"`.
  - Keep `test_off`, `test_offline`, `test_busy`, `test_touch_cancels`, `test_input_within_grace_ignored`, `test_client_gone_ends_and_frees`, `test_disconnect_ends` with the new callback; delete the Find-phone-only tests (`test_press_allows`, `test_stop_never_allows`, `test_press_when_idle_not_taken`, `test_stop_while_waiting_passes_through`, `test_press_before_notice_shown_does_not_allow`).

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_approvals.py -v`
Expected: new tests FAIL.

- [ ] **Step 3: Implement in `backend/approvals.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_approvals.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/approvals.py tests/test_approvals.py
git commit -m "feat(approvals): Allow/Deny quick replies answer the waiting prompt"
```

### Task 4: Signed deny, end to end through the hook

**Files:**
- Modify: `backend/approvals.py` (`sign`), `claude_hook.py` (docstring, `expected_proof`, `DENY`, `main`), `backend/server.py` (`/api/approvals` signing)
- Test: `tests/test_claude_hook.py`, `tests/test_approvals.py::test_sign_matches_hook`, `tests/test_api.py` if it covers `/api/approvals`

**Interfaces:**
- Consumes: Task 3 result dicts.
- Produces:
  - `sign(key: bytes, nonce: str, decision: str) -> str` = HMAC-SHA256 of `f"{decision}:{nonce}"` (allow proofs keep today's message `allow:<nonce>`).
  - `claude_hook.expected_proof(key: bytes, nonce: str, decision: str) -> str` (same formula).
  - `claude_hook.DENY` = the deny JSON from Global Constraints.
  - Endpoint adds `proof` when the decision is `allow` or `deny` and `nonce` is set.

- [ ] **Step 1: Write the failing tests**
  - `test_deny_prints_decision`: answer `{"decision": "deny", "proof": expected_proof(KEY, nonce, "deny")}` → stdout JSON == `DENY`.
  - `test_unsigned_deny_is_silent`, `test_allow_proof_cannot_deny`: deny with no proof, or with the **allow** proof → no output.
  - `test_deny_proof_cannot_allow`: allow decision with the deny proof → no output.
  - `test_sign_matches_hook`: `sign(k, n, d) == claude_hook.expected_proof(k, n, d)` for `d` in `("allow", "deny")`.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_claude_hook.py tests/test_approvals.py -v`
Expected: new tests FAIL.

- [ ] **Step 3: Implement** (hook docstring: it now allows or denies; any error still exits 0 silently)

- [ ] **Step 4: Run to verify they pass**

Run: `.venv\Scripts\python.exe -m pytest tests/test_claude_hook.py tests/test_approvals.py tests/test_api.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/approvals.py backend/server.py claude_hook.py tests/test_claude_hook.py tests/test_approvals.py tests/test_api.py
git commit -m "feat(approvals): the hook denies on a signed Deny from the watch"
```

### Task 5: Server wiring and docs

**Files:**
- Modify: `backend/server.py` (`broadcast`, `approvals = Approvals(...)`, endpoint docstring), `README.md` ("Approve Claude Code prompts from the watch" section, feature bullets, file table)
- Test: `tests/test_api.py` (or a new `tests/test_quick_reply_server.py` if `test_api.py` has no fitting fixture)

**Interfaces:**
- Consumes: `Watch.notify(..., reply=True, ts=...)`, `Watch.reply_result`, `Watch.ensure_quick_replies`, `Approvals.on_quick_reply`, `PHRASES`.
- Produces (behavior):
  - `Approvals(notify=lambda t, b, ts: watch.notify(t, b, reply=True, ts=ts), ...)`.
  - `quick_reply` event → `ok = approvals.on_quick_reply(e["ts"], e["text"])`, then `_spawn(watch.reply_result(ok))`.
  - `find_phone` event → always `media.ring(e["active"])`.
  - `state == "connected"` and `config.load()["watch_approvals"]` → `_spawn(watch.ensure_quick_replies(PHRASES))`.

- [ ] **Step 1: Write the failing tests** (monkeypatch `server.watch` methods and `server.media.ring`)
  - `test_quick_reply_event_answers_watch`: broadcast a `quick_reply` event while no request waits → `reply_result(False)` called once.
  - `test_find_phone_always_rings`: broadcast `find_phone` active → `media.ring(True)` called.
  - `test_connect_checks_phrase_list`: approvals on → broadcast `state connected` → `ensure_quick_replies(["Allow", "Deny"])` called; approvals off → not called.

- [ ] **Step 2: Run to verify they fail**

Run: `.venv\Scripts\python.exe -m pytest tests/test_api.py -v`
Expected: new tests FAIL.

- [ ] **Step 3: Implement the wiring; rewrite the README section** (the watch shows the request with Allow / Deny; Allow approves once, Deny denies; the watch says "successful", a late tap says failed; the notification stays on the watch until dismissed there; CMF Desk sets the watch's quick replies to Allow, Deny; Find phone only beeps the laptop)

- [ ] **Step 4: Run the whole suite**

Run: `.venv\Scripts\python.exe -m pytest -q`
Expected: all pass (317 before this plan, minus deleted Find-phone tests, plus new ones).

- [ ] **Step 5: Commit**

```bash
git add backend/server.py README.md tests/test_api.py
git commit -m "feat(approvals): route watch taps to approvals; Find phone only rings"
```

### Task 6: Verify on the real watch

**Files:** none (manual; the user taps on the watch).

- [ ] **Step 1:** Start CMF Desk with `.venv\Scripts\pythonw.exe run.py`; let the watch connect. Log shows the phrase-list check (read only, since the list is already Allow/Deny).
- [ ] **Step 2:** Trigger a permission prompt in Claude Code (e.g. a `Set-Content` to a scratch file; `echo` is auto-allowed). User taps **Allow** → command runs, watch shows "successful".
- [ ] **Step 3:** Trigger another; user taps **Deny** → Claude Code reports it denied; watch shows "successful".
- [ ] **Step 4:** Trigger another; answer at the PC; then tap Allow on the old notification → watch shows a failure, nothing else happens.
- [ ] **Step 5:** Press Find phone with no prompt → laptop beeps.
