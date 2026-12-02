"""The faux taskbar strip's law, pinned. Pure-FSM discipline: the
Win32 stratum is never summoned - eyes, cursor, caret, paint, unpaint
and the clock all arrive as fakes, so every behavior below runs the
same code the state loop calls on the owner's desk."""
import logging
import sys

sys.path.insert(0, ".")
from panelboss import config, display, hider  # noqa: E402
from panelboss.hider import Strips  # noqa: E402

OK = []


def ok(name):
    OK.append(name)
    print("ok -", name)


class Recorder(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, rec):
        self.lines.append(rec.getMessage())

    def install(self, name):
        lg = logging.getLogger(name)
        lg.setLevel(logging.DEBUG)
        lg.propagate = False
        lg.handlers = [self]
        return self


def bars(*pairs):
    return lambda: [list(p) for p in pairs]


B1 = ["AOC2790", (0, 2128, 3840, 32)]
B2 = ["IOC912B", (3840, 2128, 2560, 32)]


def cfg(on=True, hold=3, reveal="hovered", rows=None):
    return {"hider": {"on": on, "hold_sec": hold, "reveal": reveal,
                      "monitors": rows if rows is not None else
                      {"AOC2790": True, "IOC912B": True}}}


class Desk:
    """One Strips with counting paint/unpaint and a hand-driven cursor,
    caret, cover and clock."""

    def __init__(self, eye=bars(B1, B2), cursor=(100, 100), caret=False):
        self.painted, self.bared, self.now = [], [], 100.0
        self.cursor, self.caret, self.cover = cursor, caret, set()
        self.eye = eye
        self.s = Strips(self.eyes, self.paint, self.unpaint, self.cursor_,
                        self.clock, lambda: self.caret,
                        covered=lambda: self.cover)

    def eyes(self):
        return self.eye()

    def swap_eye(self, eye):
        self.eye = eye

    def cover_with(self, shorts):
        self.cover = set(shorts)

    def uncover(self):
        self.cover = set()

    def paint(self, short, rect):
        self.painted.append(short)

    def unpaint(self, short, rect):
        self.bared.append(short)

    def cursor_(self):
        return self.cursor

    def clock(self):
        return self.now

    def move(self, xy):
        self.cursor = xy

    def to(self, dt):
        self.now += dt


# 1 the law of the quiet desk: master-off paints nothing, ever
d = Desk()
d.s.tick(cfg(on=False))
assert d.painted == [] and d.bared == []
d.s.tick({"hider": {}})
assert d.painted == []
ok("default-off law: an unarmed hider never touches a bar")

# 2 opt-in arms coverage; an off row never owns a strip
d = Desk()
d.s.tick(cfg(rows={"AOC2790": True, "IOC912B": False}))
assert d.painted == ["AOC2790"] and d.bared == []
ok("armed rows cover, opted-out rows stay as Windows left them")

# 3 the hover withdraw: cursor into the zone bares exactly that bar
d.move((10, 2130))
d.painted.clear(), d.bared.clear()
d.s.tick(cfg())
assert d.bared == ["AOC2790"]
d.painted.clear(), d.bared.clear()
d.s.tick(cfg())
assert d.bared == [] and d.painted == ["IOC912B"]   # repaint, no re-bare
ok("hovered bar bares once; the other merely keeps its strip refreshed")

# 4 the return timer, exact on the rails
d.move((100, 100))
d.painted.clear(), d.bared.clear()
d.to(2.0)
d.s.tick(cfg())                                     # out_since starts HERE
assert "AOC2790" not in d.painted
d.painted.clear()
d.to(1.0)
d.s.tick(cfg())                                     # 1.0 < 3: not yet
assert "AOC2790" not in d.painted
d.painted.clear()
d.to(2.0)
d.s.tick(cfg())                                     # 3.0 on the nose
assert "AOC2790" in d.painted
ok("hold_sec is honored exactly - early tick no, at the rail yes")

