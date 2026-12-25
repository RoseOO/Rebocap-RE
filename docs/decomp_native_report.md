# Rebocap native core (`rebocap_py.pyd`) – dongle frame → orientation pipeline

Static analysis of `analysis\bins\rebocap_py.pyd` (43,024,848 B, x86-64 PE, image base `0x180000000`,
`.text` RVA `0x1000`, `.rdata` RVA `0x1f98000`, `.data` RVA `0x26dc000`, 94,876 `.pdata` entries →
70,567 functions after merging adjacent funclets).  All addresses below are **RVAs** (VA − `0x180000000`).
No process was started; everything is from capstone disassembly + validation against the existing
dongle captures in `analysis\`.

---

## 0. TL;DR (what actually matters for our SlimeVR integration)

1. **The 32-byte body of every live IMU frame (`type & 0x0f == 8`, i.e. `0x18` / `0x08` / `0x28` / `0x38`)
   is XOR-whitened in transit**, including the quaternion, accel, mag and the trailing "hub/idx" bytes.
   The native core un-whitens it in place (`RVA 0x1f4800`) before doing anything else:

   ```
   pad[16] = State.chip_id            // = body[0x0b..0x1a] of the most recent 0x09/0x19 frame of this node
   key     = u16le(body[0x1e..0x1f])  // from the 0x18 frame itself (0x0000 in all our captures)
   for i in 0..15: body[0x06 + i] ^= pad[i] ^ key_byte[i & 1]
   for i in 0..7 : body[0x16 + i] ^= pad[i] ^ key_byte[i & 1]
   ```

   After this, the quaternion is clean and unit length: **every** `0x18` frame in the fw9/fw10
   captures (with a known chip id) passes the native norm check `0.99 ≤ |q| ≤ 1.01`
   (`fw10`: 1798/1798; `wiggle`: 65108/65108; `6nodes`: 2894/2894), while **0 of 1805** raw frames do.

   Our bridge's "single-component sign flips that persist for several frames" are the classic
   artefact of reading `q_true XOR constant_pad`: the top bit is constant, the low bits carry, so a
   smoothly changing component looks like it keeps its magnitude and flips sign.  It is **not** an
   IMU/AHRS glitch and needs no sign-repair filter – it needs this XOR.

2. **There is no host-side AHRS/fusion and no magnetometer yaw correction for live orientation.**
   The native core uses the tracker's onboard quaternion verbatim: `int16 W,X,Y,Z / 30000.0`,
   norm-checked, copied to `FrameData` as `(w,x,y,z)` and handed to the caller unchanged.
   `use_legacy_ahrs` is parsed from `0x1a`-style control frames (`body[0x1f] >> 7`), stored in
   `State+0x195`, copied out and printed in debug output – **no native code branches on it for
   orientation**.  It is a tracker-side algorithm selector / telemetry flag.

3. **No static axis transform is applied to the quaternion.**  The only axis mapping in the native
   code is on the raw **accel** and **gyro** vectors before the sensor calibration matrices
   `(x,y,z) → (y, x, −z)`; mag is used as `(x,y,z)`.  The quaternion frame is exactly the tracker's
   own (body→world) frame; the native code does not conjugate, reorder or re-axis it.

4. **Frame validation** (native, `0x1f4800`): drop `0x18` frames silently until a chip id is known
   (`State+8 == 0`); after un-whitening compute `|q|/30000`, if outside `[0.99, 1.01]` print
   `"chip_id quat error:%d %f ..."` (debug only) and **drop the whole frame** (no ring entry, no
   accel/mag update).  No smoothing, no slew limit, no q/−q canonicalisation, no error-frame
   counter.  (The `frame_data.error_frame` field exists in `FrameData` but is not touched by the
   receive path.)

5. **Host → dongle command frames are not built in the native core.**  `rebocap_write_msg`
   (`0xc1e20`) just copies a Python `bytes` object and enqueues it (`0x3ed33`) to the USB writer
   thread, which calls the WinUSB write wrapper (`0x14a630`).  The 36-byte `EA EA … AF AF` frames for
   `0x20/0x27/0x41/0x21/0x31/0xa1/0x91` are assembled in the Nuitka-compiled Python application.
   The native core does **not** send `activate_node`/`wake` on its own.

---

## 1. Pipeline summary and call graph

```
WinUSB EP 0x84 read (reader thread step: RVA 0x150980)
   │  read 0x400 bytes (WinUsb_ReadPipe wrapper IAT thunk 0x4773bb.. / 0x690ba / 0x6c9fe)
   │  parse  "AE AE <32B body> FA FA"  → vector<32-byte body> at [reader+0x18]
   ▼
loop over bodies (0x150a98..0x150ad5)
   ├─ call qword [vtable+8]  = 0x1180b0  : if (body[0]&0x0f)==0x0f → Python callback 'usb_callback'(body)
   ├─ call 0x2f70c  (jmp 0x150c50)      : Manager::on_packet(this=reader+0x60, Result* out, body)   ← main dispatch
   └─ call qword [vtable+0]  = 0x46f5b0 : ret stub (nop)
```

`0x150c50` (`Manager::on_packet`):

```
on_packet(this, out, body):
    node = body[2]; if (body[0]&0xf)==0xf: node = body[1]
    if node >= 0x0f and node != 0xc8: out->status = 3; return          # 0xc8 = OMNI
    State* st = map[this+0x08][node]; if none: st = new State(0x1e0)   # ctor 0x1409b0, ctor call 0x78c77
    cls = classify(body[0] & 0x0f)                                     # thunk 0x491710
    switch cls:
      0 (nibble 8: 0x18/0x08/0x28/0x38):  sub_1f4800(body, st)         # live IMU quat/acc/mag  ← our 0x18 frames
      1 (nibble 9: 0x09/0x19/0xe9/0xf9):  sub_1fca40(body, st)         # gyro/RSSI/flags/chip-id/status
          then: if st->chip_id[0xd..0x1c] changed by this frame:
                    st->byte[0x19a] = 0; st->f32[0x1cc] = 1.0f (reset host acc scale)
      2 (nibble a: 0x0a/0x1a/0x2a/0x3a):  sub_146960(body, st)         # calibration/control frames
      3 (nibble b/c/e):                   nothing (status 3)
      5 (nibble d: 0x0d/0x1d/0x2d/0x3d):  sub_12cde0(body, st) + checksum-style checks (offline filler)
      4 (nibble f):                       nothing here (handled earlier by 0x1180b0 → Python)
