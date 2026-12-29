"""Live identity activation, frame enrollment and unknown-shot assignment.

The daemon build worker hands its result back through the tray queue so
FaceIdentity (and its model loads) never run on the UI/camera thread.
Pending enrollment waits for a fresh frame good enough to pass the face
quality gate without blocking the tick: the preview lease is pinned on
every wait, and a 20 s deadline posts the last failure reason (or
no_frame when no frame arrived) rather than hanging.

SIZE LAW: ~250 lines in one seam (all identity lifecycle handlers share
one failure-result contract via _post_identity_result); splitting the
result posts across files would duplicate that contract.
"""

import logging
import os
import threading
import time

from .. import config

log = logging.getLogger("state")


class _NullShots:
    """Belt fallback if the unknown-face disk store cannot boot."""

    def snapshot(self):
        return []

    def get(self, shot_id):
        return None

    def remove(self, shot_id):
        return False

    def add(self, *a, **k):
        return None

    def __len__(self):
        return 0


class _IdentityMixin:
    """Identity result state and tray-driven handlers."""

    def _identity_make(self):
        """Build FaceIdentity on the daemon worker; -> (obj, err_str)."""
        from .. import identity as identity_module
        try:
            obj = identity_module.FaceIdentity(
                self.cfg["identity"], shots=self.identity_shots)
            return obj, ""
        except Exception as exc:
            return None, (str(exc) or exc.__class__.__name__)

    def _identity_build_boot(self):
        """Warm pass: build only when the persisted switch is enabled."""
        if not bool((self.cfg.get("identity") or {}).get("enabled")):
            self.identity = None
            self._identity_error = ""
            return
        obj, err = self._identity_make()
        if obj is not None:
            self.identity = obj
            self._identity_error = ""
            log.info("warm: identity ready (%d enrolled)", len(obj.names()))
        else:
            self.identity = None
            self._identity_error = err
            log.warning("identity enabled but unavailable (%s); "
                        "who stays []", err)

    def _identity_event(self, action, value):
        if action == "identity_enabled":
            self._identity_toggle(bool(value))
        elif action == "identity_built":
            try:
                gen, obj, err = value
            except (TypeError, ValueError):
                log.warning("identity_built payload %r has bad shape; "
                            "dropped", value)
                return
            self._identity_built(gen, obj, err)
        elif action == "identity_enroll":
            self._identity_enroll_request(value)
        elif action == "identity_shot_assign":
            self._identity_shot_assign(value)
        elif action == "identity_shot_delete":
            self._identity_shot_delete(value)
        elif action == "identity_remove":
            self._identity_remove(value)

    def _identity_toggle(self, want):
        if want:
            cfg_id = self.cfg.setdefault("identity", {})
            cfg_id["enabled"] = True
            config.write_config(self.cfg)
            self._identity_error = ""
            self._identity_building = True
            self._identity_gen += 1
            gen = self._identity_gen
            log.info("identity enabled (live build started)")

            def worker():
                try:
                    obj, err = self._identity_make()
                except Exception as exc:
                    obj, err = None, str(exc)
                try:
                    self.events.put(("identity_built", (gen, obj, err or "")))
                except Exception:
                    log.exception("identity: build result queue failed")

            threading.Thread(target=worker, name="identity-build",
                             daemon=True).start()
            return
        cfg_id = self.cfg.setdefault("identity", {})
        cfg_id["enabled"] = False
        config.write_config(self.cfg)
        self._identity_gen += 1
        self._identity_building = False
        self._identity_pending = None
        self._identity_error = ""
        self.identity = None
        self._identity_who = []
        log.info("identity disabled (who cleared)")
        if self.state != "off":
            self._presence_edge("present", "identity", None)
        self._post_identity_result("toggle", True, "off")

    def _identity_built(self, gen, obj, err):
        try:
            gen = int(gen)
        except (TypeError, ValueError):
            gen = -1
        if gen != self._identity_gen:
            log.info("identity build %s superseded; dropped", gen)
            return
        self._identity_building = False
        if obj is not None:
            self.identity = obj
            self._identity_error = ""
            log.info("identity built (%d enrolled)", len(obj.names()))
            self._post_identity_result("toggle", True, "on")
        else:
            self.identity = None
            self._identity_error = str(err or "identity unavailable")
            log.warning("identity build failed: %s", self._identity_error)
            self._post_identity_result("toggle", False, "unavailable",
                                       detail=self._identity_error)

    def _identity_enroll_request(self, raw_name):
        from .. import identity as identity_module
        name = identity_module.clean_name(raw_name)
        if not name:
            self._post_identity_result("enroll", False, "bad_name")
            return
        if not bool((self.cfg.get("identity") or {}).get("enabled")):
            self._post_identity_result("enroll", False, "off_switch", name=name)
            return
        if not bool((self.camera_cfg or {}).get("enabled")):
            self._post_identity_result("enroll", False, "camera_off", name=name)
            return
        if self._identity_building:
            self._post_identity_result("enroll", False, "building", name=name)
            return
        ident = getattr(self, "identity", None)
        if ident is None:
            self._post_identity_result("enroll", False, "unavailable",
                                       name=name, detail=self._identity_error)
            return
        now = time.monotonic()
        self._identity_pending = {"name": name, "deadline": now + 20.0}
        self.preview_until = max(self.preview_until, now + 1.0)

    def _identity_pending_tick(self):
        pend = getattr(self, "_identity_pending", None)
        if pend is None:
            return
        now = time.monotonic()
        if now > pend["deadline"]:
            self._identity_pending = None
            reason = pend.get("last_reason") or "no_frame"
            self._post_identity_result("enroll", False, reason,
                                       name=pend["name"])
            return
        self.preview_until = max(self.preview_until, time.monotonic() + 1.0)
        ident = getattr(self, "identity", None)
        if ident is None:
            self._identity_pending = None
            self._post_identity_result("enroll", False, "unavailable",
                                       name=pend["name"],
                                       detail=self._identity_error)
            return
        if not bool((self.camera_cfg or {}).get("enabled")):
            self._identity_pending = None
            self._post_identity_result("enroll", False, "camera_off",
                                       name=pend["name"])
            return
        framebox = getattr(self, "framebox", None)
        slot = framebox.get() if framebox is not None else None
        if slot is None or (time.monotonic() - slot[3]) > 1.5:
            return
        if pend.get("last_ts") == slot[3]:
            return
        pend["last_ts"] = slot[3]
        frame = slot[0]
        try:
            result = ident.enroll_from_frame(frame, pend["name"])
        except RuntimeError as exc:
            msg = str(exc)
            low = msg.lower()
            if "no face" in low:
                pend["last_reason"] = "no_face"
                return
            if "too small or blurred" in low:
                pend["last_reason"] = "low_quality"
                return
            self._identity_pending = None
            self._post_identity_result("enroll", False, "error",
                                       name=pend["name"], detail=msg)
            return
        except Exception as exc:
            self._identity_pending = None
            self._post_identity_result("enroll", False, "error",
                                       name=pend["name"], detail=str(exc))
            return
        self._identity_pending = None
        ok = (result["reason"] != "rejected_low")
        self._post_identity_result("enroll", ok, result["reason"],
                                   name=result["name"],
                                   count=result["count"])

    def _identity_shot_assign(self, value):
        from .. import identity as identity_module
        if not isinstance(value, dict):
            value = {}
        name = identity_module.clean_name(value.get("name"))
        shot_id = value.get("id")
        if not name:
            self._post_identity_result("shot", False, "bad_name")
            return
        if not bool((self.cfg.get("identity") or {}).get("enabled")):
            self._post_identity_result("shot", False, "off_switch", name=name)
            return
        if self._identity_building:
            self._post_identity_result("shot", False, "building", name=name)
            return
        ident = getattr(self, "identity", None)
        if ident is None:
            self._post_identity_result("shot", False, "unavailable",
                                       name=name, detail=self._identity_error)
            return
        shots = getattr(self, "identity_shots", None)
        row = shots.get(shot_id) if shots is not None else None
        if row is None:
            self._post_identity_result("shot", False, "gone", name=name)
            return
        path = os.path.join(shots.root, row["file"])
        q = ident.assess_shot(path)
        if not q.get("ok"):
            self._post_identity_result("shot", False, "low_quality",
                                       name=name)
            return
        try:
            result = ident.enroll_embedding(name, row["embed"],
                                            quality=q.get("quality", 0.0))
        except Exception as exc:
            self._post_identity_result("shot", False, "error",
                                       name=name, detail=str(exc))
            return
        if result["reason"] == "rejected_low":
            self._post_identity_result("shot", False, "rejected_low",
                                       name=name, count=result["count"])
            return
        try:
            shots.remove(shot_id)
        except Exception:
            log.exception("identity: shot file/index removal failed "
                          "after assign")
        self._post_identity_result("shot", True, result["reason"],
                                   name=result["name"],
                                   count=result["count"])

    def _identity_shot_delete(self, shot_id):
        shots = getattr(self, "identity_shots", None)
        ok = False
        if shots is not None:
            try:
                ok = bool(shots.remove(shot_id))
            except Exception:
                log.exception("identity: shot delete failed")
                ok = False
        if ok:
            self._post_identity_result("shot_delete", True, "deleted")
        else:
            self._post_identity_result("shot_delete", False, "gone")

    def _identity_remove(self, name):
        nm = name if isinstance(name, str) else ""
        if not nm:
            self._post_identity_result("remove", False, "gone", name="")
            return
        if not bool((self.cfg.get("identity") or {}).get("enabled")):
            self._post_identity_result("remove", False, "off_switch", name=nm)
            return
        ident = getattr(self, "identity", None)
        if ident is None:
            self._post_identity_result("remove", False, "unavailable",
                                       name=nm, detail=self._identity_error)
            return
        try:
            removed = bool(ident.remove(nm))
        except Exception as exc:
            log.exception("identity: remove failed")
            self._post_identity_result("remove", False, "unavailable",
                                       name=nm, detail=str(exc))
            return
        if removed:
            self._post_identity_result("remove", True, "removed", name=nm)
        else:
            self._post_identity_result("remove", False, "gone", name=nm)

    def _post_identity_result(self, kind, ok, reason, name="", count=0,
                              detail=""):
        prev = getattr(self, "_identity_result", None) or {}
        self._identity_result = {
            "seq": int(prev.get("seq", 0)) + 1,
            "kind": kind,
            "ok": bool(ok),
            "reason": reason,
            "name": str(name or ""),
            "count": int(count or 0),
            "detail": str(detail or ""),
        }
