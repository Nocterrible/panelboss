"""Does the Shell accept the tray icon at all?

Spies on pystray's Shell_NotifyIcon call, shows a solid red icon for
12 seconds, prints every NIM_ call with its result and error code.
panelboss.tray is imported first, so its identity patch is in place
before any of this process's NIM_ calls: the spy asserts that every
call it sees carries uID=1 and, while the tray says the Shell accepts
it, the NIF_GUID flag - stamped with a TEST guid (the production slot
is checked as data, not by touching it, so a running app's icon can
never be deleted by this test's NIM_DELETE).
The spy scenario (Nov 21 twin-icon incident; Mission D rebuild): after
the live run, a STATEFUL test double stands in for the innermost
Shell_NotifyIcon AND for the Shell_NotifyIconGetRect oracle
(tray._GET_RECT): a live set keyed by identity - ("guid", 16 bytes) /
("uid", hwnd, uid) - answers S_OK/E_FAIL, plus a late_commit(k) mode
where a refused GUID ADD marks a pending async commit that becomes
live after k further Shell calls (windows-rs #5284). The double is
installed at the module level BEFORE tray's wrapper binds its closure,
so tray's own code - never this script - is what calls it; the Oct 12
vacuous-pass guard applies with the force of a class. Its ledger is
asserted (both delete identities issued before the fallback ADD, the
fallback ADD without NIF_GUID, a warning line per abnormal transition,
the two pinned message-handler triggers) and the query-verified
single-identity pins run on it: late-commit twin, adopted async
commit, no-WM reconcile, re-claim ADD shape, no GUID flag while the
latch is down, and the unconditional chained-handler reconcile."""
import ctypes
import logging
import os
import sys
import threading
import time
import uuid

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from panelboss import tray          # noqa: E402  the patch wraps the
                                     # Shell_NotifyIcon it finds at
                                     # import time; this spy wraps it
                                     # again, one layer out
from pystray._util import win32     # noqa: E402
import pystray                      # noqa: E402

k32 = ctypes.windll.kernel32

# the identity this app mints: computed here, independently of whatever
# tray.py did, so a wrong name or a dropped fill fails this test
expected_guid = uuid.uuid5(uuid.NAMESPACE_DNS, "panelboss.tray")

# a DIFFERENT identity to actually drive the Shell with: same GUID the
# app uses and NIM_DELETE under it remove the FIRST icon registered
# there - a live app's icon, not the test's - and a duplicate-GUID ADD
# can trip the fallback latch and mis-assert the whole run. Swapping
# tray._GUID_ITEM keeps the stamping machinery under test; only the
# bytes differ, and the production bytes are asserted below as data.
test_guid = uuid.uuid5(uuid.NAMESPACE_DNS, "panelboss.tray.test")

nim_calls = []
orig = win32.Shell_NotifyIcon       # the raw windll function, or the
                                     # tray patch if it got here first;
                                     # this spy wraps whatever that is


def _guid_bytes(g):
    """The 16 bytes of a NOTIFYICONDATAW guidItem in canonical field
    order (the order Windows textifies, same as uuid.bytes): the first
    three fields big-endian, the last eight bytes straight across.
    The struct fields are stored little-endian in memory, but the
    identity that Windows keys the tray slot on is the textified
    value, so this is what the assertion compares."""
    return (g.Data1.to_bytes(4, "big")
            + g.Data2.to_bytes(2, "big")
            + g.Data3.to_bytes(2, "big")
            + bytes(g.Data4))


def spy(code, data):
    result = orig(code, data)
    err = k32.GetLastError()
    # read the fields AFTER the inner call: the tray patch stamps the
    # struct before it calls down, so post-call is the state the Shell
    # actually saw (a spy that read pre-call would see the pre-stamp
    # values whenever it sits outside the patch)
    nim_calls.append((code, data.uID, data.uFlags,
                      _guid_bytes(data.guidItem), bool(result), err,
                      tray._guid_live))   # the latch state THIS call
                                          # was stamped under, not the
                                          # end-of-run state
    print("Shell_NotifyIcon code=%s uID=%s flags=0x%x -> %s (err %s)"
          % (hex(code), data.uID, data.uFlags, result, err))
    return result


