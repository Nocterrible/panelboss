"""Tray Shell identity layer: at most ONE identity live per process,
decided and repaired by Shell_NotifyIconGetRect query.

THE TWIN LAWS (owner, Nov 23; the Nov 21 twin-icon incident - every clause
carries its citation, no new law without one): a REFUSED GUID-stamped
NIM_ADD may still COMMIT ASYNCHRONOUSLY (windows-rs issue #5284: do not
follow a failed GUID add with a blind DELETE); the GUID identity and the
(hWnd, uID) identity are SEPARATE Shell keys (MSDN NOTIFYICONDATA: NIF_GUID
+ guidItem keys the slot apart from the window/id pair), so the fallback
that keeps uID=1 and drops the GUID lands a SECOND, coexisting registration
- two live icons, the Nov 21 twin. The fallback never uses uID=0 (uID=0 is
the un-pinned churn this shim exists to kill). THE INVARIANT (Mission D
rebuild): at most ONE Shell identity is live per process at any time.

The Shell ITSELF is the oracle - Shell_NotifyIconGetRect (_slot_live)
answers whether an identity is registered right now: hr 0 (S_OK) and hr 1
(S_FALSE: the icon exists, its rect is unavailable) count LIVE; hr
0x80004005 (E_FAIL) is not found; ANY other HRESULT (E_INVALIDARG on a
stale hWnd, a missing export) is UNKNOWN. An unknown probe never drives a
decision: _reconcile leaves the Shell identities alone (no ADD, no
DELETE, ONE once INFO line); _clear_slot skips the verify loop only on
unknown/unverifiable shells (one legacy fail-open DELETE). Every delete /
fallback / adopt decision is verified by query, never by a sleep count:
_clear_slot loops DELETE + re-query until the Shell says the slot is gone
(a late async commit is caught BY QUERY); a refused GUID add whose slot
is live - probed again after settle beats, through the same helper
_guid_slot_live_settled the ladder and _reconcile share - is ADOPTED, not
twin-killed; the ghost sweep clears both identities before the first ADD;
_stamp_identity is authoritative both ways (uID=1 always; NIF_GUID stamped
while the latch is up and explicitly STRIPPED while it is down); and
_reconcile(icon) - a latch-independent, idempotent state function -
repairs any drift back to the single identity (GUID while the latch is up,
uID=1 while it is down), fired from pystray's _message_handlers on
WM_TASKBARCREATED and WM_DISPLAYCHANGE and from the one-shot +3/+10/+30 s
pump-thread ticks after ready.

pystray 0.19.5 calls Shell_NotifyIcon through a struct it fills with
hID=id(self), a field NOTIFYICONDATAW does not have: ctypes drops the
unknown kwarg, every NIM_* call reaches the Shell with uID=0 and no
NIF_GUID, and Windows keys the tray slot on (executable path, uID) - the
churn (venv pythonw re-execs base pythonw, a frozen exe is a third path).
_stamp_identity fixes the identity at the one choke point every NIM_* call
passes; pystray's own files are never touched. Wrap verified against
pystray 0.19.5 (NOTIFYICONDATAW fields at _util\\win32.py:153-168, the
call site at _win32.py:337); any other version logs a warning at import.
The namespace string was reminted on the v0.1.0 rename, so the first run
after it owes one re-pin out of the overflow flyout (the pre-rename slot
stays registered until it is deleted).
"""

from __future__ import annotations

from importlib import metadata

import ctypes
import logging
import time
import uuid

from pystray._util import win32

log = logging.getLogger("tray")

# one fixed GUID, minted from the app name, so every NIM_* call of every
# process that runs this app (venv pythonw, base pythonw, frozen exe) keys
# on the SAME tray slot; Windows 10 1903+ honors NIF_GUID.
_GUID = uuid.uuid5(uuid.NAMESPACE_DNS, "panelboss.tray")

_S_OK = 0
_S_FALSE = 1
_E_FAIL = 0x80004005        # Shell_NotifyIconGetRect's "not found"


