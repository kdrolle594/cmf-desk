# Approve Claude Code prompts from the watch — design

Date: 2026-11-29. Status: draft for approval.

> **Superseded answer channel (2026-12-10):** Find phone no longer approves. Prompts are answered with
> Allow / Deny quick replies; see [2026-12-10-quick-reply-approvals-design.md](2026-12-10-quick-reply-approvals-design.md).
> The rest of this design (hook, endpoint, window, touch-to-cancel, signing) still applies.

## Intent
When Claude Code (running on this PC) needs permission for something, the user is often away
from the keyboard but nearby. The watch should buzz with what Claude wants to do, and one press
on the watch should approve it, so work doesn't stall until the user walks back.

## What we learned on the real watch (2026-11-29)
- Notifications sent by CMF Desk only offer "Ignore", with any app icon; Ignore sends nothing.
  `0065/0003` (empty) is just the watch's receipt for each notification.
- Quick replies exist only with Nothing X on Android; their protocol is undocumented.
  The remote camera refuses ("please activate bluetooth on your phone") and sends nothing.
- The only watch-to-PC inputs that work: **Find phone** (`FIND_PHONE`, start/stop) and the
  music buttons. A Find phone press arrives as `active: true` about 1 s after the press; stops
  arrive as `active: false`, sometimes twice, and sometimes without a start before them.

## Goals
- Every Claude Code permission prompt also goes to the watch, unless the user's
  **"Approve from watch"** toggle is off.
- One **Find phone** press while a request is waiting = **allow**.
- Touching the PC's keyboard or mouse while a request is waiting cancels the watch request at
  once, so the normal prompt is answered at the desk without waiting.
- If nobody answers on the watch within 60 s, the normal prompt handles it.

## Non-goals
- Denying from the watch (the watch has no second safe button; "no answer" falls back to the PC).
- Quick replies, camera button, call screen (all blocked or undocumented; see above).
- Approving from a phone, or from anywhere off this PC.

## Anti-goals (a failure even if it "works")
- Approving something the user didn't see: a press may only approve the request currently
  shown on the watch.
- A stray input approving: music buttons never approve; a Find phone *stop* never approves.
- Blocking Claude Code: if CMF Desk is off, the watch is disconnected, or anything fails, the
  normal prompt appears with no extra delay beyond a quick local check.
- Sending anything anywhere except to the watch over the existing link.

## Constraints
- Watch protocol: only the existing `APP_NOTIFICATION` (send) and `FIND_PHONE` (receive). No new
  watch commands. Title is cut at 20 bytes, body at 128 bytes (existing `Watch.notify`).
- Server binds 127.0.0.1; the existing local-only guard covers the new endpoint.
- Only one BLE client; nothing here adds a connection.
- Keep pycaw/comtypes on their COM thread (untouched here).

## Approaches considered
- **A. Find phone = Yes, no answer = No (chosen).** Hard to press by accident, already works on
  the watch; no explicit "No".
- B. Music Next = Yes / Previous = No. Explicit No, but habitual track skipping could approve.
- C. Incoming-call screen (Accept/Decline). Nicest, but needs an undocumented command and guessed
  payload. Rejected.
- Quick replies via a Nothing X traffic capture: kept as a possible later replacement of the
  answer channel only; everything else in this design stays.

## How it works

### 1. Claude Code hook (new `claude_hook.py` at the repo root)
- Registered in the user's `~/.claude/settings.json` as a `PermissionRequest` command hook, exec
  form: `command` = the venv's `python.exe`, `args` = [`<repo>/claude_hook.py`], `timeout` = 90.
  No matcher (all tools). Exec form avoids depending on Git Bash.
- Reads the hook JSON from stdin, builds a short summary (below), POSTs to
  `http://127.0.0.1:8765/api/approvals` and waits for the answer (HTTP timeout 80 s).
- Answer `allow` → prints
  `{"hookSpecificOutput":{"hookEventName":"PermissionRequest","decision":{"behavior":"allow"}}}`.
