# Rebocap orientation reset (`0x07 ... body[11]=0x24/0x25`) — firmware + app + live-test report

Date 2026-12-25. Scope: `decrypted/firm_19.bin` (tracker FW v19), live Rebocap app
(`C:\Program Files (x86)\Rebocap\rebocap.exe`) via `tools/rb_pyinject.py`, and a controlled live
dongle test on nodes 0/1/2/3/4/7 with `tools/rebocap_usb.py`.
See `analysis/decomp_power_controls.md` for the power-command family, `analysis/calibration_protocol.md`
for the frame encoding, and `analysis/decomp_app_report.md` / `analysis/decomp_native_report.md`
for the surrounding app/native architecture.

**Bottom line:** `0x24` and `0x25` are the same command. The two floats are **positive scale /
normalisation factors** used to re-seed the tracker orientation from its current accelerometer and
magnetometer vectors (`acc_norm=1.0`, `mag_norm≈1/‖Mag‖`, normally ≈`mag_scale` ≈2.0). It performs a
**full orientation re-initialisation (level + heading), not a gyro-bias or calibration change, not yaw-only,
and not persisted**. The app calls it during pose calibration via
`PoseManager.pose_calibrate_async_exec` → `ReadUtil.send_reset_orientation({node: [1.0, mag_norm]})`, after
temporarily switching trackers to legacy 9-axis merge mode. Zero or negative factors produce a wrong
(fallback or upside-down) orientation but are recoverable by sending a normal positive reset.

---

## 0. Proven vs. inferred at a glance

| Claim | Status |
|---|---|
| `body[0]=0x07`, `body[3]` = own node or `0xFF`, `body[11]=0x24/0x25`; `body[24..27]`=first float (`acc_norm`), `body[28..31]`=second float (`mag_norm`) | **Proven** static (FW + app encoding) and live |
| `0x24` and `0x25` do exactly the same thing in FW v19 | **Proven** static: sub-code in `a5` is computed but never stored/used; both write the same two floats; live `0x25` test on node 1 jumped/reset exactly like `0x24` |
| Reset cancels any pending power action (`ctx[0]=0`) and does not reboot/halt | **Proven** static + live (trackers stayed streaming) |
| Floats land at `gp-1956 = 0xE008005C` and `gp-256 = 0xE0080700` (GP base is `0xE0080800`, not `0xE0080794`) | **Proven** static (corrected Andes SWGP decode + boot GP setup) |
| No flash write / not persisted across power cycle | **Proven** static (only two RAM stores; no flash-call path) |
| No direct reader of either address exists in the visible `firm_19` image | **Proven** by exhaustive scan of all GP-relative and absolute load forms; **inferred** consumer is the external `0x2000xxxx` ROM/library parameter block (or indirect) |
| Reset changes only heading/yaw, not roll/pitch | **Disproved** as a general statement: with positive `acc_norm` tilt is preserved because the tracker was already gravity-aligned; with `acc_norm=0` tilt also changed (to a fixed fallback orientation) → the reset re-seeds full orientation |
| Reset derives orientation from current acc + mag (full re-level + heading) | **Behaviourally proven** by live tests; exact internal algorithm (TRIAD vs re-init of the complementary filter) **inferred** |
| Positive magnitude of `acc_norm` / `mag_norm` is irrelevant (only sign/non-zero matters); negative flips, zero degenerates | **Proven** live (acc 0.5/1/2, mag 0.5/2/5 gave identical orientation; 0 and negative broke it) |
| App caller is `PoseManager.pose_calibrate_async_exec` and it sends `[1.0, ≈1/‖Mag‖]` per alive node | **Proven** live stack capture + numeric correlation; exact sample window used for `‖Mag‖` is **inferred** |

---

## 1. Firmware side (`firm_19.bin`)

### 1.1 GP base correction and addresses

Reset code at file `0x6c`:

```
0x6c: auipc gp, 0xe0080      ; PC 0x6c + 0xE0080000 = 0xE008006C
0x70: addi  gp, gp, 0x794    ; gp = 0xE0080800
```

The older report's `gp = 0xE0080794` omitted the `PC` contribution. **All GP-relative offsets are
unchanged, but absolute addresses are +0x6c from the old report.** Therefore:

* `gp-1956` = **`0xE008005C`** — in `.data` (copied at boot from flash `0x104EC..0x1058F`); initial word
  from flash `0x10548` is `0x4415F852` = `599.88f` (value before any reset; apparently unused default).