def _last_err():
    """The last Win32 error code for the refused-NIM warning lines (the
    zero silent transitions law, DELTA 3): pystray's win32 module imports
    ctypes without a kernel32 alias, so fetch it here."""
    return ctypes.windll.kernel32.GetLastError()


def _guid_item(guid):
    """A NOTIFYICONDATAW.GUID holding `guid`'s sixteen bytes: mixed-
    endian (first three fields read big-endian so the in-memory little-
    endian fields textify to uuid str()); last eight bytes straight
    across. scripts/visible_test.py reuses this to swap in a TEST guid so
    its ADD/DELETE never collide with a running app's icon."""
    item = win32.NOTIFYICONDATAW.GUID(
        Data1=int.from_bytes(guid.bytes[0:4], "big"),
        Data2=int.from_bytes(guid.bytes[4:6], "big"),
        Data3=int.from_bytes(guid.bytes[6:8], "big"))
    item.Data4[:] = guid.bytes[8:16]
    return item


_GUID_ITEM = _guid_item(_GUID)

_guid_live = True           # cleared by the NIM_ADD rejection fallback;
                            # NOT permanent - _reconcile restores it

_RAW_NOTIFY = None          # the unwrapped Shell_NotifyIcon (set by
                            # _wrap_shell_notify): the ladder helpers
                            # (_clear_slot, _reconcile) call it for shapes
                            # that must not be re-stamped or re-entered

_GET_RECT = None            # bound below
_GET_RECT_WARNED = False
_LAST_HR = None             # raw HRESULT of the last _slot_live probe


class _NOTIFYICONIDENTIFIER(ctypes.Structure):
    """NOTIFYICONIDENTIFIER for Shell_NotifyIconGetRect: {cbSize DWORD,
    hWnd HWND, uID UINT, guidItem GUID}; a zero guidItem keys on
    (hWnd, uID)."""
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint),
        ("guidItem", win32.NOTIFYICONDATAW.GUID),
    ]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _bind_get_rect():
    """Bind Shell_NotifyIconGetRect (shell32) -> query(hwnd, uid,
    guid_item_or_None) -> HRESULT int, or None when the export is missing
    (elder Shell) - callers fail open (unknown)."""
    try:
        fn = ctypes.windll.shell32.Shell_NotifyIconGetRect
        fn.argtypes = (ctypes.POINTER(_NOTIFYICONIDENTIFIER),
                       ctypes.POINTER(_RECT))
        fn.restype = ctypes.c_long
    except Exception:
        return None

    def query(hwnd, uid, guid_item):
        ident = _NOTIFYICONIDENTIFIER()
        ident.cbSize = ctypes.sizeof(_NOTIFYICONIDENTIFIER)
        ident.hWnd = hwnd
        ident.uID = uid
        if guid_item is not None:
            ident.guidItem = guid_item
        rect = _RECT()
        try:
            hr = fn(ctypes.byref(ident), ctypes.byref(rect))
        except Exception:
            return None
        return int(hr) & 0xFFFFFFFF
    return query


_GET_RECT = _bind_get_rect()


def _slot_live(hwnd, uid, guid_item_or_None):
    """The Shell's own answer to "is this identity live right now?"
    (Shell_NotifyIconGetRect, the NOTIFYICONIDENTIFIER oracle):
    hr == 0 (S_OK) -> True (live); hr == 1 (S_FALSE) -> True (the icon
    exists, its rect is unavailable); hr == 0x80004005 (E_FAIL) -> False
    (not found); ANY other hr (E_INVALIDARG on a stale hWnd, a missing
    API, an exception) -> None = unknown, cannot verify - callers leave
    the Shell identities alone on None. Query by GUID when
    guid_item_or_None is given, by (hWnd, uID) when it is None. The raw
    hr of the last probe is kept in _LAST_HR."""
    global _GET_RECT_WARNED, _LAST_HR
    query = _GET_RECT
    if query is None:
        hr = None
    else:
        try:
            hr = query(hwnd, uid, guid_item_or_None)
        except Exception:
            hr = None
    _LAST_HR = hr
    if hr == _S_OK or hr == _S_FALSE:
        return True
    if hr == _E_FAIL:
        return False
    if not _GET_RECT_WARNED:
        _GET_RECT_WARNED = True
        log.warning("tray: Shell_NotifyIconGetRect cannot verify (hr=%s) "
                    "- slot presence unknown; callers leave the Shell "
                    "identities alone", hr)
    return None


