# Rebocap node-ID auth: is the 16-byte node-ID-change "signature" obtainable / bypassable?

Date: 2026-12-25
Scope (static only, nothing sent to the dongle, Rebocap / SlimeVR not touched):
`decrypted/firm_19.bin` (tracker FW v19), cross-checks `firm_18.bin`, `firm_16.bin`, `firm_15.bin`,
`decrypted/host_firm_10.bin` (dongle FW v10) / `host_firm_9.bin`, native `analysis/bins/rebocap_py.pyd`,
app constants in `C:\Program Files (x86)\Rebocap\rebocap.exe` (Nuitka constant blob), live captures in `analysis/`.
Builds on `analysis/decomp_nodeid_report.md` (cited as **[NID]**) and `analysis/decomp_firmware_report.md` (**[FW]**).

---

## 0. Direct answer (TL;DR)

1. **The "per-unit key" at `[gp-3284]` is not a secret: it is the tracker's 16-byte chip ID, and the
   tracker broadcasts it verbatim in every `0x09`/`0x19` status frame at `body[0x0b..0x1a]`.** The node-ID
   verify call and the status-frame builder load the *same pointer* (`gp-3284`, i.e. the word at
   `0xE007FB2C`). Captures show the 16 bytes are stable per node and visible from the dongle's USB IN
   endpoint.
2. **The verification at `firm_19:0x32c4` is `verify(body+0x14, *[gp-3284], 16)` which returns
   `!=0` on match** (caller does `beqz -> continue-as-nonmatch`; the twin call at `0x3238` does
   `bnez a0 -> apply node id`). The callee is at `0x20005960` in the `0x2000xxxx` region, which is **not
   part of the decrypted image** (it also moves between FW versions: `0x200057B4` in f16, `0x20005954` in
   f18, `0x20005960` in f19), so its body could not be read. Its 3-argument shape `(buf, key, len)` and
   boolean return make it a 16-byte equality compare (memcmp); the app's own field name for the same
   16 bytes is `target_chip_id` (`SyncChangeNodeAddr`). **A plain compare is strongly indicated but not
   proven byte-for-byte** (see §6 for the remaining unknowns and the experiment).
3. **A second checksum over a 12-byte runtime table (`*(gp+0x386)` .. `gp+0x392`) DOES apply to the
   successful `0x23` path** — but only after the verify succeeds. Corrected control flow (see §2.1):
   `0x32cc` on *mismatch* falls into `0x2bac` (which re-runs CHECK 1 with the packet registers and then
   rejects at `0x2bc8`, no state change); on *match* the code takes `0x32d0 -> 0x2b74 -> 0x2904 -> 0x2b04
   -> 0x2ba4`, loads the real 12-byte table and requires `body[15] == (0x23 + sum12(table)) & 0xFF`, i.e.
   `sum(body[2..14]) ≡ sum12(table) (mod 256)`. The table contents are a runtime 8-bit unknown
   (not recovered statically), but `body[6..9]` and `body[12..13]` are free bytes not inspected by the
   tracker, so the constraint is one unknown byte that can be learned from a valid `0x13`/`0x53` freq
   frame (`body[15]-0x13`) or swept blindly over 256 frames varying one free byte (§3, §6).
4. **The dongle additionally requires `body[3] == dongle-host-node-id` (record+8, factory default
   `0xC8`) for `0x23`**, while the tracker requires `body[3] == its own node id (0..14)` and rejects
   anything else. A single `0x23` frame cannot satisfy both when the dongle host node is `0xC8`.
   The dongle's record+8 is its own host-source id, **not** a tracker remap, so the dongle cannot be
   used to alias/re-address a tracker; changing it only changes the dongle's own stamped id and (like
   the tracker) persists it. There is, however, an obvious two-step workaround: first send a `0x23`
   with `body[3]=0xC8, body[14]=OLD_ID` (dongle accepts, sets its host node to `OLD_ID`, forwards to
   RF where no tracker accepts target `0xC8`), then send the real `0x23` with `body[3]=OLD_ID`.
5. **Verdict: feasible to implement natively with high confidence, but only to be tested on a spare
   tracker, and one 8-bit CHECK-2 constant has to be learned/swept.** The signed block is the target
   tracker's chip ID copied from its `0x09` frame:
   `body[16..31] = chip_id[16]`, `body[10]=0xAE`, `body[11]=0xEF`, `body[12]=body[13]=0`, `body[14]=NEW_ID`,
   `body[15]=(0x23+sum(body[2..14]))&0xFF`, and `sum(body[2..14]) ≡ sum12(table) (mod 256)` for the 12-byte
   table at `*(gp+0x386)`. The `0xEF` variant avoids the CRC16 (`0xED` needs `body[12..13]=CRC16`).
   `body[4..9]` are free (only the sign bit of `body[4..5]` is inspected at `0x2b74`), so one of them can be
   swept 0..255 to satisfy CHECK 2 without knowing the table; a failed CHECK 2 is silently acked without
   any state change. No alternate command in f19 writes `record+8` (only `0x2f54` and boot init), so
   there is no simpler unauth write path in the `0x23` handler itself.
6. **What is still uncertain:** whether `0x20005960` is literally `memcmp16` or a keyed transform
   (e.g. AES/CMAC) that also takes only `(data, key, 16)`. The chip-ID-broadcast design and the app's
   `target_chip_id` field strongly favour plain equality. One spare-tracker capture test settles it (§6).

---

## 1. What lives at `[gp-3284]` and where it comes from

### 1.1 gp base