* `gp-256` = **`0xE0080700`** — in `.bss` (zeroed by boot loop `0xE00800A8..0xE0080CC0`); initial value `0.0f`.

Note: `decomp_riscv.py` in this repo still mis-classifies some Andes GP stores as `INVALID32` because it
tests `bits[15:13]` instead of the real custom-1 opcode field `bits[14:12]`. The real SWGP words here are:

* `0x2f0a: 0x84dfcfab` → `SWGP a3, gp-1956` (rs2=bits24..20=`a3`, imm fields → `-1956`)
* `0x2f14: 0xf0cfc1ab` → `SWGP a2, gp-256`

### 1.2 Handler `0x2ec0..0x2f26` (`body[0]` low nibble 7)

Dispatch (RX ISR at `0x27c4`): `body[0]` low nibble `7` → `0x2ec0`; `a5` = low nibble, `s7` = `body[3]`
target, `s8` = own node id, `s0` = RF packet buffer (`pkt[4+k]=body[k]`).

```
2ec0: beqc a5, 7, 0x2ec8          ; only low-nibble 7
2ec4: j    0x2954                 ; else exit
2ec8: beq  s7, s8, 0x2ed4         ; target == own node
2ecc: li   a5, 0xff
2ed0: bne  s7, a5, 0x2954         ; OR target == 0xFF (broadcast accepted!)
2ed4: li   a4, 1
2ed6: lbugp a5, gp-3666           ; a5 = pointer to power/fusion context
2eda: sb   a4, 0(a5)              ; ctx[0] = 1  (default power action = shutdown!)
2ede: lbu  a4, 0xf(s0)            ; a4 = body[11]
2ee2: beqc a4, 0x23, 0x2f1c       ; 0x23 -> restart action = 2
2ee6: a3 = (a4 - 0x24) & 0xff
2eee: a2 = 1
2ef0: bltu a2, a3, 0x2954         ; if body[11] not in {0x24,0x25}: return with ctx[0]=1 => SHUTDOWN
2ef4: sb   zero, 0(a5)            ; ctx[0] = 0  (cancel power action)
2ef8: li   a5, 2
2efa: bnec a4, 0x24, 0x2f00
2efe: li   a5, 1                  ; sub-code: 1 for 0x24, 2 for 0x25  (DEAD: a5 never used/stored)
2f00: lbugp t4, gp-3698           ; dead byte load
2f04: lui  a4, 0x80               ; dead constant 0x80000
2f08: lw   a3, 0x1c(s0)           ; body[24..27] = float #1  (app: acc_norm)
2f0a: SWGP a3 -> gp-1956          ; RAM[0xE008005C] = float #1
2f0e: lw   a2, 0x20(s0)           ; body[28..31] = float #2  (app: mag_norm)
2f10: sw   s1, 0(s3)              ; update last-RX timestamp
2f14: SWGP a2 -> gp-256           ; RAM[0xE0080700] = float #2
2f18: j    0x2958                 ; epilogue
2f1c: li   a4, 2
2f1e: sb   a4, 0(a5)              ; restart action = 2
```

Consequences:

* Target must be the tracker itself or `0xFF`; `body[3]=0xFF` broadcasts the orientation reset to all
  trackers (same broadcast hole as shutdown, but non-destructive).
* **Safety:** if `body[11]` is anything other than `0x23/0x24/0x25` the handler leaves `ctx[0]=1`, which the
  fusion task interprets as **shutdown**. Any host builder must set `body[11]=0x24` exactly and zero
  `body[12..23]`.
* `0x24` vs `0x25`: identical. The only difference is `a5=1` vs `a5=2`, and `a5` is overwritten/never read
  afterwards. Both cancel the pending power action and store the same two floats. App uses `0x24`.
* No other fields are read: `body[12..23]` are ignored; no checksum on this frame.
* No persistence: the handler touches only `ctx[0]`, the two RAM floats, and the last-RX timestamp. Nothing
  calls the flash writer (`0x564c`/`0x20004844`) on this path. A power cycle clears/reinitialises the values.

### 1.3 Where are `gp-1956` / `gp-256` read?

I scanned the whole `firm_19.bin` (including the ILM-copied regions) with a corrected decoder for every
Andes GP load/store class (`LBGP/LBUGP/LHGP/LHUGP/LWGP/LWUGP/SWGP/SHGP/SBGP/ADDIGP`), including byte/halfword
overlaps, plus standard `LUI/AUIPC` address materialisation. Result:

* `0xE008005C` (`gp-1956`): **only writer** `0x2f0a`; no direct reader.
* `0xE0080700` (`gp-256`): **only writer** `0x2f14`; no direct reader.

There is also no `addigp`/`addi`/`lui` in the visible image that produces a pointer to either address, and no
absolute RAM constant for them in the image (the only RAM constants are the boot copy setup at `0x152..0x180`).
The nearby `.data` block `0xE008003C..0xE0080058` (e.g. `-0.166667`, `0.00833198`, `-0.000194956`, `1.0`,
`-0.5`, ... and `599.88f` at `0xE008005C` itself) likewise has no visible direct reader; several other words
in that block (`0xE008008C..0xE0080098`) are read only by a few hardware/RF-setup functions
(`0x6a90`, `0xcc1e`, `0xcc52`, `0xd606`, `0xd69a`).

**Inference (not statically provable from `firm_19.bin`):** the block is a shared RAM parameter area for the
external low library at `0x2000xxxx` (ROM/SDK image not present in the repo, per `decomp_flash_access.md`), or
the values are consumed by an indirect pointer/hardware path only present there. The live tests in §3 show
that the values definitely affect the tracker's orientation algorithm, so they are not dead stores.

No gyro-bias, offset, matrix calibration, node ID, or flash config is touched by this command.
The reset also does not change the merge/AHRS mode; that is controlled separately by `0x51` (`MsgSyncData`
merge mode) / `0xA1`.

---

## 2. App side (live Frida introspection, Rebocap 3.4.1)

### 2.1 Caller and call sequence

Injected payloads (`analysis/payloads/rb_or_*.py`) wrapped `ReadUtil.send_reset_orientation` and the
`PoseManager` calibration methods, patched all `ReadUtil.send_*`/`send_one_frame`/`change_and_verify_merge_status`
calls to log-only no-ops (so no USB traffic was generated), and drove the Qt main thread with a queued signal
into `PoseManager.pose_calibrate()`, clicking the modal "Sensor calibration" prompt's **Skip** button via
`QMetaObject.invokeMethod(..., "click", Qt.QueuedConnection)`.

Observed call sequence (thread `ThreadPoolExecutor-1_0` inside `CalibrationSession.run`, mode `0` /
PC, `adaptive=false`):

```
pose_calibrate() -> UiManager._pose_sensor_calibration_preflight -> _begin_pose_calibration(0)
CalibrationSession.run(0, {...}) -> PoseManager.pose_calibrate_async_exec(...)
  @1474: ReadUtil.change_ahrs_to_9axis(alive_nodes)
         -> change_and_verify_merge_status(alive_nodes, 0)
         -> MsgSyncData merge_mode=0 (MERGE_MODE_9_AHRS) per node, verified via State.MergeStatus
  @1482: ReadUtil.send_reset_orientation(node_data_dict, cancel_event)
  (on abort/recovery) ReadUtil.restore_merge_statuses({node: prior_merge_mode, ...})
```

* Captured stack for the call: `send_reset_orientation` ← `pose_calibrate_async_exec@1482` ←
  `CalibrationSession.run@111`.
* `node_data_dict` at the call was, exactly (one run):

  ```
  {0: [1.0, 2.1546137994064583],
   1: [1.0, 2.0393158552304946],
   2: [1.0, 2.033034661116377 ],
   3: [1.0, 1.8754042066103878],
   4: [1.0, 2.017677693337143 ],
   7: [1.0, 3.617452382071536 ]}
  ```

  A previous run gave slightly different live values (`2.1544, 2.0376, 2.0354, 1.8812, 2.0332, 3.6266`) —
  it is computed from live data at call time. Note `msg_id`/cancel event were as passed by `ReadUtil` (the
  second positional argument here was an empty dict in one run / a `threading.Event` in another); only the
  first argument is the values dict.
* The **"Reset Yaw"** (`pushButton_38`, `pushButton_29`) and **"Reset Origin"** (`pushButton_31`) buttons do
  **not** call `send_reset_orientation` (clicked and logged: zero calls). Those are host-side pose operations.
* `PoseManager` keeps `node_reset_data_dict` and `CalibrationRecovery.restore` has locals
  `prior_reset_data, reset_nodes, restore_data`; `PoseManager._capture_calibration_record()` snapshots
  `node_reset_data_dict`. So the reset values are part of the pose-calibration recovery/cache record.

