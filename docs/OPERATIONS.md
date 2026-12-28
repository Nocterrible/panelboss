# PanelBoss — Operations

## Release version

Current release: **0.4.2** — `panelboss.__version__ = "0.4.2"`
(`panelboss/__init__.py:9`). The download CTA in `index.html:39`
points at `PanelBoss-0.4.2-user.msi` and reads "Download PanelBoss
0.4.2 (MSI)". Shipped as tag `v0.4.2` at `7f99d97` (ledger 3181).

Release history (each version once, in order):

- **0.3.9** — `PanelBoss-0.3.9-user.msi`; tag `v0.3.9` at `42100c7`
  (ledger 2143).
- **0.4.0** — `PanelBoss-0.4.0-user.msi`; tag `v0.4.0` at `cda9957`
  (ledger 2785). Presence push to LighterLeaf (below).
- **0.4.1** — `PanelBoss-0.4.1-user.msi`; tag `v0.4.1` (ledger 3048).
  Named-face identity and presence push v2 (below).
- **0.4.2** — `PanelBoss-0.4.2-user.msi`; tag `v0.4.2` at `7f99d97`
  (ledger 3181). Detection-tab faces flyout, multi-template identity
  store and default-off unknown-face shots (below).

## Presence push

PanelBoss is an HTTP client only, opt-in and default-off. The
`[presence_push]` section (`panelboss/config.py:400-407`) has exactly
`enabled = false` and `url = "http://127.0.0.1:8765/presence"` (whole
URL, no auth). There is no settings-UI checkbox: the owner enables it
by editing `%APPDATA%\PanelBoss\config.toml` and restarting. When
enabled, the app makes one opt-in POST per presence edge plus a 60 s
heartbeat to the configured URL (default loopback
`http://127.0.0.1:8765/presence`); default off sends no new traffic.

Wire v2 (`panelboss/presence_push.py:21`, `VERSION = 2`): every POST
carries exactly seven keys, always present — `ts` (ISO8601 UTC `Z`),
`state` (`present`/`away`), `source` (`panelboss`), `score` (0..1 or
null), `reason`, `version` (2) and `who` (array of strings). Reasons
are `camera`, `input`, `session_unlock`, `blind_fallback`,
`external_dark`, `startup`, `heartbeat` and `identity`.

Semantics: edge pushes on confirmed camera absence (existing idle /
absent-confirm hysteresis untouched), 300 s blinded-eye fallback, or
externally dark screens adopted; `present` on camera-confirmed wake,
input wake, self-woken screens and session unlock. One startup
snapshot when the app is ready, and a 60 s heartbeat
(`HEARTBEAT_SEC = 60.0`, `presence_push.py:23`) carrying the last
emitted state and score, continuing while paused/snoozed. An unknown
startup phase resolves to `present` (conservative: never darken lights
for a phase the app cannot prove); an actually-absent desk reaches
`away` through the normal camera or blinded-eye paths.

Delivery: a bounded 32-item daemon sender queue
(`QUEUE_MAX = 32`, `presence_push.py:25`) keeps the state loop
non-blocking; non-200 or connection failure is dropped with one
warning per episode, and there is no goodbye push on quit. Failed
EDGE pushes (camera, input, session_unlock, blind_fallback,
external_dark) are retried on the sender thread up to 3 attempts
(`EDGE_ATTEMPTS = 3`) 300 ms apart (`RETRY_DELAY_SEC = 0.3`) with the
same payload object and original `ts`; heartbeat/identity/startup
stay single-attempt, a newer payload supersedes a pending retry, and
a retry is dropped if the state moved. Every attempt logs one line
(`presence push sent` / `presence push failed`). No LighterLeaf
contract change in the retry wave.

## Presence identity

Named-face identity is default-off. The `[identity]` section
(`panelboss/config.py:409-416`) has `enabled = false`,
`threshold = 0.363`, `margin = 0.05` and `save_unknown = false`;
threshold clamps 0.05..0.95 and margin 0.0..0.5
(`normalize_identity`, `config.py:1550`). The owner edits
`%APPDATA%\PanelBoss\config.toml` and restarts, or uses the
Detection-tab faces flyout (below); thresholds/margins stay
config-only.

