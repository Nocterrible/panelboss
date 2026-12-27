# Presence identity named "who" in presence push v2
date: 2026-12-27
project: panelboss
wave: presence-identity-041
base_sha: cda9957967f602b6d181d868b8eab7af1d405edf
ledger: 2995
files:
  - panelboss/identity.py
  - panelboss/config.py
  - panelboss/cli.py
  - scripts/setup.ps1
  - panelboss/presence_push.py
  - panelboss/state/_boot.py
  - panelboss/state/_power.py
  - panelboss/state/_cams.py
  - panelboss/state/_phase.py
  - scripts/presence_identity_test.py
  - scripts/presence_push_test.py
  - scripts/run_all.ps1
Doc: OPERATIONS / presence identity
## What changed
- Added a default-off [identity] config section (enabled=false, threshold=0.363, margin=0.05); the owner edits %APPDATA%\PanelBoss\config.toml and restarts - no settings UI this wave. threshold clamps 0.05..0.95 and margin 0.0..0.5.
- Bundled sha256-pinned OpenCV Zoo face models in the gitignored models\ directory (setup.ps1 verifies and downloads them; identity.py refuses missing, undersized or hash-mismatched files): YuNet face_detection_yunet_2023mar.onnx, 232589 bytes, sha256 8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4, URL https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx, mirror https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx, MIT; SFace face_recognition_sface_2021dec.onnx, 38696353 bytes, sha256 0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79, URL https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx, mirror https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx, labelled Apache-2.0 upstream in opencv_zoo - upstream training-data provenance is not independently verified; note that caveat before redistributing. Models are bundled/offline after setup, no runtime download.
- Enrollment is CLI-only: `python -m panelboss identity --name wife` captures one frame; `python -m panelboss identity` lists enrolled names; `python -m panelboss identity --name wife --remove` removes one. Embeddings live in %APPDATA%\PanelBoss\identity.npz as 128-d float32 L2-normalized vectors keyed by name - never images. Cosine threshold 0.363 with margin 0.05: an ambiguous second-best match yields no name.
- Presence push payload moved to VERSION 2 with seven keys always present: ts, state, source, score, reason, version, who. who is a JSON array of strings ([] when disabled or no match); reason "identity" is emitted when the who-set changes while state stays "present" carrying the FULL new set (case-insensitive dedupe); away always carries who [] and resets; heartbeats carry the last known who. 60 s present-recheck lag is unchanged.
- Recognition runs only on frames where the YOLO person detector already fired; identity build in the warm monitor is fail-open (presence and wake timing unchanged); identity failure logs and keeps last who.
## Doc impact
OPERATIONS must document the [identity] config keys and default-off consent, the two bundled models with their URLs, sizes, sha256 pins and licence/provenance caveat, the gitignored models\ directory, the three enrollment CLI commands, the identity.npz embedding store, and the presence push v2 wire contract (seven keys, always-present who, identity reason and dedupe, away who [], 60 s heartbeat lag) plus the fail-open and offline-test limits.
## Before -> after
presence push v1 six-key payload without who, no named-face identity -> v2 seven-key payload with always-present who and optional named-face identity events.
## Limits
Offline tests only (presence_identity_test.py and presence_push_test.py plus existing offline suites); no live camera or real photo enrollment tested - owner enrollment is first live use. SFace upstream training-data provenance unverified.