# 5 the caret holds every return, and the clock restarts when it dies
d = Desk(caret=True)
d.s.tick(cfg())
d.move((10, 2130))
d.s.tick(cfg())
assert d.bared == ["AOC2790"]
d.move((100, 100))
d.to(99.0)
d.painted.clear(), d.bared.clear()
d.s.tick(cfg())                                    # caret lives: no return
assert d.painted == ["IOC912B"]                    # only the untouched
d.caret = False                                    # repaint may happen
d.s.tick(cfg())                                    # fresh timer starts
d.to(2.9)
d.painted.clear()                                  # clear AFTER the tick
d.s.tick(cfg())                                    # 2.9: held; the bare
assert d.painted == ["IOC912B"]                    # twin may repaint
d.to(0.2)                                          # a forgiven one
d.s.tick(cfg())
assert "AOC2790" in d.painted                       # 3.1: the strip comes
ok("a live caret anywhere in any bar holds the return; gone, "            # home
   "the seconds start again from zero")

# 6 reveal scopes: 'all' bares every armed bar on one hover
d = Desk()
d.s.tick(cfg())
d.move((3900, 2130))
d.painted.clear(), d.bared.clear()
d.s.tick(cfg(reveal="all"))
assert sorted(d.bared) == ["AOC2790", "IOC912B"]
ok("reveal 'all': one bar hovered, every bar bared")

# 7 a word the app has never heard never selects a leg (belt)
d = Desk()
d.s.tick(cfg())
d.move((10, 2130))
d.s.tick(cfg(reveal="everybar"))                    # unknown -> hovered
assert d.bared == ["AOC2790"]
ok("unknown reveal word behaves hovered - the word-seam belt")

# 8 opting out mid-spell retires the strip
rec = Recorder().install("hider")
d = Desk()
d.s.tick(cfg())
d.s.tick(cfg(rows={"AOC2790": False, "IOC912B": False}))
assert d.bared == ["AOC2790", "IOC912B"]
d.s.tick(cfg(rows={"AOC2790": True, "IOC912B": True}))
assert d.painted.count("AOC2790") == 2      # one re-arm each, exact
assert d.painted.count("IOC912B") == 2
ok("an opted-out row's strip retires; opting back in re-arms")

# 9 teardown clears every strip and every grudge
d = Desk()
d.s.tick(cfg())
d.s.teardown()
assert d.bared == ["AOC2790", "IOC912B"]
d.s.tick(cfg())
assert d.painted.count("AOC2790") == 2      # re-armed from the teardown
assert d.painted.count("IOC912B") == 2
ok("teardown bares all; the next tick re-arms cleanly")

# 10 normalize_hider's honesty laws
rec2 = Recorder().install("config")
config._live_shorts_saved = config._live_shorts
config._live_shorts = lambda: ["AOC2790"]
try:
    h = config.normalize_hider({"on": "yes", "hold_sec": "x",
                                "reveal": "everywhere",
                                "monitors": {"AOC2790": True,
                                             "GONE": True,
                                             "IOC912B": "maybe"}})
    assert h["on"] is False and h["hold_sec"] == 3 and \
        h["reveal"] == "hovered" and h["monitors"] == {"AOC2790": True,
                                                       "GONE": True}
    words = "\n".join(rec2.lines)
    for needle in ("hider on", "hider reveal", "not a bool",
                   "names no panel"):
        assert needle in words, needle
    h = config.normalize_hider({})
    assert h == {"on": False, "hold_sec": 3, "reveal": "hovered",
                 "monitors": {}}
    h = config.normalize_hider({"hold_sec": 999})
    assert h["hold_sec"] == config.HOLD_SEC_CEIL
    ok("bad words warn and fold; the rails clamp; absent is dark")
finally:
    config._live_shorts = config._live_shorts_saved

# 11 the conflict line is a fixed sentence, not an improvisation
assert hider.CONFLICT in ("Windows auto-hide is also on - this strip "
                          "may double-hide")
ok("the double-hide confession says the one honest sentence")

# -- the cover law: a fullscreen-class window over a bar's monitor
#    withdraws that strip and re-shows it through the hover law's own
#    out_since/hold clock (no new timer). The eye is injected, so this
#    is the same code the state loop drives on the owner's desk.