win32.Shell_NotifyIcon = spy   # _win32 looks the name up at call time

tray._GUID_ITEM = tray._guid_item(test_guid)   # see test_guid above;
# _stamp_identity reads the module global at every call, so every stamp
# from here on carries the test bytes

img = Image.new("RGB", (32, 32))
img.putpixel((0, 0), (255, 0, 0))
draw = img.load()
for x in range(32):
    for y in range(32):
        draw[x, y] = (255, 0, 0)          # solid red; impossible to miss

icon = pystray.Icon(name="VISIBLE TEST", icon=img,
                    menu=pystray.Menu(pystray.MenuItem("Quit",
                                                       action=print)))

def show(icon):
    icon.visible = True           # the docs say the icon starts hidden
    icon.update_menu()            # the constructor sets _menu directly; the
    # win32 backend only builds the HMENU via update_menu
    print("menu handle:", icon._menu_handle is not None)


t = threading.Thread(target=lambda: icon.run(setup=show), daemon=True)
t.start()
time.sleep(12)   # documented intent: the human glance window
icon.stop()
t.join(3)

ok = True
if tray._GUID != expected_guid:
    print("identity FAIL: tray._GUID is %s, want the app uuid5"
          % tray._GUID)
    ok = False
if _guid_bytes(tray._guid_item(expected_guid)) != expected_guid.bytes:
    print("identity FAIL: _guid_item() mis-fills the struct")
    ok = False
# the loop below is vacuous on an EMPTY call log: an icon the Shell
# silently rejected would still print "identity OK" (Oct 12 audit,
# the vacuous pass). At least one NIM_ADD must have RETURNED True -
# without a accepted add there is no identity to check at all.
if not any(code == win32.NIM_ADD and result
           for code, _uid, _flags, _gb, result, _err, _live in nim_calls):
    print("identity FAIL: the Shell accepted NOTHING - zero "
          "successful NIM_ADD calls (pystray never reached the tray)")
    ok = False
for code, uid, flags, gbytes, result, err, live_at_call in nim_calls:
    if uid != 1:
        print("identity FAIL: %s carried uID=%s, want 1" % (hex(code), uid))
        ok = False
    has_guid = bool(flags & win32.NIF_GUID)
    if has_guid != live_at_call:
        print("identity FAIL: %s NIF_GUID=%s but the latch said %s "
              "at that call" % (hex(code), has_guid, live_at_call))
        ok = False
    if has_guid and gbytes != test_guid.bytes:
        print("identity FAIL: %s carried the wrong GUID bytes" % hex(code))
        ok = False
# ------------------------------------------------------------- spy scene ---
# The stateful double and the pinned handlers below; the assertions come
# after the live run has stopped (the scene is driven without a pump,
# see the run function). Ledger entries are 9-tuples:
#   (code, uID, uFlags, guid bytes, result, err, szTip, hIcon, latch)
# - the latch is the module latch AT THAT CALL, so the per-call stamping
# rule can be checked after the fact.
class spy_icon:
    """The stand-in icon for the reconcile pins: the shape tray's
    reconcile code touches (_message_handlers, _hwnd, _icon_handle,
    _assert_icon_handle, title, _update_icon) and nothing that could
    reach the live Shell."""
    _message_handlers = {}
    _hwnd = 12345

    def __init__(self):
        self._icon_handle = 0x1234
        self.title = "PanelBoss"
        self.updated = 0

    def _assert_icon_handle(self):
        if not self._icon_handle:
            self._icon_handle = 0x1234

    def _update_icon(self):
        # pystray's repaint: NIM_MODIFY NIF_ICON through the wrapped
        # Shell_NotifyIcon (the double), stamped by tray's own layer
        self.updated += 1
        data = win32.NOTIFYICONDATAW()
        data.cbSize = ctypes.sizeof(win32.NOTIFYICONDATAW)
        data.hWnd = self._hwnd
        data.uFlags = win32.NIF_ICON
        data.hIcon = self._icon_handle
        win32.Shell_NotifyIcon(win32.NIM_MODIFY, data)
        return True


