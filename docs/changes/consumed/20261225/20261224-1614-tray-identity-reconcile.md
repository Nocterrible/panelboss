# Tray identity rebuild: single Shell identity, query-verified reconcile

date: 2026-12-24
project: panelboss
wave: Mission D (tray duplicate-icons rebuild, 0.3.8 installed report)
base_sha: 7c5f94f10ae263c25f99e0a42676b221bbca9f72
ledger: none
files:
  - panelboss/tray.py
  - panelboss/tray_identity.py
  - scripts/visible_test.py
Doc: KNOWN-BUGS / tray duplicate icons

## What changed
- At most ONE Shell tray identity is live per process at any time. The
  identity layer lives in `panelboss/tray_identity.py` (split out of
  `tray.py` at the gate). The Shell itself is the oracle: `Shell_NotifyIconGetRect` (`_slot_live`)
  answers whether the GUID slot or the `(hWnd, uID=1)` slot is live:
  `S_OK` and `S_FALSE` (icon exists, rect unavailable) count LIVE,
  `E_FAIL` is not found, any other HRESULT is unknown - an unknown probe
  leaves the Shell identities untouched (no ADD, no DELETE, one once INFO
  line); `_clear_slot` skips the verify loop only on unknown/unverifiable
  shells (one legacy fail-open DELETE).
- `_clear_slot` probes first (not-live slot: no NIM_DELETE), then deletes
  and RE-QUERIES until the Shell says the slot is gone - the blind
  `time.sleep(0.05)` twin-kill is gone; a late async commit (windows-rs
  #5284) is caught by query.
- A refused GUID `NIM_ADD`: the 2-retry ladder queries before/after each
  retry; if the slot is live the tray ADOPTS it (latch stays up, zero
  uID adds). A refused-and-not-live add is settle-probed (2 x 0.05 s,
  shared helper with `_reconcile`) before the latch drops: if the slot
  turns live it is adopted, else the latch drops to `uID=1`, the GUID
  slot is cleared before and after the uID-only ADD, and a WARNING fires
  if the postcondition (`no GUID live AND uID=1 live`) is violated.
- `_stamp_identity` is authoritative both ways: `uID=1` always, NIF_GUID
  stamped while the latch is up and explicitly stripped while it is down.
- `_reconcile(icon)` replaces the latch-gated `_reclaim_guid`: an
  idempotent state function (not latch-gated) that clears the twin
  identity by query and re-ADDs the single identity in pystray `_show`'s
  struct shape (`NIF_MESSAGE|NIF_ICON|NIF_TIP|NIF_GUID`, callback
  `WM_NOTIFY`, live `hIcon`, `szTip`), then forces the slot to the
  CURRENT image (`icon._update_icon()` + `Tray._state = None`).
- `_reconcile` runs from both chained message handlers
  (`WM_TASKBARCREATED`, `WM_DISPLAYCHANGE` - the display single-shot is
  dropped) and from one-shot +3/+10/+30 s timers after ready that only
  post a private window message; the reconcile always executes on the
  pump thread. Also a query-only post-first-ADD check clears a live GUID
  twin after the uID fallback.
- `scripts/visible_test.py`: stateful Shell double (live set keyed by
  GUID bytes / `(hwnd, uid)`, S_OK/E_FAIL GetRect oracle, `late_commit(k)`)
  plus pins: late-commit twin, adopted async commit, no-WM reconcile,
  re-claim ADD shape, no-GUID-while-down, reconcile failure path, and
  unconditional chained reconcile. The old display-single-shot pins were
  replaced (contract change).

## Doc impact
A doc reader should know: the tray keeps a single Shell identity decided
and repaired by `Shell_NotifyIconGetRect` query (never by sleep counts);
the `(hWnd, uID=1)` fallback is still used only when a Shell refuses
NIF_GUID, and the reconcile path re-claims the GUID identity on explorer
restart, display change, or the post-ready timer ticks.

## Before -> after
fallback twin-killed by two 0.05 s blind deletes and GUID re-claim only on
first display change / taskbar-created -> twin identity found and cleared
by GetRect query, refused async GUID add adopted, reconcile runs
unconditionally on both triggers and the ready timers.

## Limits
Live-Shell behaviour of `Shell_NotifyIconGetRect` on this box was not
probed with the production GUID (the test drives the oracle through the
stateful double; the live run exercised real NIM_ADD/NIM_MODIFY/NIM_DELETE
with the TEST guid). The +3/+10/+30 s timer path and the pump-thread
reconcile handler were not exercised against a live Explorer restart.
