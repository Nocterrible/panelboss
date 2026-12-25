"""System tray: barebones but with the settings that matter.

THE TRAY ICON IS THE OWNER ART (owner law, Oct 19; the circle it
replaced was the interim before the art existed): assets/tray_master
.png - the master with its INTERIOR HOLES left transparent - painted
live with the machine state color filling the holes (screen and
lenses color together, make_icon._fill_holes' reading of the design).
The circle stays as the no-art fallback. The menu
carries the levers (detection device, camera, wake policy, pause/snooze).
pystray runs callbacks on its own pump thread, so nothing here touches
the camera or display directly; everything is persisted through the
state machine's queue and config.write_config.

pystray traps, all measured the hard way:
* Icon(name, icon=, title=, menu=) - the image keyword is icon= and a
  wrong image= is swallowed by **kwargs
* the icon starts HIDDEN; passing setup= replaces the default callback
  that sets visible=True, so NIM_ADD never reaches the Shell
* the menu HMENU is built by update_menu(); the constructor bypasses it
  and a right-click before any left-click shows nothing
* pystray 0.19.5 calls Shell_NotifyIcon through a struct it fills with
  hID=id(self), a field NOTIFYICONDATAW does not have: ctypes drops the
  unknown kwarg, every NIM_* call reaches the Shell with uID=0 and no
  NIF_GUID, and Windows keys the tray slot on (executable path, uID).
  That is the churn: the venv pythonw re-execs the base pythonw, a
  frozen exe is a third path, and each one invented a fresh un-pinned
  slot. _stamp_identity below fixes the identity at the one choke point
  every NIM_* call passes; pystray's own files are never touched
 * THE TWIN LAWS (owner, Nov 23; the Nov 21 twin-icon incident - every
  clause below carries its citation, no new law without one): a
  REFUSED GUID-stamped NIM_ADD may still COMMIT ASYNCHRONOUSLY
  (windows-rs issue #5284: do not follow a failed GUID add with a
  blind DELETE); the GUID identity and the (hWnd, uID) identity are
  SEPARATE Shell keys (MSDN NOTIFYICONDATA: NIF_GUID + guidItem keys
  the slot apart from the window/id pair), so the fallback that keeps
  uID=1 and drops the GUID lands a SECOND, coexisting registration -
  two live icons, the Nov 21 twin. The fallback never uses uID=0
  (uID=0 is the un-pinned churn this whole shim exists to kill).
  THE INVARIANT (Mission D rebuild): at most ONE Shell identity is
  live per process at any time. The Shell ITSELF is the oracle -
  Shell_NotifyIconGetRect (_slot_live) answers whether an identity is
  registered right now, and every delete / fallback / adopt decision
  is verified by that query, never by a sleep count: _clear_slot loops
  DELETE + re-query until the Shell says the slot is gone (a late
  async commit is caught BY QUERY); a refused GUID add whose slot is
  live is ADOPTED, not twin-killed; the ghost sweep clears both
  identities before the first ADD; _stamp_identity is authoritative
  both ways (uID=1 always; NIF_GUID stamped while the latch is up and
  explicitly STRIPPED while it is down); and _reconcile(icon) - a
  latch-independent, idempotent state function - repairs any drift
  back to the single identity (GUID while the latch is up, uID=1
  while it is down), fired from pystray's _message_handlers on
  WM_TASKBARCREATED and WM_DISPLAYCHANGE and from the one-shot
  +3/+10/+30 s pump-thread ticks after ready. The oracle fails open:
  when Shell_NotifyIconGetRect is missing (elder Shell) ONE warning
  is logged and callers skip the verify loops instead of crashing.

SIZE LAW note: this module grew past the ~900-line soft cap (~1310)
and stays ONE file because the identity layer is a single choke-point
state machine - the module latch, the oracle binding, the _RAW_NOTIFY
seam and the pystray wrap closure all address the same Shell identity
state; splitting it would split one lock. The art/menu/state half is
the natural future split and was not touched here (Mission D rebuilt
the identity layer ~64-365 of the old file plus the _ready hook and
the reconcile timers).
"""

from __future__ import annotations

from importlib import metadata

import ctypes

import logging
import os
import threading
import time
import uuid

import pystray
from PIL import Image
from PIL import ImageDraw
from pystray._util import win32

log = logging.getLogger("tray")

# --------------------------------------------------------------- identity ---
# one fixed GUID, minted from the app name, so every NIM_* call of every
# process that runs this app (the venv pythonw, the base pythonw it
# re-execs, a frozen exe) keys on the SAME tray slot. Windows 10 1903
# and newer honor NIF_GUID: the registry key under Control Panel\
# NotifyIconSettings then IS the GUID instead of a hash of whatever
# interpreter path happens to be running. Wrap verified against pystray
# 0.19.5 (NOTIFYICONDATAW fields at _util\win32.py:153-168, the call
# site at _win32.py:337). The namespace string was reminted on the
# v0.1.0 rename, so the first run after it owes one re-pin out of the
# overflow flyout (the pre-rename slot stays registered until it is
# deleted).
_GUID = uuid.uuid5(uuid.NAMESPACE_DNS, "panelboss.tray")


def _last_err():
    """The last Win32 error code, for the refused-NIM warning lines
    (the zero silent transitions law, DELTA 3): pystray's win32 module
    imports ctypes without a kernel32 alias, so fetch it here."""
    return ctypes.windll.kernel32.GetLastError()