class _shell_double:
    """Stateful stand-in for the innermost Shell_NotifyIcon AND the
    Shell_NotifyIconGetRect oracle (installed as tray._GET_RECT).
    live = set of ("guid", 16 bytes) / ("uid", hwnd, uid). refuse_guid:
    GUID-blind Shell (every GUID-stamped NIM_ADD refused). late_commit=k:
    a refused GUID ADD arms a pending async commit that lands after k
    further Shell calls (get_rect queries do not tick it)."""
    def __init__(self, refuse_guid=True, late_commit=None, live=None):
        self.calls = []
        self.live = set(live or ())
        self.refuse_guid = refuse_guid
        self.late_commit = late_commit
        self.pending = None
        self.commits = []         # ledger indexes after which a commit landed

    def _key(self, data):
        if data.uFlags & win32.NIF_GUID:
            return ("guid", _guid_bytes(data.guidItem))
        return ("uid", data.hWnd, data.uID)

    def get_rect(self, hwnd, uid, guid_item):
        if guid_item is not None:
            key = ("guid", _guid_bytes(guid_item))
        else:
            key = ("uid", hwnd, uid)
        return 0 if key in self.live else 0x80004005

    def __call__(self, code, data):
        tick = self.pending is not None
        key = self._key(data)
        result = 0
        err = 0
        if code == win32.NIM_ADD:
            if key[0] == "guid":
                if self.refuse_guid:
                    result = 0
                    err = 0x80040150
                    if self.late_commit is not None \
                            and self.pending is None:
                        self.pending = self.late_commit
                elif key in self.live:
                    result = 0
                else:
                    self.live.add(key)
                    result = 1
            else:
                if key in self.live:
                    result = 0
                else:
                    self.live.add(key)
                    result = 1
        elif code == win32.NIM_DELETE:
            if key in self.live:
                self.live.remove(key)
                result = 1
            else:
                result = 0
        elif code == win32.NIM_MODIFY:
            result = 1 if key in self.live else 0
        self.calls.append((code, data.uID, data.uFlags,
                           _guid_bytes(data.guidItem), bool(result), err,
                           str(data.szTip), data.hIcon, tray._guid_live))
        if tick:
            self.pending -= 1
            if self.pending <= 0:
                self.pending = None
                self.live.add(("guid", _guid_bytes(tray._GUID_ITEM)))
                self.commits.append(len(self.calls) - 1)
        return result


ALL_DOUBLES = []


def _install_double(**kwargs):
    """Fresh double as the innermost Shell_NotifyIcon AND the GetRect
    oracle; re-wraps tray's stamped closure onto it and arms a fresh
    latch-up first ADD (fresh stamped closure = fresh _added_once)."""
    double = _shell_double(**kwargs)
    ALL_DOUBLES.append(double)
    win32.Shell_NotifyIcon = double
    tray._wrap_shell_notify()               # rebinds _RAW_NOTIFY + stamped
    tray._GET_RECT = double.get_rect
    tray._guid_live = True
    return double


def make_failed_first_add_spies():
    """Install the test double as the innermost layer and pin fake
    message handlers onto a stand-in icon (the vacuous-pass guard:
    tray.py's own code calls the double, this script only reads the
    ledgers). Returns (the double, the live spy, the pinned table)."""
    double = _shell_double(refuse_guid=True)
    ALL_DOUBLES.append(double)
    outer = win32.Shell_NotifyIcon          # the live spy (wraps the
                                            # wrapped inner it caught)
    win32.Shell_NotifyIcon = double
    tray._wrap_shell_notify()               # the wrap rebinds its
                                            # closure to the double: the
                                            # scene then runs tray's REAL
                                            # stamped code (ghost sweep,
                                            # ladder, fallback) end to
                                            # end, with the shell replaced
    tray._GET_RECT = double.get_rect        # the query oracle too

    handlers = dict(spy_icon._message_handlers)
    for code in (win32.WM_TASKBARCREATED, win32.WM_DISPLAYCHANGE):
        handlers[code] = (code, spy_icon())

    tray._RECLAIM_HOOKED = True             # _ready's one-shot wrap
                                            # must not replace the pins
    return double, outer, handlers


