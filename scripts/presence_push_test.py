"""Opt-in presence push pins 1..20 (offline; no Tk, hardware, live app).
Scaffold idiom reused from scripts/unknown_state_test.py; pin 2 uses a
loopback test fixture HTTP server only, never the app listening.
"""
import datetime, http.server, json, logging, math, os, queue, re, sys
import tempfile, threading, time, types
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from panelboss import camera as cam_mod, config, dimmer, display
from panelboss import inputtruth as _it, presence_push as pp
from panelboss import wakesnap, wm
from panelboss.state import PresenceMonitor
from panelboss.state._phase import BLINDED_AWAY_SEC

_dim = dimmer
_real_camera = cam_mod.Camera

class _FakeCam:
    def __init__(self, index=0, warmup=4, width=1280, height=720, **kw): self.index = index
    def warm_up(self, frames=None): return 1
    def read(self, timeout=3, screen=None): return np.full((8, 8, 3), 128, np.uint8)
    def release(self): pass
    def is_open(self): return True

class _Somebody:
    def detect(self, frame): return [[0, 0, 8, 8]], np.array([0.9])

class _Grab(logging.Handler):
    lines = []
    def emit(self, record): self.lines.append(record.getMessage())

class _GrabRec(logging.Handler):
    lines = []
    def emit(self, record):
        self.lines.append((record.levelname, record.getMessage()))

def capture(fn, name="presence_push"):
    h = _Grab(); h.lines = []; lg = logging.getLogger(name); lg.addHandler(h)
    try: fn(); return h.lines
    finally: lg.removeHandler(h)

def capture_rec(fn, name="presence_push"):
    h = _GrabRec(); h.lines = []; lg = logging.getLogger(name); lg.addHandler(h)
    try: fn(); return h.lines
    finally: lg.removeHandler(h)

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

def scratch_cfg(camera_toml=""):
    d = tempfile.mkdtemp(prefix="panelboss_pp_")
    with open(os.path.join(d, "config.toml"), "w", encoding="utf8") as fh:
        fh.write("[camera]\nenabled = true\n" + camera_toml)
    c = config.get_config(dir=d, verbose=False)
    c["power"]["skip_camera_when_blocked"] = False
    c["power"]["assistant_task"] = False
    c["power"]["restore_windows"] = False
    return c

logging.basicConfig(level=logging.INFO)
cfg = config.get_config(verbose=False)
_scratch = os.path.join(os.environ.get("TEMP", "."), "panelboss_pp_test_config.toml")
try: os.remove(_scratch)
except OSError: pass
config.write_config = (lambda c, path=None, _w=config.write_config: _w(c, _scratch))
cfg["power"]["assistant_task"] = False
cfg["power"]["skip_camera_when_blocked"] = False
cfg["recovery"]["wake_policy"] = "off"
cfg["recovery"]["leave_on_grace_sec"] = 0
cfg["inference"]["confidence"] = 0.45
cfg["away"]["mode"] = "off"
cfg["presence_push"]["enabled"] = False
sent = []
display.wake = lambda *a, **k: sent.append("wake")
display.turn_off = lambda *a, **k: sent.append("off")
display.set_hold = lambda *a, **k: None
display.foreground_is_fullscreen = lambda: False
display.watch = lambda *a, **k: None
wm.monitors = lambda: []
wm.session_is_remote = lambda: False
wakesnap.wake = lambda *a, **k: None
import panelboss.hider as _hider, panelboss.jog as _jog
_hider.boot = _hider.teardown = _jog.teardown = dimmer.teardown = lambda: None

def armed_cfg():
    c = scratch_cfg(); c["presence_push"]["enabled"] = True; return c

def recorder():
    rec = []
    return rec, (lambda url, item, timeout: rec.append((url, item, timeout)) or 200)

def mon(poster=None, detector=None):
    rec, cb = recorder()
    m = PresenceMonitor(armed_cfg(), detector=detector)
    m.presence.poster = poster or cb
    m.presence._next_beat = math.inf   # no daemon/beat noise in edge pins
    m._release_camera = m._hold_camera = m._drain_tray = lambda: None
    return m, rec, cb

def take(m, rec):
    m.presence.drain(); out = list(rec); rec.clear(); return out

def _edge_expect(m, rec, state, reason, score=None):
    out = take(m, rec)
    assert out and out[-1][1]["state"] == state, (state, reason, out)
    assert out[-1][1]["reason"] == reason, (state, reason, out)
    assert out[-1][1]["score"] == score, (state, reason, out)

