# Rebocap tracker power & control commands — static analysis (firmware v19 / dongle v10)

Date 2026-12-25. Static only (`decrypted/firm_19.bin`, `decrypted/host_firm_10.bin`, app encode captures in
`%TEMP%\rb_cal_06.json` / `analysis/calibration_protocol.md`). Base-0 = file offset; tracker RX handler
starts at `0x27c4` (`s0` = RF packet buffer: `pkt[0..3]` RF header unused by handlers, **`pkt[4+k] = body[k]`**).
Note: some Andes GP-relative stores in the old helper output are mis-decoded as `INVALID32`/loads
(SBGP/SHGP/SWGP when bit15 of the immediate is 1); offsets below have been re-decoded where it matters.

---

## 0. TL;DR

1. **`0x07`/`0x27` etc. (low nibble 7) power handler** (`0x2ec0..0x2f26`): target must be the tracker itself or
   `0xFF`; reads only **`body[11]`**:
   * `0x23` → sets the power-action byte to **2** ("restart" request) — `0x2f1c`;
   * `0x24` / `0x25` → clears the action byte, stores `body[24..27]` and `body[28..31]` (two floats =
     `acc_norm`, `mag_norm`) into `gp-1956` / `gp-256`, sets a sub-code 1 (0x24) / 2 (0x25) — this is
     **orientation reset**, not power;
   * **anything else (including 0x00) → action byte = 1 → shutdown.**
   `body[12]` (`shutdown_sec`) is **not read** by the tracker (ignored). The action byte lives in the struct
   pointed to by `[gp-3666]`; the fusion task picks it up at `0xa824` and calls `0x567c(1)` (shutdown) or
   `0x567c(2)` (restart), which both run the PM/RF-off sequence at `0x56f8..0x576c` and then call
   `0x44d8` → ILM routine `E0000398` (`0x488`): disables interrupts, writes `0x80140101 |= 0x10`,
   `0x801401ef = 0x20`, and **spins forever at `0x4c8`** (halt). So **shutdown halts the tracker; RF receive
   handling stops and no RF command (0x20, heartbeat, restart) can wake it** — a power cycle / button is needed.
   `restart` (0x23) in v19 is only "shutdown without the companion-record save/LED blink" — it does **not**
   reboot back into streaming (consistent with the live test).
2. **`0x20` activate_node** copies the 32-byte body into the staging buffer `[gp-3348]` (only if that
   buffer's byte 0 high nibble is 0 and target == own node). The fusion task (`0xa598..0xc060`) consumes it
   with a per-device state machine (`*[gp-3922]` state 0→4): the 20-byte payload `body[10..29]` is
   **handshake data derived/mixed with the tracker's 16-byte key buffer** (e.g. state 2 at `0xbf98` computes
   an 8-byte value from a fixed table + XOR and compares it with `body[0x10..0x17]`). A zero payload fails
   that check, and in any case it cannot wake a halted tracker.
3. **RF power (`0x91`, cmd 9)**: handler `0x33f4`: `body[23]` is stored **unvalidated** into the GP byte
   `gp-426` (`0x33fc: sbgp a2, gp-426`). App mapping is `wire = 28 - level`, valid UI level `0..19`
   (0→28, 1→27, 10→18; 100 and negative assert) → wire range **9..28**, 28 = max. The tracker does not clamp.
4. **No power/state precondition for node-ID change**: `0x23` (`0x324c..0x32d0`) has no power/state check,
   the shutdown handler does not touch the node-ID record (`gp-2496`+8), and a shut-down tracker cannot hear
   RF at all. Nothing new for `0x20005960`.
5. **USB-observable delivery test:** RGB (`0x41`) is stored into the companion record bytes 4..6
   (`gp-2480+4..6`), which the `0x09/0x19` status builder copies to **`body[0x1b..0x1d]`**. So sending
   `0x41` to node N with a new colour immediately changes `body[0x1b..0x1d]` of that node's next `0x09/0x19`
   frames (and the LED) — a clean, reversible "is forwarding alive?" probe that needs no physical access.

---

## 1. Q1 — power handlers

### 1.1 Dispatch (firm_19 RX handler `0x27c4`)