Reset code at `0x6c`: `auipc gp,0xe0080 ; addi gp,gp,0x794` -> **`gp = 0xE0080800`** (with code linked at
address 0, as established in [FW] §1). Note `decomp_riscv.py`'s `GP_BASE` comment says `0xE0080794`, that is
off by the `0x6c`; all `gp+N` annotations in the `.lst` are offsets, so:

| slot | address | meaning |
|---|---|---|
| `gp-3284` | `0xE007FB2C` | pointer to the 16-byte chip-ID buffer (the "key") |
| `gp+0x386` | `0xE0080B86` | pointer slot used by the 12-byte table checksum (end `gp+0x392 = 0xE0080B92`) |
| `gp-2496` | `0xE007FE40` | pointer to the 16-byte persistent config record (`+8` = node id) |
| `gp-2480` | `0xE007FE50` | pointer to the 12-byte companion record (saved at `0x8E000`) |

### 1.2 It is the same buffer that is broadcast in status frames

`firm_19` status-frame builder (type nibble 9, `0x1f4a..0x20a2`, cf. [FW] §2.6):

```
1f4e: lh   a2, 0(a5)          ; type = 9 (0x09/0x19/0xE9/0xF9)
...
1fc8: lbugp a2, gp+-3284      ; a2 = *[gp-3284]  (the key buffer pointer)
1fcc: lhu  a7, 0(a2)
1fe0: sh   a7, 0xb(a5)        ; body[0x0b..0x0c]
1fd8: lhu  t1, 2(a2)
1fec: sh   t1, 0xd(a5)        ; +0x0d
1fe8: lhu  a7, 4(a2)  -> sh a7, 0xf(a5)
1ff0: lhu  t1, 6(a2)  -> sh t1, 0x11(a5)
1ffa: lhu  a7, 8(a2)  -> sh a7, 0x13(a5)
200a: lhu  a0, 0xa(a2) -> sh a0, 0x15(a5)
200e: lhu  t1, 0xc(a2) -> sh t1, 0x17(a5)
201a: lhu  a7, 0xe(a2) -> sh a7, 0x19(a5)
```

i.e. **`body[0x0b..0x1a] = key[0..15]`**, eight halfwords, no transformation, no condition.
Other uses of the same pointer:

| RVA | use |
|---|---|
| `0x32b6`, `0x3230`, `0x2d38` | `a1 = *[gp-3284]` passed as `key` to the 16-byte verify |
| `0x1ec8..0x1f18` | XORs 12 halfwords of the obfuscated `0x?e` IMU frame with 12 halfwords of the buffer (and `body[0x1e..0x1f]`) |
| `0x1ec8..0x1ed4` | compares `key[0x0d]` with a gp byte (gate for the XOR variant) |
| `0xa5d8..0xa5e8` | uses `key[0x0f]` as a reload value (`0x258 - key[15]`) in a timer |
| `0xba78..0xbb04`, `0xbd7c..0xbdd0` | BLE-stack code: **adds the 32-bit constant vector `{0x3AE2C671, 0x3AE2CA59, 0x3AE2CE41, 0x3AE2D229}` word-wise to the 4 words of the buffer**, copies the 16 bytes to stack, writes bytes 6..11 into a BLE struct, calls a BLE helper. This shows the buffer is also a 128-bit BLE key/identity blob. |

So the "per-unit key" is a 16-byte identity blob used by (a) the BLE stack, (b) the `0x?e` frame XOR pad,
(c) the status frame as the "chip id", and (d) the node-ID change as the auth token.

### 1.3 What the 16 bytes actually look like (from captures)

From `analysis/dongle_capture_fw10.bin` (36-byte USB frames, `AE AE | body | FA FA`), the most common
`body[0x0b..0x1a]` of `0x09`/`0x19` frames per node (210-211 occurrences each, only value ever seen):

| node | chip_id = `body[0x0b..0x1a]` |
|---|---|
| 0 | `42 50 30 4a 33 34 32 03 00 60 83 1c 56 06 00 78`  ("BP0J342…") |
| 1 | `42 50 30 4a 33 33 34 0a 00 e2 29 19 56 06 00 78`  ("BP0J334…") |
| 2 | `42 50 30 4a 33 33 34 0a 00 9f 2c 19 56 06 00 78` |
| 3 | `42 50 30 4a 33 33 34 09 00 cd 70 19 56 06 00 78` |
| 4 | `42 50 30 4a 33 33 34 0a 00 44 56 19 56 06 00 78` |
| 7 | `42 50 30 4a 33 33 34 09 00 57 6d 19 56 06 00 78` |

Structure: `"BP0J"` + 3-digit hub/session suffix + 1 byte (`0x03/0x09/0x0a`) + `0x00` + **2 per-node bytes**
(`60 83`, `e2 29`, `9f 2c`, `cd 70`, `44 56`, `57 6d`) + `19 56`/`1c 56` + `06 00 78`. Values are identical in
the `dongle_capture_6nodes.bin` / `live_rest` captures and stable across dongle fw9/fw10. The native core
calls these 16 bytes `chip_id` and uses them as the XOR pad for `0x18` frames
(`analysis/decomp_native_report.md` §"chip_id"), and the app reads them via `get_chip_id`. The `0x09` frame
is the *only* frame the app/native uses to learn a node's chip id, and it is produced by the tracker itself
(the dongle is a pass-through, `body[0x1b..0x1f]=00 28 00 06 75` are the tracker's own `gp-2480`/gp bytes).

**How is the buffer generated/stored?** Not statically resolved in the dumped image:
* the pointer slot `0xE007FB2C` is never written by any gp-relative store in `firm_19`; there is no literal
  `0xE007FB2C` in the image either. It must be set by the `0x2000xxxx` library/ROM (the BLE stack that also
  consumes it at `0xba78`) or via a bulk init copy outside what we decoded.
* `0x58a8..0x5a5a` is an OTP/efuse reader (`s0 = *[gp-3268]` driver struct with read/write callbacks;
  reads OTP field indices `0x12, 0x18, 0x10, 0x11, 8, 7, 9, 0xa, 0xb, 0xc`) — it is not directly this pointer.
* Because the value is a stable ID that is *broadcast*, whether it comes from OTP, flash, or a dongle-provided
  session tag does not matter for the auth question: it is observable.

---

## 2. The `0x23` handler in `firm_19` (corrected control flow)

Entry: RF receive function's per-target dispatch (function starting around `0x27c4`, packet in `s0`,
`pkt[4..35] == body[0..31]`):

