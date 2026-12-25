# Rebocap app accel/gyro calibration (`UiManager.calibrate_gyro_async`) and magnet ellipsoid fit – reconstructed algorithm

Date: 2026-12-25
Target: `C:\Program Files (x86)\Rebocap\rebocap.exe` (Release_V02_Beta03.4.1, Nuitka-compiled Python 3.8 + `rebocap_py.pyd`)
Method: **live black-box probing** of the real compiled functions with fully synthetic worker/transport doubles
injected via `tools/rb_pyinject.py` (an isolated copy of the app was run from
`%LOCALAPPDATA%\Temp\rb_iso` so other sessions could not disturb it; no USB traffic, no tracker calibration was
changed), plus the app's own `log/rebocap_utf8.log` DEBUG lines, plus **static resolution of the PyUnicode
constant table** referenced by the compiled machine code of `calibrate_gyro_async` (disassembly via Capstone /
Rizin on a copy of `rebocap.exe`).

All helper payloads are in `analysis/payloads/rb_gc_*.py` (see §9). The live app instance started for this
investigation was closed afterwards.

> **Headline result (proven):** in this app build `calibrate_gyro_async` **only** computes and sends
> **`gyro_offset` (cmd 2)** and a **host-side, per-chip `acceleration_scale`** (stored in
> `AccCalibrationStore`). It **never** computes or sends `acc_offset`, `acc_trans` (cmd 6) or `gyro_trans`
> (cmd 7). The strings `send_acc_offsets`, `send_acc_trans`, `send_gyro_trans` do not occur anywhere in the
> `manager.ui_manager` constant blob (they exist only in `drive.pri_driver`'s own method table), and in
> thousands of synthetic runs only `drive.send_gyro_offsets` and `acc_calibration_store.update` were ever called.
> So the earlier assumption that the app derives transformation matrices from stationary data is **not true for
> this version**. Details and exact formulas follow.

---

## 1. How this was reconstructed

1. **Nuitka function bodies are not available as bytecode** (`co_consts` empty), but:
   * `UiManager.calibrate_gyro_async` could be called with a **fake `self`** and fake `self.drive`
     (`ReadUtil`) / `workers` (`RebornCapWorker`) / `acc_calibration_store` objects. The compiled code only uses
     normal attribute lookups, so every input (`get_alive_nodes`, `get_chip_id`, `acc_parameters_ready`,
     `get_state`, `get_hist`) and every output (`send_*`, `store.update`, `show_toast_and_log`) is observable.
   * The function's only blocking waits are `time.sleep(2)` and `time.sleep(6)` and a 0.05 s poll; replacing
     `time.sleep` (in the app process only, restored afterwards) with a virtual clock that advances a fake frame
     counter made each calibration run take **~3 ms** instead of 8 s. That allowed 24 randomized validation
     datasets and ~400 controlled probes.
   * The app writes a very informative DEBUG log for this function (`log/rebocap_utf8.log`, lines
     `[DEBUG][sensor_calibrate] ...`). The payload read the new log lines after each run and compared them with
     the values computed host-side.
2. **Static string-constant recovery**: disassembling `calibrate_gyro_async` (RVA `0x86a810`, size 34878 in
   `rebocap.exe`) gives 140 unique RIP-relative data targets. Reading those slots in the live process
   (`analysis/payloads/rb_gc_22_resolve.py`, `rb_gc_23_resolve2.py`) yielded the PyUnicode constants the function
   uses (module attribute names, numpy op names, messages, format strings). This is how numbers like
   `MIN_ACC_SAMPLES`, `MIN_GYRO_SAMPLES`, `.3f`, `limit=10`, `limit=50`, `quantile`, `percentile`, `clip`,
   `norm`, `abs`, `mean`, `get_stable_avg`, `calculate_scale`, `swap_axis`, `send_gyro_offsets` were found.
3. **Validation**: candidate formulas were run host-side against 24 randomized synthetic datasets (Gaussian noise,
   random walks, blocks, sinusoids, mean shifts, spikes) and matched the app's logged
   `gyro_deviation`/`acc_deviation` (3 decimals), the sent `gyro_offsets` (4 decimals) and the stored
   `acceleration_scale` (6 decimals) in every non-rejected run (`rb_gc_27_validate.py`: 24/24 exact).

---

## 2. Proven helper semantics (called by `calibrate_gyro_async`)

### 2.1 `UiManager.swap_axis(v)` (`cls, v_3`)
* Takes a 1-D length-3 array (list fails, a 2-D array fails) and returns `[v[1], v[0], -v[2]]` (as float64).
* This is the inverse of the native sensor axis remap `(x,y,z) -> (y,x,-z)` applied to accel and gyro before
  the tracker calibration in `rebocap_py.pyd` (`0x1b7380`, `0x1fca40`).

### 2.2 `get_stable_avg(data, ret_idx=False)` (classmethod on PoseManager and UiManager; identical code)
```
data = np.asarray(data)                          # (N,3)
norms = np.linalg.norm(data, axis=1)
min_n = np.percentile(norms, 20)                 # linear interpolation (numpy default)
max_n = np.percentile(norms, 80)
select_indexes = (norms >= min_n) & (norms <= max_n)
stable_avg = data[select_indexes].mean(axis=0)
return (stable_avg, select_indexes) if ret_idx else stable_avg
```
Proven with constant / ramp / two-level / noise / sinusoid / outlier datasets
(`rb_gc_02_helpers.py`, `rb_gc_03_stable.py`): the selected set is always exactly the rows whose **norm** lies in
`[p20, p80]`; count is normally 60 % but follows the percentile interpolation (e.g. two-level data gives the
minority class or both classes). Only the norm (not per-axis value) is used.

### 2.3 `PoseManager.get_axis_stable_avg(v)` (`cls, v`)
Per-axis version: for each axis `i`, keep samples with `p20 <= v[:,i] <= p80` (that axis's percentiles) and take the
mean of that axis's kept values; returns the 3-vector. Proven in `rb_gc_02/03`.

### 2.4 `get_stable_mag_norm(data)` (`cls, data`)
```
v = np.linalg.norm(data, axis=1)
select = (v >= np.percentile(v, 20)) & (v <= np.percentile(v, 80))
return int(np.mean(v[select]) * 100)             # truncated toward zero
```
Proven: `[0,0,1.23] -> 123`, `1.995 -> 199`, `1.999 -> 199`, `2.3456 -> 234`, `[0.3,0.4,0.5] -> 70`, constant
`0 -> 0`. (It returns a percentage-like integer, not a scale.)

### 2.5 `common.acc_calibration.calculate_scale(raw_acc, calibration)` — the acceleration scale
Signature `(raw_acc, calibration)`; `calibration` is the `TrackerCalibrationData`-like object from
`get_state` (`acc_offset`, `acc_trans_pos`, `acc_trans_neg` attributes; missing attrs raise `AttributeError`).
Proven behaviour (`rb_gc_26_calcscale.py`, `rb_gc_28_details.py`):

1. `raw_acc` must be a 2-D array with **`len(raw_acc) >= 200`** (`MIN_ACC_SAMPLES`) and all values finite, else
   `ValueError("insufficient or invalid acceleration samples")`.
2. `raw = swap_axis(raw_acc)` → `(y, x, -z)`; `v = raw - calibration.acc_offset`.
3. Per row, per axis `i`: `out[row,i] = dot( (acc_trans_pos[i] if v[row,i] > 0 else acc_trans_neg[i]), v[row] )`
   (i.e. `drive.cal_util.calculate_transformed_value`, proven separately: rows whose de-offset axis value is
   positive use the corresponding row of `pos`, negative use `neg`).
4. `acc_g = out * 0.00024414435` (`fix_param_acc_scale_d`); `avg = mean(acc_g, axis=0)`; `norm = |avg|` (2-norm).
5. **Valid range: `0.5 <= norm < 1.5` (in g)**, else `ValueError("acceleration magnitude outside valid range")`.
   Boundaries measured: calibrated magnitude 2048 counts (= 0.5000076 g with the app constant) accepted, 2047
   rejected; 6143 accepted, 6144 rejected; the bound applies to the *calibrated* magnitude (with `pos` row = 2×,
   raw 1024 accepted and 1023 rejected, raw 3072 rejected and 3071 accepted).
6. Returns Python float `1.0 / norm` = `1 / (|avg| * 0.00024414435)` = `4095.9375 / |avg_counts|`.
   E.g. identity cal, raw `[0,0,4096]` → `0.9999847412109375`; raw `[0,0,3000]` → `1.3653125`.
   Because it is `1/|mean of per-sample calibrated g|`, it corrects only the **overall magnitude**; direction and
   per-axis differences of the current factory acc calibration are kept.

`AccCalibrationStore` (`common.acc_calibration`):
* `chip_key(chip_bytes16) -> chip.hex()` (32 lowercase hex chars; non-bytes returns `None`; 16-byte `bytes`
  required); `encode_chip_id` produces the URL-safe base64 form used in the JSON file (`acc_calibration.json`,
  `{"scales": {b64key: float}, "version": 2}`).
* `update({chip_key: scale})` merges into the stored dict (loads existing file, updates, writes) and returns
  `None`; no filtering/clamping (0.5 … 1.15 all stored). It stores the **raw float** from `calculate_scale`.
* The scale is **host-side only**: applied via `worker.set_host_acc_scale(node, chip_bytes, scale)`
  (`rebocap_set_host_acc_scale` → native `State.f32[0x1cc]`, multiplied into `FrameData.acc`). It is *not* sent to
  the tracker, so it does not affect the tracker's onboard quaternion/AHRS.
* `UiManager._apply_acc_scales(nodes, scales)` looks up the store and calls `worker.set_host_acc_scale`; it raised
  `RuntimeError("Tracker %d identity is unavailable or has changed")` with our doubles, so its exact tie-in was
  only partially probed (not part of `calibrate_gyro_async`).

---

## 3. `UiManager.calibrate_gyro_async(self)` – full flow (proven)

Inputs: none except `self`. It uses `self.drive` (`ReadUtil`), `self.drive.workers` (`RebornCapWorker`),
`self.acc_calibration_store`, `self.get_stable_avg`, `self.swap_axis`, `self.show_toast_and_log`.

### 3.1 Preconditions
1. `alive_nodes = self.drive.get_alive_nodes()`.
2. For every alive node: `chip = self.drive.workers.get_chip_id(node)`.
   A chip is valid **only if it is `bytes` of length exactly 16** (`None`, `b""`, 15 B, 17 B, `str`, `list` all
   fail). Invalid/missing nodes → log `[sensor_calibrate] missing or malformed chip IDs: [nodes]`, toast
   `'Sensor identity is not available yet. Please try again shortly. [nodes]'` (MsgType.Warn), return.
3. For every alive node: `self.drive.workers.acc_parameters_ready(node)` (factory accel parameters received). If
   any False → log `[sensor_calibrate] factory acceleration parameters pending: [nodes]`, toast
   `'Factory accelerometer parameters are still being received. Please try again shortly. [nodes]'` (Warn),
   return.
4. Toast `'Calibration is starting. Remove all connected trackers and place them still for about 8 seconds. Movement or vibration during sampling will cause calibration to fail.'` (Info, `duration=8000`).
5. `time.sleep(2.0)`.
6. Toast `'Start data collection, takes about 6 seconds!'` (Info, `duration=6000`).
7. For every alive node: `state, calibration = self.drive.workers.get_state(node)`;
   `start_counter[node] = state.CurrentCounter()`.
8. `time.sleep(6.0)`.
9. For every alive node: `state, calibration = self.drive.workers.get_state(node)`;
   `frame_delta = state.CurrentCounter() - start_counter[node]`;
   **`window = min(frame_delta, 350)`** (observed: frame_delta 18→18, 36→36, 73→73, 108→108, 179→179, 252→252,
   360→350, 540→350, 1080→350; constant max = 350 = 6 s × 60 Hz − 10).
   Then **only two histories** are fetched:
   * `acc = get_hist(node, HistType.OriginACC, window)` → `(n_acc,3)` float32, **raw** fixed-point accel (before
     offset/trans), e.g. `[-164, 245, 4116]`.
   * `gyro = get_hist(node, HistType.OriginGyro, window)` → `(n_gyro,3)` float32, **raw** gyro counts (before
     remap/offset), e.g. `[-6, 2, -1]`.
   (`HistType.Acc`, `.Gyro`, `.Mag` are never requested by this function.)

### 3.2 Per-node validation (before deviation tests)
For each node:
* `finite = np.all(np.isfinite(acc)) and np.all(np.isfinite(gyro))`
* `online = node in current alive list`
* `chip_valid = chip[node]` still a 16-byte `bytes`; `chip_unchanged = current get_chip_id(node) == chip[node]`
* `factory_ready = acc_parameters_ready(node)` again
* sample counts: `acc_samples = len(acc)`, `gyro_samples = len(gyro)`; required
  **`acc_samples >= MIN_ACC_SAMPLES = 200`** and **`gyro_samples >= MIN_GYRO_SAMPLES = 10`** (measured: acc 199
  fails, 200 passes; gyro 9 fails, 10 passes).
* Log line (always, before the failure branch):
  `[sensor_calibrate] node=%d frame_delta=%d acc_samples=%d gyro_samples=%d finite=%s online=%s chip_valid=%s chip_unchanged=%s factory_ready=%s`
* If any of finite / online / chip_valid / chip_unchanged / factory_ready / sample-counts fails → node is **data
  failed** (no further per-node log line; final toast `'Calibration data is insufficient or invalid. Please try again shortly. [nodes]'` if nothing better happened).

### 3.3 Stillness metrics (proven, exact)
Let `acc` = OriginACC `(n,3)`, `gyro` = OriginGyro `(n,3)`:

```
# --- acc_deviation (raw counts) ---
mean_acc       = acc.mean(axis=0)                       # per-axis mean over all rows
diff_acc       = np.abs(acc - mean_acc)                 # (n,3)
acc_deviation  = np.max(np.quantile(diff_acc, 0.995, axis=0))     # per-axis 99.5 % quantile, then max over axes
# --- gyro_deviation (raw counts) ---
norm_g         = np.linalg.norm(gyro, axis=1)           # origin_gyro_norm
min_n          = np.percentile(norm_g, 1)               # equivalently np.quantile(norm_g, 0.01)
max_n          = np.percentile(norm_g, 99)
select_gyro    = gyro[(norm_g >= min_n) & (norm_g <= max_n)]
if len(select_gyro) == 0:
    log "rejected: no gyro samples within percentile bounds"; node not stable
gyro_deviation = np.max(np.abs(select_gyro - select_gyro.mean(axis=0)))   # max over selected rows and axes
```
* Numpy's default (linear) quantile interpolation matters; `acc_deviation` is over **all** rows, `gyro_deviation`
  is over the **1 %–99 % norm band** of the gyro rows, centred on the mean of that selected subset.
* Log line: `[sensor_calibrate] node=%d gyro_deviation=%.3f (limit=10) acc_deviation=%.3f (limit=50)`
* If `gyro_deviation > 10` **or** `acc_deviation > 50` → log `node=%d rejected: motion`, node is added to
  `not_stable_nodes` (no offset/scale for this node).
* Evidence highlights (all in `rb_gc_16/17/18/19`: controlled single-sample / block / ramp / sinusoid / scale
  probes): block of `k` samples shifted by `d` on one axis gives `gyro_deviation = d*max(k,n-k)/n` for k≥4 (the
  percentile selection switches at k=4/5) and 0 for k≤3; acc gives `d/n` for k=1, `0.2578 d` for k=2 (quantile
  interpolation), `d*max(k,n-k)/n` for k≥3; a norm-preserving single spike gives `d_z*(n-1)/n` for gyro and
  `d/n` for acc; Gaussian noise gives ≈3σ for acc and ≈max of 98 % subset for gyro. 24 randomized datasets matched
  to the 3 printed decimals (rb_gc_27).
* If no node passes → toast `'No sensors passed the stillness check. Please calibrate again.'` (Warn), return.
* If some pass and some fail stillness → the passing ones are still processed and sent; at the end toast
  `'Some nodes detected movement or vibration, calibration failed!:\n[nodes]'` (Warn).

### 3.4 Per-node calibration values (proven)
For each node that passed validation and stillness:
```
stable_gyro_avg = self.get_stable_avg(gyro, ret_idx=False)      # norm p20..p80 subset mean of OriginGyro
gyro_offset     = self.swap_axis(stable_gyro_avg)               # (avg[1], avg[0], -avg[2])
# defensive check: non-finite / empty offset -> log "rejected: invalid gyro offset" (never triggered with finite data)
try:
    scale = calculate_scale(acc, calibration)                   # §2.5; uses current acc_offset/acc_trans_pos/neg
except ValueError as e:
    log "acceleration scale failed: %s" (e.g. "acceleration magnitude outside valid range")
    node is data_failed
log "node=%d acceleration_scale=%.6f" % scale
out_offsets[node] = gyro_offset                                 # float32 ndarray, swapped frame
out_scales[chip_key(chip)] = scale                              # key = chip hex
```
* **No matrix is computed for acc or gyro.** `acc_offset`, `acc_trans_pos/neg`, `gyro_trans_pos/neg` are only
  *read* (acc_offset/acc_trans inside `calculate_scale`; gyro_trans is never touched). Existing factory matrices
  stay in the tracker.
* `gyro_offset` is the raw zero-rate mean in the remapped frame: native computes
  `gyro = gyro_trans · ( (g.y, g.x, -g.z) − gyro_offset ) × 0.0610360876` (`0x1fca40`), so storing the swapped
  mean makes the at-rest calibrated gyro zero without changing scale/cross-axis terms. Example: constant
  OriginGyro `[-6,2,-1]` → sent `[2,-6,1]`; `[100,-200,300]` → `[-200,100,-300]`; noisy data matched
  `swap_axis(norm-p20..80 mean)` to 4 decimals in all 24 randomized runs.

### 3.5 Re-check, send, store (proven)
Right before sending, for each node in `out_offsets`:
* re-check `get_chip_id(node) == chip[node]` and `node in get_alive_nodes()`; if not → log
  `node=%d rejected before send: identity changed or offline`, node is removed from `out_offsets`/`out_scales`
  (data failed).
* `send_result, failed_nodes = self.drive.send_gyro_offsets(out_offsets)`
  **Return convention (proven): the real `ReadUtil` senders propagate `(send_status, failed_nodes)`; success is
  `send_result == 0` and `failed_nodes` empty.** (Trying `(0, [])` makes the function proceed; `([0], [])`,
  `([], [0])`, `True`, `(0,[node])` all lead to the communication-error branch.) The code iterates
  `failed_nodes` and compares `send_result` with `0`.
  `send_gyro_offsets` builds one `MsgSyncData(cmd=2, float_3=offset, scale=1.0, merge_mode=0, mag_reject=0)` per
  node (see `calibration_protocol.md`); cmd 2 carries exactly the 3 swapped float32 offsets.
* Log: `[sensor_calibrate] gyro_nodes=[sent nodes] send_result=%s failed_nodes=%s acceleration_scales_saved=%d`
  (`acceleration_scales_saved` = number of scales stored this run).
* If `send_result != 0` or `failed_nodes` non-empty → toast `'Calibration failed, communication error!'` (Warn);
  only nodes not in `failed_nodes` are then stored in `acc_calibration_store.update(...)`.
* Otherwise `self.acc_calibration_store.update(out_scales)` (one call with `{chip_hex: scale}` for all successful
  nodes) and toast `'Accelerometer and gyroscope calibration complete!'` (MsgType.Suc).
* Function returns `None`; success/failure is reported only via toasts/signals.

### 3.6 Observed side effects / messages summary
* Only output to the trackers: **one cmd 2 frame per calibrated node with the gyro offset**.
* Host-only output: `acc_calibration.json` (AccCalibrationStore) + `worker.set_host_acc_scale(node, chip, scale)`
  applied elsewhere (affects host `FrameData.acc` only).
* No `acc_offsets`, no `send_acc_trans` (cmd 6), no `send_gyro_trans` (cmd 7), no `send_mag_*`.
* No `set_host_acc_scale`, no other native calls from this function.
* Documentation for SlimeVR: the previously suspected "acc/gyro transformation-matrix calibration" **does not
  exist in the app's Python flow in Beta03.4.1**; the matrices come from the tracker's factory calibration frames
  (0x1a/0x2a/0x3a/0x4a) and are only read by the app.

---

## 4. Static evidence (constant table of `calibrate_gyro_async`)

Disassembly: RVA `0x86a810`, size 34878 bytes. Strings recovered from the live process
(`analysis/payloads/rb_gc_23_resolve2.py` → `%TEMP%\gc_gyro_strings.json`), in order of first use:
`drive`, `workers`, `get_alive_nodes`, `get_chip_id`, `hex`, `acc_parameters_ready`,
`[sensor_calibrate] missing or malformed chip IDs: `, `[sensor_calibrate] factory acceleration parameters pending: `,
`show_toast_and_log`, `sensor_calibrate`, `time`, `sleep`, `CurrentCounter`, `start_counters`, `get_state`,
`get_hist`, `HistType`, `OriginACC`, `OriginGyro`, `isfinite`, `all`, ` frame_delta=`, ` acc_samples=`,
` gyro_samples=`, ` finite=`, ` online=`, ` chip_valid=`, ` chip_unchanged=`, ` factory_ready=`,
`MIN_ACC_SAMPLES`, `MIN_GYRO_SAMPLES`, `data_failed`, `abs`, `mean`, `percentile`, `quantile`, `linalg`, `norm`,
`array`, `float32`, `tolist`, `any`, ` rejected: no gyro samples within percentile bounds`, `not_stable_nodes`,
` gyro_deviation=`, `.3f`, ` (limit=10) acc_deviation=`, ` (limit=50)`, ` rejected: motion`, `get_stable_avg`,
` rejected: invalid gyro offset`, `calculate_scale`, ` acceleration scale failed: `, `swap_axis`, `out_offsets`,
`out_scales`, ` acceleration_scale=`, `.6f`, ` rejected before send: identity changed or offline`,
`send_gyro_offsets`, `[sensor_calibrate] gyro_nodes=`, ` send_result=`, ` failed_nodes=`,
` acceleration_scales_saved=`, `acc_calibration_store`, `update`, `data/__no_limit_max_nodes__`.
Module globals: `MIN_ACC_SAMPLES = 200`, `MIN_GYRO_SAMPLES = 10` (`manager.ui_manager`, also in
`common.acc_calibration`).

Notably absent: `send_acc_offsets`, `send_acc_trans`, `send_gyro_trans`, `send_mag_*`, `set_host_acc_scale`,
`calculate_transformed_value` (only inside `calculate_scale`), `ellipsoid_fit`.

---

## 5. What could NOT be recovered / negative results

* **`rejected: invalid gyro offset` trigger unknown.** Finite constant gyro means up to ±40 000 counts were
  accepted and sent unchanged (no magnitude/plausibility bound found). It is most likely a defensive
  `not np.all(np.isfinite(offset))` / empty-average check that is unreachable after the earlier `finite` and
  `select_gyro` checks. (Not important for implementation: guard against NaN/inf.)
* Exact **boundary equality** for the limit checks (`gyro_deviation` vs 10, `acc_deviation` vs 50, sample counts
  199/200 and 9/10) was tested only with values clearly below/above, not at exactly 10.000/50.000. Treat as
  `> limit`.
* **`calculate_scale` on data with partial non-finite rows:** any NaN/inf row → "insufficient or invalid
  acceleration samples" (proven), but whether it is an `isfinite` check or LAPACK failure is not distinguished.
* `Fake senders`: the real `ReadUtil.send_gyro_offsets` return value in a real-success case was not observed live
  (the app's transport was never used); inferred from behaviour: `(0, [])` on success, `(nonzero, failed_nodes)`
  otherwise, as consumed by `calibrate_gyro_async`. Replicate by sending cmd 2 frames and treating an empty
  failed set as success.
* **No multi-node partial-failure message variants beyond those captured** (complete, some-moved, none-passed,
  comm error, insufficient). The "calibration failed" messages for mixed insufficient+moved cases were not
  enumerated exhaustively.
* **Magnet flow only partially reconstructed** (see §6).
* The Nuitka x86-64 body could not be decompiled to source (no Ghidra/rizin decompiler plugin available); all
  formulas come from black-box probing, log lines and string constants, and are validated numerically as
  described.

---

## 6. Magnetometer calibration (`calibrate_magnet_async`) – brief coverage

### 6.1 `drive.cal_util.ellipsoid_fit(origin_mat)` – proven black-box behaviour
Signature: one positional argument, an `(N,3)` array of **OriginMag** raw samples (N ≈ 2520 in normal runs).
Returns a 5-tuple `(ret0, ret1, ret2, ret3, ret4)`; internals (locals `D, v, A, center, T, R, evals, evecs,
radii, scale, map, invmap, comp`) are the classic algebraic ellipsoid fit:
`D = [x², y², z², 2xy, 2xz, 2yz, 2x, 2y, 2z, 1]`, `v = lstsq(D, 1)`.

Verified on exact synthetic ellipsoids (semiaxes `r_i` along orthonormal axes `u_i`, centre `c`):
* `ret0 = center` (3,) – ellipsoid centre = **hard-iron offset**.
* `ret1 = Σ_i (r_min / r_i) · u_i u_iᵀ` (3×3, symmetric, positive definite) – **normalised inverse soft-iron
  map** (i.e. `R diag(r_min/r_i) Rᵀ`). It is **scale-invariant**: scaling all radii by 2 leaves `ret1` unchanged
  (verified); `|ret1 · (x − c)| = r_min` on the fitted surface, so `ret1/r_min = R diag(1/r_i) Rᵀ` whitens the
  ellipsoid to the unit sphere. Largest eigenvalue is 1 (along the shortest axis), others are `r_min/r_i < 1`.
  (In the variable names it corresponds to `invmap`; do not confuse with `map`.)
* `ret2 = radii` sorted **descending** `[r_max, …, r_min]` (3,).
* `ret3 = evecs` (3×3, orthonormal columns) ordered to match `ret2`; sign of each eigenvector follows numpy's
  `eigh/eig` and is not meaningful.
* `ret4 = comp`: 9 numbers ≈ `v[0:9]` (the quadratic/cross/linear fit coefficients; differs from a host
  `np.linalg.lstsq` by ~0.16 % on ill-conditioned data; not needed for production).
* Fitting is a plain unconstrained least-squares fit of the general quadric; degenerate/partial data can produce
  wild centres (in one probe with a partly-planar orbit the centre z came out ≈ 7490).

### 6.2 `get_stable_mag_norm(data)` (see §2.4)
`int(mean(norm(data[rows in p20..p80 of norm])) * 100)` – used by the magnet flow as a magnitude figure in
hundredths (100 = nominal 1.00).

### 6.3 `calibrate_magnet_async(self, simple)` – what was observed live
* Attribute/call chain captured (`rb_gc_31_magdiscover.py`, with fake drive/worker and virtual clock):
  1. `drive.get_alive_nodes()`;
  2. UI: `cali_panel.change_video_state(0)`, `update_progress_bar(0)`, `update_cali_info('Please place all connected trackers into the charging box as shown, with charging contacts facing up, spaced one hole apart, up to 8 at a time')`, sleep 6 s;
  3. `cali_panel.change_video_state(1)`; per node: `get_hist(node_id=node, hist_type=HistType.Acc, hist_len=60)` →
     `get_stable_avg(..., ret_idx=False)` → `get_state(node)` (reads `cal_data.mag_offset`);
  4. `update_cali_info('Start calib. Keep box away from magnets, rotate as video!')`, sleep 2 s, then a long
     polling loop (`sleep(0.05)`, later 0.1 s progress updates with countdown text
     `'Please rotate the charging case with the top logo facing up, and rotate it horizontally.\nRemaining Time:[n] S'`);
  5. `get_hist(node, HistType.OriginMag, 2520)` (total_frame_len ≈ 60 Hz × 42 s collected);
  6. `ellipsoid_fit(...)`, `calculate_transformed_value(..., mag_trans_pos, mag_trans_neg, ...)` (string table),
     `out_mag_offsets`, `out_mag_scales`; strings "node: … new offset first stage is:", "total calculate ts is:",
     "astype int", `send_mag_offsets`;
  7. observed with a non-degenerate-but-partial orbit: `send_mag_offsets({0: ndarray(3)}, {0: 2.0})` then toast
     `'Magnet Calibration Complete!'` (MsgType.Suc). `send_mag_trans` was **not** called in that run.
* In this build `send_mag_offsets(mag_offsets, mag_norm_scale)` requires `mag_norm_scale` to be a **dict keyed by
  node** (a scalar float raises `TypeError: 'float' object is not subscriptable`); cmd 3 frame carries
  `float_3 = offset`, `scale = mag_norm_scale[node]`.
* `send_mag_trans(dict node -> (pos,neg) or np.stack([pos,neg]))` encodes cmd 8 `MsgSyncDataTrans` with the 9
  positive row-major entries plus the 3 diagonal entries of the negative matrix (protocol doc §MsgSyncDataTrans).
* **Not fully recovered (inferred only):** how `ret1`/`center`/`ret2` are mapped into `out_mag_offsets`,
  `out_mag_scales` and `mag_trans_pos/neg`. From the strings and the native formula
  (`mag = trans·(raw − offset) × 0.0015`, `mag_norm = |mag| × mag_scale`) the most plausible mapping is:
  * `mag_offset ← center` (possibly re-expressed through current calibration, hence "new offset first stage"),
  * `mag_trans_pos/neg ← ret1` (or a negligible-asymmetry ±split of it) – i.e. normalised so the largest
    diagonal ≈ 1, unlike a matrix scaled by the mean radius,
  * `out_mag_scales[node] ← 1 / (r_min × 0.0015 × target)` (with target ≈ 1.00, possibly passed as an int ×100
    per `get_stable_mag_norm` / `astype int`), so that native `mag_norm` becomes ≈ target on the calibrated
    ellipsoid.
  This must be verified with one more live payload (feed a full-sphere synthetic `OriginMag` ellipsoid and log
  `send_mag_offsets`/`send_mag_trans` arguments); `analysis/payloads/rb_gc_33_magfull.py` is the prepared probe
  (fixed for the NameError after the run window closed, not executed to completion).

### 6.4 Comparison with SlimeVR's current magnet calibration
| aspect | Rebocap app (verified) | SlimeVR now |
|---|---|---|
| fit | algebraic lstsq quadric `ellipsoid_fit` on raw OriginMag counts (≈2520 samples over ~42 s, rotation guidance, charging-box placement) | mean-centred 9-parameter LSQ + Jacobi eigen square-root |
| hard iron | `center` | offset |
| soft iron | `ret1 = R diag(r_min/r_i) Rᵀ` (normalised, max eig = 1, scale-invariant) | symmetric sqrt matrix × mean radius |
| norm scale | `mag_norm_scale` per node chosen so native `mag_norm = |trans·(raw−off)|·0.0015·scale` ≈ target | `1/(0.0015 × radius)` → same target ≈1.0 concept |
| axis convention | mag used as `(x,y,z)` (no swap) | same |
| asymmetry | pos/neg matrices exist; native selects per-axis sign; app's fit is a single symmetric matrix (likely sent to both halves) | single symmetric matrix for both |

Practical difference: both achieve `mag_norm ≈ 1`; the app's trans is normalised by `r_min` whereas SlimeVR's is
normalised by the mean radius, compensated by a correspondingly smaller `mag_scale`. The tracker applies
`trans·(raw−offset)` then `×0.0015×mag_scale`, so **both parameterisations produce the same calibrated vector**
as long as `scale × trans` is the same up to a global factor; what matters for native `mag_norm` and the
anti-mag rejection is the product `0.0015 × trans × mag_scale`. If SlimeVR keeps its convention it should remain
consistent with what the app would produce (both give unit-norm output); no change strictly required unless
byte-level parity with app values is desired.

---

## 7. What SlimeVR should implement (Kotlin-ready)

1. **Gyro offset (already done, confirmed correct).** Keep averaging raw gyro from 0x09/0x19 (remapped
   `(y, x, -z)`) and sending cmd 2 (`GYRO_OFFSET`). The app's value is the percentile-trimmed mean; for
   stationary data mean vs p20–p80 mean differ by <0.002 counts (noise 0.1) so the current simple mean is
   practically equivalent. Optional improvement for parity:
   ```kotlin
   // rawGyro: N x 3 in remapped frame (g.y, g.x, -g.z), float32
   val norms = rawGyro.map { sqrt(it[0]*it[0] + it[1]*it[1] + it[2]*it[2]) }
   val lo = percentile(norms, 20f); val hi = percentile(norms, 80f)   // linear interpolation
   val sel = rawGyro.filterIndexed { i, _ -> norms[i] in lo..hi }
   val offset = meanPerAxis(sel)                                      // already in swapped frame
   sendGyroOffsets(offset)                                            // cmd 2, float32[3], scale 1.0
   ```
   App preconditions worth mirroring: require tracker identity (16-byte chip id) and factory acc params ready;
   wait 2 s + collect 6 s; use `window = min(frameDelta, 350)` samples of `OriginACC`/`OriginGyro`; require
   ≥200 acc samples and ≥10 gyro samples, all finite.
2. **Stillness gate (optional but cheap and matches app).**
   ```kotlin
   // gyro (OriginGyro raw counts)
   val gn = gyro.map { length3(it) }
   val gLo = percentile(gn, 1f); val gHi = percentile(gn, 99f)
   val sel = gyro.filterIndexed { i, _ -> gn[i] in gLo..gHi }
   val gMean = meanPerAxis(sel)
   val gyroDeviation = sel.maxOf { row -> maxOf(abs(row[0]-gMean[0]), abs(row[1]-gMean[1]), abs(row[2]-gMean[2])) }
   // acc (OriginACC raw counts)
   val aMean = meanPerAxis(acc)
   val accDeviation = (0..2).maxOf { axis ->
       val dev = acc.map { abs(it[axis] - aMean[axis]) }.sorted()
       quantileLinear(dev, 0.995f)          // numpy-style linear interpolation
   }
   reject if gyroDeviation > 10f || accDeviation > 50f
   ```
3. **Do NOT implement `acc_offsets`, `acc_trans` (cmd 6) or `gyro_trans` (cmd 7) for parity with this app
   version** – the app does not send them. In particular do not overwrite the factory transformation matrices:
   they encode factory calibration and the app only reads them.
4. **Optional host-side acceleration scale parity (does not affect the tracker/AHRS; only affects the PC-side
   `FrameData.acc` used for tap detection/visualisation):**
   ```kotlin
   // rawAcc: OriginACC counts (N x 3), calibration = tracker's current acc_offset/acc_trans_pos/acc_trans_neg
   if (rawAcc.size < 200 || !rawAcc.allFinite()) fail()
   val v = rawAcc.map { swap(it) } .map { it - accOffset }           // swap = (y, x, -z)
   val cal = v.map { d -> FloatArray(3) { i -> dot(if (d[i] > 0) accTransPos[i] else accTransNeg[i], d) } }
   val meanG = meanPerAxis(cal).map { it * 0.00024414435f }
   val norm = length3(meanG)
   if (norm < 0.5f || norm >= 1.5f) fail("acceleration magnitude outside valid range")
   val scale = 1.0f / norm                 // store per tracker (chip id), like AccCalibrationStore
   ```
   (In SlimeVR this could simply adjust the reported linear-acceleration amplitude; keep it keyed by chip id.)
5. **Magnetometer:** current SlimeVR ellipsoid approach is functionally equivalent up to parameterisation
   (`trans × mag_scale`). No urgent change. If app-byte parity is wanted: use the app's `ellipsoid_fit`
   normalisation (`ret1 = R diag(r_min/r_i) Rᵀ` as `mag_trans`, `mag_scale = 1/(r_min·0.0015·target)`,
   `offset = center`) and collect ≈2520 samples over ~42 s of guided rotation; verify by feeding a full-sphere
   synthetic ellipsoid probe (`rb_gc_33_magfull.py`) before changing anything. Both conventions yield
   `mag_norm ≈ 1.0` if `scale` is chosen consistently.
6. **Test procedure to confirm on real hardware (when a tracker may be calibrated):**
   * Run app calibration once on a tracker and read `get_state(node)` before/after: expect only `gyro_offset`
     to change (by ≈ the at-rest mean of OriginGyro in swapped axes); `acc_*`, `gyro_trans_*`, `mag_*` unchanged;
     `data/acc_calibration.json` gains an entry for that tracker's chip.
   * Compare SlimeVR's offset to `swap_axis(stable_avg(OriginGyro))` using histories dumped from the app
     (`get_hist`) – should agree within noise.
   * For magnet, capture the app's `send_mag_offsets`/`send_mag_trans` args with the `rb_gc_33` payload and
     compare with `ellipsoid_fit` outputs (`center`, `ret1`, `radii`) to settle the mapping in §6.3.

---

## 8. Key proven-vs-inferred summary

| item | status |
|---|---|
| `calibrate_gyro_async` sends only `GYRO_OFFSET` (cmd 2) + host acc scale; no cmd 6/7, no acc offsets | **proven** (behaviour + string table) |
| flow: toasts, sleep 2 s + 6 s, `start/end CurrentCounter`, `window = min(Δ, 350)`, `OriginACC`/`OriginGyro` only | **proven** |
| `gyro_offset = swap_axis(get_stable_avg(OriginGyro))`, `swap_axis = (y,x,-z)`, `get_stable_avg` = norm p20–80 subset mean | **proven** (exact on 24 randomized runs) |
| `gyro_deviation` = max abs deviation from subset mean over rows in norm p1–p99; limit 10 | **proven** (exact on 24 runs + sweeps) |
| `acc_deviation` = max over axes of `quantile(|acc − mean(acc)|, 0.995)`; limit 50 | **proven** (exact on 24 runs + sweeps) |
| `calculate_scale`: ≥200 finite rows, swap→de-offset→per-row sign-selected pos/neg matrix→×0.00024414435→mean→norm; valid `[0.5,1.5)` g; returns `1/norm` | **proven** (boundaries + formulas exact) |
| `AccCalibrationStore.update({chip_hex: scale})`, JSON v2 `{"scales":{b64:float}}`, no filtering, host-only | **proven** |
| send-result convention `(send_result, failed_nodes)`, success iff `0` and empty; only successful/failed bookkeeping | **proven by behaviour** (real return in true success not observed on wire) |
| `rejected: invalid gyro offset` condition | **not recovered** (defensive check; huge finite offsets accepted) |
| magnet `ellipsoid_fit` outputs `(center, invmap_norm, radii_desc, evecs, comp≈v[:9])`, `invmap_norm = R diag(r_min/r_i) Rᵀ` | **proven** (exact synthetic ellipsoids) |
| magnet `out_mag_offsets/scales/trans` construction from fit outputs | **inferred** (strings + one partial observation; final probe prepared but not completed) |
| `send_mag_offsets` needs per-node dict for `mag_norm_scale`; cmd 3/8 encodings | **proven** |

---

## 9. Helper artifacts (all under `analysis/`)

| file | purpose |
|---|---|
| `rb_iso.py` | launches/uses an isolated copy of Rebocap in `%LOCALAPPDATA%\Temp\rb_iso` and injects a payload with retry |
| `gc_disasm.py`, `gc_targets.py`, `gc_annot.py` | Capstone disassembly of dumped Nuitka function code with exe-constant annotation |
| `payloads/rb_gc_01_meta.py` | dumps machine code + varnames of calibration functions, UI attrs |
| `payloads/rb_gc_02_helpers.py`, `rb_gc_03_stable.py` | black-box probes of `get_stable_avg`, `get_stable_mag_norm`, `get_axis_stable_avg`, `calculate_transformed_value`, `rotation_to_align_vector`, `ellipsoid_fit`, `get_features` |
| `payloads/rb_gc_04..07` | spy discovery of `calibrate_gyro_async` / `calibrate_magnet_async` attribute chains |
| `payloads/rb_gc_08_gyro_bench.py` | compressed virtual-clock bench for `calibrate_gyro_async` (reused by later payloads) |
| `payloads/rb_gc_09..13` | ReadUtil sender return/encoding probes |
| `payloads/rb_gc_14_state.py` | live app/worker state snapshot |
| `payloads/rb_gc_15_matrix.py` | first scenario matrix (noise, ramps, spikes, scales, cal variations) |
| `payloads/rb_gc_16_sweep.py`, `rb_gc_17_sweep2.py`, `rb_gc_18_sweep3.py`, `rb_gc_19_sweep4.py`, `rb_gc_21_sweep5.py` | controlled sweeps for deviation metrics, selection percentiles, quantile coefficients |
| `payloads/rb_gc_20_maskcheck.py` | app's own `get_stable_avg` masks on the same datasets |
| `payloads/rb_gc_22_resolve.py`, `rb_gc_23_resolve2.py` | resolve PyUnicode constants of `calibrate_gyro_async` in live process |
| `payloads/rb_gc_24_accstore.py`, `rb_gc_25_scaleprobe.py`, `rb_gc_26_calcscale.py` | AccCalibrationStore / `calculate_scale` probing |
| `payloads/rb_gc_27_validate.py` | 24-dataset randomized validation of all formulas |
| `payloads/rb_gc_28_details.py` | calculate_scale boundaries, frame_delta/window, sample counts, chip/factory checks, huge offsets |
| `payloads/rb_gc_29_store_multi.py` | store update/JSON format, multi-node and send-failure behaviour |
| `payloads/rb_gc_30_applyscale.py` | `_apply_acc_scales` probing (partial) |
| `payloads/rb_gc_31_magdiscover.py` | `calibrate_magnet_async` spy discovery |
| `payloads/rb_gc_32_misc.py` | swap_axis, get_stable_mag_norm truncation, ellipsoid_fit scale-normalisation checks |
| `payloads/rb_gc_33_magfull.py` | prepared (not completed) full-ellipsoid probe for the magnet mapping |

Outputs of these payloads were written to `%LOCALAPPDATA%\Temp\rb_gc_*.json` (not part of the repo).
