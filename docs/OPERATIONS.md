# PanelBoss — Operations

## Release version

Current release: **0.3.9** — `panelboss.__version__ = "0.3.9"`
(`panelboss/__init__.py:9`). The download CTA in `index.html:39`
points at `PanelBoss-0.3.9-user.msi`. Shipped as tag `v0.3.9` at
`42100c7` (ledger 2143).

## Logging — frame line

The per-poll camera `frame: present=%s score=%.2f` line
(`panelboss/state/_cams.py:289` `_log_frame`) speaks at INFO only on
a verdict change — the dedupe key is `(present, rounded score)`,
with no eye/`_vote_index` in the key — or when
`FRAME_LOG_HEARTBEAT_SEC` (60 s, `_cams.py:52`) has elapsed since
the last INFO frame line. Unchanged repeats go to DEBUG with the
` (unchanged)` suffix (`_cams.py:307`). Expect transition +
heartbeat, not one INFO line per poll.

Unverified: the Dec-24 log census behind this change (11,886 of
12,481 lines in one 5 h `panelboss.log.1`) is from the note; a live
log re-measure happens after the next boot on the new build.

## Update handoff

The detached update handoff bat (`update.APPLY`,
`panelboss/update.py:224`) is receipt-only: the first write after
line 1 is the `handoff started` receipt (`update.py:244`), every
other write is a `>>` receipt into the app's `update.log` or
`>nul 2>nul` — no bare stdout echoes. The frozen-branch handoff
spawn (`_msi_done`, `panelboss/ui/window/_general.py:610-614`)
pins the child's `stdin`/`stdout`/`stderr` to `subprocess.DEVNULL`,
so cmd never inherits the windowed parent's NULL handles.

Unverified: the live msiexec install path was not re-run; the
DETACHED spawn was exercised through the harness only (fake Popen,
InlineThread).
