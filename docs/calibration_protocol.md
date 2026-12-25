# Rebocap calibration protocol (captured from the Rebocap app, 2026-12-25)

Captured by running payloads inside the Rebocap app (`tools/rb_pyinject.py`)
that monkeypatched `ReadUtil.send_msg_list` / `broad_cast_msg_list` /
`send_one_frame` so `drive.Msg` encoders produced real frames without any USB
traffic (`analysis/payloads/rb_cal_01_frames.py` .. `rb_cal_04_crc_trans.py`,
outputs in `%LOCALAPPDATA%\Temp\rb_cal_0*.json`).

## Frame envelope

36-byte USB frame: `EA EA <32-byte body> AF AF`.

Host `MsgSync*` body header (pkg_type = 1 unless noted):

| body bytes | value |
|---|---|
| 0 | `pkg_type \| (cmd << 4)` (orientation uses pkg_type 7, cmd 0 → `0x07`) |
| 1 | 0 |
| 2 | `0xC8` (host id) |
| 3 | target tracker node 0..14 |
| 4..5 | msg id u16 LE with bit `0x8000` set |
| 6..7 | 0 |
| 8..9 | 0 for MsgSyncData/MsgSyncRGB (payload starts at 10); **trans payload starts at 8** |

`cmd` values (`MsgSyncDataCmd`): 1 ACC_OFFSET, 2 GYRO_OFFSET, 3 MAGNET_OFFSET,
4 RGB, 5 MERGE_MODE, 6 ACC_SCALE, 7 GYRO_SCALE, 8 MAG_SCALE.
10 = AHRS mode (`MsgSyncAHRSMode`, body[0] = `0xA1`, payload byte body[22] = selector;
`True` encodes as `10`, `False` as `0`).

## MsgSyncData (cmd 1,2,3,5)

| body bytes | field |
|---|---|
| 10..21 | 3 × float32 LE (`float_3`): offset vector for cmd 1/2/3, zeros for cmd 5 |
| 22 | merge_mode u8 (0..4; 4 = 9_AHRS_NEW is the normal mode) |
| 23 | 0 |
| 24..27 | scale float32 LE: 1.0 for cmd 1/2/5, `mag_scale` for cmd 3 |
| 28 | mag_reject u8 (only cmd 5) |
| 29 | 0 |
| 30..31 | CRC16 u16 LE, **only for cmd 5** (zero for cmd 1/2/3/4) |

CRC16: CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, xorout 0)
over body bytes `[0, 2, 3, 4, 5, 10..29]` in that order (25 bytes; body[1],
body[6..9] excluded). `drive.Msg._rf_cmd_crc16(payload, chip_id_format=False)`.

Examples (body hex):
- merge mode 4, node 3: `5100c80301800000000000000000000000000000000004000000803f0000c7e3`
- mag offsets, node 0, scale 2.0862: `3100c80004800000000058cd2942afc2604135e9c0c100004d84054000000000`
- RGB: body[0]=0x41, rgb at body[29..31].

## MsgSyncDataTrans (cmd 6,7,8)

Body[8..31] = 12 × uint16 LE words: 3×3 positive-half matrix row-major (9) then
the 3 diagonal entries of the negative-half matrix.