# 1) default-off: stock config and zero POSTs
c1 = config.get_config(dir=tempfile.mkdtemp(prefix="panelboss_pp_"), verbose=False)
assert c1["presence_push"] == {"enabled": False, "url": pp.DEFAULT_URL}
rec1, cb1 = recorder()
p1 = pp.PresencePush(c1, poster=cb1, monotonic=lambda: 100.0, wall_clock=lambda: 1000.0)
p1.emit("present", "startup", None)
for s, r in (("away", "camera"), ("present", "camera"),
             ("away", "blind_fallback"), ("present", "input")): p1.emit(s, r, 0.9 if r == "camera" else None)
p1._next_beat = 100.0; p1.tick(); p1.drain()
assert not rec1, rec1
print("pin 1 default-off OK: stock cfg and zero POSTs")

# 2) exact payload shape, UTC Z stamp, JSON, real POST (loopback fixture)
_seen = []
class _Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        _seen.append({"method": self.command, "path": self.path,
                      "headers": dict(self.headers),
                      "body": self.rfile.read(int(self.headers.get("Content-Length", 0)))})
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
th = threading.Thread(target=srv.serve_forever, daemon=True); th.start()
try:
    # v2 contract (ledger 2996 / wave presence-identity-041): the seventh
    # "who" key is always present; who defaults to [].
    payload = pp.build_payload("present", "camera", 0.87, now=1700000000.0)
    assert sorted(payload) == ["reason", "score", "source", "state", "ts", "version", "who"], payload
    assert payload["version"] == 2 and payload["source"] == "panelboss"
    assert payload["state"] == "present" and payload["score"] == 0.87
    assert payload["who"] == []
    assert pp.build_payload("present", "identity", 0.87, who=["wife"])["who"] == ["wife"]
    assert payload["ts"].endswith("Z")
    dt = datetime.datetime.fromisoformat(payload["ts"].replace("Z", "+00:00"))
    assert dt.tzinfo is not None and dt.utcoffset() == datetime.timedelta(0)
    json.dumps(payload)
    url2 = "http://127.0.0.1:%d/presence" % srv.server_port
    assert pp.post(url2, payload, 1.8) == 200
    assert len(_seen) == 1 and _seen[0]["method"] == "POST"
    assert _seen[0]["path"] == "/presence"
    assert _seen[0]["headers"]["Content-Type"] == "application/json"
    assert json.loads(_seen[0]["body"]) == payload
finally:
    srv.shutdown(); srv.server_close(); th.join(2)
print("pin 2 payload shape + POST headers OK (local stub HTTP server)")

# 3) every reason enum value built; unknown state/reason refused
rec3, cb3 = recorder(); p3 = pp.PresencePush(armed_cfg(), poster=cb3)
assert len(pp.ALL_REASONS) == 8 and "identity" in pp.ALL_REASONS
for r in pp.ALL_REASONS:
    pl = pp.build_payload("away", r, None, now=1700000000.0)
    assert pl["reason"] == r and pl["score"] is None
w = capture(lambda: (p3.emit("bogus", "camera"), p3.emit("present", "bogus")))
assert len(w) == 2 and p3.queue.empty() and not rec3
print("pin 3 all 8 reasons + invalid refusal OK")

# 4) config normalization + whole custom URL
stock = config.DEFAULTS["presence_push"]
lg = logging.getLogger(); h4 = _Grab(); h4.lines = []; lg.addHandler(h4)
try: bad = config.normalize_presence_push({"enabled": "YES", "url": "ftp://bad"})
finally: lg.removeHandler(h4)
assert bad == {"enabled": True, "url": stock["url"]}
assert any("presence_push" in l and "ftp://bad" in l for l in h4.lines), h4.lines
assert all(config.normalize_presence_push({"enabled": s})["enabled"] is True
           for s in ("1", "true", "yes", "on", " TRUE "))
assert all(config.normalize_presence_push({"enabled": s})["enabled"] is False
           for s in (0, 1, "no", "false", None, []))
assert config.normalize_presence_push(["junk"]) == stock
custom = "http://127.0.0.1:9999/x"; rec4, cb4 = recorder()
p4 = pp.PresencePush({"presence_push": {"enabled": True, "url": custom}}, poster=cb4)
p4.emit("away", "camera"); p4.drain(); assert rec4[0][0] == custom, rec4
print("pin 4 config normalize + whole URL OK")

# 5) edge dedupe; startup/heartbeat exempt
rec5, cb5 = recorder()
p5 = pp.PresencePush(armed_cfg(), poster=cb5, monotonic=lambda: 100.0, wall_clock=lambda: 1000.0)
p5.emit("away", "camera"); p5.emit("away", "blind_fallback")
p5.emit("away", "startup"); p5.emit("away", "heartbeat"); p5.drain()
assert [x[1]["reason"] for x in rec5] == ["camera", "startup", "heartbeat"]
print("pin 5 edge dedupe OK")