# 12 the cover eye's zero case: no game up, the strip wears every bar
d = Desk()
d.s.tick(cfg())
assert d.painted == ["AOC2790", "IOC912B"] and d.bared == []
ok("no cover: every armed bar keeps its strip")

# 13 a fullscreen-class window over a bar's monitor withdraws that strip
d = Desk()
d.s.tick(cfg())                              # arm both
d.painted.clear(), d.bared.clear()
d.cover_with(["AOC2790"])
d.s.tick(cfg())
assert d.bared == ["AOC2790"]                # covered bar bared once
assert d.painted == ["IOC912B"]              # the other merely refreshes
ok("a covered bar withdraws; its sibling keeps its strip")

# 14 the cover law keys by the bar's own monitor, not a fixed order
d = Desk()
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()
d.cover_with(["IOC912B"])
d.s.tick(cfg())
assert d.bared == ["IOC912B"] and d.painted == ["AOC2790"]
ok("cover is per-monitor: either bar can be the covered one")

# 15 the game exits: the strip returns on the SAME out_since/hold clock
d = Desk()
d.s.tick(cfg())
d.cover_with(["AOC2790"])
d.s.tick(cfg())                              # withdrawn
d.uncover()
d.painted.clear(), d.bared.clear()
d.to(2.0)
d.s.tick(cfg())                              # out_since starts HERE
assert "AOC2790" not in d.painted
d.painted.clear()
d.to(1.0)
d.s.tick(cfg())                              # 1.0 < 3: not yet
assert "AOC2790" not in d.painted
d.painted.clear()
d.to(2.0)
d.s.tick(cfg())                              # 3.0 on the nose
assert "AOC2790" in d.painted
ok("cover cleared: the return rides the hover law's hold clock exactly")

# 16 a game that STAYS up keeps the strip gone indefinitely: every
# covered tick resets out_since=None, so the return clock never advances
d = Desk()
d.s.tick(cfg())
d.cover_with(["AOC2790"])
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()
for _ in range(6):
    d.to(5.0)                                # far past hold, every time
    d.s.tick(cfg())
    assert "AOC2790" not in d.painted        # never sneaks back
assert d.bared == []                         # and never re-bares
ok("a standing cover holds the strip gone forever - no clock creep")

# 17 cover is its own withdraw trigger, OR'd into the hover branch:
# a covered bar withdraws even with the cursor away and reveal 'hovered'
d = Desk(cursor=(100, 100))                  # cursor nowhere near a bar
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()
d.cover_with(["AOC2790"])
d.s.tick(cfg(reveal="hovered"))
assert d.bared == ["AOC2790"]                # not a hover: a cover
ok("cover withdraws with the cursor away and reveal 'hovered'")

# 18 cover and reveal 'all' share the branch without double-baring
d = Desk()
d.s.tick(cfg())
d.move((10, 2130))                           # hover AOC2790
d.cover_with(["IOC912B"])                    # the other is covered
d.painted.clear(), d.bared.clear()
d.s.tick(cfg(reveal="all"))
assert sorted(d.bared) == ["AOC2790", "IOC912B"]   # both bared
assert d.bared.count("IOC912B") == 1               # exactly once each
ok("reveal 'all' and a cover bare disjoint bars, each exactly once")

# 19 the opt-in law outranks the cover: a covered row that opted out
# is never painted in the first place, so there is nothing to bare
d = Desk()
d.s.tick(cfg(rows={"AOC2790": False, "IOC912B": True}))
assert d.painted == ["IOC912B"]
d.painted.clear(), d.bared.clear()
d.cover_with(["AOC2790"])
d.s.tick(cfg(rows={"AOC2790": False, "IOC912B": True}))
assert d.bared == []                         # nothing owned, nothing bared
ok("a cover on an opted-out row is a no-op (nothing was ever painted)")

# 20 fail-open at the tick seam: the eye refused, so the strip holds
# position (the tick guards the call itself, belt to _covered_bars' own)
d = Desk()
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()


def _boom():
    raise RuntimeError("cover eye hiccup")


d.s._covered = _boom
d.s.tick(cfg())
assert d.bared == []                         # held, never stranded
assert d.painted == ["AOC2790", "IOC912B"]   # idempotent repaint
ok("a cover-eye hiccup never strands a strip withdrawn (fail-open)")