Observed encoder mapping (verified against all captured values):
- diagonal indices 0,4,8,9,10,11: `0` if x < 0.88 else `trunc((x - 0.85) * 150000)`,
- off-diagonal indices 1,2,3,5,6,7: `trunc(float32(x + 0.2) * 150000)` in double,
- clamp 0..59999. (Around identity, values differ from the app's bytes by at most 1 LSB.)

Example identity cmd 6 node 3:
`6100c80301800000e357307530753075e357307530753075e357e357e357e357`.

## MsgSyncOrientation (pkg_type 7, cmd 0 → body[0]=0x07)

body[11]=0x24, body[12..23]=0, **body[24..27] = acc_norm float32**, **body[28..31] = mag_norm float32**.
Verified by constructing `MsgSyncOrientation(3, id, mag_norm=7.0, acc_norm=3.0, target, 7)`:
vars `acc_mag_norm = [3.0, 7.0]` and body[24..27]=3.0, body[28..31]=7.0.
`ReadUtil.send_reset_orientation({node: (a, b)}, cancel_event)` builds
`acc_mag_norm = [a, b]`, i.e. the tuple is **(acc_norm, mag_norm)** and `a` goes to
body[24..27], `b` to body[28..31].
Example node 0, msg 0x800f, (1.0, 2.0):
`0700c8000f800000000000240000000000000000000000000000803f00000040`.
Semantics in tracker firmware not yet verified (not exposed in SlimeVR UI).

## Anti-magnetic strength (send_update_mag_reject) and AHRS mode

Captured from `ReadUtil.send_update_mag_reject(value, target_nodes)` (value must be
1..40; 0 and >40 assert in the app):

- It does NOT use cmd 5. It re-sends **MAG_OFFSET (cmd 3)** with the node's *current*
  mag offset and `mag_scale`, `merge_mode=0`, and `body[28] = 41 - value`
  (e.g. value 12 → 29; value 39 → 2; value 40 → 1). Other bytes unchanged from
  `send_mag_offsets` (body[22]=0, body[23]=0, scale at 24..27, body[29]=0, no CRC).
- Therefore changing anti-magnetic strength safely requires knowing the node's current
  mag offsets/scale (obtained from tracker calibration frames, or from running our own
  magnetometer calibration so the last applied values are known).
- `send_update_use_legacy_ahrs(True/1/10, nodes)` → `MsgSyncAHRSMode` (cmd 10, body[0]=0xA1)
  with body[22]=10; `False/0` → body[22]=0.
- AHRS merge modes (cmd 5 MsgSyncData, scale 1.0, mag_reject 0, CRC): 0 = 9-axis,
  1 = 6-axis, 2 = 3-axis (gyro only), 3 = 6-axis new, 4 = 9-axis new (normal).

## Rebocap app calibration flows (from analysis/decomp_app_report.md §6)

- **Gyro/acc** (`UiManager.calibrate_gyro_async`): collects `get_hist(Acc/Gyro/OriginGyro)`,
  selects stable samples, computes offsets/scales, sends `send_gyro_offsets` (cmd 2),
  `send_gyro_trans` (cmd 7), `send_acc_offsets` (cmd 1), `send_acc_trans` (cmd 6).
  Gyro calibration data is in remapped axes `(g.y, g.x, -g.z)` (native applies that
  remap before subtracting `gyro_offset` and applying `gyro_trans`).
- **Magnetometer** (`UiManager.calibrate_magnet_async`): collects `get_hist(Mag/OriginMag/Acc)`,
  fits ellipsoid hard/soft iron (`drive.cal_util.ellipsoid_fit`), sends
  `send_mag_offsets(offsets, mag_norm_scale)` (cmd 3) and `send_mag_trans(trans)` (cmd 8).
  Native applies `mag = trans_pos_or_neg * (raw - mag_offset) * 0.0015`,
  `mag_norm = |mag| * mag_scale` (factory `mag_scale` ~1.98–2.20).
- **AHRS / anti-magnetic**: `send_update_mag_reject(value, nodes)` (MsgSyncData cmd 5
  with `mag_reject_value`), `send_update_use_legacy_ahrs`, merge modes 0..4.
- **Pose calibration** (A/T-pose, UCS) is host-side only (`worker.update_setting`),
  no tracker command.

## What SlimeVR now implements (native, in RebocapTrackerManager/RebocapCalibrator)

- `RebocapMessages.kt`: byte-exact encoders for MsgSyncData (offsets, merge mode,
  RGB), MsgSyncDataTrans, MsgSyncOrientation, MsgSyncAHRSMode; CRC16; verified
  against 20 captured frames.
- `RebocapCalibrator.kt`:
  - `POST /rebocap/calibrate?type=gyro&node=N&seconds=6` → averages raw gyro int8
    from 0x09/0x19 frames (remapped y,x,-z) and sends GYRO_OFFSET (cmd 2).
  - `POST /rebocap/calibrate?type=mag&node=N&seconds=20` → collects raw mag from
    un-whitened 0x18 frames, fits ellipsoid (mean-centered 9-parameter LSQ, 3×3
    Jacobi eigendecomposition, symmetric square root), sends MAG_OFFSET (cmd 3,
    offset + mag_scale) and MAG_SCALE (cmd 8, soft-iron matrix × mean radius).
    mag_scale = 1/(0.0015 × radius) so native mag_norm ≈ 1.0 like the app.
  - `GET /rebocap/calibration` → active task + last results per node.
  - `POST /rebocap/ahrs?node=N&mode=0..4` → merge mode; `&legacy=0|1` → legacy AHRS selector.
  - `POST /rebocap/antimag?node=N&value=1..40` → re-sends MAG_OFFSET with the last
    magnetometer calibration written by our mag calibration and `mag_reject=41-value`
    (returns 409 if no mag calibration is known for that node yet).
- GUI (TrackerSettings.tsx): buttons "Calibrate gyro (hold still)" and
  "Calibrate magnetometer (rotate)" + live progress/result.

## Live tests (2026-12-25)

- Gyro calibration node 0, 6 s stationary, 252 samples → offset
  `[1.052, -5.317, 1.008]`, matching the app's factory offset
  `[1.215, -5.446, 0.977]` (validates axes/units/frame).
- Mag calibration on a stationary tracker (3 s, 180 samples) → correctly rejected
  ("need richer rotation") and sent nothing.
- `/rebocap/ahrs?node=0&mode=4` and `&legacy=0` accepted and logged; trackers stayed OK.
- `/rebocap/antimag` without a prior mag calibration → HTTP 409 as designed.

## Identify + all-tracker calibration + tap gestures (added 2026-12-25)

- `POST /rebocap/identify?node=N&seconds=8` blinks that node's LED red/blue at ~4 Hz
  (server overrides the colour in the RGB loop without saving it; when it ends the
  saved colour from `rebocap-rgb.txt` is restored). GUI: **Identify (blink)** button
  next to Apply in the Rebocap card of Tracker Settings.
- `POST /rebocap/calibrate?type=gyro|mag&node=-1&seconds=S` calibrates all nodes;
  calibrator now also stores an aggregate summary under key `-1` in the status JSON.
  GUI: home screen panel "Rebocap calibration (all trackers)" shown when any Rebocap
  device is present, with gyro (8 s, hold still) and magnetometer (25 s, rotate)
  buttons. Live test: gyro all → 6/6 trackers OK.
- Tap gestures: Rebocap's app detects taps **host-side** from accelerometer data
  (`TapDetectionManager`, parameters sensitivity 1.1, min 180 ms, max 350 ms,
  impact_limit 2.0, posture filter 15°/0.5 s); the trackers do not send tap events.
  SlimeVR has its own accelerometer-based tap detection (`TapDetectionManager`:
  default chest = yaw reset with 2 taps, left upper leg = full reset with 3 taps,
  right upper leg = mounting reset with 3 taps, enabled by default).
  We now create Rebocap trackers with `hasAcceleration = true` and feed them
  gravity-removed linear acceleration in g every 0x18 frame:
  raw accel body axes remapped `(y, x, -z) * 0.00024414435 g/LSB`, minus
  `R(q)^T * (0, +1, 0)`. `/rebocap/status` exposes `linAccelG` for verification
  (≈0.01 g at rest). TapDetection logs `[TapDetection] Tap n/m on <tracker>` and
  `[TapDetection] m taps completed on <tracker>, triggering action`.

## Tracker power / wake / RF power (captured 2026-12-25)

- **Shutdown**: `MsgSyncShutDown` pkg_type 7, cmd 0 → `body[0]=0x07`, `body[3]=node`,
  `body[4..5]=msg id LE` (plain, no 0x8000), `body[11]=0x00`, `body[12]=shutdown_sec` (0),
  rest zero. `ReadUtil.send_shutdown([nodes])` uses `restart=False, shutdown_sec=0`
  (and target `0xFF` for `None`). Live test on node 3: frames stopped immediately.
  A fully shut-down tracker needs a physical power cycle in our test (restart,
  heartbeat and zero-payload `0x20` did not revive it within a few seconds).
- **Restart**: same frame with `body[11]=0x23` (`ReadUtil.send_restart([nodes])`).
- **Host heartbeat / wake_up**: pkg 7 cmd 2 → `body[0]=0x27`, broadcast target
  `0xC8`, `body[11]=0`, `body[12]=180` (0xB4). This is what the app sends
  periodically and as `send_host_shutdown`; it keeps paired trackers streaming.
- **Activate node**: `0x20` (`body[0]=0x20`, `body[2]=0xC8`, `body[3]=node`,
  `body[4..5]=msg|0x8000`, `body[10..29]=20-byte payload`, `body[30..31]=0`).
  App startup sends random-looking 20-byte payloads per node; per early notes a
  zero payload wakes an ordinary sleeping tracker. Captured payloads:
  node 4: `fe202426282a7472f2f39d62dd2e00000000565c5f62`,
  node 7: `b4d4dadee3e704ad1d83152ca2a100000000262d3338`.
- **RF power**: `MsgSyncRFPower` pkg_type 1, cmd 9 → `body[0]=0x91`,
  `body[4..5]=msg|0x8000`, `body[23]=wire value`. `ReadUtil.send_update_rf_power(show)`
  accepted `show` in −2..18 in a live probe and sends `wire = 28 − show`
  (0→28, 1→27, 10→18, 18→10; assertions for ≥19). App config stores
  `rf_power_level` = wire value, default 18 (= show 10).

## Node-ID change — working protocol (verified live 2026-12-25)

The earlier `body[10]=0xAE` "signed" variant is a separate authenticated path and is
NOT the normal ID-change command. The **normal variant** uses a CRC-16 at
`body[30..31]` and is unauthenticated; live tests changed node 7 → 8 and then back
8 → 7 (tracker immediately appeared under the new ID and persisted it).

32-byte body (send as `EA EA | body | AF AF` to dongle EP 0x05):

| offset | value |
|---|---|
| 0 | `0x23` |
| 1 | `0x00` |
| 2 | `0x00` (free) |
| 3 | current/old tracker ID 0..14 |
| 4..9 | 0 |
| 10 | `0x00` (normal variant; `0xAE` selects the other authenticated path) |
| 11..13 | 0 |
| 14 | new tracker ID 0..14 (must not collide) |
| 15 | `(0x23 + sum(body[2..14])) & 0xFF` (additive checksum) |
| 16..29 | 0 |
| 30..31 | CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, non-reflected, xorout 0) over `body[0], body[2..5], body[10..29]` (i.e. all offsets 0..29 except 1 and 6..9), little-endian |