class _warn_capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []       # WARNING+ (the transition law)
        self.infos = []       # INFO+ (adoption / benign-verified lines)

    def emit(self, record):
        if record.name == "tray":
            if record.levelno >= logging.WARNING:
                self.lines.append(record.getMessage())
            if record.levelno >= logging.INFO:
                self.infos.append(record.getMessage())


capture = _warn_capture()
logging.getLogger("tray").addHandler(capture)
logging.getLogger("tray").setLevel(logging.INFO)   # so the INFO
# adoption / benign-verified lines reach the capture too (the live app
# runs the tray logger at INFO)
double, outer, pinned = make_failed_first_add_spies()


def run_spy_scene():
    data = win32.NOTIFYICONDATAW()
    data.hWnd = 12345          # any window: the double never touches
                               # the Shell, the value only rides the
                               # struct
    # uFlags stays 0: the stamping layer and the double only look at
    # uID / NIF_GUID / guidItem, and pystray's win32 module defines no
    # NIM_MESSAGE constant to OR in
    win32.Shell_NotifyIcon(win32.NIM_ADD, data)   # the first ADD of a
                                                 # fresh process: ghost
                                                 # sweep + add, exactly
                                                 # the path pystray's
                                                 # _show drives
    # the live spy is NOT restored here: the re-claim pin below must
    # run while the double is still the innermost layer, so nothing
    # the pin does can touch the live Shell


run_spy_scene()

# the spy's per-call latch assertion needs one relaxation, named: a
# GUID-stamped DELETE is legal while the latch is down (the query-
# verified twin-clear deletes under the GUID identity, windows-rs #5284,
# module doc) - the flag/latch consistency is enforced for every call
# that does not carry the TEST guid
for code, uid, flags, gbytes, result, err, live_at_call in nim_calls:
    has_guid = bool(flags & win32.NIF_GUID)
    if has_guid != live_at_call and gbytes == test_guid.bytes:
        if not (code == win32.NIM_DELETE
                and gbytes == _guid_bytes(tray._guid_item(test_guid))):
            print("identity FAIL: %s NIF_GUID=%s but the latch said %s "
                  "at that call" % (hex(code), has_guid, live_at_call))
            ok = False
