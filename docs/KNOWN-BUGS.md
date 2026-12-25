# PanelBoss — Known bugs

Live docket. Fixed entries are kept as tombstones (`fixed in <sha>`),
not deleted.

## Tray duplicate icons — fixed in 42100c7 (v0.3.9)

Two Shell tray identities could be live at once (a GUID `NIF_GUID`
slot and the `(hWnd, uID=1)` fallback), showing duplicate tray
icons. The identity layer in `panelboss/tray_identity.py` now keeps
at most one Shell identity live per process, decided and repaired by
query, never by sleep counts: `Shell_NotifyIconGetRect` (`_slot_live`,
`tray_identity.py:162`) is the oracle — `S_OK` and `S_FALSE` count
live, `E_FAIL` is not found, any other HRESULT is unknown and leaves
the Shell identities untouched. `_clear_slot` (`tray_identity.py:207`)
probes first, then deletes and re-queries until the Shell says the
slot is gone; a refused GUID `NIM_ADD` is adopted if the slot turns
live, else the latch drops to `uID=1`. `_reconcile`
(`tray_identity.py:514`) re-claims the single identity on
`WM_TASKBARCREATED` / `WM_DISPLAYCHANGE` and on the +3/+10/+30 s
post-ready timers, always on the pump thread. The `(hWnd, uID=1)`
fallback is used only when the Shell refuses `NIF_GUID`.

Unverified: live-Shell behaviour of `Shell_NotifyIconGetRect` on this
box was not probed with the production GUID (the test drives the
oracle through a stateful double; the live run exercised real
`NIM_ADD`/`NIM_MODIFY`/`NIM_DELETE` with the test GUID), and the
+3/+10/+30 s timer path and pump-thread reconcile handler were not
exercised against a live Explorer restart.
