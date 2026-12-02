"""Mission C.3 pin: AsyncOpener bounds a repeatedly-failing open.

Fake camera layer only (no real cv2, no real device): a hand-driven
factory that can be told to DIE (raise the native div-zero the owner's
box showed from OpenCV's DSHOW graph builder, or just decline = None) or
to SUCCEED. This is the app-level cure for the ~4k open/publish pairs +
773 faulthandler dumps that churned one 1MB log per ~2.5 h: the native
divide cannot be rebuilt in a Python fake, so the BEHAVIORAL contract is
what is pinned. Proves:
  (a) a failing open NEVER raises out of open_async (the no-crash contract);
  (b) after OPEN_BACKOFF_N consecutive deaths the index stops spawning
      workers until its window elapses, and the transition line prints ONCE;
  (c) a recovered open publishes, clears the record, and logs once;
  (d) invalidate() (device change) clears the backoff immediately;
  (e) a PER-INDEX rearm (what the vote calls every poll) does NOT clear
      the backoff - otherwise the vote would defeat the brake;
  (f) the storm-pair demotion is pinned by LEVEL (an INFO revert fails);
  (g) the exponential legs double 1:2:4:8 from OPEN_BACKOFF_BASE;
  (h) a death INSIDE a live window never SHORTENS it (max());
  (i) the window clamps at OPEN_BACKOFF_FLOOR.
"""
import logging
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np

from panelboss import camera as cam_mod

logging.basicConfig(level=logging.DEBUG,
                    format="probe| %(levelname)s %(name)s: %(message)s")


class Grab(logging.Handler):
    msgs = []
    levels = []                        # (levelno, message): the LEVEL pin

    def emit(self, record):
        msg = record.getMessage()
        Grab.msgs.append(msg)
        Grab.levels.append((record.levelno, msg))


logging.getLogger("camera").addHandler(Grab())
logging.getLogger("camera").setLevel(logging.DEBUG)


def saw(sub):
    return any(sub in m for m in Grab.msgs)


def count(sub):
    return sum(1 for m in Grab.msgs if sub in m)


def storm_levels():
    """Every captured `opening in background` / `open published after`
    record as (levelno, message) - the storm pair whose demotion this
    file now pins by LEVEL, not mere presence."""
    return [(lv, m) for lv, m in Grab.levels
            if "opening in background" in m or "open published after" in m]


GRAY = np.full((180, 320, 3), 128, np.uint8)
N = 0


def check(cond, msg):
    global N
    N += 1
    assert cond, msg


class FakeCam:
    def __init__(self):
        self._open = True

    def warm_up(self, frames=None):
        return 1

    def read(self, timeout=3, screen=None):
        return GRAY.copy()

    def release(self):
        self._open = False

    def is_open(self):
        return self._open


class Factory:
    """Hand-driven open. `fail` makes every entry die; `divide` picks the
    div-zero raise (the owner's top faulthandler frame, stood in for)
    over a plain decline. `builds` counts factory ENTRIES - the spawn
    fingerprint that proves no worker ran."""

    def __init__(self):
        self.fail = True
        self.divide = True
        self.builds = 0

    def __call__(self, index):
        self.builds += 1
        if self.fail:
            if self.divide:
                raise ZeroDivisionError("native DSHOW graph builder")
            return None
        return FakeCam()