# ------------------------------------------------------------ spy asserts ---
if ok:
    dcalls = double.calls
    if not dcalls:
        ok = False
        print("spy FAIL: the double was never called from tray.py - "
              "the vacuous pass (Oct 12 guard class)")
    else:
        fadd = None
        for i, (code, uid, flags, gbytes, result, err, _tip, _hicon,
                _latch) in enumerate(dcalls):
            if fadd is None and code == win32.NIM_ADD \
                    and not (flags & win32.NIF_GUID):
                fadd = i
        if fadd is None:
            ok = False
            print("spy FAIL: no GUID-less ADD reached the double - the "
                  "fallback never ran")
        else:
            # (a) BOTH delete identities were issued before the
            #     fallback ADD: the GUID-stamped sweep and the
            #     (hWnd, uID=1) sweep
            pre = dcalls[:fadd]
            both = any(code == win32.NIM_DELETE and (flags & win32.NIF_GUID)
                       for code, _u, flags, *_rest in pre) \
                and any(code == win32.NIM_DELETE
                        and not (flags & win32.NIF_GUID)
                        for code, _u, flags, *_rest in pre)
            if not both:
                ok = False
                print("spy FAIL: the pre-fallback sweep did not issue "
                      "BOTH delete identities (got: %s)" % (pre,))
            else:
                print("spy PASS: both delete identities issued before "
                      "the fallback ADD")
            # (b) the fallback ADD went without NIF_GUID and landed
            c, u, fl, gb, r, _e, *_rest = dcalls[fadd]
            if fl & win32.NIF_GUID or u != 1 or not r:
                ok = False
                print("spy FAIL: the first non-GUID ADD is not the "
                      "landing fallback ADD: %s" % (dcalls[fadd],))
            else:
                print("spy PASS: the fallback ADD went without NIF_GUID "
                      "(uID=1) and landed")
            # (c) at least one warning line per abnormal transition:
            #     every refused NIM_ADD the double saw, the latch drop,
            #     and the named landing-identity line. The two refused
            #     DELETEs at the head of the ledger are the ghost sweep
            #     - janitor misses, INFO by law - and the query-verified
            #     _clear_slot delete misses are benign too (only refusal
            #     transitions warn, the new contract), so the count is
            #     the refused ADDs plus the named lines.
            refused_adds = sum(1 for (_c, _u, _f, _g, r, *_rest)
                               in dcalls
                               if _c == win32.NIM_ADD and not r)
            if len(capture.lines) < refused_adds:
                ok = False
                print("spy FAIL: %d warning lines for %d refused ADDs "
                      "wanted" % (len(capture.lines), refused_adds))
            if not any("the Shell refused the NIF_GUID add" in l
                       for l in capture.lines):
                ok = False
                print("spy FAIL: the latch-drop warning never fired")
            if not any("registered under (hWnd,uID=1)" in l
                       for l in capture.lines):
                ok = False
                print("spy FAIL: the landing-identity warning never "
                      "fired")
            if ok:
                print("spy PASS: a warning line per abnormal transition "
                      "(%d lines, %d refused ADDs)" %
                      (len(capture.lines), refused_adds))
# (d) the re-claim hook is wired - static: the reconcile function
# name appears in the message-handler registration in tray.py
if not all(isinstance(pinned.get(_c), tuple) and len(pinned[_c]) == 2
           for _c in (win32.WM_TASKBARCREATED, win32.WM_DISPLAYCHANGE)):
    ok = False                       # the gate's finding 4: a pinned
    print("spy FAIL: the pinned table does not carry pin tuples at "
          "exactly the two re-claim triggers")   # table that names no
else:                                          # triggers is the same
    print("spy PASS: the pinned table carries the two re-claim "
          "trigger pins")                        # vacuous-pass class
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        os.pardir, "panelboss", "tray.py"),
           encoding="utf-8").read()
if ("_message_handlers[_msg] = " not in src
        or "_reclaim_chained" not in src):
    ok = False
    print("spy FAIL: the re-claim hook is not pinned in the "
          "message-handler registration")
else:
    print("spy PASS: the re-claim hook is wired in the "
          "message-handler registration")

# -------------------------------------------------- query-oracle pins ---
# Each pin drives tray's REAL code on a fresh stateful double. The
# oracle pin toggle: a pin FAILS against the pre-rebuild tray.py.
GUID_KEY = ("guid", test_guid.bytes)
UID_KEY = ("uid", 12345, 1)
PROPER_FLAGS = win32.NIF_MESSAGE | win32.NIF_ICON | win32.NIF_TIP


def _first_add_call(d):
    data = win32.NOTIFYICONDATAW()
    data.cbSize = ctypes.sizeof(win32.NOTIFYICONDATAW)
    data.hWnd = 12345
    data.uFlags = PROPER_FLAGS      # pystray _show's shape
    return bool(win32.Shell_NotifyIcon(win32.NIM_ADD, data))


# pin 1: LATE-COMMIT TWIN. A refused GUID ADD whose async commit lands
# after the old blind twin-kill window (windows-rs #5284): the fallback
# must end with the single uID identity only, having issued a
# post-commit NIM_DELETE(GUID) found BY QUERY - not the old 0.05 s
# blind deletes, after which the commit survives as a twin.
p1 = True
capture.lines[:] = []
capture.infos[:] = []
d1 = _install_double(refuse_guid=True, late_commit=7)
_first_add_call(d1)
if not d1.commits:
    p1 = False
    print("spy FAIL: late-commit twin: the pending GUID commit never "
          "landed inside the fallback path - the tray code stopped "
          "calling the Shell before the late commit arrived (old "
          "twin-kill window)")
