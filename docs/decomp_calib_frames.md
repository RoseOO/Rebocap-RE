# Rebocap tracker→host calibration frames (`0x0a`, `0x1a`, `0x2a`, `0x3a`, `0x4a`) — full decode

Scope: decode the 32-byte body of every class-2 frame (low nibble `0xa`) sent by the trackers
(firmware v19; also seen with dongle fw9/fw10) and consumed by the native core
(`rebocap_py.pyd`, `sub_146960` at RVA `0x146960`) so SlimeVR can parse each node's **current
tracker-stored calibration** (offsets, 3×3 pos/neg acc/gyro/mag matrices, `mag_scale`, plus
merge/power/AHRS/mag-strictness flags).

Method (all offline, no dongle/process touched):
* static disassembly of the native handlers `0x146960`, `0x1474e0` (subcmd 0), `0x1455a0` (matrix
  decoder), `0x49cb30` (subcmd 1), `0x49cb90` (subcmd 2), `0x49d4f0` (subcmd 3), `0x142590`
  (calibration apply), `0x150c50` (timer/validity logic);
* **unicorn emulation** of `0x146960`/`0x1455a0`/`0x1474e0` on the real and synthetic bodies
  (used to confirm every lane/byte order and every gate);
* tracker fw19 listing (`analysis/firm19.lst`, image `decrypted/firm_19.bin`): frame builder at
  `0x2160..0x23e4` (all five subcmds), offset float→(int16 mantissa,int8 exp) compressor at `0x4b18`,
  host-command handlers at `0x2d60..0x3400`;
* validation against the live app dump `%LOCALAPPDATA%\Temp\rb_app_24.json` (nodes 0–4, 2026-12-25
  14:10) and all capture files in `analysis/dongle_capture_*.bin`.

---

## 0. TL;DR

| type | subcmd | direction | payload (32-byte body, offsets from body[0]) | native target |
|---|---|---|---|---|
| `0x0a` | 0 | tracker→host, **periodic ~6 Hz** (twice per burst) | **9 offsets** (acc,gyro,mag) as 9×(u16 mantissa @ `0x03+2i`, int8 exp/sign @ `0x15+i`), `/15000` | `State+0x4c..0x6f` (via `0x1474e0`) |
| `0x1a` | 1 | tracker→host, **periodic ~3 Hz** | **acc** 3×3 pos+neg (12×u16 LE @ `0x03..0x1a`); f32 @ `0x1b` (observed `10.0`, ignored) | `State+0x70` (pos), `+0x94` (neg) |
| `0x2a` | 2 | tracker→host, **periodic ~3 Hz** | **gyro** 3×3 pos+neg (12×u16 LE @ `0x03..0x1a`); f32 @ `0x1b` = RF power "show" value (`10.0`) | `State+0xb8` (pos), `+0xdc` (neg); `State+0x194 = 28 - clamp(power,10,27)` |
| `0x3a` | 3 | tracker→host, **periodic ~3 Hz** | **mag** 3×3 pos+neg (12×u16 LE @ `0x03..0x1a`); f32 @ `0x1b` = **`mag_scale`** | `State+0x100` (pos), `+0x124` (neg), `State+0x148` (mag_scale) |
| `0x4a` | 4 | tracker→host, **never observed** (fw19 has a builder, but all captures only show `0x0a`) | **9 offsets** as 9× 24-bit "truncated float32" @ `0x03..0x1d` (low byte forced 0), XOR checksum @ `0x1e` | `State+0x4c..0x6f`, sets calib-valid `State+0x196=1`, resets timer `0x198=0` |

All four observed frames are sent in a fixed per-node burst `0x0a, 0x1a, 0x2a, 0x3a, 0x0a` about
every 333 ms for as long as the node streams, and their payload is rebuilt from the tracker's live
calibration struct each time (so parsing them gives current calibration at any time, including
changes made by host `ACC/GYRO/MAG_OFFSET` and `ACC/GYRO/MAG_SCALE` commands).

The node-0 capture frames from `dongle_capture_fw10.bin` decode **exactly** to the app's
`TrackerCalibrationData` from `rb_app_24.json` (all 9 offsets, `mag_scale`, all 18 matrix entries;
max difference 3e-6, i.e. the 1e-6 rounding of the dump). All 6 nodes in `dongle_capture_fw10.bin`
(nodes 0,1,2,3,4,7) match the app's calibrations. Earlier captures (12:37–13:20) differ **only in
`mag_scale`** for some nodes, which directly proves the frames track calibration changes over time.

---

## 1. Envelope and class-2 dispatch (native)

* USB frame: `AE AE | body[0..31] | FA FA` (36 bytes). In SlimeVR's existing parser
  (`processFrame(frame)`), `body[i] = frame[i+2]`, `type = frame[2] = body[0]`,
  `node = frame[4] = body[2]`.