```
28e0: lbugp s5, gp-2496       ; config record (node id at +8)
28e4: lbu  s7, 7(s0)          ; body[3] target
28e8: lbu  s8, 8(s5)          ; own node id
28ec: lbu  s4, 4(s0)          ; body[0] = (cmd<<4)|pkg
28f0: beq  s7, s8, 0x2b64     ; target==me -> dispatch
      ... else broadcast/other path (0x2b74..)
2b64: beqc s4, 0x51, 0x2c00   ; 0x51 family
2b6c: bnec s4, 0x23, 0x2b74   ; 0x23 -> 0x324c
2b70: j    0x324c
2b74: lhu  a5, 8(s0)          ; body[4..5] msg id; bit15 -> stash at gp-1636
      ...
2904: andi a5, s4, 0xf        ; low nibble dispatch
2908: bnez a5, 0x2b00
      ; low nibble 0 (0x20 ... 0x?0): copy 32-byte body into config/activation buffer
2914: lbugp a5, gp-3348
2918: lb  a4, 0(a5); andi a4, a4, 0xf0
2920: bnez a4, 0x2954         ; busy -> ignore
2922: bne s7, s8, 0x2954       ; target must be me
2926..2950: copy pkt[4..0x23] (body[0..31]) -> [gp-3348][0..31]
2954: sw  s1, 0(s3); epilogue  ; (s3=gp-3780 last-RX timestamp)
...
2b00: beqc a5, 1, 0x2d50      ; low nibble 1: calibration/config family (0x11..0xA1)
      beqc a5, 3, 0x2ba4      ; 0x13 / 0x23
      beqc a5, 4, 0x2c98      ; 0x?4
      beqc a5, 5, 0x2b14      ; 0x?5 (0x15/0x25/0x35/0x55)
      j    0x2ec0             ; everything else -> 0x07/0x27 family
```

### 1.2 Low-nibble-7 power handler `0x2ec0..0x2f26` (`0x07`, `0x27`, `0x47`, ...)

```
2ec0: beqc a5, 7, 0x2ec8
2ec4: j    0x2954
2ec8: beq  s7, s8, 0x2ed4     ; target == me
2ecc: li   a5, 0xff
2ed0: bne  s7, a5, 0x2954     ; or target == 0xFF (broadcast)  <-- broadcast 0x?7 is accepted!
2ed4: li   a4, 1
2ed6: lbugp a5, gp-3666       ; pointer to context struct (power manager)
2eda: sb   a4, 0(a5)          ; ctx[0] = 1 (default -> shutdown request)
2ede: lbu  a4, 0xf(s0)        ; body[11]
2ee2: beqc a4, 0x23, 0x2f1c   ; restart
2ee6: addi a3, a4, -0x24
2eea: andi a3, a3, 0xff
2eee: li   a2, 1
2ef0: bltu a2, a3, 0x2954     ; if (body[11]-0x24) > 1: return (ctx[0] stays 1 = shutdown)
                              ;   i.e. body[11] in {0x24,0x25}:
2ef4: sb   zero, 0(a5)        ; ctx[0] = 0 (cancel power action)
2ef8: li   a5, 2
2efa: bnec a4, 0x24, 0x2f00
2efe: li   a5, 1              ; sub-code: 1 for 0x24, 2 for 0x25
2f00: lbugp t4, gp-3698       ; (target slot for sub-code / flag)
2f04: lui  a4, 0x80
2f08: lw   a3, 0x1c(s0)       ; body[0x18..0x1b] = float acc_norm
2f0a: SWGP a3 -> gp-1956      ; (Andes GP store; slot at gp-1956)
2f0e: lw   a2, 0x20(s0)       ; body[0x1c..0x1f] = float mag_norm
2f10: sw   s1, 0(s3)
2f14: SWGP a2 -> gp-256       ; (slot at gp-256)
2f18: j    0x2958
2f1c: li   a4, 2
2f1e: sb   a4, 0(a5)          ; ctx[0] = 2 (restart request)
2f22: sw   s1, 0(s3)
2f26: j    0x2958
```

* `body[12]` (`shutdown_sec`) is **not read**. The app's `MsgSyncShutDown` layout (from
  `%TEMP%\rb_cal_06.json`): `body[11] = restart ? 0x23 : 0x00`, `body[12] = shutdown_sec & 0xFF`
  (verified: s5 → byte 0x05, s60 → 0x3c, restart s30 → 0x23/0x1e). The tracker ignores `body[12]`.
  The dongle's own `0x27` handler (`host_firm_10:0x4f6c/0x4f84`) is the only consumer of `body[12..15]`
  (host-presence timeout: `send_host_shutdown` = `0x27`, target `0xC8`, `body[11]=0`, `body[12]=0xb4` = 180 s).
  That frame is handled locally by the dongle (target `0xC8` never reaches RF).