# 6) heartbeat fake clock, score carry, pause liveness (R5)
rec6, cb6 = recorder(); clock6 = [100.0]
p6 = pp.PresencePush(armed_cfg(), poster=cb6, monotonic=lambda: clock6[0], wall_clock=lambda: 1000.0)
p6.emit("present", "startup", None); assert rec6 == []
p6.tick(); clock6[0] = 159.0; p6.tick(); assert len(rec6) == 1
p6.emit("away", "camera"); p6.tick()
p6.emit("present", "camera", 0.93); p6.tick()
assert len(rec6) == 3 and rec6[2][1]["reason"] == "camera"
clock6[0] = 160.0; p6.tick()
assert len(rec6) == 4 and rec6[3][1]["reason"] == "heartbeat"
assert rec6[3][1]["state"] == "present" and rec6[3][1]["score"] == 0.93
clock6[0] = 220.0; p6.tick(); assert len(rec6) == 5 and rec6[4][1]["reason"] == "heartbeat"
m6, rec6m, _ = mon(); m6.paused = True
m6.presence.emit("present", "startup", None); m6.presence.drain(); rec6m.clear()
m6.presence._next_beat = clock6[0]; m6.presence.heartbeat(); m6.presence.drain()
assert len(rec6m) == 1 and rec6m[0][1]["state"] == "present"
p6.emit("away", "camera"); p6.emit("present", "input")
clock6[0] = 280.0; p6.tick()
assert p6.queue.queue[-1]["reason"] == "heartbeat" and p6.queue.queue[-1]["score"] is None
print("pin 6 heartbeat timing + score + pause liveness OK")

# 7) refused connection: per-attempt warnings, fast tick, daemon stop
def _boom(url, item, timeout): raise ConnectionRefusedError("refused")
rec7 = []
p7 = pp.PresencePush(armed_cfg(), poster=_boom, monotonic=lambda: 100.0, wall_clock=lambda: 1000.0)
w7 = capture(lambda: (p7.emit("away", "camera"), p7.emit("present", "input"),
                      p7.heartbeat(), p7.drain()))
assert len(w7) == 7, w7
assert all("presence push failed" in l and "ConnectionRefusedError" in l for l in w7), w7
assert sum(1 for l in w7 if "attempt=1/3" in l) == 2, w7
assert sum(1 for l in w7 if "attempt=2/3" in l) == 2, w7
assert sum(1 for l in w7 if "attempt=3/3" in l) == 2, w7
assert sum(1 for l in w7 if "attempt=1/1" in l) == 1, w7
assert all(" (dropped)" in l for l in w7 if "attempt=3/3" in l), w7
t0 = time.perf_counter(); p7.tick(); assert time.perf_counter() - t0 < 0.2
p7.poster = lambda u, i, t: 200; p7.emit("away", "camera"); p7.drain()
p7.poster = _boom; p7.emit("present", "input")
w7b = capture(p7.drain)
assert len(w7b) == 3 and all("presence push failed" in l for l in w7b), w7b
p7.poster = _boom; p7.heartbeat_sec = 0.05; p7._next_beat = 0.0
p7.start(); time.sleep(0.2); p7.stop(); assert not p7._thread.is_alive()
print("pin 7 refused connection + per-attempt warnings OK")

# 8) non-200 retries + 200 success + timeout 1.8
rec8 = []
p8 = pp.PresencePush(armed_cfg(), poster=lambda u, i, t: (rec8.append((u, i, t)) or 500))
p8.emit("away", "camera"); w8 = capture(p8.drain)
assert len(rec8) == 3 and len(w8) == 3, (rec8, w8)
assert all("500" in l and "presence push failed" in l for l in w8), w8
assert "attempt=1/3" in w8[0] and "attempt=2/3" in w8[1] and "attempt=3/3" in w8[2], w8
assert " (dropped)" in w8[-1], w8[-1]
p8.poster = lambda u, i, t: (rec8.append((u, i, t)) or 200)
p8.emit("present", "input"); w8b = capture(p8.drain)
assert len(w8b) == 1 and "presence push sent" in w8b[0] and "attempt=1/3 result=200" in w8b[0], w8b
assert 1.5 < rec8[-1][2] < 2.0
print("pin 8 non-200 retries + 200 success + timeout OK")