* Native `Manager::on_packet` (`0x150c50`): for low nibble `0xa` calls `0x146960(body, State*)`.
  `node = body[2]` (0..14, `0xc8`=OMNI).
* `0x146960`:
  1. If high nibble of `body[0]` is `4` (`0x4a`): validate XOR checksum (below); on failure return
     immediately (nothing updated).
  2. Update flags from `body[0x1f]` for **every** class-2 frame:
     * `State+0x195` (`use_legacy_ahrs`) = `body[0x1f] >> 7` (1 bit)
     * `v = body[0x1f] & 0x7f`; `State+0x19c` (`mag_strict_value`) = `v <= 40 ? 41 - v : 39`
       (default 39 = `0x27`; this is the anti-magnetic strength 1..40 the host set via
       `send_update_mag_reject`, since the host sends `mag_reject = 41 - strength`).
  3. Switch on `body[0] >> 4` (subcmd 0..4):
     * `0` → only if `State+0x196 == 0` (calibration not valid): `0x1474e0(body, State)`; then
       `State+0x19a = 1`
     * `1` → `0x49cb30(body, State)` (calls `0x1455a0(body, State+0x70, State+0x94)`), then
       `State+0x19b = 1`
     * `2` → `0x49cb90(body, State)` (calls `0x1455a0(body, State+0xb8, State+0xdc)`, then power)
     * `3` → `0x49d4f0(body, State)` (calls `0x1455a0(body, State+0x100, State+0x124)`, then mag_scale)
     * `4` → decode 9 truncated floats; if all finite and `|x| <= 1e6`: write `State+0x4c..0x6f`,
       set `State+0x196 = 1`, `State+0x198 = 0`
     * other high nibbles: only the flags step above.

`State` calibration layout (native, floats):

| State offset | field |
|---|---|
| `0x4c..0x57` | `acc_offset[3]` |
| `0x58..0x63` | `gyro_offset[3]` |
| `0x64..0x6f` | `mag_offset[3]` |
| `0x70..0x93` / `0x94..0xb7` | `acc_trans_pos` / `acc_trans_neg` (row-major 3×3) |
| `0xb8..0xdb` / `0xdc..0xff` | `gyro_trans_pos` / `gyro_trans_neg` |
| `0x100..0x123` / `0x124..0x147` | `mag_trans_pos` / `mag_trans_neg` |
| `0x148` | `mag_scale` (ctor default 2.0) |
| `0x194` | power level (byte, ctor 0; see `0x2a`) |
| `0x195` | `use_legacy_ahrs` (byte) |
| `0x196` | calibration-valid flag (byte, ctor 0) |
| `0x198` | u16 counter of accepted `0x18` frames since last `0x4a` |
| `0x19a` / `0x19b` | "acc offsets / acc matrix received" flags (bytes) |
| `0x19c` | `mag_strict_value` (byte, ctor `0x27` = 39) |

---

## 2. Matrix frames `0x1a` / `0x2a` / `0x3a` (subcmds 1/2/3)

Common 32-byte body layout:

| body bytes | field |
|---|---|
| `0x00` | type: `0x1a` (acc), `0x2a` (gyro), `0x3a` (mag) |
| `0x01` | ignored by native; toggles `0x00`/`0x20` on consecutive frames of the burst (do not use) |
| `0x02` | node id 0..14 |
| `0x03..0x1a` | **12 × uint16 LE** `w[0..11]` = matrix packed fixed-point (24 bytes) |
| `0x1b..0x1e` | **float32 LE** `aux` (subcmd-dependent: see below) |
| `0x1f` | flags: bit7 = legacy AHRS, bits6:0 = `mag_reject` wire value (2 → strength 39) |

### 2.1 The 12 words (`0x1455a0`)

`w[i] = u16le(body, 0x03 + 2*i)`; the matrix is **row-major**:

```
pos = [ w0  w1  w2 ]
      [ w3  w4  w5 ]
      [ w6  w7  w8 ]

pos[r][c] = w[r*3+c] / 150000.0 + (r == c ? 0.85 : -0.2)

neg = pos, but diagonal replaced from w9,w10,w11:
neg[0][0] = w9  / 150000.0 + 0.85
neg[1][1] = w10 / 150000.0 + 0.85
neg[2][2] = w11 / 150000.0 + 0.85
```

Notes:
* The native code computes the constant term with `addps 0.85` (diag lanes w0,w4,w8,w9,w10,w11)
  and `subps 0.2` (off-diagonal lanes w1,w2,w3,w5,w6,w7), divide-by-`150000.0` (`0x1fb2fd0`),
  constants `0.85` (`0x1fb2930`), `0.2` (`0x1fb2910`).
