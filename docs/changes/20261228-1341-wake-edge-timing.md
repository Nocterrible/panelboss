# Presence present edge fires at the wake decision
date: 2026-12-28
project: panelboss
wave: wake-edge-043
base_sha: fb5bade71bac1b4b2c2f1ced2128f658a3854a3a
ledger: 3410
files:
  - panelboss/state/_power.py
  - scripts/presence_push_test.py
Doc: OPERATIONS / presence push
## What changed
- `_wake` and `_force_on` now call `_presence_edge("present", ...)` at the top
  (after the "waking after" log / harmless power-on log, before
  `_release_camera`, `_away_lift` and `display.wake`), with the same reason
  derivation and score/who values; the old end-of-function emit is removed.
- One push and one log line per wake via PresencePush state dedupe;
  `_off_phase`'s trailing explicit edge is kept as the stubbed-`_wake` cover.
- Payload v2, timings, scoring and the paused/snoozed guard are unchanged.
## Doc impact
- Presence push present edge now fires before the blocking display wake tail
  (measured gap away: lifted -> push sent drops from ~1.6-2.5 s to the sender
  tick ~0.05 s after the wake decision).
## Before -> after
- Present edge emitted at end of `_wake` after `display.wake` -> emitted at top of `_wake` before `display.wake`.
## Limits
- Offline tests only; no live desk measurement in this lane.