### 2.2 What are the two values?

`MsgSyncOrientation(node_id, msg_id, mag_norm, acc_norm, target, pkg_type=7)` encodes
`body[24..27]=acc_norm`, `body[28..31]=mag_norm`; `ReadUtil.send_reset_orientation` unpacks
`nodes_data_dict[node] = (acc_norm, mag_norm)`.

From the captured values and simultaneous live sampling of the native core (`get_hist`, `get_slow_update_msg`,
`get_state().mag_scale`):

* **First value `acc_norm` = `1.0` constant** (exactly `1.0` for every node in every captured call, even
  though live `‖Acc‖` was `1.003–1.004 g`). So it is the nominal gravity/accel scale factor (1 g).
* **Second value `mag_norm` = inverse of the calibrated magnetometer vector magnitude**:
  * `HistType.Mag` is the calibrated field in native units (`0.0015 × trans·(raw−offset)`), with typical
    per-node `‖Mag‖` 0.28–0.53.
  * For every node, `mag_norm_sent × ‖Mag_avg‖ ≈ 1.000` (measured: node0 `2.1546×0.4641≈1.000`,
    node1 `2.0393×0.4903≈1.000`, node2 `2.0330×0.4919≈1.000`, node3 `1.8754×0.5332≈1.000`,
    node4 `2.0177×0.4956≈1.000`, node7 `3.6175×0.2764≈1.000`).
  * Equivalently `mag_norm_sent ≈ mag_scale / mag_norm_avg`, where `SlowUpdateMsg.mag_norm_avg = ‖mag_avg‖ ×
    mag_scale` (`node0: mag_scale 2.027, mag_norm_avg 0.940 → 2.156`; `node7: 1.253 / 0.344 → 3.64`).
  * Thus for a well-calibrated node (`mag_norm_avg≈1`), `mag_norm ≈ mag_scale ≈ 2.0`; if the node's mag
    calibration leaves `mag_norm_avg` off 1.0 (node 7 in our run: `mag_scale=1.25`, `mag_norm_avg=0.34`), the
    app sends the larger correction `≈3.62` so the tracker sees unit field norm.
  * It is **not** `get_stable_mag_norm()`: that static helper returns an integer (`round(mean‖vec‖×100)`) and
    was not called on this path (wrapped, zero calls). The exact averaging window/selection used by
    `pose_calibrate_async_exec` for `‖Mag‖` (likely `get_hist(Mag, N)` stable average or the slow-update
    average) could not be recovered from compiled Nuitka locals; the formula above is established to
    ~0.1% across all six nodes.
* App varnames in `pose_calibrate_async_exec` are `node_data_dict, node, hist_mag, valid_mag, mag_norm,
  mag_axis, magnitude, suc, failed_nodes, ...`, consistent with building `{node: [1.0, 1/‖Mag‖]}` from live
  magnetometer history.

### 2.3 Why does the app switch to 9-axis mode first?

At `pose_calibrate_async_exec@1474` it calls `change_ahrs_to_9axis(alive_nodes)` →
`change_and_verify_merge_status(nodes, 0)` (MsgSyncData cmd 5, merge_mode `0` = `MERGE_MODE_9_AHRS`,
scale 1.0, CRC) before resetting orientation. Normal steady-state mode on these trackers was `4`
(`9_AHRS_NEW`). In our live test, reset sent while trackers were in mode 4 still worked (quaternion jumped and
reset correctly), so mode 0 is **not a hard prerequisite** for the reset command itself; it is part of the
app's pose-calibration procedure (and the app restores prior merge modes afterwards). For app-parity one may
temporarily switch to mode 0 and restore mode 4, but for a simple SlimeVR "Reset orientation" control it is
optional (and extra mode traffic can be skipped).

---

## 3. Live behaviour test (dongle, nodes 0/1/2/3/4/7, app closed)

Method: opened the dongle with `tools/rebocap_usb.py`, sent periodic `0x27` wake frames, un-whitened `0x09`
chip IDs + `0x18` IMUs using `verify_whiten.py:unwhite()`, captured quaternion `(W,X,Y,Z)` and raw acc/mag at
~60 Hz, sent one reset frame per test, and compared pre/post quaternion, gravity tilt (`R(q)^T·ẑ` body vector),
and stability. No power/restart frames were involved.