* **Neg off-diagonals are not transmitted separately**: native copies the whole `pos` matrix to
  `neg` and only overwrites the three diagonal entries. Verified by emulating `0x1455a0` and
  matching the app dump (e.g. node 0 `acc_trans_neg` off-diagonals == `acc_trans_pos`
  off-diagonals).
* How native consumes them (`0x142590`): `d = vec - offset`; per component axis `a`, if
  `d[a] >= 0` use `pos` row `a`, else `neg` row `a` (because `neg` off-diagonals == `pos`, only the
  diagonal sign branch differs). Vectors are remapped `(y, x, -z)` for acc and gyro, `(x,y,z)` for
  mag, before subtracting the offset.
* Scale chosen so identity/off-diagonal-zero round-trips: diag `1.0 ↔ 22500`, off-diag `0.0 ↔ 30000`.
* `u16` unsigned; values fit comfortably (diag range roughly 0.6..1.4, off-diag ±0.24).

### 2.2 Aux float `body[0x1b..0x1e]`

* **`0x1a` (acc):** ignored by `0x49cb30`. In all captures = `10.0f` (`00 00 20 41`). Keep as
  reserved.
* **`0x2a` (gyro):** `p = f32le(body,0x1b)`; native: `e = cvttss2si(p)`; if `e` is NaN/out-of-range
  or not in `10..27`, `e = 10`; then `State+0x194 = 28 - e`. Called `PowerLevel` in the app
  (`rb_app_24.json`: `PowerLevel = 18` for all nodes, and `28 - 10 = 18`). In all captures
  `p = 10.0f` → 18.
* **`0x3a` (mag):** `s = f32le(body,0x1b)` = **`mag_scale`**. Native accepts it only if
  `s` is finite and `1e-4 < s < 10000` (strict; constants `0x1fb2868 = 1e-4`, `0x1fb28b0 = 10000`);
  otherwise `State+0x148` keeps its previous value. No NaN check beyond `ucomiss` (NaN rejected).
  Node 0 sample = `2.0862178802490234` (bytes `98 84 05 40`), exactly the app's `mag_scale`.

### 2.3 Node-0 reference decode (from the provided raw frames)

| type | raw body hex |
|---|---|
| `0x1a` | `1a20001d5a6b7500744875a9573b752575fb78f858cf589359bd590000204102` |
| `0x2a` | `2a000040acd17dfc72e06be8ab8874ea76cb78e8ad40ace8abe8ad0000204102` |
| `0x3a` | `3a2000df5feb624c750a752b483375c1784976c35f905e074460669884054002` |

Decoded (row-major; `neg` off-diagonals omitted because they equal `pos`):

```
0x1a w = [23069, 30059, 29696, 30024, 22441, 30011, 29989, 30971, 22776, 22735, 22931, 22973]
  acc_pos = [[ 1.003793,  0.00039333, -0.00202667],
             [ 0.000160,  0.9996067,   0.00007333],
             [-0.00007333, 0.00647333, 1.00184   ]]
  acc_neg diag = [1.001567, 1.002873, 1.003153]

0x2a w = [44096, 32209, 29436, 27616, 44008, 29832, 30442, 30923, 44520, 44096, 44008, 44520]
  gyro_pos = [[ 1.143973,  0.01472667, -0.00376   ],
              [-0.01589333, 1.143387,   -0.00112   ],
              [ 0.00294667, 0.00615333,  1.1468    ]]
  gyro_neg diag = [1.143973, 1.143387, 1.1468]  (== pos, as in app)

0x3a w = [24543, 25323, 30028, 29962, 18475, 30003, 30913, 30281, 24515, 24208, 17415, 26208]
  mag_pos = [[ 1.01362,  -0.03118,    0.00018667],
             [-0.00025333, 0.9731667, 0.00002   ],
             [ 0.00608667, 0.00187333, 1.013433  ]]
  mag_neg diag = [1.011387, 0.9661, 1.02472]
  mag_scale = 2.0862178802490234
```

These match `rb_app_24.json` node 0 (`acc_trans_pos/neg`, `gyro_trans_pos/neg`,
`mag_trans_pos/neg`, `mag_scale`) to all printed digits.

---

## 3. Offsets frame `0x0a` (subcmd 0) — the compressed offsets carried by v19 trackers

Body layout:

| body bytes | field |
|---|---|
| `0x00` | `0x0a` |
| `0x01` | ignored by native; `0x00`/`0x20` toggle |
| `0x02` | node id |
| `0x03..0x14` | **9 × uint16 LE** `w[0..8]` (mantissa) |
| `0x15..0x1d` | **9 × int8** `s[0..8]` (exponent/sign) |
| `0x1e` | **unused by native for subcmd 0** (varies in captures: `0x06` or `0x40`) |
| `0x1f` | flags (legacy AHRS, mag strictness) |

