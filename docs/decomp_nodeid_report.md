# Rebocap tracker node-ID reassignment — firmware / app protocol analysis

Date: 2026-12-25
Scope: `decrypted/firm_19.bin` (tracker FW v19), `decrypted/host_firm_10.bin` (RX dongle FW v10),
native core `analysis/bins/rebocap_py.pyd`, live app introspection (`rebocap.exe` V02 Beta03.4.1,
Nuitka-compiled Python 3.8) + offline `.encode()` experiments via `tools/rb_pyinject.py`.
No tracker ID was changed and no node-ID command was sent to the dongle. SlimeVR was not touched.

New helpers added for this analysis:

| file | purpose |
|---|---|
| `analysis/rv_xref.py` | Andes-aware RV32 branch/call xref + labelled disasm for the decrypted firmwares (uses `decomp_riscv.py`) |
| `analysis/payloads/rb_app_29..38_*.py` | offline app introspection / `drive.Msg` encode probing (see §6) |

---

## 0. Direct answer

* **The protocol exists and is implemented in both the dongle (FW v10) and the tracker (FW v19).**
  The command is the `RX_SYNC_CHANGE_FREQ_ADDR_NODE_ID = 3` family (`drive.Msg.MsgSyncFreqNodeId`),
  low nibble `3`, **high nibble `2` → `body[0] = 0x23`**. The dongle handler at
  `host_firm_10:0x4f20/0x4f34` recognises it, updates its own stored host-node ID, and forwards the
  32-byte body; the tracker handler at `firm_19:0x324c → 0x2bac → 0x2f28` writes the new node ID into
  its persistent config record and latches a save flag.
* **However, in the shipped firmware this is an authenticated command.** For `body[0] == 0x23` the
  tracker requires:
  * `body[3]` (target) **== the tracker's current node ID** (no broadcast),
  * `body[10] == 0xAE`, `body[11] == 0xED` or `0xEF`, `body[12] & 0x80 == 0`, `body[13] & 0x80 == 0`,
  * `body[15] == (0x23 + Σ body[2..14]) & 0xFF` **and** a second 8-bit checksum over a 12-byte
    runtime table,
  * `body[16..31]` (16 bytes) must pass a 16-byte verification against a key buffer pointed to by
    `[gp-3284]` (`gp = 0xE0080800`, pointer at `0xE007FB2C`).
