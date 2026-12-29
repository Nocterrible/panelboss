"""faces-flyout-042 UI + boundary pins (offline; fakes only, no real models, camera or Tk mainloop).

SIZE LAW header: this suite intentionally keeps pure copy, disk store, state
handler and Tk dialog boundary legs together - all eight groups share ONE fake
world (temp config dir set before import, real UnknownShots/IdentityStore, one
PresenceMonitor and one SettingsWindow) and ONE 60 s watchdog; splitting them
into four scripts would duplicate the constellation setup and break the single
green-line contract. Well under the ~900 line justification cap.
"""
import json, logging, os, queue, sys, tempfile, threading, time

os.environ["PANELBOSS_CONFIG_DIR"] = tempfile.mkdtemp(prefix="panelboss_fui_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2                                             # noqa: E402
import numpy as np                                     # noqa: E402
from panelboss import config, dimmer, display, identity as identity_module  # noqa: E402
from panelboss import hider, jog, presence_push as pp, wakesnap, wm  # noqa: E402
from panelboss import camera as cam_mod, unknown_faces  # noqa: E402
from panelboss.state import FrameBox, PresenceMonitor   # noqa: E402
from panelboss.ui.window import _facesdata              # noqa: E402

FRAME = np.zeros((40, 40, 3), np.uint8)
ROW = np.array([2, 2, 30, 30, 0.9, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)
REAL = (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
        display.set_hold, display.foreground_is_fullscreen, display.watch,
        wm.monitors, wm.session_is_remote, wakesnap.wake, wakesnap.remember)


def unit(tag):
    v = np.zeros(128, np.float32); v[tag] = 1.0; return v


def cos_vec(c):
    v = np.zeros(128, np.float32); v[0] = c
    v[1] = np.sqrt(max(0.0, 1.0 - c * c)); return v


def temp_dir(prefix="panelboss_fui_"):
    return tempfile.mkdtemp(prefix=prefix)


def collect_text(widget):
    out = []
    for child in widget.winfo_children():
        try: x = child.cget("text")
        except Exception: x = None
        if isinstance(x, str) and x: out.append(x)
        out.extend(collect_text(child))
    return out


def patch_state_world(writes):
    """Fake every daemon/hardware seam; record config.write_config calls."""
    cam_mod.Camera = type("FakeCam", (), {
        "__init__": lambda s, index=0, **kw: setattr(s, "index", index),
        "warm_up": lambda s, frames=None: 1,
        "read": lambda s, timeout=3, screen=None: np.full((8, 8, 3), 128, np.uint8),
        "release": lambda s: None, "is_open": lambda s: True})
    config.write_config = lambda c, path=None: writes.append(dict(c.get("identity") or {}))
    display.wake = display.turn_off = display.set_hold = lambda *a, **k: None
    display.foreground_is_fullscreen = lambda: False; display.watch = lambda *a, **k: None
    wm.monitors = lambda: []; wm.session_is_remote = lambda: False
    wakesnap.wake = wakesnap.remember = lambda *a, **k: None
    hider.boot = hider.teardown = jog.teardown = dimmer.teardown = lambda: None


def unpatch_state_world():
    (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
     display.set_hold, display.foreground_is_fullscreen, display.watch,
     wm.monitors, wm.session_is_remote, wakesnap.wake, wakesnap.remember) = REAL


class _Somebody:
    def detect(self, frame): return [[0, 0, 8, 8]], np.array([0.9])


def make_mon(make_fn=None):
    """Real PresenceMonitor in a temp config dir, faked poster and shots."""
    d = temp_dir()
    with open(os.path.join(d, "config.toml"), "w", encoding="utf8") as fh:
        fh.write("[camera]\nenabled = true\n")
    c = config.get_config(dir=d, verbose=False)
    c["power"]["assistant_task"] = False; c["power"]["skip_camera_when_blocked"] = False
    c["power"]["restore_windows"] = False; c["recovery"]["wake_policy"] = "off"
    c["recovery"]["leave_on_grace_sec"] = 0; c["inference"]["confidence"] = 0.45
    c["away"]["mode"] = "off"; c["presence_push"]["enabled"] = True
    m = PresenceMonitor(c, detector=_Somebody())
    rec = []
    m.presence.poster = lambda url, item, timeout: rec.append((url, item, timeout)) or 200
    m.presence._next_beat = float("inf")
    m.identity_shots = unknown_faces.UnknownShots(os.path.join(d, "unknown"))
    if make_fn is not None: m._identity_make = make_fn
    return m, rec


def drain_presence(m, rec):
    m.presence.drain(); out = [item for _, item, _ in rec]; rec.clear(); return out


def pin1():
    assert identity_module.clean_name(" Wife ") == "Wife"
    assert _facesdata.clean_name(" Wife ") == "Wife"
    for raw in ("", "   ", "x" * 41, "ab\tcd", "__prefix", 42, None, []):
        assert identity_module.clean_name(raw) == "", raw
        assert _facesdata.clean_name(raw) == "", raw
    default4 = {"enabled": False, "threshold": 0.363, "margin": 0.05, "save_unknown": False}
    assert config.DEFAULTS["identity"] == default4
    assert config.get_config(dir=temp_dir(), verbose=False)["identity"] == default4
    assert all(config.normalize_identity({"save_unknown": s})["save_unknown"] is True
               for s in ("1", "true", "yes", "on", " TRUE "))
    assert all(config.normalize_identity({"save_unknown": s})["save_unknown"] is False
               for s in (0, 1, "no", "false", None, []))
    assert config.normalize_identity({})["save_unknown"] is False
    print("pin 1 clean_name + default-off 4-key config + save_unknown coercion OK")


def pin2():
    d = temp_dir(); db = os.path.join(d, "multi.npz")
    s = identity_module.IdentityStore(db)
    assert identity_module.MAX_TEMPLATES_PER_NAME == 20
    assert identity_module.STORE_VERSION == 3
    vecs = [unit(i) for i in range(22)]
    r0 = s.enroll("wife", vecs[0], quality=0.5)
    assert (r0["name"], r0["reason"], r0["count"]) == ("wife", "enrolled", 1)
    for i in range(1, 20):
        r = s.enroll("wife", vecs[i], quality=0.1)
        assert (r["name"], r["reason"], r["count"]) == ("wife", "added", i + 1)
    assert s.count("wife") == 20
    r = s.enroll("wife", vecs[20], quality=0.9)              # cap 20: worst replaced
    assert (r["reason"], r["count"]) == ("replaced_worst", 20)
    assert not any(np.array_equal(row, vecs[1]) for row in s.stored["wife"])
    assert any(np.array_equal(row, vecs[20]) for row in s.stored["wife"])
    r = s.enroll("wife", vecs[21], quality=0.05)             # <= worst: refused
    assert (r["reason"], r["count"]) == ("rejected_low", 20)
    dup = cos_vec(0.95)
    r = s.enroll("wife", dup, quality=0.8)                   # clears vecs[0] (q 0.5)
    assert (r["reason"], r["count"]) == ("replaced_duplicate", 20)
    assert any(np.array_equal(row, dup) for row in s.stored["wife"])
    r = s.enroll("wife", dup, quality=0.4)                   # duplicate, q lower
    assert (r["reason"], r["count"]) == ("duplicate", 20)
    with np.load(db, allow_pickle=True) as loaded:
        assert sorted(loaded.files) == ["__q__wife", "__version__", "wife"]
        assert int(loaded["__version__"]) == identity_module.STORE_VERSION == 3
        assert loaded["__version__"].dtype == np.int32
        assert loaded["__q__wife"].shape == (20,) and loaded["__q__wife"].dtype == np.float32
        assert loaded["wife"].shape == (20, 128) and loaded["wife"].dtype == np.float32
    assert s.match(vecs[3], 0.363, 0.05) == "wife"        # template 3 matches
    assert s.match(vecs[1], 0.363, 0.05) is None          # worst rotated out
    for label, extra in (("legacy", {}),
                         ("legacy2", {"__version__": np.array(2, np.int32)})):
        lp = os.path.join(d, label + ".npz"); np.savez(lp, wife=unit(0), **extra)
        sl = identity_module.IdentityStore(lp)
        assert sl.names() == ["wife"] and sl.count("wife") == 1
        assert sl.stored["wife"].shape == (1, 128)
        assert np.array_equal(sl.stored["wife"], unit(0).reshape(1, 128))
        assert sl.quality["wife"].shape == (1,) and sl.quality["wife"].dtype == np.float32
        assert float(sl.quality["wife"][0]) == 0.0
    sm = identity_module.IdentityStore(os.path.join(d, "margin.npz"))
    sm.enroll("alice", cos_vec(0.50)); sm.enroll("alice", cos_vec(0.46))
    sm.enroll("bob", cos_vec(0.40))
    assert sm.match(unit(0), 0.363, 0.05) == "alice"      # name-level margin 0.10
    st = identity_module.IdentityStore(os.path.join(d, "tie.npz"))
    st.enroll("alice", cos_vec(0.50)); st.enroll("bob", cos_vec(0.48))
    assert st.match(unit(0), 0.363, 0.05) is None
    assert st.match(unit(0), 0.49, 0.0) == "alice"
    assert st.match(unit(0), 0.51, 0.05) is None          # threshold reject
    assert s.match(np.zeros(128, np.float32), 0.363, 0.05) is None
    assert s.match(np.full(128, np.nan, np.float32), 0.363, 0.05) is None
    assert s.match(np.zeros((0, 128), np.float32), 0.363, 0.05) is None
    try: s.enroll("bad", np.zeros(128, np.float32)); raise AssertionError("no ValueError")
    except ValueError: pass
    print("pin 2 multi-template v3 store + legacy + quality eviction + dedupe + margin + fail-closed OK")


def pin3():
    d = os.path.join(temp_dir(), "unknown")
    shots = unknown_faces.UnknownShots(d)
    assert not os.path.exists(d), "__init__ created the directory"
    a = unit(0); s1 = shots.add(FRAME, ROW, a, 0.363)
    assert s1 is not None and os.path.isfile(os.path.join(d, "index.json"))
    assert os.path.isfile(os.path.join(d, s1["file"]))
    assert not [f for f in os.listdir(d) if ".tmp." in f]
    with open(os.path.join(d, "index.json"), encoding="utf8") as fh: doc = json.load(fh)
    assert doc["version"] == 1 and len(doc["shots"]) == 1
    assert len(doc["shots"][0]["embed"]) == 128
    time.sleep(0.02)
    s1b = shots.add(FRAME, ROW, a, 0.363)
    assert s1b["id"] == s1["id"] and s1b["file"] == s1["file"]
    assert s1b["ts"] > s1["ts"] and len(shots.snapshot()) == 1
    assert not [f for f in os.listdir(d) if ".tmp." in f]
    assert len([f for f in os.listdir(d) if f.endswith(".jpg")]) == 1
    s2 = shots.add(FRAME, ROW, unit(1), 0.363)
    assert s2 is not None and s2["id"] != s1["id"]
    assert [r["id"] for r in shots.snapshot()] == [s2["id"], s1["id"]]
    cap = unknown_faces.UnknownShots(os.path.join(d, "capped"), max_shots=3)
    ids = []
    for i in range(4):
        row = cap.add(FRAME, ROW, unit(i), 0.363); assert row is not None; ids.append(row["id"])
    assert [r["id"] for r in cap.snapshot()] == ids[3:0:-1], ids
    assert not os.path.exists(os.path.join(cap.root, ids[0] + ".jpg"))
    assert all(os.path.isfile(os.path.join(cap.root, sid + ".jpg")) for sid in ids[1:])
    jpg_path = os.path.join(d, s2["file"]); remaining_path = os.path.join(d, s1["file"])
    saved_bytes = open(remaining_path, "rb").read()
    assert shots.remove(s2["id"]) is True
    assert not os.path.exists(jpg_path) and shots.get(s2["id"]) is None
    assert shots.remove(s2["id"]) is False
    with open(os.path.join(d, "index.json"), "w", encoding="utf8") as fh: fh.write("{not json")
    warns = []

    class _Grab(logging.Handler):
        def emit(self, rec): warns.append(rec.getMessage())

    lg = logging.getLogger("unknown_faces"); gh = _Grab(); lg.addHandler(gh)
    try: broken = unknown_faces.UnknownShots(d)
    finally: lg.removeHandler(gh)
    assert any("could not load index" in w for w in warns), warns
    assert len(broken) == 0 and broken.snapshot() == []
    assert open(remaining_path, "rb").read() == saved_bytes
    assert open(os.path.join(d, "index.json"), encoding="utf8").read() == "{not json"
    print("pin 3 UnknownShots disk add/dedupe/prune/remove/corrupt index OK")


def pin3_orphan():
    d = unknown_faces.UnknownShots(os.path.join(temp_dir(), "unknown"))
    os.makedirs(d.root, exist_ok=True)
    orphan = os.path.join(d.root, "u_1.jpg")
    with open(orphan, "wb") as fh: fh.write(b"ORIGINAL")
    with open(os.path.join(d.root, "index.json"), "w", encoding="utf8") as fh:
        fh.write("{not json")
    warns = []

    class _Grab(logging.Handler):
        def emit(self, rec): warns.append(rec.getMessage())

    lg = logging.getLogger("unknown_faces"); gh = _Grab(); lg.addHandler(gh)
    try: shots = unknown_faces.UnknownShots(d.root)
    finally: lg.removeHandler(gh)
    assert any("could not load index" in w for w in warns), warns
    assert len(shots) == 0 and shots.snapshot() == []
    assert open(orphan, "rb").read() == b"ORIGINAL"
    added = shots.add(FRAME, ROW, unit(1), 0.363)
    assert added is not None and added["id"] == "u_2", added
    assert open(orphan, "rb").read() == b"ORIGINAL"
    assert os.path.isfile(os.path.join(d.root, added["file"]))
    with open(os.path.join(d.root, "index.json"), encoding="utf8") as fh:
        doc = json.load(fh)
    assert doc["version"] == 1 and doc["next_id"] == 3
    assert [r["id"] for r in doc["shots"]] == ["u_2"]
    print("pin 3b orphan-safe corrupt index id seeding OK")


def pin4():
    d_off = temp_dir(); db = os.path.join(temp_dir(), "id.npz")
    store = identity_module.IdentityStore(db)
    fi = identity_module.FaceIdentity.__new__(identity_module.FaceIdentity)
    fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": False}
    fi.store = store; fi.shots = unknown_faces.UnknownShots(d_off)
    fi.detect_faces = lambda frame: np.array([ROW], np.float32)
    fi.embed_face = lambda frame, row: unit(0)
    fi.assess_face = lambda frame, row: {"ok": True, "min_side": 100.0,
                                         "sharpness": 0.05, "quality": 0.05}
    assert fi.observe(FRAME) == []
    assert list(os.walk(d_off)) == [(d_off, [], [])], "saved shots while off"
    store.enroll("friend", unit(1)); fi.cfg["save_unknown"] = True
    fi.shots = unknown_faces.UnknownShots(os.path.join(temp_dir(), "unknown"))
    assert fi.observe(FRAME) == [] and len(fi.shots.snapshot()) == 1
    fi.store.enroll("wife", unit(0))
    assert fi.observe(FRAME) == ["wife"]
    assert len(fi.shots.snapshot()) == 1, "matched face created a shot"
    def _rows(frame):
        return np.array([
            np.array([2, 2, 30, 30, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1], np.float32),
            np.array([2, 2, 30, 30, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32),
            np.array([2, 2, 30, 30, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)], np.float32)
    fi.detect_faces = _rows
    fi.embed_face = lambda frame, row: unit(int(row[14]))
    assert fi.observe(FRAME) == ["friend", "wife"]
    assert len(fi.shots.snapshot()) == 1, "new shot on matched row"
    before = fi.shots.snapshot()[0]
    before_ts, before_embed = before["ts"], before["embed"].copy()
    fi.assess_face = lambda frame, row: {"ok": False, "min_side": 20.0,
                                         "sharpness": 0.01, "quality": 0.001}
    fi.detect_faces = lambda frame: np.array([
        np.array([2, 2, 30, 30, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0], np.float32)], np.float32)
    assert fi.observe(FRAME) == []
    after = fi.shots.snapshot()
    assert len(after) == 1 and after[0]["ts"] == before_ts
    assert np.array_equal(after[0]["embed"], before_embed)   # no dedupe update
    assert fi.identify(FRAME) == []
    print("pin 4 FaceIdentity.observe gating + matched/unmatched/sorted names + below-gate OK")


def _wait_built(m):
    deadline = time.time() + 2.0
    while time.time() < deadline:
        try: ev = m.events.get_nowait()
        except queue.Empty: time.sleep(0.01); continue
        if ev[0] == "identity_built": return ev
    raise AssertionError("no identity_built within 2 s")


def pin5_toggle():
    WRITES = []; patch_state_world(WRITES)
    try:
        fake = type("FakeIdent", (), {"names": lambda s: ["wife"]})()
        gate = threading.Event()
        m, rec = make_mon(lambda: (gate.wait(2.0), (fake, None))[1])
        m.events.put(("identity_enabled", True)); m._drain_tray()
        assert m.cfg["identity"]["enabled"] is True and m._identity_building is True
        assert WRITES and WRITES[-1]["enabled"] is True
        gate.set()
        m._identity_event("identity_built", _wait_built(m)[1])
        assert m.identity is fake and m._identity_building is False
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"]) == ("toggle", True, "on")
        m._identity_who = ["wife"]; m.state = "counting"
        m._identity_event("identity_enabled", False)
        out = drain_presence(m, rec)
        assert out and out[-1]["reason"] == "identity" and out[-1]["who"] == []
        assert m.identity is None and m._identity_who == []
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"]) == ("toggle", True, "off")
        m._identity_make = lambda: (None, "identity model missing: X")
        m._identity_event("identity_enabled", True)
        m._identity_event("identity_built", _wait_built(m)[1])
        assert m._identity_error == "identity model missing: X"
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"]) == ("toggle", False, "unavailable")
        assert r["detail"] == "identity model missing: X"
    finally: unpatch_state_world()
    print("pin 5a live toggle on/off + failed build result OK")


def pin5_enroll():
    WRITES = []; patch_state_world(WRITES)
    try:
        m, _ = make_mon()
        db = os.path.join(temp_dir(), "enroll.npz")
        fi = identity_module.FaceIdentity.__new__(identity_module.FaceIdentity)
        fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": False}
        fi.store = identity_module.IdentityStore(db)
        fi.shots = unknown_faces.UnknownShots(os.path.join(temp_dir(), "unknown"))
        seen = []
        fi.detect_faces = lambda frame: (seen.append(frame), np.array([ROW], np.float32))[1]
        fi.embed_face = lambda frame, row: unit(len(seen) - 1)
        fi.assess_face = lambda frame, row: {"ok": True, "min_side": 100.0,
                                             "sharpness": 0.05, "quality": 0.05}
        m.identity = fi; m.cfg["identity"]["enabled"] = True
        for i in range(6):
            m.framebox.clear()
            m.events.put(("identity_enroll", " Wife " if i == 0 else "Wife")); m._drain_tray()
            assert m._identity_pending is not None and m._identity_pending["name"] == "Wife"
            m.framebox.put(FRAME, [], []); m._identity_pending_tick()
            r = m._identity_result
            want = "enrolled" if i == 0 else "added"
            assert (r["kind"], r["ok"], r["reason"], r["name"], r["count"]) == (
                "enroll", True, want, "Wife", min(i + 1, 20)), r
            assert m._identity_pending is None
        assert seen and seen[0] is not None
        real_detect = fi.detect_faces
        fi.detect_faces = lambda frame: (_ for _ in ()).throw(
            RuntimeError("no face found; face the camera and try again"))
        m.framebox.clear()
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        seq = m._identity_result["seq"]
        m.framebox.put(FRAME, [], []); m._identity_pending_tick()
        assert m._identity_pending is not None and m._identity_result["seq"] == seq
        fi.detect_faces = real_detect; time.sleep(0.05)
        m.framebox.put(FRAME, [], []); m._identity_pending_tick()
        r = m._identity_result
        assert (r["ok"], r["reason"], r["count"], m._identity_pending) == (
            True, "added", 7, None), r
        fi.detect_faces = lambda frame: (_ for _ in ()).throw(
            RuntimeError("the face is too small or blurred - move closer, hold still and face the camera, then try again"))
        m.framebox.clear()
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        m.framebox.put(FRAME, [], []); m._identity_pending_tick()
        assert m._identity_pending is not None
        m._identity_pending["deadline"] = time.monotonic() - 1.0
        m._identity_pending_tick()
        assert (m._identity_result["ok"], m._identity_result["reason"],
                m._identity_pending) == (False, "low_quality", None)
        fi.detect_faces = real_detect; m.framebox.clear()
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        seq = m._identity_result["seq"]
        assert m._identity_pending is not None
        m._identity_pending_tick()
        assert m._identity_pending is not None and m._identity_result["seq"] == seq
        m._identity_pending["deadline"] = time.monotonic() - 1.0
        m._identity_pending_tick()
        assert (m._identity_result["reason"], m._identity_pending) == ("no_frame", None)
        m.camera_cfg["enabled"] = False
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        assert m._identity_result["reason"] == "camera_off"
        m.camera_cfg["enabled"] = True
        m.events.put(("identity_enroll", "   ")); m._drain_tray()
        assert m._identity_result["reason"] == "bad_name"
        m.cfg["identity"]["enabled"] = False
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        assert m._identity_result["reason"] == "off_switch"
        m.cfg["identity"]["enabled"] = True; m._identity_building = True
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        assert m._identity_result["reason"] == "building"
        m._identity_building = False; m.identity = None; m._identity_error = "broken store"
        m.events.put(("identity_enroll", "Wife")); m._drain_tray()
        assert (m._identity_result["reason"], m._identity_result["detail"]) == (
            "unavailable", "broken store")
    finally: unpatch_state_world()
    print("pin 5b enroll pending FPS/quality-wait/no_face/no_frame/switch guards OK")


def pin5_shots():
    WRITES = []; patch_state_world(WRITES)
    try:
        m, _ = make_mon(); d = temp_dir()
        store = identity_module.IdentityStore(os.path.join(d, "id.npz"))
        shots = unknown_faces.UnknownShots(os.path.join(d, "unknown"))
        m.identity_shots = shots
        fi = identity_module.FaceIdentity.__new__(identity_module.FaceIdentity)
        fi.threshold, fi.margin, fi.cfg = 0.363, 0.05, {"save_unknown": False}
        fi.store, fi.shots = store, shots; m.identity = fi
        fi.assess_shot = lambda path: {"ok": True, "min_side": 100.0,
                                       "sharpness": 0.05, "quality": 0.05}
        m.cfg["identity"]["enabled"] = True
        s1 = shots.add(FRAME, ROW, unit(0), 0.363); assert s1 is not None; sid1 = s1["id"]
        m.events.put(("identity_shot_assign", {"id": sid1, "name": " wife "})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"], r["count"]) == (
            "shot", True, "enrolled", "wife", 1), r
        assert shots.get(sid1) is None and not os.path.exists(os.path.join(shots.root, s1["file"]))
        s2 = shots.add(FRAME, ROW, unit(1), 0.363); assert s2 is not None; sid2 = s2["id"]
        m.events.put(("identity_shot_assign", {"id": sid2, "name": "wife"})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["count"]) == ("shot", True, "added", 2), r
        assert shots.get(sid2) is None
        fi.assess_shot = lambda path: {"ok": False, "min_side": 20.0,
                                       "sharpness": 0.01, "quality": 0.001}
        s_bad = shots.add(FRAME, ROW, unit(5), 0.363); assert s_bad is not None
        bad_path = os.path.join(shots.root, s_bad["file"]); assert os.path.isfile(bad_path)
        m.events.put(("identity_shot_assign", {"id": s_bad["id"], "name": "wife"})); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"]) == (
            "shot", False, "low_quality", "wife"), r
        assert shots.get(s_bad["id"]) is not None and os.path.isfile(bad_path)
        assert store.count("wife") == 2
        fi.assess_shot = lambda path: {"ok": True, "min_side": 100.0,
                                       "sharpness": 0.05, "quality": 0.05}
        for payload, reason in (({"id": "missing", "name": "wife"}, "gone"),
                                ({"id": "x", "name": "  "}, "bad_name")):
            m.events.put(("identity_shot_assign", payload)); m._drain_tray()
            assert (m._identity_result["ok"], m._identity_result["reason"]) == (False, reason)
        m.cfg["identity"]["enabled"] = False
        m.events.put(("identity_shot_assign", {"id": "x", "name": "wife"})); m._drain_tray()
        assert m._identity_result["reason"] == "off_switch"
        m.cfg["identity"]["enabled"] = True; m._identity_building = True
        m.events.put(("identity_shot_assign", {"id": "x", "name": "wife"})); m._drain_tray()
        assert m._identity_result["reason"] == "building"
        m._identity_building = False; m.identity = None; m._identity_error = "no model"
        m.events.put(("identity_shot_assign", {"id": "x", "name": "wife"})); m._drain_tray()
        assert (m._identity_result["reason"], m._identity_result["detail"]) == (
            "unavailable", "no model")
        m.identity = fi
        s3 = shots.add(FRAME, ROW, unit(2), 0.363); sid3 = s3["id"]
        path3 = os.path.join(shots.root, s3["file"]); assert os.path.isfile(path3)
        m.events.put(("identity_shot_delete", sid3)); m._drain_tray()
        assert (m._identity_result["kind"], m._identity_result["ok"],
                m._identity_result["reason"]) == ("shot_delete", True, "deleted")
        assert not os.path.exists(path3) and shots.get(sid3) is None
        m.events.put(("identity_shot_delete", sid3)); m._drain_tray()
        assert (m._identity_result["ok"], m._identity_result["reason"]) == (False, "gone")
        m.events.put(("identity_remove", "wife")); m._drain_tray()
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"]) == ("remove", True, "removed", "wife")
        m.events.put(("identity_remove", "wife")); m._drain_tray()
        assert (m._identity_result["ok"], m._identity_result["reason"]) == (False, "gone")
        m.cfg["identity"]["enabled"] = False
        m.events.put(("identity_remove", "wife")); m._drain_tray()
        assert m._identity_result["reason"] == "off_switch"
        m.cfg["identity"]["enabled"] = True; m.identity = None
        m.events.put(("identity_remove", "wife")); m._drain_tray()
        assert m._identity_result["reason"] == "unavailable"
        m.identity = fi
        keep = shots.add(FRAME, ROW, unit(3), 0.363)
        keep_path = os.path.join(shots.root, keep["file"]); assert os.path.isfile(keep_path)
        m.events.put(("identity_enabled", False)); m._drain_tray()
        assert os.path.isfile(keep_path)
    finally: unpatch_state_world()
    print("pin 5c shot assign/delete + identity remove + disable keeps file OK")


def pin5_vote():
    WRITES = []; patch_state_world(WRITES)
    try:
        m, _ = make_mon()
        m._grab = lambda: (np.full((8, 8, 3), 128, np.uint8), True)
        m.cfg["identity"]["enabled"] = True; m.state = "counting"

        class _Obs:
            def __init__(self, who): self.who, self.calls = who, []
            def observe(self, frame): self.calls.append("observe"); return list(self.who)

        class _Ident:
            def __init__(self, who): self.who, self.calls = who, []
            def identify(self, frame): self.calls.append("identify"); return list(self.who)

        obs = _Obs(["wife"]); m.identity = obs; m._poll()
        assert m._identity_who == ["wife"] and obs.calls == ["observe"]
        ident = _Ident(["friend"]); m.identity = ident; m._poll()
        assert m._identity_who == ["friend"] and ident.calls == ["identify"]
    finally: unpatch_state_world()
    print("pin 5d _poll observe + identify fallback update _identity_who OK")


def pin6():
    F = _facesdata
    assert F.TITLE == "Faces - who is here" and F.BUTTON == "faces (who is here)"
    assert F.HEADER == "Who is here"
    assert F.HEADER_SUB == ("turns on face recognition for the presence signal and "
                            "enrols people by name - applied live, no restart needed.")
    assert F.MAIN_SWITCH == "recognise enrolled faces (who is here)"
    assert F.UNKNOWN_SWITCH == "save screenshots of unrecognised faces"
    assert F.PRIVACY_LINE == ("screenshots of unrecognised faces are saved only when "
        "this is on; named people are saved as face vectors. shots are kept in the "
        "PanelBoss app-data folder (unknown), only the 20 newest, oldest removed "
        "first; assigning or enrolling a shot removes its file.")
    assert F.PENDING_LINE == "taking a picture - face the camera and hold still..."
    assert F.UNKNOWN_NEED_ON == "turn face recognition on to watch for unknown faces"
    assert F.UNKNOWN_NEED_SAVE == ("saving screenshots of unrecognised faces is off - "
                                   "turn it on above to collect them")
    assert F.UNKNOWN_EMPTY == "no unknown faces saved yet"
    assert F.NAMES_EMPTY == "nobody enrolled yet"
    assert F.PICKS_NONE == "pick a person from the menu first, or type a new name"
    assert F.status_line(False, False, "", False, False, 0) == (
        "off - face recognition is disabled, so the presence signal carries nobody (who []).")
    assert F.status_line(True, True, "", False, True, 0) == "starting face recognition (loading models)..."
    assert F.status_line(True, False, "BOOM", False, True, 0) == "can't run: BOOM"
    assert F.status_line(True, False, "", True, False, 2) == (
        "identity ready (2 enrolled) - camera detection is off, so faces are not "
        "seen or enrolled until you turn it on above.")
    assert F.status_line(True, False, "", True, True, 2) == "identity ready (2 enrolled)"
    assert F.status_line(True, False, "", False, True, 0) == "starting face recognition..."
    assert F.names_label("bob", 1) == "bob \u00b7 1 face"
    assert F.names_label("wife", 2) == "wife \u00b7 2 faces"
    assert F.shot_caption(1700000000.0) == "seen " + time.strftime("%H:%M:%S", time.localtime(1700000000.0))
    assert F.result_line("") == "" and F.result_line({"kind": "unknown", "ok": True}) == ""
    reasons = (("no_face", "no face found - face the camera and try again"),
        ("no_frame", "camera did not deliver a frame - close other camera apps and try again"),
        ("camera_off", "camera detection is off - turn it on above first"),
        ("off_switch", "turn face recognition on first"),
        ("bad_name", "enter a name first (up to 40 characters)"),
        ("building", "face recognition is still starting - try again in a moment"),
        ("unavailable", "can't run: identity unavailable"),
        ("low_quality", "the face is too small or blurred - move closer, hold still and face the camera, then try again"),
        ("gone", "that screenshot is no longer in the list"), ("error", "failed: "))
    for kind, pre in (("enroll", ""), ("shot", "from the screenshot ")):
        assert F.result_line({"kind": kind, "ok": True, "reason": "enrolled",
                              "name": "wife", "count": 1}) == "enrolled 'wife' %s(1 face(s))" % pre
        assert F.result_line({"kind": kind, "ok": True, "reason": "added",
                              "name": "wife", "count": 2}) == "added a face to 'wife' (2 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "replaced_duplicate",
                              "name": "wife", "count": 2}) == "refreshed a face for 'wife' (2 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "duplicate",
                              "name": "wife", "count": 2}) == "'wife' already has that face (2 faces)"
        assert F.result_line({"kind": kind, "ok": True, "reason": "replaced_worst",
                              "name": "wife", "count": 20}) == "added a face to 'wife' (20 faces; the least clear face was replaced)"
        assert F.result_line({"kind": kind, "ok": False, "reason": "rejected_low",
                              "name": "wife", "count": 20}) == (
            "that face is not as clear as the faces already stored for 'wife' (20 faces) - try a clearer picture")
        for reason, want in reasons:
            assert F.result_line({"kind": kind, "ok": False, "reason": reason,
                                  "detail": ""}) == want, (kind, reason)
        assert F.result_line({"kind": kind, "ok": False, "reason": "unavailable",
                              "detail": "no model"}) == "can't run: no model"
        assert F.result_line({"kind": kind, "ok": False, "reason": "error",
                              "detail": "BOOM"}) == "failed: BOOM"
    assert F.result_line({"kind": "remove", "ok": True, "name": "wife"}) == "removed 'wife'"
    assert F.result_line({"kind": "remove", "ok": False, "reason": "gone",
                          "name": "wife"}) == "'wife' was not enrolled"
    for r in ("off_switch", "unavailable"):
        assert F.result_line({"kind": "remove", "ok": False, "reason": r}) == "turn face recognition on first"
    assert F.result_line({"kind": "toggle", "ok": True, "reason": "on"}) == (
        "face recognition on - applied live, no restart needed")
    assert F.result_line({"kind": "toggle", "ok": True, "reason": "off"}) == (
        "face recognition off - the presence signal carries nobody (who [])")
    assert F.result_line({"kind": "toggle", "ok": False, "detail": "no model"}) == (
        "can't turn it on: no model")
    assert F.result_line({"kind": "shot_delete", "ok": True}) == "deleted the screenshot"
    assert F.result_line({"kind": "shot_delete", "ok": False, "reason": "gone"}) == (
        "that screenshot is already gone")
    print("pin 6 _facesdata constants + status_line + result_line + labels OK")