```

`classify` (`0x491710`, jump table at `0x491754`): `(body[0]&0xf)-8` → `0,1,2,3,3,5,3,4` for nibbles
`8,9,a,b,c,d,e,f`.

`sub_1f4800` (class 0, main IMU frame):

```
sub_1f4800(body, st):                                   # RVA 0x1f4800..0x1f4e13
  if st->byte[8] == 0: return                           # 0x1f481e: no chip id yet → ignore frame
  # ---- un-whiten body[6..0x1d] in place (0x1f482e..0x1f488f) ----
  k  = u16(body+0x1e)
  p  = st+0x0d                                          # 16-byte chip id
  body[6],body[8],body[0xa],body[0xc] ^= k ^ p[0],p[2],p[4],p[6]
  body[0xe],body[0x10],body[0x12],body[0x14] ^= k ^ p[8],p[10],p[12],p[14]
  body[0x16],body[0x18],body[0x1a],body[0x1c] ^= k ^ p[0],p[2],p[4],p[6]
  # (i.e. body[0x06+i] ^= p[i] ^ (k bytes)[i&1] for i<16; body[0x16+i] ^= p[i] ^ kbytes[i&1] for i<8)
  # ---- quaternion sanity check (0x1f48cf..0x1f4926) ----
  qf = [ (float)int16(body[6+2*j]) / 30000.0 for j in 0..3 ]     # const 30000.0 @0x1fb2fb0
  n  = sqrt(sum(qf^2))
  if not (0.99 <= n <= 1.01):                            # consts @0x1f9e5c8 / 0x1f9e5d8
      print("chip_id quat error:%d %f ...", chip, n, body[6],body[8],...)   # 0x7a509, debug only
      return                                             # frame dropped entirely
  # ---- build FrameData on stack (0x1f49a5..0x1f4ac3) ----
  FrameData fd; init NaN / identity sentinels
  prev = deque.back_or_null(st.ring @st+0x160)
  sub_1b7380(&fd, body, prev, st+0x4c, st->fw_version, st->f32[0x1cc])
  # ---- side accumulators (0x1f4ac3..0x1f4b85) ----
  st->f32[0x30] = 0.7*st->f32[0x30] + 0.3*((float)(int8)body[3] - 110.0)   # smoothed seq/pkt-loss metric
  st->u32[0x38] += 1                                                         # accepted frame counter
  if |mag_raw| > 0.03:  st->vec3[0x3c] += mag_raw * 0.16333365 ; st->u32[0x48] = 0
  else:                 if (++st->u32[0x48] > 6) st->vec3[0x3c..0x47] = 0     # mag average / calibration helper
  # ---- push fd into ring (std::deque-like, element size 0xd0, max 0xe10=3600) ----
  st->ring.push_back(fd)
```

`sub_1b7380(body, prev_fd, st_cal = st+0x4c, fw_version, acc_scale)` – **FrameData builder**
(RVA `0x1b7380..0x1b782f`), called only from `0x1f4800`:

```
out->f32[0x04,0x08,0x0c] = (float)int16(body[0x0e,0x10,0x12])          # raw accel as int16
out->f32[0x10,0x14,0x18] = (float)int16(body[0x14,0x16,0x18])          # raw mag
out->f32[0x1c..0x28]     = (float)int16(body[0x06,0x08,0x0a,0x0c]) / 30000.0   # (w,x,y,z)
out->u8 [0x38]           = body[1] & 0x0f                               # sub-sensor / chip idx
out->u64[0xa8]           = steady_clock_ns()
out->u64[0xa0]           = system_clock_ms()
if prev_fd && (now_ms - prev.a0) < 200 ms:
    out->u32[0x9c] = prev.counter + ((out.chip - prev.chip) & 0x0f)     # counter continuity
else:
    out->u32[0x9c] = prev ? prev.counter + (int)((now_ms-prev.a0)/16.6667) : out.chip
