# Approve Claude Code prompts with watch quick replies: design

Date: 2026-12-10. Status: approach chosen by the user (A); short design for approval.
Replaces the answer channel of [2026-11-29-watch-approvals-design.md](2026-11-29-watch-approvals-design.md).

## Intent
Approving a Claude Code prompt with a Find phone press is clunky and slow, and there was no way to deny.
The approval notification should offer **Allow** and **Deny** as quick replies; one tap answers the prompt.

## What the real watch does (verified 2026-12-10, map in tools/re/quick-reply-protocol.md)
- `APP_NOTIFICATION` (0065/0001) byte 1 = flags; `0x02` makes the notification repliable. The watch then offers its
  stored phrase list.
- A tap sends `ffff/a06e`: `[01][icon][00][ts 4B BE][titleLen][title][reply text]`. `ts` is the notification's own
  timestamp. One tap = one packet.
- Answer `ffff/906e [00]` = success (the watch shows "successful"); `[03]` = replyFail (from the app's code).
- Phrase list: read `ffff/9073 [00]` -> `ffff/a073 [01][count]{[id][len LE16][UTF-8]}`; write the same layout on
  `ffff/9073` (watch answers `a073 [00]`). The list is now "Allow", "Deny" (written with the user's OK).
- No command exists to remove a notification from the watch (every command in Nothing X was checked). A replied
  notification stays until dismissed on the watch.

## Goals
- Approval notifications are repliable; **Allow** allows, **Deny** denies (Claude Code is told "denied").
- A tap counts only for the prompt it was shown with (matched by timestamp) and only while that prompt waits.
- The watch shows "successful" for a tap that counted and "failed" for one that didn't.
- On every connect, CMF Desk makes sure the phrase list is exactly Allow, Deny.

## Non-goals
- Several prompts waiting at once (approach B), waiting without a limit (approach C).
- Removing the notification from the watch (not possible).
- Restoring the factory phrase list from the UI (the backup is in the RE notes).

## Anti-goals
- A stale or mismatched tap approving anything.
- Leaving extra notifications behind: the "approved" follow-up notification is dropped, since the watch's own
  "successful" screen replaces it.
- Find phone approving anything (it goes back to only ringing the PC).
- Blocking Claude Code when CMF Desk or the watch is unavailable (unchanged: no output, normal prompt).

## Approaches (user chose A)
- **A. Swap only the answer channel (chosen).** Keep hook, endpoint, 60 s window, touch-to-cancel, one at a time.
- B. A plus several prompts waiting at once. More change for a rare case.
- C. A without the 60 s window and touch-to-cancel. A forgotten notification could answer a prompt much later.

## How it works
1. **Watch (`backend/watch.py`, `protocol.py`)**: `notify(..., reply=True)` sets flags `0x02` and returns the
   timestamp it sent. New commands `QUICK_REPLY` (a06e, parsed into ts/title/text), `QUICK_REPLY_RESULT` (906e),
   `QUICK_REPLY_LIST_SET`/`GET` (9073) and `QUICK_REPLY_LIST_RET` (a073). a06e is emitted as a `quick_reply` event.
2. **Phrase list**: after auth, read the list; if it isn't exactly [Allow, Deny], write it. Read-only when it's
   already right, so it doesn't rewrite stored settings on every connect.
3. **Approvals (`backend/approvals.py`)**: `request()` sends the repliable notice and remembers its timestamp.
   `on_quick_reply(ts, text)` returns success/fail: success only when a request is waiting, `ts` matches and the
   text is Allow or Deny; the request then ends as `allowed` or `denied`. Anything else -> fail. Find-phone hooks
   and the grace window are removed (a tap can't be made before the notice exists).
4. **Server**: on `quick_reply`, ask approvals and send `906e [00]` or `[03]`. Find phone always rings.
5. **Endpoint/hook**: the decision can be `allow`, `deny` or `none`. The hook prints a `deny` decision
   (`behavior: "deny"`, message "Denied from the watch") only when it's signed, exactly like allow.

## Prompts that aren't allow/deny (unchanged)
- Multi-choice prompts (`AskUserQuestion`, `ExitPlanMode`) skip the watch: the hook returns no output at once and
  the normal prompt answers them at the PC.
- Claude Code's "Yes, and don't ask again" option is not offered from the watch; Allow approves only this once.

## After merge
- The user wants an overview of the whole process, brief and detailed, once this is merged to main.

## Left to the builder
- Names, logging, and tests (unit tests for parsing, matching, stale taps, list check; hook signing for deny).
- Updating README and the old design's "Find phone" mentions.
