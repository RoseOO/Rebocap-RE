# Rebocap desktop app – Python layer / native-core data consumption (live introspection)

Date: 2026-12-25  
Target: `C:\Program Files (x86)\Rebocap\rebocap.exe` – "Rebocap Inertial Motion Capture Release_V02_Beta03.4.1"  
Method: live Frida injection into the running app (`tools/rb_pyinject.py` + payloads in `analysis/payloads/rb_app_*.py`), Frida hooks on `WINUSB.DLL!WinUsb_ReadPipe` / `python38.dll` C API, and static inspection of `rebocap_py.pyd` (method table + wrapper prologues).  
The app was *not* modified. All helpers created for this investigation are listed at the end.

> **Note on the app version:** this is a newer build than the one summarized in the task background (it has `manager.calibration_cache/session/steps/recovery`, `manager.adaptive_calibration`, `common.acc_calibration`, `rebocap_fb.CalibrationData`, tracker FW v19 / receiver FW v10, etc.). The Python layer is **Nuitka-compiled** – there are no `.py`/`.pyc` files on disk, `inspect.getsource` fails, and the fake `__code__` objects expose only `co_varnames`/`co_argcount` (no `co_consts`, no bytecode). All function "bodies" below are reconstructed from live behaviour, `co_varnames`, and native wrappers.

---

## 1. Live environment at introspection time

| Item | Value |
|---|---|
| Python | 3.8.20 (MSC v.1929, 64-bit), embedded `python38.dll` in `rebocap.exe` |
| App cwd | `C:\Program Files (x86)\Rebocap` |
| Native module | `rebocap_py.pyd` (43,024,848 B, image base `0x180000000`), 82 `PyMethodDef` entries |
| Worker I/O | `worker.get_io_status()` → `(1, 1, 0)` = (driver_open, vendor_usb, visible_ports) |
| Port | `ReadUtil.com = 'COM8'` (vendor USB path is what actually carries the RF frames) |
| Alive nodes | `[0, 1, 2, 3, 4, 7]` (firmware 19, receiver 10, `DeviceFeatureUpdates.snapshot`) |
| Dongle stream | 36-byte RF frames via WinUSB `ReadPipe` (EP `0x84`); ~60 Hz/node of type `0x18` |

The dongle was *available* during this run (the app owned it; SlimeVR processes present were idle). Therefore all `get_hist`, `get_state`, `get_slow_update_msg`, `open_euler_update` experiments below are from live streaming trackers, **at rest** (lying on the desk). No motion test was possible.

---

## 2. Module inventory (Nuitka-compiled, all under `sys.modules`)

All app modules report `__file__ = C:\PROGRA~2\Rebocap\<name>.py` but the files do not exist on disk. They *are* importable/inspectable live.

Relevant modules:

- `rebocap_worker` – `RebornCapWorker`, dataclasses `TrackerState`, `TrackerFrameData`, `TrackerSensorData`, `TrackerCalibrationData`, `SlowUpdateMsg`, `EulerMsg`, enums `HistType`, `ControlSwitch`, `ConfigValue`, `ConfigDoubleValue`, `HMD_HISTORY_DTYPE`, loaders `load_vec3_f/load_vec3_u8/load_vec4_u8/load_vec16_u8/load_quaternion_f/load_matrix3_f`.
- `manager.poseManager` – `PoseManager` (QWidget/QObject), 76 own methods; imports `CalibrationCache`, `CalibrationSession`, `CalibrationSteps`, `CalibrationRecovery`, `PoseDriver`, `ReadUtil`, `Rebo3DPipe`, `quaternion`, `rotation_to_align_vector`, `get_vector_rotation_diff`, `quat_as_euler`, `analyse_a2s_pose`.
- `manager.ui_manager` – `UiManager` (143 methods), `UIUpdate` thread, sensor calibration flows, `AccCalibrationStore`.
- `manager.calibration_cache` (`CalibrationCache`), `manager.calibration_session` (`CalibrationSession`), `manager.calibration_steps` (`CalibrationSteps`, `AdaptivePoseHistory`), `manager.adaptive_calibration` (`AdaptivePoseHistory`, `stable_quaternions`), `manager.calibration_recovery` (`CalibrationRecovery`), `manager.device_status` (`DeviceStatus`), `manager.device_feature_updates` (`DeviceFeatureUpdates`), `manager.tap_detection_manager`.
- `drive.pri_driver` – `ReadUtil` (54 methods, host→dongle protocol), constants, re-exports `RebornCapWorker`, `TrackerCalibrationData`, `TrackerState`, `Msg*`.
- `drive.Msg` – wire messages (`MsgSyncData`, `MsgSyncDataTrans`, `MsgSyncOrientation`, `MsgSyncAHRSMode`, `MsgSyncDataCmd`, `MsgSensorData`, `MsgTxDataExtra*`, `MsgUSBDataReply`, …).
- `drive.PoseDriveTemp` – `PoseDriver` (skeleton geometry / bind maps / OneEuro filters only, 8 methods), `SkeletonData`, `IndexConfig`, `dy_setting`, `setting` (the global `common.config.Config` instance).
- `drive.filters` – `LowPassFilter`, `MovingAvgFilter`, `OneEuroFilter`.
- `drive.cal_analyse` (`analyse_a2s_pose`, `get_side_angle`, `get_frame_angle_diff`, `get_moving_frames`, `rotation_to_align_vector`), `drive.cal_util` (`ellipsoid_fit`, `calculate_transformed_value`, `get_features`).
- `common.acc_calibration` (`AccCalibrationStore`), `common.config`, `common.default_config`, `common.calibration_audio`.
- `rebocap_fb.*` – generated FlatBuffer tables for the native↔Python schema (see §4).
- `drive.rebo3d_driver_pipe` (`Rebo3DPipe`), `views.hardware_panel`, `views.main_window` (skeleton preview runs in a **separate process** `Rebocap3D.exe`, connected by named pipe `\\.\pipe\Rebocap2048VRD`).

Libs used by the Python layer: `quaternion` (numpy-quaternion), `numpy`, `PySide6`, `flatbuffers`, `Crypto.Cipher.AES`.

### Important architectural finding