# 9) bounded queue drop-oldest and one warning per full episode
wall9 = [999.0]; rec9, cb9 = recorder()
p9 = pp.PresencePush(armed_cfg(), poster=cb9, monotonic=lambda: 100.0,
                     wall_clock=lambda: (wall9.__setitem__(0, wall9[0] + 1.0) or wall9[0]), queue_max=4)
w9 = capture(lambda: [p9.emit("present" if i % 2 == 0 else "away", "camera") for i in range(10)])
assert p9.queue.qsize() == 4
queued = list(p9.queue.queue)
assert queued[0]["ts"] != pp.build_payload("present", "camera", None, 1000.0)["ts"], "oldest was not dropped"
assert len(w9) == 1 and "queue full" in w9[0]
p9.drain(); assert p9.queue.empty() and len(rec9) == 4
print("pin 9 queue bound + drop-oldest OK")

# 10) emit never calls poster or blocks
rec10, cb10 = recorder(); p10 = pp.PresencePush(armed_cfg(), poster=cb10, wall_clock=lambda: 1000.0)
t0 = time.perf_counter(); p10.emit("away", "camera")
assert time.perf_counter() - t0 < 0.05 and rec10 == []
p10.drain(); assert len(rec10) == 1
print("pin 10 emit non-blocking / poster deferred OK")

# 11) real daemon thread start/stop
rec11, cb11 = recorder(); p11 = pp.PresencePush(armed_cfg(), poster=cb11, heartbeat_sec=0.05)
p11.emit("away", "camera"); p11.start()
deadline = time.monotonic() + 1.5
while time.monotonic() < deadline and len(rec11) < 3: time.sleep(0.01)
assert len(rec11) >= 3 and rec11[0][1]["reason"] == "camera", rec11
assert sum(1 for _, x, _ in rec11 if x["reason"] == "heartbeat") >= 2
p11.stop(); assert not p11._thread.is_alive()
print("pin 11 real sender thread OK")

# 12) startup snapshot (unknown -> present, off -> away, run() hook)
rec12 = []
m12, rec12, _ = mon(poster=(lambda u, i, t: rec12.append(i) or 200))
assert m12.state == "unknown"
m12._presence_startup(); m12.presence.drain()
assert rec12[-1]["state"] == "present" and rec12[-1]["reason"] == "startup"
assert rec12[-1]["score"] is None
m12.presence.stop()
m12b, rec12b, _ = mon(poster=(lambda u, i, t: rec12b.append(i) or 200))
m12b.state = "off"; m12b._presence_startup(); m12b.presence.drain()
assert rec12b[-1]["state"] == "away" and rec12b[-1]["reason"] == "startup"
m12c, rec12c, _ = mon(poster=(lambda u, i, t: rec12c.append(i) or 200))
m12c.state = "off"; m12c.quit = True; m12c.run()
assert rec12c and rec12c[-1]["state"] == "away" and rec12c[-1]["reason"] == "startup"
print("pin 12 startup snapshot + run() hook OK")

# 13) real state-machine edges (every required reason/caller path)
m, rec, _ = mon(); m._notice_screens(200.0, 0.0)
_edge_expect(m, rec, "away", "external_dark")
m._notice_screens(201.0, 1.0); _edge_expect(m, rec, "present", "input")
m, rec, _ = mon(); m._poll = lambda: (False, 0.1); m._on_phase(100.0, idle=90.0)
for t in range(101, 166):
    m._on_phase(float(t), idle=90.0)
    if m.state == "off": break
assert m.state == "off"; _edge_expect(m, rec, "away", "camera")
_real_pump, _real_stock = _it.idle_seconds, display.idle_seconds
try:
    m, rec, _ = mon(); m._poll = lambda: (None, None)
    _it.idle_seconds = lambda: 310.0; display.idle_seconds = lambda: 5.0; _dim._PUMP_ON = True
    for t in range(100, 411):
        m._on_phase(float(t), idle=90.0)
        if m.state == "off": break
    assert m.state == "off"; _edge_expect(m, rec, "away", "blind_fallback")
finally:
    _it.idle_seconds, display.idle_seconds = _real_pump, _real_stock; _dim._PUMP_ON = None
cam_mod.Camera = _FakeCam
try:
    m, rec, _ = mon(detector=_Somebody()); m.state = "off"; m.next_poll = 200.0; t = 210.0
    for _ in range(4 * m.cfg["inference"]["min_hits"] + 4):
        m._off_phase(t, idle=30.0); drain_vote(m)
        if m.state != "off": break
        t += 1.0
    assert m.state == "counting"; out = take(m, rec)
    assert len(out) == 1 and out[0][1]["state"] == "present"
    assert out[0][1]["reason"] == "camera" and out[0][1]["score"] == 0.9