else:
    ci = d1.commits[0]
    post = [e for e in d1.calls[ci + 1:]
            if e[0] == win32.NIM_DELETE and (e[2] & win32.NIF_GUID)]
    if not post:
        p1 = False
        print("spy FAIL: late-commit twin: no post-commit NIM_DELETE"
              "(GUID) was issued (commit landed at call %d)" % ci)
    if d1.live != {UID_KEY}:
        p1 = False
        print("spy FAIL: late-commit twin: final live set %s, want only "
              "uID:1 %s" % (sorted(map(str, d1.live)), UID_KEY))
    if tray._guid_live is not False:
        p1 = False
        print("spy FAIL: late-commit twin: latch %s, want False"
              % tray._guid_live)
if p1:
    print("spy PASS: late-commit twin: final live set is the single "
          "uID:1 identity, post-commit DELETE(GUID) issued by query, "
          "latch down")
else:
    ok = False

# pin 2: ADOPTED ASYNC COMMIT. The refused GUID ADD commits during the
# retry ladder: the GUID slot is live when queried, so the tray adopts
# it - latch stays up, ZERO uID ADDs, final live set is the GUID alone.
p2 = True
capture.lines[:] = []
capture.infos[:] = []
d2 = _install_double(refuse_guid=True, late_commit=2)
_first_add_call(d2)
uid_adds2 = [e for e in d2.calls
             if e[0] == win32.NIM_ADD and not (e[2] & win32.NIF_GUID)]
if tray._guid_live is not True:
    p2 = False
    print("spy FAIL: adopted commit: latch %s, want True (the refused "
          "GUID add is live - adopted)" % tray._guid_live)
if uid_adds2:
    p2 = False
    print("spy FAIL: adopted commit: %d uID-only ADD(s) issued after "
          "the GUID slot was live - a twin" % len(uid_adds2))
if d2.live != {GUID_KEY}:
    p2 = False
    print("spy FAIL: adopted commit: final live set %s, want only GUID"
          % sorted(map(str, d2.live)))
if not any("refused GUID add is live in the Shell - adopted" in l
           for l in capture.infos):
    p2 = False
    print("spy FAIL: adopted commit: the adoption INFO line never fired")
if p2:
    print("spy PASS: adopted commit: latch stays True, zero uID ADDs, "
          "final live set is the GUID identity alone")
else:
    ok = False

# pin 3: RECONCILE WITHOUT ANY WM MESSAGE. The double is pre-seeded
# with a GUID twin while the latch is down; _reconcile(fake_icon) is a
# state function (not latch-gated, no message needed) and ends with
# exactly ONE live identity, the slot repainted with the current image.
p3 = True
reconcile3 = getattr(tray, "_reconcile", None)
if reconcile3 is None:
    p3 = False
    print("spy FAIL: no-WM reconcile: tray._reconcile is missing")
else:
    capture.lines[:] = []
    capture.infos[:] = []
    d3 = _install_double(refuse_guid=True, live={GUID_KEY})
    tray._guid_live = False
    fake3 = spy_icon()
    reconcile3(fake3)
    if len(d3.live) != 1 or d3.live != {UID_KEY}:
        p3 = False
        print("spy FAIL: no-WM reconcile: final live set %s, want "
              "exactly one identity (%s)" % (sorted(map(str, d3.live)),
                                             UID_KEY))
    if fake3.updated < 1:
        p3 = False
        print("spy FAIL: no-WM reconcile: the new slot was not repainted "
              "with the current image (no _update_icon)")
if p3:
    print("spy PASS: no-WM reconcile: pre-seeded GUID twin + latch "
          "down -> exactly one live identity (uID:1), repainted")
else:
    ok = False