```
2b64: beqc  s4, 0x51, 0x2c00          ; s4 = pkt[4] = body[0]
2b68: addi  a0, zero, 1
2b6c: bnec  s4, 0x23, 0x2b74          ; not 0x23 -> generic commands
2b70: j     0x324c                    ; *** 0x23 -> node-id handler ***
```

### 2.1 The handler `0x324c..0x32d0`

```
324c: li    a5, 0xe
324e: bltu  a5, s7, 0x2ba0            ; s7 = pkt[7] = body[3] = target ; must be 0..14 (else a0=0 path)
3252: lbu   a4, 0x12(s0)              ; body[14] = new node id
3256: bltu  a5, a4, 0x2ba0            ; must be <= 14
325a: addi  a4, s0, 6                 ; a4 = pkt+6 = body[2]
325e: mv    a3, a4
3260: addi  s6, s0, 0x13              ; s6 = pkt+0x13 = body[15]
3264: li    a5, 0x23
3268: lb    a2, 0(a3)
326c: addi  a3, 1
326e: add   a5, a5, a2
3270: andi  a5, a5, 0xff
3274: bne   s6, a3, 0x3268
      ; a5 = (0x23 + sum(body[2..14])) & 0xff        <-- CHECK 1
3278: lbu   a3, 0x13(s0)              ; body[15]
327c: mv    a0, zero
3280: bne   a3, a5, 0x2bac            ; CHECK 1 fail -> reject path (a0=0)
3284: lbu   a3, 0xe(s0)               ; body[10]
3288: li    a5, 0xae
328c: bne   a3, a5, 0x2c10            ; AE required on this path, else CRC16 alternate (2c10)
3290: lbu   a5, 0xf(s0)               ; body[11]
3294: li    a3, 0xed
3298: beq   a5, a3, 0x3300            ; ED -> CRC16 into body[12..13], then verify
329c: li    a3, 0xef
32a0: bne   a5, a3, 0x2bac            ; (reject via a0=0)
32a4: lb    a5, 0x10(s0)              ; body[12]
32a8: bltz  a5, 0x2bac                ; bit7 must be 0
32ac: lb    a5, 0x11(s0)              ; body[13]
32b0: bltz  a5, 0x2bac                ; bit7 must be 0
32b4: li    a2, 0x10                  ; len = 16
32b6: lbugp a1, gp+-3284              ; a1 = *[0xE007FB2C] = 16-byte chip id
32ba: addi  a0, s0, 0x14              ; a0 = body[16..31]
32be: c.swsp a4, 0xc(sp)              ; (save a4 = body[2] ptr)
32c0: auipc ra, 0x20002
32c4: jalr  ra, ra, 0x6a0             ; *** call 0x20005960(buf=body+16, key=chip_id, 16) ***
32c8: lw    a4, 0xc(sp)               ; a4 = body[2] ptr again
32cc: beqz  a0, 0x2bac                ; return 0 (mismatch) -> 0x2bac: re-runs CHECK 1, then rejects at 0x2bc8
32d0: j     0x2b74                    ; return != 0 (MATCH) -> 0x2b74 -> 0x2904 -> 0x2b04 -> 0x2ba4 (real CHECK 2)
```

The post-verify path (match only):

```
2b74: lhu   a5, 8(s0)                 ; pkt[8..9] = body[4..5]; no accept/reject here
2b78: bfos  a4, a5, 15, 0             ; sext.h
2b7c: bgez  a4, 0x2904                ; if msg_id bit15 clear -> 0x2904
2b80: swgp  a5, gp+-1636              ; else stash msg_id, then
2b84: j     0x2904
2904: andi  a5, s4, 0xf               ; s4 = body[0] = 0x23 -> a5 = 3
2908: bnez  a5, 0x2b00                ; taken
2b00: beqc  a5, 1, 0x2d50
2b04: beqc  a5, 3, 0x2ba4             ; *** body[0]&0xf == 3 -> real CHECK 2 ***
...
2ba4: lbgp  a4, 0x386(gp)             ; a4 = *(gp+0x386)      <-- 12-byte runtime table pointer
2ba8: addigp s6, gp, 0x392            ; s6 = gp+0x392         <-- table end
2bac: add   a5, zero, s4              ; a5 = body[0] (0x23)
2bb0: lb    a3, 0(a4)
2bb4: addi  a4, 1
2bb6: add   a5, a3
2bb8: andi  a5, a5, 0xff
2bbc: bne   s6, a4, 0x2bb0
2bc0: lbu   a4, 0x13(s0)              ; body[15]
2bc4: bne   a4, a5, 0x2954            ; CHECK 2 fail -> epilogue (ack, no state change)
2bc8: beqz  a0, 0x2954                ; (also the mismatch entry point lands here with a0=0)
2bcc: andi  s4, s4, 0xf0
2bd0: bnec  s4, 0x10, 0x2bd8
2bd4: j     0x2f6c                    ; high nibble 1 (0x13/0x53 freq) path
2bd8: beqc  s4, 0x20, 0x2f28          ; high nibble 2 -> node id apply
```

