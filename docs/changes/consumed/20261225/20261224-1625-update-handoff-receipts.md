# Update handoff: receipt-only detached bat, DEVNULL child std handles
date: 2026-12-24
project: panelboss
wave: mission-release-039
base_sha: 7c5f94f10ae263c25f99e0a42676b221bbca9f72
ledger: none
files:
  - panelboss/update.py
  - panelboss/ui/window/_general.py
  - scripts/update_test.py
Doc: OPERATIONS / update handoff
## What changed
- The detached update handoff bat (`update.APPLY`) now writes receipts only: the first write after line 1 is `handoff started`, every other write is a `>>` receipt into the app's `update.log` or `>nul 2>nul`; every bare stdout echo is gone and the store-backup `mkdir` line carries `>nul 2>nul`.
- The frozen-branch handoff spawn (`_msi_done`, `panelboss/ui/window/_general.py:609-614`) pins the child's `stdin`/`stdout`/`stderr` to `subprocess.DEVNULL`, so cmd never inherits the windowed parent's NULL handles (the Dec 2 "nonexistent pipe" abort class).
- `scripts/update_test.py` pins the receipt ordering (`handoff started` before the killer), the bare-stdout scan, the `mkdir` redirect and the DEVNULL spawn.
## Doc impact
OPERATIONS readers should note that the update handoff bat is receipt-only and its spawned cmd has NUL std handles.
## Before -> after
handoff bat wrote bare echoes into a detached NULL stdout (aborting cmd mid-script) and inherited parent handles -> receipt-only bat with `>nul 2>nul` on every non-receipt write and DEVNULL child handles.
## Limits
The live msiexec install path was not re-run; the DETACHED spawn was exercised through the harness only (fake Popen, InlineThread).