Decode (`0x1474e0`), for `i = 0..8`:

```
mag_i = (abs(s_i) - 1) * 60000 + w_i
val_i = (s_i < 0 ? -mag_i : mag_i) / 15000.0
```

(signed int8 `s_i`; `abs(0)` gives `w_i - 60000`, so `s_i = 0` legally encodes values in
`[-4.0, +0.3699]`; `s_i = +k` encodes `[ (k-1)*4, (k-1)*4 + 4 )`; `s_i = -k` the negative of
that. Range is about ±508 for `|s| <= 127`. Output is `float32` of the division.)

Element order (`State+0x4c..0x6f`):

```
val[0..2] = acc_offset  (x,y,z)  -> State+0x4c,0x50,0x54
val[3..5] = gyro_offset (x,y,z)  -> State+0x58,0x5c,0x60
val[6..8] = mag_offset  (x,y,z)  -> State+0x64,0x68,0x6c
```

### 3.1 Node-0 reference decode (`0a0000968ff977ac063647bc543d393d48a8c4a93e0b04f901fe0106fed50602`)

| i | w (u16) | s (int8) | formula | value |
|---|---|---|---|---|
| 0 | `0x8f96` = 36758 | `0x0b` = +11 | (10·60000 + 36758)/15000 | **42.45053** (acc x) |
| 1 | `0x77f9` = 30713 | `0x04` = +4 | (3·60000 + 30713)/15000 | **14.04753** (acc y) |
| 2 | `0x06ac` = 1708 | `0xf9` = −7 | −((6·60000 + 1708))/15000 | **−24.11387** (acc z) |
| 3 | `0x4736` = 18230 | `0x01` = +1 | 18230/15000 | **1.21533** (gyro x) |
| 4 | `0x54bc` = 21692 | `0xfe` = −2 | −((1·60000 + 21692))/15000 | **−5.44613** (gyro y) |
| 5 | `0x393d` = 14653 | `0x01` = +1 | 14653/15000 | **0.97687** (gyro z) |
| 6 | `0x483d` = 18493 | `0x06` = +6 | (5·60000 + 18493)/15000 | **21.23287** (mag x) |
| 7 | `0xc4a8` = 50344 | `0xfe` = −2 | −((1·60000 + 50344))/15000 | **−7.35627** (mag y) |
| 8 | `0x3ea9` = 16041 | `0xd5` = −43 | −((42·60000 + 16041))/15000 | **−169.0694** (mag z) |

This is **exactly** the app's `acc_offset [42.45053, 14.04753, -24.11387]`,
`gyro_offset [1.21533, -5.44613, 0.97687]`, `mag_offset [21.23287, -7.35627, -169.0694]`.