# ---- calibration:  out3 = calib(vec3)  (RVA 0x142590) ----
# calib(out, M_neg@state+0x70, M_pos@state+0x94, offset@state+0x4c, vec):
#     v = vec - offset
#     out.x = (v.x>0 ? M_pos : M_neg).row0 · v   (same per-axis for y,z)
calib(out3, acc_neg=st+0x70, acc_pos=st+0x94, acc_off=st+0x4c, vec=(raw_acc.y, raw_acc.x, -raw_acc.z))
out->f32[0x3c,0x40,0x44] = out3 * (acc_scale * 0.00024414435f)          # acc_scale = State.f32[0x1cc] (default 1.0)
calib(out3, mag_neg=st+0x100, mag_pos=st+0x124, mag_off=st+0x64, vec=(raw_mag.x, raw_mag.y, raw_mag.z))
out->f32[0x48,0x4c,0x50] = out3 * 0.0015f
out->f32[0x54]           = |out.mag| * st.f32[0x148]                    # mag_scale (default 2.0) → frame_data.mag_norm
out->f64[0x58,0x60,0x68,0x70] = (double)out->f32[0x1c..0x28]            # "aligned_q" == raw decoded quat as 4 doubles
# earth_acc = R(q)*acc - acc - (0,0,1)   (quaternion rotation of the calibrated acc, see §4.3)
out->f32[0x84,0x88,0x8c] = qrot(out->q, out->acc) - out->acc - (0,0,1)
```

`sub_1fca40` (class 1, nibble 9: `0x09/0x19` live extended frames and `0xe9/0xf9` status frames),
RVA `0x1fca40..0x1fd1bf`:

```
sub_1fca40(body, st):
  st->f32[0x34]  = 0.7*st->f32[0x34] + 0.3*((float)(int8)body[8] - 110.0)      # RSSI EWMA
  x = (float)u16(body[9..10]) / 1000.0; if body[7]&0x10: x = fabs(x)
  st->f32[0x188] = 0.7*st->f32[0x188] + 0.3*x
  if (body[0] & 0xe0) != 0xe0:                  # 0x09 / 0x19 : carries chip id + gyro
      key16 = body[0x0b..0x1a]
      if key16 != st->chip_id(0x0d..0x1c) or key16 != st->prev_key(0x1d..0x2c):
          ... debounce (state+0x2d mismatch counter, accept after >5), print
              "chip id not same, update now:%d", set st->byte[0x196] = 0 (calib invalid)
          st->chip_id[0x0d..0x1c] = key16      # ← this 16-byte value is the XOR pad for 0x18 frames
      if key16 differs from prev_key for 6 consecutive frames → accept; ...
  st->u8[0x18c] = body[7] & 1
  st->u8[0x18d..0x191] = body[0x1b..0x1f]       # 5 status/hub bytes
  st->u8[0x191] = (body[0x1f] == 0x75)          # 'u'
  st->u8[0x192] = (body[7] >> 1) & 7
  st->u8[0x193] = (body[7] >> 4) & 1
  g = [(float)(int8)body[4], (float)(int8)body[5], (float)(int8)body[6]]        # 0x09: raw gyro
  if (body[0] & 0xe0) == 0xe0:                  # 0xe9 / 0xf9 : status frame
      g  = [(float)int16(body[0x0b]), (float)int16(body[0x0d]), (float)int16(body[0x0f])]
      cnt= u32(body[0x11..0x14]); vb = signext13(body[0x15..0x16]) & 0x1fff
      st->f32[0x1ac] = 0.8*st->f32[0x1ac] + 0.05*vb                                # filtered battery metric
      if cnt < st->u32[0x1a0]: st->byte[0x196] = 0                                 # counter went backwards
      st->u32[0x1a0] = cnt; st->u16[0x1a4] = u16(body[0x17..0x18])                 # fw version
  calib(out3, gyro_neg=st+0xdc, gyro_pos=st+0xb8, gyro_off=st+0x58, vec=(g.y, g.x, -g.z))
  gyro = out3 * 0.0610360876f                     # constant @0x1fb287c
  if ring not empty:
      fd = ring.back()
      fd->f32[0x90,0x94,0x98] = gyro               # frame_data.gyro
      fd->f32[0x2c,0x30,0x34] = g                  # raw gyro floats