Subtlety: the **mismatch** branch (`0x32cc -> 0x2bac`) skips the `0x2ba4/0x2ba8` loads. There `a4 = pkt+6`
and `s6 = pkt+0x13` are leftover from CHECK 1 (set at `0x325a/0x3260`, preserved across the verify call by
the spill at `0x32be` / reload at `0x32c8`), so the loop simply recomputes CHECK 1; then `0x2bc8 beqz a0`
is taken (a0 = 0) and goes to the epilogue `0x2954` — **a mismatch is silently dropped/acked with no
state change**. The **match** branch is the one that runs the real 12-byte table check at `0x2ba4`.
So for a valid `0x23` frame the checksum must satisfy **both** `body[15]=0x23+sum(body[2..14])` and
`body[15]=0x23+sum12(*(gp+0x386) .. gp+0x392)`, i.e. `sum(body[2..14]) ≡ sum12(table) (mod 256)`.
The same table check is used by the `0x13`/`0x53` frequency commands (they reach `0x2ba4` from `0x321a`).

### 2.2 The apply block `0x2f28..0x2f6a` (and the second verify `0x322c..0x3248`)

```
2f28: bne   s7, s8, 0x2954            ; target == current node id (s8 = *[gp-2496]+8)
2f2c: lbu   a4, 0xe(s0)               ; body[10]
2f30: li    a5, 0xae
2f34: beq   a4, a5, 0x322c            ; AE -> verify again before applying
2f38: lb    a4, 0x12(s0)              ; new id = body[14]
2f3c: li    a3, 0xe
2f3e: andi  a5, a4, 0xff
2f42: bgeu  a3, a5, 0x2f4c            ; <=14 keep
2f46: li    a4, 0xe                   ; else clamp to 14
2f4c: li    a3, 0xf
2f4e: addi  a5, a5, 1
2f50: remu  a5, a5, a3                ; (new+1)%15 -> TDMA phase
2f54: sb    a4, 8(s5)                 ; *** *[gp-2496]+8 = new node id ***
2f58: (sbgp / companion store)
2f5c: lbugp ra, gp+-3730
2f60: li    a5, 1
2f62: sbgp  a5, gp+-1824              ; config-dirty flag
2f66: sw    s1, 0(s3)                 ; ack
2f6a: j     0x2958

322c: li    a2, 0x10
3230: lbugp a1, gp+-3284
3234: addi  a0, s0, 0x14
3238: auipc ra, 0x20002
323c: jalr  ra, ra, 0x728             ; same callee 0x20005960
3240: bnez  a0, 0x2f38                ; nonzero == match -> apply
3244: sw    s1, 0(s3)
3248: j     0x2958                    ; else ack-without-change
```

So the full accepted sequence for `0x23` is:
target/new-id range check → CHECK 1 → `body[10]=0xAE` → `body[11]=0xED` (CRC16) or `0xEF` →
`body[12..13]` bit7 clear → `verify(body[16..31], chip_id, 16)` **nonzero** → `0x32d0 -> 0x2b74 -> 0x2904
-> 0x2b00 -> 0x2ba4` → **CHECK 2 over the real 12-byte table** (`sum(body[2..14]) == sum12(table)`) →
high nibble `0x20` → `0x2f28` target==me → `body[10]==0xAE` → **verify again** nonzero → apply
`new = (body[14] <= 14 ? body[14] : 14)`, store, latch dirty flag, ack.
A verify mismatch (`0x32cc beqz -> 0x2bac`, a0=0) or a CHECK-2 mismatch (`0x2bc4`) both end in the
epilogue `0x2954` with no state change.

`verify`'s return polarity is unambiguous from `0x3240 bnez a0 -> apply` and `0x2bc8 beqz a0 -> reject`:
**nonzero = match**.

Why the double verify? The compiler tail-merged the "generic high-nibble-2 apply" block (`0x2f28`) with the
`0x23` handler; the `0x2f34` branch re-enters the verify at `0x322c` for any `body[10]==0xAE` packet.

### 2.3 `0xED` vs `0xEF`

`0x3300..0x3368` computes a CRC16-CCITT-style value (poly `0x1021`, 16-bit running register in `a5`,
byte loop over the packet with a couple of index skips) and compares it with `body[12] | body[13]<<8`
(`a1`); on equality it jumps to `0x32b4` (the verify). With `0xEF` this CRC step is skipped entirely and
only the bit7 checks on `body[12..13]` remain. **Use `0xEF` with `body[12]=body[13]=0x00`** — simplest and
it still satisfies CHECK 1.

### 2.4 The callee at `0x20005960`

* Call sites: `firm_19:0x32c0` -> `0x20005960`, `0x3238` -> `0x20005960`, `0x2d40` -> `0x20005960`
  (same args each time: `a0 = body+0x14`, `a1 = *[gp-3284]`, `a2 = 0x10`).
* `firm_18` equivalent: `0x32a0/0x3218` -> `0x20005954`, key at `gp-3300`. `firm_16`: `0x2980/0x2962`
  -> `0x200057B4`, key at `gp-3308`.