* **The app API for it is present but effectively disabled/broken in this build:**
  * `ReadUtil.update_node_id(origin_node_id, ch_new_node_id)` exists (`drive/pri_driver.py` line 588)
    but hits `AssertionError` at line 590 for **every** argument combination (all 0..14 × 0..14 and
    invalid values tested) before doing any work.
  * `MsgSyncFreqNodeId.encode()` (`drive/Msg.py` line ~670) **asserts** (line 676) whenever
    `target_chip_id` is not `None`, i.e. it refuses to build the signed 16-byte tail; with
    `target_chip_id=None` it builds the *unauthenticated* layout (which does not satisfy the
    tracker's `body[10]==0xAE` / signature gate).
  * `SyncChangeNodeAddr.encode()` (`drive/Msg.py` line 592) raises
    `TypeError: a bytes-like object is required, not 'int'` for **every** field-type combination tried
    (192 combinations), i.e. it is dead/broken in this build.
  * No UI page calls `update_node_id` (searched `UiManager`, `HardwarePanel`, `PoseManager`,
    `FirmwareManager`, `TapDetectionManager` method names/locals; only `update_freq` /
    `reset_freq` / `thread_register_and_update` exist, none expose node-ID reassignment).
* **Conclusion:** the 0..14 value in USB frames is the tracker's real RF node number/address, stored
  persistently in the tracker (and mirrored in the dongle), and it *can* be changed over RF in
  principle, but a native SlimeVR implementation would additionally need the 16-byte auth block
  (per-unit key / `send_hardware_sign` handshake, `access_code`). Without that secret, a bare 0x23
  frame is rejected. **Not proven:** what the 16-byte key/verification actually is (AES vs. simple
  compare vs. key derived from OTP) and whether an unauthenticated variant is accepted through a path
  not decoded here. Recommendation in §8.

---

## 1. What the node ID is in FW v19 / FW v10

### 1.1 Tracker v19: 16-byte persistent config record, node ID at +8

The tracker keeps a per-unit 16-byte record in RAM; many pointers load its base from a RAM pointer
slot at `gp-2496` (`gp = 0xE0080800` after reset `0x6c`, so `gp-2496 = 0xE007FE40`). Layout is
initialised in the function around `0xc8d0..0xc930`:

```
0xc8d0: lw a5, 4(s1)                    ; flash-write function pointer
0xc8d2: lbugp s3, gp-2496               ; s3 = record ptr
0xc8d6: li a1, 0x10                     ; len 16
0xc8d8: lbugp a2, gp-2496               ; src = record
0xc8dc: lui a0, 0x8f                    ; a0 = 0x8f000  (persistent storage slot)
0xc8e0: jalr a5                         ; write 16-byte record to persistent slot 0x8f000
0xc8e4: lui a5,0xea3b8 ; addi 0xac      ; 0x0EA3B8AC magic
0xc8e8: lw a4, 0(s3) ; beq a4, a5, skip
0xc8f4: sw a5, 0(s3)                    ; +0  = 0x0EA3B8AC
0xc8f8: lui a5,0x65a37 ; addi 0x68e      ; 0x65A3768E
0xc904: sw a5, 4(s3)                    ; +4  = 0x65A3768E
0xc900: lb a4, 0x7c(s2)                 ; saved/current node id (from another RAM struct)
0xc910: sb a4, 8(s3)                    ; +8  = node id  (byte)
0xc908: lui a5,0x503 ; addi -0x800      ; 0x0502F800
0xc914: sw a5, 9(s3)                    ; +9..+12 = 0x00,0xF8,0x02,0x05
0xc91c: lb a4, 9(s3) ; sb a4, 0xc(s3)   ; +12 copies byte +9
```

So the record is `{u32 magic=0x0EA3B8AC, u32 0x65A3768E, u8 node_id, ...}` and is saved to **0x8F000**
(non-volatile). The same 16-byte record is written to 0x8F000 by wrapper functions at `0x561c`
(callers `0xaf84`, `0xb440`, `0xc918`) and `0x564c` (writes a 12-byte companion record from
`gp-2480` to `0x8E000`; callers `0x56e8`, `0xafdc`, `0xc8cc`, `0xd058`).

**Read in the TX path:** the 0x18/0x09/0x0a packet builder at `0x19dc`:

```
0x1a98: lbugp t1, gp-2496              ; record ptr (scheduler reads node id from +8)
0x1a9c: lbu a1, 8(t1)                  ; a1 = node id
...
0x1d2c: sb a1, 2(a2)                   ; body[2] = node id in 0x18 frame
```

The slot scheduler also derives its TDMA phase from the node id at `0x951c`:

```
0x9518: lbugp s0, gp-2496
0x951c: lbu a4, 8(s0)                  ; node id
0x9524: addi a4,a4,1
0x9526: lui a5,0x88889 ; addi -0x777   ; magic /15
...
0x955a: sub a5, a4, a5                 ; a5 = (node_id + 1) % 15
```

so in the tracker the 0..14 value is not just a label: it selects the tracker's slot phase in the
15-slot TDMA cycle (and hence indirectly its RF schedule/channel). There is **no separate RF
"address" field** for the tracker in the body beyond `body[2]`; the 4-byte RF header prepended by
the dongle carries the target node (`pkt[7]`, see §2.4) and the dongle uses the same 0..14 value.

### 1.2 Dongle v10: host-node record, node ID at +8

`host_firm_10` keeps a host record pointed to by `[gp+0x378]` (gp = dongle's own gp). The node-ID
handler reads/writes `record+8`:

```
0x4f34: lbgp a2, 0x378(gp)
0x4f38: lbu a2, 8(a2)                  ; dongle's stored node id for this host
0x4f3c: bne a2, a3, drop               ; a3 = target (body[3]) must equal it
0x4f40: lb a5, 0xe(a4)                 ; new id = body[14]
0x4f44: li a4, 0xe
0x4f46: andi a3,a5,0xff
0x4f4a: bgeu a4,a3, keep
0x4f4e: li a5, 0xe                     ; clamp >14 to 14
0x4f50: lbgp s0, 0x378(gp)
0x4f54: sb a5, 8(s0)                   ; record+8 = new node id
0x4f58..0x4f60: sw a5, 0x2c(sp); jal -0x2190   ; persistence / bookkeeping call
```

The v9 dongle had the debug string `host node:%d, otp_addr:%x`; the same record exists in v10
(v10 strings removed). So the dongle stores the node id persistently as well and mirrors the change
as soon as it sees a valid-shape host frame with `body[0]=0x23` addressed to that node — **the dongle
does not check the tracker's 16-byte signature**, it trusts the host body.

### 1.3 USB frame ↔ RF packet mapping

The dongle forwards the 32-byte host body padded with a 4-byte RF header; the tracker sees
`pkt[4..35] == body[0..31]`:

| RF pkt | host body | tracker use |
|---|---|---|
| `pkt[4]` | `body[0]` | `(cmd<<4) \| pkg_type`, low nibble = RX_SYNC sub-command, high nibble = sub-op |
| `pkt[7]` | `body[3]` | target node ID (must equal current ID; 0xFF handled as broadcast only for other cmds) |
| `pkt[14]` | `body[10]` | freq[0] / magic `0xAE` for node-ID change |
| `pkt[15]` | `body[11]` | freq[1] / `0xED`/`0xEF` marker for node-ID change |
| `pkt[16]` | `body[12]` | freq[2] |
| `pkt[17]` | `body[13]` | freq[3] |
| `pkt[18]` | `body[14]` | `ch_node_id` → **new node ID** |
| `pkt[19]` | `body[15]` | 8-bit checksum |
| `pkt[20..35]` | `body[16..31]` | 16-byte signature / `target_chip_id` / `aes_part_data` |

This mapping is confirmed by the dongle handler: it reads the new ID from `body[14]`
(`lb a5, 0xe(a4)` at `0x4f40`) and the tracker writes `pkt[18]` (`lb a4, 0x12(s0)` at `0x2f38`).

---

## 2. Host → dongle messages

### 2.1 `drive.Msg.MsgSyncFreqNodeId` — proven wire layout (from live `.encode()`)

Constructor: `MsgSyncFreqNodeId(freq, node_id, msg_id, ch_node_id, freq_offset, cmd,
target_node_id, target_rssi, target_chip_id, pkg_type)` (defaults observed:
`ch_node_id=15`, `target_rssi=None`, `target_chip_id=None`, `pkg_type=3`).
`.encode()` returns the **32-byte body** (the app wraps it as `EA EA <body> AF AF`).

```
body[0]  = (cmd << 4) | pkg_type            # e.g. cmd=2,pkg=3 -> 0x23 ; cmd=4 -> 0x43
body[1]  = 0
body[2]  = node_id                          # 0xC8 = host/full-body
body[3]  = target_node_id                   # 0..14 = target tracker, 0xC8 = OMNI
body[4..5] = msg_id (u16 LE)                # work bit 0x8000 set by caller
body[6..9] = 0
body[10] = freq[0]                          # assert freq[0] == 0
body[11] = freq[1]                          # 0..127 (assert <128)
body[12] = freq[2]                          # 0..127
body[13] = freq[3]                          # assert freq[3] == 0
body[14] = ch_node_id                       # 0..255 (for cmd=2 this is the target/new node ID)
body[15] = (body[0] + sum(body[2..14])) & 0xFF          # checksum (verified by varying every field)
body[16] = 0xAF                             # constant
body[17] = (target_rssi + 110) & 0xFF       # if target_rssi is None -> freq_offset (e.g. 90 -> 0x5A)
body[18..31] = 0
```

Constructor/`encode` assertions measured:

| field | accepted |
|---|---|
| `freq` | 4-element uint8-like array; `freq[0] == 0`, `freq[3] == 0`, `freq[1] ∈ 0..127`, `freq[2] ∈ 0..127` (else line 655/encode asserts) |
| `freq_offset` | integer `69..124` (line 661 assert; NOT written into the body when `target_rssi` is given) |
| `target_rssi` | `-110..127`; `-128` fails encode assert (line 681) |
| `target_chip_id` | **must be `None`**: any non-None value (bytes/np/list, 4/8/16/32 bytes) trips assert at `Msg.py:676` regardless of cmd/pkg/ch/freq_offset |
| other fields | any int (no range check on `ch_node_id`, `node_id`, `target_node_id`, `pkg_type`) |

Example (cmd=4, pkg=3, node_id=200, target=5, msg_id=0x8001, freq=[0,40,80,0], ch=7,
rssi=-40): `4300c805018000000000002850000710af46…00` (32 B).

Example (cmd=2, pkg=3, target=5, msg_id=0x8001, freq=[0,40,80,0], ch=7, rssi=-40):

```
23 00 c8 05 01 80 00 00 00 00 00 28 50 00 07 f0 af 46 00…00
```

This is the frame layout `MsgSyncFreqNodeId` produces for a node-ID change request. Note it does
**not** meet the tracker's `body[10]==0xAE`, `body[11]∈{ED,EF}` or signature requirements (see §3.2);
`MsgSyncFreqNodeId.encode` refuses to add `target_chip_id` so it can only ever build the
unauthenticated variant.

### 2.2 `drive.Msg.SyncChangeNodeAddr`

Constructor varnames: `(pkg_type, cmd, node_id, target_node_id, msg_id, ch_node_id, access_code,
target_chip_id)`. This is clearly the intended authenticated variant (has `access_code` and
`target_chip_id` = 16-byte chip/signature). **`encode()` is broken in this build**: line 592 raises
`TypeError: a bytes-like object is required, not 'int'` for every combination tested (int/bytes4/
bytes16/np4/np16/np32 for `access_code`, None/bytes16/np16/list16 for `target_chip_id`, cmd 0..7,
pkg 3/0x23/0x27/0x21), so its exact byte layout could not be obtained dynamically. Statically its
shape corresponds to the `0x23` packet in §3.2 (`ch_node_id` → new ID at `body[14]`, `access_code` /
`target_chip_id` → 16-byte tail at `body[16..31]`), but this is **inferred, not proven**.

`MsgSyncChipAndManufactor(node_id, msg_id, cmd, target_node_id, dynamic_data, sign_value,
access_code, aes_part_data, pkg_type)` also exists; its `encode` was not exercised successfully.

### 2.3 `ReadUtil` methods (live introspection, offline stubs)

* `update_node_id(self, origin_node_id, ch_new_node_id)` → locals `alive_nodes, msg, failed_status,
  failed_msg, i`; first executable line (590) asserts and fails for all inputs in this build
  (all 0..14 pairs, invalid values, stop_run on/off, dummy workers, live instance) — feature gate or
  dependency on a state we could not satisfy. It never reached any `Msg*` constructor or send call.
* `update_freq_offset(self, freq_offset, target_node)` → constructs
  `MsgSyncFreqNodeId(freq=np.array([0,40,80,0],uint8), node_id=200, target_node_id=target_node,
  msg_id=1, freq_offset=freq_offset, cmd=4)` (cmd=4, default pkg=3 → `body[0]=0x43`). Note: the v10
  dongle table below **drops** `0x43`; only `0x13` and `0x23` are handled for low nibble 3.
* `update_freq(self, freq, alive_nodes)` → calls the same constructor with `freq` passed straight
  through (must be the 4-byte uint8 array); `update_host_freq(self, freq)` similarly with
  `node_id=200, target_node_id=200`.
* `send_hardware_sign(self, alive_nodes, with_manufactor)` → locals include `id_key_np8, chip,
  chip_id, id_32_key, rand_data, id_data_np8, aes_data, ae, sign, sign_bytes, access_code` — this is
  the challenge/AES-sign handshake that presumably yields the per-unit `access_code`/tail needed
  for the 16-byte block; exact algorithm not decoded.

### 2.4 `host_firm_10` host-frame dispatcher for `RX_SYNC_CHANGE_FREQ_ADDR_NODE_ID`

`0x4dd8`: `body[0]` low nibble dispatch; low nibble 3 → `0x4f20`:

```
0x4f20: andi a2, a2, 0xf0
0x4f24: beqc a2, 0x10, 0x5178        ; high nibble 1 -> freq/addr change
0x4f28: ...
0x4f2c: beqc a2, 0x20, 0x4f34        ; high nibble 2 -> node ID change
0x4f30: j drop                       ; everything else (incl. 0x43) dropped
```

* `0x13` (`0x5178`): requires `body[10]==body[13]` (freq[0]==freq[3]), copies `body[10..13]` (clamped
  to 0x7f if bit7 set) into the host record `+9..+0xC`, then calls the persist routine.
* `0x23` (`0x4f34`): target `body[3]` must equal the dongle's stored host node id (record+8);
  `new = min(body[14], 14)`; writes `record+8`; calls `0x4f60` (jal −0x2190 = persist/bookkeeping).
  The dongle does not inspect `body[10..13]`, checksum `body[15]` or `body[16..31]` — it trusts
  the host.

---

## 3. Tracker v19 RF handler for the node-ID change

### 3.1 Top-level RF receive dispatch (function around `0x28c0`)

```
0x28e0: lbugp s5, gp-2496           ; config record ptr
0x28e4: lbu s7, 7(s0)               ; pkt[7]  = target node
0x28e8: lbu s8, 8(s5)               ; s8      = current node id
0x28ec: lbu s4, 4(s0)               ; pkt[4]  = body[0] = (cmd<<4)|pkg_type
0x28f0: beq s7, s8, 0x2b64          ; target == me -> jump to per-target dispatch
...    target != me: broadcast/misc path
0x2b64: beqc s4, 0x51, 0x2c00       ; freq/channel command family
0x2b68: li a0, 1
0x2b6c: bnec s4, 0x23, 0x2b74
0x2b70: j 0x324c                    ; *** 0x23 -> node-ID change handler ***
```

### 3.2 `0x23` handler

`0x324c..0x32d0` (checksum + envelope + signature):

```
0x324c: li a5, 0xe
0x324e: bltu a5, s7, drop           ; target must be 0..14
0x3252: lbu a4, 0x12(s0)            ; body[14] = new node id
0x3256: bltu a5, a4, drop           ; must be <= 14
0x325a: addi s6, s0, 0x13           ; end = pkt+19 = body+15
0x3264: li a5, 0x23
        loop a3 = s0+6 .. s6-1:     ; sum pkt[6..18] = body[2..14]
0x326e:   add a5, a5, byte[a3]; and 0xff
0x3278: lbu a3, 0x13(s0)            ; body[15]
0x3280: bne a3, a5, reject          ; CHECK 1: body[15] == (0x23 + sum(body[2..14])) & 0xff
0x3284: lbu a3, 0xe(s0)             ; body[10]
0x3288: li a5, 0xae
0x328c: bne a3, a5, alt_path        ; must be 0xAE (otherwise CRC16 alternative, also ends in 0xAE check)
0x3290: lbu a5, 0xf(s0)             ; body[11]
0x3294: li a3, 0xed
0x3298: beq a5, a3, ok_ed
0x329c: li a3, 0xef
0x32a0: bne a5, a3, reject          ; body[11] must be 0xED or 0xEF
0x32a4: lb a5, 0x10(s0)             ; body[12]
0x32a8: bltz a5, reject             ; bit7 clear
0x32ac: lb a5, 0x11(s0)             ; body[13]
0x32b0: bltz a5, reject             ; bit7 clear
0x32b4: li a2, 0x10                 ; len 16
0x32b6: lbugp a1, gp-3284           ; key buffer pointer (RAM[0xE007FB2C])
0x32ba: addi a0, s0, 0x14           ; body[16..31]
0x32c0: auipc ra, 0x20002
0x32c4: jalr ra, ra, 0x6a0          ; 16-byte verification (returns 0 on match)
0x32cc: beqz a0, 0x2bac             ; pass -> common checksum2 + dispatch
```

`0x2bac..0x2bd8` (second checksum and high-nibble dispatch):

```
0x2bac: a5 = s4 (0x23)
0x2ba4: a4 = *(gp+0x386)            ; pointer at RAM[0xE0080B86]
        loop a4..(gp+0x392):        ; 12 bytes
          a5 = (a5 + byte[a4]) & 0xff
0x2bc0: lbu a4, 0x13(s0)            ; body[15]
0x2bc4: bne a4, a5, reject          ; CHECK 2: body[15] == (0x23 + sum12(table)) & 0xff
0x2bcc: andi s4, s4, 0xf0
0x2bd0: bnec s4, 0x10, 8
0x2bd4: j 0x2f6c                    ; high nibble 1
0x2bd8: beqc s4, 0x20, 0x2f28       ; high nibble 2 -> apply node ID
```

`0x2f28..0x2f6a` (apply + persist flag):

```
0x2f28: bne s7, s8, reject          ; target == current node id
0x2f2c: lbu a4, 0xe(s0)             ; body[10]
0x2f30: li a5, 0xae
0x2f34: beq a4, a5, 0x2f6c          ; (alternate path if != 0xae)
0x2f38: lb a4, 0x12(s0)             ; new id = body[14]
0x2f3c: li a3, 0xe
0x2f3e: andi a5, a4, 0xff
0x2f42: bgeu a3, a5, keep
0x2f46: li a4, 0xe                  ; clamp > 14 to 14
0x2f48: li a5, 0xe
0x2f4c: li a3, 0xf
0x2f4e: addi a5, a5, 1
0x2f50: remu a5, a5, a3             ; (new_id + 1) % 15
0x2f54: sb a4, 8(s5)                ; *** record+8 = new node id ***
0x2f58: (Andes gp store)            ; companion update
0x2f5c: lbugp ra, gp-3730
0x2f60: li a5, 1
0x2f62: sbgp a5, gp-1824            ; latched "config dirty / needs save" flag
0x2f66: sw s1, 0(s3)                ; ack/status
```

Persistence: the dirty flag at `gp-1824` (and the main loop) drives the record-save path at
`0xc8d0` that writes the 16-byte record to **0x8F000** (see §1.1), so the new ID survives power
cycles. The exact scheduling of that save (immediately vs. next main-loop pass) was not timed, but
the save is unconditional in the periodic config routine.

### 3.3 What is still unproven in the tracker path

* The 16-byte verification called at `0x32c4` (and the alternate CRC16 path at `0x2c10`/`0x2d20`)
  was not reversed: its inputs are `(body[16..31], *[gp-3284], 16)` and it returns 0 on success.
  It behaves like a 16-byte compare/AES check against a per-unit key buffer; the key buffer address
  is at `RAM[0xE007FB2C]` (`gp-3284`) and is loaded/populated at runtime (no static pointer constant
  in `firm_19.bin`; it is likely OTP/handshake-derived). The 12-byte table at `*(gp+0x386)` was
  likewise not recovered statically (pointer at `RAM[0xE0080B86]`, only one load site `0x2ba4`).
* The alternate `body[10] != 0xAE` branch (`0x2c10` → CRC16-CCITT over the packet → `0x2d20`) still
  reaches a `body[10]==0xAE` + 16-byte verification check before `0x2bac`, so it does not appear to be
  an unauthenticated shortcut, but not every sub-branch was proven dead.
* Whether `body[11]` `0xED` vs `0xEF` selects different sub-operations (e.g. change node-ID only vs.
  node-ID + freq) was not determined.

---

## 4. Constraints

| question | finding | evidence |
|---|---|---|
| valid new IDs | 0..14; **>14 is clamped to 14**, not rejected; negative (bit7 set) becomes 14 as unsigned >14; no equality/collision check | tracker `0x2f38..0x2f54`; dongle `0x4f40..0x4f54` |
| node 0 special? | no special-casing in the RF handler or builder (it is just the Waist slot; slot phase `(id+1)%15`). Node 0 is not a coordinator. | `0x1a9c`, `0x951c` |
| collisions | possible; two trackers with the same ID get the same TDMA phase/slot and the same target address, so they will collide on RF and the dongle/native core will mix them (`body[2]` is the only demux key) | `0x951c`, native `0x150c50` |
| broadcast? | **no**: `pkt[7]` must equal the tracker's current node id (`0x2f28` and the `0x28f0` target match). `0xC8`/OMNI is not accepted for a tracker node-ID change. Dongle likewise requires `body[3] == its stored host node id`. | `0x28f0`, `0x2f28`, `0x4f3c` |
| special tracker state? | no button/time-window/registration gate was found in the RF handler; the tracker must be awake and receiving (the command is unicast and unacknowledged in the paths decoded). It is a normal RF command handled in the same receiver dispatch as calibration/commands. | `0x28c0` dispatch |
| auth | **requires the 16-byte block** matching `*[gp-3284]` (`body[10]=0xAE`, `body[11]=0xED/0xEF`, `body[12..13]` bit7=0, both checksums) | `0x324c..0x32cc` |
| persistence | tracker writes the 16-byte record to non-volatile slot **0x8F000** (magic `0x0EA3B8AC`, node ID at `+8`); persists across power cycle. Dongle also persists its host record (`[gp+0x378]+8`) on receiving `0x23`. | `0xc8d0..0xc930`, `0x561c`/`0x564c`, `0x4f50..0x4f60` |
| frequency/channel coupling | node ID determines the TDMA slot phase `(id+1)%15`; the 4-byte freq/addr vector is a separate field (`body[10..13]`, `ch_node_id` at `body[14]`), changed by the `0x13`/`0x53`-style packets, not by the node-ID command itself. `MsgSyncFreqNodeId` bundles both fields in one layout because the same container is used for both sub-commands. Whether a frequency re-sync is required after an ID change was not observed. | `0x951c..0x955a`, `0x2bcc..0x2bd8`, `0x5178` |
| dongle afterwards | dongle already updates `record+8`; whether the app/native core then needs `0x20 activate_node` on the new ID to re-register was not tested. Native core keys its `State` map purely by `body[2]` (native report §1), so a new ID would appear as a new node (`node id add suc`). | `0x4f34..0x4f60`, native `0x150c50` |

---

## 5. App UI flow

No user-facing flow for physical node-ID change was found. Searched live classes:

* `views.hardware_panel.HardwarePanel`: only `origin_node_names`/`node_names`, `get_node_name`,
  `register_change_show_id`, `_update_value`, `on_list_item_click` (no node-ID change).
* `manager.ui_manager.UiManager`: `update_freq`, `update_freq_exec`, `update_freq_change_button`,
  `reset_freq`, `check_freq_times`, `handle_freq_offset`, `thread_register_and_update`,
  `update_sync_sensor_control_widget_en`; `UIUpdate`: `handle_freq_offset`, `save/load_freq_offset`.
  None named for node ID / address / rebind / swap.
* `manager.poseManager` / `firmware_manager` / `tap_detection_manager`: nothing.
* `drive.pri_driver.ReadUtil.update_node_id` is the only API entry point; it is not bound to any UI
  method found and, as shipped, fails its own first-line assert.
* The app-level "replace node" feature (`node_replace_config`, `rebocap_update_replace_nodes`) only
  changes the logical body-part mapping in native/pose code (see `NODE_ID_MAPPING.md`), not the
  tracker's RF ID. The official docs also state the 6-tracker IDs are factory-fixed and only the
  15-tracker set allows remapping nodes 11–14.

---

## 6. Helper payloads created (offline app probing)

`analysis/payloads/rb_app_29_nodeid.py`, `rb_app_30_nodeid_probe.py`, `rb_app_31_nodeid_calls.py`,
`rb_app_32_nodeid_update.py`, `rb_app_33_nodeid_brute.py`, `rb_app_34_nodeid_brute.py`,
`rb_app_35_nodeid_sweep.py`, `rb_app_36_funcobj.py`, `rb_app_37_dumpcode.py`,
`rb_app_38_msgprobe.py` — introspection/encode probing only; none wrote to USB. Temporary probes
were also placed in `%TEMP%`. All Rebocap processes started during this work were closed afterwards.

---

## 7. Practical recommendation for SlimeVR

**Do not ship a node-ID rewrite feature based on the unauthenticated `MsgSyncFreqNodeId` layout.**
Reasons:
1. The tracker rejects `body[0]=0x23` unless `body[10]=0xAE`, `body[11]=0xED/0xEF`, both checksums
   match, and the 16-byte signature matches a runtime per-unit key. That key is exactly what the
   app's `send_hardware_sign` / `access_code` / `target_chip_id` path is for, and it was not
   recovered here.
2. The app's own `update_node_id` and `SyncChangeNodeAddr.encode` are gated/broken in this build and
   the UI has no entry point — strong evidence this is a factory/servicing path, not a supported
   user feature.
3. A wrong frame cannot corrupt other nodes because target must be unicast and the checksum/auth
   gates reject it, but the protocol has no in-band confirmation and the ID is persistent (flash
   record) and used for TDMA slot phase, so a partially accepted change would leave a tracker on a
   colliding slot until reverted by the same command.

If the goal is simply to reassign a tracker to a different body part in SlimeVR, use the existing
logical remap (native `rebocap_update_replace_nodes` / the bridge's node→body-part map). That needs
no RF command and is fully reversible.

### 7.1 Frame formula (for reference / a controlled experiment only)

If the 16-byte signature block (`SIG`, 16 bytes) is ever obtained (e.g. from a valid
`SyncChangeNodeAddr` produced by a working app build or from `send_hardware_sign`), the candidate
host frame is:

```
EA EA | body[32] | AF AF    (sent to EP 0x05, 36 bytes)

body[0]      = 0x23                     # cmd=2 (node ID change), pkg_type=3
body[1]      = 0x00
body[2]      = 0xC8                     # host / FULL_BODY_HOST_NODEID
body[3]      = OLD_ID                   # 0..14, must equal tracker + dongle stored ID
body[4..5]   = msg_id LE (0x8000 bit set; any unique seq)
body[6..9]   = 00 00 00 00
body[10]     = 0xAE
body[11]     = 0xED (or 0xEF)           # alternate sub-op not distinguished statically
body[12]     = 0x00..0x7F               # bit7 must be 0
body[13]     = 0x00..0x7F               # bit7 must be 0
body[14]     = NEW_ID                   # 0..14; >14 silently clamps to 14 (avoid)
body[15]     = (0x23 + sum(body[2..14])) & 0xFF   # must ALSO equal (0x23 + sum12(table)) & 0xFF
body[16..31] = SIG[16]
```

Note the hard part: `body[10..13]` are not free — the tracker's second checksum requires
`sum(body[2..13]) ≡ sum12(runtime 12-byte table) (mod 256)`; in the unauthenticated
`MsgSyncFreqNodeId` layout these bytes came from `freq[0..3]` and `ch_node_id`, which is how the app
would have satisfied that constraint. Without the table contents, even with `SIG` the frame may fail
CHECK 2.

### 7.2 Safe test plan (only if you decide to experiment, with a spare tracker)

1. Use a **spare** tracker on a free logical slot (e.g. 14), never a currently used 0..4/7.
2. Record its current ID from `0x18/0x09` frames (`body[2]`), chip id (`0x09 body[0x0b..0x1a]`), and
   the dongle's mapping.
3. Stop Rebocap and any other dongle user (the bridge holds the device exclusively).
4. Send one candidate frame with `OLD_ID`→`NEW_ID` (free slot), then wait ~5 s and watch the `0x18`
   stream for the tracker's chip id on `NEW_ID` (or `OLD_ID` if still there).
5. If it moved, immediately send the reverse `NEW_ID`→`OLD_ID` frame and confirm the chip id returns
   to `OLD_ID`; power-cycle the tracker and re-check that it still reports `OLD_ID`.
6. If the tracker disappears from both IDs, it likely changed to a clamped/other value: scan all
   0..14 frames for its chip id, then send a revert frame addressed to the ID where it appears.
7. Keep the slot map / `vrconfig.yml` knownDevices in sync; a changed ID appears as a new node and
   needs re-acceptance or a `knownDevices` entry.

Do **not** send `0x23` with broadcast targets (0xC8/0xFF), `NEW_ID > 14`, or to a node that is in
active use until the reverse path has been verified on the spare.