finally: cam_mod.Camera = _real_camera
m, rec, _ = mon(); m.state = "off"; m._off_phase(200.0, idle=0.2)
_edge_expect(m, rec, "present", "input")
_watcher = types.SimpleNamespace(queue=queue.Queue()); display.watcher = _watcher
try:
    m, rec, _ = mon(); m.state = "off"
    _watcher.queue.put(("away_lift", "test", 200.0)); m._drain_display(200.0)
    _edge_expect(m, rec, "present", "input")
    m, rec, _ = mon(); m.state = "off"; m.away_status = {"0": True}
    _watcher.queue.put(("session_unlock", "", 200.0)); m._drain_display(200.0)
    _edge_expect(m, rec, "present", "session_unlock")
finally: display.watcher = None
m, rec, _ = mon(); m.state = "unknown"; m._force_on(200.0, "test")
_edge_expect(m, rec, "present", "input")
m, rec, _ = mon(); m.state = "unknown"
m._force_on(200.0, "test", wake_reason="camera", score=0.9)
_edge_expect(m, rec, "present", "camera", 0.9)
m._force_on(201.0, "again", wake_reason="camera", score=0.9)
assert take(m, rec) == []
print("pin 13 all state-machine edges through real paths OK")

# 14) paused / snoozed: no tick payloads, no state change (R5 heartbeat tested in pin 6)
_real_idle = display.get_idle_time
try:
    display.get_idle_time = lambda: 90.0
    m, rec, _ = mon(); m.state = "active"; m.paused = True
    for t in range(100, 110): m._tick()
    assert m.state == "active" and take(m, rec) == []
    m.paused = False; m.snooze_until = time.monotonic() + 999.0
    for t in range(110, 120): m._tick()
    assert m.state == "active" and take(m, rec) == []
    # QA finding 1: display-drain seams while paused/snoozed push nothing
    _watcher14 = types.SimpleNamespace(queue=queue.Queue())
    display.watcher = _watcher14
    try:
        for is_paused, until in ((True, 0.0),
                                 (False, time.monotonic() + 999.0)):
            m2, rec2, _ = mon()
            m2.paused = is_paused; m2.snooze_until = until
            m2.state = "active"
            m2._notice_screens(200.0, 0.0)   # away/external_dark attempt
            m2._notice_screens(201.0, 1.0)   # present/input attempt
            m2.state = "off"; m2.away_status = {"0": True}
            _watcher14.queue.put(("away_lift", "test", 202.0))
            _watcher14.queue.put(("session_unlock", "", 203.0))
            m2._drain_display(203.0)
            m2.presence.drain()
            assert rec2 == [] and m2.presence.queue.empty(), (is_paused, rec2)
    finally: display.watcher = None
finally: display.get_idle_time = _real_idle
print("pin 14 paused/snoozed inert OK (ticks + display-drain seams)")

# 15) toggle read live in shared cfg dict at send time
rec15, cb15 = recorder(); c15 = armed_cfg(); c15["presence_push"]["enabled"] = False
p15 = pp.PresencePush(c15, poster=cb15)
p15.emit("present", "startup", None); assert p15.queue.empty()
c15["presence_push"]["enabled"] = True
p15.emit("away", "camera"); p15.drain()
assert len(rec15) == 1 and rec15[0][1]["state"] == "away"
c15["presence_push"]["enabled"] = False
p15.emit("present", "input"); p15.heartbeat(); p15.drain()
assert len(rec15) == 1 and p15.queue.empty()
print("pin 15 live enable/disable of shared cfg OK")

# 16) edge retry succeeds on attempt 2/3 with same payload object and ts
rec16, clock16 = [], [100.0]
def _poster16(url, item, timeout):
    rec16.append((url, item, timeout))
    return 200 if len(rec16) == 2 else 500
p16 = pp.PresencePush(armed_cfg(), poster=_poster16,
                      monotonic=lambda: clock16[0], wall_clock=lambda: 1000.0)
w16 = capture_rec(lambda: p16.emit("present", "camera", 0.9))
assert w16 == [] and rec16 == []
w16 = capture_rec(p16.tick)
assert len(rec16) == 1 and p16._retry is not None
assert p16._retry["attempt"] == 1 and abs(p16._retry["next_at"] - 100.3) < 1e-9
assert w16[0][0] == "WARNING" and "attempt=1/3" in w16[0][1], w16
clock16[0] = 100.2; w16 += capture_rec(p16.tick)
assert len(rec16) == 1
clock16[0] = 100.3; w16 += capture_rec(p16.tick)
assert len(rec16) == 2 and p16._retry is None
assert rec16[0][1] is rec16[1][1], "retry used a different payload object"
assert rec16[0][1] == rec16[1][1] and rec16[0][1]["ts"] == rec16[1][1]["ts"]
assert sum(1 for lvl, msg in w16
           if lvl == "WARNING" and "attempt=1/3" in msg) == 1, w16