```

`sub_146960` (class 2, nibble a: `0x0a/0x1a/0x2a/0x3a`), RVA `0x146960..0x146b66` – control /
calibration frames (details in §3.4).

`0x150e1a` (class 5, nibble d: `0x0d/0x1d/0x2d/0x3d`): calls `0x12cde0(body, st)`, then checks
`body[0xb] == body[0xc] != 0` and divisible by 0x53 (`83`) and adds 15 doubles to a per-node array.
These are the offline filler / statistics frames our bridge already drops.

Consumers of the data:

| API (Python name, PyMethodDef @) | fn | what it returns |
|---|---|---|
| `rebocap_get_state(handle, node)` @0x26dc4c0 | `0xc4ac0` → `0x734d9` → `0x1412e0` | Python `bytes`: deep copy of the 0x1e0-byte `State` (chips, RSSI, calibration data 0x4c..0x158, `align_q`, flags incl. `use_legacy_ahrs`, fw version, battery). The ring buffer is **not** included. |
| `rebocap_get_hist(handle, node, type, count)` @0x26dc540 | `0xbe040` → `0xd332` → `0x13ccb0` | for `type == 3`: up to `count` last `FrameData` entries from `State.ring`, each reduced to the **4 raw quaternion floats at FrameData+0x1c..0x28 `(w,x,y,z)`** (16-byte stride). Other types = other histories (index 0..7). |
| `rebocap_get_pos_and_q(handle)` @0x26dc640 | `0xc5750` → `0x3906d` → `0x103980` | cached skeleton/root pose: 4 quat doubles @`worker+0xb080`, 3 position doubles @`worker+0xb0b0` (mutex `worker+0xb110`). Written by the big pose/IK pass `0x14ae90`. |
| `rebocap_get_current_frame(handle)` @0x26dc720 | `0xc30c0` | `long long` at `worker+0xc368` (frame counter/time stamp, not a FrameData). |
| `rebocap_set_host_acc_scale(handle,node,double)` @0x26dc520 | `0xbdde0` | sets `State.f32[0x1cc]` (validated `0 < s ≤ max`); used as accel scale in `0x1b7380`. |
| `rebocap_write_msg(handle, bytes)` @0x26dc260 | `0xc1e20` → `0x3ed33` | raw bytes → USB EP 0x05 writer (`0x14a630` WinUsb_WritePipe wrapper). |

`0x1ea2c0` (0x1f2c00..0x1f3fa0) is a debug-only dump function that prints `State` (chips, RSSI,
`use_legacy_ahrs=`, `mag_strict_value=`, all `calibration_data.*`) and the newest `FrameData`
(`frame_data.error_frame=`, `.acc`, `.mag`, `.mag_norm`, `.aligned_q`, `.euler`, `.earth_acc`,
`.gyro`, `.counter`, `.update_ts`).  A second formatter `0x32b530` serializes the same `State` to a
string buffer.  Neither is part of the receive path.

---

## 2. Question 1 – dispatch and field offsets / scaling

Dispatch: `0x150980` (reader) → `0x2f70c` (`jmp 0x150c50`) → `0x150c50` → `0x491710` classify →
handlers `0x1f4800` (nibble 8), `0x1fca40` (nibble 9), `0x146960` (nibble a), inline at `0x150e1a`
(nibble d), `0x1180b0` (nibble f → Python `usb_callback`, invoked from the reader loop, not from
`0x150c50`).

All offsets below are **body offsets** (frame byte = body + 2).

### 2.1 Type `0x18` (nibble 8) – after un-whitening `body[0x06..0x1d]`

| body offset | native use |
|---|---|
| `0x00` | type (low nibble = 8) |
| `0x01` | low nibble = sub-sensor/chip idx → `FrameData+0x38`; high nibble unused on this path |
| `0x02` | node number 0..14 (`0xc8` OMNI) |
| `0x03` | signed int8 seq/flag → `State.f32[0x30] = 0.7*old + 0.3*((float)(int8)b - 110.0)` |
| `0x04..0x05` | u16 status; bit15 triggers the event/map handling at `0x150f65` |
| `0x06..0x0d` | **quat W,X,Y,Z int16 LE**, scale **/30000.0**, norm must be 0.99..1.01 |
| `0x0e..0x13` | **accel X,Y,Z int16 LE** (raw). Native feeds `(Y, X, −Z)` to the accel calibration, then × `0.00024414435 × State.f32[0x1cc]` |
| `0x14..0x19` | **mag X,Y,Z int16 LE** (raw). Native feeds `(X,Y,Z)` to the mag calibration, then × `0.0015`; `mag_norm = |mag| × State.f32[0x148]` (default 2.0) |
| `0x1a..0x1d` | whitened hub ASCII / RF idx bytes (not consumed by `0x1f4800`) |
| `0x1e..0x1f` | **u16 whitening key** (0x0000 in all captures) |

### 2.2 Type `0x09`/`0x19` (nibble 9, `(body[0]&0xe0) != 0xe0`)

| body offset | native use |
|---|---|
| `0x04..0x06` | **gyro X,Y,Z signed int8** raw → `FrameData+0x2c..0x34`; `(Y, X, −Z)` → gyro calibration → × `0.0610360876` → `FrameData+0x90..0x98` (`frame_data.gyro`) |
| `0x07` | flags: bit0→`State+0x18c`, bits1..3→`State+0x192`, bit4 (0x10) applied to `body[9..10]` before EWMA |
| `0x08` | signed int8 RSSI → `State.f32[0x34]` EWMA (0.7/0.3, −110 offset) |
| `0x09..0x0a` | u16 /1000.0 → `State.f32[0x188]` EWMA |
| `0x0b..0x1a` | **16-byte chip id** → `State.chip_id` (`+0x0d..0x1c`) and prev (`+0x1d..0x2c`); **this is the 0x18 XOR pad** |
| `0x1b..0x1f` | 5 status bytes → `State+0x18d..0x191`; `body[0x1f]==0x75` → `State+0x191` |

### 2.3 Type `0xE9`/`0xF9` (nibble 9, `(body[0]&0xe0) == 0xe0`) – status frames

| body offset | native use |
|---|---|
| `0x0b`, `0x0d`, `0x0f` | 3 × int16 (used as gyro-like vector `(b[0x0d], b[0x0b], −b[0x0f])`, same calibration/scale as above; also copied raw to `FrameData+0x2c..0x34`) |
| `0x11..0x14` | u32 counter; if it decreases vs `State.u32[0x1a0]` → calibration-invalid flag `State+0x196 = 0` |
| `0x15..0x16` | 13-bit value (`shl 5; sar 5`) × 0.05 → EWMA `State.f32[0x1ac]` (battery) |
| `0x17..0x18` | u16 firmware version → `State.u16[0x1a4]` |
| `0x1b..0x1f` | status bytes (same as above) |

### 2.4 Type `0x0a/0x1a/0x2a/0x3a` (nibble a) – see §3.4.

### 2.5 `State` (0x1e0 bytes; ctor `0x1409b0`) and `FrameData` (0xd0 bytes) layouts

`State`:

| offset | field |
|---|---|
| `0x00` | node id byte |
| `0x08` | byte `chip_id_valid` (0 → `0x18` frames ignored) |
| `0x09` | u32 ? (copied/exported) |
| `0x0d..0x1c` | `chip_id[16]` (== last 0x09/0x19 `body[0xb..0x1a]`, the XOR pad) |
| `0x1d..0x2c` | `prev_chip_id[16]` (debounce) |
| `0x2d` | mismatch counter |
| `0x30` | float, smoothed `int8(body[3])-110` metric (0x18 frames) |
| `0x34` | float, RSSI EWMA (0x09 frames, init −80) |
| `0x38` | u32 accepted 0x18 frame counter |
| `0x3c..0x47` | mag average accumulator (3 floats), `0x48` bad-mag counter |
| `0x4c..0x57` | `calibration_data.acc_offset` (3 floats) |
| `0x58..0x63` | `calibration_data.gyro_offset` (3 floats) |
| `0x64..0x6f` | `calibration_data.mag_offset` (3 floats) |
| `0x70..0x93` | `acc_trans_pos` (3×3 floats) |
| `0x94..0xb7` | `acc_trans_neg` (3×3) |
| `0xb8..0xdb` | `gyro_trans_pos` (3×3) |
| `0xdc..0xff` | `gyro_trans_neg` (3×3) |
| `0x100..0x123` | `mag_trans_pos` (3×3) |
| `0x124..0x147` | `mag_trans_neg` (3×3) |
| `0x148` | float `mag_scale` (default 2.0) |
| `0x14c..0x15b` | float4 `align_q` (default `(0,0,0,1)`) – exported, never written by the native receive path |
| `0x160..0x187` | ring buffer (std::deque-like, FrameData items) |
| `0x188`, `0x18c..0x194` | float EWMA (0x09 value), status bytes, `0x194` extra byte |
| `0x195` | **`use_legacy_ahrs`** (u8), written only by `0x146960` from `body[0x1f] >> 7` |
| `0x196` | u8 "calibration valid" flag (set by class-2 subcmd 4, cleared on chip-id change / bad 0x09 frames / after 1000 accepted 0x18 frames) |
| `0x198` | u16 counter since last calibration frame (expires at 1000) |
| `0x19a`, `0x19b` | u8 flags set by class-2 subcmd 0 / subcmd 1 (`rebocap_acc_parameters_ready` reads them) |
| `0x19c` | u8 `mag_strict_value` = `(b[0x1f]&0x7f) <= 0x28 ? 0x29 - v : 0x27` |
| `0x1a0` | u32 last 0xe9 counter |
| `0x1a4` | u16 tracker fw version |
| `0x1a6` | dword 6 |
| `0x1ac` | float battery EWMA |
| `0x1b0` | u32 (0x09 frame counter) |
| `0x1b8` | std::map<chip16, entry> |
| `0x1c8` | mutex/callback |
| `0x1cc` | float `host_acc_scale` (default 1.0; `rebocap_set_host_acc_scale`, reset to 1.0 on chip-id change) |
| `0x1d0..0x1df` | 16-byte snapshot used to detect chip-id changes |

`FrameData` (size 0xd0):

| offset | field |
|---|---|
| `0x00` | byte (default 0; `frame_data.error_frame` printed as int at `[fd+0]`? see note) |
| `0x04,0x08,0x0c` | raw accel floats (int16 value as float) |
| `0x10,0x14,0x18` | raw mag floats |
| `0x1c,0x20,0x24,0x28` | **raw decoded quat floats `(w,x,y,z)` = int16/30000** (returned by `rebocap_get_hist` type 3) |
| `0x2c,0x30,0x34` | raw gyro floats |
| `0x38` | u8 sub-sensor/chip idx |
| `0x3c,0x40,0x44` | `frame_data.acc` = calibrated accel in g-ish units (×0.00024414435×acc_scale) |
| `0x48,0x4c,0x50` | `frame_data.mag` = calibrated mag (×0.0015) |
| `0x54` | `frame_data.mag_norm` = \|mag\| × mag_scale |
| `0x58,0x60,0x68,0x70` | `frame_data.aligned_q` = 4 **doubles** = raw quat (w,x,y,z) – no alignment applied |
| `0x78,0x7c,0x80` | `frame_data.euler` (floats; **not written** by `0x1b7380`/`0x1f4800`/`0x1fca40`, NaN from init) |
| `0x84,0x88,0x8c` | `frame_data.earth_acc` = R(q)·acc − acc − (0,0,1) |
| `0x90,0x94,0x98` | `frame_data.gyro` (from 0x09/0xe9 frames) |
| `0x9c` | `frame_data.counter` (u32) |
| `0xa0` | `frame_data.update_ts` (u64 ms, system_clock) |
| `0xa8` | u64 timestamp (ns, steady_clock) |

---

## 3. Question 2 – onboard quaternion vs. host AHRS; meaning of `use_legacy_ahrs`

**Answer: the native core uses the tracker's onboard quaternion directly.  There is no host-side
AHRS/fusion in `rebocap_py.pyd` for the live path, and `use_legacy_ahrs` is never used to select an
algorithm in native code.**

Evidence:

* The only places the constant `30000.0` (`0x1fb2fb0`, the quaternion fixed-point scale) is referenced
  are `0x1b7380` (decode) and `0x1f4800` (norm check).  There is no other quaternion decoder.
* `0x1b7380` copies the decoded `(w,x,y,z)` to `FrameData+0x1c` and, via `cvtps2pd`, to the
  `aligned_q` doubles at `+0x58`.  No rotation, no complementary filter, no gyro integration.
* `0x13ccb0` (backing `rebocap_get_hist(...,3,...)`) returns those `FrameData+0x1c..0x28` floats
  straight to Python.
* `use_legacy_ahrs` (`State+0x195`) cross-reference list over the whole `.text`
  (index built by `scan_fields.py`):
  * written: `0x1409b0` (ctor, 0), `0x146960` (`mov byte [rbx+0x195], al` from `body[0x1f]>>7`, `0x1469ec`),
  * copied: `0x1412e0` (State export copy, `0x141589/0x141591`),
  * read: `0x1ea2c0` (debug printer `"use_legacy_ahrs="` selecting "false"/"true" string, `0x1f31f4`),
    `0x32b530` (State→string formatter, `0x32c3e4`).
  No arithmetic function reads it.
* What the flag means physically: the `0x1a/0x2a/0x3a/0x0a` frames come **from** the tracker
  (dongle IN endpoint).  Byte `body[0x1f]` bit 7 is the tracker's own statement of which AHRS it is
  running ("legacy" vs new).  In our fw10 capture `body[0x1f] == 0x02` → bit7 = 0 → `False`, matching
  the debug print observed in the app.  The AHRS/fusion itself lives in the tracker firmware, not here.
* Where gyro/mag enter: the 9-axis/6-axis fusion is tracker-side.  On the host, gyro (from `0x09/0x19`
  body[4..6], or `0xe9` body[0xb..0xf]) is only run through the gyro calibration matrices and stored
  in `FrameData.gyro` (+0x90); mag (0x18 body[0x14..0x19]) is calibrated, rotated by the onboard q
  and stored in `FrameData.mag` (+0x48); it is also averaged into `State+0x3c..0x47` for calibration
  helpers.  None of it feeds back into the quaternion.  The only consumer of mag for orientation is
  the tracker firmware (magnetometer yaw correction happens there; the host just receives the result).

Caveat: the Nuitka-compiled Python application code was not analysed.  It could in principle apply
its own tweaks to the quats it gets from `rebocap_get_hist`, but there is nothing in the native core
that does.

---

## 4. Question 3 – sign-flip glitches, yaw, filtering, error checks

### 4.1 Root cause of the "sign flips": XOR whitening of the `0x18` payload

`0x1f4800` XORs 24 bytes of the 0x18 body with a 16-byte pad (= tracker chip id from the latest
`0x09/0x19` frame `body[0x0b..0x1a]`) and the u16 key at `body[0x1e..0x1f]` (see §0/§1).
Our bridge never did this.  With `q_wire = q_true XOR pad` and a constant pad:
`0x8000`-like high bits are fixed, so each wire component looks like a slowly varying value whose
sign flips whenever the true value carries across a bit boundary of the pad.  Example from
`dongle_capture_fw10.bin` (node 4, stationary):

```
wire  q = ( 21352,  -4930, -30891, -2118)   |q| = 1.264   ← impossible, norm check fails
plain q = (   810, -22898, -19354, -626)   |q| = 1.000   ← after XOR pad+key, perfectly unit
```

Validation on the existing captures (`verify_whiten.py`):

| capture | 0x18 frames | before first chip-id | raw norm ∈ [0.99,1.01] | after un-whitening |
|---|---:|---:|---:|---:|
| `dongle_capture_fw10.bin` | 1805 | 7 | 0 | **1798 / 1798** |
| `dongle_capture_wiggle.bin` | 65112 | 4 | 135 | **65108 / 65108** |
| `dongle_capture_6nodes.bin` | 2899 | 5 | 0 | **2894 / 2894** |
| `dongle_capture_8s.bin` (fw9, `0x19` frames) | 497 | 1 | 0 | **496 / 496** |

So the whitening exists in fw9 (`0x19` carrying the chip id) and fw10 (`0x09`), and removing it
yields valid unit quaternions for 100 % of frames.

### 4.2 What the native code does and does not do

* **Rejects** a `0x18` frame if (a) no chip id yet (`State+8 == 0`), or (b) un-whitened
  `|q|/30000 ∉ [0.99, 1.01]`.  In case (b) it also prints `chip_id quat error:%d %f %d…`
  (`0x1f4932`, `printf` at `0x7a509`) – debug output only – and returns before building a FrameData, so
  the frame is dropped and the ring is not extended.
* **Does not** reject or repair individual sign flips: q and −q both pass.  No dot-product sign
  continuity check, no smoothing, no slew limiting, no gyro-aided prediction, no outlier rejection
  other than the norm window.  (SlimeVR's own receive side is responsible for hemisphere continuity.)
* **Yaw**: no host-side magnetometer yaw correction, no heading filter, no reference-frame alignment
  in native code.  `State.align_q` (0x14c) is identity and never written; `frame_data.aligned_q` is
  simply the raw quaternion widened to doubles.
* **"error_frame"**: the field exists at `FrameData+0x00` and is printed by the debug dumper, but
  nothing in `0x1b7380/0x1f4800/0x1fca40` ever sets it to a non-zero value; it is initialised to 0.
* **Chip-id change / calibration invalidation logic** (not quaternion filtering, but frame gating):
  * `0x1fca40` tracks the 16-byte chip id from 0x09/0x19 frames; on change it logs
    `"chip id not same, update now:%d"`, clears `State+0x196`, and switches the pad immediately if the
    new id differs from the current one; a differing candidate must persist >5 frames to replace a
    currently-matching id.
  * `0x150c50` after a class-1 frame: if the chip id changed, `State+0x1cc` (host acc scale) is reset
    to 1.0 and `State+0x19a = 0`.
  * `0xe9/f9`: counter going backwards clears `State+0x196`; a decreasing value in the 0x09 status
    also clears it; after 1000 accepted 0x18 frames without a fresh calibration frame it expires
    (`0x150f3b..0x150f5e`).
  These only affect calibration validity / acc scale, not which quats are accepted.

---

## 5. Question 4 – quaternion convention / coordinate frames / transforms

* **Quaternion layout & scale**: `W, X, Y, Z` = `int16` LE at body `0x06,0x08,0x0a,0x0c`, divided by
  `30000.0` (not 32768).  Stored and exported as `(w, x, y, z)` order; the norm check is the plain
  Euclidean norm of the four floats, so it is a standard quaternion representation (no sign or scale
  trick).
* **Frame**: native code applies **no** fixed axis transform to the quaternion.  It is used as a
  body→world rotation in `R(q)·acc` and returned as-is via `rebocap_get_hist`.  Therefore the frame
  is exactly the tracker's own output frame (the same frame the app displays).  Static analysis alone
  cannot prove handedness/up-axis of the tracker's output (native is the identity); in practice our
  bridge's `--quat-mode rebocap` transform (Y-up left-handed → SlimeVR) is a **bridge-side** choice
  that should be re-validated after the un-whitening fix, because the previously observed "correct"
  axis mode was tuned against whitened garbage.
* **Fixed axis mapping applied to sensor vectors only**:
  * accel: `(raw.y, raw.x, −raw.z)` before `acc_trans`/`acc_offset` calibration (`0x1b759a..0x1b75dc`,
    sign flip via `xorps` with `0x80000000` mask @`0x1f9e870`);
  * gyro: `(raw.y, raw.x, −raw.z)` before gyro calibration (`0x1fca40` at `0x1fd0ab..0x1fd0e4`);
  * mag: `(raw.x, raw.y, raw.z)` unchanged.
  Output units: acc × `0.00024414435 × State.acc_scale` (≈ 1/4096), mag × `0.0015`,
  mag_norm × `State.mag_scale` (default 2.0), gyro × `0.0610360876` (the gyro unit is not provable
  statically; `0.061035 = 2000/32768`, which would be °/s per LSB for a ±2000 dps int16 gyro, or
  rad/s for a small-range int8 gyro – the 0x09 frames carry int8 values).
* **Quaternion rotation used for `earth_acc`** (`0x1b76c3..0x1b77df`): with `a = FrameData.acc`
  (calibrated accel) and `q = (qw,qx,qy,qz)` at `+0x1c..0x28`, the code computes, element-wise,
  `earth_acc = R(q)·a − a − (0, 0, 1)` (the `−a` is because it uses `qw²−1` where the rotation matrix
  needs `qw²−1/2` with the factor 2 applied; the `−(0,0,1)` is the explicit `subss … 1.0` at
  `0x1b77d6`).  Standard active (right-handed, column-vector) rotation `R(q)`:
  `R = [[1−2(y²+z²), 2(xy−zw), 2(xz+yw)], [2(xy+zw), 1−2(x²+z²), 2(yz−xw)], [2(xz−yw), 2(yz+xw), 1−2(x²+y²)]]`.
  Note this formula means the quaternion is interpreted as rotating **body vectors into the earth
  frame** (the usual `q_world_from_body`).
* **`calibration_data.align_q`** (`State+0x14c`, 4 floats, default `(0,0,0,1)`) and
  **`frame_data.aligned_q`** (`FrameData+0x58`, 4 doubles) share the name but the native receive path
  never multiplies by `align_q`; `aligned_q` is just the raw quat.  `align_q` is exported through
  `rebocap_get_state` and presumably used by the Python application for its own pose alignment (not
  analysed).

---

## 6. Question 5 – host commands written to EP 0x05

* The USB write path is: `rebocap_write_msg(handle, py_bytes)` (`0xc1e20`) → copies into a
  `std::string` (`0x87a1`) → `0x3ed33` (enqueue/send) → writer thread → virtual transport write
  `0x14a390`/`0x14a630` → `WinUsb_WritePipe` (`call qword [rip+…]` at `0x14a6ac`, IAT thunk
  `0x4773d9`, pipe id from `[transport+0x11]`).
* **No command-frame builder** for `0x20 activate_node`, `0x27 wake`, `0x41 set_rgb`,
  `0x21 gyro cal`, `0x31 anti-mag`, `0xa1 anti-mag toggle`, `0x91 tx power`, `0x07 shutdown`,
  `0x13 channel` exists in the native module: there are no `0xEAEA`/`0xAFAF` immediates in `.text`,
  no command-name strings, and the only native→USB path is raw bytes supplied by Python.  The
  36-byte frames (including the `0x27 … 00 00 b4 00 …` wake payload) are built in the Nuitka Python
  layer and passed to `rebocap_write_msg`.  Our Frida hook `usb_writes_spawn3.txt` shows the app
  writing `ea ea 20 …` (target `0xc8`, msgNum `0x8001`), `ea ea 20 …` (msgNum `0x8002`) and
  `ea ea 27 00 c8 c8 03 00 00 00 00 00 00 00 b4 00 …` (wake) – all through this single raw write.
* Therefore, to replicate the app's host→dongle commands we only need the already-known 36-byte frame
  format from `DONGLE_NOTES.md`; nothing in the native code needs to be ported for that.

---

## 7. Answers to the 5 questions, condensed

1. **Dispatch/fields**: reader `0x150980` → `0x2f70c` → `0x150c50`; type class via `0x491710`
   (nibble 8→class 0→`0x1f4800`; 9→class 1→`0x1fca40`; a→class 2→`0x146960`; d→inline `0x150e1a`;
   f→`0x1180b0`→Python).  Field offsets and scales are in §2.
2. **Onboard quat, no host AHRS**: `0x1f4800`/`0x1b7380` decode the tracker quat (`int16/30000`, norm
   check 0.99..1.01) and store it unchanged; `0x1fca40` only computes calibrated gyro from 0x09/0xe9
   frames for telemetry.  `use_legacy_ahrs` = `body[0x1f]>>7` of `0x1a`-family frames, stored in
   `State+0x195`, exported/printed only; never branched on in native code (it describes the tracker's
   own AHRS mode).
3. **Glitches/yaw/errors**: no filtering, no mag yaw correction, no sign-continuity handling; only
   gating is chip-id-known + quat norm window (else frame dropped, debug message `chip_id quat
   error`).  The observed sign flips are our bug: reading the XOR-whitened 0x18 payload without
   XOR-ing with the chip id (from the latest 0x09/0x19 frame `body[0x0b..0x1a]`) + the u16 key at
   `body[0x1e]`.
4. **Convention/frames**: standard `(w,x,y,z)`, scale 30000, tracker body→earth rotation, passed
   through with no axis permutation/conjugation; `aligned_q` = raw q widened to doubles; `align_q`
   stays identity in native.  The only fixed axis maps are on accel/gyro vectors: `(x,y,z)→(y,x,−z)`.
5. **Host commands**: all built in Python; native only exposes a raw `rebocap_write_msg`.
   `0x1a/0x2a/0x3a/0x0a` are the reverse direction (tracker→host calibration/control frames):
   high nibble 0 → `0x1474e0` pose calibration when `State+0x196==0` (+`0x19a=1`); 1 → `0x49cb30`
   (acc matrices via `0x1455a0`, +`0x19b=1`); 2 → `0x49cb90` (gyro matrices + `State+0x194`);
   3 → `0x49d4f0` (mag matrices + `mag_scale` at `State+0x148`); 4 → 9× 24-bit floats → offsets
   `State+0x4c..0x6f`, sets `State+0x196=1`, `State+0x198=0`; and `State+0x195` (legacy AHRS flag)
   + `State+0x19c` (mag strictness) are set for all of them from `body[0x1f]`.  A high-nibble-4 `0x4a`
   frame additionally carries an XOR checksum (`body[2]^0xa5 ^ XOR(body[3..0x1d]) == body[0x1e]`).

---

## 8. Recommendations for our SlimeVR integration (`tools/rebocap_slimevr_bridge.py` / native server)

1. **Un-whiten before anything else** (this is the actual fix, not a filter).  Per node keep
   `chip_id` = `body[0x0b:0x1b]` of the most recent frame with `(type & 0x0f) == 9` and
   `(type & 0xe0) != 0xe0` (i.e. `0x09`/`0x19`; ignore `0xe9/0xf9`).  For every nibble-8 frame
   (`0x18`/`0x08`/`0x28`/`0x38`):

   ```python
   b = bytearray(body)                       # 32 bytes
   if node in chip:
       pad = chip[node]                      # 16 bytes
       k = bytes([b[0x1e], b[0x1f]])         # u16 LE key; k[i & 1]
       for i in range(16): b[0x06 + i] ^= pad[i] ^ k[i & 1]
       for i in range(8):  b[0x16 + i] ^= pad[i] ^ k[i & 1]
   # now b[6:14] = W,X,Y,Z int16 LE, b[14:20] = accel, b[20:26] = mag, b[26:30] = hub/idx
   ```
   Equivalent to `analysis/verify_whiten.py:unwhite()`.  Drop nibble-8 frames for a node until its
   first `0x09/0x19` chip id has been seen (native does the same via `State+8`).
   Note the chip id can (rarely) change if a tracker is replaced/re-paired: just follow the latest
   `0x09/0x19` frame per node, as native does (with immediate switch when the new id differs from the
   current one).
2. **Validate like native**: compute `norm = sqrt(sum(int16**2))/30000.0`; accept only
   `0.99 ≤ norm ≤ 1.01`; otherwise drop the frame (and optionally log).  Don't normalise wildly
   out-of-range frames – native rejects them.
3. **Remove the sign-repair hack** (the `_repair`/`--no-filter` logic in the bridge) once
   un-whitening is in: with clean quats it only masks real motion or introduces lag.  Keep at most a
   cheap hemisphere canonicalisation (`if dot(q, q_prev) < 0: q = -q`) purely for downstream
   consumers, but note native doesn't do it and SlimeVR handles `q`/`−q` equivalence; do NOT apply
   the old "flip one component if angle jumped" heuristic.
4. **Quaternion convention**: send `(x,y,z,w) = (q1,q2,q3,q0)` to SlimeVR UDP (protocol order
   x,y,z,w, floats big-endian) after the same axis-mode transform the bridge uses; then re-verify the
   `--quat-mode` choice against real motion (now that data is clean, the correct mapping should be
   obvious; if `rebocap` mode was tuned while whitened, re-test `raw`/`conj` too).  Native applies no
   axis change to q; the `(x,y,z)→(y,x,−z)` mapping is only for accel/gyro vectors inside the
   calibration code.
5. If we ever want the native core's derived values (for parity/debug): `acc_cal = acc_trans·( (raw.y,raw.x,−raw.z) − acc_offset ) × 0.00024414435 × acc_scale`,
   `mag_cal = mag_trans·( raw − mag_offset ) × 0.0015`, `gyro = gyro_trans·( (g.y,g.x,−g.z) − gyro_offset ) × 0.0610360876`,
   `earth_acc = R(q)·acc_cal − acc_cal − (0,0,1)`.  For SlimeVR orientation only the un-whitened q
   matters; yaw is whatever the tracker's AHRS produced (no host correction).
6. Host commands (`wake`, `activate_node`, RGB, calibration, anti-mag, tx power) remain entirely our
   own 36-byte frames as documented in `DONGLE_NOTES.md`; nothing to port from native.  (The app's
   `activate_node` payload from the hook log is not all-zero: `ea ea 20 00 c8 04 01 80 …` – the
   22-byte payload carries 10 bytes after the header; worth capturing for the exact payload if a
   tracker needs re-activation, but not required for orientation handling.)

---

## 9. Could not be determined / open points

* The semantics of the calibration-frame payload fields inside subcommands 1/2/3/4 (`0x1455a0` /
  `0x1474e0` decode fixed-point matrices and 24-bit floats) were only mapped at the level needed for
  offsets; the exact bit-scaling of the 0x1455a0 inputs was not fully reverse-engineered because it
  is not needed for orientation.
* Gyro units (dps vs rad/s) and the exact meaning of the `0xe9` three int16 values.
* What the Nuitka Python layer does with `State.align_q`, `FrameData.euler`, and `rebocap_get_pos_and_q`;
  the native core forwards raw quats and leaves `align_q` identity.
* Whether the tracker's output quaternion is right- or left-handed / which up-axis: native applies no
  transform, so this can only be established empirically (from the clean, un-whitened data).
* `0x1f64f0` (a 26 KB function with no strings and no direct callers) and the large pose/IK pass
  `0x14ae90` were not reversed; they consume the ring/pose data for skeleton/VMC output and are not
  part of the per-tracker orientation path we need.

---

## 10. Helper scripts created under `analysis\`

| file | purpose |
|---|---|
| `native_re.py` | Minimal PE parser (no pefile), RVA↔offset, `.pdata` function bounds (merging adjacent funclets), import IAT names, capstone disasm with string/import/function annotations, string/xref finder.  CLI: `str`, `xref`, `dis`, `func`, `around`, `calls`. |
| `scan_refs.py` | One-pass scan of all `.pdata` functions: builds `refs_cache.pkl` (RIP-relative target → instruction sites) and `calls_cache.pkl` (caller → direct call/jmp targets). |
| `q.py` | Query helper over those caches: `str <substr>`, `x <rva>`, `f <rva>`, `d <rva> <len>`, `callers <func>`, `callees <func>`, `strrefs <func>`. |
| `scan_fields.py` | One-pass scan indexing memory operands by small displacement → `fields_cache.pkl` (used to find every reader/writer of `State`/`FrameData` fields such as `+0x14c`, `+0x195`, etc.). |
| `verify_whiten.py` | Re-implements the native un-whitening and validates it on a capture file (`python verify_whiten.py dongle_capture_fw10.bin`). |
| `refs_cache.pkl`, `calls_cache.pkl`, `fields_cache.pkl` | Generated caches (≈ tens of MB; safe to delete, regenerate with the scripts above). |
| `pymethods.txt` | Extracted `PyMethodDef` table: Python-visible `rebocap_*` names → native function RVAs. |
| `tmp_*.txt` | Raw disassembly excerpts used while analysing (`tmp_150c50.txt`, `tmp_1f4800.txt`, `tmp_1b7380.txt`, `tmp_1fca40.txt`, `tmp_146960.txt`, `tmp_142590.txt`, `tmp_13ccb0.txt`, `tmp_14ae90.txt`, etc.). |
