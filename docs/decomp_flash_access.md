# Tracker OTA / flash command path and the 0x20005960 library — can flash access solve the node-ID blocker?

Date 2026-12-25. Static only (`decrypted/firm_19.bin`, cross-checks `firm_16.bin` / `firm_18.bin`,
`decrypted/host_firm_10.bin`, app class/field names from the Rebocap exe constant blob and
`%TEMP%\rb_cal_06.json` / `analysis/calibration_protocol.md`).
Base-0 = file offset (tracker code executes in the 0x0-mapped ILM space; `pkt[4+k] = body[k]` in the RF
receive handler at `0x27c4`). Some Andes GP-relative stores are mis-labelled by the old decoder
(`INVALID32`); they have been re-decoded below (SBGP / SHGP=word / SWGP=word with 19-bit imm).

---

## 0. Verdict first

| question | verdict |
|---|---|
| (a) Can the `0x20005960` verify/library be read back over RF/USB? | **No.** The tracker has an internal flash-read helper (`*(0x1bc)` = `0x200046E4`) used by the OTA state machine to checksum 0x400-byte blocks, but no host handler returns read data to the host, and the tracker sends no per-command reply payload (the msg-id stash `gp-1636` is write-only; `0x0a` frames are periodic). |
| (b) Can the OTA flash-write path write the node-ID record at `0x8F000` (or patch code at a chosen address)? | **Not with the visible code.** OTA writes go through the same library function the config save uses (`*(0x214)` = `0x20004844`) but at `base + block*0x400` with `base = *(gp-3732)` fixed by the device to **0x20 or 0x40** (`0x94a4..0x94c0`), 0x400-byte blocks, gated by a state machine (`*[gp-3726]`), a per-block tag and a 16-bit XOR checksum. `0x8F000` is not in the `0x20/0x40 + n*0x400` class and the host-supplied 32-bit "offset" operand (`body[0xc..0xf]`, stored at `gp-1872`) has no visible consumer. The config record is only written by `0x561c`/`0x564c` (called from boot init, the `0x23` apply block and the sleep paths). |
| (c) Neither | **Yes — (c)**, based on the visible firmware. The OTA handlers are weakly authenticated (sequence/state + 16-bit XOR, no signature/access-code check found), but the write address is not host-controlled in the code we can read, so they cannot be aimed at `0x8F000` and cannot dump the library. |

The rest of this document gives the evidence and exact RVAs, plus what would be needed to turn (b) into a
maybe (runtime trace of the flash args, or finding a consumer of `gp-1872` that is not visible statically).

---

## 1. Command dispatch in the tracker RF handler (`0x27c4..`)

```
28e0: lbugp s5, gp-2496       ; 16-byte config record (node id +8)
28e4: lbu  s7, 7(s0)          ; target = body[3]
28e8: lbu  s8, 8(s5)          ; own node id
28ec: lbu  s4, 4(s0)          ; body[0]
28f0: beq  s7, s8, 0x2b64     ; unicast to me
...
2b64: beqc s4, 0x51, 0x2c00
2b6c: bnec s4, 0x23, 0x2b74
2b70: j    0x324c             ; 0x23 node-id handler
2b74: lhu  a5, 8(s0)          ; body[4..5] msg id; if bit15 -> stash at gp-1636
...
2904: andi a5, s4, 0xf        ; low-nibble dispatch
2908: bnez a5, 0x2b00
      ; low nibble 0 (0x20): copy 32-byte body -> [gp-3348]   (activate, see power report)
2b00: beqc a5, 1, 0x2d50      ; low nibble 1: calibration/config (0x11..0xA1)
      beqc a5, 3, 0x2ba4      ; 0x13 / 0x23
      beqc a5, 4, 0x2c98      ; low nibble 4: OTA data chunk (0x?4)
      beqc a5, 5, 0x2b14      ; low nibble 5: OTA commands (0x15/0x25/0x35)
      j    0x2ec0             ; low nibble 7: 0x07/0x27 shutdown / restart / orientation
2b14: andi s4, s4, 0xf0
2b18: beqc s4, 48, 0x2dbc     ; 0x35
2b1c: beqc s4, 16, 0x2e80     ; 0x15
2b20: bnec s4, 32, 0x2954     ; 0x25 falls through, anything else (0x05/0x45/0x55) rejected
```