* The target lies in the `0x2000xxxx` address region. The image is a header (`0x28` bytes) + code linked at
  `0x0`; reset copies sections into ILM at `0xE0000000` (mapping verified empirically: `0xE0000300+k` =
  file offset `0x3F0+k`, i.e. `file = low16 + 0xF0`) and into RAM at `0xE0080000`. **No linear/constant
  mapping maps the `0x2000xxxx` targets into the file** (tested every constant shift for the 5 distinct
  `0x2000xxxx` targets: none land on function boundaries). The float literal pool at `0x2000FC30` does
  correspond to file `0xFC30`, but the `0x20004500..0x20005A00` code block does not exist in the dump.
  It is therefore a separately loaded/ROM library (the same Telink BLE/SDK library that contains the
  16-byte comparator at file `0x46B8` used by the BLE code at `0xad90/0xbfc4`, and the 0x5870 halfword
  comparator) — not readable from `firm_*.bin`.
* What can be said about it: 3-arg `(a0=buf, a1=key, a2=0x10)` boolean, no output buffer parameter, used as
  an equality test. The chip-ID value passed as `key` is public (broadcast). The corresponding app field in
  `SyncChangeNodeAddr` is named `target_chip_id` (16 bytes), i.e. the same chip ID, not a derived MAC.
  -> **it is a 16-byte compare with the target's chip ID** (memcmp-style), with the caveat that the exact
  instruction body was not available to confirm the absence of a keyed transform.

### 2.5 Comparison with older FW: auth was added on top of an unauthenticated path

`firm_16` (and `firm_15`/`firm_7`) node-ID handler at `0x2684..0x26c2`:

```
2684: lbugp s3, gp+-2536         ; config record
2688: lbu   a4, 7(s0)            ; target
268c: lbu   a5, 8(s3)            ; current node id
2690: bne   a4, a5, reject
2694: lbu   a4, 0xe(s0)          ; body[10]
2698: li    a5, 0xae
269c: beq   a4, a5, 0x2974       ; 0xAE -> authenticated path: verify(body+16, *[gp-3308], 16)
26a0: lb    a5, 0x12(s0)         ; else: apply directly, no signature
...
26b0: sb    a5, 8(s3)
```

So in f16 the `0xAE` form was the *optional special* path and the plain form `body[10]!=0xAE` applied the
new ID. In f19 the handler was changed so `body[0]==0x23` requires `body[10]==0xAE` and the verify
(`0x3284..0x32cc`), and the non-`0xAE` alternative only goes through the CRC16 path (`0x2c10`) which
likewise requires `body[10]==0xAE` + verify before `0x2f28`. The old unauthenticated shortcut is gone
in f19. (Note this also explains why [NID] saw the "AE/ED/EF" gate as the envelope: later FW made the
"special signed form" mandatory.)

The alternate path when `body[10] != 0xAE` (f19 `0x2c10..0x2d50`): CRC16 over the packet compared against
`body[0x1e..0x1f]`; on match, if `s4==0x23` and `body[10] != 0xAE` it goes `0x2d32 -> 0x2b74` (shared tail,
**no apply**); if `body[10]==0xAE` it verifies and, for `s4=0x23` (`s4&0xf0=0x20`), falls to `0x2e14 ->
0x2ff8`. So no `0x23` route reaches `0x2f38` without the verify.

### 2.6 Candidate frame (native implementation)

```
USB frame to dongle EP 0x05 (36 bytes): EA EA | body[32] | AF AF

body[0]      = 0x23
body[1]      = 0x00
body[2]      = 0xC8              ; host / FULL_BODY_HOST_NODEID source
body[3]      = OLD_ID            ; 0..14 ; must equal tracker id AND dongle host-node id
body[4..5]   = msg_id LE         ; 0x8000 | seq (only the sign bit of body[4] is looked at, at 0x2b74)
body[6..9]   = FREE (not inspected)   ; use one byte (e.g. body[9]) to satisfy CHECK 2
body[10]     = 0xAE
body[11]     = 0xEF              ; (0xED would require body[12..13] = CRC16)
body[12]     = 0x00              ; free, bit7 must be 0
body[13]     = 0x00              ; free, bit7 must be 0
body[14]     = NEW_ID            ; 0..14
body[15]     = (0x23 + sum(body[2..14])) & 0xFF   ; must ALSO equal (0x23 + sum12(table)) & 0xFF
body[16..31] = CHIP_ID[0..15]    ; from any 0x09/0x19 frame of this node: body[0x0b..0x1a]
```

CHECK 2: because `body[6..9]` and `body[12..13]` are free, `sum(body[2..14])` can be made any value mod 256
by varying `body[9]` (0..255), with `body[15]` recomputed each time. Exactly one of the 256 candidate
frames satisfies `sum(body[2..14]) == sum12(table)`; wrong candidates are silently dropped at `0x2bc4`
with no state change, the right one applies `NEW_ID`. Even better, `sum12(table)` can be read off from any
valid `0x13`/`0x53` freq frame captured from the app: `sum12(table) = (body[15] - 0x13) & 0xFF`
(assuming that frame was accepted), which collapses the sweep to a single frame.

Expected result on the tracker: record at `[gp-2496]`, `+8 = NEW_ID`, dirty flag `gp-1824 = 1`; periodic
save at `0xc8d0` writes the 16-byte record to flash slot `0x8F000` (magic `0x0EA3B8AC`, node id at `+8`).
The tracker also recomputes the TDMA phase `(NEW_ID+1)%15` from the new record.

---

## 3. The 12-byte runtime table and other checks