Frames sent: `EA EA | 07 00 C8 <node> <msgid lo> <0x80|hi> 00 00 00 00 00 24 00 ... 00 <float32 acc_norm> <float32 mag_norm> | AF AF`
(example node 0, msg 0x8001, `1.0, 2.0`:
`0700c800018000000000002400000000000000000000000000803f00000040`).

| Test | Node | `acc_norm`, `mag_norm`, code | Observed |
|---|---|---|---|
| Standard first reset | 0 | `1.0, 2.0`, `0x24` | Quaternion jumped **30.5° in one frame (~10–20 ms)**, then stable. Gravity tilt (`up_body`) unchanged to <0.01°. |
| Repeat same reset | 0 | `1.0, 2.0`, `0x24` | Idempotent (<0.1° change) — resets to the same orientation. |
| `0x25` instead of `0x24` | 1 | `1.0, 2.0`, `0x25` | Jump **68.8°**, tilt unchanged, stable. Same semantics as `0x24`. |
| Positive magnitude changes | 0 | `1.0, 0.5` / `1.0, 5.0` / `1.0, 2.0` | All three give the **same** final orientation (<0.1°); `mag_norm` positive magnitude is irrelevant. |
| Acc magnitude changes | 1 | `2.0, 2.0` / `0.5, 2.0` / `1.0, 2.0` | All three give the same final orientation (<1°), tilt unchanged; positive `acc_norm` magnitude is irrelevant. |
| Zero mag | 3 | `1.0, 0.0`, `0x24` | Jump **99°**, still level (tilt preserved) but heading falls back to a different level orientation (not the normal mag-derived heading). |
| Both zero | 2 | `0.0, 0.0`, `0x24` | Jump **178.3°** to fixed fallback quaternion `(0.7071, 0, 0, -0.7071)` (raw int16 `(21213,0,0,-21213)`); **tilt no longer matches gravity** (`up_body` flipped from −Z to +Z). |
| Negative factors | 4 | `-1.0, -2.0`, `0x24` | Jump **180°**, orientation **upside down** (gravity/up vector inverted); still streaming. |
| Recover after zero/negative | 2,3,4 | `1.0, 2.0`, `0x24` | All three returned to a sane level/orientation within ~0.3 s (node2 jumped 178° back; node4 180° back; tilt correct). No power cycle needed. |

Interpretation of observations:

* With positive factors the tracker is re-seeded to an orientation consistent with current gravity and
  magnetic field: gravity tilt is preserved when already level, yaw changes to the acc+mag-derived heading.
  Positive scalar multipliers cancel out in normalisation, so only their sign/non-zero status matters.
* The factors multiply (or normalise) the accelerometer and magnetometer input vectors before the
  orientation is re-derived: negative `acc_norm` flips gravity → upside-down; negative `mag_norm` flips
  heading; zero removes a vector → fallback/fixed orientation. This is **full orientation re-initialisation**
  (level + heading), not yaw-only (zero `acc_norm` changed tilt too).
* Effect is immediate (one `0x18` frame), RAM-only; trackers continue streaming and are recoverable with a
  normal positive reset.

---

## 4. Recommendation for SlimeVR

### 4.1 Frame to send

```
36-byte USB frame: EA EA | body[32] | AF AF
body[0]  = 0x07                 (pkg_type 7, cmd 0)
body[1]  = 0x00
body[2]  = 0xC8                 (host id)
body[3]  = target node 0..14, or 0xFF for broadcast
body[4]  = msg_id & 0xFF        (use 0x8000 | seq, like other host frames)
body[5]  = 0x80 | (msg_id >> 8)
body[6..10] = 0
body[11] = 0x24                 (orientation reset; NEVER 0x23 or anything else unless power command intended)
body[12..23] = 0
body[24..27] = float32 LE acc_norm      (recommended 1.0f = 00 00 80 3F)
body[28..31] = float32 LE mag_norm      (positive, recommended 2.0f = 00 00 00 40, or computed per node)
```

Example node 7, msg 0x8001, 1.0/2.0: body
`0700c807018000000000002400000000000000000000000000803f00000040`.

### 4.2 Values

* **`acc_norm = 1.0f` always.**
* **`mag_norm`: positive, non-zero.**
  * Best parity with the app: per-node `mag_norm = 1.0 / ‖Mag‖` (calibrated `HistType.Mag` magnitude, i.e.
    `mag_scale / mag_norm_avg`). If SlimeVR doesn't parse tracker `mag_scale`/`mag_norm_avg`, any **positive**
    constant in the tested range is functionally equivalent for the orientation result (live: 0.5, 2.0, 5.0
    all identical). Use `2.0f` as a safe default (typical `mag_scale`), or `mag_scale` from the tracker
    calibration frames if available. Clamp/fallback to `2.0f` if a computed value is `<= 0` or non-finite.
  * **Never send 0 or a negative value**: `0` gives a fallback orientation (and `acc_norm=0` breaks tilt);
    negative flips/upside-downs the orientation. It is recoverable by sending the normal frame again.