So the tracker's flash/OTA command family is **low nibble 5** (`0x15`, `0x25`, `0x35`) for control and
**low nibble 4** (`0x?4`) for data chunks. The high nibble matches the app's `CMD_SYNC_FLASH_*` ids
(`1 = 512_CHECK_AND_WRITE`, `2 = ALL_CHECK_AND_CONFIRM`, `3 = START_NEW_SEG`), i.e. it is very likely
`body[0] = (CMD_SYNC_FLASH_* << 4) | 5` (pkg_type 5). The app classes (`MsgSyncFlashCMD` /
`MsgSyncFlashData`) carry fields `node_id, msg_id, cmd, bin_version, seg_offest, hash_value` and
`node_id, msg_id, data, all_offset, seg_offset`; in the handlers only `body[0xa..0xb]`, `body[0xc..0xf]`,
`body[0x10]` and `body[0x11]` are read, plus 16 data bytes for `0x?4`.

State variable: a byte pointed to by **`gp-3726`** (`0xfffff172`), shared between the RF handlers and the
big system task (`0x95xx..0xc6xx`, loaded at `0x9578`, used at `0xa784..0xa7a4`, `0xa4b8..`, …).

---

## 2. Handler pseudo-code (confirmed RVAs; store offsets re-decoded)

### 2.1 `0x?4` — 16-byte OTA data chunk (`0x2c98..0x2d1e`)

```
2c98: lbugp a5, gp-3726; lb a5,0(a5); if state != 1 -> reject (0x2b58)
2ca4: a5 = lb gp-3914 (byte); a3 = lbu 0x1e(s0) = body[0x1a]  ; tag
2cb0: if body[0x1a] != tag -> reject
2cb4: a2 = lw 0xe(s0) = body[0x0a..0x0d]
2cb8: a5 = lw 0x12(s0) = body[0x0e..0x11]
2cbc: a1 = lw 0x16(s0) = body[0x12..0x15]
2cc0: a5 ^= a2; a5 ^= a1
2cc2: a4 = lbu 0x1f(s0) = body[0x1b]        ; chunk index (0..63)
2cc6: a2 = lw 0x1a(s0) = body[0x16..0x19]
2cca: a5 ^= a2
2cce: a3 += a4                              ; a3 = body[0x1a] + body[0x1b]
2cd0: a2 = lw 0x20(s0) = body[0x1c..0x1f]   ; checksum
2cd2: a5 ^= a3
2cd4: if body[0x1c..0x1f] != a5 -> reject
2cd8..2d18: copy 16 bytes body[0x0a..0x19] -> [gp-2176] + (body[0x1b] << 4)
```
So a `0x?4` frame = **16 data bytes (`body[10..25]`) + tag (`body[26]`) + chunk index (`body[27]`) +
32-bit check (`body[28..31]`)**; the check is
`u32(body[28..31]) == u32(body[10..13]) ^ u32(body[14..17]) ^ u32(body[18..21]) ^ (body[26]+body[27])`.
Only accepted in state 1, and only when `body[26] == *[gp-3914]`. The data lands in the 0x400-byte block
buffer at `[gp-2176]` (the same buffer the OTA state machine flashes/verifies).

### 2.2 `0x15` — (`0x2e80..0x2ebc`)

```
2e80: state = *[gp-3726]; if state not in {1,2,6} -> reject
2ea8: a3 = lw 0x10(s0) = body[0x0c..0x0f]      ; 32-bit operand (seg offset / value)
2eaa: SWGP a3 -> gp-1872
2eae: state = 2
2eb4: SWGP s1 -> gp-1756                       ; ack/last-rx timestamp
```

### 2.3 `0x25` — (`0x2b24..0x2b60` → `0x2fcc..0x2ff4`)