assert sum(1 for lvl, msg in w16
           if lvl == "INFO" and "presence push sent" in msg
           and "attempt=2/3" in msg) == 1, w16
print("pin 16 edge retry succeeds on attempt 2/3 OK")

# 17) edge dropped after 3 attempts, no further retries
rec17, clock17 = [], [100.0]
def _fail17(url, item, timeout):
    rec17.append((url, item, timeout)); return 500
p17 = pp.PresencePush(armed_cfg(), poster=_fail17,
                      monotonic=lambda: clock17[0], wall_clock=lambda: 1000.0)
w17 = capture_rec(lambda: p17.emit("away", "camera"))
w17 += capture_rec(p17.tick)
clock17[0] = 100.3; w17 += capture_rec(p17.tick)
clock17[0] = 100.6; w17 += capture_rec(p17.tick)
assert len(rec17) == 3 and p17._retry is None, rec17
assert len(w17) == 3 and all(lvl == "WARNING" for lvl, _ in w17), w17
assert "attempt=3/3" in w17[-1][1] and " (dropped)" in w17[-1][1], w17[-1]
assert " (retrying)" in w17[0][1] and " (retrying)" in w17[1][1], w17
clock17[0] = 102.6; w17 += capture_rec(p17.tick)
clock17[0] = 110.0; w17 += capture_rec(p17.tick)
assert len(rec17) == 3 and len(w17) == 3, (rec17, w17)
print("pin 17 edge dropped after 3 attempts OK")

# 18) heartbeat/identity/startup stay single-attempt
def _fail18(rec):
    def _poster(url, item, timeout):
        rec.append((url, item, timeout)); return 500
    return _poster
rec18a, clock18a = [], [100.0]
p18a = pp.PresencePush(armed_cfg(), poster=_fail18(rec18a),
                       monotonic=lambda: clock18a[0], wall_clock=lambda: 1000.0)
w18a = capture_rec(lambda: p18a.emit("present", "identity", who=["wife"]))
w18a += capture_rec(p18a.tick)
clock18a[0] = 100.3; w18a += capture_rec(p18a.tick)
clock18a[0] = 101.0; w18a += capture_rec(p18a.tick)
assert len(rec18a) == 1 and p18a._retry is None, rec18a
assert len(w18a) == 1 and "attempt=1/1" in w18a[0][1], w18a
rec18b, clock18b = [], [100.0]
p18b = pp.PresencePush(armed_cfg(), poster=_fail18(rec18b),
                       monotonic=lambda: clock18b[0], wall_clock=lambda: 1000.0)
w18b = capture_rec(lambda: p18b.emit("present", "startup"))
w18b += capture_rec(p18b.tick)
clock18b[0] = 100.3; w18b += capture_rec(p18b.tick)
clock18b[0] = 101.0; w18b += capture_rec(p18b.tick)
assert len(rec18b) == 1 and p18b._retry is None, rec18b
assert len(w18b) == 1 and "attempt=1/1" in w18b[0][1], w18b
rec18c, clock18c = [], [100.0]
p18c = pp.PresencePush(armed_cfg(),
                       poster=lambda u, i, t: (rec18c.append((u, i, t)) or 200),
                       monotonic=lambda: clock18c[0], wall_clock=lambda: 1000.0)
capture_rec(lambda: (p18c.emit("present", "startup"), p18c.drain()))
rec18c.clear()
p18c.poster = _fail18(rec18c)
w18c = capture_rec(lambda: (p18c.heartbeat(), p18c.tick()))
clock18c[0] = 100.3; w18c += capture_rec(p18c.tick)
clock18c[0] = 101.0; w18c += capture_rec(p18c.tick)
assert len(rec18c) == 1 and rec18c[0][1]["reason"] == "heartbeat", rec18c
assert len(w18c) == 1 and "attempt=1/1" in w18c[0][1], w18c
assert p18c._retry is None
print("pin 18 single-attempt identity/startup/heartbeat OK")

# 19) supersede pending retry / ordering preserved
rec19, clock19 = [], [100.0]
def _poster19(url, item, timeout):
    rec19.append((url, item, timeout))
    return 200 if len(rec19) == 2 else 500
