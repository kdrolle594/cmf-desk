# Approve Claude Code Prompts from the Watch — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** When Claude Code asks for permission, CMF Desk buzzes the watch, and one Find phone press approves it. Otherwise the normal PC prompt handles it.

**Architecture:** A stdlib-only `PermissionRequest` hook script (`claude_hook.py`) posts the request to CMF Desk's local server. The server waits for one watch press, and the waiting logic lives in `backend/approvals.py`. The server calls it from `/api/approvals` and from the existing `find_phone` event. A setting `watch_approvals` turns it off, and it's exposed in the Watch tab and the tray menu.

**Tech Stack:** Python 3.14 venv, FastAPI, asyncio, urllib (in the hook), vanilla JS, pystray. Tests use pytest and starlette's TestClient.

**Spec:** `docs/superpowers/specs/2026-11-29-watch-approvals-design.md`

## Global Constraints
- No new watch commands: send only `APP_NOTIFICATION` (via `Watch.notify`) and receive only `FIND_PHONE`.
- Notification title is `Claude Code`. The body is `Find phone = allow. <summary>`, and after an allow `Allowed: <summary>`. Each body is ≤ 128 bytes of UTF-8, never cut mid-character, and the summary is the part that gets shortened, ending in `…`.
- Watch window 60 s; input grace 1 s; input poll every 0.5 s; one waiting request at a time.
- Hook: exec form. `command` = `<repo>\.venv\Scripts\python.exe`, `args` = [`<repo>\claude_hook.py`], `timeout` = 90, no matcher. The hook's HTTP timeout is 80 s. It never denies: anything but an allow means exit 0 with no output.
- `AskUserQuestion` and `ExitPlanMode` never go to the watch.
- Setting `watch_approvals`, default `True`, lives in `config.json` with the other settings.
- The PC prompt must stay visible while a watch request waits. If Task 1 shows otherwise, **stop and ask the user**.
- Never send SET shell commands or watch-face changes. Keep pycaw/comtypes on their COM thread (not touched here).
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus
1. Find phone pressed with no request waiting → the laptop still beeps as today. The press isn't swallowed.
2. A Find phone *stop* (`active: false`), including duplicates or a stop with no start → never approves.
3. Very long or non-ASCII commands (emoji, accents) → the body stays ≤ 128 bytes, "Find phone = allow." stays intact, and no character is broken.
4. CMF Desk not running, refusing, or returning junk → the hook exits 0 at once with no output, so the PC prompt appears.
5. The PC answered first (the hook's HTTP request is dropped) → the watch request ends, and the next request isn't refused as `busy`.

---

### Task 1: Check the PC prompt stays visible while a hook runs (manual)

**Files:** none in the repo. The throwaway lives in the scratchpad.

- [ ] **Step 1:** In a scratch folder, write `.claude/settings.local.json` with a `PermissionRequest` hook. Use exec form: `command` = the venv `python.exe`, `args` = [`-c`, `import time; time.sleep(25)`], `timeout` = 40.
- [ ] **Step 2:** Ask the user to open a new terminal in that folder, run `claude`, and ask it to run `echo hi` (which triggers a permission prompt). They watch whether the Allow/Deny prompt appears **during** the 25 s or only after it.
Expected: the prompt is visible during the wait, and answering it works.
- [ ] **Step 3:** If the prompt is hidden until the hook returns, **stop** and tell the user. Their requirement can't be met as designed. Otherwise ledger the result and delete the scratch folder.

### Task 2: Waiting logic (`backend/approvals.py`)

**Files:**
- Create: `backend/approvals.py`
- Test: `tests/test_approvals.py`

**Interfaces:**
- Produces:
  - `notice_body(prefix: str, summary: str, limit: int = 128) -> str`
  - `class Approvals(notify, enabled, connected, last_input, window=60.0, grace=1.0, poll=0.5, clock=time.time)`, where:
    - `notify: Callable[[str, str], Awaitable[None]]` is (title, body)
    - `enabled: Callable[[], bool]`
    - `connected: Callable[[], bool]`
    - `last_input: Callable[[], float]` returns unix seconds
  - `Approvals.pending -> bool` (property)
  - `async Approvals.request(tool: str, summary: str, gone: Callable[[], Awaitable[bool]] | None = None) -> dict` returns `{"decision": "allow"|"none", "reason": str}`, with reason one of `allowed`, `off`, `offline`, `busy`, `timeout`, `touched`, `ended`
  - `Approvals.on_find_phone(active: bool) -> bool` returns True when the press was taken by a waiting request (so the caller must not ring)

- [ ] **Step 1: Write the failing tests.** Use a fake notify that records calls, `window=0.3`, `poll=0.01`, `grace=0.05`, a fake clock and a fake `last_input` the test controls. Run `request` with `asyncio.run` and press via `on_find_phone` from a task.
  - `test_off`: `enabled → False` → `{"decision": "none", "reason": "off"}`, and notify wasn't called.
  - `test_offline`: `connected → False` → reason `offline`.
  - `test_press_allows`:
    - `on_find_phone(True)` during the wait returns True, and the result is `{"decision": "allow", "reason": "allowed"}`.
    - notify calls are `[("Claude Code", "Find phone = allow. git push"), ("Claude Code", "Allowed: git push")]`.
  - `test_stop_never_allows`: `on_find_phone(False)` twice during the wait → reason `timeout`.
  - `test_touch_cancels`:
    - `last_input` returns a time after the send + grace → reason `touched`.
    - `test_input_within_grace_ignored`: input inside the grace → still `timeout`.
  - `test_busy`: a second `request` while the first waits → reason `busy` immediately. The first still allows after a press.
  - `test_client_gone_ends_and_frees`: `gone` turns True → reason `ended`. A following `request` isn't `busy` (it times out).
  - `test_disconnect_ends`: `connected` turns False mid-wait → reason `ended`.
  - `test_press_when_idle_not_taken`: `on_find_phone(True)` with nothing waiting → False.
  - `test_notice_body`:
    - `notice_body("Find phone = allow. ", "a  b\n c")` == `"Find phone = allow. a b c"`
    - with a 300-char summary of `"é"`: length ≤ 128 bytes in UTF-8, it starts with the prefix, ends with `…`, and decodes cleanly.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_approvals.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement it in `backend/approvals.py`.**
  - `request` checks off, offline, busy in that order.
  - It records `sent_at = clock()` after sending the notice, then loops every `poll`. It ends on: a press, `last_input() > sent_at + grace`, `not connected()`, `await gone()` returning True, or the window running out.
  - It always clears the pending state in `finally`.
  - It sends the "Allowed" notice only on an allow.
  - It logs `approval <tool>: <reason> after <n>s` via `logging.getLogger("approvals")`, without the summary.
  - `notice_body` collapses whitespace, then shortens the summary character by character with `…` until it fits.
- [ ] **Step 4:** Run the same command. Expected: all pass. Then run the full suite: `.venv/Scripts/python -m pytest tests -q`, all passing.
- [ ] **Step 5:** Commit `feat(approvals): wait for a Find phone press to approve`.

### Task 3: Server endpoint, Find phone routing and the setting

**Files:**
- Modify: `backend/config.py` (DEFAULTS), `backend/server.py` (broadcast's find_phone branch, `Settings`, `/api/status`, new `/api/approvals`)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Approvals`, `notice_body` (Task 2); `pcactivity.last_input_ts()`; `watch.notify(title, body)`; `watch.state`.
- Produces:
  - `POST /api/approvals` with body `{"tool": str, "summary": str}` returns the `request()` dict.
  - `server.approvals` (the instance).
  - `config.DEFAULTS["watch_approvals"] = True`.
  - `/api/status` → `settings.watch_approvals`.
  - `POST /api/settings` accepts `watch_approvals: bool`.

- [ ] **Step 1: Write the failing tests** in `tests/test_api.py`:
  - `test_approvals_offline`: POST `/api/approvals` `{"tool": "Bash", "summary": "ls"}` → 200, `decision == "none"`, `reason in ("off", "offline")`. The watch is offline in tests.
  - `test_approvals_cross_origin_rejected`: the same POST with `Origin: http://evil.example` → 403.
  - `test_status_has_watch_approvals`: `"watch_approvals" in c.get("/api/status").json()["settings"]`.
  - `test_find_phone_rings_only_when_idle`:
    - Monkeypatch `server.media.ring` to record calls, and `server.approvals.on_find_phone` to return True, then False.
    - Run `asyncio.run(server.broadcast({"type": "find_phone", "active": True}))` twice.
    - Expect ring to be called only the second time, with `True`.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_api.py -q`. Expected: the 4 new tests fail.
- [ ] **Step 3: Implement.**
  - Build `approvals = Approvals(notify=watch.notify, enabled=lambda: config.load()["watch_approvals"], connected=lambda: watch.state == "connected", last_input=pcactivity.last_input_ts)` after `watch`.
  - In `broadcast`, call `media.ring(event["active"])` only when `not approvals.on_find_phone(event["active"])`.
  - The endpoint passes `gone=request.is_disconnected`.
  - On non-Windows, `last_input` must not raise: wrap it so an error counts as "no input" (return 0).
- [ ] **Step 4:** Run the full suite. Expected: all pass.
- [ ] **Step 5:** Commit `feat(approvals): /api/approvals, Find phone routing, watch_approvals setting`.

### Task 4: The hook script (`claude_hook.py`)

**Files:**
- Create: `claude_hook.py` (repo root, stdlib only)
- Test: `tests/test_claude_hook.py`

**Interfaces:**
- Consumes: `POST http://127.0.0.1:8765/api/approvals` (Task 3).
- Produces:
  - `summarize(event: dict) -> str | None` (None means don't use the watch)
  - `main(stdin: TextIO, stdout: TextIO, post: Callable[[dict], dict] = _post) -> int`
  - `ALLOW = {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}`

- [ ] **Step 1: Write the failing tests.**
  - `summarize` cases (the event's `tool_name` and `tool_input`):

    | tool_name | tool_input | Result |
    |---|---|---|
    | `Bash` | `{"command": "git push"}` | `"git push"` |
    | `PowerShell` | `{"command": "ls"}` | `"ls"` |
    | `Edit` | `{"file_path": "C:\\a\\b\\x.py"}` | `"Edit x.py"` |
    | `Write` | `/a/y.md` | `"Edit y.md"` |
    | `NotebookEdit` | `{"notebook_path": ".../n.ipynb"}` | `"Edit n.ipynb"` |
    | `WebFetch` | `{"url": "https://example.com/p"}` | `"Fetch example.com"` |
    | `mcp__gmail__send` | | `"gmail: send"` |
    | `Glob` | | `"Glob"` |
    | `AskUserQuestion` | | `None` |
    | `ExitPlanMode` | | `None` |

  - `test_allow_prints_decision`: with `post` returning `{"decision": "allow"}`, stdout is exactly `json.dumps(ALLOW)` and the return value is 0. The posted body is `{"tool": "Bash", "summary": "git push"}`.
  - `test_none_is_silent`: `{"decision": "none", "reason": "timeout"}` → empty stdout, 0.
  - `test_server_down_is_silent`: `post` raises `URLError` → empty stdout, 0.
  - `test_bad_input_is_silent`: stdin is `"not json"` → empty stdout, 0, and post isn't called.
  - `test_skipped_tool_not_posted`: `AskUserQuestion` → post isn't called, empty stdout.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_claude_hook.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement.**
  - `_post` uses `urllib.request` against `http://127.0.0.1:8765/api/approvals` with JSON and timeout 80.
  - `main` catches every exception and returns 0 silently.
  - The file ends with `if __name__ == "__main__": sys.exit(main(sys.stdin, sys.stdout))`.
- [ ] **Step 4:** Run the full suite. Expected: all pass.
- [ ] **Step 5:** Commit `feat(approvals): Claude Code PermissionRequest hook script`.

### Task 5: Toggle in the Watch tab and tray, README

**Files:**
- Modify: `web/index.html` (settings card), `web/app.js` (refresh and saveSettings), `web/sw.js` (cache → `cmfdesk-v5`), `backend/tray.py` (menu, `approvals_enabled()` and `set_approvals(on)`), `README.md`
- Test: `tests/test_tray.py`

**Interfaces:**
- Consumes: `config.load/save`, `watch_approvals` (Task 3).
- Produces: `tray.approvals_enabled() -> bool` and `tray.set_approvals(on: bool) -> None`.

- [ ] **Step 1: Write the failing test.**
  - `test_approvals_toggle`: monkeypatch `config.FILE` to a tmp path.
  - `approvals_enabled()` is True (the default).
  - After `set_approvals(False)`, it's False and `config.load()["watch_approvals"] is False`.
  - Other keys are kept: `config.load()["media_control"]` is unchanged.
- [ ] **Step 2:** Run `.venv/Scripts/python -m pytest tests/test_tray.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
  - Tray menu item `Approve from watch`, placed after `Start with Windows`, with `checked=lambda _item: approvals_enabled()`; toggling calls `set_approvals(not approvals_enabled())`.
  - Web switch `<input type="checkbox" id="watchApprove">` labelled `Approve Claude Code prompts from the watch`, placed after "Watch controls PC media". It's wired into `refresh()` and `saveSettings` like `#mediaCtl`.
  - README: add a feature bullet and a "Approve Claude Code prompts from the watch" section covering:
    - what the watch shows
    - Find phone = allow
    - touching the PC cancels
    - 60 s
    - the toggle
    - the settings.json snippet from Global Constraints
- [ ] **Step 4:** Run the full suite (including `tests/test_web_js.py`). Expected: all pass. Check `node --check web/app.js`.
- [ ] **Step 5:** Commit `feat(approvals): Approve-from-watch toggle in the Watch tab and tray; README`.

### Task 6: Install the hook and check it end to end (manual, with the user)

**Files:** `~/.claude/settings.json` (the user's Claude Code config, outside the repo).

- [ ] **Step 1:** Show the user the exact hook JSON (Global Constraints values with absolute paths) and **get their OK** before editing. Then add it with the update-config skill, merging with any existing hooks and not replacing them.
- [ ] **Step 2:** Restart the tray copy so it serves the new code. `/api/status` should show `state: connected` and `settings.watch_approvals: true`.
- [ ] **Step 3:** With the user, in a new Claude Code session, trigger a prompt (e.g. ask it to run `echo watch-test`). Check each of these:
  1. The watch buzzes with `Find phone = allow. echo watch-test`, and the PC prompt is visible too.
  2. A Find phone press approves it, the watch shows `Allowed: …`, and the laptop doesn't beep.
  3. A second prompt where the user touches the mouse → the watch request ends (`touched` in `%APPDATA%\CMFDesk\cmfdesk.log`) and the PC prompt answers it.
  4. With the toggle off, there's no buzz.
  5. Find phone with nothing pending still beeps (speakers unmuted).
- [ ] **Step 4:** Record the results. Fix anything that fails with a test first, then commit.