* No need to send raw accel/mag counts; do not confuse with `SlowUpdateMsg.mag_norm_avg` (the value sent is
  its reciprocal times `mag_scale`, not the norm itself) or `get_stable_mag_norm` (integer UI metric).

### 4.3 Target / all-tracker

* **Per-tracker:** send unicast with `body[3]=node`, one frame (retry once or twice ~50 ms apart if desired;
  no ACK exists). Expected visible effect: quaternion jumps within one `0x18` frame to level/mag-consistent
  orientation, roll/pitch preserved if the tracker is at rest/level, yaw realigned.
* **All-tracker:** prefer sending the same unicast frame to each alive node (with per-node computed
  `mag_norm` if known, else 2.0), matching the app. `body[3]=0xFF` is accepted by the tracker handler
  (proven static) and would reset all trackers with the same floats; because positive magnitude is
  irrelevant, `(1.0, 2.0)` broadcast is safe in principle, but it has not been tested live here and avoids
  relying on broadcast for a non-power command — use per-node unicast for robustness.
* Do not change AHRS merge mode for a simple manual reset. If reproducing the app's pose-calibration flow,
  app does: switch alive nodes to merge mode 0 (`9_AHRS`), send reset per node, do pose calibration, then
  restore each node's previous merge mode.

### 4.4 Prerequisites / caveats

* Trackers must be awake/streaming and in a 9-axis (or at least acc+mag valid) mode. Reset in mode 4
  (`9_AHRS_NEW`) worked live; mode 0 is what the app uses during pose calibration.
* `acc_norm`/`mag_norm` are evaluated against the tracker's **current** accel/mag readings: hold the tracker
  still (or expect the instantaneous samples to seed the orientation). This is not a magnetometer/gyro
  calibration (it does not change offsets/matrices/scale in flash).
* Not persisted across power cycle. No flash writes.
* Side effect: clears a pending power action in the fusion context (`ctx[0]=0`); it never halts/restarts.
* `body[11]` must be `0x24` (or `0x25`, identical). Any other value in the `0x07` family is interpreted as
  **shutdown**, so encode carefully and zero `body[12..23]`.

### 4.5 Safe live test procedure

1. Close Rebocap app (only one process can own the dongle); leave SlimeVR/dongle alone if testing via HTTP
   control on the SlimeVR side.
2. Choose one node (e.g. node 0), keep all trackers stationary on a flat surface, capture raw `0x18`
   quaternions for ~1 s (remember to un-whiten with the node's `0x09` chip ID).
3. Send one frame `body[3]=0, body[11]=0x24, body[24..27]=1.0f, body[28..31]=2.0f` with `msg_id` `0x8000|seq`.
4. Expect exactly one node's quaternion to jump within one frame (~10–30 ms), no stream dropout, tilt
   (gravity direction) unchanged if it was level, and new orientation stable/idempotent on repeat.
5. Optional on a spare node only: send `mag_norm=0.0` → observe fallback orientation; immediately send
   `(1.0, 2.0)` again to confirm recovery. Avoid negative values on trackers you care about (they just
   invert the orientation until restored, but there is no reason to use them).
6. Avoid `body[11]=0x00/0x23` and avoid `body[3]=0xFF` on the `0x07` family unless intentionally operating
   power commands; `0xFF` reset itself is safe but not necessary for per-tracker controls.

---

## 5. Helper files created for this investigation

* `analysis/payloads/rb_or_01_probe.py` … `rb_or_12_match.py` — Frida payloads used to probe app state,
  wrap `send_reset_orientation`, drive `pose_calibrate()` on the Qt main thread with modal Skip, capture
  arguments, and sample live `get_hist`/`get_slow_update_msg` metrics. (No existing source files were
  modified. All sends in these payloads were mocked to log-only; the Rebocap app was closed afterwards.)
* Live dongle test scripts were kept outside the repo (`%TEMP%\or_live_test*.py`) and used
  `tools/rebocap_usb.py` + `analysis/verify_whiten.py:unwhite()`.