```
2b24: state = *[gp-3726]; if state not in {3,4,6} -> clear gp-1636, reject
2fcc: a3 = lw 0x10(s0) = body[0x0c..0x0f]
2fce: SWGP a3 -> gp-1872
2fd2: if state != 5: state = 4
2fe4: a3 = lbu 0x15(s0) = body[0x11]
2fe8: SBGP a3 -> gp-1564                       ; byte operand
2fec: SWGP s1 -> gp-1756
```

### 2.4 `0x35` — (`0x2dbc..0x2e7e`)

The entry registers `a3/a4` come from the pre-dispatch RF code, so only the structure is certain:

```
2dbc: a5 = lb gp-3860
2dc0: SBGP a3 -> gp-3986
2dcc: if a4 == 0 -> 0x2e58
2dd2: a4 = lhu 0xe(s0) = body[0x0a..0x0b]      ; 16-bit length/param
2dd8: threshold = (a5 == 0xa1) ? 7 : 0x12
2ddc..2de4: if body[0x0a..0x0b] > 500 or < threshold -> 0x2de8
2e58: lbu a3, 0x14(s0) = body[0x10]; state = 1; ack        ; "start / new block" branch
2de8: state = *[gp-3726]; zero gp-1636
2df4: if state == 5 -> epilogue
2e00: state = 0; a5 = -1; t2 = [gp-3986]; ack              ; "finish / reset" branch
```
So `0x35` either puts the OTA state machine into **state 1** (arms it for `0x?4` data chunks) or resets the
state to 0 (finish/abort), depending on `body[0x0a..0x0b]` and a mode byte (`gp-3860 == 0xa1`).

### 2.5 The system task side (`0x95xx..0xc6xx`)

```
a784: state = *[sp+0x20] (= *[gp-3726])
a790: state == 2 -> 0xa9c8
a7a0: state == 4 -> 0xa8f0
a4f8: state <= 4 -> 0xb490 ; state 5 -> 0xbd10 ; state 6 -> 0xb184 ; state 7 -> 0xbff0
```

State 2 block (`0xa9c8..0xaa74`): flash read + checksum

```
0xa960: s7 = [gp-2176] (0x400-byte buffer); s4 = [gp+0x380] (= end of buffer)
0xa96c: a0 = *( [sp+0x90] ) + (s6 << 10)        ; [sp+0x90] = [gp-3732] ptr (set at 0x94ca)
0xa978: call *(0x1bc) with (a0, a1=0x400, a2=[gp-2176])    ; = 0x200046E4 (flash read)
0xa98c..0xa998: XOR all 0x400 bytes -> s3
0xa9ac: expected = u16[gp-1870]
0xa9b0: if expected != s3: state = 6; fail
0xaa00..0xaa56: (re-read/re-check with [gp-3914]/[gp-3994] tag) ; if ok -> 0xbd40
```

Flash write block (`0xbd40..0xbd78`):

```
0xbd50: a1 = [sp+0x90] (= [gp-3732] ptr); a0 = *(a1)      ; base value
0xbd5c: a5 = (state/index) << 10                           ; bfoz a5,a5,10,17
0xbd60: a4 = *(0x214)                                      ; = 0x20004844 (flash write)
0xbd64: a2 = [gp-2176]
0xbd68: a0 += a5
0xbd6a: a1 = 0x400
0xbd6e: call a4(a0, 0x400, a2)                             ; flash_write(base + idx*0x400, 0x400, buf)
0xbd70: state = 3
```

Other writes to flash from this state machine go through the same `*(0x214)` pointer (e.g. `0xbf20..0xbf4a`
calls `*(0x214)` with `a0 = base+0x20`, `a1 = 1`, `a2 = [gp-2176]`, `a4 = 0x4b`).

**Base value** (`0x94a4..0x94c0`): `a3 = *(gp-3912)` (a version-like number from the boot/OTA config);
`a4 = (a3 > 0x20) ? 0x20 : 0x40`; `*(gp-3732) = a4`. So the OTA writer's base is a fixed
**0x20 or 0x40**, selected by the device, not by the host frame.

