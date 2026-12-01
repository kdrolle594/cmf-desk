# NBA quarter scores on the watch — design

Stage 2 (live feeds), first and only feed for now. Fake calls and mini games are skipped for now (user, 2026-12-01).

## Intent

When a quarter of any NBA game ends, the watch buzzes with that game's score, so the user can
follow every game from their wrist without watching or checking a screen.

## Goals

- A notification at the end of each quarter (Q1–Q4) of **every** NBA game, plus each overtime and the final.
- Score shown is the score at the moment the period ended.
- On/off switch in the PC app's settings, like weather.

## Non-goals

- Picking teams, close-game alerts, play-by-play, standings, other leagues (user chose every game).
- Twitch/YouTube chat and prices (other Stage 2 feed ideas, not now).
- Any new watch protocol: it uses the existing APP_NOTIFICATION path only.

## Anti-goals

- Repeating an alert: each period end alerts at most once, even after a restart or reconnect.
- Breaking anything else when ESPN fails or changes its format: the feature goes quiet and shows an error in the UI.
- Polling all day: poll fast only while a game is live.

## Constraints

- The watch shows notifications but can't reply (only "Ignore", which sends nothing). That's fine here.
- Data source: ESPN's public, unofficial scoreboard JSON
  (`site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard`). No key, and it can change without notice.
- The user accepts ~40–50 buzzes on a full night.

## Approaches considered

1. **ESPN scoreboard (chosen by the user).** Free, no key, all of today's games in one request, and states like
   "End of period" / "Halftime" / "Final" are given directly. Unofficial.
2. NBA's cdn.nba.com live feed. Free and official-origin, but more likely to block non-browser clients. Kept as a
   possible fallback if ESPN breaks; not built now.
3. Keyed sports API (API-Sports, balldontlie). Supported, but needs an account, and free tiers are delayed or capped.
   Rejected.

## Design

- `backend/nba.py`: fetches the scoreboard and turns it into game snapshots
  (id, teams' abbreviations, period, state, per-period linescores, totals). Pure functions for parsing and for
  "what's new since last poll" so it's testable from saved JSON.
- Polling loop (same shape as `weather.run`): every **60 s** while any game is in progress or starts within 15 min;
  otherwise every **60 min**. Disabled entirely when the setting is off.
- Detecting a period end, per game:
  - ESPN status is end-of-period / halftime → period N ended.
  - Status is final → "Final" (with "OT" / "2OT" if it went to overtime).
  - Fallback if a poll missed the break (period jumped from N to N+1 while live): still alert period N, using the
    score summed from the linescores for periods 1..N.
- Message (title / body), e.g. `NBA · End of Q2` / `LAL 54 – 61 BOS` (away first, the way ESPN and TV list it);
  `NBA · Final (OT)` / `LAL 118 – 115 BOS`.
- Sent with the existing notification send path; the UI shows a live "NBA" card (on/off, last alert, error).
- Settings: `nba_scores: bool` in config, default **off**; toggled through a new API endpoint like weather's.

## Calls made by Claude (check these)

- **Default off**: so it doesn't start buzzing for an existing install until it's turned on.
- **No backfill**: on startup (or turning it on) periods that already ended are recorded as seen, not alerted.
- **Seen-state survives restarts**: alerted (game id, period) pairs are kept in config for today's games only, so
  a restart mid-game doesn't re-alert.
- **Watch not connected → dropped, not queued**: old scores aren't worth a late burst of buzzes.
- **Simultaneous ends → one notification per game**: no merging. Merging would cut buzzes but would make the
  message harder to read on the small screen.
- Notification icon: the existing generic ("unknown") icon. There's no sports icon known.

## Left to the builder

- Exact ESPN field names and status values (verify against a live/saved response, and save a fixture for tests).
- UI card layout, following the weather card.
