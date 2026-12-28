"""Disk-backed screenshots of UNRECOGNISED faces, gated by
[identity].save_unknown (default off; opted in via the Detection tab flyout).

SIZE LAW header: one small module (~160 lines) owning the disk index, atomic
JPEG writes and dedupe/prune policy; detection and enrollment stay in
identity.py, which imports this module one-way. Failure paths:
missing/corrupt index.json logs a warning and starts empty without touching
existing jpgs; missing jpgs are tolerated on remove/prune; encode failures
return None and never raise into observe(). Only <=160 px thumbnails and
128-d float32 embeddings are persisted.
"""

import json
import logging
import os
import threading
import time

import numpy as np

from . import config

log = logging.getLogger("unknown_faces")

MAX_SHOTS = 20
MAX_SIDE = 160
JPEG_QUALITY = 80
INDEX_NAME = "index.json"
DIR_NAME = "unknown"


def _unit(vec):
    try:
        arr = np.asarray(vec, np.float32).reshape(-1)
    except (TypeError, ValueError):
        return None
    if arr.size != 128:
        return None
    n = float(np.linalg.norm(arr))
    if not np.isfinite(n) or n <= 0.0:
        return None
    return (arr / n).astype(np.float32)


def crop_face(frame, row, max_side=MAX_SIDE):
    """Clamped BGR face thumbnail from a YuNet row (x, y, w, h), or None."""
    try:
        x, y, w, h = [int(v) for v in row[:4]]
        fh, fw = frame.shape[:2]
        x = max(0, min(x, fw))
        y = max(0, min(y, fh))
        w = max(0, min(w, fw - x))
        h = max(0, min(h, fh - y))
        if w < 2 or h < 2:
            return None
        crop = frame[y:y + h, x:x + w]
        if max(h, w) > max_side:
            import cv2
            scale = float(max_side) / float(max(h, w))
            crop = cv2.resize(
                crop, (max(1, int(round(w * scale))),
                       max(1, int(round(h * scale)))),
                interpolation=cv2.INTER_AREA)
        return crop
    except Exception:
        log.exception("unknown_faces: crop_face failed")
        return None