def _slot_data(hwnd, uid, guid_item_or_None):
    """A minimal NOTIFYICONDATAW naming one Shell identity: GUID-stamped
    only when guid_item_or_None is given, else the (hWnd, uID) key."""
    data = win32.NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(win32.NOTIFYICONDATAW)
    data.hWnd = hwnd
    data.uID = uid
    if guid_item_or_None is not None:
        data.uFlags |= win32.NIF_GUID
        data.guidItem = guid_item_or_None
    return data


def _clear_slot(hwnd, uid, guid_item_or_None, tries=10, beat=0.05):
    """Sole source of truth for slot presence: probe, then NIM_DELETE +
    re-query _slot_live until the Shell says the identity is gone - a
    sleep is never evidence (windows-rs #5284 late commits are caught BY
    QUERY). First probe False -> nothing to delete: return True with NO
    NIM_DELETE. First probe None -> legacy fail-open: ONE best-effort
    delete, no verify loop (the Shell cannot say), return True. First
    probe True -> delete + re-query loop; True = absent by query, or
    unverifiable/unknown after the delete attempt; False = still live
    after `tries` beats (WARNING)."""
    data = _slot_data(hwnd, uid, guid_item_or_None)
    try:
        live = _slot_live(hwnd, uid, guid_item_or_None)
    except Exception:
        live = None
    if live is False:
        return True
    if live is None:
        try:
            _RAW_NOTIFY(win32.NIM_DELETE, data)
        except Exception:
            log.exception("tray: the fail-open slot delete failed")
        return True
    for _attempt in range(tries):
        try:
            _RAW_NOTIFY(win32.NIM_DELETE, data)
        except Exception:
            log.exception("tray: the slot delete failed")
            return False
        if _slot_live(hwnd, uid, guid_item_or_None) is not True:
            return True
        time.sleep(beat)
    log.warning("tray: the %s slot is still live after %d delete tries",
                "GUID" if guid_item_or_None is not None else "(hWnd,uID)",
                tries)
    return False


def _guid_slot_live(hwnd):
    """The GUID slot's live state with the unknown kept: True / False /
    None - the one helper both the ladder and _reconcile ask."""
    return _slot_live(hwnd, 1, _GUID_ITEM)


def _guid_slot_live_settled(hwnd, beats=2, beat=0.05):
    """Shared settle check before the refused-GUID-ADD latch drop: a
    fresh ADD's Shell-side GetRect can lag (~300 ms reported), so probe,
    then re-probe after each of `beats` beats; True if the slot turns
    live (callers ADOPT), else the last probe's answer (False or None)."""
    live = _guid_slot_live(hwnd)
    for _ in range(beats):
        if live is True:
            return True
        time.sleep(beat)
        live = _guid_slot_live(hwnd)
    return live


try:
    # the pump-thread marshal for the one-shot reconcile timers (fail
    # open: no message -> the timers never start, the message-handler
    # triggers still reconcile)
    _RECONCILE_TICK = win32.RegisterWindowMessage("PanelBossReconcileTick")
except Exception:
    _RECONCILE_TICK = 0


def _stamp_identity(data):
    """Authoritative BOTH ways: uID=1 on every call, and the NIF_GUID
    stamp follows the latch exactly - stamped with _GUID_ITEM while the
    Shell accepts it, explicitly STRIPPED while the latch is down.
    pystray sends no uID at all (its hID kwarg is not a struct field and
    ctypes drops it), so without this every call carries uID=0 and each
    new process image gets a new slot. uID=1 is unconditional - the
    fallback never uses uID=0. No call leaks a GUID stamp while down."""
    data.uID = 1
    if _guid_live:
        data.uFlags |= win32.NIF_GUID
        data.guidItem = _GUID_ITEM
    else:
        data.uFlags &= ~win32.NIF_GUID
        data.guidItem = win32.NOTIFYICONDATAW.GUID()