* Broadcast form: `body[3]=0xFF` is accepted by the tracker for low-nibble 7 — so `0x07 00 C8 FF ... 00 ...`
  shuts down **all** trackers. Never send that by accident.

### 1.3 What the fusion task does with `ctx[0]` (shutdown/restart execution)

`ctx` = pointer loaded at `0x957e` into stack slot `0x74(sp)` (saved to `0x30(sp)`); at `0xa824`:

```
a824: lwsp s0, 0x74(sp)       ; ctx
a828: lb   a5, 0(s0); andi 0xff
a844: bnec a5, 1, 0xa84c
a848: j    0xb4a0             ; action == 1 -> shutdown
a84c: lw   s0, 0x74(sp); lb a5, 0(s0)
a858: bnec a5, 2, 0xa860
a85c: j    0xb6a0             ; action == 2 -> restart
```

* **Shutdown** `0xb4a0`: `a0=1; jal 0x567c`.
* **Restart** `0xb6a0`: `a0=2; jal 0x567c`, then clears a few RAM words and jumps `0xb3a4`.
* `0xb488` (`a0=0; jal 0x567c`) is the normal "sleep" path (ctx[0]==0 with some flag > 1).

`0x567c(a0)`:

```
567c: ... if a0 != 0 -> 0x5770
      ; a0 == 0 path (0x568c..): set 0x80140418/41c/424 = 0x100, toggle 0x80140418 = 0xb4/0x100
      ;    three times with delay(0x96) (LED blink), then fall into 0x56dc
5770: beqc a0, 2, 0x56f8
5774: j    0x56dc             ; a0 == 1 -> 0x56dc
56dc: lui a5,0x998; addi a5,0x341; SWGP a5 -> gp-424   ; 0x998341 flag
56e8: jal 0x564c              ; save 12-byte companion record (gp-2480) to flash 0x8E000
56ec: a0=0xa; call E00005B0   ; delay
56f8: lb  a5,0x326(0x80140); ori 1; sb ...      ; PM/analog register writes
570a: a0=0x401; jal 0x51dc                      ; RF/analog helper
5714..5768: more 0x80140322/323/326/328 writes + delays
576c: jal 0x44d8
44d8: csrci mstatus,8
44e0: jalr E0000398           ; ILM routine (file 0x488)
488:  csrr a5,mstatus
48c:  bbs? a5,bit3,0x498
490:  csrrci a5,mstatus,8     ; disable interrupts
498:  lb a5,0x102(0x80140); bbs a5,bit0,-4     ; wait
4a4:  lb a5,0x101(0x80140); ori 0x10; sb ...   ; 0x80140101 |= 0x10
4b8:  lb a5,0x328(0x80140); bbs? a5,bit3,-4    ; wait
4c0:  li a5,0x20; sb a5,0x1ef(0x80140)         ; 0x801401ef = 0x20
4c8:  j .                                      ; *** halt forever ***
```

* **Shutdown**: LED blink (3 toggles), stores `0x998341` at `gp-424`, saves the companion record to
  `0x8E000`, delay, PM/RF-off register sequence, then interrupts-cleared infinite loop. No RF receive /
  TX task runs after this. **Nothing in the RF handler can wake it** — the 16-byte config record (node id)
  is not even saved/changed here; the tracker must be power-cycled (or reset by hardware) to come back.
* **Restart** (`body[11]=0x23`): skips `0x56dc` (no LED blink, no companion save, no `0x998341`) and runs
  `0x56f8 → 0x44d8 → halt` directly. In v19 this does **not** reboot into streaming — it lands in the same
  halt. This matches the live test (restart frame did not turn node 3 back on).
* `0x24`/`0x25` do not halt: ctx[0] is cleared, the two floats are stored at `gp-1956` / `gp-256`
  (orientation reset with `acc_norm`, `mag_norm`; app `MsgSyncOrientation` puts `acc_norm` at
  `body[24..27]` and `mag_norm` at `body[28..31]`, `body[11]=0x24`).
* `body[12]` (`shutdown_sec`) ignored ⇒ no timed self-wake in the tracker from this command.