class UnknownShots:
    """Newest-first disk index of unknown-face thumbnails.

    __init__ never creates the directory and never raises: corrupt/missing
    index.json -> log.warning and start empty; existing jpgs are untouched.
    """

    def __init__(self, root=None, max_shots=MAX_SHOTS):
        self.root = root or os.path.join(config.CONFIG_DIR, DIR_NAME)
        self.max_shots = int(max(1, max_shots))
        self._lock = threading.RLock()
        self._next_id = 1
        self._shots = []
        self._load()

    def _index(self):
        return os.path.join(self.root, INDEX_NAME)

    @staticmethod
    def _copy(row):
        return {"id": row["id"], "ts": row["ts"], "file": row["file"],
                "embed": row["embed"].copy()}

    def _max_file_id(self):
        """Highest numeric u_<n>.jpg id on disk, or 0 (orphan-safe seed)."""
        try:
            best = 0
            for fn in os.listdir(self.root):
                if not (fn.startswith("u_") and fn.endswith(".jpg")):
                    continue
                mid = fn[2:-4]
                if mid.isdigit():
                    best = max(best, int(mid))
            return best
        except (OSError, ValueError):
            return 0

    def _load(self):
        path = self._index()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                doc = json.load(fh)
            if not isinstance(doc, dict):
                raise ValueError("index root is not an object")
            rows = doc.get("shots")
            if not isinstance(rows, list):
                raise ValueError("shots is not a list")
            shots = []
            for row in rows:
                if not isinstance(row, dict):
                    log.warning("unknown_faces: skipping malformed row")
                    continue
                emb = np.asarray(row.get("embed"), np.float32).reshape(-1)
                if emb.size != 128 or not np.all(np.isfinite(emb)):
                    log.warning("unknown_faces: skipping bad-embed row %r",
                                row.get("id"))
                    continue
                shots.append({"id": str(row.get("id", "")),
                              "ts": float(row.get("ts", 0.0)),
                              "file": str(row.get("file", "")),
                              "embed": emb.copy()})
            next_id = int(doc.get("next_id", 1))
            self._shots = shots
            self._next_id = max(1, next_id, self._max_file_id() + 1)
        except Exception as exc:
            log.warning("unknown_faces: could not load index %s: %s", path, exc)
            self._shots = []
            self._next_id = max(1, self._max_file_id() + 1)

    def _save(self):
        os.makedirs(self.root, exist_ok=True)
        path = self._index()
        tmp = path + ".tmp.%d" % os.getpid()
        payload = {
            "version": 1,
            "next_id": int(self._next_id),
            "shots": [
                {"id": s["id"], "ts": s["ts"], "file": s["file"],
                 "embed": [float(v) for v in s["embed"]]}
                for s in self._shots
            ],
        }
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _write_jpg(self, filename, data):
        os.makedirs(self.root, exist_ok=True)
        path = os.path.join(self.root, filename)
        tmp = path + ".tmp.%d" % os.getpid()
        try:
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except Exception:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise

    def _delete_jpg(self, filename):
        try:
            os.remove(os.path.join(self.root, filename))
        except OSError:
            pass

    def _encode(self, crop):
        try:
            import cv2
            ok, buf = cv2.imencode(
                ".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            return buf.tobytes() if ok else None
        except Exception:
            log.exception("unknown_faces: jpeg encode failed")
            return None

    def add(self, frame, row, embed, sim):
        """Dedupe by cosine >= sim (highest wins), else save a new shot."""
        vec = _unit(embed)
        if vec is None:
            return None
        crop = crop_face(frame, row)
        if crop is None:
            return None
        data = self._encode(crop)
        if data is None:
            return None
        with self._lock:
            os.makedirs(self.root, exist_ok=True)
            best = None
            best_sim = -np.inf
            for shot in self._shots:
                cos = float(np.dot(vec, shot["embed"]))
                if np.isfinite(cos) and cos >= sim and cos > best_sim:
                    best, best_sim = shot, cos
            if best is not None:
                try:
                    self._write_jpg(best["file"], data)
                except OSError:
                    log.exception("unknown_faces: update jpg failed for %s",
                                  best["id"])
                    return None
                best["embed"] = vec
                best["ts"] = time.time()
                self._shots.remove(best)
                self._shots.insert(0, best)
                self._save()
                log.info("unknown_faces: updated %s (dedupe)", best["id"])
                return self._copy(best)
            sid = "u_%d" % self._next_id
            self._next_id += 1
            fname = sid + ".jpg"
            try:
                self._write_jpg(fname, data)
            except OSError:
                self._next_id -= 1
                log.exception("unknown_faces: save jpg failed for %s", sid)
                return None
            new = {"id": sid, "ts": time.time(), "file": fname, "embed": vec}
            self._shots.insert(0, new)
            while len(self._shots) > self.max_shots:
                old = self._shots.pop()
                self._delete_jpg(old["file"])
                log.info("unknown_faces: pruned oldest shot %s", old["id"])
            self._save()
            log.info("unknown_faces: saved %s", sid)
            return self._copy(new)

    def snapshot(self):
        """Newest-first list of row copies (safe for the UI thread)."""
        with self._lock:
            return [self._copy(s) for s in self._shots]

    def get(self, id):
        with self._lock:
            for s in self._shots:
                if s["id"] == id:
                    return self._copy(s)
        return None

    def remove(self, id):
        with self._lock:
            for s in self._shots:
                if s["id"] == id:
                    self._delete_jpg(s["file"])
                    self._shots.remove(s)
                    self._save()
                    return True
        return False

    def __len__(self):
        with self._lock:
            return len(self._shots)