def _post_first_add_check(hwnd):
    """(c) after the first-ADD path lands: while the latch is down (the
    uID fallback landed), a live GUID twin is cleared BY QUERY - never a
    blind delete. The latch-up success path already swept both identities
    before its ADD and no refused GUID add happened, so there is nothing
    to clean there."""
    if _guid_live:
        return
    if _guid_slot_live(hwnd) is True:
        log.warning("tray: a GUID twin is live after the fallback ADD; "
                    "clearing it (query-verified)")
        _clear_slot(hwnd, 1, _GUID_ITEM)


def _wrap_shell_notify():
    """The identity stamp lives at the one choke point every NIM_* call
    passes: the module attribute pystray._win32.Icon._message looks up at
    call time. Whatever is there now gets wrapped (the raw windll
    function, or a test spy that got there first), so an outer observer
    still sees the stamped struct. The unwrapped inner is kept
    module-level as _RAW_NOTIFY for the ladder helpers that must send
    un-re-stamped shapes."""
    global _guid_live, _RAW_NOTIFY
    inner = win32.Shell_NotifyIcon
    _RAW_NOTIFY = inner

    def stamped(code, data):
        global _guid_live
        _stamp_identity(data)
        first_add = False
        if code == win32.NIM_ADD and not getattr(
                stamped, "_added_once", False):
            # ghost reclaim (owner UAT, Oct 15): Stop-Process kills skip
            # NIM_DELETE and leave the Shell holding our (path, uID) slot
            # with a dead owner; a fresh ADD then ANSWERS TRUE and renders
            # NOTHING. DUAL-IDENTITY SWEEP (twin laws, module doc): the
            # GUID slot and the (hWnd, uID=1) slot are SEPARATE Shell
            # keys - a forced-killed uID-only fallback leaves that second
            # slot behind too, so delete both before the first ADD.
            stamped._added_once = True
            first_add = True
            if not inner(win32.NIM_DELETE, data):
                log.info("tray: ghost-sweep GUID delete missed (err=%s)"
                         " - benign", _last_err())
            unkeyed = win32.NOTIFYICONDATAW.from_buffer_copy(bytes(data))
            unkeyed.uFlags &= ~win32.NIF_GUID
            unkeyed.guidItem = win32.NOTIFYICONDATAW.GUID()
            if not inner(win32.NIM_DELETE, unkeyed):
                # best-effort (gate finding 3): only reaches a same-path
                # uID ghost if DELETEs key like ADDs (measured for ADD,
                # Oct 15 UAT; INFERRED here) - a miss is benign.
                log.info("tray: ghost-sweep uID delete missed (err=%s)"
                         " - benign", _last_err())
            time.sleep(0.05)
        ok = bool(inner(code, data))
        if not ok and code == win32.NIM_ADD and _guid_live:
            # zero silent transitions: this refusal is the moment the
            # retry-ladder and fallback decisions below are made
            log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                        "ADD", _last_err(), _guid_live)
            hwnd = data.hWnd
            # the common refused ADD is our OWN hide-then-show race
            # (NIM_DELETE then immediate NIM_ADD while the Shell still
            # holds the GUID slot -> already-exists), not a GUID-blind
            # Shell. Reclaim first: delete, breathe, re-ADD unchanged -
            # only after two refusals treat the Shell as GUID-blind. THE
            # QUERY ORACLE (Mission D): before/after each retry ask the
            # Shell (_slot_live): a refused GUID ADD may have COMMITTED
            # ASYNCHRONOUSLY (windows-rs #5284) - live means ADOPT it.
            for _attempt in range(2):
                if _guid_slot_live(hwnd) is True:
                    log.info("refused GUID add is live in the Shell - "
                             "adopted")
                    return True
                if not inner(win32.NIM_DELETE, data):
                    log.warning("tray: NIM_%s refused (err=%s, "
                                "guid_live=%s)", "DELETE",
                                _last_err(), _guid_live)
                time.sleep(0.05)
                ok = bool(inner(code, data))
                if not ok:
                    log.warning("tray: NIM_%s refused (err=%s, "
                                "guid_live=%s)", "ADD",
                                _last_err(), _guid_live)
                if ok:
                    log.info("tray: reclaimed the GUID slot after a "
                             "refused add (the Shell was mid-release)")
                    return True
                if _guid_slot_live(hwnd) is True:
                    log.info("refused GUID add is live in the Shell - "
                             "adopted")
                    return True
            # settle beats before the latch drop: a fresh ADD's Shell-side
            # GetRect can lag; if the slot turns live we ADOPT, else the
            # Shell is treated as GUID-blind (the identity then rests on
            # uID=1 alone - never uID=0 - and _reconcile re-stamps the
            # GUID at the next trigger). Same helper as _reconcile.
            settled = _guid_slot_live_settled(hwnd)
            if settled is True:
                log.info("refused GUID add is live in the Shell - "
                         "adopted")
                return True
            _guid_live = False
            log.warning("the Shell refused the NIF_GUID add; the tray "
                        "identity now rests on uID=1 alone")
            # clear the GUID slot BEFORE the uID ADD and again AFTER
            # (query-verified, _clear_slot) - no blind twin-kill
            _clear_slot(hwnd, 1, _GUID_ITEM)
            data.uFlags &= ~win32.NIF_GUID
            data.guidItem = win32.NOTIFYICONDATAW.GUID()
            ok = bool(inner(code, data))
            if not ok:
                log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                            "ADD", _last_err(), _guid_live)
            else:
                log.warning("tray: registered under (hWnd,uID=1) after "
                            "GUID refusal")
            _clear_slot(hwnd, 1, _GUID_ITEM)
            # postcondition, written as code: no GUID slot live AND the
            # uID=1 slot live; WARNING when the Shell says otherwise
            guid_live_now = _guid_slot_live(hwnd)
            uid_live_now = _slot_live(hwnd, 1, None)
            if (guid_live_now is not None and uid_live_now is not None
                    and (guid_live_now or not uid_live_now)):
                log.warning("tray: post-fallback twin postcondition "
                            "violated: GUID live=%s, uID=1 live=%s",
                            guid_live_now, uid_live_now)
        if first_add and ok:
            _post_first_add_check(data.hWnd)
        # a non-ADD refusal falling through here (pystray's before-the-ADD
        # NIM_MODIFY on the first show, which always misses because the
        # icon is not registered yet) is setup, not a transition
        return ok

    win32.Shell_NotifyIcon = stamped
    return stamped


