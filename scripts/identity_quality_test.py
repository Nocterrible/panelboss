"""identity-quality-044 pins (offline; synthetic only, no models, no camera).

Covers the face quality gate (size + re-blur sharpness), gallery v3
(quality-ranked cap 20, near-duplicate refresh, legacy quality 0),
good-frame enrolment waiting in state, assign refusal, flyout copy and
the CLI capture retry helper. Prints one line per pin and exits 0 only
when every pin passes.
"""
import os, queue, sys, tempfile, time

os.environ["PANELBOSS_CONFIG_DIR"] = tempfile.mkdtemp(prefix="panelboss_iq_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                             # noqa: E402
import numpy as np                                     # noqa: E402
from panelboss import config, dimmer, display          # noqa: E402
from panelboss import hider, jog, wakesnap, wm         # noqa: E402
from panelboss import identity as identity_module      # noqa: E402
from panelboss import camera as cam_mod, unknown_faces  # noqa: E402
from panelboss.state import PresenceMonitor            # noqa: E402
from panelboss.ui.window import _facesdata             # noqa: E402
from panelboss import cli                               # noqa: E402

FRAME = np.zeros((40, 40, 3), np.uint8)
ROW = np.array([2, 2, 30, 30, 0.9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)
OK_Q = {"ok": True, "min_side": 100.0, "sharpness": 0.05, "quality": 0.05}
BAD_Q = {"ok": False, "min_side": 40.0, "sharpness": 0.01, "quality": 0.002}
REAL = (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
        display.set_hold, display.foreground_is_fullscreen, display.watch,
        wm.monitors, wm.session_is_remote, wakesnap.wake, wakesnap.remember)


def unit(tag):
    v = np.zeros(128, np.float32); v[tag] = 1.0; return v


def temp_dir(prefix="panelboss_iq_"):
    return tempfile.mkdtemp(prefix=prefix)


def patch_state_world():
    cam_mod.Camera = type("FakeCam", (), {
        "__init__": lambda s, index=0, **kw: setattr(s, "index", index),
        "warm_up": lambda s, frames=None: 1,
        "read": lambda s, timeout=3, screen=None: np.full((8, 8, 3), 128, np.uint8),
        "release": lambda s: None, "is_open": lambda s: True})
    config.write_config = lambda c, path=None: None
    display.wake = display.turn_off = display.set_hold = lambda *a, **k: None
    display.foreground_is_fullscreen = lambda: False
    display.watch = lambda *a, **k: None
    wm.monitors = lambda: []; wm.session_is_remote = lambda: False
    wakesnap.wake = wakesnap.remember = lambda *a, **k: None
    hider.boot = hider.teardown = jog.teardown = dimmer.teardown = lambda: None


def unpatch_state_world():
    (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
     display.set_hold, display.foreground_is_fullscreen, display.watch,
     wm.monitors, wm.session_is_remote, wakesnap.wake, wakesnap.remember) = REAL


class _Somebody:
    def detect(self, frame): return [[0, 0, 8, 8]], np.array([0.9])


def make_mon():
    d = temp_dir()
    with open(os.path.join(d, "config.toml"), "w", encoding="utf8") as fh:
        fh.write("[camera]\nenabled = true\n")
    c = config.get_config(dir=d, verbose=False)
    c["power"]["assistant_task"] = False
    c["power"]["skip_camera_when_blocked"] = False
    c["power"]["restore_windows"] = False
    c["recovery"]["wake_policy"] = "off"
    c["recovery"]["leave_on_grace_sec"] = 0
    c["inference"]["confidence"] = 0.45
    c["away"]["mode"] = "off"
    c["presence_push"]["enabled"] = True
    m = PresenceMonitor(c, detector=_Somebody())
    m.presence.poster = lambda url, item, timeout: 200
    m.presence._next_beat = float("inf")
    m.identity_shots = unknown_faces.UnknownShots(os.path.join(d, "unknown"))
    return m


def pin1():
    I = identity_module
    assert I.MIN_FACE_SIDE == 80 and I.MIN_SHARPNESS == 0.025
    assert I.MAX_TEMPLATES_PER_NAME == 20 and I.STORE_VERSION == 3
    assert I.NEAR_DUPLICATE_COS == 0.90
    assert I.DEFAULT_THRESHOLD == 0.363 and I.DEFAULT_MARGIN == 0.05
    assert I.SHARPNESS_SIGMA == 2.0 and I.SHARPNESS_SIZE == 112
    assert I.QUALITY_SIDE_REF == 160.0 and I.QUALITY_KEY_PREFIX == "__q__"
    print("pin 1 constants (gate, cap 20, store v3, dedupe 0.90, thresholds kept) OK")


def pin2():
    I = identity_module
    sharp = np.random.default_rng(0).integers(0, 256, (200, 200, 3), dtype=np.uint8)
    q_sharp = I.quality_of_crop(sharp, 200.0)
    assert q_sharp["ok"] is True and 0.85 < q_sharp["sharpness"] < 0.97, q_sharp
    low = cv2.resize(cv2.resize(sharp, (8, 8), interpolation=cv2.INTER_AREA),
                     (200, 200), interpolation=cv2.INTER_LINEAR)
    q_low = I.quality_of_crop(low, 200.0)
    assert q_low["ok"] is False and q_low["sharpness"] < I.MIN_SHARPNESS, q_low
    flat = np.full((200, 200, 3), 128, np.uint8)
    q_flat = I.quality_of_crop(flat, 200.0)
    assert q_flat["ok"] is False and q_flat["sharpness"] == 0.0, q_flat
    q79 = I.quality_of_crop(sharp, 79.0)
    assert q79["ok"] is False
    q80 = I.quality_of_crop(sharp, 80.0)
    assert q80["ok"] is True
    q160 = I.quality_of_crop(sharp, 160.0)
    q400 = I.quality_of_crop(sharp, 400.0)
    for q, side in ((q80, 80.0), (q160, 160.0), (q400, 400.0)):
        want = q["sharpness"] * min(1.0, side / 160.0)
        assert abs(q["quality"] - want) < 1e-9, (q, want)
    assert q400["quality"] == q400["sharpness"]
    for bad in (None, np.zeros((0, 0, 3), np.uint8), np.zeros((1, 1, 3), np.uint8)):
        q = I.quality_of_crop(bad, 100.0)
        assert q == {"ok": False, "min_side": 0.0, "sharpness": 0.0, "quality": 0.0}, q
    print("pin 2 quality_of_crop sharp/low-pass/flat/size/quality-formula/empty OK")


def pin3():
    I = identity_module
    d = temp_dir()
    store = I.IdentityStore(os.path.join(d, "id.npz"))
    store.enroll("friend", unit(1))
    shots = unknown_faces.UnknownShots(os.path.join(d, "unknown"))
    fi = I.FaceIdentity.__new__(I.FaceIdentity)
    fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": True}
    fi.store, fi.shots = store, shots
    fi.detect_faces = lambda frame: np.array([ROW], np.float32)
    embeds = []
    fi.embed_face = lambda frame, row: (embeds.append(1), unit(2))[1]
    fi.assess_face = lambda frame, row: dict(OK_Q)
    assert fi.observe(FRAME) == [] and len(shots.snapshot()) == 1
    saved = shots.snapshot()[0]
    assert saved["ts"] is not None and len(embeds) == 1
    before_ts = saved["ts"]; before_embed = list(saved["embed"])
    fi.assess_face = lambda frame, row: dict(BAD_Q)
    assert fi.observe(FRAME) == []
    assert len(shots.snapshot()) == 1
    after = shots.snapshot()[0]
    assert after["ts"] == before_ts and np.array_equal(after["embed"], before_embed)
    assert len(embeds) == 1, embeds                 # below-gate row was not embedded

    class _CountingStore:
        def __init__(self, inner): self.inner, self.calls = inner, 0
        def match(self, vec, threshold, margin):
            self.calls += 1
            return self.inner.match(vec, threshold, margin)

    store2 = I.IdentityStore(os.path.join(d, "id2.npz"))
    store2.enroll("friend", unit(2))
    cs = _CountingStore(store2)
    fi.store = cs
    assert fi.identify(FRAME) == [] and cs.calls == 0
    fi.assess_face = lambda frame, row: dict(OK_Q)
    assert fi.identify(FRAME) == ["friend"] and cs.calls == 1
    print("pin 3 below-gate observe/identify: no embed, no shot, no dedupe, no match OK")


def pin4():
    I = identity_module
    fi = I.FaceIdentity.__new__(I.FaceIdentity)
    fi.threshold, fi.margin = 0.363, 0.05
    d = temp_dir()
    fi.store = I.IdentityStore(os.path.join(d, "en.npz"))
    fi.assess_face = lambda frame, row: dict(BAD_Q)
    fi.embed_face = lambda frame, row: unit(0)
    fi.detect_faces = lambda frame: np.zeros((0, 15), np.float32)
    try:
        fi.enroll_from_frame(FRAME, "wife"); raise AssertionError("no RuntimeError")
    except RuntimeError as exc:
        assert "no face" in str(exc).lower(), exc
    fi.detect_faces = lambda frame: np.array([ROW], np.float32)
    try:
        fi.enroll_from_frame(FRAME, "wife"); raise AssertionError("no RuntimeError")
    except RuntimeError as exc:
        assert "too small or blurred" in str(exc).lower(), exc
    fi.assess_face = lambda frame, row: {"ok": True, "min_side": 120.0,
                                         "sharpness": 0.06, "quality": 0.045}
    fi.detect_faces = lambda frame: np.array([ROW], np.float32)
    res = fi.enroll_from_frame(FRAME, "wife")
    assert (res["name"], res["reason"], res["count"]) == ("wife", "enrolled", 1), res
    assert np.isclose(float(fi.store.quality["wife"][0]), 0.045), fi.store.quality
    assert np.array_equal(fi.store.stored["wife"][0], unit(0))
    # best pick is by quality, not by box size
    big_row = np.array([2, 2, 30, 30, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)
    small_row = np.array([2, 2, 12, 12, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1], np.float32)
    fi.detect_faces = lambda frame: np.array([big_row, small_row], np.float32)
    fi.assess_face = lambda frame, row: (
        {"ok": True, "min_side": 30.0, "sharpness": 0.02, "quality": 0.02}
        if int(row[14]) == 0 else
        {"ok": True, "min_side": 12.0, "sharpness": 0.10, "quality": 0.05})
    fi.embed_face = lambda frame, row: unit(int(row[14]))
    res = fi.enroll_from_frame(FRAME, "wife")
    assert res["reason"] == "added" and res["count"] == 2, res
    assert np.array_equal(fi.store.stored["wife"][1], unit(1))
    assert np.isclose(float(fi.store.quality["wife"][1]), 0.05)
    res = fi.enroll_embedding("other", unit(3), quality=0.07)
    assert res["reason"] == "enrolled" and np.isclose(float(fi.store.quality["other"][0]), 0.07)
    print("pin 4 enroll_from_frame errors + best-quality pick + quality to store OK")


def pin5():
    I = identity_module
    d = temp_dir(); db = os.path.join(d, "gallery.npz")
    s = I.IdentityStore(db)
    r0 = s.enroll("wife", unit(0), quality=0.5)
    assert (r0["name"], r0["reason"], r0["count"]) == ("wife", "enrolled", 1)
    for i in range(1, 20):
        r = s.enroll("wife", unit(i), quality=0.1)
        assert (r["reason"], r["count"]) == ("added", i + 1), r
    with np.load(db, allow_pickle=True) as loaded:
        assert sorted(loaded.files) == ["__q__wife", "__version__", "wife"], loaded.files
        assert int(loaded["__version__"]) == I.STORE_VERSION == 3
        assert loaded["__version__"].dtype == np.int32
        assert loaded["__q__wife"].shape == (20,) and loaded["__q__wife"].dtype == np.float32
        assert loaded["wife"].shape == (20, 128) and loaded["wife"].dtype == np.float32
    assert np.isclose(float(s.quality["wife"][0]), 0.5)
    assert all(np.isclose(float(q), 0.1) for q in s.quality["wife"][1:])
    r = s.enroll("wife", unit(20), quality=0.9)
    assert (r["reason"], r["count"]) == ("replaced_worst", 20), r
    assert not any(np.array_equal(row, unit(1)) for row in s.stored["wife"])
    assert any(np.array_equal(row, unit(20)) for row in s.stored["wife"])
    assert any(np.array_equal(row, unit(0)) for row in s.stored["wife"])
    assert np.isclose(float(np.max(s.quality["wife"])), 0.9)
    rows_b = s.stored["wife"].copy(); q_b = s.quality["wife"].copy()
    r = s.enroll("wife", unit(21), quality=0.05)
    assert (r["reason"], r["count"]) == ("rejected_low", 20), r
    assert np.array_equal(s.stored["wife"], rows_b)
    assert np.array_equal(s.quality["wife"], q_b)
    b = np.zeros(128, np.float32); b[0] = 0.95; b[1] = np.sqrt(1.0 - 0.95 ** 2)
    idx0 = int(np.argmax(s.stored["wife"] @ b))
    assert float(np.max(s.stored["wife"] @ b)) >= I.NEAR_DUPLICATE_COS
    r = s.enroll("wife", b, quality=0.7)
    assert (r["reason"], r["count"]) == ("replaced_duplicate", 20), r
    assert np.array_equal(s.stored["wife"][idx0], b)
    assert np.isclose(float(s.quality["wife"][idx0]), 0.7)
    rows_d = s.stored["wife"].copy(); q_d = s.quality["wife"].copy()
    r = s.enroll("wife", b, quality=0.4)
    assert (r["reason"], r["count"]) == ("duplicate", 20), r
    assert np.array_equal(s.stored["wife"], rows_d)
    assert np.array_equal(s.quality["wife"], q_d)
    s2 = I.IdentityStore(db)
    assert np.array_equal(s2.stored["wife"], rows_d)
    assert np.array_equal(s2.quality["wife"], q_d)
    assert s2.names() == ["wife"]
    assert s2.remove("wife") is True
    assert s2.names() == [] and "wife" not in s2.quality
    with np.load(db, allow_pickle=True) as loaded:
        assert sorted(loaded.files) == ["__version__"], loaded.files
    for label, extra in (("v1", {}), ("v2", {"__version__": np.array(2, np.int32)})):
        p = os.path.join(d, "legacy_%s.npz" % label)
        np.savez(p, wife=unit(0), **extra)
        sl = I.IdentityStore(p)
        assert sl.names() == ["wife"] and sl.count("wife") == 1
        assert np.array_equal(sl.stored["wife"], unit(0).reshape(1, 128))
        assert sl.quality["wife"].shape == (1,) and sl.quality["wife"].dtype == np.float32
        assert float(sl.quality["wife"][0]) == 0.0
        assert sl.match(unit(0), 0.363, 0.05) == "wife"
        assert sl.match(unit(1), 0.363, 0.05) is None
        r = sl.enroll("wife", unit(1), quality=0.5)
        assert (r["reason"], r["count"]) == ("added", 2), r
        assert np.isclose(float(sl.quality["wife"][1]), 0.5)
    sn = I.IdentityStore(os.path.join(d, "nan.npz"))
    r = sn.enroll("x", unit(5), quality=float("nan"))
    assert (r["reason"], r["count"]) == ("enrolled", 1) and float(sn.quality["x"][0]) == 0.0
    print("pin 5 gallery v3 cap-20 quality eviction + dedupe + round-trip + legacy v1/v2 OK")


def pin6():
    I = identity_module
    patch_state_world()
    try:
        m = make_mon()
        fi = I.FaceIdentity.__new__(I.FaceIdentity)
        fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": False}
        fi.store = I.IdentityStore(os.path.join(temp_dir(), "en.npz"))
        fi.shots = unknown_faces.UnknownShots(os.path.join(temp_dir(), "unknown"))
        fi.assess_face = lambda frame, row: {"ok": True, "min_side": 120.0,
                                             "sharpness": 0.06, "quality": 0.04}
        fi.embed_face = lambda frame, row: unit(0)
        calls = []
        mode = {"d": "low"}

        def _detect(frame):
            calls.append(1)
            if mode["d"] == "low":
                raise RuntimeError("the face is too small or blurred - move "
                                   "closer, hold still and face the camera, "
                                   "then try again")
            if mode["d"] == "none":
                raise RuntimeError("no face found; face the camera and try again")
            return np.array([ROW], np.float32)

        fi.detect_faces = _detect
        m.identity = fi; m.cfg["identity"]["enabled"] = True
        m.framebox.clear()
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        assert m._identity_pending is not None
        seq0 = m._identity_result["seq"]
        m.framebox.put(FRAME, [], []); m._identity_pending_tick()
        assert m._identity_pending is not None and m._identity_result["seq"] == seq0
        assert m._identity_pending.get("last_reason") == "low_quality"
        assert len(calls) == 1, calls
        m._identity_pending_tick()                      # same ts: no re-eval
        assert len(calls) == 1 and m._identity_pending is not None, calls
        mode["d"] = "good"; time.sleep(0.05)
        m.framebox.put(FRAME, [], []); m._identity_pending_tick()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"], r["count"]) == (
            "enroll", True, "enrolled", "Wife", 1), r
        assert m._identity_pending is None and len(calls) == 2, calls
        assert np.isclose(float(fi.store.quality["Wife"][0]), 0.04)
        print("pin 6a state enrol wait: failing frame stays pending, same ts "
              "not re-evaluated, fresh good frame succeeds OK")
        for bad_mode, want in (("low", "low_quality"), ("none", "no_face")):
            mode["d"] = bad_mode; time.sleep(0.05); m.framebox.clear()
            m.events.put(("identity_enroll", "Wife")); m._drain_tray()
            m.framebox.put(FRAME, [], []); m._identity_pending_tick()
            assert m._identity_pending is not None
            m._identity_pending["deadline"] = time.monotonic() - 1.0
            m._identity_pending_tick()
            r = m._identity_result
            assert (r["kind"], r["ok"], r["reason"], r["name"]) == (
                "enroll", False, want, "Wife"), (bad_mode, r)
            assert m._identity_pending is None
        m.framebox.clear()
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        m._identity_pending["deadline"] = time.monotonic() - 1.0
        m._identity_pending_tick()
        assert (m._identity_result["ok"], m._identity_result["reason"]) == (
            False, "no_frame") and m._identity_pending is None
        print("pin 6b state enrol deadline posts last_reason (low_quality / "
              "no_face) or no_frame without frames OK")
    finally:
        unpatch_state_world()


def pin7():
    I = identity_module
    patch_state_world()
    try:
        m = make_mon(); d = temp_dir()
        store = I.IdentityStore(os.path.join(d, "id.npz"))
        shots = unknown_faces.UnknownShots(os.path.join(d, "unknown"))
        m.identity_shots = shots
        fi = I.FaceIdentity.__new__(I.FaceIdentity)
        fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": False}
        fi.store, fi.shots = store, shots
        m.identity = fi; m.cfg["identity"]["enabled"] = True
        img = np.full((120, 160, 3), 80, np.uint8)
        img[10:110, 10:110] = 200
        big_row = np.array([10, 10, 100, 100, 0.9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)
        s = shots.add(img, big_row, unit(4), 0.363); assert s is not None; sid = s["id"]
        path = os.path.join(shots.root, s["file"]); assert os.path.isfile(path)
        fi.assess_shot = lambda p: dict(BAD_Q)
        m.events.put(("identity_shot_assign", {"id": sid, "name": " wife "})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"]) == (
            "shot", False, "low_quality", "wife"), r
        assert shots.get(sid) is not None and os.path.isfile(path)
        assert store.names() == [], store.names()
        fi.assess_shot = lambda p: {"ok": True, "min_side": 100.0,
                                    "sharpness": 0.06, "quality": 0.06}
        m.events.put(("identity_shot_assign", {"id": sid, "name": "wife"})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"], r["count"]) == (
            "shot", True, "enrolled", "wife", 1), r
        assert np.isclose(float(store.quality["wife"][0]), 0.06)
        assert shots.get(sid) is None and not os.path.isfile(path)
        for i in range(1, 20):
            store.enroll("wife", unit(10 + i), quality=0.9)
        assert store.count("wife") == 20
        s2 = shots.add(img, big_row, unit(50), 0.363); sid2 = s2["id"]
        path2 = os.path.join(shots.root, s2["file"]); assert os.path.isfile(path2)
        fi.assess_shot = lambda p: {"ok": True, "min_side": 100.0,
                                    "sharpness": 0.05, "quality": 0.05}
        m.events.put(("identity_shot_assign", {"id": sid2, "name": "wife"})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"], r["count"]) == (
            "shot", False, "rejected_low", "wife", 20), r
        assert shots.get(sid2) is not None and os.path.isfile(path2)
        assert store.count("wife") == 20
        print("pin 7 state shot assign re-check: low_quality kept, quality "
              "enrolled, rejected_low kept OK")
    finally:
        unpatch_state_world()


def pin8():
    F = _facesdata
    for kind, pre in (("enroll", ""), ("shot", "from the screenshot ")):
        assert F.result_line({"kind": kind, "ok": True, "reason": "enrolled",
                              "name": "wife", "count": 1}) == "enrolled 'wife' %s(1 face(s))" % pre
        assert F.result_line({"kind": kind, "ok": True, "reason": "added",
                              "name": "wife", "count": 2}) == "added a face to 'wife' (2 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "replaced_duplicate",
                              "name": "wife", "count": 3}) == "refreshed a face for 'wife' (3 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "duplicate",
                              "name": "wife", "count": 3}) == "'wife' already has that face (3 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "replaced_worst",
                              "name": "wife", "count": 20}) == (
            "added a face to 'wife' (20 faces; the least clear face was replaced)")
        assert F.result_line({"kind": kind, "ok": False, "reason": "low_quality"}) == (
            "the face is too small or blurred - move closer, hold still and "
            "face the camera, then try again")
        assert F.result_line({"kind": kind, "ok": False, "reason": "rejected_low",
                              "name": "wife", "count": 20}) == (
            "that face is not as clear as the faces already stored for 'wife' "
            "(20 faces) - try a clearer picture")
    print("pin 8a _facesdata new result strings (replaced_duplicate / "
          "duplicate / replaced_worst / low_quality / rejected_low) OK")
    bad1 = np.zeros((20, 20, 3), np.uint8)
    bad2 = np.ones((20, 20, 3), np.uint8)
    good = np.full((20, 20, 3), 2, np.uint8)

    class _CamList:
        def __init__(self, seq, repeat=False):
            self.seq, self.i, self.repeat = list(seq), 0, repeat

        def read(self):
            if self.i < len(self.seq):
                f = self.seq[self.i]; self.i += 1; return f
            return (self.seq[-1] if (self.repeat and self.seq) else None)

    class _RecGood:
        def enroll_from_frame(self, frame, name):
            if frame is good:
                return {"name": name, "reason": "enrolled", "count": 1}
            raise RuntimeError("the face is too small or blurred - move "
                               "closer, hold still and face the camera, "
                               "then try again")

    res, err = cli._capture_enroll(_RecGood(), _CamList([bad1, bad2, good]),
                                   "wife", seconds=1.0)
    assert err == "" and (res["name"], res["reason"], res["count"]) == (
        "wife", "enrolled", 1), (res, err)
    res, err = cli._capture_enroll(_RecGood(), _CamList([bad1], repeat=True),
                                   "wife", seconds=0.15)
    assert res is None and err and "too small or blurred" in err.lower(), (res, err)
    res, err = cli._capture_enroll(_RecGood(), _CamList([], repeat=True),
                                   "wife", seconds=0.15)
    assert res is None and err and "no camera frame" in err.lower(), (res, err)
    print("pin 8b cli._capture_enroll retries bad frames, timeout message, "
          "no-frame message OK")


def main():
    pin1(); pin2(); pin3(); pin4(); pin5(); pin6(); pin7(); pin8()
    print("ALL IDENTITY QUALITY PINS GREEN", flush=True)


if __name__ == "__main__":
    main()
