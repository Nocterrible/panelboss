"""Optional named-face identity on YuNet + SFace (presence push v2 'who').

SIZE LAW header: one module (~300 lines, under the ~450 line cap) holding the
sha256-pinned model loader, the atomic multi-template enrollment gallery and
the recognition seam - splitting storage and detector wrappers would cost
more than it saves. Failure paths: missing/tampered/small models, missing
opencv APIs or a zero/NaN embedding all raise RuntimeError or fail closed to
no-match ('who' == []); identity never gates presence or wake timing, and the
warm monitor builds it fail-open (cli._warm_monitor). Only normalized
128-d float32 embeddings are stored in the npz - never images; optional
unknown-face screenshots go through the separate unknown_faces hook.
"""

import hashlib
import logging
import os
import threading

import numpy as np

from . import config
from . import inference
from . import unknown_faces

log = logging.getLogger("identity")

MODEL_DETECT = "face_detection_yunet_2023mar.onnx"
MODEL_RECOG = "face_recognition_sface_2021dec.onnx"
MODEL_SHA256 = {
    MODEL_DETECT: "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    MODEL_RECOG: "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
DB_NAME = "identity.npz"
DETECT_SCORE = 0.6
DETECT_NMS = 0.3
DETECT_TOP_K = 5000
DEFAULT_THRESHOLD = 0.363
DEFAULT_MARGIN = 0.05
STORE_VERSION = 2
MAX_TEMPLATES_PER_NAME = 5


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _unit(vec):
    arr = np.asarray(vec, np.float32).reshape(-1)
    n = float(np.linalg.norm(arr))
    if not np.isfinite(n) or n <= 0.0:
        return None
    return arr / n


def clean_name(raw):
    """Trimmed non-empty <=40 char printable name; '' if invalid/reserved."""
    if not isinstance(raw, str):
        return ""
    name = raw.strip()
    if (not name or len(name) > 40 or any(ord(c) < 32 for c in name)
            or name.startswith("__")):
        return ""
    return name


class IdentityStore:
    """Gallery of (n, 128) float32 unit-norm embeddings keyed by name.

    Multiple templates per name are stored in one row array; enrollment adds
    a row and rotates FIFO at MAX_TEMPLATES_PER_NAME. Atomic tmp +
    os.replace (faces.py:28,52-65) and an RLock around the stored dict: a
    torn or half-written npz must never reach a reader. No images are ever
    persisted; 'no match' and uncertain margins fail closed.
    """

    def __init__(self, db_path=None):
        self._lock = threading.RLock()
        self.db = (db_path if db_path is not None
                   else os.path.join(config.CONFIG_DIR, DB_NAME))
        self.stored = self._load()

    def _load(self):
        if os.path.exists(self.db):
            with self._lock:
                data = np.load(self.db, allow_pickle=True)
                out = {}
                for k in data.files:
                    if k == "__version__":
                        continue
                    arr = np.asarray(data[k], np.float32)
                    if arr.size > 0 and arr.size % 128 == 0:
                        out[str(k)] = arr.reshape(-1, 128)
                    else:
                        log.warning("identity: skipped junk gallery key %r "
                                    "(size %s)", k, arr.size)
                return out
        return {}

    def _save(self):
        with self._lock:
            # np.savez appends ".npz" if the path does not END in .npz,
            # so the pid sits before the extension (faces.py:56)
            tmp = self.db + (".tmp.%d.npz" % os.getpid())
            try:
                np.savez(tmp, __version__=np.array(STORE_VERSION, np.int32),
                         **{name: self.stored[name] for name in self.stored})
                os.replace(tmp, self.db)
            except Exception:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise

    def enroll(self, name, embed):
        """Append a normalized template (FIFO cap); ValueError on bad norm."""
        vec = _unit(embed)
        if vec is None:
            raise ValueError("identity: zero or NaN-norm embedding for %r"
                             % (name,))
        with self._lock:
            existing = self.stored.get(name)
            arr = (vec.reshape(1, 128) if existing is None
                   else np.vstack([existing.reshape(-1, 128),
                                   vec.reshape(1, 128)]))
            rotated = len(arr) > MAX_TEMPLATES_PER_NAME
            if rotated:
                arr = arr[1:]
            reason = ("enrolled" if existing is None
                      else ("added_rotated" if rotated else "added"))
            self.stored[name] = arr.astype(np.float32)
            self._save()
            return {"name": name, "reason": reason,
                    "count": int(arr.shape[0])}

    def remove(self, name):
        with self._lock:
            existed = self.stored.pop(name, None) is not None
            if existed:
                self._save()
            return existed

    def names(self):
        with self._lock:
            return sorted(self.stored)

    def count(self, name):
        with self._lock:
            arr = self.stored.get(name)
            return int(arr.shape[0]) if arr is not None else 0

    def match(self, embed, threshold, margin):
        """Best per-NAME cosine (max over templates) or None; fail-closed."""
        e = _unit(embed)
        if e is None:
            return None
        with self._lock:
            names = sorted(self.stored)
            if not names:
                return None
            snapshot = [(n, np.asarray(self.stored[n], np.float32)
                         .reshape(-1, 128).copy()) for n in names]
        scores = []
        for _, arr in snapshot:
            sims = arr @ e
            if not np.all(np.isfinite(sims)) or sims.size == 0:
                return None
            scores.append(float(np.max(sims)))
        best_idx = int(np.argmax(scores))
        best = scores[best_idx]
        if best < threshold:
            return None
        if len(scores) > 1:
            runner = max(scores[i] for i in range(len(scores))
                         if i != best_idx)
            if best - runner < margin:
                return None
        return names[best_idx]


class FaceIdentity:
    """YuNet detector + SFace recognizer with sha256-pinned models.

    cv2 and models_root are resolved at construction so offline tests can
    inject a fake module; the detector is stateful and guarded by _lock.
    shots is the optional unknown-face screenshot store hook.
    """

    def __init__(self, cfg=None, models_root=None, store=None, cv2_mod=None,
                 shots=None):
        self.cfg = cfg if isinstance(cfg, dict) else {}
        self.threshold = float(self.cfg.get("threshold", DEFAULT_THRESHOLD))
        self.margin = float(self.cfg.get("margin", DEFAULT_MARGIN))
        self.store = (store if store is not None
                      else IdentityStore(os.path.join(config.CONFIG_DIR,
                                                      DB_NAME)))
        self.shots = (shots if shots is not None
                      else unknown_faces.UnknownShots())
        try:
            cv2 = cv2_mod if cv2_mod is not None else __import__("cv2")
        except ImportError as exc:
            raise RuntimeError("identity enabled but opencv is not "
                               "installed") from exc
        if (not hasattr(cv2, "FaceDetectorYN")
                or not hasattr(cv2, "FaceRecognizerSF")):
            raise RuntimeError("identity needs opencv with FaceDetectorYN "
                               "and FaceRecognizerSF")
        root = models_root if models_root is not None else inference.MODELS_ROOT
        det_path = os.path.join(root, MODEL_DETECT)
        rec_path = os.path.join(root, MODEL_RECOG)
        for path, name, floor in ((det_path, MODEL_DETECT, 100_000),
                                  (rec_path, MODEL_RECOG, 10_000_000)):
            if not os.path.isfile(path):
                raise RuntimeError("identity model missing: %s (run "
                                   "scripts/setup.ps1)" % path)
            if os.path.getsize(path) <= floor:
                raise RuntimeError("identity model %s too small (%d bytes); "
                                   "expected a real ONNX > %d bytes"
                                   % (name, os.path.getsize(path), floor))
            digest = _sha256(path)
            if digest != MODEL_SHA256[name]:
                raise RuntimeError("identity model sha256 mismatch for %s: "
                                   "got %s, expected %s"
                                   % (name, digest, MODEL_SHA256[name]))
        self.detector = cv2.FaceDetectorYN.create(
            det_path, "", (320, 320), DETECT_SCORE, DETECT_NMS, DETECT_TOP_K)
        self.recognizer = cv2.FaceRecognizerSF.create(rec_path, "")
        if self.detector is None or self.recognizer is None:
            raise RuntimeError("opencv could not load the identity models "
                               "from %s" % root)
        self._lock = threading.Lock()

    def detect_faces(self, frame):
        """YuNet detections as an (N, 15) float32 row array (test seam)."""
        h, w = frame.shape[:2]
        with self._lock:
            self.detector.setInputSize((int(w), int(h)))
            _, faces = self.detector.detect(frame)
        return faces if faces is not None else np.zeros((0, 15), np.float32)

    def embed_face(self, frame, row):
        """SFace L2-normalized 128-d feature; zero norm fails closed."""
        row = np.asarray(row, np.float32).reshape(1, 15)
        aligned = self.recognizer.alignCrop(frame, row)
        feat = np.asarray(self.recognizer.feature(aligned),
                          np.float32).reshape(-1)
        n = float(np.linalg.norm(feat))
        if not np.isfinite(n) or n <= 0.0:
            return np.zeros(feat.shape, np.float32)
        return feat / n

    def identify(self, frame):
        """Sorted unique matched enrolled names; unsure = no name."""
        rows = self.detect_faces(frame)
        found = set()
        for row in rows:
            vec = self.embed_face(frame, row)
            name = self.store.match(vec, self.threshold, self.margin)
            if name:
                found.add(name)
        return sorted(found)

    def observe(self, frame):
        """Sorted unique matched names; optionally save unmatched faces."""
        rows = self.detect_faces(frame)
        found = set()
        save = bool((self.cfg or {}).get("save_unknown"))
        for row in rows:
            vec = self.embed_face(frame, row)
            name = self.store.match(vec, self.threshold, self.margin)
            if name:
                found.add(name)
            elif save and self.shots is not None:
                try:
                    self.shots.add(frame, row, vec, sim=self.threshold)
                except Exception:
                    log.exception("identity: unknown shot save failed")
        return sorted(found)

    @staticmethod
    def _log_enroll(name, result):
        if result["reason"] == "enrolled":
            log.info("identity: enrolled %r (%d faces)", name, result["count"])
        else:
            log.info("identity: added template for %r (%d faces)",
                     name, result["count"])

    def enroll_from_frame(self, frame, name):
        """Enroll the largest detected face; RuntimeError if none found."""
        rows = np.asarray(self.detect_faces(frame), np.float32).reshape(-1, 15)
        if not len(rows):
            raise RuntimeError("no face found; face the camera and try again")
        best = max(range(len(rows)), key=lambda i: rows[i][2] * rows[i][3])
        vec = self.embed_face(frame, rows[best])
        result = self.store.enroll(name, vec)
        self._log_enroll(name, result)
        return result

    def enroll_embedding(self, name, embed):
        """Enroll a supplied normalized embedding; shared assign helper."""
        result = self.store.enroll(name, embed)
        self._log_enroll(name, result)
        return result

    def count(self, name):
        return self.store.count(name)

    def names(self):
        return self.store.names()

    def remove(self, name):
        return self.store.remove(name)