### 1.4 What `0x20` (activate_node) does

`0x20` = low nibble 0 → `0x2904..0x2950` (see §1.1): if `[gp-3348][0] & 0xF0 == 0` and target == own node,
copies the **whole 32-byte body** to `[gp-3348]`. Nothing else happens in the ISR.

The fusion/sensor task at `0xa598`:

```
a598: lbugp s0, gp-3348
a59c: lb a5, 0(s0); andi a5, a5, 0xf0; beqz a5, 0xa5d8   ; nothing pending
a5a8: lbugp a6, gp-3922           ; handshake state byte
a5b0: a3 = *a6;  if a3 > 2 -> 0xad18
a5b8: if a3 == 0 -> 0xba78        ; state 0
a5d0: if a3 == 2 -> 0xbf98        ; state 2
      else -> 0xa5d8
```

* **State 0 (`0xba78..0xbb24`)**: computes `out16 = key_buffer_words + {0x3AE2C671, 0x3AE2CA59, 0x3AE2CE41,
  0x3AE2D229}` into `[gp-3364]`; then copies the 6 payload bytes `body[0x0a..0x0f]` into `out16` at
  positions given by their low nibbles (`0xbad4..0xbae4`); copies the 16-byte key buffer to stack and calls
  `0x4d10`; writes `1` to `0x801600b0`.
* **State 2 (`0xbf98..0xc0f0`)**: computes a 16-byte value with `0x5540` (constant table at `0x198+0xf..0x1f`),
  XORs its two 8-byte halves, compares the 8 bytes with `body[0x10..0x17]` via the halfword comparator
  `0x5870(a2=4)`; if equal and `body[0]&0xF0 == 0x20` → `0xc0f0`; `== 0x10` → `0xc088`; else clears the
  pending nibble (`0xbfd8..0xbfe0`).
* **State 4 (`0xad60..`)**: another table-based compare.

So the 20-byte payload `body[10..29]` (bytes at buffer +0xa..+0x1d) is **handshake data tied to the
tracker's key buffer / chip ID**; it is per-node (the app sends node-specific payloads at startup, cf. the two
captured payloads) and a zero payload fails the state-2 8-byte compare. It is **not** a wake token and cannot
reach a halted tracker anyway. Zero payload failed because (a) the tracker was halted by shutdown, and
(b) even when awake a zero payload is not a valid activation handshake.

**Conclusion Q1:** shutdown = halt with interrupts off after saving the companion record; restart = same halt
without the save; `0x24/0x25` = orientation reset; `body[12]` ignored. A shut-down tracker does not receive
or act on any RF command — the observed wake of node 3 within <1 s was almost certainly the manual power
cycle. To confirm: shut down a spare node, wait, send only `0x20` (app payload) / `0x27` / `0x07 0x23` for
10 s without touching it, and watch the USB stream.

---

## 2. Q2 — RF power (`body[0] = 0x91`, cmd 9, `MsgSyncRFPower`)

App encode (rb_cal_06): `MsgSyncRFPower(pkg_type=1, cmd=9, node_id=200, target, msg_id, rf_power_value)` →
`body[0]=0x91`, `body[2]=0xC8`, `body[3]=target`, `body[4..5]=msg_id`, `body[23]=rf_power_value`, rest 0.
Example level 0: `9100c800098000000000000000000000000000000000001c0000000000000000` (value 28 = 0x1c at body[23]).

Tracker handler: low nibble 1 → `0x2d50`; `s4&0xf0 == 0x90` → `0x33f4`:

```
33f4: lb  a2, 0x1b(s0)        ; pkt[0x1b] = body[0x17] = body[23]
33f8: li  a5, 1
33fc: sbgp a2, gp-426         ; store raw byte at gp-426
3400: lbugp t2, gp-3666
3404: lbugp a3, gp-3602
3408: sb  zero, 0(s2)
340c: sw  s1, 0(s3)
3410: j   0x2958
```

* **Meaning**: a single raw RF-power byte, stored **without range check or clamp** at the GP byte
  `gp-426`; consumed by the RF/analog layer (not in the visible code). The app restricts the UI value:
  `wire = 28 - level`; level `0..19` → wire `28..9` (0→28, 1→27, 10→18; probe level 100 and negative
  raise `AssertionError` at `pri_driver.py:685`). So valid app range is **level 0..19**, wire **9..28**,
  with 28 = maximum power (UI "0") and 9 = minimum. Values >28 (or 0..8) are not produced by the app and
  are untested; do not send them (the value could index RF tables).