Tracker side (firmware v19): runtime config record at `0x80640`, runtime ID at
`0x80648`, persistent record at flash `0x8F000`, ID at `0x8F008` (record size 16,
magic `0xEA3B80AC`); new ID clamped to ≤14, TDMA slot parameter recalculated as
`(newId + 1) % 15`, configuration dirty flag set and saved to flash. Survives power
cycling. Default/fallback ID sources: `0x8617C` and default 14 if records invalid.
The dongle forwards tracker-targeted frames (`body[3] < 0xC8`) via its generic path.

Python generator:

```python
from binascii import crc_hqx

def change_tracker_id(old_id, new_id):
    b = bytearray(32)
    b[0] = 0x23; b[3] = old_id; b[14] = new_id
    b[15] = (b[0] + sum(b[2:15])) & 0xFF
    data = bytes(b[i] for i in range(30) if i != 1 and not 6 <= i <= 9)
    b[30:32] = crc_hqx(data, 0xFFFF).to_bytes(2, "little")
    return b"\xea\xea" + bytes(b) + b"\xaf\xaf"
```

SlimeVR implementation: `RebocapMessages.nodeIdChange(old, new)` sends this frame
three times ~70 ms apart; `RebocapTrackerManager` detects the node's `0x09/0x19`
chip-id frames under the new ID, migrates NodeState/tracker/device ID/LED config,
and reports the result via `GET/POST /rebocap/nodeid`. Verified via the API:
`POST /rebocap/nodeid?node=7&new=8` → result ok, nodes `0,1,2,3,4,8`; then
`POST ...?node=8&new=7` → restored `0,1,2,3,4,7`.