_wrap_shell_notify()

try:                       # the wrap, the _message_handlers table and
    _PS_VERSION = metadata.version("pystray")   # the hID bug were all
except Exception:          # verified against pystray 0.19.5 only:
    _PS_VERSION = "?"      # shout before the silent breakage does
if _PS_VERSION != "0.19.5":
    log.warning("tray identity shim is verified against pystray "
                "0.19.5, running %s: check that the Shell_NotifyIcon "
                "wrap still fits" % _PS_VERSION)

# ------------------------------------------------- twin-law reconcile ---
# The single-identity state function (twin laws, module doc): at most ONE
# Shell identity live per process. While the latch is up the icon lives on
# the GUID slot, while it is down on (hWnd, uID=1) - and a refused GUID
# ADD may still be born asynchronously (windows-rs #5284). _reconcile is
# NOT latch-gated and is IDEMPOTENT: it asks the Shell (_slot_live) what
# is live and repairs by query. It fires from pystray's _message_handlers
# table (the hook idiom, see _MENU_READY in tray.Tray._ready; chained,
# never replacing - pystray keeps re-showing the icon on both messages) on
# WM_TASKBARCREATED and WM_DISPLAYCHANGE, and from the one-shot +3/+10/+30
# s timers after ready (the timers only POST a private message; the
# reconcile itself always runs on the pump thread).
_RECLAIM_HOOKED = False
_RECONCILE_UNKNOWN_LOGGED = False