- Anything else (no decision, error, CMF Desk not running, timeout) → exits 0 with **no output**,
  so the normal prompt handles it. The hook never denies.
- Skips the watch (no output, immediately) for prompts that aren't approve/deny questions:
  `AskUserQuestion`, `ExitPlanMode`.
- Summary per tool: Bash/PowerShell → the command; Edit/Write/NotebookEdit → "Edit <file name>";
  WebFetch → "Fetch <host>"; MCP tools → "<server>: <tool>"; anything else → the tool name.
  Whitespace collapsed to single spaces.

### 2. CMF Desk server (new `backend/approvals.py`, endpoint in `server.py`)
- `POST /api/approvals` with `{tool, summary}` → `{"decision": "allow" | "none", "reason"}`.
  Reasons for "none": `off`, `offline`, `busy`, `timeout`, `touched`, `ended`.
- Returns `none` at once if: the toggle is off (`off`), the watch isn't connected (`offline`), or
  another request is already waiting (`busy`: only one at a time, so a press can't approve
  something not on screen; the second prompt simply uses the normal PC prompt).
- Otherwise: sends the watch notification, then waits up to 60 s for one of:
  - a `find_phone` event with `active: true` → `allow`;
  - keyboard/mouse input newer than the moment the notification was sent + 1 s grace
    (`pcactivity.last_input_ts()`, polled every 0.5 s) → `touched`;
  - the watch disconnecting → `ended`; 60 s passing → `timeout`;
  - the HTTP client going away (Claude answered at the PC / the hook was cancelled) → `ended`.
- Notification: title `Claude Code`; body `Find phone = allow. <summary>` cut to fit 128 bytes, so
  the instruction is never the part that's cut off.
- After an allow, a short confirmation notification `Allowed: <summary>` (so the user knows the
  press registered).
- While a request is waiting, Find phone presses don't beep the laptop; at all other times Find
  phone behaves as today.
- Each request and its outcome is logged (tool, outcome, seconds waited; not the full command).

### 3. Toggle
- New setting `watch_approvals` (default **on**), stored with the other settings in
  `config.json`, exposed like `forward_notifications`.
- Shown as a switch "Approve Claude Code prompts from the watch" in the Watch tab settings, and as
  a checked item "Approve from watch" in the tray menu. Both change the same setting.

### 4. Setup
- README section explaining the feature, what the watch shows, and the settings.json snippet.
- Adding the hook to `~/.claude/settings.json` is done once, with the user's OK, during
  implementation (it changes Claude Code's own config).

## Open item to settle first in the plan
- The docs don't say whether the PC prompt is shown while a PermissionRequest hook is running.
  The plan's first step checks this with a throwaway hook. Either way the design holds: if the PC
  prompt waits, touching the keyboard cancels the watch request; if both are shown, whichever
  answers first wins and the server ends the watch request when its HTTP client goes away or input
  is seen.

## Decided by the user
- The PC prompt must stay visible while the watch request waits (2026-11-29). If the check in
  "Open item" shows Claude Code hides the prompt while the hook runs, stop and bring that back to
  the user before building further.
- Design approved 2026-11-29.
- Approach A; requests go to the watch whenever the toggle is on (no "only when away" rule);
  touching the keyboard or mouse cancels the watch request.

## Calls made by the designer (not yet confirmed by the user)
- Hook in user settings, so it covers Claude Code in every project on this PC.
- Toggle defaults to on; switch in the Watch tab and the tray menu.
- 60 s watch window, 1 s input grace, one waiting request at a time (a second one goes straight
  to the PC prompt instead of queueing).
- A confirmation buzz after an allow.
- `AskUserQuestion` and `ExitPlanMode` never go to the watch.
- The command text is shown on the watch (it may contain things like tokens; it stays on the
  user's own watch).

## Left to the builder
- How the tray item changes the setting (HTTP to the local server or direct config write).
- Module/function names, test structure, how the endpoint waits (asyncio events/futures).
- Exact log wording; the switch's position in the settings card.