# 21 two monitors covered at once: every covered strip withdraws together
d = Desk()
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()
d.cover_with(["AOC2790", "IOC912B"])
d.s.tick(cfg())
assert sorted(d.bared) == ["AOC2790", "IOC912B"] and d.painted == []
ok("a two-monitor cover withdraws both strips in one tick")

# 22 a covered bar is bared exactly once; later ticks are idempotent
d = Desk()
d.s.tick(cfg())
d.cover_with(["AOC2790"])
d.s.tick(cfg())
d.bared.clear()
d.s.tick(cfg())
d.s.tick(cfg())
assert d.bared == []
ok("a covered bar is bared once; repeat ticks never re-bare")

# 23 monitor change while withdrawn stays consistent: a bar whose
# monitor retracts simply stops being painted (the census no longer
# names it), so no stale strip is left; the covered bar stays withdrawn
# across the change; and when both the census and the cover clear,
# every bar re-arms cleanly on the hover law's own clock.
d = Desk()
d.s.tick(cfg())
d.cover_with(["AOC2790"])
d.s.tick(cfg())                              # AOC2790 withdrawn
d.painted.clear(), d.bared.clear()
d.swap_eye(bars(B1))                         # B2's monitor retracted
d.s.tick(cfg())
assert d.painted == [] and d.bared == []     # no stale repaint
assert d.s._st["AOC2790"]["withdrawn"] is True
d.swap_eye(bars(B1, B2))                     # monitor back
d.uncover()                                  # game gone
d.to(2.0)
d.s.tick(cfg())
assert "AOC2790" not in d.painted and "IOC912B" in d.painted
d.painted.clear()
d.to(3.0)
d.s.tick(cfg())                              # 3.0 on the nose
assert "AOC2790" in d.painted                # clean re-arm, no new timer
ok("monitor change while withdrawn: no stale strip, clean re-arm")

# 24 cover clearing returns every covered bar on the shared hold clock
d = Desk()
d.s.tick(cfg())
d.cover_with(["AOC2790", "IOC912B"])
d.s.tick(cfg())
d.painted.clear(), d.bared.clear()
d.uncover()
d.to(2.0)
d.s.tick(cfg())
assert d.painted == []                       # both clocks start here
d.painted.clear()
d.to(3.0)
d.s.tick(cfg())
assert sorted(d.painted) == ["AOC2790", "IOC912B"]   # both return together
ok("cover cleared: every covered bar returns on the shared hold clock")

# 25 the master switch still outranks the cover: an unarmed hider
# never consults the eye and never touches a bar
d = Desk()
d.cover_with(["AOC2790"])
d.s.tick(cfg(on=False))
assert d.painted == [] and d.bared == []
ok("master-off with a cover present still paints nothing")

# 26 DELTA-4 positive control (the wave's measurement law): the four
# virtual-screen SM_* constants must be four DISTINCT values. Before
# the fix SM_CYVIRTUALSCREEN was declared 77 then re-defined 79 (line
# 214 dead) and SM_YVIRTUALSCREEN did not exist - so the wake guard's
# y-read pointed at the desktop HEIGHT (79 index taken as y-origin).
assert display.SM_XVIRTUALSCREEN == 76
assert display.SM_YVIRTUALSCREEN == 77
assert display.SM_CXVIRTUALSCREEN == 78
assert display.SM_CYVIRTUALSCREEN == 79
assert len({display.SM_XVIRTUALSCREEN, display.SM_YVIRTUALSCREEN,
            display.SM_CXVIRTUALSCREEN, display.SM_CYVIRTUALSCREEN}) == 4
ok("display SM_* constants are four distinct values {76,77,78,79}")

# 27 the wake guard's classifier reads the y-origin by the corrected
# NAME (invocation, not mere presence): the code object's globals carry
# SM_YVIRTUALSCREEN, and a live call returns a clean bool (nothing is
# fullscreen on this box, so False is the honest read, not a pass by
# silence - test 28 is the real positive control).
names = display.foreground_is_fullscreen.__code__.co_names
assert "SM_YVIRTUALSCREEN" in names
assert display.foreground_is_fullscreen() in (True, False)
ok("the wake guard reads the y-origin by its corrected name")