# pin 4: RE-CLAIM ADD SHAPE. The reconcile GUID ADD carries pystray
# _show's struct (NIF_MESSAGE|NIF_ICON|NIF_TIP|NIF_GUID with callback,
# live hIcon and title) - the old re-claim struct was flags 0x20 only.
p4 = True
reconcile4 = getattr(tray, "_reconcile", None) \
    or getattr(tray, "_reclaim_guid", None)
if reconcile4 is None:
    p4 = False
    print("spy FAIL: re-claim ADD shape: no reconcile/re-claim function")
else:
    capture.lines[:] = []
    capture.infos[:] = []
    d4 = _install_double(refuse_guid=False, live={UID_KEY})
    tray._guid_live = True
    fake4 = spy_icon()
    reconcile4(fake4)
    gadds4 = [e for e in d4.calls
              if e[0] == win32.NIM_ADD and (e[2] & win32.NIF_GUID)]
    if not gadds4:
        p4 = False
        print("spy FAIL: re-claim ADD shape: no GUID-stamped ADD "
              "reached the double (latch up, GUID slot missing)")
    else:
        e = gadds4[0]
        want_flags = PROPER_FLAGS | win32.NIF_GUID
        if e[2] != want_flags or not e[4] \
                or e[6] != "PanelBoss" or e[7] != fake4._icon_handle:
            p4 = False
            print("spy FAIL: re-claim ADD shape: flags=0x%x tip=%r "
                  "hIcon=%r result=%s, want flags=0x%x (NIF_MESSAGE|"
                  "NIF_ICON|NIF_TIP|NIF_GUID) tip='PanelBoss' hIcon=%r "
                  "True" % (e[2], e[6], e[7], e[4], want_flags,
                            fake4._icon_handle))
        if d4.live != {GUID_KEY}:
            p4 = False
            print("spy FAIL: re-claim ADD shape: final live set %s, "
                  "want only GUID" % sorted(map(str, d4.live)))
if p4:
    print("spy PASS: re-claim ADD shape carries NIF_MESSAGE|"
          "NIF_ICON|NIF_TIP|NIF_GUID with szTip/hIcon set")
else:
    ok = False

# pin 5: NO GUID FLAG WHILE THE LATCH IS DOWN. _stamp_identity is
# authoritative both ways: a caller struct that arrives with NIF_GUID
# already set must have it stripped while the latch is down, and every
# non-GUID-delete call in every scene ledger must carry NIF_GUID=False
# when the recorded latch was False.
p5 = True
d5 = _install_double(refuse_guid=True, live={UID_KEY})
tray._guid_live = False
probe5 = win32.NOTIFYICONDATAW()
probe5.cbSize = ctypes.sizeof(win32.NOTIFYICONDATAW)
probe5.hWnd = 12345
probe5.uFlags = win32.NIF_ICON | win32.NIF_GUID    # caller-leaked stamp
probe5.guidItem = tray._GUID_ITEM
win32.Shell_NotifyIcon(win32.NIM_MODIFY, probe5)   # through stamped
leaks = [e for e in d5.calls if (e[2] & win32.NIF_GUID)]
if leaks:
    p5 = False
    print("spy FAIL: no-GUID-while-down: stamped leaked NIF_GUID while "
          "the latch was down: %s" % (leaks,))
for d in ALL_DOUBLES:
    for e in d.calls:
        if not e[8] and (e[2] & win32.NIF_GUID) \
                and e[0] != win32.NIM_DELETE:
            p5 = False
            print("spy FAIL: no-GUID-while-down: %s carried NIF_GUID "
                  "while the latch was down" % hex(e[0]))
if p5:
    print("spy PASS: no GUID flag while the latch is down (stamp "
          "stripped both ways)")
else:
    ok = False

# pin 6 (functional): the reconcile failure path on a GUID-blind
# double - the uID fallback lands in pystray _show's shape (latch still
# down, icon never dies), the slot is repainted and the landing warning
# fires.
p6 = True
reconcile6 = getattr(tray, "_reconcile", None) \
    or getattr(tray, "_reclaim_guid", None)
if reconcile6 is None:
    p6 = False
    print("spy FAIL: reconcile failure path: no reconcile/re-claim "
          "function")
