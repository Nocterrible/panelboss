# Frame log dedupe: INFO on verdict change or 60 s heartbeat, DEBUG otherwise
date: 2026-12-24
project: panelboss
wave: mission-release-039
base_sha: 7c5f94f10ae263c25f99e0a42676b221bbca9f72
ledger: none
files:
  - panelboss/state/_cams.py
  - panelboss/state/_boot.py
  - scripts/blackvote_test.py
Doc: OPERATIONS / logging
## What changed
- The per-poll camera `frame: present=%s score=%.2f` line now speaks at INFO only on a verdict change `(present, rounded score)` or when `FRAME_LOG_HEARTBEAT_SEC` (60 s) has elapsed since the last INFO frame line; unchanged repeats go to DEBUG with the ` (unchanged)` suffix.
- The dedupe key drops the rotating `_vote_index`: the log line carries no eye, and including it defeated the dedupe on the multi-eye roster (every poll alternated the eye index -> every poll logged INFO).
- `scripts/blackvote_test.py` gains the LAW 2b pins (20 identical polls -> 1 INFO + 9 DEBUG, change re-speaks, heartbeat fires) and the LAW 2c two-eye alternating pin (`index = [0, 2]`, same verdict across alternating eyes -> 1 INFO).
## Doc impact
OPERATIONS log-volume expectations change: the camera verdict line is transition + heartbeat, not per poll.
## Before -> after
11,886 of 12,481 lines in one 5 h `panelboss.log.1` were this per-poll INFO line -> INFO on change/heartbeat, DEBUG on unchanged repeats (and multi-eye rosters dedupe too).
## Limits
The measured expectation comes from the Dec-24 log census; a live log re-measure happens after the next boot on the new build.
