# Rebocap Tracker Reverse Engineering

Protocol, firmware and app reverse-engineering notes, tools, captures and decrypted firmware for the **Rebocap VR trackers** (USB dongle `VID_248A:PID_8002`, tracker firmware v7–v19, dongle firmware v7–v10).

The goal of this work is native support for Rebocap trackers in [SlimeVR](https://github.com/SlimeVR/SlimeVR-Server) without the Rebocap app or a UDP bridge.

> **Native SlimeVR fork:** [RoseOO/SlimeVR-Server](https://github.com/RoseOO/SlimeVR-Server) - adds native Rebocap support in SlimeVR Server (orientation, magnetometer, battery, RSSI, RGB LEDs, calibration, tap gestures, identify/calibration UI, power/RF/AHRS controls and node-ID change).

## Targeted firmware

The protocol work, captures and the native SlimeVR implementation target:

| Device | Target firmware | Image / notes |
|---|---|---|
| **Tracker** | **v19** | `decrypted/firm_19.bin` (66,985 bytes). All live tests (streaming, calibration, power/RF controls, LED, node-ID change) were done on fw v19. The frame format is the same family as v7-v18, but anything newer than v19 is untested. |
| **Dongle / receiver** | **v10** | `decrypted/host_firm_10.bin` (23,233 bytes), USB `VID_248A:PID_8002` (WinUSB). The native reader targets the v10 USB frame set (`0x09` status/chip-ID + XOR-whitened `0x18` IMU stream). Dongle v9 captures are also covered by the notes; older/newer dongle firmware is not guaranteed. |

**Firmware updates are NOT done by SlimeVR or by the tools here.** To update the Rebocap dongle
or tracker firmware you must use the official **Rebocap beta app** (the beta channel,
e.g. `Release_V02_Beta03.4.1`, which carries the newer receiver/tracker firmware
updates; the stable app may not offer them). After updating, check the versions first:
a tracker newer than v19 or a dongle newer than v10 may change frames or the node-ID
command and require fresh reverse engineering. Do not assume forward compatibility.

## Key findings

### USB / dongle wire format

- 36-byte frames: `AE AE <32-byte body> FA FA` (dongle → host), `EA EA <32-byte body> AF AF` (host → dongle).
- `body[0]` = type; `body[2]` = node 0..14 for tracker frames (live IMU `0x18`/`0x08`/`0x98`, status/chip-id `0x09`/`0x19`, status `0xE9`/`0xF9`, calibration/control `0x0A`/`0x1A`/`0x2A`/`0x3A`, alternate offsets `0x4A`). `body[0]` low nibble `D` (`0x0D`/`0x1D`/`0x2D`/`0x3D`/`0xED`/`0xFD`) is **dongle receiver hardware/statistics** (`body[2]` = host cfg, not a node; firmware, RF vector, three banks of per-slot data). Low nibble `F` is a dongle-local USB reply/ACK path; `0x0E` is a conditional tracker IMU branch seen in firmware but not in captures. See [`docs/decomp_command_audit.md`](docs/decomp_command_audit.md).

### The `0x18` payload is XOR-whitened (why raw decoding looked "glitchy")

Live IMU frames XOR body bytes `0x06..0x1D` with a 16-byte pad and a u16 key:

```
pad[16] = body[0x0B..0x1A] of the node's latest 0x09/0x19 frame  (the "chip ID")
k       = u16 LE at body[0x1E..0x1F]                              (0 in all captures)
for i in 0..15: body[0x06+i] ^= pad[i] ^ k_byte[i&1]
for i in 0..7 : body[0x16+i] ^= pad[i] ^ k_byte[i&1]
```

Without this step, quaternion components appear to randomly flip sign during motion (the top bit of the pad is constant, lower bits carry). After un-whitening, **100%** of captured `0x18` frames pass the native unit-norm check (`|q|/30000 ∈ [0.99, 1.01]`), and there is no host-side AHRS or sign-repair filter in the Rebocap stack.

- `body[6..13]` = quaternion W, X, Y, Z as four int16 LE / 30000.
- `body[14..19]` = accelerometer X, Y, Z (int16 LE, ~4096 LSB/g, ±8 g).
- `body[20..25]` = magnetometer X, Y, Z (int16 LE, native scale ×0.0015 G per LSB).
- `0x09/0x19` status: `body[4..6]` = raw gyro int8; `body[7]` = flags (bit0, merge-mode bits1..3, bit4 battery-voltage normalise, ...); `body[8]` = RSSI (`signed int8 - 110` dBm); `body[9..10]` = battery voltage sample (u16 LE, mV; native applies a 101-entry lookup when flag bit4 is set); `body[11..26]` = 16-byte chip ID; `body[27..29]` = reported RGB.
- `0xE9/0xF9` status: shares flags `body[7]`, tracker-side RSSI `body[8]`, battery voltage `body[9..10]`, RGB/hardware/register tail `body[27..31]`; plus `body[11..16]` i16 gyro triplet, `body[17..20]` u32 uptime (seconds, inferred), `body[21..22]` frequency-offset sample (signed **11-bit**, e.g. raw `0x07FC` -> -4; native EWMA 0.95/0.05), `body[23..24]` tracker firmware version, `body[25..26]` zero. Battery percentage is derived from the shared voltage sample in both status paths; the frequency-offset sample is NOT battery percent.

### Coordinate frames

- The tracker quaternion is a right-handed **body → earth** rotation with **Z up** (earth frame), covering the tracker's onboard 9-axis AHRS (Mahony/Madgwick-style in tracker firmware, no host fusion).
- Native Rebocap body frame uses accelerometer/gyro remap `(x, y, z) → (y, x, −z)` (180° about `(1,1,0)/√2`); in that frame local +Z points physically down.
- SlimeVR world is Y-up right-handed. Correct conversion used in the SlimeVR fork:

```
q_slimevr = R_x(−90°) * q_raw * R_y(180°)
```

`R_x(−90°)` maps earth Z-up → SlimeVR Y-up; `R_y(180°)` (`X→−X, Y→Y, Z→−Z`) aligns Rebocap's body axes (blue +Z up, pitch/roll axes) with the physical device.

### Host → dongle commands

All commands use the same 36-byte envelope; `body[0] = pkg_type | (cmd << 4)` (pkg_type 1 for host commands), `body[2]=0xC8`, `body[3]=target node`, `body[4..5]=msg id u16 LE | 0x8000`, payload from `body[10]` (or `body[8]` for trans matrices).

| cmd | name | notes |
|---|---|---|
| 1,2,3 | `ACC_OFFSET`, `GYRO_OFFSET`, `MAG_OFFSET` | 3 floats LE at body[10..21]; scale at body[24..27] (1.0, or `mag_scale` for cmd 3); `mag_reject` byte at body[28] (anti-magnetic strength = `41 − value` for 1..40) |
| 4 | `RGB` | RGB at body[29..31] |
| 5 | `MERGE_MODE` | merge mode u8 body[22], scale body[24..27]=1.0, mag_reject body[28], CRC16 at body[30..31] |
| 6,7,8 | `ACC_SCALE`, `GYRO_SCALE`, `MAG_SCALE` | `MsgSyncDataTrans`: 12 × u16 LE at body[8..31] (3×3 pos matrix + 3 neg diagonal); diag = `trunc((x−0.85)*150000)` (0 if x<0.88), offdiag = `trunc(float32(x+0.2)*150000)` |
| 10 | `AHRS_MODE` | body[0]=0xA1, body[22]=0 or 10 (`use_legacy_ahrs`) |
| 0x07 (pkg 7) | `SYNC_ORIENTATION` | body[11]=0x24, acc_norm float at body[24..27], mag_norm float at body[28..31] |
| 0x41 | RGB (same as cmd 4) | confirmed working |
| 0x27 | host presence | dongle-local only: target `0xC8`, `body[12..15]` = u32 LE seconds (180); never send to a tracker |
| 0x20 | activate_node | unicast tracker handshake, 22-byte device-bound credential at `body[10..31]`; zero payload does not authenticate; cannot revive a halted tracker |
| 0x23 | node ID change | normal variant + CRC-16 (unauthenticated, verified live); see below |

- **CRC16** (merge-mode cmd 5 only): CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over body bytes `[0, 2, 3, 4, 5, 10..29]`, stored LE at body[30..31].
- `0x0E/0x1F`-style frames (nibble `F`) are forwarded by the native core to Python (`usb_callback`), not required for live tracking.

### Calibration

The Rebocap app computes calibration host-side and writes it to the tracker:

- **Gyro/acc**: despite earlier assumptions, `calibrate_gyro_async` only computes/sends `gyro_offset` (cmd 2: `swap_axis(mean of OriginGyro rows with norm in p20..p80))` and a host-side per-chip acceleration scale; it does **not** send acc offsets or acc/gyro transformation matrices (cmd 1/6/7) — those matrices are factory data the app only reads. Stillness checks use gyro norm p1..p99 deviation ≤10 and acc deviation ≤50; see [`docs/decomp_gyro_calib_algo.md`](docs/decomp_gyro_calib_algo.md).
- **Magnetometer**: fit ellipsoid (hard/soft iron) over raw mag samples while rotating; `send_mag_offsets(offsets, mag_scale)` (cmd 3) and `send_mag_trans` (cmd 8). Native applies `mag = trans * (raw − offset) * 0.0015`, `mag_norm = |mag| * mag_scale`.
- **Orientation reset**: `MsgSyncOrientation` (pkg 7 cmd 0, `body[11]=0x24/0x25` which are identical) with positive scale factors `(acc_norm=1.0, mag_norm≈1/|mag|)`; re-seeds full orientation from current acc+mag (RAM-only, not persisted, never halt/restart). See [`docs/decomp_orientation_reset.md`](docs/decomp_orientation_reset.md).
- **Anti-magnetic / AHRS**: `send_update_mag_reject` re-sends cmd 3 with current mag calibration and `body[28]=41−value`; AHRS merge modes 0..4 via cmd 5 and legacy selector via cmd 10.

See [`docs/calibration_protocol.md`](docs/calibration_protocol.md) for every captured frame and the SlimeVR-side implementation notes.

### Node-ID change (working, verified live)

The normal `0x23` command is **unauthenticated** and works on firmware v19. The `body[10]=0xAE` form is a *different*, authenticated variant that we initially (mistakenly) targeted; its verify routine lives in the unreadable low-flash library (`0x20005960`).

Working frame (32-byte body, sent as `EA EA | body | AF AF`):

| offset | value |
|---|---|
| 0 | `0x23` |
| 1 | `0x00` |
| 2 | `0x00` |
| 3 | current tracker ID 0..14 |
| 4..9 | 0 |
| 10 | `0x00` (normal variant) |
| 11..13 | 0 |
| 14 | new tracker ID 0..14 |
| 15 | `(0x23 + sum(body[2..14])) & 0xFF` |
| 16..29 | 0 |
| 30..31 | CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over bytes `[0, 2, 3, 4, 5, 10..29]`, little-endian |

Tracker-side behaviour (fw v19): runtime config at `0x80640`, runtime ID at `0x80648`, persistent record at flash `0x8F000`, persistent ID at `0x8F008` (16-byte record, magic **`0xEA3B80AC`**). New ID is clamped to ≤14, the 15-slot TDMA scheduling parameter is recalculated as `(newId + 1) % 15`, config dirty flag set and saved to flash (survives power cycling). Default/fallback ID sources: `0x8617C` and fallback 14. Dongle forwards tracker-targeted frames (`body[3] < 0xC8`) via its generic path; its own `0x23` handler is a local-only host-node command for `body[3]` in `0xC8..0xFE` that must not be used with `body[3]=0xC8` for remapping.

Live verification (2026-12-25): node 7 → 8 and back 8 → 7 via the SlimeVR API and via `tools/nodeid_sweep_test.py --mode normal`; tracker appeared under the new ID immediately and kept it. Avoid assigning duplicate IDs (they share a TDMA slot).

Earlier investigations of the `0xAE` authenticated variant are kept for reference in [`docs/decomp_nodeid_report.md`](docs/decomp_nodeid_report.md), [`docs/decomp_nodeid_auth_report.md`](docs/decomp_nodeid_auth_report.md), [`docs/decomp_nodeid_auth_debug.md`](docs/decomp_nodeid_auth_debug.md), [`docs/decomp_nodeid_next.md`](docs/decomp_nodeid_next.md), [`docs/decomp_nodeid_hostnode.md`](docs/decomp_nodeid_hostnode.md) and [`docs/decomp_flash_access.md`](docs/decomp_flash_access.md).

### Power / sleep / RF power

- **Shutdown**: `MsgSyncShutDown` pkg7 cmd0 (`body[0]=0x07`, target node, `body[11]=0x00`). Tracker halts (no RF handler runs) → needs a physical power cycle. Live test on node 3 confirmed immediate stop; wake/restart/zero-payload activate did not revive it.
- **Restart**: same frame with `body[11]=0x23` (app's `send_restart`); **orientation reset**: `body[11]=0x24/0x25` with acc_norm at `body[24..27]` and mag_norm at `body[28..31]`. `body[12]` is not read by the tracker.
- **Heartbeat**: `0x27` to the dongle itself (`body[0]=0x27`, target `0xC8`, u32 LE seconds `body[12..15]=180`); dongle-local host-presence lease, never transmitted to trackers.
- **Activate**: `0x20` unicast tracker handshake with a **22-byte** payload at `body[10..31]` (device-bound credential; zero payload does not authenticate). Neither `0x20` nor `0x27` can revive a tracker halted by `0x07` shutdown/restart - physical power-on is required. See [`docs/decomp_activate_token.md`](docs/decomp_activate_token.md).
- **RF power**: `0x91` with `body[23]=wire` stored unvalidated in RAM; app UI `level = 28 - wire` (tested levels 0..18; encoder rejects 19+; default wire 18 -> level 10).
- **RGB echo**: `0x41` RGB is stored and reported back in `0x09/0x19` `body[0x1b..0x1d]` — useful as a per-node delivery probe.

## Repository layout

```
docs/                         reverse-engineering reports and protocol notes
  REPORT.md                   initial dongle/protocol report
  DONGLE_NOTES.md             early dongle notes (some early assumptions superseded)
  NODE_ID_MAPPING.md          node → body-part mapping observations
  decomp_native_report.md     rebocap_py.pyd: dispatch, frame parsing, whitening, no host AHRS
  decomp_firmware_report.md   tracker fw v19 / dongle fw v10: AHRS, packet builder, diffs
  decomp_app_report.md        Rebocap app Python layer: workers, calibration, config
  decomp_nodeid_report.md     node-ID change command and firmware handler
  decomp_nodeid_auth_report.md node-ID auth: key is the chip ID; dongle two-step; sweep plan
  decomp_nodeid_auth_debug.md post-mortem of failed live sweep: dongle 0x23 is local-only; direct forwarding path
  decomp_nodeid_next.md       0xED CRC16 formula, tail variants tried, verify callee analysis
  decomp_nodeid_hostnode.md   proof dongle host-node id does not affect tracker forwarding
  decomp_power_controls.md    0x07/0x27 (shutdown/restart/orientation), 0x20 activate, 0x91 RF power, RGB echo
  decomp_flash_access.md      OTA/flash handlers: no flash readout; OTA writer only app slots; no route to 0x8F000
  calibration_protocol.md     captured calibration/AHRS/anti-mag/RGB/orientation frames
decomp_calib_frames.md      tracker 0x0a/0x1a/0x2a/0x3a/0x4a calibration frames decoded (offsets, 3x3 matrices, mag_scale)
decomp_orientation_reset.md 0x07/body[11]=0x24/0x25 orientation reset: firmware, app caller, live behaviour, recommended values
decomp_activate_token.md     0x20 activate (22-byte credential handshake, cannot revive halted tracker) vs 0x27 dongle host-presence heartbeat
decomp_gyro_calib_algo.md    app calibrate_gyro_async math: gyro_offset = swap_axis(p20-80 norm-trimmed mean), host acc scale; mag ellipsoid notes
decomp_command_audit.md      full command/returned-data coverage audit + corrections/errata (battery/RSSI, ?D receiver info, types, docs)
decomp_firmware_gap_review.md  firmware v19/v10 gap review: both RSSIs, health flags, uptime, 11-bit freq offset, 4A expiry, class-D validation
  hashes.txt                  firmware and image hashes
  HARDWARE_AND_FIRMWARE.md    MCU/IMU/magnetometer/radio hardware notes, FCC links, offsets and open hardware checklist
firmware/
  decrypted/                  decrypted tracker firmware (firm_7..firm_19) and dongle firmware (host_firm_7..10)
  original/                   original (encrypted) firmware images
tools/                        USB capture, Frida hooks/py-injection, firmware decrypt, Python bridge/remap tools
  rebocap_id_manager.py       standalone tracker viewer/node-ID remapper GUI source
  RebocapIDManager.exe        standalone Windows x64 build (view trackers, remap IDs, restore remembered default IDs)
analysis/
  *.py                        helper scripts (capstone/PE/RE analyses, whitening verifier, stats)
  payloads/                   Frida payloads run inside the Rebocap app for offline encoding/introspection
  captures/                   raw USB frame captures (idle, motion "wiggle", multi-node, firmware v10)
  listings/                   disassembly/string/hash listing dumps
```

> Note: `docs/decomp_app_report.md` §5.2/§7 originally concluded that the app's displayed `Quat` was not the raw `0x18` quaternion. That conclusion was an artifact of comparing against the still-whitened frame; after un-whitening, the app's quaternion matches the tracker's `0x18` quaternion (see the native-core report and `calibration_protocol.md`).

## Using the tools

Requirements: Python 3.10+ (capture/bridge tools), `capstone`, `frida`, `numpy` (for payloads/analysis). Firmware analysis targets Telink TLSR9 RISC-V; native core is x86-64 Windows PE.

### Rebocap Tracker ID Manager (standalone exe)

`tools/RebocapIDManager.exe` is a small Windows x64 GUI (no Python/Java required) for
viewing connected trackers and remapping node IDs without SlimeVR or the Rebocap app.
Close SlimeVR and the Rebocap app first (only one program can own the dongle).

- Shows each tracker's **node ID + body-part position** (e.g. `7 = Chest`, `0 = Waist`),
  16-byte chip ID, remembered default ID + position, firmware, RSSI and online state
  (trackers are recognised by chip ID, even if their node ID changed). The target
  position for the selected new node ID is shown live next to the remap controls.
- **Remembers chip IDs automatically**: the first node ID at which a chip is seen is
  stored as its **default ID** in `%APPDATA%\RebocapIDManager\state.json`.
- **Change node ID**: select a tracker, choose 0-14 and apply (non-blocking inline
  confirmation, collision check against remembered trackers). Uses the normal `0x23`
  frame with CRC-16.
- **Restore default IDs**: moves every online remembered tracker back to its stored
  default ID, using a free temporary ID to resolve swaps/cycles safely; offline
  blockers are reported instead of risking a collision.
- **Set default to node** / **Set default = current** lets you correct the remembered
  default for a chip (e.g. if the first run happened after an ID was already changed).
- Source: `tools/rebocap_id_manager.py`; headless diagnostic:
  `python tools/rebocap_id_manager.py --probe 5`.

- `tools/rb_hook_usb.py` — Frida hook of `WinUsb_WritePipe`/`ReadPipe` to log host ↔ dongle frames.
- `tools/rb_pyinject.py payload.py` — run Python payloads inside the Rebocap app (requires the app running, CPython 3.8 embedded).
- `analysis/payloads/*.py` — payloads for message encoding, calibration capture, app introspection.
- `analysis/verify_whiten.py analysis/captures/dongle_capture_fw10.bin` — verifies un-whitening + norm check.
- `tools/bruteforce_decrypt.py` — decrypts original tracker/dongle firmware images.
- `tools/rebocap_slimevr_bridge.py` — early standalone UDP bridge (historical reference; the native SlimeVR fork supersedes it).
- `tools/nodeid_sweep_test.py` — standalone `0x23` node-ID CHECK-2 sweep experiment (opens the dongle directly; variants `chip`/`rev`/`zeros`; auto-reverts on success).
- `analysis/native_re.py`, `analysis/q.py`, `analysis/rv_xref.py` — PE / RISC-V xref and disassembly helpers.

## Hardware and firmware

See [`docs/HARDWARE_AND_FIRMWARE.md`](docs/HARDWARE_AND_FIRMWARE.md) for the hardware/firmware
investigation notes: Telink TLSR9218 (B91) MCU evidence, ST LSM6DSR-family IMU, LIS2MDL /
MMC3680KJ magnetometer variants, I²C/SPI register details, FCC radio data and the open
hardware RE checklist (offsets are raw firmware file offsets).

## Related project

- **SlimeVR Server with native Rebocap support:** <https://github.com/RoseOO/SlimeVR-Server>

## Disclaimer

Independent interoperability research. Firmware images and application binaries remain the property of their respective owners (Rebocap / Shenzhen Reborn Technology); decrypted firmware and captures are included solely for protocol analysis and interoperability. No warranty; use at your own risk.