def _guid_item(guid):
    """A NOTIFYICONDATAW.GUID holding `guid`'s sixteen bytes:
    mixed-endian - the first three fields are read big-endian from the
    bytes so the in-memory little-endian fields textify to the same
    value uuid str() prints; the last eight bytes go straight across.
    scripts/visible_test.py reuses this to swap in a TEST guid, so its
    ADD/DELETE never collide with a running app's icon."""
    item = win32.NOTIFYICONDATAW.GUID(
        Data1=int.from_bytes(guid.bytes[0:4], "big"),
        Data2=int.from_bytes(guid.bytes[4:6], "big"),
        Data3=int.from_bytes(guid.bytes[6:8], "big"))
    item.Data4[:] = guid.bytes[8:16]
    return item


_GUID_ITEM = _guid_item(_GUID)

_guid_live = True           # cleared by the NIM_ADD rejection fallback;
                            # NOT permanent - _reconcile restores it
                            # (the twin-law reconciliation path, module
                            # doc)

_RAW_NOTIFY = None          # the unwrapped Shell_NotifyIcon (set by
                            # _wrap_shell_notify): the ladder helpers
                            # (_clear_slot, _reconcile) call it for
                            # shapes that must not be re-stamped or
                            # re-entered through `stamped`

_S_OK = 0
_E_FAIL = 0x80004005        # Shell_NotifyIconGetRect's "not found"


class _NOTIFYICONIDENTIFIER(ctypes.Structure):
    """NOTIFYICONIDENTIFIER for Shell_NotifyIconGetRect: {cbSize DWORD,
    hWnd HWND, uID UINT, guidItem GUID}; a zero guidItem is the Shell's
    "key on (hWnd, uID)" form."""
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
    """Bind Shell_NotifyIconGetRect (shell32): the oracle `_slot_live`
    asks "is this identity registered right now?". Returns the query
    callable (hwnd, uid, guid_item_or_None) -> HRESULT int, or None
    when the export is missing (elder Shell) - callers fail open."""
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
_GET_RECT_WARNED = False


def _slot_live(hwnd, uid, guid_item_or_None):
    """The Shell's own answer to "is this identity live right now?"
    (Shell_NotifyIconGetRect, the NOTIFYICONIDENTIFIER oracle): True =
    S_OK (live), False = E_FAIL (not found), None = the API is missing
    or answered something else - fail-open, ONE warning, callers treat
    None as "cannot verify" (skip the delete-verify loops, never
    crash). Query by GUID when guid_item_or_None is given, by
    (hWnd, uID) when it is None."""
    global _GET_RECT_WARNED
    query = _GET_RECT
    if query is None:
        hr = None
    else:
        try:
            hr = query(hwnd, uid, guid_item_or_None)
        except Exception:
            hr = None
    if hr == _S_OK:
        return True
    if hr == _E_FAIL:
        return False
    if not _GET_RECT_WARNED:
        _GET_RECT_WARNED = True
        log.warning("tray: Shell_NotifyIconGetRect unavailable or failed "
                    "(hr=%s) - slot presence cannot be verified; failing "
                    "open", hr)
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
    """Sole source of truth for slot presence: NIM_DELETE then re-query
    _slot_live until the Shell says the identity is gone - a sleep is
    never evidence (windows-rs #5284 late commits are caught BY QUERY).
    Returns True when the slot is verified absent (or when the oracle
    is unavailable: fail-open, one delete, cannot verify), False when
    it is still live after `tries` delete/query beats (WARNING)."""
    data = _slot_data(hwnd, uid, guid_item_or_None)
    try:
        live = _slot_live(hwnd, uid, guid_item_or_None)
    except Exception:
        live = None
    if live is None:
        # oracle unavailable: one best-effort delete, no blind loop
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
        if not _slot_live(hwnd, uid, guid_item_or_None):
            return True
        time.sleep(beat)
    log.warning("tray: the %s slot is still live after %d delete tries",
                "GUID" if guid_item_or_None is not None else "(hWnd,uID)",
                tries)
    return False


try:
    # pystray binds this API with an errcheck that RAISES when the
    # registration returns 0, so the "Shell could not register" case
    # arrives as an exception, not as a zero: fail-open here, the
    # off-pump fallback swap in _warm_menu needs no message at all
    _MENU_READY = win32.RegisterWindowMessage(
        "PanelBossMenuReady")
except Exception:
    _MENU_READY = 0

try:
    # the pump-thread marshal for the one-shot reconcile timers (fail
    # open: no message -> the timers never start, the message-handler
    # triggers still reconcile)
    _RECONCILE_TICK = win32.RegisterWindowMessage(
        "PanelBossReconcileTick")
except Exception:
    _RECONCILE_TICK = 0