**The native core (`rebocap_py.pyd`) does the sensor fusion / pose solve.** `PoseDriver` only holds skeleton geometry (`bind_map`, `parents`, `rotation_vector`, OneEuro filters) and has no per-frame `update_pose` method. The Python layer is a *configuration/calibration/UI* layer:
- it polls the native core for status/sensor data (`get_hist`, `get_state`, `get_slow_update_msg`, `get_skeleton_from_ws`),
- computes calibration values in Python and sends them to the trackers through `ReadUtil` (`send_acc_*`, `send_gyro_*`, `send_mag_*`, `send_reset_orientation`, `send_update_mag_reject`, `send_update_use_legacy_ahrs`, `change_ahrs_to_*`),
- computes pose-calibration transforms (A/T-pose UCS etc.) and pushes them into the native core (`worker.update_setting`, `worker.update_mocap_params`, `worker.update_head_angle_calibration`).

---

## 3. `rebocap_worker.RebornCapWorker` and the native interface

### 3.1 Object state

```
worker.__dict__ keys: _lifecycle_lock, state_dict, q, usb_q, update_rotation_func_callback, label_data, debug_mode, ptr
worker.ptr = 2710383926848   (native worker handle / pointer)
worker.q            queue.Queue  (empty; Python-side work queue)
worker.usb_q        queue.Queue  (qsize 0, unfinished_tasks 6 after connect – drained by usb path)
worker.state_dict   {}           (empty at rest)
worker.update_rotation_func_callback = <bound compiled_method PoseManager.rotation_update ...>
```

`RebornCapWorker` has ~75 methods. Key signatures (from `__code__.co_varnames`):

| method | varnames |
|---|---|
| `callback(self, data)` | `self, data, state, fb_root, i, node_id, evt` |
| `frame_process(self, state_dict)` | `self, state_dict` |
| `euler_callback(self, data)` | `self, data` |
| `euler_callback_v1(self, data)` | `self, data` |
| `usb_callback(self, data)` | `self, data` |
| `update_rotation_func_callback(self, data_bytes)` | `self, data_bytes` |
| `regist_rotation_update(self, update_rotation_func_callback)` | `self, update_rotation_func_callback` |
| `get_hist(self, node_id, hist_type, hist_len)` | `self, node_id, hist_type, hist_len, row_len, hist, res` |
| `get_slow_update_msg(self, node_id, avg_n)` | `self, node_id, avg_n, data, msg, res, vec3f` |
| `get_state(self, node_id)` | `self, node_id, data, state_data, calibrationData` |
| `get_euler_msg(self, node_id)` | `self, node_id, data, msg, res` |
| `get_usb_msg(self)` | `self, data, msg` |
| `open_euler_update(self, node_idx)` | `self, node_idx` |
| `update_setting(self, pos_indices, parents_15, bind_map, bind_map_15, rotation_vector, rotation_vector_15, ref_ucs, tpose_ucs_i, root_hmd_apose_quat, update_vr, open_nodes_list, target_height_scale, height_offset, offline_init)` | (15 params) |
| `update_head_angle_calibration(self, ref_ucs, tpose_ucs_i, hmd_local)` | |
| `update_mocap_params(self, data)` | |
| `set_replace_nodes(self, replace_map)` | |
| `open(self)` / `open_port(self, port)` / `write(self, data)` | |

`get_state` varnames confirm: native `rebocap_get_state` returns bytes → parsed as `rebocap_fb.State.State` → `calibrationData` (a `rebocap_fb.CalibrationData` table) → wrapped as `rebocap_worker.TrackerCalibrationData`.
`get_hist` asks native `rebocap_get_hist(ptr,node,hist_type,hist_len)` for a raw float32 byte buffer (e.g. 720 bytes for Mag with hist_len 60 = 60×3 floats) and reshapes it to `(n, row_len)` numpy float32.
`get_slow_update_msg` calls native `rebocap_get_slow_update_msg` → FlatBuffer `SlowUpdateMsg` → fills `vec3f` fields into a Python `SlowUpdateMsg` object.
`get_euler_msg` in this version is **dead code**: it calls `rebocap_py.rebocap_get_euler`, which does not exist (`AttributeError`). Euler streaming goes through the rotation callback instead (§3.3).

### 3.2 `rebocap_py` native functions and how the Python layer calls them (observed live)

Wrapping all `rebocap_py` module attributes for 5 s (payload 11/16) produced exactly these calls (all from Python thread **Dummy-3** = `UIUpdate`/`ui_manager.thread_update_ui`, plus `ThreadPoolExecutor-0_0`):

| native function | observed args | return | rate/caller |
|---|---|---|---|
| `rebocap_get_alive_nodes(ptr)` | `(worker.ptr,)` | `[0,1,2,3,4,7]` | ~6/s, Dummy-3 + ThreadPoolExecutor-0_0 |
| `rebocap_get_hist(ptr, node, hist_type, hist_len)` | e.g. `(ptr, 0, 1, 60)` | 720 bytes (float32 array) | 6/s per node, Dummy-3 (`update_ui_exec`) |
| `rebocap_get_state(ptr, node)` | `(ptr, 0)` | 384 bytes (State FlatBuffer) | ~2–3/s, Dummy-3 |
| `rebocap_get_skeleton_from_ws(ptr)` | `(ptr,)` | `b''` (0 bytes) | ~2–3/s, Dummy-3 |
| `rebocap_get_io_status`, `rebocap_get_slow_update_msg`, … | not called in idle UI state | | |

**No `rebocap_get_pos_and_q` / `rebocap_update_setting` calls happen in steady state either** – they are only triggered by pose-calibration/config actions. Steady-state app pose rendering is therefore done *inside the native core* (or on demand).

Method signatures recovered from the `.pyd` `PyMethodDef` table (`analysis/pyd_sig_probe.py`; 82 entries, absolute pointers at image base `0x180000000`), by disassembling the `PyArg_ParseTuple` format strings:

```
init_rebocap_worker(...)            format "OOOOOOO"   (7 Python objects: worker + callbacks)
destroy_rebocap_worker(handle)      "O"
rebocap_worker_open(handle)         "O"
rebocap_worker_open_with_port(h,port) "OO"
rebocap_update_setting(...)         "OOOOOOOOOOOOOOOO" (16 args)
rebocap_get_pos_and_q(handle)       "O"
rebocap_get_state(handle,node)      "OO"
rebocap_get_hist(handle,node,type,len) "OOOO"
rebocap_get_slow_update_msg(...)    "OOO"
rebocap_open_euler_update(handle,node) "OO"
rebocap_update_mocap_params(handle,data) "OO"
rebocap_update_head_angle_calibration(handle,data) "OO"
rebocap_write_msg(handle,msg)       "OO"
```