# 28 the cover eye's classifier, driven by a synthetic fullscreen rect
# (the positive control the cover path actually fires): a rect that
# blankets a monitor "covers" it; a taskbar-height sliver does not.
import panelboss.gaming_watch as gaming_watch  # noqa: E402
_mons = [{"short": "AOC2790", "x": 0, "y": 0, "w": 3840, "h": 2160}]
assert gaming_watch.covers(
    {"monitor": "AOC2790", "rect": [0, 0, 3840, 2160]}, _mons) is True
assert gaming_watch.covers(
    {"monitor": "AOC2790", "rect": [0, 2128, 3840, 32]}, _mons) is False
assert gaming_watch.covers(
    {"monitor": "", "rect": [0, 0, 3840, 2160]}, _mons) is False
ok("gaming_watch.covers: a blanketing rect covers, a bar sliver does not")

# 29 the wake guard's TRUE arm, pinned at the STRATUM seam (the revived
# path was previously pinned only to False - a never-observed True). We
# monkeypatch display.u32 itself: a foreground rect EXACTLY equal to the
# virtual desktop -> True; a window 1 px short -> False. The metrics are
# routed by the indices foreground_is_fullscreen actually reads
# (76->x0, 77->y0, 78->w, 79->h). Restored in finally.
import ctypes as _ct  # noqa: E402


def _place(prect, x, y, w, h):
    r = prect._obj                                # byref(rect)._obj
    r.left, r.top, r.right, r.bottom = x, y, x + w, y + h
    return 1


_GSM = {76: 0, 77: 0, 78: 3840, 79: 2160}         # SM_X/Y/CX/CY, this desk
_old = (display.u32.GetForegroundWindow, display.u32.GetWindowRect,
        display.u32.GetSystemMetrics)
try:
    display.u32.GetForegroundWindow = lambda: 0x1234
    display.u32.GetSystemMetrics = lambda idx: _GSM[idx]
    display.u32.GetWindowRect = \
        lambda hwnd, prect: _place(prect, 0, 0, 3840, 2160)
    assert display.foreground_is_fullscreen() is True     # desktop-blanket
    display.u32.GetWindowRect = \
        lambda hwnd, prect: _place(prect, 0, 1, 3840, 2159)   # 1 px short
    assert display.foreground_is_fullscreen() is False
finally:
    (display.u32.GetForegroundWindow, display.u32.GetWindowRect,
     display.u32.GetSystemMetrics) = _old
ok("wake guard TRUE arm: a desktop-blanketing rect is fullscreen, 1px short is not")

# 30 the STRATUM seam, formalized (the lane's verifier ran this by hand):
# _covered_bars() with wm.foreground / wm.monitors monkeypatched. A
# MAXIMIZED window spans the width but not the taskbar -> NOT
# fullscreen-class -> set(); a blanketing rect -> the monitor short.
# This is the direct stratum pin of the structural class; gaming_watch's
# own covers() suite owns the COVER_FUDGE arithmetic, not duplicated here.
from panelboss import wm as _wm  # noqa: E402
_mons = [{"short": "AOC2790", "x": 0, "y": 0, "w": 3840, "h": 2160}]
_old_wm = (_wm.foreground, _wm.monitors)
try:
    _wm.monitors = lambda: _mons
    _wm.foreground = lambda: {"monitor": "AOC2790",
                              "rect": [0, 0, 3840, 2128]}   # maximized
    assert hider._covered_bars() == set()
    _wm.foreground = lambda: {"monitor": "AOC2790",
                              "rect": [0, 0, 3840, 2160]}   # fullscreen
    assert hider._covered_bars() == {"AOC2790"}
    _wm.foreground = lambda: None                    # fail-open, no fg
    assert hider._covered_bars() == set()
finally:
    _wm.foreground, _wm.monitors = _old_wm
ok("cover eye stratum: maximized != fullscreen-class, blanket = cover")

print("\nHIDER TESTS OK (%d)" % len(OK))