## Remaining parity gaps

- Accel/gyro **transformation-matrix** calibration (`UiManager.calibrate_gyro_async`):
  the app's Nuitka Python computes offsets and trans matrices from stable histories
  (`get_stable_avg`, `origin_gyro_norm`, `acc_deviation`, `gyro_deviation`, ...);
  exact formulas not yet recovered. We only update the gyro zero-rate offset and leave
  factory acc/gyro trans matrices untouched.
- Orientation reset (`MsgSyncOrientation`) is encoded but its tracker semantics/norms
  are not verified and not exposed.
- Anti-magnetic strength currently only works after our own mag calibration has stored
  the node's offsets/scale; parsing the tracker's calibration frames (0x1a/0x2a/0x3a/0x4a)
  would allow it from startup.

## RF communication channel (verified vectors + app frame)

The Rebocap app supports two RF channel vectors (`MsgSyncFreqNodeId`, cmd=1, pkg=3 -> type `0x13`):

| channel | freq vector | receiver class-D RF vector |
|---|---|---|
| Default channel | `[0, 40, 80, 0]` | `00 28 50 00` |
| Channel 1 | `[27, 30, 76, 27]` | `1b 1e 4c 1b` |

Captured app encodings (plain msg id, no work bit):

- dongle-local (`ReadUtil.update_host_freq`): `13 00 c8 c8 <msg_lo> <msg_hi> 00 00 00 00 <f0 f1 f2 f3> 0f <chk> 60 00 ...`, where `body[3]=0xC8`, `body[14]=0x0F`, `body[16]=0x60` (freq_offset=96, target_rssi=None), `body[15]=(0x13+sum(body[2..14]))&0xFF`.
- trackers (`ReadUtil.update_freq`): identical frame but `body[3]=0xFF` (RF broadcast to all trackers); example channel 1, msg id 6: `1300c8ff0600000000001b1e4c1b0f8f60000000000000000000000000000000`.

Switch procedure: send the tracker broadcast first while the dongle is still on the old channel, then the dongle-local update, so both sides move together. If no tracker is connected only the dongle changes (mismatch); switch back or use Default channel. SlimeVR implements this as `GET/POST /rebocap/channel` plus Home-panel buttons; readback comes from class-D `rfVector`.