**Integrity protection:** the only checks in the visible OTA path are the state/sequence gates, the
`body[0x1a] == *[gp-3914]` tag and checksum on `0x?4` chunks, and the 16-bit XOR of each 0x400-byte block
against `gp-1870`. There is **no access-code, per-unit key, signature or public-key check** in these
handlers (unlike the `0x23` verify). "my_hash_sign" in the app is just the host-side computation of this
hash/checksum (`hash_value` field of the CMD frames); it is not a per-unit secret, and the tracker's side
uses a 16-bit XOR.

---

## 3. The 0x2000xxxx library and the flash layout

The ILM image copied by the reset code (file `0x368..0x3F0` → ILM `0x1B8..0x240`) is a pointer/constant table:

| ILM addr | file offset | value | use |
|---|---|---|---|
| `0x1b8` | `0x368` | `0x497` | constant |
| `0x1bc` | `0x36c` | **`0x200046e4`** | flash **read** helper, called at `0xa980` |
| `0x1d0` | `0x380` | `0x100` | constant |
| `0x1e0` | `0x390` | `0xffffffe2` | constant |
| `0x208`/`0x20c`/`0x210` | `0x3b8`/`0x3bc`/`0x3c0` | `0xa`, `0x87`, `0x12c` | constants |
| `0x214` | `0x3c4` | **`0x20004844`** | flash **write** helper, called from `0x563a`, `0x566a`, `0xbd60` |
| `0x21c`… | `0x3cc`… | `0x1290376`… | constants |

So the low 0x2000xxxx region is a shared SDK/ROM library; only two of its entry points are used as data
pointers (flash read / flash write), and five more via `auipc` calls: `0x200045C8`, `0x200051AC`,
`0x200051D8`, `0x20005690`, and the node-ID verify **`0x20005960`**. The same library is used by the dongle
(`0x200027E8`, `0x20002CAC`, `0x20002CD8`, `0x200035C8`).

* `*(0x1bc) = 0x200046E4(a0=addr, a1=0x400, a2=buf)` = flash read into `[gp-2176]`.
* `*(0x214) = 0x20004844(a0=addr, a1=len, a2=src)` = flash write (also used by `0x561c`/`0x564c` to save
  the 16-byte record at `0x8F000` and the 12-byte companion at `0x8E000`). The app-image copies of these
  wrappers at file `0x4770` / `0x45a4` are *not* the same functions (file `0x45c8` is mid-function), so the
  library is a separate binary, not the app image.

Flash slots / regions visible from constants:

| region | address | how referenced |
|---|---|---|
| 16-byte node-ID record | `0x8F000` | `lui a0,0x8f` (`0x5624`, `0x5654`, `0xc8dc`) |
| 12-byte companion record | `0x8E000` | `lui a0,0x8e` (`0x5654`, `0xc8a4`) |
| app image | file `0x0..0x105A9` (header `"KNLT"` at `0x20`, length at `0x18`, vector table at `0x1b8..0x21c` belongs to the ILM copy) | image header |
| low library | `0x20000000..` (separate flash/ROM mapping) | `auipc` targets `0x2000xxxx`, pointer table above |

**Is `0x20005960` flash offset `0x5960`?** It is a function in the low 0x2000xxxx library (mapped at
`0x20000000`). It is *not* file offset `0x5960` of `firm_19.bin` — file `0x5960` is the middle of the OTP
reader routine (`0x58a8..0x5a5a`), and the library's neighbouring entry points (`0x200045C8`, …) do not land
on function starts in the app image either. No shipped image (`firm_19/18/16/15/7`, `host_firm_10/9/7`,
app `rebocap_py.pyd` / exe) contains a copy of that library, so it is **not reconstructible from the app
package**; it would have to be dumped from a device (JTAG/ROM/RAM dump).

Config-record integrity: there is **no checksum/CRC** over the 16-byte record or the 12-byte companion.
The 16-byte record is `{magic 0x0EA3B8AC, 0x65A3768E, node_id, 0x00F80205/0x0502F800 freq bytes, ...}`;
the 12-byte companion starts `{magic 0xD83B8088, 0xA0020600, ...}` with bytes +4..+6 = RGB. The only checks
are the magic words (if magic wrong at boot, defaults are written).