Precision: `1/15000 ≈ 6.667e-5` per LSB of the decoded value. The decoded value is bit-identical
to what the native core stores in `State` (the app's `TrackerCalibrationData` prints the same
floats), so there is no loss vs. the app from this encoding. (The tracker's internal float offsets
are quantised by the tracker's encoder at `0x4b18`, so rounding is at most ~1 LSB.)

Firmware builder evidence (`analysis/firm19.lst`):
* `0x216c..0x21f4`: builds the common header (`type = (subcmd<<4)|0xa`, node at `body[2]`,
  flags from config bytes `+0x91`/`+0x92` → `body[0x1f]`), then switches on subcmd:
  * `0x22a4..0x2360` (subcmd 0): copies 9 int16 from the gp-relative mantissa array
    (`gp-2244`) to `body[3..0x14]` and 9 int8 from the sign/exp array (`gp-2224`) to
    `body[0x15..0x1d]` → the `0x0a` body.
  * `0x23c4..0x23d2` (subcmd 1 → `0x1a`): `body[0x1b..0x1e] = (float)u32 gp-value` (power-ish
    byte, observed 10.0), then `0x2210..0x2234` copies 6 words (12 u16) from `struct+0x10` to
    `body[0x03..0x1a]`.
  * `0x23d4..0x23e4` (subcmd 2 → `0x2a`): same float at `0x1b`; copies 6 words from
    `struct+0x34` to `body[0x03..0x1a]`.
  * `0x2204..0x2234` (subcmd 3 → `0x3a`): `body[0x1b..0x1e] = f32 [struct+0x74]`
    (`mag_scale`); copies 6 words from `struct+0x58` to `body[0x03..0x1a]`.
  * `0x2374..0x23c0` (subcmd 4 → `0x4a`): copies a 7-dword blob (27 data bytes + checksum/flags)
    into `body[4..0x1f]`, writes `body[3]`, folds the node id into the checksum byte.
* `0x4b18` (called from the fusion/IMU task at `0x9514`, `0x9dfc`, `0xaf94`, `0xafb8`, `0xaff8`)
  compresses the nine live float offsets (config struct floats at `+0x04` acc, `+0x28` gyro,
  `+0x4c` mag) into the int16 mantissa array and int8 exponent array (`q = trunc(|x|·15000)`,
  `mantissa = (int16)q`, `exp = ±(q/60000 + 1)`), i.e. the exact inverse of the `0x0a` decode.
* Host command handlers in the RF receive path (`0x2d6c..0x33f0`) write the live floats:
  ACC/GYRO/MAG offset commands (cmd 1/2/3) update struct `+0x04/+0x28/+0x4c` and re-run the
  compressor; `MsgSyncDataTrans` cmd 6/7/8 store 6 dwords into `struct+0x10` (acc),
  `+0x34` (gyro), `+0x58` (mag); cmd 3 also stores `mag_scale` at `+0x74`.
* So all four periodic frames are snapshots of the **current** tracker calibration, rebuilt on
  every send.

---

## 4. Offsets frame `0x4a` (subcmd 4) — defined in native + fw19 builder, never observed

Native decode (`0x146960` subcmd 4, `0x146a41..0x146ae1`):

| body bytes | field |
|---|---|
| `0x00` | `0x4a` |
| `0x01` | ignored |
| `0x02` | node id |
| `0x03..0x1d` | 27 bytes = 9 groups of 3 bytes; group `i` = `[b1, b2, b3]` of a float32 LE whose low byte `b0` is implicitly 0 |
| `0x1e` | XOR checksum: `body[2] ^ 0xA5 ^ XOR(body[3..0x1d])` |
| `0x1f` | flags (legacy AHRS, mag strictness) |

Value decode: `val_i = Float.fromBits( (b[3+3i]&0xFF)<<8 | (b[4+3i]&0xFF)<<16 | (b[5+3i]&0xFF)<<24 )`.
Native checks every value is finite and `|val| <= 1e6` (`0x1fb28bc`); if any fails, **no** offsets
are stored and the validity flag/timer are not touched (flags from `body[0x1f]` are already
updated before this check). If all pass: `State+0x4c..0x6f = val[0..8]` (same acc/gyro/mag order
as `0x0a`), `State+0x196 = 1`, `State+0x198 = 0`, then `State+0x19a = 1`.

Checksum validated by emulating `0x146960` on a synthetic `0x4a` body: correct checksum →
offsets stored, `0x196=1`, `0x198=0`, flags applied; one-bit-flipped checksum → frame ignored
entirely. Values round-trip exactly when the source float's lowest byte is 0 (truncation to 24
bits).

Presence: zero `0x4a` frames in all captures (`dongle_capture_fw10.bin`, `6nodes`, `8s`,
`appcorr`, `live_rest`, `wiggle`, `all`, `all2`; types with low nibble `0xa` are only
`0x0a/0x1a/0x2a/0x3a`). Firmware v19 does contain a subcmd-4 builder (`0x2374..0x23c0`, see §3.1),
so it may be an alternate/rare path (e.g. a future calibration mode or ack-triggered), but the
normal periodic traffic uses `0x0a`. Parse it if seen, but do not rely on it.

---

## 5. "Anything else useful" in / around these frames

* **From every class-2 frame (`0x0a/0x1a/0x2a/0x3a/0x4a`) `body[0x1f]`:**
  * `legacyAhrs = (body[0x1f] & 0x80) != 0` (app `UseLegacyAhrs`; all captures 0)
  * `magRejectWire = body[0x1f] & 0x7F`; `magStrictValue = if (v <= 40) 41 - v else 39`
    (app `MagStrictValue`; captures have `v = 2` → **39**; the host sets strength `S` by sending
    `mag_reject = 41 - S`, so `magStrictValue == S`).
* **From `0x2a` `body[0x1b]`:** `PowerLevel = 28 - clamp(trunc(f32), 10, 27)` (captures: 10.0 → 18,
  matching app `PowerLevel = 18`).
* **Not in the calibration frames:**
  * `MergeStatus` (app value 4 = 9-axis new) comes from the `0x09/0x19` live frames:
    `body[7]` bits 1..3 (`(body[7] >> 1) & 7` → native `State+0x192`; node 0 fw10 sample
    `body[7]=0xb8` → 4). `body[7]` bit0 → `State+0x18c`; bits 4 → `State+0x193`.
  * Tracker firmware version: `0xE9/0xF9` status frames `body[0x17..0x18]` u16 LE
    (`State+0x1a4`), already parsed by SlimeVR (`frame[25..26]`).
  * `HardwareCheck` (=6): from `0x09` `body[0x1e]` (native `State+0x190`), not from these frames.
  * `ChipId`/whitening pad remains `0x09/0x19` `body[0x0b..0x1a]`.