* **UI transform**: `level = 28 - wire`, `wire = 28 - level`. Wire 0x1c (28) → level 0; wire 0x09 → level 19.
* **Persistence**: the handler does not set the config-dirty flag and the byte lives at `gp-426` (RAM) only —
  it is lost on power cycle (the app re-sends on connect). Safe per-tracker (target = node) or broadcast
  with target 0xFF? (all low-nibble-1 handlers require target == own node at `0x2d50: bne s7,s8`; no
  broadcast for this family because the `0xFF` path only exists in the low-nibble-7 handler).

---

## 3. Q3 — node-ID remap vs. power state, and the verify problem

* The `0x23` handler (`0x324c..0x32d0`, `0x2f28..0x2f6a`) has **no power/state check**: it does not read
  `ctx[0]` or `gp-3666`, and the shutdown/orientation path does not modify the node-ID record
  (`[gp-2496]+8`) or clear it. Writes to `record+8` across the whole firmware are still only `0x2f54`
  (0x23 apply) and `0xc910` (boot init).
* The shutdown handler only writes `ctx[0]`, `gp-1956`/`gp-256` (0x24/0x25), and the last-RX timestamp.
  The boot path reads node id from flash `0x8F000` unchanged (no "node id must be set at boot" flag).
* While shut down no RF handler runs at all, so `0x23` cannot be executed in the off state either.
* **Nothing new for `0x20005960`**: it is still called only with `(body+0x14, *[gp-3284], 0x10)` from
  `0x32b0/0x3230/0x2d38` and remains outside the image. The `0x20` activation handshake is a separate
  mechanism (it never writes `record+8`), so node-ID change cannot be done through `0x20`/registration.
  The sweep failure is unrelated to shutdown/wake state.

---

## 4. Q4 — other host commands (app `ReadUtil` / `Msg` classes) and safe useful controls

All `MsgSync*` frames share the 32-byte body header: `body[0]=(cmd<<4)|pkg_type`, `body[1]=0`,
`body[2]=0xC8`, `body[3]=target node (0..14)`, `body[4..5]=msg_id (0x8000|seq)`, `body[6..9]` mostly 0.
Tracker handlers require `target == own node` except the low-nibble-7 family (`0x07/0x27`, also `0xFF`).

| body[0] | app class / meaning | tracker handler | payload → effect | safe/useful |
|---|---|---|---|---|
| `0x07` `body[11]=0` | `MsgSyncShutDown(restart=False)` | `0x2ec0..` → `ctx[0]=1` → `0x567c(1)` | **shutdown/halt** (LED blink, save companion 0x8E000, PM off, spin) | per-node; needs power cycle to recover |
| `0x07` `body[11]=0x23` | `MsgSyncShutDown(restart=True)` / `send_restart` | `0x2f1c` → `ctx[0]=2` → `0x567c(2)` | same halt without LED/companion save; **does not reboot into streaming in v19** | as above |
| `0x07` `body[11]=0x24` (+`0x25`) | `MsgSyncOrientation` (`acc_norm`@body[24..27], `mag_norm`@body[28..31]) | `0x2ef4..0x2f14` | clears ctx[0]; stores two floats at `gp-1956`/`gp-256`; sub-code 1/2 | resets orientation; safe |
| `0x20` | `activate_node` (app startup handshake) | `0x2904..0x2950` → buffer `[gp-3348]`, consumed at `0xa598` | 20-byte activation payload, per-node handshake | only useful with app-derived payload; not a wake from halt |
| `0x23` | `MsgSyncFreqNodeId` / `SyncChangeNodeAddr` | `0x324c..` | node-ID change (verified; see RPT) | authenticated; target must be current node |
| `0x13` | `update_freq` / channel vector | low nibble 3 → `0x2b74..0x2ba4` → high nibble 1 → `0x2f6c` | writes freq/addr bytes (clamped) after CHECK-2; `0x53` falls to epilogue (no-op) | can move the tracker's channel vector — risky |
| `0x27` (cmd2, pkg7) | `send_host_shutdown` (target `0xC8`, `body[12]=180`) | **dongle only** (`host_firm_10:0x4f6c/0x4f84`, sets host-presence timeout); not forwarded for `0xC8` | heartbeat/timeout for the dongle | dongle-local; `0x27` with `body[3]=0xFF` would be a **global shutdown** to all trackers (dangerous) |
| `0x41` | `MsgSyncData` cmd 4 RGB (`body[29..31]=R,G,B`) | `0x306c` | writes companion record `gp-2480+4..6` → appears in `0x09/0x19` **body[0x1b..0x1d]** and drives the LED | **safe, USB-observable, per-node** — best forwarding/delivery test |
| `0x51` | `MsgSyncData` cmd 5 MERGE_MODE (`body[22]`, CRC16 body[30..31]) | `0x32d4` | stores `body[22]` (merge mode) at `gp-3986` | AHRS mode; per-node |
| `0x11/0x21/0x31` | `MsgSyncData` cmd 1/2/3 acc/gyro/mag offsets (3 floats at body[10..21]) | `0x2d70` / `0x2ff8` / `0x30e8` | calibration offsets into `[gp-2420]`, range-checked | calibration; per-node |
| `0x61/0x71/0x81` | `MsgSyncDataTrans` cmd 6/7/8 (12×u16 at body[8..31]) | `0x3098` / `0x33b8` / `0x3374` | scale/trans matrices into `[gp-2420]`; calls `0x20005690` | calibration; per-node |
| `0x91` | `MsgSyncRFPower` cmd 9 (`body[23]`) | `0x33f4` | raw byte → `gp-426` (RF power) | per-node; level 0..19 / wire 28..9; RAM only |
| `0xA1` | `MsgSyncAHRSMode` cmd 10 (`body[22]` = 10 or 0) | `0x321c` | stores `body[22]` (AHRS selector) | per-node |
| `0x27` type-0x0d etc. | dongle → host frames (`0x0d/0x2d/0x3d`, `0x0a`, `0x09`, …) | — | not host commands | `0x0d` body[2]=dongle host-node id |