def pin8():
    keys = ["reason", "score", "source", "state", "ts", "version", "who"]
    p = pp.build_payload("present", "camera", None)
    assert sorted(p) == keys and p["version"] == 2 and p["who"] == []
    assert config.DEFAULTS["identity"]["enabled"] is False
    print("pin 8 presence-push v2 payload unchanged + identity off who [] OK")


def pin7():
    import customtkinter as ctk
    from panelboss import camera as cam, nmhost, power, profiles as PF, wm as WM
    from panelboss.ui import window as W

    SCRATCH = temp_dir("panelboss_fuitk_")
    cfg = config.get_config(dir=SCRATCH, verbose=False)
    cfg["camera"]["enabled"] = True; cfg["ui"]["start_minimized"] = True
    cfg["restore"]["enabled"] = False; cfg["gaming"]["enabled"] = False
    cfg["identity"]["enabled"] = False; cfg["identity"]["save_unknown"] = False
    nmhost.HOST_JSON = os.path.join(SCRATCH, "no-host.json")
    PF.path = lambda dir=None: os.path.join(SCRATCH, "profiles.json")
    WM.monitors = lambda: []; WM.fingerprint = lambda: "TESTFP"
    WM.list_windows = lambda **k: []; WM.launch = lambda exe: ""
    WM.rescue_lost = lambda: []; WM.place = lambda h, r, z=False: "ok"
    WM.display_vendor_scan = lambda: "clear"; WM.display_vendor_is_nvidia = lambda: False
    power.task_installed = lambda: True
    cam.optional_present = lambda pkg: False; cam.hello_ir_names = lambda: []
    cam.enumerate_cameras = lambda *a, **k: []
    cam.camera_devices = lambda *a, **k: []
    if hasattr(cam, "list_cameras"): cam.list_cameras = lambda *a, **k: []
    W.ctk.CTkToplevel._deactivate_windows_window_header_manipulation = True

    fm = type("FM", (), {})()
    fm.state = "counting"; fm.paused = False; fm.re_off_paused = False
    fm.events = queue.Queue(); fm.framebox = FrameBox()
    fm.blockers = {"error": None, "display": [], "other": []}
    fm.identity = None; fm._identity_error = ""; fm._identity_building = False
    fm._identity_pending = None
    fm._identity_result = {"seq": 0, "kind": "", "ok": False, "reason": "",
                           "name": "", "count": 0, "detail": ""}
    fm.identity_shots = unknown_faces.UnknownShots(os.path.join(SCRATCH, "unknown"))

    def _kill():
        time.sleep(60); print("HARD KILL after 60 s (rc=3 contract)", flush=True); os._exit(3)

    threading.Thread(target=_kill, daemon=True).start()
    app = W.SettingsWindow(cfg, fm, queue.Queue())
    app._dying = True                  # halt the 90 ms UI pump (no mainloop)
    try:
        assert app.faces_btn is not None
        assert app.faces_btn.cget("text") == "faces (who is here)"
        app._faces_open(); dlg = app._faces_win; first = dlg; assert dlg is not None

        def pump(seconds=1.0):
            import tkinter as tk
            deadline = time.time() + seconds
            while time.time() < deadline:
                if not app.tk.dooneevent(tk._tkinter.DONT_WAIT): break

        def refresh():
            if dlg._after_id is not None: dlg.after_cancel(dlg._after_id); dlg._after_id = None
            dlg._refresh()

        pump(); app._faces_open()
        assert app._faces_win is first and dlg.winfo_exists()
        assert dlg.title() == "Faces - who is here"
        for attr in ("switch", "name_entry", "unknown_switch", "result_lbl", "status_lbl", "shots_host"):
            assert getattr(dlg, attr, None) is not None, attr
        print("pin 7a faces button + singleton dialog + title + controls OK")

        class _FakeStoreUI:
            def __init__(self): self.data = {"wife": 2, "bob": 1}
            def names(self): return sorted(self.data)
            def count(self, name): return self.data.get(name, 0)

        fake_ui = type("FakeUIIdent", (), {"store": _FakeStoreUI()})()
        fm.identity = fake_ui; refresh()
        assert [l.cget("text") for l in dlg._name_labels] == ["bob \u00b7 1 face", "wife \u00b7 2 faces"]
        assert dlg.status_lbl.cget("text") == _facesdata.status_line(False, False, "", True, True, 2)
        cfg["identity"]["enabled"] = True; refresh()
        assert dlg.status_lbl.cget("text") == _facesdata.status_line(True, False, "", True, True, 2)
        fm.identity = None; fm._identity_building = True; refresh()
        assert dlg.status_lbl.cget("text") == "starting face recognition (loading models)..."
        fm._identity_building = False; fm._identity_error = "no model"; refresh()
        assert dlg.status_lbl.cget("text") == "can't run: no model"
        fm._identity_error = ""; refresh()
        assert dlg.status_lbl.cget("text") == "starting face recognition..."
        fm.identity = fake_ui; cfg["camera"]["enabled"] = False; refresh()
        assert dlg.status_lbl.cget("text") == (
            "identity ready (2 enrolled) - camera detection is off, so faces are not "
            "seen or enrolled until you turn it on above.")
        cfg["camera"]["enabled"] = True; refresh()
        assert dlg.status_lbl.cget("text") == "identity ready (2 enrolled)"
        assert dlg.names_box.winfo_children() and _facesdata.NAMES_EMPTY not in collect_text(dlg.names_box)
        fm.identity = None; refresh()
        assert _facesdata.NAMES_EMPTY in collect_text(dlg.names_box)
        cfg["identity"]["enabled"] = False; cfg["identity"]["save_unknown"] = False; refresh()
        assert bool(dlg.switch.get()) is False and bool(dlg.unknown_switch.get()) is False
        assert _facesdata.UNKNOWN_NEED_ON in collect_text(dlg.shots_host.inner)
        cfg["identity"]["enabled"] = True; refresh()
        assert bool(dlg.switch.get()) is True
        assert _facesdata.UNKNOWN_NEED_SAVE in collect_text(dlg.shots_host.inner)
        cfg["identity"]["save_unknown"] = True; refresh()
        assert bool(dlg.unknown_switch.get()) is True
        assert _facesdata.UNKNOWN_EMPTY in collect_text(dlg.shots_host.inner)
        s = fm.identity_shots.add(FRAME, ROW, unit(0), 0.363); assert s is not None; sid = s["id"]
        refresh()
        assert dlg._shot_ids == [sid] and len(dlg._imgs) >= 1
        assert any(t.startswith("seen ") for t in collect_text(dlg.shots_host.inner))
        fm._identity_result = {"seq": 1, "kind": "enroll", "ok": True, "reason": "enrolled",
                               "name": "carol", "count": 1, "detail": ""}; refresh()
        assert dlg.result_lbl.cget("text") == "enrolled 'carol' (1 face(s))"
        fm._identity_pending = {"name": "carol", "deadline": time.monotonic() + 10}; refresh()
        assert dlg.result_lbl.cget("text") == _facesdata.PENDING_LINE
        fm._identity_pending = None; refresh()
        print("pin 7b names/status/shots/result rendering + empty states OK")

        while True:
            try: fm.events.get_nowait()
            except queue.Empty: break
        dlg.switch.select(); dlg._toggled()
        assert fm.events.get_nowait() == ("identity_enabled", True)
        dlg.switch.deselect(); dlg._toggled()
        assert fm.events.get_nowait() == ("identity_enabled", False)
        cfg["identity"]["enabled"] = True; refresh()
        dlg.name_entry.delete(0, "end"); dlg.name_entry.insert(0, "Wife"); dlg._enroll()
        assert fm.events.get_nowait() == ("preview", 2.0)
        assert fm.events.get_nowait() == ("identity_enroll", "Wife")
        dlg.name_entry.delete(0, "end"); dlg.name_entry.insert(0, "   ")
        before = fm.events.qsize(); dlg._enroll()
        assert fm.events.qsize() == before
        assert dlg.result_lbl.cget("text") == "enter a name first (up to 40 characters)"
        saved = []; real_save = app._save; app._save = lambda: saved.append(1)
        try:
            dlg.unknown_switch.deselect(); dlg._unknown_toggled()
            assert cfg["identity"]["save_unknown"] is False and saved
            dlg.unknown_switch.select(); dlg._unknown_toggled()
            assert cfg["identity"]["save_unknown"] is True
        finally: app._save = real_save
        print("pin 7c main toggle + enroll + unknown toggle verbs OK")

        fm.identity = fake_ui; refresh(); assert dlg._shot_ids == [sid]
        combo = dlg._shot_combos[sid]
        vals = list(combo.cget("values"))
        assert vals == [_facesdata.CHOOSE_PERSON, "bob", "wife"], vals
        assert all(isinstance(v, str) and "(" not in v and "," not in v
                   for v in vals), vals
        assert combo.get() == _facesdata.CHOOSE_PERSON
        dlg._shot_assign(sid, combo)
        assert dlg.result_lbl.cget("text") == _facesdata.PICKS_NONE
        assert fm.events.empty()
        combo.set("wife"); dlg._shot_assign(sid, combo)
        assert fm.events.get_nowait() == ("identity_shot_assign", {"id": sid, "name": "wife"})
        entry = dlg._shot_entries[sid]; entry.delete(0, "end"); entry.insert(0, "carol")
        dlg._shot_enroll(sid, entry)
        assert fm.events.get_nowait() == ("identity_shot_assign", {"id": sid, "name": "carol"})
        dlg._shot_delete_btns[sid].invoke()
        assert fm.events.get_nowait() == ("identity_shot_delete", sid)
        print("pin 7d shot assign/enroll/delete verbs OK")

        fm._identity_result = {"seq": 2, "kind": "enroll", "ok": True, "reason": "enrolled",
                               "name": "carol", "count": 1, "detail": ""}
        fake_ui.store.data["carol"] = 1; refresh()
        assert "carol \u00b7 1 face" in [l.cget("text") for l in dlg._name_labels]
        assert dlg.result_lbl.cget("text") == "enrolled 'carol' (1 face(s))"
        dlg._retire(); pump(2.0); assert not dlg.winfo_exists()
        app._faces_open(); assert app._faces_win is not dlg and app._faces_win.winfo_exists()
        app._faces_win._retire(); pump(2.0)
        print("pin 7e live enroll sync + retire/reopen fresh dialog OK")
    finally:
        try: app.destroy()
        except Exception: pass


