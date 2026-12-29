"""Presence identity pins 1..8 + CLI (offline; no Tk, hardware, live app).

Verifies [identity] normalization, cosine+margin matcher, atomic npz
gallery, synthetic identify() loop, v2 payload, push dedupe, real state
seams and sha256-pinned YuNet/SFace models when present.
"""
import hashlib, json, logging, math, os, queue, re, sys, tempfile
os.environ["PANELBOSS_CONFIG_DIR"] = tempfile.mkdtemp(prefix="panelboss_pi_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from panelboss import cli, config, dimmer, display, identity as identity_module
from panelboss import presence_push as pp, wakesnap, wm
from panelboss import camera as cam_mod
from panelboss.state import PresenceMonitor

log = logging.getLogger("presence_identity_test")


class _Grab(logging.Handler):
    lines = []
    def emit(self, record): self.lines.append(record.getMessage())


def capture(fn, name="identity"):
    h = _Grab(); h.lines = []; lg = logging.getLogger(name); lg.addHandler(h)
    try: fn(); return h.lines
    finally: lg.removeHandler(h)


def recorder():
    rec = []
    return rec, (lambda url, item, timeout: rec.append((url, item, timeout)) or 200)


def drain_vote(m):
    for op in (getattr(m, "_single_opener", None),
               getattr(getattr(m, "camera", None), "_opener", None)):
        if op is None: continue
        while True:
            with op.lock:
                th = [j.thread for j in list(op.inflight.values())
                      if j is not None and j.thread.is_alive()]
            if not th: break
            th[0].join(10)


def unit(tag):
    v = np.zeros(128, np.float32)
    v[tag] = 1.0
    return v


# 1) default-off config + normalization + clamps + junk warning
stock = config.DEFAULTS["identity"]
c1 = config.get_config(dir=tempfile.mkdtemp(prefix="panelboss_pi_"),
                       verbose=False)
assert c1["identity"] == {"enabled": False, "threshold": 0.363, "margin": 0.05, "save_unknown": False}
assert all(config.normalize_identity({"save_unknown": s})["save_unknown"] is True
           for s in ("1", "true", "yes", "on", " TRUE "))
assert all(config.normalize_identity({"save_unknown": s})["save_unknown"] is False
           for s in (0, 1, "no", "false", None, []))
assert config.normalize_identity({})["save_unknown"] is False
assert all(config.normalize_identity({"enabled": s})["enabled"] is True
           for s in ("1", "true", "yes", "on", " TRUE "))
assert all(config.normalize_identity({"enabled": s})["enabled"] is False
           for s in (0, 1, "no", "false", None, []))
assert config.normalize_identity({"threshold": 0.01})["threshold"] == 0.05
assert config.normalize_identity({"threshold": 0.99})["threshold"] == 0.95
assert config.normalize_identity({"margin": -1})["margin"] == 0.0
assert config.normalize_identity({"margin": 9})["margin"] == 0.5
lg = logging.getLogger(); h1 = _Grab(); h1.lines = []; lg.addHandler(h1)
try: junk = config.normalize_identity({"threshold": "junk", "margin": "junk"})
finally: lg.removeHandler(h1)
assert junk == stock
assert any("identity threshold" in l for l in h1.lines), h1.lines
assert any("identity margin" in l for l in h1.lines), h1.lines
assert config.normalize_identity(["junk"]) == stock
h1n = _Grab(); h1n.lines = []; lg.addHandler(h1n)
try:
    nan_v = config.normalize_identity({"threshold": float("nan")})
    nan_m = config.normalize_identity({"margin": float("nan")})
finally:
    lg.removeHandler(h1n)
assert nan_v == stock and nan_m == stock, (nan_v, nan_m)
assert any("identity threshold" in l and "nan" in l.lower()
           for l in h1n.lines), h1n.lines
assert any("identity margin" in l and "nan" in l.lower()
           for l in h1n.lines), h1n.lines
print("pin 1 default-off [identity] config + normalize OK")

# 2) cosine threshold + margin (unsure = no who) + fail-closed embeddings
d2 = tempfile.mkdtemp(prefix="panelboss_pi_")
s2 = identity_module.IdentityStore(os.path.join(d2, "id.npz"))
a, b = unit(0), unit(1)
s2.enroll("wife", a)
assert s2.match(a, 0.363, 0.05) == "wife"
assert s2.match(b, 0.363, 0.05) is None
s2.enroll("friend", b)
tie = (a + b) / np.linalg.norm(a + b)
assert s2.match(tie, 0.363, 0.05) is None
s2b = identity_module.IdentityStore(os.path.join(d2, "single.npz"))
s2b.enroll("wife", a)
assert s2b.match(a, 0.363, 0.05) == "wife"
assert s2.match(np.zeros(128, np.float32), 0.363, 0.05) is None
assert s2.match(np.full(128, np.nan, np.float32), 0.363, 0.05) is None
assert s2.match(a, 0.363, 0.05) == "wife"
print("pin 2 cosine matcher + margin + fail-closed OK")

# 3) npz round-trip + no images + failed save sweeps tmp
d3 = tempfile.mkdtemp(prefix="panelboss_pi_")
db3 = os.path.join(d3, identity_module.DB_NAME)
s3 = identity_module.IdentityStore(db3)
s3.enroll("wife", a); s3.enroll("friend", b)
s3b = identity_module.IdentityStore(db3)
assert s3b.names() == ["friend", "wife"]
assert np.array_equal(s3b.stored["wife"].reshape(-1), a)
assert np.array_equal(s3b.stored["friend"].reshape(-1), b)
with np.load(db3, allow_pickle=True) as loaded:
    assert sorted(loaded.files) == ["__q__friend", "__q__wife", "__version__", "friend", "wife"]
    assert int(loaded["__version__"]) == identity_module.STORE_VERSION == 3
    assert loaded["wife"].shape == (1, 128) and loaded["wife"].dtype == np.float32
    assert loaded["friend"].shape == (1, 128) and loaded["friend"].dtype == np.float32
    for n in ("wife", "friend"):
        q = loaded["__q__" + n]
        assert q.shape == (1,) and q.dtype == np.float32 and float(q[0]) == 0.0
s3b.remove("friend")
assert identity_module.IdentityStore(db3).names() == ["wife"]
_orig_savez = np.savez
try:
    np.savez = lambda *args, **kw: (_ for _ in ()).throw(RuntimeError("boom"))
    try:
        s3b.enroll("x", a)
        assert False, "failed save did not raise"
    except RuntimeError:
        pass
    assert not [f for f in os.listdir(d3) if ".tmp." in f], os.listdir(d3)
finally:
    np.savez = _orig_savez
print("pin 3 store round-trip + atomic tmp sweep OK")

# 4) identify() synthetic harness (no face models needed)
class _FakeStore:
    def __init__(self, tags): self.tags = tags
    def match(self, embed, threshold, margin):
        tag = int(round(float(np.asarray(embed, np.float32).reshape(-1)[14])))
        return self.tags.get(tag)


def _row(tag):
    r = np.zeros(15, np.float32); r[14] = tag
    return r


fi4 = identity_module.FaceIdentity.__new__(identity_module.FaceIdentity)
fi4.threshold = 0.363; fi4.margin = 0.05
fi4.detect_faces = lambda frame: (np.asarray(frame[0], np.float32).reshape(-1, 15)
                                  if len(frame[0]) else
                                  np.zeros((0, 15), np.float32))
fi4.embed_face = lambda frame, row: np.asarray(row, np.float32)
fi4.assess_face = lambda frame, row: (
    {"ok": False, "min_side": 10.0, "sharpness": 0.01, "quality": 0.001}
    if int(round(float(np.asarray(row, np.float32).reshape(-1)[14]))) == 7
    else {"ok": True, "min_side": 100.0, "sharpness": 0.05, "quality": 0.05})
fi4.store = _FakeStore({1: "wife", 2: "friend", 3: "wife"})
assert fi4.identify(([_row(3), _row(1), _row(2)],)) == ["friend", "wife"]
fi4.store = _FakeStore({1: "wife"})
assert fi4.identify(([_row(9)],)) == []
fi4.store = _FakeStore({1: None})
assert fi4.identify(([_row(1)],)) == []
fi4.store = _FakeStore({7: "wife"})
assert fi4.identify(([_row(7)],)) == []                 # below-gate row blocked
assert fi4.identify(([],)) == []
print("pin 4 synthetic identify() sorted set + unknown/tie/empty + below-gate OK")

# 5) v2 payload: exact seven keys, always-present who
keys5 = ["reason", "score", "source", "state", "ts", "version", "who"]
p0 = pp.build_payload("present", "camera", None, now=1700000000.0)
assert sorted(p0) == keys5 and p0["version"] == 2 and p0["who"] == []
assert pp.build_payload("present", "camera", 0.9, who=["wife"])["who"] == ["wife"]
pid = pp.build_payload("present", "identity", 0.9, who=["friend", "wife"])
assert pid["state"] == "present" and pid["reason"] == "identity"
assert pid["who"] == ["friend", "wife"]
rec5b = []
p5b = pp.PresencePush({"presence_push": {"enabled": True}},
                      poster=lambda u, i, t: rec5b.append(i) or 200)
p5b.emit("away", "camera", None, who=["wife"]); p5b.drain()
assert rec5b[-1]["state"] == "away" and rec5b[-1]["who"] == []
json.dumps(pid)
print("pin 5 payload v2 seven keys + who carry OK")

# 6) push dedupe, identity reason, away reset, heartbeat who
rec6, cb6 = recorder()
cfg6 = {"presence_push": {"enabled": True, "url": pp.DEFAULT_URL}}
p6 = pp.PresencePush(cfg6, poster=cb6, monotonic=lambda: 100.0,
                     wall_clock=lambda: 1000.0)
p6.emit("present", "identity", None, who=["wife"]); p6.drain()
p6.emit("present", "identity", None, who=["Wife"]); p6.drain()
assert len(rec6) == 1 and rec6[0][1]["who"] == ["wife"], rec6
p6.emit("present", "identity", None, who=["wife", "friend"]); p6.drain()
assert len(rec6) == 2 and rec6[-1][1]["reason"] == "identity"
assert rec6[-1][1]["state"] == "present"
assert rec6[-1][1]["who"] == ["friend", "wife"], rec6
p6.emit("away", "camera", None); p6.drain()
assert rec6[-1][1]["state"] == "away" and rec6[-1][1]["who"] == []
assert p6._last_who == []
w6 = capture(lambda: p6.emit("away", "identity", None, who=["wife"]),
             name="presence_push")
assert len(w6) == 1 and p6.queue.empty() and len(rec6) == 3, (w6, rec6)
p6.emit("present", "camera", 0.9, who=["wife"]); p6.drain()
assert rec6[-1][1]["reason"] == "camera" and rec6[-1][1]["who"] == ["wife"]
p6.heartbeat(); p6.drain()
assert rec6[-1][1]["reason"] == "heartbeat" and rec6[-1][1]["who"] == ["wife"]
p6.emit("present", "camera", 0.9, who=["wife"]); p6.drain()
assert len(rec6) == 5, rec6
print("pin 6 identity dedupe + away reset + heartbeat who OK")

# 7) real state-machine identity wiring (fake identity, no timing change)
class _FakeCam:
    def __init__(self, index=0, **kw): self.index = index
    def warm_up(self, frames=None): return 1
    def read(self, timeout=3, screen=None): return np.full((8, 8, 3), 128, np.uint8)
    def release(self): pass
    def is_open(self): return True


class _Somebody:
    def detect(self, frame): return [[0, 0, 8, 8]], np.array([0.9])


class _FakeIdentity:
    def __init__(self, who): self.who = who
    def identify(self, frame): return list(self.who)


_real = (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
         display.set_hold, display.foreground_is_fullscreen, display.watch,
         wm.monitors, wm.session_is_remote, wakesnap.wake, wakesnap.remember)
_real_fns = (config.write_config,)
try:
    cam_mod.Camera = _FakeCam
    config.write_config = lambda c, path=None: None
    display.wake = lambda *a, **k: None
    display.turn_off = lambda *a, **k: None
    display.set_hold = lambda *a, **k: None
    display.foreground_is_fullscreen = lambda: False
    display.watch = lambda *a, **k: None
    wm.monitors = lambda: []
    wm.session_is_remote = lambda: False
    wakesnap.wake = lambda *a, **k: None
    wakesnap.remember = lambda *a, **k: None
    import panelboss.hider as _hider, panelboss.jog as _jog
    _hider.boot = _hider.teardown = _jog.teardown = dimmer.teardown = lambda: None

    def make_mon(fake_identity):
        d = tempfile.mkdtemp(prefix="panelboss_pi_")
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
        rec, cb = recorder()
        m.presence.poster = cb
        m.presence._next_beat = math.inf
        m._release_camera = m._hold_camera = m._drain_tray = lambda: None
        m.identity = fake_identity
        return m, rec

    def take(m, rec):
        m.presence.drain()
        out = [item for _, item, _ in rec]
        rec.clear()
        return out

    fi = _FakeIdentity(["wife"])
    m7, rec7 = make_mon(fi)
    assert m7._identity_who == []
    m7.state = "off"; m7.next_poll = 200.0; t = 210.0
    for _ in range(4 * m7.cfg["inference"]["min_hits"] + 4):
        m7._off_phase(t, idle=30.0); drain_vote(m7)
        if m7.state != "off": break
        t += 1.0
    assert m7.state == "counting"
    out = take(m7, rec7)
    assert len(out) == 1 and out[0]["state"] == "present"
    assert out[0]["reason"] == "camera" and out[0]["who"] == ["wife"], out
    m7._grab = lambda: (np.full((8, 8, 3), 128, np.uint8), True)
    m7.hits = m7.cfg["inference"]["min_hits"] - 1
    pres7, score7 = m7._poll()
    m7._schedule_on_poll(300.0, pres7, score7)
    assert take(m7, rec7) == []
    fi.who = []
    pres7, score7 = m7._poll()
    m7._schedule_on_poll(301.0, pres7, score7)
    out = take(m7, rec7)
    assert len(out) == 1 and out[0]["reason"] == "identity"
    assert out[0]["state"] == "present" and out[0]["who"] == [], out
    fi.who = ["wife"]
    pres7, score7 = m7._poll()
    m7._schedule_on_poll(302.0, pres7, score7)
    out = take(m7, rec7)
    assert len(out) == 1 and out[0]["reason"] == "identity"
    assert out[0]["who"] == ["wife"], out
    m7._screens_off_reason(303.0, "camera")
    out = take(m7, rec7)
    assert out and out[-1]["state"] == "away" and out[-1]["who"] == []
    assert m7._identity_who == []
    m7._off_phase(304.0, idle=0.2)
    out = take(m7, rec7)
    assert out and out[-1]["state"] == "present"
    assert out[-1]["reason"] == "input" and out[-1]["who"] == [], out

    m7b, rec7b = make_mon(None)
    assert m7b.identity is None
    m7b.state = "off"; m7b.next_poll = 200.0; t = 210.0
    for _ in range(4 * m7b.cfg["inference"]["min_hits"] + 4):
        m7b._off_phase(t, idle=30.0); drain_vote(m7b)
        if m7b.state != "off": break
        t += 1.0
    assert m7b.state == "counting"
    out = take(m7b, rec7b)
    assert len(out) == 1 and out[0]["reason"] == "camera"
    assert out[0]["who"] == [] and m7b._identity_who == [], out
    m7b.hits = m7b.cfg["inference"]["min_hits"] - 1
    m7b._schedule_on_poll(301.0, True, 0.9)
    assert take(m7b, rec7b) == []
    m7b.state = "off"; m7b._presence_startup()
    assert take(m7b, rec7b)[0]["who"] == []
finally:
    (cam_mod.Camera, config.write_config, display.wake, display.turn_off,
     display.set_hold, display.foreground_is_fullscreen, display.watch,
     wm.monitors, wm.session_is_remote, wakesnap.wake,
     wakesnap.remember) = _real
print("pin 7 state identity wiring + away/input + None-fail-open OK")

# 8) model hash pins, real-model construction smoke (if models exist), CLI
sha = identity_module.MODEL_SHA256
assert all(re.fullmatch(r"[0-9a-f]{64}", sha[k]) for k in
           (identity_module.MODEL_DETECT, identity_module.MODEL_RECOG))
import cv2
assert hasattr(cv2, "FaceDetectorYN") and hasattr(cv2, "FaceRecognizerSF")
repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
mroot = os.path.join(repo, "models")
det_path = os.path.join(mroot, identity_module.MODEL_DETECT)
rec_path = os.path.join(mroot, identity_module.MODEL_RECOG)
if os.path.isfile(det_path) and os.path.isfile(rec_path):
    assert identity_module._sha256(det_path) == sha[identity_module.MODEL_DETECT]
    assert identity_module._sha256(rec_path) == sha[identity_module.MODEL_RECOG]
    store8 = identity_module.IdentityStore(
        os.path.join(tempfile.mkdtemp(prefix="panelboss_pi_"),
                     identity_module.DB_NAME))
    fi8 = identity_module.FaceIdentity(config.DEFAULTS["identity"],
                                       models_root=mroot, store=store8)
    assert fi8.identify(np.zeros((120, 160, 3), np.uint8)) == []
    print("informational: sha256-pinned models verified and loaded")
else:
    print("informational: model files absent from <repo>/models")

# CLI pin: error path + --remove parsing through argparse
import panelboss.identity as _cli_identity
_real_fi = _cli_identity.FaceIdentity
_real_logdir = config.LOG_DIR
_real_wcfg = config.write_config
_real_migrate = config.migrate_once
try:
    config.LOG_DIR = tempfile.mkdtemp(prefix="panelboss_pi_")
    config.write_config = lambda c, path=None: None
    config.migrate_once = lambda *a, **kw: None

    class _Broken:
        def __init__(self, *a, **kw): raise RuntimeError("missing models")

    _cli_identity.FaceIdentity = _Broken
    assert cli.main(["identity"]) == 1
    _cli_identity.FaceIdentity = lambda *a, **kw: type(
        "R", (), {"names": lambda self: [], "remove": lambda self, n: None})()
    assert cli.main(["identity"]) == 0
    assert cli.main(["identity", "--name", "wife", "--remove"]) == 0
finally:
    _cli_identity.FaceIdentity = _real_fi
    config.LOG_DIR = _real_logdir
    config.write_config = _real_wcfg
    config.migrate_once = _real_migrate
print("pin 8 model pins + real-model smoke + CLI identity command OK")
print("ALL PRESENCE IDENTITY PINS GREEN")