Native callback dispatch in `rebocap_py.pyd` (static): there are exactly three helper sites that look up an attribute by name on the Python worker object and call it with a tuple built by `Py_BuildValue("(Oy#)", obj, bytes, len)`:

- `usb_callback` (xref RVA `0x1180ef`),
- `euler_callback` (RVA `0x14b3c5`),
- `serial_exception_callback` (RVA `0x1df486d`).

There is **no** native attribute lookup for `callback`, `frame_process`, `rotation_update`… The main `callback`/`frame_process`/`rotation` callbacks must be the extra `O` arguments passed once in the 7-object `init_rebocap_worker(...)` call at startup.

### 3.3 What the Python callbacks actually receive (live)

**In normal PC-mode steady state the native core never calls any Python callback.** A Frida hook on `python38.dll!PyObject_Call`, `_PyObject_MakeTpCall`, `PyObject_Vectorcall` (payload `analysis/frida_trace_pycall.py`) saw 1,537 Python calls in 4 s, **zero** of them to a `compiled_method`/`compiled_function` (`RebornCapWorker.callback`, `euler_callback`, `frame_process`, `PoseManager.rotation_update` were never invoked). Replacing `worker.update_rotation_func_callback` via `worker.regist_rotation_update(wrapper)` for 2 s also got 0 calls; `regist_rotation_update` only assigns the attribute (`ReadUtil.regist_rotation_update(func)` does the same).

The only way to activate a per-node rotation callback was **`worker.open_euler_update(node)`**:

```
worker.update_rotation_func_callback = wrapper
worker.open_euler_update(0)
→ 30 callbacks/s from Python thread "Dummy-4" (a Python threading.Thread created by open_euler_update)
→ data_bytes is 18 bytes:
   02 00 | ff 21 fd 3c | f6 72 42 bf | 8e 50 26 bf | 9c 58 cd 3a
   ^  ^    ^ float32 x   ^ float32 y   ^ float32 z   ^ float32 w
   |  +-- node_id (0x00 for node 0; 0x07 when node 7 was opened)
   +----- constant 0x02
```

Decoded struct: `<B B 4f` = `[0x02, node_id, w, x, y, z]` (little-endian), and the four floats are **exactly `HistType.Quat` of that node** read at the same instant, e.g. callback `[0.0309, -0.7596, -0.6497, 0.0016]` = `get_hist(0, HistType.Quat, 2)` `[0.0309, -0.75963, -0.64960, 0.0015]` (WXYZ). Only one node streams at a time — opening node 0 replaced node 7's stream. `worker.set_switch(ControlSwitch.SWITCH_CLOSE_EULER_NODE, True)` stops it.

**What `PoseManager.rotation_update(self, data_bytes)` does with it:** nothing but forwarding to the 3D-preview process. By replacing PoseManager attributes with logging proxies (payload 21) while euler update was active, each callback produced exactly:

```
Dummy-4  rotation_update(18 bytes)
Dummy-4  p.rebo_3d_pipe.send_msg(bytes)
```

So `PoseManager.rotation_update(data_bytes)` ≈ `self.rebo_3d_pipe.send_msg(data_bytes)` – it is the pipe bridge that streams raw per-node quaternions to `Rebocap3D.exe`. It is **not** part of the mocap/pose pipeline.

**What `callback(data)` / `frame_process(state_dict)` are for** (not observed live, reconstructed from varnames + `rebocap_fb` schema):
- `callback(self, data, state, fb_root, i, node_id, evt)`: `fb_root` ⇒ `data` is a FlatBuffer; the root is `rebocap_fb.States` (`States.Data(i)` → vector of `State` tables), loops over `i`/`node_id`, builds/updates `state_dict` entries and calls `frame_process(state_dict)`.
- Each `rebocap_fb.FrameData` has accessors: `Acc, Gyro, Mag, MagNorm, EarthAcc, Euler, AlignedQ, Counter, UpdateTs, ErrorFrame, SensorData`. `SensorData` = `{Acc, Gyro, Mag, Quaternion, SendCount}`. `QuaternionF` = `{X, Y, Z, W}`.
- `frame_process(state_dict)` takes that per-node dictionary (the same `worker.state_dict` dict, currently `{}`).
- `euler_callback(data)` / `euler_callback_v1(data)` receive `(worker, bytes)` tuples from native (attribute-name lookup) and parse a `rebocap_fb.EulerMsg` (`EulerMsg.Data(i)`), i.e. only when the euler-update path is enabled.

Because these three callbacks were never invoked during the session, **their exact byte payloads could not be captured live**; the FlatBuffer schema above is the authoritative format they are written against.

### 3.4 `get_usb_msg` / queues

- `worker.usb_q` is a `queue.Queue`; `usb_callback(data)` (native-invoked via `usb_callback` attr lookup, payload `(worker, bytes)`) is the producer (USB reply messages, `drive.Msg.MsgUSBDataReply`); `worker.get_usb_msg()` pops/decodes one into `MsgUSBDataReply` or returns `None`. At rest it returned `None` 3×; `usb_q.unfinished_tasks == 6` right after connect (6 USB replies consumed at open).
- `worker.q` was empty; it is the generic Python work queue (not on the hot data path).

---

## 4. Data formats returned by the native getters (live)

### 4.1 `HistType` enum and `get_hist`

`HistType = {Acc:0, Mag:1, Gyro:2, Quat:3, OriginMag:4, OriginACC:5, OriginGyro:6, EarthAcc:7}`