* The `0x0a`/`0x1a` floats at `body[0x1b]` are 10.0 in every capture; only `0x3a` carries a live
  scalar (`mag_scale`).
* `body[1]` alternates `0x00`/`0x20` across consecutive frames of a burst (first value differs
  per node); native ignores it for class 2. Do not treat it as data.

---

## 6. Validation against the live app session (rb_app_24.json)

`dongle_capture_fw10.bin` (13:31, 6 nodes, dongle fw10) vs `rb_app_24.json` (14:10, nodes 0–4):

| node | offsets max diff | acc pos/neg max diff | gyro pos/neg max diff | mag pos/neg max diff | mag_scale frame / app |
|---|---|---|---|---|---|
| 0 | 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 2.0862179 / 2.0862179 |
| 1 | 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 2.1037602 / 2.1037602 |
| 2 | 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 1.9999082 / 1.9999082 |
| 3 | 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 2.0310793 / 2.0310793 |
| 4 | 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 3e-6 / 3e-6 | 1.9764762 / 1.9764762 |
| 7 | (not in that dump) | — | — | — | — (frame: 2.1985660) |

(The 3e-6 is just the `%.5g`/`%.6g` rounding in the app's numpy string dump; node 0 matches all
digit-for-digit.) Node 0's offsets, `mag_scale` and every matrix entry of all three sensors
(`pos` and `neg`) are byte-for-byte the values documented in the task.

**Earlier captures differ only in `mag_scale`**, proving the frames reflect live tracker state:

| capture (time) | node 0 | node 1 | node 2 | node 3 | node 4 | node 7 |
|---|---|---|---|---|---|---|
| `8s` (12:37) | — | — | — | — | 2.082541 | — |
| `appcorr` (12:42) | — | — | — | — | 2.082541 | — |
| `6nodes` (12:52) | 2.666744 | 2.142398 | 2.130869 | 2.113411 | 2.209718 | 2.201629 |
| `wiggle` (13:01) | 2.666744 | 2.142398 | 2.130869 | 2.113411 | 2.209718 | 2.201629 |
| `live_rest` (13:20) | 2.666744 | 2.150856 | 2.130869 | 2.113411 | 2.209718 | 2.201629 |
| `fw10` (13:31) | **2.086218** | **2.103760** | **1.999908** | **2.031079** | **1.976476** | **2.198566** |

Only the 4 bytes at `body[0x1b..0x1e]` of `0x3a` change between those captures for a given node
(matrix words identical), and `0x0a`/`0x1a` are byte-identical across all of them. This is
consistent with host `MAG_OFFSET` (cmd 3, which carries a new `mag_scale`) having been sent to the
trackers between captures; the next `0x3a` burst carried the new `mag_scale`. (No post-13:31
capture exists to show a `0x0a` change, but firmware builder/compressor analysis in §3.1 shows
the same live-struct mechanism for offsets and matrices.)

---

## 7. Periodicity and update semantics