def wait_worker(op, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not op.inflight:
            return
        time.sleep(0.005)
    raise AssertionError("worker never finished")


def spawn_and_wait(op, idx):
    """One open_async attempt, drained: the worker has run and published
    (or died) by the time this returns."""
    op.open_async(idx)
    wait_worker(op)


def drive_death(op, idx):
    """One failing open THROUGH open_async, then expire its window (advance
    the fake clock) so the next call may spawn: returns the window this
    death just armed. The gate refuses a spawn inside a live window, so
    expiring is how the exponential legs are walked without real sleeping
    (a 300 s FLOOR leg would otherwise stall the suite)."""
    t = time.monotonic()
    spawn_and_wait(op, idx)
    w = op._fails[idx][1] - t
    op._fails[idx][1] = 0.0             # window over: next spawn allowed
    return w


def force_death(op, idx):
    """Run the worker's DEATH path SYNCHRONOUSLY with a fabricated
    in-flight row owned by THIS thread - the only way to land a death
    INSIDE a live window (the gate otherwise refuses the spawn). No thread
    jitter, so the arming timestamp is deterministic."""
    me = threading.current_thread()
    op.inflight[idx] = cam_mod._OpenJob(
        me, time.monotonic() + 90.0, 90.0, time.monotonic())
    op._bg(idx, op.gen, time.monotonic() + 90.0)


# --- module-global overrides: saved here, RESTORED in the finally so a
# --- future in-process harness never inherits the test's tiny window ------
_SAVED = (cam_mod.OPEN_BACKOFF_BASE, cam_mod.OPEN_BACKOFF_N,
          cam_mod.OPEN_BACKOFF_FLOOR)
try:
    cam_mod.OPEN_BACKOFF_BASE = 0.2      # the window, in test milliseconds
    cam_mod.OPEN_BACKOFF_N = 3
    cam_mod.OPEN_BACKOFF_FLOOR = 300.0

    # (a)+(b) open_async never raises; the Nth death arms the brake --------
    fac = Factory()
    op = cam_mod.AsyncOpener(fac)
    IDX = 7

    raised = None
    for _ in range(cam_mod.OPEN_BACKOFF_N):
        try:
            spawn_and_wait(op, IDX)
        except BaseException as err:                      # (a)
            raised = err
            break
    check(raised is None,
          "open_async raised out of a failing open: %r" % raised)
    check(fac.builds == 3, "expected 3 dead builds, got %d" % fac.builds)
    rec = op._fails.get(IDX)
    check(rec is not None and rec[0] == 3,
          "the death counter is wrong: %r" % rec)
    check(saw("camera 7: 3 failed opens, backing off"), "no backing-off line")
    check(count("backing off") == 1, "the transition line is not once-only")

    # inside the window: many calls, zero new workers
    builds_before = fac.builds
    for _ in range(20):
        op.open_async(IDX)
    check(fac.builds == builds_before,
          "an open spawned inside the backoff window (%d)" % fac.builds)
    check(op._fails[IDX][0] == 3, "a backoff-window call touched the counter")

    # (c) recovery: past the window, flip to success -----------------------
    time.sleep(cam_mod.OPEN_BACKOFF_BASE + 0.05)
    fac.fail = False
    spawn_and_wait(op, IDX)          # spawns, publishes, clears the record
    check(fac.builds == builds_before + 1, "the post-window open never spawned")
    c = op.held.get(IDX)
    check(c is not None and c.is_open(), "the recovered open did not publish")
    check(IDX not in op._fails, "recovery left the backoff record behind")
    check(saw("camera 7: open recovered; backoff cleared"), "no recovery line")
    check(count("recovered") == 1, "the recovery line is not once-only")

    # (d) invalidate() (device change) clears the backoff immediately ------
    fac2 = Factory()
    op2 = cam_mod.AsyncOpener(fac2)
    for _ in range(cam_mod.OPEN_BACKOFF_N):
        spawn_and_wait(op2, IDX)
    check(IDX in op2._fails and op2._fails[IDX][1] > 0.0, "no backoff armed")
    fac2.fail = False
    op2.invalidate()
    b2 = fac2.builds
    spawn_and_wait(op2, IDX)
    check(fac2.builds == b2 + 1, "invalidate() did not clear the backoff")

    # (e) a per-index rearm must NOT clear the backoff (the vote calls it) --
    fac3 = Factory()
    op3 = cam_mod.AsyncOpener(fac3)
    for _ in range(cam_mod.OPEN_BACKOFF_N):
        spawn_and_wait(op3, IDX)
    b3 = fac3.builds
    op3.rearm(IDX)                   # the vote's every-poll rearm
    op3.open_async(IDX)
    check(fac3.builds == b3, "a per-index rearm defeated the brake")

    # (f) the storm-pair demotion is pinned by LEVEL, not merely presence --
    _storm = storm_levels()
    check(_storm and all(lv == logging.DEBUG for lv, _m in _storm),
          "a storm line arrived above DEBUG (INFO revert not caught): %r"
          % [(logging.getLevelName(lv), m) for lv, m in _storm
             if lv != logging.DEBUG])

    # (g) exponential legs: successive windows double (gate HIGH test-leg) -
    opX = cam_mod.AsyncOpener(Factory())        # failing
    wins = [drive_death(opX, IDX) for _ in range(6)]
    for death, exp in {3: 0.2, 4: 0.4, 5: 0.8, 6: 1.6}.items():
        got = wins[death - 1]
        check(abs(got - exp) < 0.05,
              "window at death %d = %.3f, expected %.1f" % (death, got, exp))

    # (h) FIX 1: a death INSIDE a live window must never SHORTEN it --------
    opY = cam_mod.AsyncOpener(Factory())        # failing
    long_end = time.monotonic() + 50.0
    opY._fails[IDX] = [cam_mod.OPEN_BACKOFF_N, long_end]
    force_death(opY, IDX)                        # death INSIDE the window
    check(opY._fails[IDX][1] >= long_end,
          "a death inside a live window SHORTENED it: %.3f < %.3f"
          % (opY._fails[IDX][1], long_end))

    # (i) the FLOOR leg: a large BASE clamps at OPEN_BACKOFF_FLOOR ---------
    cam_mod.OPEN_BACKOFF_BASE = 100.0            # 100 * 2^4 = 1600 -> clamps
    opZ = cam_mod.AsyncOpener(Factory())
    w = None
    for _ in range(7):                           # 7th death = exponent 4
        w = drive_death(opZ, IDX)
    check(abs(w - cam_mod.OPEN_BACKOFF_FLOOR) < 0.5,
          "the FLOOR leg did not clamp: window %.1f != floor %.1f"
          % (w, cam_mod.OPEN_BACKOFF_FLOOR))

    print("CAMERA BACKOFF TESTS OK (%d)" % N)
finally:
    (cam_mod.OPEN_BACKOFF_BASE, cam_mod.OPEN_BACKOFF_N,
     cam_mod.OPEN_BACKOFF_FLOOR) = _SAVED