| question | finding |
|---|---|
| what is the 12-byte table at `gp+0x386`? | Pointer slot `0xE0080B86`; loop reads `*(gp+0x386)` up to `gp+0x392`. Not written by any gp-relative store in f19; contents not recovered. |
| does `0x23` need it? | **Yes, on the verified (match) path only.** The mismatch branch (`0x32cc beqz -> 0x2bac`) re-uses `a4=pkt+6, s6=pkt+0x13` and degenerates to CHECK 1, then rejects (a0=0) with no state change. The match branch (`0x32d0 -> 0x2b74 -> 0x2904 -> 0x2b04 -> 0x2ba4`) loads the real table and checks `body[15] == (0x23+sum12(table))&0xFF`. Same table check as the `0x13`/`0x53` freq commands. |
| can the table sum be obtained? | Unknown 8-bit constant; not recovered. Options: (a) read it off a valid `0x13`/`0x53` freq frame captured from the app: `sum12(table) = (body[15]-0x13)&0xFF`; (b) blind sweep: vary free byte `body[9]` over 0..255 with `body[15]` recomputed - only the correct candidate passes CHECK 2, the other 255 are silently dropped. `body[6..9]`/`body[12..13]` are never inspected by the tracker. |
| other checks | target==current id, new<=14 (clamp >14 to 14), `body[10]=0xAE`, `body[11]∈{ED,EF}`, `body[12..13]` bit7 clear, CHECK 1 (`body[15]=0x23+sum(body[2..14])`), verify != 0, CHECK 2 (table sum), verify again, target==current again. |
| other writers of `record+8`? | Scan of every `lbugp [gp-2496]` use: only `0x2f54` (node-ID handler) and boot init `0xc910` (`sb a4, 8(s3)` copying from a RAM struct `0x7c(s2)`). No factory-reset/re-pair/frequency command touches it. The flash slot `0x8F000` is only written from this RAM record (`0x561c`, `0xc8d0`). |
| `0x13`/`0x53` freq family | writes `record+9..+0xC` and requires `body[10]==body[13]`; does not change node id. |
| OTA/flash commands (`0x04/0x15/0x25/0x35`, `MsgSyncFlashCMD/Data`, `CMD_SYNC_FLASH_*`) | firmware image upload path; not decoded here. Whether its flash-write can target `0x8F000` was not proven either way; using it would be an OTA-style overwrite (hash-protected by `my_hash_sign`), far riskier than the `0x23` frame, and not needed if the chip-ID compare holds. |

---

## 4. Dongle side: can the dongle remap / alias node IDs?

`host_firm_10` host-frame dispatcher, low nibble 3 -> `0x4f20`:

```
4f20: andi  a2, a2, 0xf0
4f24: beqc  a2, 0x10, 0x5178        ; 0x13 freq
4f28: sbgp  s9, gp+-1842
4f2c: beqc  a2, 0x20, 0x4f34        ; 0x23 node-id
4f30: j     0x48fc                  ; drop
4f34: lbgp  a2, 0x378(gp)           ; record = the 4-entry host-record array (index = body[?]&3)
4f38: lbu   a2, 8(a2)               ; record+8 = host node id
4f3c: bne   a2, a3, 0x48fc          ; a3 = target (body[3]) must equal it, else DROP
4f40: lb    a5, 0xe(a4)             ; new = body[14]
4f44: li    a4, 0xe
4f46: andi  a3, a5, 0xff
4f4a: bgeu  a4, a3, 0x4f50
4f4e: li    a5, 0xe                 ; clamp >14 to 14
4f50: lbgp  s0, 0x378(gp)
4f54: sb    a5, 8(s0)               ; record+8 = new
4f58: sbgp  s9, gp+-1842
4f5c: sw    a5, 0x2c(sp)
4f60: jal   0x2dd0                  ; persist (record written to dongle flash/OTP: 0x8E000 / 0x8F000, same magic layout)
```

Evidence about what `record+8` is:

* The dongle record has the **same 16-byte layout** as the tracker record (`0x3ef0..0x3f30`: magic
  `0x0EA3B8AC`, `0x65A3768E`, `+8` = id from `lb 0x7c(s3)`, `+9..+0xC` = `0x0502F800`), saved to `0x8F000`
  with a 12-byte companion at `0x8E000` (`0x3ee0..0x3efa`). It is the dongle's own "host node" record
  (`host_firm_9` string `"host node:%d, otp_addr:%x"`).
* `record+8` is read at `0x4b0e` (`lb s2, 8(a1)`) and written to `pkt[2]` at `0x4b42` of RF frames the
  **dongle itself originates** (the host/source id); `record+9` (the 4-byte freq vector) is used at
  `0x16c4/0x1704/0x44fa/0x5184` for channel setup. The 4-entry array is indexed by a 2-bit slot
  (`andi a4,a5,3`).
* The RF-receive / USB-forward path does **not** read `record+8`: there is no per-tracker table in the
  dongle, and captured tracker frames (`body[2]` = tracker id) pass through verbatim (cf. [FW] §4).
* The host frame's `body[2]=0xC8` and `body[3]` are independent: for `0x23`, `body[3]` must equal the
  dongle's host-node id. The app's own wake-up frame uses `body[2]=0xC8, body[3]=0xC8`, i.e. the factory
  default host-node id is `0xC8`.

**Consequences**

* Sending `0x23, body[3]=0xC8, body[14]=X` to the dongle is accepted and only changes the dongle's own
  host-node id to `X` (clamped). It cannot make a tracker with old ID `X` answer, cannot change tracker
  frames' `body[2]`, and cannot alias a tracker to a new ID.