p19 = pp.PresencePush(armed_cfg(), poster=_poster19,
                      monotonic=lambda: clock19[0], wall_clock=lambda: 1000.0)
capture_rec(lambda: p19.emit("present", "camera"))
capture_rec(p19.tick)
assert len(rec19) == 1 and rec19[0][1]["state"] == "present" and p19._retry is not None
capture_rec(lambda: p19.emit("away", "camera"))
assert p19._retry is None
clock19[0] = 100.1; w19 = capture_rec(p19.tick)
assert len(rec19) == 2 and rec19[1][1]["state"] == "away", rec19
assert "presence push sent" in w19[0][1] and "attempt=1/3" in w19[0][1], w19
clock19[0] = 101.0; capture_rec(p19.tick)
assert len(rec19) == 2 and p19._retry is None
states19 = [x[1]["state"] for x in rec19]
assert states19 == ["present", "away"], states19
rec19b, clock19b = [], [100.0]
p19b = pp.PresencePush(armed_cfg(), poster=_fail18(rec19b),
                       monotonic=lambda: clock19b[0], wall_clock=lambda: 1000.0)
capture_rec(lambda: (p19b.emit("present", "camera"), p19b.tick()))
assert p19b._retry is not None
capture_rec(p19b.heartbeat)
assert p19b._retry is None
print("pin 19 supersede + ordering OK")

# 20) exact attempt log fields (levels split)
rec20, clock20 = [], [100.0]
p20 = pp.PresencePush(armed_cfg(),
                      poster=lambda u, i, t: (rec20.append((u, i, t)) or 200),
                      monotonic=lambda: clock20[0], wall_clock=lambda: 1000.0)
w20s = capture_rec(lambda: (p20.emit("present", "camera"), p20.tick()))
assert len(rec20) == 1 and len(w20s) == 1, (rec20, w20s)
assert w20s[0][0] == "INFO"
ts20 = rec20[0][1]["ts"]
assert re.match(r"^presence push sent state=present reason=camera ts=.+ "
                r"attempt=1/3 result=200 took_ms=\d+$", w20s[0][1]), w20s[0][1]
assert ("ts=" + ts20) in w20s[0][1]
p20.poster = _boom
p20.emit("away", "input")
w20f = capture_rec(p20.tick)
assert len(w20f) == 1 and w20f[0][0] == "WARNING", w20f
msg20f = w20f[0][1]
assert ("presence push failed" in msg20f and "attempt=1/3" in msg20f
        and "result=ConnectionRefusedError" in msg20f and "took_ms=" in msg20f
        and ("ts=" + ts20) in msg20f), msg20f
p20.poster = lambda u, i, t: 200
w20h = capture_rec(lambda: (p20.heartbeat(), p20.tick()))
assert len(w20h) == 1 and w20h[0][0] == "INFO", w20h
assert "presence push sent state=away reason=heartbeat ts=" in w20h[0][1], w20h[0][1]
assert "attempt=1/1 result=200 took_ms=" in w20h[0][1], w20h[0][1]
print("pin 20 attempt log fields OK")

# 21) _wake ordering: present edge before the blocking display.wake tail
_order21 = []
class _StateGrab21(logging.Handler):
    def emit(self, record):
        if record.getMessage().startswith("waking after"):
            _order21.append("log")
m21, rec21, _ = mon()
_real_emit21 = m21.presence.emit
m21.presence.emit = lambda *a, **k: (
    _order21.append("emit") or _real_emit21(*a, **k))
m21._release_camera = lambda: _order21.append("release_camera")
m21._away_lift = lambda: _order21.append("away_lift")
_lg21 = logging.getLogger("state"); _h21 = _StateGrab21()
_dw21, _ws21 = display.wake, wakesnap.wake
_lg21.addHandler(_h21)
try:
    display.wake = lambda *a, **k: _order21.append("wake")
    wakesnap.wake = lambda *a, **k: _order21.append("wakesnap")
    m21._wake(1000.0, 0.9)
finally:
    display.wake, wakesnap.wake = _dw21, _ws21
    _lg21.removeHandler(_h21)
assert _order21[:6] == ["wakesnap", "log", "emit", "release_camera",
                        "away_lift", "wake"], _order21
assert len(take(m21, rec21)) == 1
print("pin 21 _wake ordering OK")

# 22) _force_on ordering: present edge before release_camera/away_lift/wake
_order22 = []
m22, rec22, _ = mon()
_real_emit22 = m22.presence.emit
m22.presence.emit = lambda *a, **k: (
    _order22.append("emit") or _real_emit22(*a, **k))