### 4.1 Concrete frames

All 36-byte USB frames: `EA EA | body[32] | AF AF`; `msg_id` = `0x8000 | seq` (low byte first at body[4..5]).

**Shutdown node 7** (do not use on a node you cannot power-cycle):
```
EA EA 07 00 C8 07 01 80 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 AF AF
```
body = `07 00 c8 07 01 80 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00`
(`body[11]=0x00`, `body[12]=0x00`).

**Restart node 7** (`body[11]=0x23`; in v19 also halts — keep for reference):
`0700c80701800000000000230000000000000000000000000000000000000000`

**Orientation reset node 7**, `acc_norm=3.0`, `mag_norm=7.0` (`body[11]=0x24`, floats LE at body[24..27], [28..31]):
`0700c8070180000000000024000000000000000000000000000040400000e040`
(3.0f = `00 00 40 40`, 7.0f = `00 00 e0 40`; app example for node 0: `0700c8000f800000000000240000000000000000000000000000803f00000040`).

**RGB node 7 → red** (visible in next `0x09/0x19` frames at body[0x1b..0x1d]):
```
body = 41 00 c8 07 01 80 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 ff 00 00
```
Then check USB frames from node 7: `09/19 ...` with `body[0x1b..0x1d] = ff 00 00` (was `00 28 00`, the
default green 40 seen in captures). This confirms host→tracker forwarding for target 7 without touching the
tracker. RGB = (0,0x28,0) restores the captured default.

**RF power node 7 → max (wire 0x1c)**: body `91 00 c8 07 01 80 00..00 1c 00..00` with `body[23]=0x1c`
(`9100c807018000000000000000000000000000000000001c0000000000000000`), UI level = 28 - wire.

### 4.2 Safe summary for a host implementation

* **Safe, per-node, observable**: `0x41` RGB (also in 0x09 frames), `0x91` RF power (wire 9..28),
  `0x51` merge mode / `0xA1` AHRS mode, calibration `0x11/0x21/0x31/0x61/0x71/0x81`.
* **Use with care**: `0x07 body[11]=0x24` orientation reset (clears the power action byte; needs valid floats).
* **Avoid**: `0x07` shutdown / `0x07 0x23` restart (halts the tracker until a power cycle in v19);
  `0x07/0x27` with `body[3]=0xFF` (global shutdown); `0x13` channel vector (can move the node off the
  dongle's channel — not verified recoverable); `0x27` with target `0xC8` only affects the dongle host
  timeout, do not confuse it with a tracker wake.