def _reconcile_probe_unknown():
    """A probe needed for a decision answered None (unknown HRESULT):
    fail open from the DECISION - leave every Shell identity alone (no
    ADD, no DELETE) and say so ONCE."""
    global _RECONCILE_UNKNOWN_LOGGED
    if not _RECONCILE_UNKNOWN_LOGGED:
        _RECONCILE_UNKNOWN_LOGGED = True
        hr = _LAST_HR
        shown = hex(hr) if isinstance(hr, int) else hr
        log.info("tray: identity probe cannot verify (hr=%s) - leaving "
                 "the Shell identities alone", shown)
    return None


def _add_struct(icon, guid_item_or_None):
    """The reconcile NIM_ADD struct in pystray _show's shape:
    NIF_MESSAGE | NIF_ICON | NIF_TIP with uCallbackMessage=WM_NOTIFY,
    the live hIcon and the title - plus NIF_GUID when the GUID identity
    is being added. The old re-claim struct carried NIF_GUID alone
    (flags 0x20): a slot born that way has no callback, icon or tip."""
    data = win32.NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(win32.NOTIFYICONDATAW)
    data.hWnd = icon._hwnd
    data.uID = 1
    data.uFlags = (win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP)
    data.uCallbackMessage = win32.WM_NOTIFY
    icon._assert_icon_handle()
    data.hIcon = icon._icon_handle
    data.szTip = icon.title
    if guid_item_or_None is not None:
        data.uFlags |= win32.NIF_GUID
        data.guidItem = guid_item_or_None
    return data


def _force_current_image(icon):
    """After a reconcile ADD the fresh slot would otherwise sit on its
    birth bitmap (the gray "unknown" of run()) until the next state beat
    - and set_state's diff-guard would even skip that beat. Push the
    CURRENT image through pystray's own _update_icon (releases and
    re-asserts the handle, NIM_MODIFYs NIF_ICON, sets _icon_valid) and
    reset the Tray._state diff-guard so the next beat repaints too. Runs
    on the pump thread; when the Tray sink is known its _paint_lock
    serialises the handle with set_state."""
    tray = getattr(icon, "_tray_sink", None)
    lock = getattr(tray, "_paint_lock", None) if tray is not None else None
    try:
        if lock is not None:
            with lock:
                icon._update_icon()
        else:
            icon._update_icon()
    except Exception:
        log.exception("tray: the post-reconcile repaint failed")
    if tray is not None:
        tray._state = None