m22._release_camera = lambda: _order22.append("release_camera")
m22._away_lift = lambda: _order22.append("away_lift")
_dw22 = display.wake
try:
    display.wake = lambda *a, **k: _order22.append("wake")
    m22.state = "unknown"
    m22._force_on(200.0, "test", wake_reason="camera", score=0.9)
finally:
    display.wake = _dw22
assert _order22[:4] == ["emit", "release_camera", "away_lift", "wake"], _order22
assert len(take(m22, rec22)) == 1
print("pin 22 _force_on ordering OK")

# 23) one push + one log line per wake (dedupe across top emit and _off_phase)
cam_mod.Camera = _FakeCam
try:
    m23a, rec23a, _ = mon(detector=_Somebody())
    m23a.state = "off"; m23a.next_poll = 200.0; t = 210.0
    for _ in range(4 * m23a.cfg["inference"]["min_hits"] + 4):
        m23a._off_phase(t, idle=30.0); drain_vote(m23a)
        if m23a.state != "off": break
        t += 1.0
    assert m23a.state == "counting"
    w23a = capture_rec(m23a.presence.drain)
    out23a = list(rec23a); rec23a.clear()
    assert len(out23a) == 1 and out23a[0][1]["state"] == "present"
    assert out23a[0][1]["reason"] == "camera" and out23a[0][1]["score"] == 0.9
    assert len(w23a) == 1 and w23a[0][0] == "INFO" and \
        "presence push sent state=present reason=camera" in w23a[0][1], w23a
finally:
    cam_mod.Camera = _real_camera
m23b, rec23b, _ = mon()
m23b._wake(1000.0, 0.0, wake_reason="input")
w23b = capture_rec(m23b.presence.drain)
out23b = list(rec23b); rec23b.clear()
assert len(out23b) == 1 and out23b[0][1]["state"] == "present"
assert out23b[0][1]["reason"] == "input" and out23b[0][1]["score"] is None, out23b
assert len(w23b) == 1 and w23b[0][0] == "INFO" and \
    "presence push sent state=present reason=input" in w23b[0][1], w23b
m23c, rec23c, _ = mon()
m23c._wake(1000.0, 0.0, wake_reason="session_unlock")
w23c = capture_rec(m23c.presence.drain)
out23c = list(rec23c); rec23c.clear()
assert len(out23c) == 1 and out23c[0][1]["state"] == "present"
assert out23c[0][1]["reason"] == "session_unlock" and \
    out23c[0][1]["score"] is None, out23c
assert len(w23c) == 1 and w23c[0][0] == "INFO" and \
    "presence push sent state=present reason=session_unlock" in w23c[0][1], w23c
print("pin 23 one push + one log line per wake OK")

# 24) payload/who unchanged + paused guard on the top emit
m24, rec24, _ = mon(); m24._identity_who = ["wife"]
m24._wake(1000.0, 0.9)
out24 = take(m24, rec24)
assert len(out24) == 1 and out24[0][1]["state"] == "present"
assert out24[0][1]["reason"] == "camera" and out24[0][1]["score"] == 0.9
assert out24[0][1]["who"] == ["wife"], out24
m24b, rec24b, _ = mon(); m24b._identity_who = ["wife"]
m24b._wake(1000.0, None, wake_reason="input")
out24b = take(m24b, rec24b)
assert len(out24b) == 1 and out24b[0][1]["state"] == "present"
assert out24b[0][1]["reason"] == "input" and out24b[0][1]["score"] is None
assert out24b[0][1]["who"] == ["wife"], out24b
m24c, rec24c, _ = mon(); m24c.paused = True
m24c._wake(1000.0, 0.9)
assert take(m24c, rec24c) == []
m24c.paused = False
print("pin 24 payload/who + paused guard OK")

# 25) stubbed-_wake path: _off_phase's trailing present edge still covers
cam_mod.Camera = _FakeCam
try:
    m25, rec25, _ = mon(detector=_Somebody())
    m25._wake = lambda now, score: None
    m25.state = "off"; m25.next_poll = 200.0; t = 210.0
    for _ in range(4 * m25.cfg["inference"]["min_hits"] + 4):
        m25._off_phase(t, idle=30.0); drain_vote(m25)
        if m25.state != "off": break
        t += 1.0
    assert m25.state == "off"
    _edge_expect(m25, rec25, "present", "camera", 0.9)
finally:
    cam_mod.Camera = _real_camera
print("pin 25 stubbed-_wake _off_phase edge OK")
print("ALL PRESENCE PUSH PINS GREEN")