* Because the tracker requires `body[3]==OLD_ID` while the dongle requires `body[3]==host_node`, a `0x23`
  addressed to a tracker is **dropped by the dongle while host_node is `0xC8`**. The only way through the
  stock dongle is the two-step: (1) `0x23` with `body[3]=0xC8, body[14]=OLD_ID` -> dongle host node becomes
  `OLD_ID`; (2) the signed `0x23` with `body[3]=OLD_ID, body[14]=NEW_ID` -> dongle accepts, sets its host
  node to `NEW_ID` (and persists it) and forwards the body to RF where the tracker validates it.
  Step (1)'s body is forwarded to RF with target `0xC8` and ignored by trackers.
* Side effects of the two-step: the dongle's host-node id persists in its OTP/flash and ends up `NEW_ID`;
  the dongle now stamps `pkt[2]=NEW_ID` in frames it originates. It does not affect tracker frames.
  (The app's `ReadUtil.update_node_id(origin_node_id, ch_new_node_id)` shape fits this two-step flow.)

---

## 5. App / native side: learning the key and the registration/OTP flow

* **Learning the 16 bytes:** no handshake needed — `get_chip_id(node)` / the native `State.chip_id` is
  `body[0x0b..0x1a]` of the last `0x09`/`0x19` frame. The bridge/capture already sees them (§1.3).
* **`ReadUtil.send_hardware_sign(alive_nodes, with_manufactor)`** (`drive/pri_driver.py:167`) is the
  chip/manufacturer registration handshake, not the node-ID signature generator. From the Nuitka
  constant blob in `rebocap.exe` (names only; the Nuitka-compiled code is not extractable statically):
  locals/strings include `get_chip_id`, `"chip id not collected, please wait!"`, `CMD_RX_SYNC_WRITE_SEC`,
  `CMD_RX_SYNC_ID_REGIST_CHECK`, `rand_data`, `id_key_np8`, `id_data_np8`, `aes_data`,
  `AES.new(..., MODE_ECB).encrypt(...)`, `sign`, `sign_bytes`, `access_code`, and it builds
  `MsgSyncChipAndManufactor(node_id, msg_id, cmd, target_node_id, dynamic_data, sign_value, access_code,
  aes_part_data, pkg_type)`. So the registration path sends a **random challenge** (`rand_data`) and an
  AES-ECB value computed from the chip id/key; that is how the *access code / OTP* gets provisioned. It is
  a different mechanism from the `0x23` check, which just compares the 16-byte tail to the chip ID.
* **`otp_update` / `otp_update_one_segment` / `otp_update_one_segment_host`** (`drive/pri_driver.py:383/420`)
  are the **OTA firmware update** path: `MsgSyncFlashCMD`/`MsgSyncFlashData`, `CMD_SYNC_FLASH_START_NEW_SEG`,
  `CMD_SYNC_FLASH_512_CHECK_AND_WRITE`, `CMD_SYNC_FLASH_ALL_CHECK_AND_CONFIRM`, `my_hash_sign` for
  `hash_value`, `bin_version`, `seg_offset`, reboot monitoring. Nothing here writes the node-ID record.
* **`SyncChangeNodeAddr(pkg_type, cmd, node_id, target_node_id, msg_id, ch_node_id, access_code,
  target_chip_id)`** — the intended authenticated node-ID message. Its type names map directly onto the
  f19 frame: `ch_node_id` -> `body[14]` (new id), `target_chip_id` -> `body[16..31]` (16-byte chip ID),
  `access_code` likely fills an unused field on the `0xEF` path (the tracker never reads a 4-byte access
  code in the `0x23` handler; `body[4..9]` are free). `MsgSyncFreqNodeId` (the variant the app can actually
  encode) has no `target_chip_id` and puts `freq[0..3]` in `body[10..13]`, so it cannot satisfy the
  `body[10]=0xAE` gate. In this build both `update_node_id` and `SyncChangeNodeAddr.encode/enode` are
  gated/broken ([NID] §2), so the app cannot be used to produce a reference frame.

---

## 6. Verdict + what experiment would settle the remaining unknown

**Verdict**

| question | answer |
|---|---|
| is the per-unit key secret? | No. It is the 16-byte chip ID, broadcast in clear in every `0x09`/`0x19` status frame at `body[0x0b..0x1a]`; the verify call and the status builder use the same pointer. |
| is it per-unit? | Partly: per-node bytes are embedded in an otherwise mostly shared 16-byte blob (`"BP0J" + hub suffix + per-node bytes + tail`). It is stable per node. |
| signature algorithm (as far as recoverable) | 16-byte equality check `verify(body+16, chip_id, 16)` -> nonzero means match; call target `0x20005960` (f19) is in the `0x2000xxxx` library/ROM, not in the decrypted image, so the body (plain memcmp vs. keyed transform) was not read. All clues point to plain equality with `target_chip_id`. |
| 12-byte table | required on the verified path: `sum(body[2..14]) ≡ sum12(*(gp+0x386)..gp+0x392) (mod 256)`; sum is an unknown 8-bit constant. Satisfiable by sweeping free byte `body[9]` over 0..255, or from a captured valid `0x13`/`0x53` frame. |
| bypass without signature | none found in f19. Other writers of `record+8`: only the `0x23` handler and boot init. `0x13`/`0x53` freq doesn't touch it. The old f16 unauthenticated `body[10]!=0xAE` route was closed in f19. |
| dongle remap | dongle `0x23` only changes its own host-node id (`[gp+0x378]+8`), not tracker IDs / `body[2]`; requires `body[3]==host_node` and forward-drops otherwise. Two-step host-node change is needed to pass a tracker-addressed `0x23` through the dongle. |
| feasible natively? | **Yes with high confidence** (frame in §2.6 + CHECK-2 sweep), pending one spare-tracker test because the exact callee body is outside the image. |

**The two remaining unknowns:**
1. the semantics of `0x20005960` (memcmp16 vs. keyed transform of the 16 bytes using the chip ID as key).
   If it is a transform, the tail would not be the chip ID; but a 3-arg `(a0=data16, a1=key, a2=16)`
   boolean returning nonzero on equality has no room for an output, and the app's `target_chip_id` naming
   plus the deliberate chip-ID broadcast make memcmp16 the natural reading;
2. `sum12(table)` (an 8-bit constant at `*(gp+0x386)..gp+0x392`). This does not block forgery: sweep
   `body[9]` 0..255, or read it from a valid `0x13`/`0x53` frame.

**Next experiment (do NOT run while SlimeVR/Rebocap hold the dongle; use a spare tracker on a free slot,
e.g. 13/14, and nothing else streaming):**

1. Take over the dongle exclusively (stop the bridge / close Rebocap). Boot the spare tracker, wake it.
2. Capture the `0x09`/`0x19` frame of the spare node `OLD_ID`; record `CHIP_ID = body[0x0b..0x1a]` and
   confirm it is stable over several frames. (Optionally first query a couple of nodes to sanity-check the
   chip-ID parse.)
3. **Dongle host-node step:** send `EA EA | 23 00 C8 C8 <msgid> 00000000 00 0000 00 OLD_ID <csum> 00000000... | AF AF`
   with `body[10]=0x00, body[11]=0x00, body[12]=body[13]=0, body[14]=OLD_ID, body[15]=(0x23+sum(body[2..14]))&0xff`
   (`body[10]!=0xAE` is fine: the dongle does not check it; the tracker will ignore target `0xC8`). This
   should just set the dongle's host-node id to `OLD_ID` (no tracker change).
4. **Signed step (first try CHECK-2 sum = 0):** send the §2.6 frame with `body[3]=OLD_ID,
   body[14]=NEW_ID (free slot), body[10]=0xAE, body[11]=0xEF, body[12]=body[13]=0, body[9]=x,
   body[15]=(0x23+sum(body[2..14]))&0xFF, body[16..31]=CHIP_ID`, starting with `x` chosen so
   `sum(body[2..14]) == 0`. If the table sum is 0 it applies immediately; otherwise nothing happens.
5. **CHECK-2 sweep:** send the same frame for `body[9] = 0..255` (one byte per frame, `body[15]` recomputed
   each time, ~15-30 ms apart; the first 255 wrong ones are silently dropped). Stop the sweep as soon as
   the tracker's frames (identified by the same `CHIP_ID`) show `body[2]=NEW_ID`. If the tracker moved,
   both the plain chip-ID compare and the CHECK-2 model are confirmed (and the accepted `body[9]` value
   gives `sum12(table)`). If it never moves after all 256 candidates, either the verify is a keyed
   transform or the dongle did not forward; then capture the raw RF / dump the `0x2000xxxx` library from
   the device (JTAG/ROM read) or capture a valid `SyncChangeNodeAddr` from a working app build.
   (Optional shortcut before the sweep: capture app USB writes and look for a `body[0]=0x13`/`0x53` frame
   from the frequency updater; `sum12(table) = (body[15]-0x13)&0xFF` if that frame was accepted.)
6. Revert immediately: after step 4/5 the dongle host node is `NEW_ID`, which already equals the tracker's
   current id, so send the signed `0x23` with `body[3]=NEW_ID, body[14]=OLD_ID, body[16..31]=CHIP_ID`
   (same `body[11]=0xEF`, CHECK-2 sweep again if needed). Confirm `body[2]` returns to `OLD_ID`, then
   power-cycle the tracker and re-check persistence.
7. Never use `NEW_ID > 14` (silently clamps to 14), never broadcast (`body[3]=0xC8/0xFF`), and keep a
   record of the dongle host node (it persists in the dongle's OTP/flash and will no longer be `0xC8`
   after the test; the app's wake_up frame uses body[3]=0xC8, so check whether that still wakes trackers
   or whether the host-node id must be restored).

If the goal is only to reassign body parts in SlimeVR, the existing logical remap
(`node_replace_config` / `rebocap_update_replace_nodes`, bridge node->bodypart map) remains the safe,
reversible route; the RF rewrite is a factory/servicing operation with persistent side effects on both
the tracker and the dongle.

---

### Appendix: RVAs referenced

firm_19: `0x6c` (gp init), `0x1ec8..0x1f18` (XOR variant), `0x1fc8..0x2026` (status builder key copy),
`0x28e0/0x28f0` (target dispatch), `0x2b64/0x2b70` (`0x23` dispatch), `0x2b94..0x2ba8` (freq path + table load),
`0x2b74/0x2904/0x2b00/0x2b04` (post-verify jump chain for body[0]&0xf==3), `0x2ba4..0x2be0` (real CHECK 2 + dispatch),
`0x2c10..0x2d50` (CRC16 alternate), `0x2f28..0x2f6a` (apply),
`0x322c..0x3248` (2nd verify), `0x324c..0x32d0` (`0x23` handler), `0x3300..0x3368` (CRC16 for `0xED`),
`0x561c/0x564c` (config save wrappers), `0xc8d0..0xc930` (record init/save 0x8F000),
`0xba78..0xbb04` / `0xbd7c..0xbdd0` (BLE use of key buffer).

firm_16: `0x2684..0x26c2` (old unauthenticated handler), `0x2974..0x2988` (old optional verify).

host_firm_10: `0x3ee0..0x3f30` (host record init/save), `0x4b0e..0x4b42` (host node id used in dongle RF
frames), `0x4f20..0x4f60` (0x23 handler), `0x5178..0x51b4` (0x13 freq handler).