def _stamp_identity(data):
    """Authoritative BOTH ways: uID=1 on every call, and the NIF_GUID
    stamp follows the latch exactly - stamped with _GUID_ITEM while the
    Shell accepts it, explicitly STRIPPED (flag cleared, guidItem
    zeroed) while the latch is down. pystray sends no uID at all (its
    hID kwarg is not a field of the struct and ctypes drops it), so
    without this every call carries uID=0 and each new process image
    gets a new slot. uID=1 is stamped unconditionally - the twin-law
    fallback rests on it (the fallback never uses uID=0). No call can
    leak a GUID stamp while the latch is down."""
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
    blind delete. The latch-up success path already swept both
    identities before its ADD and no refused GUID add happened, so
    there is nothing to clean there (and an unkeyed delete of a
    GUID-keyed icon is not a risk worth taking)."""
    if _guid_live:
        return
    if _slot_live(hwnd, 1, _GUID_ITEM) is True:
        log.warning("tray: a GUID twin is live after the fallback ADD; "
                    "clearing it (query-verified)")
        _clear_slot(hwnd, 1, _GUID_ITEM)


def _wrap_shell_notify():
    """The identity stamp lives at the one choke point every NIM_* call
    passes: the module attribute pystray._win32.Icon._message looks up
    at call time. Whatever is there now gets wrapped (the raw windll
    function, or a test spy that got there first), so an outer
    observer still sees the stamped struct. The unwrapped inner is kept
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
            # ghost reclaim (owner UAT, Oct 15): every forced kill of the
            # day - and Stop-Process kills skip NIM_DELETE - leaves the
            # Shell holding our (path, uID) slot with a dead owner. The
            # fresh ADD then ANSWERS TRUE and renders NOTHING: a stale
            # entry is the one shell state that dedupes a live one.
            # Delete our identity before the first ADD of the process
            # (a missing slot is a legitimate FALSE), then add clean.
            # DUAL-IDENTITY SWEEP (twin laws, module doc): the GUID
            # slot and the (hWnd, uID=1) slot are SEPARATE Shell keys,
            # and a forced-killed process that had fallen back to
            # uID-only leaves that second slot behind too - sweep both
            # before the first ADD.
            stamped._added_once = True
            first_add = True
            if not inner(win32.NIM_DELETE, data):
                # a missing slot is a legitimate FALSE (the comment
                # above): the sweep is a janitor, not a transition,
                # and every healthy boot would otherwise cry wolf -
                # the gate's finding 2. Info level, still on the
                # record for the forensic boot.
                log.info("tray: ghost-sweep GUID delete missed (err=%s)"
                         " - benign", _last_err())
            unkeyed = win32.NOTIFYICONDATAW.from_buffer_copy(bytes(data))
            unkeyed.uFlags &= ~win32.NIF_GUID
            unkeyed.guidItem = win32.NOTIFYICONDATAW.GUID()
            if not inner(win32.NIM_DELETE, unkeyed):
                # best-effort (gate finding 3): this can only reach a
                # same-path uID ghost if the Shell keys DELETEs by
                # (path,uID) like the ADD dedup - measured for the
                # ADD (Oct 15 UAT), INFERRED here. Windows reaps
                # dead-owner registrations anyway, so a miss is the
                # expected, harmless answer.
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
            # (display change: NIM_DELETE then immediate NIM_ADD while
            # the Shell still holds the GUID slot -> already-exists),
            # not a Shell that predates NIF_GUID. Reclaim first: delete
            # the very identity we are adding (a missing slot is a
            # legitimate FALSE), breathe, re-ADD unchanged - only
            # after two refusals treat the Shell as GUID-blind.
            # THE QUERY ORACLE (Mission D): before and after each retry
            # ask the Shell itself (_slot_live): a refused GUID ADD may
            # have COMMITTED ASYNCHRONOUSLY (windows-rs #5284) - then
            # the slot is live and we ADOPT it, no twin, no uID ADD.
            for _attempt in range(2):
                if _slot_live(hwnd, 1, _GUID_ITEM) is True:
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
                if _slot_live(hwnd, 1, _GUID_ITEM) is True:
                    log.info("refused GUID add is live in the Shell - "
                             "adopted")
                    return True
            # still refused and the GUID slot is not live: a Shell that
            # predates NIF_GUID (or a test double). The identity then
            # rests on uID alone - keep uID=1 (never uID=0: that is the
            # un-pinned churn), drop the GUID, say so once, retry. The
            # latch now has a reconciliation path, not a lifetime: the
            # _reconcile state function (twin laws, module doc) re-stamps
            # the GUID at the next WM_TASKBARCREATED / WM_DISPLAYCHANGE
            # or timer tick, and a GUID-less registration must not get
            # GUID-stamped MODIFYs until it does.
            _guid_live = False
            log.warning("the Shell refused the NIF_GUID add; the tray "
                        "identity now rests on uID=1 alone")
            # clear the GUID slot BEFORE the uID ADD and again AFTER
            # (query-verified, _clear_slot): a late async commit is
            # caught BY QUERY, not by a sleep count - no blind twin-kill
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
            guid_live_now = _slot_live(hwnd, 1, _GUID_ITEM)
            uid_live_now = _slot_live(hwnd, 1, None)
            if (guid_live_now is not None and uid_live_now is not None
                    and (guid_live_now or not uid_live_now)):
                log.warning("tray: post-fallback twin postcondition "
                            "violated: GUID live=%s, uID=1 live=%s",
                            guid_live_now, uid_live_now)
        if first_add and ok:
            _post_first_add_check(data.hWnd)
        # a non-ADD refusal falling through here (pystray's
        # before-the-ADD NIM_MODIFY on the first show, which always
        # misses because the icon is not registered yet) is setup,
        # not a transition: the word rule (DELTA 3) covers the calls
        # whose result changes what this module does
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
# The single-identity state function (twin laws, module doc): at most
# ONE Shell identity live per process. While the latch is up the icon
# lives on the GUID slot, while it is down on (hWnd, uID=1) - and a
# refused GUID ADD may still be born asynchronously (windows-rs
# #5284). _reconcile is NOT latch-gated and is IDEMPOTENT: it asks the
# Shell (_slot_live) what is live and repairs by query. It fires from
# pystray's _message_handlers table (the hook idiom, see _MENU_READY in
# _ready; chained, never replacing - pystray keeps re-showing the icon
# on both messages) on WM_TASKBARCREATED and WM_DISPLAYCHANGE, and from
# the one-shot +3/+10/+30 s timers after ready (the timers only POST a
# private message; the reconcile itself always runs on the pump
# thread).
_RECLAIM_HOOKED = False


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
    birth bitmap (the gray "unknown" of run()) until the next state
    beat - and set_state's diff-guard would even skip that beat. Push
    the CURRENT image through pystray's own _update_icon (releases and
    re-asserts the handle, NIM_MODIFYs NIF_ICON, sets _icon_valid) and
    reset the Tray._state diff-guard so the next beat repaints too.
    Runs on the pump thread (callers in _reconcile); when the Tray sink
    is known its _paint_lock serialises the handle with set_state."""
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
    """The single-identity state function (module doc). NOT
    latch-gated, IDEMPOTENT, decided by Shell_NotifyIconGetRect query:
    - latch up:   clear a live (hWnd, uID=1) twin, ensure the GUID
                  slot is live (ADD in pystray _show's shape); if the
                  GUID add is refused and the slot is not live, fall
                  back to (hWnd, uID=1) so the icon never dies.
    - latch down: clear a live GUID twin, ensure the (hWnd, uID=1)
                  slot is live (same proper shape).
    After any successful ADD the slot is forced onto the CURRENT image
    (_force_current_image). Every transition logs WARNING, a verified
    single identity logs a benign INFO. Runs on the pump thread (the
    handlers table / the private tick), so no new locks: the pump owns
    these calls."""
    global _guid_live
    hwnd = icon._hwnd
    if _guid_live:
        if _slot_live(hwnd, 1, None) is True:
            log.warning("tray: reconcile: the (hWnd,uID=1) twin is live "
                        "while the GUID identity is up; clearing it")
            _clear_slot(hwnd, 1, None)
        if _slot_live(hwnd, 1, _GUID_ITEM) is True:
            log.info("tray: reconcile: single GUID identity verified")
            return True
        data = _add_struct(icon, _GUID_ITEM)
        ok = bool(_RAW_NOTIFY(win32.NIM_ADD, data))
        if ok:
            log.warning("tray: reconcile: restored the GUID identity "
                        "(single GUID slot live)")
            _force_current_image(icon)
            return True
        if _slot_live(hwnd, 1, _GUID_ITEM) is True:
            log.info("refused GUID add is live in the Shell - adopted")
            _force_current_image(icon)
            return True
        log.warning("tray: NIM_%s refused (err=%s, guid_live=%s)",
                    "ADD", _last_err(), _guid_live)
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
        _clear_slot(hwnd, 1, _GUID_ITEM)
        return ok
    # latch down: keep the (hWnd, uID=1) identity, kill any GUID twin
    if _slot_live(hwnd, 1, _GUID_ITEM) is True:
        log.warning("tray: reconcile: a GUID twin is live while the "
                    "latch is down; clearing it")
    _clear_slot(hwnd, 1, _GUID_ITEM)
    if _slot_live(hwnd, 1, None) is True:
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
        if _slot_live(hwnd, 1, None) is True:
            log.info("tray: reconcile: the refused uID add is live in the "
                     "Shell - adopted")
            _force_current_image(icon)
            return True
    if _slot_live(hwnd, 1, _GUID_ITEM) is True:
        log.warning("tray: reconcile: a GUID twin is live after the uID "
                    "add; clearing it")
        _clear_slot(hwnd, 1, _GUID_ITEM)
    return ok


def _reclaim_chained(msg, prev, icon):
    """The message-handler wrap (same idiom as _MENU_READY in _ready):
    pystray's own handler first - it re-shows the icon on its own
    message - then the unconditional reconcile. Both triggers
    (WM_TASKBARCREATED, WM_DISPLAYCHANGE) reconcile on EVERY message:
    _reconcile is idempotent and query-verified, so the old display
    single-shot is gone. Wparam/lparam are irrelevant to both, so prev
    is called with (0, 0)."""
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


# ------------------------------------------------------------- modal menu ---
# The warm-worker swap (_warm_menu -> _try_swap) must not destroy the
# HMENU a TrackPopupMenuEx is showing: its modal loop pumps this
# thread's messages, pystray re-shows the TRACKED handle after the
# return, and a handle destroyed under the user's open menu is the
# audit MED. pystray exposes no menu-open state, so the flag lives at
# the same class of choke point as the identity wrap: the module
# attribute pystray._win32 looks up at CALL time.
_menu_modal = False


def _wrap_track_popup():
    global _menu_modal
    inner = win32.TrackPopupMenuEx

    def tracked(*args):
        global _menu_modal
        _menu_modal = True
        try:
            return inner(*args)
        finally:
            _menu_modal = False

    win32.TrackPopupMenuEx = tracked
    return tracked


_wrap_track_popup()

COLORS = {
    "active": (80, 200, 120),     # typing, the gate is closed
    "counting": (240, 200, 40),   # the camera is watching
    "off": (60, 60, 60),          # dark screens
    "paused": (240, 90, 40),      # snoozing or paused
}


_TRAY_ART = "unset"                      # lazy; None after a failed hunt
_ART_PATHS = (
    ("..", "assets", "tray_master.png"),  # dev tree: tray.py sits one
                                          # below the repo root
    ("assets", "tray_master.png"),        # belt: a package dir kept
                                          # beside this module
)


def _art():
    """The owner art with the interior holes OPEN (make_icon exports
    it beside the ladders); None = no art, the interim circle lives
    on as the fallback - with its absence said ONCE, in the log."""
    global _TRAY_ART
    if _TRAY_ART != "unset":
        return _TRAY_ART
    here = os.path.dirname(os.path.abspath(__file__))
    for rel in _ART_PATHS:
        path = os.path.join(here, *rel)
        if os.path.isfile(path):
            try:
                _TRAY_ART = Image.open(path).convert("RGBA")
                return _TRAY_ART
            except Exception:
                break
    log.warning("tray: assets/tray_master.png absent or unreadable - "
                "the interim circle paints until make_icon.py runs")
    _TRAY_ART = None
    return None


def _image(state="active"):
    """The art, holes filled with the state color (the law: screen
    and lenses color together - the same hole rule as
    make_icon._fill_holes: a transparent component that does not
    touch the border is part of the design, so it colors)."""
    color = COLORS.get(state, COLORS["off"])
    art = _art()
    if art is None:
        img = Image.new("RGB", (64, 64))  # the box is black until the
        d = ImageDraw.Draw(img)           # background is applied
        d.rectangle((0, 0, 63, 63), fill=(255, 255, 255))
        d.ellipse((8, 8, 56, 56), fill=color)   # the circle comes last
        return img
    img = art.copy()
    px = img.load()
    w, h = img.size
    total = w * h
    seen = bytearray(total)
    for i in range(total):
        x, y = i % w, i // w
        if seen[i] or px[x, y][3] >= 128:
            continue
        comp = [i]
        seen[i] = 1
        touches = False
        q = 0
        while q < len(comp):
            p = comp[q]
            q += 1
            cx, cy = p % w, p // w
            for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1),
                           (cx, cy + 1)):
                if not (0 <= nx < w and 0 <= ny < h):
                    touches = True
                    continue
                n = ny * w + nx
                if seen[n] or px[nx, ny][3] >= 128:
                    continue
                seen[n] = 1
                comp.append(n)
        if touches:
            continue                      # the outside world stays out
        for p in comp:
            px[p % w, p // w] = color + (255,)
    return img


class Tray(threading.Thread):

    def __init__(self, queue_, config, ui_events=None, monitor=None):
        super().__init__(daemon=True, name="tray")
        self.events = queue_
        self.ui_events = ui_events             # "open" the window requests
        self.config = config
        self.monitor = monitor                 # the live source for the
                                               # picker's mode tail
        self.icon = None
        self._paint_lock = threading.Lock()   # one handle, one writer
                                              # at a time (set_state's
                                              # docstring carries the
                                              # why); _ready and stop
                                              # ride it too
        self._pending_menu = None              # the warm worker's result,
                                               # consumed at a pump-safe
                                               # instant by _on_menu_ready

    def run(self):
        # the first menu is deliberately light: the two submenus whose
        # building costs seconds (camera enumeration, the gpu probe)
        # start as honest "probing..." placeholders, and the warm
        # worker swaps in the real ones when it finishes
        try:
            _first = (self.monitor.state if self.monitor is not None
                      else "unknown")        # honest: the state machine
                                             # has not spoken yet - the
                                             # muted gray, not a green
                                             # promise
            self._state = _first
            self.icon = pystray.Icon(name="PanelBoss",
                                     icon=_image(_first),
                                     title="PanelBoss",
                                     menu=self._light_menu())
            self.icon.run(setup=self._ready)
            if self.monitor is not None and not self.monitor.quit:
                # pystray 0.19.5's own _mainloop swallows pump
                # exceptions and NIM_DELETEs the icon, so run() returns
                # cleanly with the icon gone and no control surface left;
                # the box is the only channel pythonw has for a dead pump
                log.error("the tray pump exited without a quit request - "
                          "the icon is gone; shutting the app down "
                          "instead of living uncontrollably")
                # enqueue FIRST, box second (second-gate note): the
                # quit event closes the window and releases the
                # instance mutex WHILE the user reads the box -
                # ordering them the other way kept the lock and a
                # live window hostage to a modal 10 s funeral
                self.monitor.events.put(("quit", True))
                                                # the REAL quit verb: the
                                                # loop drains it, closes
                                                # the window via ui_events
                                                # (_events.py:159-163) and
                                                # releases the lock - a
                                                # bare quit=True would
                                                # stop the monitor but
                                                # leave window+process
                                                # holding the instance
                                                # mutex with no icon
                                                # (final-gate blocker 1)
                from .cli import timeout_notice   # the box helper
                timeout_notice("PanelBoss: the tray icon died "
                               "unexpectedly...",
                               "PanelBoss", 10000)
        except Exception:
            log.exception("the tray always runs last and pythonw has no "
                          "console; the failure would otherwise vanish")
            if self.monitor is not None and not self.monitor.quit:
                # third-gate ledger 10: a RAISED death is the B1 class
                # too - icon never lived, the loop would run ownerless
                # behind a held mutex; queue the real quit, no box
                # (the log line above is the confession here)
                self.monitor.events.put(("quit", True))

    def _ready(self, icon):
        global _RECLAIM_HOOKED
        with self._paint_lock:
            icon.visible = True   # pystray starts hidden; our setup
                                  # replaced the default one that shows it
        icon.update_menu()        # and the constructor skipped the HMENU
        log.info("tray icon ready")
        try:
            icon.notify("PanelBoss",
                        "running; quit from the icon menu")
        except Exception:
            pass                        # notifications are a courtesy
        if _MENU_READY:      # the pump-gate (audit MED, W3A): the
                             # handler is the deferred path's pump half
                             # only when the private message registered;
                             # a fake icon without the handlers table
                             # must not die in setup over it
            icon._message_handlers[_MENU_READY] = self._on_menu_ready
        icon._tray_sink = self      # _force_current_image resets the
                                    # set_state diff-guard after a
                                    # reconcile ADD
        if not _RECLAIM_HOOKED:
            # twin laws (module doc): chain the reconcile onto
            # pystray's own handlers - the dispatcher looks this
            # table up at message time, same idiom as _MENU_READY
            # above
            _RECLAIM_HOOKED = True
            try:
                for _msg in (win32.WM_TASKBARCREATED,
                             win32.WM_DISPLAYCHANGE):
                    _prev = icon._message_handlers[_msg]
                    icon._message_handlers[_msg] = \
                        _reclaim_chained(_msg, _prev, icon)
            except Exception:
                log.exception("tray: the re-claim hook did not land; "
                              "the GUID fallback will not reconcile "
                              "in this process")
        if _RECONCILE_TICK:
            # twin laws (module doc): one-shot +3/+10/+30 s reconcile
            # ticks; the timer thread only POSTS this private message -
            # Shell_NotifyIcon is never called from a timer thread
            icon._message_handlers[_RECONCILE_TICK] = \
                self._on_reconcile_tick
            threading.Thread(target=self._reconcile_timers,
                             args=(icon,), daemon=True,
                             name="tray-reconcile").start()
        else:
            log.warning("tray: the reconcile tick message would not "
                        "register; the identity reconcile runs only on "
                        "the taskbar/display triggers")
        # the heavy submenus are built OFF the pump thread (blocking it
        # ~13 s would leave right-clicks dead until the camera probe
        # finished) and posted back for the swap when they are ready
        threading.Thread(target=self._warm_menu, args=(icon,),
                         daemon=True, name="tray-menu").start()

    def _on_reconcile_tick(self, wparam, lparam):
        """Pump-thread half of the one-shot reconcile timers: the timer
        thread only posts _RECONCILE_TICK here; the reconcile (and its
        Shell_NotifyIcon calls) runs on the pump thread."""
        icon = self.icon
        if icon is None:
            return 0
        try:
            _reconcile(icon)
        except Exception:
            log.exception("tray: the timed reconcile failed")
        return 0

    def _reconcile_timers(self, icon):
        """Off-pump timer (one daemon thread): post the private tick at
        +3 s, +10 s, +30 s after ready. It NEVER calls the Shell - the
        pump-thread handler does."""
        elapsed = 0
        for at in (3, 10, 30):
            time.sleep(at - elapsed)
            elapsed = at
            try:
                win32.PostMessage(icon._hwnd, _RECONCILE_TICK, 0, 0)
            except Exception:
                log.exception("tray: the reconcile tick post failed")

    def _warm_menu(self, icon):
        """Build the full menu off the pump thread, then land the swap
        (icon.menu + the HMENU rebuild) at a pump-safe instant: the
        pump's own _on_menu_ready while the private message is
        registered, else the worker's single gated attempt. Until the
        swap lands, a right-click gets the light menu with its
        placeholders - everything except the two slow submenus works
        the whole time.

        THE MODAL-LOOP HAZARD (audit MED, W3A): the right-click path
        (pystray's _on_notify) runs TrackPopupMenuEx ON THE PUMP
        THREAD - a modal loop that keeps pumping this window's
        messages while the menu is on screen. A swap from the warm
        worker while that loop runs destroys the HMENU the user is
        looking at under pystray's re-show of the tracked handle -
        the menu vanishes mid-paint, and with the pump-death-is-fatal
        law the blast radius grew. pystray exposes no menu-open state,
        so _wrap_track_popup brackets the _menu_modal flag around the
        call at the same class of choke point as the identity wrap,
        and the worker's ONE attempt is gated on pump liveness AND
        that flag - and it runs only in the no-message world, where
        the pump has no consume site. The pump's own handler is
        pump-safe BY CONSTRUCTION (see _on_menu_ready). One attribute,
        one consume site, one attempt - no new threads."""
        try:
            menu = self._build_menu()
        except Exception:
            log.exception("the warm menu failed; the light menu stays")
            return
        self._pending_menu = menu
        if _MENU_READY:
            # the pump consumes the pending menu at a pump-safe
            # instant (see _on_menu_ready); no worker race at all
            win32.PostMessage(icon._hwnd, _MENU_READY, 0, 0)
            return
        log.warning("the private menu message would not register; the "
                    "worker's gated attempt is the only swap path")
        self._try_swap(icon)
        if self._pending_menu is not None:
            log.info("tray: the full menu arrived while a menu was "
                     "open; the light menu stays")

    def _try_swap(self, icon):
        """The worker's ONE attempt, pump-gated (see _warm_menu's
        hazard note): swap only while the pump thread lives and
        _menu_modal says no TrackPopupMenuEx loop can be re-showing
        the handle this swap destroys. fail-open on every read: the
        light menu is the designed fallback."""
        try:
            if (not _menu_modal and icon is not None
                    and getattr(icon, "_thread", None) is not None
                    and icon._thread.is_alive()):
                icon.menu = self._pending_menu   # the setter rebuilds
                self._pending_menu = None        # the HMENU
                log.info("tray: full menu in place")
        except Exception:
            pass                   # the swap is a courtesy; the light
                                   # menu is the designed fallback

    def _on_menu_ready(self, wparam, lparam):
        """Runs on the pump thread (pystray's _message_handlers table,
        the same mechanism as WM_TASKBARCREATED). Pump-safe by the
        right-click ORDERING (reviewer gate, Oct 13): inside pystray's
        right-click path the menu re-attaches only AFTER
        TrackPopupMenuEx returns, so this handler either runs in the
        flat pump loop or in the modal pump while the menu is already
        closed. RESIDUAL, named rather than probed: whether the modal
        pump delivers OUR registered message before TrackPopupMenuEx
        returns is asserted, not measured - if it does, the swap
        destroys the on-screen HMENU once and the user's open menu
        closes early (bounded: single consume, only in the first ~13 s
        of process life; no crash, no stuck app). A rebuild landing
        between the close and the re-show is exactly what re-tracks
        the FULL menu for this same open."""
        if self._pending_menu is not None:
            icon = self.icon
            icon.menu = self._pending_menu   # the setter rebuilds the HMENU
            self._pending_menu = None        # one handle, one swap: a
            log.info("tray: full menu in place")  # repeat _MENU_READY is
                                             # a no-op, not a double swap

    # ------------------------------------------------------------- menu ---
    def _build_menu(self):
        return pystray.Menu(
            # first item + default=True: the win32 backend maps a plain
            # LEFT click of the icon (WM_LBUTTONUP -> icon.__call__) to
            # the menu's default item - settings open on a click, the
            # full menu stays the right-click affair
            pystray.MenuItem("Settings...", action=self._settings,
                             default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Detection device", self._device_menu()),
            pystray.MenuItem("CUDA GPU id", self._gpu_menu()),
            pystray.MenuItem("Camera", self._camera_menu()),
            pystray.MenuItem("Detection mode", self._mode_menu()),
            pystray.MenuItem("Wake policy", self._policy_menu()),
            *self._quick_items())

    def _probing(self):
        """A fresh disabled placeholder for a submenu the warm worker
        is still building: action None (asserted to a no-op by
        pystray) and enabled False, which the win32 backend maps to
        the grayed-out MFS_DISABLED state."""
        return pystray.Menu(pystray.MenuItem("probing...", None,
                                             enabled=False))

    def _light_menu(self):
        """The first right-click gets everything except the two
        submenus whose building costs seconds (camera enumeration is
        ~13 s on a box with a dead index; the gpu probe is a
        subprocess): those slots carry an honest "probing..."
        placeholder until the warm worker swaps in the real ones."""
        return pystray.Menu(
            pystray.MenuItem("Settings...", action=self._settings,
                             default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Detection device", self._device_menu()),
            pystray.MenuItem("CUDA GPU id", self._probing()),
            pystray.MenuItem("Camera", self._probing()),
            pystray.MenuItem("Detection mode", self._mode_menu()),
            pystray.MenuItem("Wake policy", self._policy_menu()),
            *self._quick_items())

    def _quick_items(self):
        """The tail both menus share: every one of these is a plain
        queue put or a fast config read, so none of them waits on the
        slow submenus."""
        return [
            pystray.Menu.SEPARATOR,
            # the owner's placement trio (Oct 16): the two window verbs
            # ride the tray as standalone items, rescue FIRST and
            # restore SECOND, the same order the actions bar keeps.
            # rescue is a pure wm call (the same one the window's panic
            # button makes) and needs no window; restore is a profile
            # apply and the profile lives in the window's pane, so it
            # rides the ui_events queue like "open settings" does: with
            # no window (the headless tray, cli._drive) it is a one-word
            # log line, never a crash.
            pystray.MenuItem("rescue my windows", action=self._rescue),
            pystray.MenuItem("restore my windows", action=self._restore_wins),
            pystray.MenuItem("Pause", action=self._pause),
            pystray.MenuItem("Resume", action=self._resume),
            pystray.MenuItem("Pause auto re-off",
                             action=lambda i: self.events.put(("reoff", True))),
            pystray.MenuItem("Resume auto re-off",
                             action=lambda i: self.events.put(("reoff", False))),
            pystray.MenuItem("Snooze 10 min", action=lambda i: self._snooze(10)),
            pystray.MenuItem("Snooze 30 min", action=lambda i: self._snooze(30)),
            pystray.MenuItem("Snooze 60 min", action=lambda i: self._snooze(60)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("start with Windows",
                             action=self._startup,
                             checked=self._startup_checked),
            pystray.MenuItem("Quit", action=self._quit)]

    def _device_menu(self):
        return pystray.Menu(
            pystray.MenuItem("auto", action=lambda i: self._device("auto"),
                             checked=self._device_checker("auto")),
            pystray.MenuItem("CPU", action=lambda i: self._device("cpu"),
                             checked=self._device_checker("cpu")),
            pystray.MenuItem("CUDA GPU",
                             action=lambda i: self._device("cuda"),
                             checked=self._device_checker("cuda")))

    def _policy_menu(self):
        return pystray.Menu(
            pystray.MenuItem("re-off after wake",
                             action=lambda i: self._policy("re_off"),
                             checked=self._policy_checker("re_off")),
            pystray.MenuItem("leave on after wake",
                             action=lambda i: self._policy("leave_on"),
                             checked=self._policy_checker("leave_on")))

    def _gpu_menu(self):
        from . import inference
        gpus = inference.cuda_gpus() or [(n, "gpu %s" % n)
                                         for n in range(4)]
        return pystray.Menu(*[
            pystray.MenuItem("gpu %s: %s" % (gid, name),
                             action=self._gpu_picker(gid),
                             checked=self._gpu_checker(gid))
            for gid, name in gpus])

    def _mode_menu(self):
        return pystray.Menu(
            pystray.MenuItem("person (ONNX model)",
                             action=lambda i: self._mode("person"),
                             checked=self._mode_checker("person")),
            pystray.MenuItem("motion (no model; IR/depth OK)",
                             action=lambda i: self._mode("motion"),
                             checked=self._mode_checker("motion")))

    def _camera_menu(self):
        """Which index opens; the PnP names come after the indexes and
        are unreliable (documented in the README). Each picker carries
        the eye's mode right now as a tail - display only, the tray
        never edits the policy."""
        from . import camera
        if not self.config["camera"].get("enabled"):
            # the consent gate (redesign law 1): the enumeration
            # below OPENS every index on the desk - a right-click
            # on a tray menu must not touch a driver the owner has
            # not consented to. One honest info row instead (the
            # detection tab's switch owns the door).
            return pystray.Menu(pystray.MenuItem(
                "detection is off", action=lambda i: None,
                enabled=False))
        names = camera.camera_names()
        items = []
        ir = camera.hello_ir_names()   # [] without the whircam bridge;
        if ir:                         # first entry = IR group 0
            items.append(pystray.MenuItem(
                "hello IR: %s%s" % (ir[0],
                                    self._mode_suffix(camera.HELLO_IR)),
                action=self._camera_picker(camera.HELLO_IR),
                checked=self._camera_checker(camera.HELLO_IR)))
        for index, opened, width in camera.enumerate_cameras():
            if not opened:
                continue
            label = "index %s (%s px wide)" % (index, int(width))
            if index < len(names):
                label += " %s" % names[index]
            label += self._mode_suffix(index)
            items.append(pystray.MenuItem(
                label, action=self._camera_picker(index),
                checked=self._camera_checker(index)))
        if not items:
            return pystray.Menu(pystray.MenuItem("no camera opens",
                                                 action=lambda i: None,
                                                 enabled=False))
        return pystray.Menu(*items)

    # ---------------------------------------------------------- actions ---
    def _device(self, name):
        self.config["inference"]["device"] = name
        self.events.put(("device", name))

    def _mode(self, name):
        self.config["detection"]["mode"] = name
        self.events.put(("detection_mode", name))

    def _mode_checker(self, name):
        def check(item):
            return self.config["detection"].get("mode") == name
        return check

    def _device_checker(self, name):
        def check(item):
            return self.config["inference"]["device"] == name
        return check

    def _policy(self, name):
        self.config["recovery"]["wake_policy"] = name
        self.events.put(("wake_policy", name))

    def _policy_checker(self, name):
        def check(item):
            return self.config["recovery"]["wake_policy"] == name
        return check

    def _gpu_picker(self, gid):
        def action(icon):
            self.config["inference"]["device_id"] = gid
            self.events.put(("device_id", gid))
        return action

    def _gpu_checker(self, gid):
        def check(item):
            return self.config["inference"]["device_id"] == gid
        return check

    def _camera_picker(self, index):
        def action(icon):
            # law 3 (the ghost-law build): the tray's pick rides the
            # roster funnel too - the event carries the toml, the
            # confession, and the release (the same contract the
            # window's picker keeps; no bare dict writes left)
            from . import config
            config.set_camera_roster(self.config, index,
                                     events=self.events)
        return action

    def _camera_checker(self, index):
        def check(item):
            # a multi-camera roster ticks every eye on duty:
            # the rotation really does check with each of them
            from . import config
            return index in config.normalize_index(
                self.config["camera"]["index"])
        return check

    def _mode_suffix(self, index):
        """The picker's tail: "- always on", "- poll" or "- off", the
        eye's mode right now (the live state decides: an always eye
        past its wear guard reads "poll"). Display only, and it must
        never kill the warm menu, so a failure degrades to no tail."""
        if self.monitor is None:
            return ""
        from . import config
        try:
            mode = self.monitor.effective_mode(index)
        except Exception:
            return ""
        return " - %s" % config.MODE_LABELS.get(mode, mode)

    def _settings(self, icon=None):
        if self.ui_events is not None:
            self.ui_events.put(("open", None))    # the window listens

    def _startup(self, icon=None):
        """One click flips whatever the Run key holds right now (the
        registry is the truth, and a stale entry from a moved folder
        deserves the same one-click fix); the open window resyncs."""
        from . import startup
        ok, msg = (startup.disable() if startup.enabled() is not None
                   else startup.enable())
        if not ok:
            log.warning("start with Windows: %s", msg)
        if self.ui_events is not None:
            self.ui_events.put(("startup", None))

    def _startup_checked(self, item):
        from . import startup
        return startup.enabled() is not None

    def _pause(self, icon=None):
        self.events.put(("pause", True))

    def _rescue(self, icon=None):
        """The tray's panic button: the same pure-wm verb the window's
        rescue button calls (wm.rescue_lost touches no Tk state), with
        the outcome in the log either way - pythonw has no console, so
        the log IS the say line."""
        from . import wm
        try:
            brought = wm.rescue_lost()
        except Exception as e:
            log.warning("tray rescue: %s", e)
            return
        log.info("tray rescue: %s",
                 "brought back: %s" % ", ".join(brought)[:120]
                 if brought else "nothing was off screen")

    def _restore_wins(self, icon=None):
        """Marshal to the Tk thread through the window's ui_events pump
        (the "open"/"startup" idiom): the worker-thread rule at the top
        of this module says the tray touches no display and no Tk widget
        directly; the window's drain applies the route with its lock,
        say line and balloon. Headless (no window listening): the honest
        word, one log line - _settings' no-ui_events shape."""
        if self.ui_events is None:
            log.info("restore my windows: no window open")
            return
        self.ui_events.put(("restore_windows", None))

    def _resume(self, icon=None):
        self.events.put(("pause", False))

    def _snooze(self, minutes, icon=None):
        self.events.put(("snooze", minutes))

    def _quit(self, icon=None):
        self.events.put(("quit", True))

    def notify(self, message):
        """Balloon from the state machine (burst warnings and such)."""
        if self.icon is not None:
            try:
                self.icon.notify(message, "PanelBoss")
            except Exception:
                pass                        # notifications are a courtesy

    def set_state(self, state):
        """Recolor the art's interior (the tray law: the holes ARE
        the status); diff-guarded - the ui tick feeds this every
        beat through monitor.tray_sink and a repaint costs a shell
        notify message. THE COMMIT ORDER (gate finding 2): _state
        moves only AFTER a successful setter, and a raise is LOUD -
        a swallowed failure that left _state moved would make the
        diff-guard eat every later beat and freeze the color on a
        silent lie (the class this whole file exists to avoid)."""
        if self.icon is None or state == getattr(self, "_state", None):
            return
        try:
            img = _image(state)              # paint cost (BFS) stays
                                             # off the lock; the TRY
                                             # keeps it - a permanent
                                             # asset fault must warn,
                                             # not vanish (gate round-2
                                             # finding 1)
            with self._paint_lock:           # pystray's icon setter is
                self.icon.icon = img         # synchronous NIM_MODIFY on
                                             # the CALLER's thread while
                                             # the pump thread touches
                                             # the same _icon_handle
                                             # (display-change hide/
                                             # show): one Lock keeps the
                                             # DDC-class race out here
            self._state = state              # commit AFTER the win
        except Exception:
            log.warning("tray: the %r recolor was refused - the color "
                        "is stale until the next beat", state)

    def stop(self):
        if self.icon is not None:
            with self._paint_lock:
                self.icon.stop()