`worker.get_hist(node_id, hist_type, hist_len)` → `numpy.float32` array:
- `Acc`, `Mag`, `Gyro`, `OriginMag`, `OriginACC`, `OriginGyro`, `EarthAcc`: shape `(hist_len, 3)` (oldest→newest, may contain fewer rows if the ring buffer isn't full — e.g. `Gyro`/`OriginGyro` sometimes came back empty);
- `Quat`: shape `(hist_len, 4)`, order **W, X, Y, Z**.

Live example (node 0, rest):

| hist | values | interpretation |
|---|---|---|
| `Quat` | `[0.0309, -0.7596, -0.6496, 0.0015]` | WXYZ float32; changes smoothly every frame (~60 Hz) |
| `Acc` | `[0.0509, -0.0444, -1.0000]` | g units, calibrated; `‖Acc‖≈1` |
| `Mag` | `[0.0176, 0.2501, 0.4355]` | calibrated field, unit ≈ 0.5 (multiply by `mag_scale` to get `mag_norm_avg`≈1.04) |
| `Gyro` | `[-0.0155, -0.0384, 0.0014]` | calibrated angular rate (order 0.01–0.1; consistent with rad/s after `gyro_scale_d·d2r`≈0.001065 rad/s/LSB) |
| `OriginACC` | `[-164, 245, 4116]` | pre-offset accel in fixed-point units (×`fix_param_acc_scale_d`=0.00024414 → g, ×`fix_param_acc_scale`=0.00239298 → m/s²) |
| `OriginMag` | `[38, 162, 115]` | pre-offset magnetometer counts |
| `OriginGyro` | `[-6, 2, -1]` | pre-offset gyro counts |
| `EarthAcc` | `[-0.0002, 0.0000, 0.0028]` | residual after rotating `Acc` by `Quat`: `R(q)·Acc − (0,0,1)` (≈0 at rest) |

Consistency checks that worked numerically:
- `R(Quat) · Acc = (≈0, ≈0, +1.00)` for every node (EarthAcc is the residual).
- `mag_norm_avg == ‖mag_avg‖ · mag_scale` (node 0: `0.4977 × 2.0862 = 1.038 ≈ 1.036`).
- `OriginACC × 0.00024414` has magnitude ≈1.0 g and after axis exchange ≈ `Acc` (before applying `acc_trans`/`acc_offset`).

### 4.2 `get_state(node)` → `(rebocap_fb.State.State, TrackerCalibrationData)`

`State` FlatBuffer accessors: `NodeId, BatteryVoltage, ChipId(Vec16U8), Freq(Vec4U8), MergeStatus, RegisterCheck, RssiHostRxThis, RssiRxFromHost, UseLegacyAhrs, MagStrictValue, PowerLevel, HardwareCheck, CurrentCounter, AccessCode, FlashError, FrameDataList (vector), CalibrationData, Rgb(Vec3U8), HostVel(Vec3F), VelStaticCounter`.

Observed for all six alive nodes:

| field | value |
|---|---|
| `MergeStatus` | **4** (`MERGE_MODE_9_AHRS_NEW`) |
| `UseLegacyAhrs` | `False` |
| `MagStrictValue` | **39** (anti-mag strength / mag reject value) |
| `HardwareCheck` | 6 |
| `PowerLevel` | 18 |
| `RegisterCheck` | `True` |
| `FrameDataListLength` | 0 at rest (empty vector) |
| `AccessCode` / `FlashError` | 0 / `False` |
| `BatteryVoltage` | 3.808 – 3.837 V |
| `RssiHostRxThis` / `RssiRxFromHost` | ≈ −32…−42 dBm / −40…−48 dBm |
| `CurrentCounter` | ≈ 34973–34978 |
| `VelStaticCounter` | varies (10 … 10621) |
| `Rgb` | per-node LED colour (0..255) |

`TrackerCalibrationData` (`rebocap_worker.py`) fields (all nodes had `align_q = (1,0,0,0)`):

| node | acc_offset | gyro_offset | mag_offset | mag_scale | acc/gyro/mag trans matrices |
|---|---|---|---|---|---|
| 0 | [42.45, 14.05, −24.11] | [1.215, −5.446, 0.977] | [21.23, −7.356, −169.07] | 2.0862 | 3×3 pos/neg for acc, gyro, mag |
| 1 | [83.94, 19.54, −41.47] | [2.948, −7.517, −0.095] | [13.19, 19.85, −99.30] | 2.1038 | " |
| 2 | [44.39, 34.83, −29.36] | [1.624, 0, 3.0] | [−8.17, −22.44, 41.76] | 1.9999 | " |
| 3 | [54.82, 16.81, −38.63] | [−0.616, −6.0, −1.0] | [21.08, 7.47, −93.02] | 2.0311 | " |
| 4 | [43.43, 7.80, 10.54] | [−0.754, −4.881, −2.746] | [7.35, 2.03, 46.19] | 1.9765 | " |
| 7 | [19.30, 5.66, −35.07] | [4.457, −2.890, −3.992] | [−8.83, −12.41, 11.81] | 2.1986 | " |

Typical matrices (node 0): `acc_trans_pos ≈ [[1.0038, 0.00039, −0.002], [0.00016, 0.9996, 0.00007], [−0.00007, 0.0065, 1.0018]]`, `gyro_trans_pos ≈ 1.146·I + small off-diagonals` (pos == neg for gyro), `mag_trans_pos ≈ diag(1.014, 0.973, 1.013) + small off-diagonals`; `acc_trans_neg`/`mag_trans_neg` differ from `pos` only by a small ±0.001–0.012 on the diagonal. `align_q` is identity for all.

### 4.3 `get_slow_update_msg(node, avg_n)` → `SlowUpdateMsg`

Attributes (live, node 0, avg 16): `acc_avg`, `gyro_avg`, `mag_avg` (numpy float32, 3), `mag_norm_avg` (1.2154), `mag_scale` (2.0862), `battery_voltage`, `node_quality` (100.0), `rssi_host_rx_this`, `rssi_rx_from_host`, `update_ts` (epoch s, refreshed ~3/s).

---

## 5. Orientation: what the app's `Quat` really is (vs raw `0x18`)

### 5.1 Raw stream (live, Frida hook on `WINUSB.DLL!WinUsb_ReadPipe`)

36-byte frames `AE AE | type | sub/flags | node | counter | status u16 | quat 4×i16 | acc 3×i16 | mag 3×i16 | hub 3 ASCII | slot | 00 00 | FA FA`.

- Per node only one `0x18` stream: node 0 → hub `"342"` slot 3; nodes 1,2,3,4,7 → hub `"334"`. Other types (`0x09`, `0x0a`, `0x0d`, `0x1a/0x2a/0x3a` bursts, `0x1d/0x2d/0x3d/0xe9/0xed` status/filler) carry no continuous IMU data in this capture (`0x09`/`0x0a` payloads were essentially static per-node descriptors; `0x1a/0x2a/0x3a` bursts ~3–5 Hz).
- Example raw node 0 frame: `aeae180b01470000 d55235e3b0827d0a b01dea197316 2b78c6509d4a 3333340a 0000 fafa`
  → quat int16 `(21205, −7369, −32080, 2685)` → normalised `[0.541, −0.188, −0.819, 0.0685]`.

### 5.2 The app's `HistType.Quat` is **not** the raw `0x18` quaternion

Simultaneous capture (raw WinUSB frames + `get_hist`, same run, rest):

| | raw `0x18` (i16) | raw normalised (WXYZ) | app `HistType.Quat` (WXYZ) |
|---|---|---|---|
| node 0 | (21412, −5076, −32546, −927) | `[0.5448, −0.1287, −0.8283, −0.0234]` | `[0.0309, −0.7596, −0.6496, 0.0015]` |
| node 7 | (21785, −11181, −29615, −2311) | `[0.5659, −0.2904, −0.7693, −0.0600]` | `[0.0457, −0.8330, −0.5513, −0.0017]` |

- Angle between raw and app quaternion is ≈ 90–99° for every node and it is **not** a fixed rotation (the constant relating raw→app differs by ~10–14° between nodes 0 and 7; no signed axis permutation or left/right quaternion product maps raw→app for both).
- The raw `0x18` accelerometer is ≈ `(−0.94, 0.28, 0.22)` (sensor X points up for the flat trackers), while app `Acc` ≈ `(0.05, −0.05, −1.00)` g (sensor Z points up): the native core clearly re-expresses raw sensor data in its own calibrated, Z-up body frame.
- Raw `0x18` quaternion tilt does **not** match raw `0x18` accel (~15° off: `R(q_raw)^T·ẑ` vs −raw_acc direction), whereas app `Quat` is exactly consistent with app `Acc`:
  - `R(Quat)·Acc = (−0.001, 0.001, 1.000)` for all six nodes,
  - `EarthAcc = R(Quat)·Acc − ẑ` (residual ≤ 0.003).
- **TRIAD test:** constructing the orientation directly from the app's calibrated `Acc` (as up) and `Mag` (as heading) reproduces `HistType.Quat` to within **0.04–0.31°** for all six nodes at rest (node 0: 0.09°, node 7: 0.31°). That is the signature of a converged 9-axis acc+mag AHRS solution in the calibrated frame.

**Conclusion:** the app does **not** use the tracker's `0x18` quaternion as-is. Its `HistType.Quat` (and the 18-byte rotation callback payload) is the native core's own orientation output in the calibrated body frame, an acc+mag-consistent quaternion produced after applying the per-node calibration/axis convention. What could *not* be separated with only stationary trackers (and Python-level access) is whether the native core (a) re-runs an AHRS on the calibrated samples, or (b) takes the tracker's onboard quaternion and re-levels/re-heads it with calibrated acc/mag in the host. Either way the raw `0x18` quaternion is not forwarded to pose solving or to the 3D preview.

Additional unsolved observation (documented for honesty): a fixed linear map from the raw `0x18` acc/mag fields to the `OriginACC`/`OriginMag` histories could not be fitted (the raw `0x18` values have 4× the fixed-point resolution of `OriginACC` and a different axis convention; our simultaneous high-rate correlation gave only moderate correlation, likely because of per-frame alignment/timing and the native core's internal resampling). Consequently the raw→`Origin*` exact conversion formula was **not** recovered.

### 5.3 Where the orientation ends up (pipeline as far as verified)

```
tracker 0x18 frames (dongle, 60 Hz/node)
  └─ rebocap_py.pyd native receiver
       ├─ sensor calibration (TrackerCalibrationData: offsets + 3×3 trans pos/neg, mag_scale, align_q)
       ├─ history ring buffers (HistType.*)  ──► Python: get_hist()  [UI, calibration, adaptive stillness]
       ├─ slow averages                     ──► get_slow_update_msg() [UI battery/RSSI/mag]
       ├─ State/CalibrationData FlatBuffers ──► get_state()         [UI, preflight]
       ├─ native AHRS / pose solve (uses MergeStatus 4 + calibration + update_setting params)
       │     ├─ pose → Rebocap3D.exe pipe (normal 3D preview, done in native/pipe)
       │     └─ per-node Quat ──► open_euler_update thread "Dummy-4"
       │                           └─ Python PoseManager.rotation_update(18 B) → Rebo3DPipe.send_msg() → Rebocap3D.exe
       └─ Python only configures it: update_setting / update_mocap_params / update_head_angle_calibration
```

---

## 6. Calibration: where it lives, how it is computed and sent

### 6.1 In-memory / on-disk state

- `ReadUtil` (instance at `PoseManager.read_util`, shared with `CalibrationSession/Recovery/Cache` as `.driver`):
  - `align_q[15]`, `tpose_ucs_i[15]` – per-node `quaternion.quaternion` (identity before pose calibration);
  - `reference_ucs`, `reference_down` – `None` before pose calibration;
  - `current_read_nodes[15]` – per-node read caches (`None` at rest); `cache_nodes = []`;
  - `send_data_buff` – the last 36-byte host→dongle frame built (at rest: `eaea 27 00 c8 c8 15 0000 00000000 0000b400 … afaf` = wake_up, msg_id 21);
  - `com='COM8'`, `baud=2000000`, `sample_rate=60`, `total_nodes=15`, `global_msg_id`, `frame_counter`, `msg_send_lock`, `send_faile_msg = {1:'timeout',2:'device busy',3:'device error! id not match',10:'exception, please check connection'}`.
- `PoseManager`: `root_apose_quat = (1,0,0,0)`, `hmd_apose_quat = (1,0,0,0)`, `origin_t_pose_ucs = None`, `node_reset_data_dict = {}` (all default before pose calibration).
- `CalibrationCache` (QObject; child of CalibrationSession, attached to PoseManager):
  - `path = 'data/cache_sensor_calibrate_data.pkl'` (relative to app cwd ⇒ `C:\Program Files (x86)\Rebocap\data\cache_sensor_calibrate_data.pkl`); **the file did not exist on this machine** at inspection time (calibration was never committed here; `cache.handle()` returned `None`).
  - attributes: `driver`, `device_status`, `capture_record = PoseManager._capture_calibration_record`, `apply_record = PoseManager._apply_cached_record`, `active` (callable), `lock`/`operation_lock` (RLock), `submit` (ThreadPoolExecutor.submit), `suppressed`, `try_loading_previous_data`, `trigger_offline_data_update`; methods `handle()`, `_handle_locked(record, stream, exists, current)`, `queue_save()`, `mark_dirty()`, `clear()`, `request_restore()`, `expiry_changed(enabled)`.
  - `PoseManager._capture_calibration_record()` returned exactly the record dict that gets pickled (defaults at rest):
    ```python
    {'replace_config': {}, 'height_offset': 0.0, 'assume_body_height': None,
     'origin_t_pose_ucs': None, 'root_apose_quat': quaternion(1,0,0,0),
     'hmd_apose_quat': quaternion(1,0,0,0), 'node_reset_data_dict': {}}
    ```
    (`CalibrationRecovery.capture(...)` additionally snapshots `alive_nodes`, tracker `merge_statuses` via `get_state`, `setting_names`, `cache_state`, `worker_replace_config`.)
- `common.acc_calibration.AccCalibrationStore`: per-chip host-side accel scale store (`chip_key`, `encode_chip_id`, `decode_chip_id`, `calculate_scale`; `load(stream)`, `update(values, scales)`); scales are bound to the physical tracker (`chip_id`) via `worker.set_host_acc_scale(node_id, chip_id, scale)`.
- Per-node calibration actually in effect is inside each tracker/native core: `TrackerCalibrationData` from `get_state` (§4.2) + `MergeStatus`/`UseLegacyAhrs`/`MagStrictValue` in `State`.

### 6.2 Sensor calibration flows (Python computes, `ReadUtil` sends to trackers)

From `UiManager` method varnames:

- **Gyro/acc calibration** – `UiManager.calibrate_gyro_async(self)`:
  `start_counters, out_offsets, out_scales, not_stable_nodes, data_failed, chip, calibration, frame_delta, window, acc, gyro, online, same_chip, valid_chip, ready, trace, finite, diff_acc, origin_gyro_norm, min_n, max_n, select_indexes, select_gyro, diff_gyro, gyro_deviation, acc_deviation, current_gyro_offset, scale` → uses `get_hist(Acc/Gyro/OriginGyro)`, stability selection (`get_stable_avg`, `get_axis_stable_avg`), chip-id checks (`get_chip_id`), then `ReadUtil.send_gyro_offsets(...)`, `send_gyro_trans(...)`, `send_acc_offsets(...)`, `send_acc_trans(...)`.
- **Magnetometer calibration** – `UiManager.calibrate_magnet_async(self, simple)`:
  `hist_acc, acc_diff, origin_data, cal_data, msg, audio_path, start_ts, sec, start_point, end_ts, total_frame_len, out_mag_offsets, out_mag_scales, mag_data, hard_iron, soft_iron, cal_mag_0, v, min_n, max_n, idx, valid_mag_0, hard_iron1, soft_iron1, final_hard_iron, origin_scale, diff, send_status, failed_nodes` → collects `get_hist(Mag/OriginMag/Acc)`, fits hard/soft iron with `drive.cal_util.ellipsoid_fit` (numpy lstsq), then `ReadUtil.send_mag_offsets(mag_offsets, mag_norm_scale)` and `send_mag_trans(mag_trans)`.
- **Orientation reset** – `ReadUtil.send_reset_orientation(nodes_data_dict, cancel_event)` builds `MsgSyncOrientation(node_id, msg_id, mag_norm, acc_norm, target_node_id, pkg_type)` with varnames `msgs, alive_nodes, node, v, acc_norm, mag_norm, failed_stu, failed_msgs, failed_nodes`.
- **Anti-magnetic / AHRS mode** –
  - `ReadUtil.send_update_mag_reject(mag_reject_value, target_nodes)` → `MsgSyncData(... mag_reject_value ...)` (current `State.MagStrictValue = 39`, device config `anti_magnet_strength = 12`, `anti_magnet_mode = true` in `current_device_info.json`);
  - `ReadUtil.send_update_use_legacy_ahrs(use_legacy_ahrs, target_nodes)` → `MsgSyncAHRSMode(..., use_legacy, pkg_type, cmd)`;
  - `ReadUtil.change_ahrs_to_9ahrs_new(9axis etc.)`: `change_ahrs_to_9ahrs_new`, `change_ahrs_to_9axis`, `change_ahrs_to_gyro_acc_only`, `change_ahrs_to_gyro_acc_only_new`, `change_ahrs_to_gyro_only`, all via `change_and_verify_merge_status(nodes, status)` / `restore_merge_statuses(statuses)`.
  - Constants: `MERGE_MODE_9_AHRS=0, MERGE_MODE_6_AHRS=1, MERGE_MODE_3_AHRS=2, MERGE_MODE_6_AHRS_NEW=3, MERGE_MODE_9_AHRS_NEW=4`.
- **Wire message classes** (`drive.Msg`): `MsgSyncDataCmd` command ids `ACC_OFFSET=1, GYRO_OFFSET=2, MAGNET_OFFSET=3, RGB=4, MERGE_MODE=5, ACC_SCALE=6, GYRO_SCALE=7, MAG_SCALE=8`; `MsgSyncData(pkg_type, cmd, node_id, target_node_id, msg_id, float_3, merge_mode, scale, mag_reject_value)`; `MsgSyncDataTrans(pkg_type, cmd, node_id, target_node_id, msg_id, trans_data)`; `MsgSyncOrientation`, `MsgSyncAHRSMode`. (`.encode()` returns a 32-byte body; `ReadUtil` wraps it into the 36-byte `EA EA … AF AF` host frame — the on-wire bytes are the same family documented in `DONGLE_NOTES.md`.)
- Scale constants in `drive.pri_driver`: `fix_param_acc_scale_d=0.00024414435` (LSB→g), `fix_param_acc_scale=0.002392981` (LSB→m/s², = `_d*9.8015`), `fix_param_gyro_scale_d=0.06103609` (LSB→deg/s), `fix_param_gyro_scale=0.00106528` (LSB→rad/s), `fix_param_mag_scale=0.0015`, `fix_param_vel_scale_d=0.00098`, `GRAVITY=9.8015`.

### 6.3 Pose calibration (Python computes UCS / T-pose, native solves pose)

`PoseManager` + `CalibrationSession` + `CalibrationSteps`:

- `pose_calibrate_async(mode, calibration_options)` → `CalibrationSession.run(mode, calibration_options, cal_type_msg, vr_mode, title, ts_, cancelled, committed, e, event, recovery_ok, recovery_details, message, level, snapshot, exc)`:
  - `PoseManager.pose_calibrate_async_exec(title, mode, calibration_options)` local names: `replace_config, root_apose_quat, steps, node_get_nv, alive_nodes, alive_nodes_replaced, shoulder_origin, warning_node, open_twice, i`;
  - collects steps via `collect_conventional_calibration_steps` / `collect_adaptive_calibration_steps` (`_collect_calibration_steps`: `steps, wait_for_action, adaptive, title, mode, alive_nodes, replace_config, no_arm, cal_legs, alive_legs, hmd_ground_height_label, hmd_height_advice, hmd_height_warning_shown`);
  - `CalibrationSteps.configure_source(driver, nodes, replace_config)`; `wait_for_action_conventional(... wait_seconds, audio_path ...)` / `wait_for_action_adaptive(pose_name, step, tick_path, capture_path, tick_ready, capture_ready, minimum_wait, window, angle, start, history, next_tick, waiting_for_nodes, ...)`;
  - `AdaptivePoseHistory.update(now_ns, node, data, sample, timestamp, quat)` and `.stable(now_ns, window_seconds, since_ns, threshold_degrees, node, quats)` use `manager.adaptive_calibration.stable_quaternions(samples, now_ns, window_seconds, threshold_degrees, since_ns, cutoff, values, minimum_count, timestamps, quats, norms, dots)` to wait until all nodes' quaternions are stationary (`cal_adaptive_angle=8°`, `still_window=0.5 s`);
  - captures stable poses with `get_last_stable_quat(alive_nodes, value_type, default_v, hist_len, replace_config, captured_samples)` (calls `get_hist(Quat, hist_len)` per node and averages) and `get_last_stable_value/norm` (Mag norms for HMD height advice).
- `PoseManager.calculate_rucs_sensor_space_v1 / _v2(cls, apose, tpose, spose, alive_nodes, shoulder_origin, apose_mag, symmetry_mode, b_pose, …)` – pure-Python subject calibration from captured A-pose/T-pose/S-pose quaternions: computes per-node `tpose_ucs`, `global_ucs_r`, `all_ucs_i`, arm/leg symmetry compensation, `rotation_to_align_vector`, `quat_as_euler`, etc. (locals list in `analysis/payloads/rb_app_02_code.py` output).
- `PoseManager.calibrate_sensor_space(is_vr)` / `pc_calibrate_sensor_space_async` / `vr_calibrate_sensor_space_async`: computes per-node sensor-space alignment from the aligned poses; locals include `full_body_quat, current_quat, hist_mag, magnetometer yaw (mag_axis, mag_normalized), angles, new_node, tmp_aligned_pose, rv, thresh_angle_straight, headset_local, slant_msg, euler_z, compensate_angle_sensor, slants_angle, hmd_r_noy, all_leg_r_bytes, compensate_r_bytes, current_compensate, new_chest_r`.
- Push to native: `PoseManager.update_worker_setting(calibrate, use_offline_data, skeleton_position, ...)` local names `root_hmd_apose_quat, pd, vr_mode, ref_ucs_np, tpose_ucs_i_np, root_hmd_apose_quat_bytes, res` → `worker.update_setting(pos_indices, parents_15, bind_map, bind_map_15, rotation_vector, rotation_vector_15, ref_ucs, tpose_ucs_i, root_hmd_apose_quat, update_vr, open_nodes_list, target_height_scale, height_offset, offline_init)`; also `worker.update_mocap_params(data)` and `worker.update_head_angle_calibration(ref_ucs, tpose_ucs_i, hmd_local)`.
- Calibration cache commit: `CalibrationCache` picks up `PoseManager._capture_calibration_record()` (and `_apply_cached_record(data)` on restore), `CalibrationRecovery.capture/restore` handles rollback on failure; `PoseManager._save_data()` writes a debug recording (`alive_nodes, last_earth_acc, last_acc, last_gyro, last_quat, f`).
- Runtime per-frame python orientation use (only in 3D preview / euler mode): the 18-byte `[2, node, WXYZ]` struct → `Rebo3DPipe.send_msg`.

### 6.4 Relevant config values (live, `common.config.Config.toDict()`)

```
com:  use_new_nine_axis=True, use_new_six_axis=True, cal_six_axis_mode=False,
      six_axis_output_nodes=[0..14] (pickled base64), cal_use_filter=True, cal_equal_mode=True,
      cal_adaptive_enabled=False, cal_adaptive_angle=8, cal_adaptive_first_wait=2.0,
      cal_adaptive_next_wait=1.0, cal_adaptive_still_window=0.5, cal_prepare_wait_seconds=4,
      calibration_cache_ignore_expiration=False, use_ground_ik1=True
pc:   cal_pc_use_cache=True, cal_pc_fast_align=False, cal_pc_auto_reset_interval=0, cal_pc_use_mirror=True
vr:   cal_vr_fast_align=False, cal_vr_anti_slip=False, cal_vr_auto_height=True, ...
```

`config.data` (in `C:\Program Files (x86)\Rebocap\data\config.data`) is the same config serialized by `common.config` (pickled values keyed by group `com/capP_o/vr/pc/sk/usk/...`); `PoseDriveTemp.setting` is the live `Config` instance.

---

## 7. Implications for a native SlimeVR implementation

1. **Do not expect the raw `0x18` quaternion to match the Rebocap app's displayed/working orientation.** In this app build the app's `Quat` is an acc+mag-consistent orientation in a calibrated Z-up body frame (matches TRIAD(Acc,Mag) within ~0.3° at rest), while the raw `0x18` quaternion is in the raw chip frame and was ~90–99° away and ~15° inconsistent with the raw accel. The App-level orientation is the result of the host native core's calibration/axis convention/fusion.
2. **Calibration model to replicate** (per physical tracker):
   - accel: `acc_offset[3]` + `acc_trans_pos/neg[3×3]` (≈1.00 diagonal + 0.5–1% scale, small cross-axis terms 0.0001–0.03);
   - gyro: `gyro_offset[3]` + `gyro_trans_pos/neg[3×3]` (≈1.146–1.152 scale, consistent across nodes);
   - mag: `mag_offset[3]` + `mag_trans_pos/neg[3×3]` (diag ≈0.97–1.025, cross-axis up to 0.04) + scalar `mag_scale` ≈ 1.98–2.20; `mag_norm_avg = ‖mag_avg‖ · mag_scale`;
   - `align_q = identity`; AHRS mode = 4 (`9_AHRS_NEW`), `UseLegacyAhrs=False`, `MagStrictValue=39`.
3. **If a SlimeVR-side equivalent is wanted**, the simplest match to the app's *output* is: transform calibrated accel into a Z-up sensor frame (the mapping from raw chip data to the app frame is fixed per firmware/axis convention), compute a 9-axis AHRS (acc+mag TRIAD gives the static answer already to <0.3°; gyro needed for dynamics), and use the per-node `tpose_ucs_i`/`align_q` only for pose retargeting, not for the sensor quaternion.
4. **`get_hist` units/plumbing** are straightforward to mirror: Quat WXYZ float32; Acc in g; Mag in "mag_scale-normalised" units; Origin* in fixed-point units; `EarthAcc = R(q)·Acc − ẑ`.
5. **Raw 0x18 quaternion glitch issue:** if a SlimeVR native implementation uses raw `0x18` quats directly, it should at minimum re-level with calibrated accelerometer (and head with mag) or use a proper 9-axis filter; the app's Quat does not exhibit raw-quat glitches because it is not the raw quat.

---

## 8. What could not be verified / limitations

- **No motion test.** Trackers stayed stationary; all statements about orientation are static-consistency checks. The dynamic filtering behaviour (smoothing time constants, mag-reject handling, adaptive calibration thresholds) was not exercised.
- **`worker.callback(data)` / `frame_process(state_dict)` / `euler_callback(data)` were never invoked** in normal PC-mode steady state (confirmed with a `PyObject_Call`/`_PyObject_MakeTpCall`/`PyObject_Vectorcall` hook: zero Nuitka compiled-function/method calls in 4 s). Their payload formats are inferred from varnames + the `rebocap_fb.States/State/FrameData/SensorData/EulerMsg` schema, not captured live.
- **Exact raw `0x18` → `OriginACC/OriginMag/OriginQuat` conversion** was not recovered (see §5.2).
- **Whether native core re-runs AHRS or re-levels the onboard quaternion** could not be separated from Python-level introspection (§5.2).
- **Calibration cache file** `data/cache_sensor_calibrate_data.pkl` did not exist (no pose calibration had ever been committed here); its record schema is from `_capture_calibration_record()` defaults, not from a populated file.
- **Pose calibration / sensor calibration actions were not executed** (would change tracker calibration / app state); their flow is reconstructed from function/local-variable names.
- Nuitka compiled functions expose no bytecode/constants (`co_consts` empty), so literal values inside Python functions could not be read; numbers cited come from live objects or native constants.
- One payload probe (`rb_app_14_probe.py`) crashed the app by calling `rebocap_get_pos_and_q`/`rebocap_update_setting` with wrong arg counts (app restarted; not used again).

---

## 9. Helper files created

In `analysis/payloads/` (run inside app with `python tools\rb_pyinject.py analysis\payloads\<file> --timeout 60`; each writes `%LOCALAPPDATA%\Temp\rb_app_<nn>.json`):

| payload | purpose |
|---|---|
| `rb_app_01_modules.py` | module list / worker & PoseManager class members / function metadata |
| `rb_app_02_code.py` | `__code__` varname dumps for worker, PoseManager, ReadUtil, calibration classes |
| `rb_app_03_live.py` | live module/class/object snapshot (calibration managers, config) |
| `rb_app_04_native.py` | `rebocap_py` surface + first `get_hist/get_state/get_slow_update_msg` samples |
| `rb_app_05_rotcb.py` | `SlowUpdateMsg`/`State`/`TrackerCalibrationData` field dump; rotation callback wrap test |
| `rb_app_06_threads.py` | thread stacks + regist_rotation_update paths |
| `rb_app_07_stacks.py` | high-rate thread stack sampling; `rebocap_get_current_frame` |
| `rb_app_08_refs.py` | referrers, `drive.Msg` constructors, UiManager/PoseDriver/Config method varnames |
| `rb_app_09_posedriver.py` | PoseManager/PoseDriver callable varnames + calibration-related symbol search |
| `rb_app_10_instancewrap.py` | instance-attribute wrapping of worker methods (shows Dummy-3 polling) |
| `rb_app_11_nativewrap.py` | wrapping `rebocap_py` functions, observing live native calls & return buffers |
| `rb_app_12_appstate.py` | app_status, UI buttons/stacks/top-level widgets |
| `rb_app_14_probe.py` | (crashed) trial calls of native functions |
| `rb_app_15_ids.py` | object ids / pose pipeline state |
| `rb_app_16_fresh.py` | history freshness + 5 s native-call census |
| `rb_app_17_rawcorr.py` | high-rate `get_hist` sampler for raw↔hist correlation |
| `rb_app_18_euler.py` | `open_euler_update(0)` → captures 18-byte rotation payloads |
| `rb_app_19_eulerstack.py` | euler callback capture + stack sampling + close |
| `rb_app_20_eulermulti.py` | node 7 vs node 0 header bytes; close verification |
| `rb_app_21_rotproxy.py` | proxies PoseManager attrs → shows rotation_update only calls `rebo_3d_pipe.send_msg` |
| `rb_app_22_quats.py` | Quat/Acc/Mag for all alive nodes |
| `rb_app_23_calib.py` | calibration/adaptive class varnames, config groups, slow updates |
| `rb_app_24_state.py` | per-node `get_state` State + full `TrackerCalibrationData` |
| `rb_app_25_msgs.py` | `drive.Msg` class methods/varnames and constants |
| `rb_app_26_fb.py` | `rebocap_fb` table accessor lists |
| `rb_app_27_record.py` | `_capture_calibration_record()` schema |
| `rb_app_28_msgbytes.py` | encodes sample calibration messages (`MsgSyncData/Orientation/AHRSMode`) |

Other host-side helpers in `analysis/`:

- `pyd_sig_probe.py` – parses `rebocap_py.pyd` `PyMethodDef` table, disassembles wrappers, extracts `PyArg_ParseTuple` format strings and string xrefs.
- `frida_trace_pycall.py` – hooks `PyObject_Call`, `_PyObject_MakeTpCall`, `PyObject_Vectorcall` to detect native→Python callback calls; resolves Nuitka `compiled_method.im_func` (offset +16) against a function map.
- `raw_hex_capture.py` / `raw_hex_all.py` – capture raw 36-byte frames (0x18 only / all types) from the app's WinUSB read wrapper.
- `raw_type_hist.py`, `usb_pipe_trace.py`, `readfile_trace.py` – frame-type census via the read wrapper / `WINUSB.DLL!WinUsb_ReadPipe` / `KERNEL32!ReadFile`.

Key raw result files are in `%LOCALAPPDATA%\Temp\rb_app_*.json` (and `%TEMP%\rb_raw_*.json`); the app instance launched for this investigation was closed afterwards.