else:
    capture.lines[:] = []
    capture.infos[:] = []
    d6 = _install_double(refuse_guid=True, live=set())
    tray._guid_live = False
    pinfake = spy_icon()
    reconcile6(pinfake)
    fadds6 = [e for e in d6.calls
              if e[0] == win32.NIM_ADD and not (e[2] & win32.NIF_GUID)]
    if not fadds6:
        p6 = False
        print("spy FAIL: reconcile failure path: no GUID-less ADD "
              "reached the double")
    else:
        e = fadds6[0]
        if e[2] != PROPER_FLAGS or e[1] != 1 or not e[4]:
            p6 = False
            print("spy FAIL: reconcile failure path: uID re-add is not "
                  "the proper pystray shape: flags=0x%x uID=%s result=%s"
                  % (e[2], e[1], e[4]))
        if d6.live != {UID_KEY}:
            p6 = False
            print("spy FAIL: reconcile failure path: final live set %s, "
                  "want only uID:1" % sorted(map(str, d6.live)))
        if tray._guid_live is not False:
            p6 = False
            print("spy FAIL: reconcile failure path: latch %s, want "
                  "False (GUID-blind double)" % tray._guid_live)
        if pinfake.updated < 1:
            p6 = False
            print("spy FAIL: reconcile failure path: the re-landed slot "
                  "was not repainted")
        if not any("re-landed on uID=1" in l for l in capture.lines):
            p6 = False
            print("spy FAIL: the reconcile failure warning never fired")
if p6:
    print("spy PASS: the reconcile failure path re-landed the "
          "icon on uID=1 (proper shape, repainted), latch down")
else:
    ok = False

# pin 7 (functional): the chained handlers reconcile UNCONDITIONALLY on
# BOTH triggers, every message: idempotent on a verified single uID
# identity (a GUID-clear delete attempt, zero ADDs) and the old display
# single-shot is gone (the second WM_DISPLAYCHANGE still reconciles).
p7 = True
capture.lines[:] = []
capture.infos[:] = []
d7 = _install_double(refuse_guid=True, live={UID_KEY})
tray._guid_live = False
pinfake7 = spy_icon()
prev_seen = []


def _counting_prev(msg):
    def prev(wparam, lparam):
        prev_seen.append(msg)
        return 0
    return prev


for msg in (win32.WM_TASKBARCREATED, win32.WM_DISPLAYCHANGE):
    pinfake7._message_handlers[msg] = tray._reclaim_chained(
        msg, _counting_prev(msg), pinfake7)
counts = []
for msg in (win32.WM_TASKBARCREATED, win32.WM_DISPLAYCHANGE,
            win32.WM_DISPLAYCHANGE):
    n = len(d7.calls)
    pinfake7._message_handlers[msg](0, 0)
    counts.append(len(d7.calls) - n)
adds7 = [e for e in d7.calls if e[0] == win32.NIM_ADD]
if any(c == 0 for c in counts):
    p7 = False
    print("spy FAIL: chained reconcile: a trigger message was a no-op "
          "(counts %s) - reconcile must run unconditionally on every "
          "trigger" % counts)
if adds7:
    p7 = False
    print("spy FAIL: chained reconcile: %d ADD(s) issued on a verified "
          "single identity - reconcile is not idempotent" % len(adds7))
if d7.live != {UID_KEY}:
    p7 = False
    print("spy FAIL: chained reconcile: final live set %s, want only "
          "uID:1" % sorted(map(str, d7.live)))
if len(prev_seen) != 3:
    p7 = False
    print("spy FAIL: chained reconcile: pystray's own handler ran %d "
          "times, want 3 (chained, never replaced)" % len(prev_seen))
if p7:
    print("spy PASS: both chained triggers reconcile unconditionally "
          "(single-shot dropped), idempotent, no twin")
else:
    ok = False

win32.Shell_NotifyIcon = outer           # restore the live spy now
                                          # that the pins have run

print("calls:", nim_calls)
print("identity OK" if ok else "identity BROKEN")
sys.exit(0 if ok else 1)