---

## 4. Can OTA write `0x8F000` (or patch code)? Detailed reasoning

1. The flash write primitive used by OTA (`0x20004844`) is the same as for the config slots, so the
   *hardware* can write there.
2. In the visible OTA code the write address is `base + idx*0x400`, `base ∈ {0x20, 0x40}` from
   `0x94a4..0x94c0`, `idx` from the device state byte (`bfoz a5,a5,10,17` at `0xbd5c`), length `0x400`,
   data from `[gp-2176]`. `0x8F000 - 0x20 = 0x8EFE0` and `0x8F000 - 0x40 = 0x8EFC0` are **not** multiples of
   `0x400`, so the block writer cannot land on the config record.
3. The only host-controlled 32-bit "offset/value" (`body[0xc..0xf]`) is stored at `gp-1872` by `0x15` and
   `0x25`; no instruction in the decoded image reads `gp-1872` back (only writes were found). Either it is
   consumed indirectly (by a mis-decoded/Andes store or by the library) or it is dead/only used through
   the OTA protocol in a way not visible here.
4. `0x8F000` itself is only ever passed to `*(0x214)` from `0x561c` (payload = the RAM record at
   `[gp-2496]`), called from `0xc918` (boot init), `0xaf84`, `0xb440` and the `0x23` apply path — none of
   which are reachable from the OTA handlers.

**So:** an OTA-based direct write of the node-ID record is not supported by the visible code; at best the
OTA can rewrite the app image (`0x20/0x40 + n*0x400`), which is a different and riskier proposition.
A dynamic check (attaching to the state machine in a test/dump environment and observing the actual
arguments of `0x20004844` for an OTA) would be the only way to confirm whether `gp-1868..gp-1876` is
really unused. We do not have that ability in this static pass.

---

## 5. Q5 — old firmware (`firm_16`) and downgrade

* `firm_16` node-ID handler at `0x2684..0x26c2`: `body[10] != 0xAE` → applies `min(body[14],14)` directly
  (no verify, no checksums) — see RPT §2.5. If a tracker ran `firm_16`, node-ID change would be trivial.
* The OTA path in `firm_19` (visible code) has no cryptographic version/signature check: it checks the
  state machine, the `body[0x1a]` tag, 16-bit XOR block checksums and reads/writes 0x400-byte blocks at
  `base = 0x20/0x40` (base chosen by `*(gp-3912) > 0x20`). The app's `MsgSyncFlashCMD` carries
  `bin_version` and the app's `FirmwareManager` has a `MIN_BIN_VERSION`/`MAX_BIN_VERSION` check on the
  host side; whether the bootloader/tracker enforces a minimum version or image header check is not
  visible in the decrypted app image (the actual flash/apply routine is in the 0x2000xxxx library).
* **Do not rely on a downgrade.** Flashing `firm_16` (a different image size/layout: `0x15d74` bytes vs
  `0x105a9`) through an unverified OTA path is not clearly safe/reversible and is not recommended. The
  only clean way to the old path would be a controlled bench test on a spare tracker with a recovery
  method (SWD/JTAG reflash), and only if the library-side OTA accepts the older version.

---

## 6. Summary of what would move this forward (static/runtime next steps)

1. **Runtime argument trace (needs device access, later):** break on `*(0x214)` (`0x20004844`) during an
   OTA and log `(a0, a1, a2)`. That directly answers whether the host's `seg_offset`/`hash` controls the
   flash address and whether `0x8F000` is reachable.
2. **Dump of the 0x2000xxxx library** from a tracker (JTAG/ROM read) to recover `0x20005960` — that is the
   only remaining route to the verify function itself.
3. **Re-check `gp-1872` / `gp-1564` / `gp-1870` consumers** in the 0x2000xxxx library once dumped; the
   app-side `bin_version`/`seg_offest`/`hash_value` semantics likely live there.
