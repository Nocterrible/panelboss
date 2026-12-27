"""Opt-in presence push to a LighterLeaf-hosted loopback HTTP listener.

SIZE LAW header: one small module (~150 lines) holding wire format, the
single urllib network seam, and the daemon sender - splitting a queue
that small would cost more than it saves. PanelBoss is an HTTP client only
(no server socket, cli.py:394); default-off consent lives in
[presence_push].enabled; a dead listener is dropped once per failure
episode, never retried, and never blocks the 0.2 s state loop.
"""

import datetime
import json
import logging
import queue
import threading
import time
import urllib.request

VERSION = 2
DEFAULT_URL = "http://127.0.0.1:8765/presence"
HEARTBEAT_SEC = 60.0
SEND_TIMEOUT_SEC = 1.8
QUEUE_MAX = 32
SOURCE = "panelboss"
EDGE_REASONS = ("camera", "input", "session_unlock", "blind_fallback",
                "external_dark")
ALL_REASONS = EDGE_REASONS + ("identity", "startup", "heartbeat")
STATES = ("present", "away")

log = logging.getLogger("presence_push")


def _who_list(who):
    """Normalize who to a sorted deduped (case-insensitive) string list."""
    if not who:
        return []
    seen = {}
    for n in who:
        if isinstance(n, str):
            seen.setdefault(n.strip().casefold(), n)
    return [seen[k] for k in sorted(seen)]


def _who_key(who):
    return frozenset(n.strip().casefold() for n in who)


def build_payload(state, reason, score, now=None, who=None):
    """Wire v2: exact seven keys with always-present who, UTC Z stamp."""
    t = time.time() if now is None else now
    ts = datetime.datetime.fromtimestamp(
        t, datetime.timezone.utc).isoformat(timespec="milliseconds").replace(
            "+00:00", "Z")
    return {"ts": ts, "state": state, "source": SOURCE,
            "score": None if score is None else float(score),
            "reason": reason, "version": VERSION,
            "who": list(_who_list(who))}


def post(url, payload, timeout):
    """The single network seam tests monkeypatch. No proxy for loopback."""
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=timeout) as resp:
        return int(resp.status)


class PresencePush:
    """Fire-and-forget sender: emit() only enqueues; a daemon drains."""

    def __init__(self, cfg, poster=None, monotonic=None, wall_clock=None,
                 heartbeat_sec=HEARTBEAT_SEC, timeout=SEND_TIMEOUT_SEC,
                 queue_max=QUEUE_MAX):
        self._cfg = cfg
        self.poster = poster or post
        self._monotonic = monotonic or time.monotonic
        self._wall_clock = wall_clock or time.time
        self.heartbeat_sec = heartbeat_sec
        self.timeout = timeout
        self.queue = queue.Queue(maxsize=queue_max)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._last_state = None
        self._last_score = None
        self._last_who = []
        self._fail_logged = False
        self._drop_logged = False
        self._next_beat = None
        self._thread = None

    def _section(self):
        sec = self._cfg.get("presence_push") if hasattr(self._cfg, "get") \
            else None
        return sec if isinstance(sec, dict) else {}

    def _enabled(self):
        return bool(self._section().get("enabled", False))

    def _url(self):
        return self._section().get("url") or DEFAULT_URL

    def emit(self, state, reason, score=None, who=None):
        """Edges dedupe same-state repeats; identity dedupes unchanged who.

        who is always carried as a normalized list; identity while away is
        refused. startup/heartbeat are exempt from the edge dedupe.
        """
        if state not in STATES or reason not in ALL_REASONS:
            log.warning("presence push refused invalid state=%r reason=%r",
                        state, reason)
            return
        who_l = [] if state == "away" else _who_list(who)
        if reason == "identity" and state != "present":
            log.warning("presence push refused identity while state=%r",
                        state)
            return
        if reason == "identity":
            if state == self._last_state and _who_key(who_l) == _who_key(
                    self._last_who):
                return
        elif reason in EDGE_REASONS and state == self._last_state:
            return
        self._last_state = state
        self._last_score = None if score is None else float(score)
        self._last_who = who_l
        if reason == "startup":
            self._next_beat = self._monotonic() + self.heartbeat_sec
        if not self._enabled():
            return
        self._enqueue(build_payload(state, reason, self._last_score,
                                    self._wall_clock(), who=self._last_who))

    def heartbeat(self):
        """Repeat the last emitted state, score and who-set (R5/v2)."""
        if not self._enabled() or self._last_state is None:
            return
        self._enqueue(build_payload(self._last_state, "heartbeat",
                                    self._last_score, self._wall_clock(),
                                    who=self._last_who))

    def _enqueue(self, payload):
        """Bounded queue with drop-oldest; never raises."""
        try:
            with self._lock:
                self.queue.put_nowait(payload)
                self._drop_logged = False
            return
        except queue.Full:
            pass
        try:
            with self._lock:
                try:
                    self.queue.get_nowait()
                except queue.Empty:
                    pass
                self.queue.put_nowait(payload)
                if not self._drop_logged:
                    self._drop_logged = True
                    log.warning("presence push queue full; dropping oldest")
        except Exception:
            log.exception("presence push enqueue failed")

    def _send(self, item):
        """One attempt, no retries, one warning per failure episode."""
        if not self._enabled():
            return
        url = self._url()
        try:
            status = self.poster(url, item, self.timeout)
            ok = status == 200
            detail = "HTTP %r" % (status,)
        except Exception as exc:
            ok = False
            detail = "%s: %s" % (type(exc).__name__, exc)
        if ok:
            self._fail_logged = False
            return
        if not self._fail_logged:
            self._fail_logged = True
            log.warning("presence push failed to %s (%s); no retry",
                        url, detail)

    def tick(self):
        """One sender step; a beat and at most one queued payload."""
        now = self._monotonic()
        if self._next_beat is not None and now >= self._next_beat:
            self._next_beat = now + self.heartbeat_sec
            self.heartbeat()
        try:
            item = self.queue.get_nowait()
        except queue.Empty:
            return
        self._send(item)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("presence push tick failed; the beat goes on")
            self._stop.wait(0.05)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return
        if self._next_beat is None:
            self._next_beat = self._monotonic() + self.heartbeat_sec
        self._stop.clear()
        self._thread = threading.Thread(name="presence-push",
                                        target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread is not None and self._thread.is_alive() \
                and threading.current_thread() is not self._thread:
            self._thread.join(1.0)

    def drain(self):
        """Synchronous flush for tests."""
        while True:
            try:
                item = self.queue.get_nowait()
            except queue.Empty:
                return
            self._send(item)