Bundled, sha256-pinned OpenCV Zoo models in the gitignored
`models\` directory, verified and downloaded by `scripts/setup.ps1:61-68`
(identity refuses missing, undersized or hash-mismatched files);
no runtime download:

- YuNet `face_detection_yunet_2023mar.onnx` — 232589 bytes, sha256
  `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`,
  MIT.
- SFace `face_recognition_sface_2021dec.onnx` — 38696353 bytes,
  sha256 `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79`,
  labelled Apache-2.0 upstream in opencv_zoo — upstream training-data
  provenance is not independently verified; check before redistributing.

Enrollment is CLI-only: `python -m panelboss identity --name wife`
captures one frame; `python -m panelboss identity` lists enrolled
names; `python -m panelboss identity --name wife --remove` removes
one (`panelboss/cli.py:206-207`, `_identity` at `:798`). Embeddings
live in `%APPDATA%\PanelBoss\identity.npz` as 128-d float32
L2-normalized vectors keyed by name — never images. Recognition runs
only on frames where the YOLO person detector already fired; the
identity build in the warm monitor is fail-open (presence and wake
timing unchanged) and identity failure logs and keeps the last `who`.

Presence push v2 `who`: always present (`[]` when disabled or no
match); reason `identity` is emitted when the who-set changes while
state stays `present`, carrying the full new set (case-insensitive
dedupe); `away` always carries `who []` and resets; heartbeats carry
the last known `who`. The 60 s present-recheck lag is unchanged.

### Faces flyout and unknown shots

The Detection tab has a "faces (who is here)" flyout button and
`FacesDialog` (`panelboss/ui/window/_faces.py:45`) letting the owner
toggle face recognition on/off live without a restart via a daemon
build worker; enrolled names with per-name template counts and a
remove action are listed, and enrollment from the camera uses a
pending frame capture rather than a live preview.

`identity.npz` is a multi-template store v2 (name -> `(n, 128)`
float32 unit-norm rows, max 5 templates per name with FIFO rotation,
name-level margin comparing best name vs runner-up name;
`panelboss/identity.py:40` `MAX_TEMPLATES_PER_NAME = 5`). CLI `--name`
adds another template and list shows `name (N)`. Thresholds (0.363)
and margins (0.05) stay config-only; the presence-push v2 payload
and its seven keys are unchanged.

`[identity].save_unknown` is default-off. When enabled, unknown-face
screenshots are saved as JPEG thumbnails in
`%APPDATA%\PanelBoss\unknown` with an atomic `index.json` (20 newest,
`MAX_SHOTS = 20`, `panelboss/unknown_faces.py:25`), dedupe by cosine
similarity, oldest pruned first; assigning or enrolling a saved shot
removes its file.

Unverified: offline tests only for both identity waves; no live
camera or real photo enrollment tested — owner enrollment and live
toggle are first live use. Retry timing was exercised with fake
clocks; live LighterLeaf round-trip not re-tested in the flyout wave.

## Logging — frame line

The per-poll camera `frame: present=%s score=%.2f` line
(`panelboss/state/_cams.py:289` `_log_frame`) speaks at INFO only on
a verdict change — the dedupe key is `(present, rounded score)`,
with no eye/`_vote_index` in the key — or when
`FRAME_LOG_HEARTBEAT_SEC` (60 s, `_cams.py:52`) has elapsed since
the last INFO frame line. Unchanged repeats go to DEBUG with the
` (unchanged)` suffix (`_cams.py:307`). Expect transition +
heartbeat, not one INFO line per poll.

Unverified: the Dec-24 log census behind this change (11,886 of
12,481 lines in one 5 h `panelboss.log.1`) is from the note; a live
log re-measure happens after the next boot on the new build.

## Update handoff

The detached update handoff bat (`update.APPLY`,
`panelboss/update.py:224`) is receipt-only: the first write after
line 1 is the `handoff started` receipt (`update.py:244`), every
other write is a `>>` receipt into the app's `update.log` or
`>nul 2>nul` — no bare stdout echoes. The frozen-branch handoff
spawn (`_msi_done`, `panelboss/ui/window/_general.py:610-614`)
pins the child's `stdin`/`stdout`/`stderr` to `subprocess.DEVNULL`,
so cmd never inherits the windowed parent's NULL handles.

Unverified: the live msiexec install path was not re-run; the
DETACHED spawn was exercised through the harness only (fake Popen,
InlineThread).