def pin9_cli_raw_remove():
    from panelboss import cli
    removed = []
    real_fi = identity_module.FaceIdentity
    real_logdir = config.LOG_DIR
    real_wcfg = config.write_config
    real_migrate = config.migrate_once
    try:
        config.LOG_DIR = temp_dir()
        config.write_config = lambda c, path=None: None
        config.migrate_once = lambda *a, **kw: None
        identity_module.FaceIdentity = lambda *a, **kw: type(
            "R", (), {"names": lambda self: [],
                      "remove": lambda self, n: removed.append(n) or True})()
        assert cli.main(["identity", "--name", "__legacy", "--remove"]) == 0
        assert removed == ["__legacy"], removed
        assert cli.main(["identity", "--name", "   "]) == 1
        assert removed == ["__legacy"], removed
    finally:
        identity_module.FaceIdentity = real_fi
        config.LOG_DIR = real_logdir
        config.write_config = real_wcfg
        config.migrate_once = real_migrate
    print("pin 9 CLI raw --remove + blank-name enroll guard OK")


def pin10_state_raw_remove():
    WRITES = []; patch_state_world(WRITES)
    try:
        m, _ = make_mon()
        d = temp_dir()
        store = identity_module.IdentityStore(os.path.join(d, "raw.npz"))
        assert store.enroll("__legacy", unit(0))["name"] == "__legacy"
        m.identity = store; m.cfg["identity"]["enabled"] = True
        m._identity_remove("__legacy")
        r = m._identity_result
        assert (r["kind"], r["ok"], r["reason"], r["name"]) == (
            "remove", True, "removed", "__legacy"), r
        assert "__legacy" not in store.names()
    finally: unpatch_state_world()
    print("pin 10 legacy dirty gallery key raw remove OK")


def main():
    pin1(); pin2(); pin3(); pin3_orphan(); pin4()
    patch_state_world([])
    try: pin5_toggle(); pin5_enroll(); pin5_shots(); pin5_vote()
    finally: unpatch_state_world()
    pin6(); pin8(); pin9_cli_raw_remove(); pin10_state_raw_remove(); pin7()
    print("ALL FACES UI PINS GREEN", flush=True)
    os._exit(0)                       # Tk/cv2 non-daemon threads must not hold rc=3


if __name__ == "__main__": main()