def _reconcile(icon):
    """The single-identity state function (module doc). NOT latch-gated,
    IDEMPOTENT, decided by Shell_NotifyIconGetRect query:
    - latch up:   clear a live (hWnd, uID=1) twin, ensure the GUID slot
                  is live (ADD in pystray _show's shape); a refused GUID
                  add is settle-probed (2 x 0.05 s) for an async commit
                  and ADOPTED when live; still not live -> drop the latch
                  and fall back to (hWnd, uID=1) so the icon never dies.
    - latch down: clear a live GUID twin, ensure the (hWnd, uID=1) slot
                  is live (same proper shape).
    Any probe needed for a decision answering None (unknown HRESULT)
    fails open from the DECISION: ONE info line, every Shell identity
    left alone (no ADD, no DELETE). After any successful ADD the slot is
    forced onto the CURRENT image (_force_current_image). Every
    transition logs WARNING, a verified single identity logs a benign
    INFO. Runs on the pump thread (the handlers table / the private
    tick), so no new locks: the pump owns these calls."""
    global _guid_live
    hwnd = icon._hwnd
    if _guid_live:
        twin = _slot_live(hwnd, 1, None)
        if twin is None:
            return _reconcile_probe_unknown()
        if twin is True:
            log.warning("tray: reconcile: the (hWnd,uID=1) twin is live "
                        "while the GUID identity is up; clearing it")
            _clear_slot(hwnd, 1, None)
        guid_now = _guid_slot_live(hwnd)
        if guid_now is None:
            return _reconcile_probe_unknown()
        if guid_now is True:
            log.info("tray: reconcile: single GUID identity verified")
            return True
        data = _add_struct(icon, _GUID_ITEM)
        ok = bool(_RAW_NOTIFY(win32.NIM_ADD, data))
        if ok:
            log.warning("tray: reconcile: restored the GUID identity "
                        "(single GUID slot live)")
            _force_current_image(icon)
            return True
        after = _guid_slot_live(hwnd)
        if after is None:
            return _reconcile_probe_unknown()
        if after is True:
            log.info("refused GUID add is live in the Shell - adopted")
            _force_current_image(icon)
            return True
        log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                    "ADD", _last_err(), _guid_live)
        settled = _guid_slot_live_settled(hwnd)
        if settled is True:
            log.info("refused GUID add is live in the Shell - adopted")
            _force_current_image(icon)
            return True
        if settled is None:
            return _reconcile_probe_unknown()
        _guid_live = False
        _clear_slot(hwnd, 1, _GUID_ITEM)
        data = _add_struct(icon, None)
        ok = bool(_RAW_NOTIFY(win32.NIM_ADD, data))
        if ok:
            log.warning("tray: reconcile: the GUID add was refused again; "
                        "the icon re-landed on uID=1, the next trigger "
                        "re-tries")
            _force_current_image(icon)
        else:
            log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                        "ADD", _last_err(), _guid_live)
            # zero live icons here is not a "never zero" guarantee;
            # pystray's next _show heals it
        _clear_slot(hwnd, 1, _GUID_ITEM)
        return ok
    # latch down: keep the (hWnd, uID=1) identity, kill any GUID twin
    guid_twin = _guid_slot_live(hwnd)
    if guid_twin is None:
        return _reconcile_probe_unknown()
    if guid_twin is True:
        log.warning("tray: reconcile: a GUID twin is live while the "
                    "latch is down; clearing it")
        _clear_slot(hwnd, 1, _GUID_ITEM)
    uid_now = _slot_live(hwnd, 1, None)
    if uid_now is None:
        return _reconcile_probe_unknown()
    if uid_now is True:
        log.info("tray: reconcile: single (hWnd,uID=1) identity verified")
        return True
    data = _add_struct(icon, None)
    ok = bool(_RAW_NOTIFY(win32.NIM_ADD, data))
    if ok:
        log.warning("tray: reconcile: re-landed on uID=1 (the (hWnd,uID=1) "
                    "slot was missing)")
        _force_current_image(icon)
    else:
        log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                    "ADD", _last_err(), _guid_live)
        after = _slot_live(hwnd, 1, None)
        if after is None:
            return _reconcile_probe_unknown()
        if after is True:
            log.info("tray: reconcile: the refused uID add is live in the "
                     "Shell - adopted")
            _force_current_image(icon)
            return True
        # zero live icons here is not a "never zero" guarantee;
        # pystray's next _show heals it
    guid_after = _guid_slot_live(hwnd)
    if guid_after is None:
        return _reconcile_probe_unknown()
    if guid_after is True:
        log.warning("tray: reconcile: a GUID twin is live after the uID "
                    "add; clearing it")
        _clear_slot(hwnd, 1, _GUID_ITEM)
    return ok


def _reclaim_chained(msg, prev, icon):
    """The message-handler wrap (same idiom as _MENU_READY in
    Tray._ready): pystray's own handler first - it re-shows the icon on
    its own message - then the unconditional reconcile. Both triggers
    (WM_TASKBARCREATED, WM_DISPLAYCHANGE) reconcile on EVERY message:
    _reconcile is idempotent and query-verified, so the old display
    single-shot is gone. Wparam/lparam are irrelevant to both, so prev is
    called with (0, 0)."""
    def chained(wparam, lparam):
        try:
            prev(0, 0)
        except Exception:
            log.exception("tray: the %s re-show handler failed before "
                          "the reconcile" % hex(msg))
        try:
            _reconcile(icon)
        except Exception:
            log.exception("tray: the reconcile failed; the icon keeps "
                          "its current identity until the next trigger")
    return chained