Observed in all captures (per node, steady state):
* Burst pattern: **`0x0a`, `0x1a`, `0x2a`, `0x3a`, `0x0a`**, then ~0.33 s gap, repeat.
  (So `0x0a` ~6 Hz, `0x1a/0x2a/0x3a` ~3 Hz per node.) Example node 0, fw10 capture offsets:
  `0a` @ 6462, `1a` @ 6994, `2a` @ 7412, `3a` @ 7944, `0a` @ 8362, next `0a` @ 16000 (36-byte
  frame stride; period 9538 bytes ≈ 0.33 s at the capture's ~790 frames/s aggregate).
* Node 4 in the 8 s fw9-dongle capture shows the same 25 bursts (0a,1a,2a,3a,0a) → the family is
  produced by the tracker (fw19) and only forwarded by the dongle.
* Payload is rebuilt from the tracker's live calibration config on every burst (firmware §3.1),
  so after connecting/waking, full calibration is available after the first burst (≤ ~0.35 s),
  and every host calibration command is reflected in the next suitable frame.

Native application rules (for parity; mostly irrelevant for SlimeVR since `0x4a` is not sent):
* `0x1a/0x2a/0x3a` are applied unconditionally on every frame.
* `0x0a` is applied **only while `State+0x196 == 0`**. `State+0x196` is set to 1 **only** by a
  valid `0x4a` frame, and is cleared by a chip-id change, a backward `0xe9` counter, or after
  1000 accepted `0x18` frames since the last `0x4a` (`0x150f3b..0x150f5e`: u16 counter
  `State+0x198`; 1000 frames ≈ 16.7 s at 60 Hz). With v19 trackers never sending `0x4a`,
  `0x196` stays 0 and every `0x0a` offset frame is applied (overwrites the same 9 floats).
* Flag updates from `body[0x1f]` happen for every class-2 frame (including `0x0a` even when
  `0x196 != 0`); for `0x4a` they happen only after the checksum passes.

**SlimeVR recommendation:** store per-node calibration state and overwrite on every received
frame (last-write-wins): `0x0a` → offsets[9]; `0x1a` → acc pos/neg; `0x2a` → gyro pos/neg (+
power); `0x3a` → mag pos/neg (+ `mag_scale`); `0x4a` (if ever seen) → offsets[9]. Apply the
flags from `body[0x1f]` on all of them. No need to replicate the `0x196` gate. This also gives
the current `mag_offset` + `mag_scale` needed for `POST /rebocap/antimag` (re-send `MAG_OFFSET`
cmd 3 with `body[28] = 41 - strength`) from startup without relying on a previous calibration.

---

## 8. Kotlin-friendly parsing pseudo-code

Offsets below are **body offsets** (`body = frame.copyOfRange(2, 34)`); for the full 36-byte
`frame`, add 2 (i.e. `frame[2 + off]`).

```kotlin
private fun u16(b: ByteArray, o: Int): Int =
    (b[o].toInt() and 0xFF) or ((b[o + 1].toInt() and 0xFF) shl 8)

private fun i8(b: ByteArray, o: Int): Int = b[o].toInt()   // signed byte

private fun f32(b: ByteArray, o: Int): Float = Float.fromBits(
    (b[o].toInt() and 0xFF) or
    ((b[o + 1].toInt() and 0xFF) shl 8) or
    ((b[o + 2].toInt() and 0xFF) shl 16) or
    ((b[o + 3].toInt() and 0xFF) shl 24)
)

data class Mat3(val m: FloatArray)          // row-major: m[r * 3 + c]
data class CalMat(val pos: Mat3, val neg: Mat3)

// ---- 0x1a / 0x2a / 0x3a : 12 LE uint16 words at body[0x03..0x1a] ----
fun parseMat(b: ByteArray): CalMat {
    val w = IntArray(12) { u16(b, 0x03 + 2 * it) }
    fun diag(i: Int) = w[i] / 150000f + 0.85f
    fun off(i: Int)  = w[i] / 150000f - 0.2f
    val pos = floatArrayOf(
        diag(0), off(1),  off(2),
        off(3),  diag(4), off(5),
        off(6),  off(7),  diag(8)
    )
    val neg = pos.copyOf().also { it[0] = diag(9); it[4] = diag(10); it[8] = diag(11) }
    return CalMat(Mat3(pos), Mat3(neg))
}

// ---- 0x0a : 9 offsets as (u16 mantissa @ 0x03+2i, int8 exp/sign @ 0x15+i) ----
// returns [accX, accY, accZ, gyroX, gyroY, gyroZ, magX, magY, magZ]
fun parseOffsets0A(b: ByteArray): FloatArray {
    val out = FloatArray(9)
    for (i in 0..8) {
        val w = u16(b, 0x03 + 2 * i)
        val s = i8(b, 0x15 + i)
        val mag = (if (s < 0) -s else s) * 60000 - 60000 + w   // (|s|-1)*60000 + w
        out[i] = (if (s < 0) -mag else mag) / 15000f
    }
    return out
}

// ---- 0x4a : checksum + 9 x 24-bit truncated floats (never seen in captures) ----
fun parseOffsets4A(b: ByteArray): FloatArray? {
    var c = 0xA5 xor (b[2].toInt() and 0xFF)
    for (i in 0x03..0x1D) c = c xor (b[i].toInt() and 0xFF)
    if ((c and 0xFF) != (b[0x1E].toInt() and 0xFF)) return null
    val out = FloatArray(9)
    for (i in 0..8) {
        val o = 0x03 + 3 * i
        val bits = ((b[o].toInt() and 0xFF) shl 8) or
                   ((b[o + 1].toInt() and 0xFF) shl 16) or
                   ((b[o + 2].toInt() and 0xFF) shl 24)
        val v = Float.fromBits(bits)
        if (!v.isFinite() || kotlin.math.abs(v) > 1_000_000f) return null
        out[i] = v
    }
    return out
}

// ---- dispatch from processFrame(), class 2 (type and 0x0F == 0x0A) ----
fun onCalibFrame(node: Int, b: ByteArray, st: NodeState) {
    val type = b[0].toInt() and 0xFF
    val sub = type ushr 4
    // 0x4a checksum gate (native rejects the whole frame, incl. flags, on bad checksum)
    if (sub == 4) {
        var c = 0xA5 xor (b[2].toInt() and 0xFF)
        for (i in 0x03..0x1D) c = c xor (b[i].toInt() and 0xFF)
        if ((c and 0xFF) != (b[0x1E].toInt() and 0xFF)) return
    }
    // common flags, body[0x1f]
    val f = b[0x1F].toInt() and 0xFF
    st.useLegacyAhrs = (f and 0x80) != 0
    val v = f and 0x7F
    st.magStrictValue = if (v <= 40) 41 - v else 39
    when (sub) {
        0 -> {                                   // 0x0a : offsets (compressed)
            val o = parseOffsets0A(b)
            st.accOffset  = o.copyOfRange(0, 3)
            st.gyroOffset = o.copyOfRange(3, 6)
            st.magOffset  = o.copyOfRange(6, 9)
        }
        1 -> st.accCal = parseMat(b)             // 0x1a : acc pos/neg (+ f32 @0x1b ignored)
        2 -> {                                   // 0x2a : gyro pos/neg + power
            st.gyroCal = parseMat(b)
            val raw = f32(b, 0x1B)
            val t = if (raw.isFinite()) raw.toInt() else -1   // trunc toward zero
            val e = if (t in 10..27) t else 10
            st.powerLevel = 28 - e
        }
        3 -> {                                   // 0x3a : mag pos/neg + mag_scale
            st.magCal = parseMat(b)
            val s = f32(b, 0x1B)
            if (s.isFinite() && s > 1e-4f && s < 10000f) st.magScale = s
        }
        4 -> {                                   // 0x4a : offsets (24-bit floats)
            val o = parseOffsets4A(b) ?: return
            st.accOffset  = o.copyOfRange(0, 3)
            st.gyroOffset = o.copyOfRange(3, 6)
            st.magOffset  = o.copyOfRange(6, 9)
        }
        else -> { /* native: only the flags above for high nibbles 5..15 */ }
    }
}
```

Checks:
* `0x0a`: `body[0x1e]` is unused for subcmd 0 — do **not** validate it as a checksum.
* `0x1a/0x2a/0x3a`: no checksum; `body[0x1b..0x1e]` is a float, `body[0x1f]` flags.
* `0x4a`: checksum `body[0x1e] == body[2] ^ 0xA5 ^ XOR(body[3..0x1d])`; reject whole frame on
  mismatch.
* `neg` matrices need only 3 extra floats stored (diagonal w9..w11); off-diagonals equal `pos`.
* `body[0x01]` (0x00/0x20 toggle) and `body[0x02]` (node) are not part of the payload.

---

## 9. Reference data / reproductions

Raw periodic bodies, node 0 (`dongle_capture_fw10.bin`, identical in `6nodes`, `wiggle`,
`live_rest`):

```
0x0a : 0a0000968ff977ac063647bc543d393d48a8c4a93e0b04f901fe0106fed50602
       (second 0x0a per burst differs only in body[0x1e] = 0x40 instead of 0x06)
0x1a : 1a20001d5a6b7500744875a9573b752575fb78f858cf589359bd590000204102
0x2a : 2a000040acd17dfc72e06be8ab8874ea76cb78e8ad40ace8abe8ad0000204102
0x3a : 3a2000df5feb624c750a752b483375c1784976c35f905e074460669884054002   (mag_scale 2.0862179)
```

Other nodes' 0x0a bodies (from `dongle_capture_6nodes.bin`):

```
node 2: 0a2002bd16f0a5654f285f0000c8af330a1b8f0f670c09f8010101fdfa0b0602
        -> [44.388, 34.832, -29.355, 1.624, 0.0, 3.0, -8.174, -22.442, 41.759]
node 7: 0a000789c10761ceb3c21a52a9e9e99530ea17ffde0502f702fffffdfc030602
        -> [19.303, 5.656, -35.069, 4.457, -2.89, -3.992, -8.829, -12.408, 11.806]
node 1: 0a0001c6e692cfe155c0ac16ce8e057a4579e13ec11505f501feff0405e70602
        -> [83.939, 19.543, -41.466, 2.948, -7.517, -0.095, 13.186, 19.848, -99.298]
node 3: 0a000363a5572fd69919243075983a6b3f0dcbd53b0e05f6fffeff0602e80602
        -> [54.823, 16.808, -38.625, -0.616, -6.0, -1.0, 21.082, 7.465, -93.021]
node 4: 0a0004c6c87ededd94312ca433e2a015c4d07642800b0203fffeff02010c0602
        -> [43.427, 7.797, 10.541, -0.754, -4.881, -2.746, 7.346, 2.028, 46.189]
```

These match `rb_app_24.json` nodes 0–4 and the task's node-0 values.
