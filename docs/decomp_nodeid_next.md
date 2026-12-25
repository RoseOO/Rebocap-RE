# Node-ID 0x23 — remaining alternatives after the direct sweep failed

Date: 2026-12-25. Static only (no live dongle access). Companion to
`analysis/decomp_nodeid_auth_report.md` (**RPT**) and `analysis/decomp_nodeid_auth_debug.md` (**DBG**).
All tracker addresses are `decrypted/firm_19.bin` base-0; dongle addresses are `decrypted/host_firm_10.bin` base-0.
The base-0 alignment is the correct one for the dongle 0x48xx–0x4fxx region (the old `host10.lst` is drifted there).

---

## 0. Short version

* **There is no hidden extra field on the `0xEF`/`0xED` path.** The tracker's `0x23` handler checks exactly:
  target/new range, CHECK 1, `body[10]=0xAE`, `body[11]∈{ED,EF}`, (`ED`: CRC16 in `body[12..13]`; `EF`: bit7
  of `body[12]`/`body[13]` clear), then `verify(body[16..31], *[gp-3284], 16)` (twice), then CHECK 2.
  `body[1]`, `body[2]`, `body[4..9]` (except the sign bit of `body[4..5]`), `body[5]` are not read at all.
  The 16-byte tail is passed to `verify` **byte-for-byte** from `body[16..31]`; the status builder copies
  `[gp-3284]` **in order** to `body[0x0b..0x1a]`. No access-code check exists in this handler.
* **`0xED` vs `0xEF`:** `0xED` adds exactly one thing — `body[12..13]` must equal a CRC-16/CCITT-FALSE over
  `body[0], body[2..5], body[10..11], body[14], body[16..31]` (details + example in §1). After that it runs the
  same verify. `0xEF` skips only that CRC. Both are accepted by the code; trying `0xED` is cheap but should
  not change the outcome unless something odd is going on.
* **No ack/error frame is emitted by the 0x23 handler** on any path. `0x2954` (`sw s1,0(s3)`) is only
  "last-RX timestamp = now". So capturing USB during a sweep cannot tell you where the tracker rejected —
  the only host-visible effect of a successful 0x23 is the node-ID change itself.
* **The verify callee (`0x20005960`) is not in any shipped image / table / overlay.** It lives in the shared
  `0x2000xxxx` library that both tracker and dongle call (dongle calls `0x200027E8/0x20002CAC/0x20002CD8/0x200035C8`),
  a separately-loaded/ROM block not covered by any decryption artifact. No AES tables exist in `firm_19` either
  (S-box absent), so any AES/keyed transform would live in that library too.
* **Dongle forwarding does not touch `body[2..31]`.** The pending-frame path (`0x1fe2..0x1ff4`) copies the
  32-byte body verbatim into the RF TX buffer; only `body[1]`'s low nibble is replaced by a sequence counter
  (`0x202c..0x2052`). So if the frame was forwarded, the tracker saw our exact bytes (except `body[1]`, which the
  0x23 handler never reads).
* **A new, testable suspicion:** since the dongle path and the visible tracker checks all look satisfiable,
  the most likely remaining blocker is that `0x20005960` is **not** a plain `memcmp(body+16, chip_id, 16)`
  — or that the 16-byte block expected is a *derived* value. Candidate variants to try are listed in §6
  (each needs its own 256-value CHECK-2 sweep, so keep spacing ≥ 30 ms; the tracker's RX filter has a
  0x6820-tick ≈ 1.67 ms de-duplication gap at 0x2840..0x2852).

---

## 1. Q1 — the CRC16 on the `0xED` path (`0x3300..0x3368`)

### 1.1 Disassembly (firm_19)

```
3300: lbu   a5, 0x10(s0)        ; body[12]
3304: lbu   a1, 0x11(s0)        ; body[13]
3308: li    a3, 1               ; i = 1
330a: slli  a1, a1, 8
330c: or    a1, a1, a5          ; expected = body[13]<<8 | body[12]  (little-endian)
330e: lui   a5, 0x10
3310: addi  a5, a5, -1          ; crc = 0xFFFF
3312: li    a7, 1
3314: li    a6, 3
3318: addi  a0, a3, -1          ; a0 = i-1
331c: add   t3, s0, a3          ; &pkt[i]
3320: srli  t1, a5, 8           ; crc_hi
3324: slli  a2, a5, 8           ; crc<<8
3328: addi  t5, a3, -7
332c: addi  t4, a3, -0xd
3330: beqc  a0, 1, 0x3364       ; skip i==2
3334: bgeu  a6, t5, 0x3364      ; skip i in 7..10
3338: bgeu  a7, t4, 0x3360      ; skip i in 13..14 (go to loop-end test)
333c: beqc  a0, 15, 0x3364      ; skip i==16
3340: lbu   a5, 3(t3)           ; byte = pkt[i+3] = body[i-1]
3344: xor   a5, a5, t1
3348: srli  a0, a5, 4
334c: xor   a5, a5, a0          ; x ^= x>>4
334e: xor   a2, a2, a5
3350: slli  a0, a5, 0xc
3354: xor   a2, a2, a0
3356: bfoz  a2, a2, 15, 0       ; a2 &= 0xffff
335a: slli  a5, a5, 5
335c: xor   a5, a5, a2          ; crc = (x<<5) ^ a2
3360: beqc  a3, 32, 0x3368      ; done at i==32
3364: addi  a3, a3, 1
3366: j     0x3318
3368: beq   a1, a5, 0x32b4      ; expected == computed -> verify
336c: li    a0, 0               ; else reject
```

This is the standard nibble-optimised CRC-16-CCITT update (`crc = (crc<<8) ^ (x<<12) ^ (x<<5) ^ x`,
`x = (byte ^ (crc>>8)); x ^= x>>4`), i.e.:

| parameter | value |
|---|---|
| polynomial | `0x1021` (CRC-16/CCITT-FALSE, MSB-first) |
| init | `0xFFFF` |
| reflection | none (refin=false, refout=false) |
| xorout | `0x0000` |
| final xor / byte order | stored LE in `body[12]` (low) and `body[13]` (high): `expected = body[13]<<8 | body[12]` |
| bytes covered, in order | `body[0]`, `body[2]`, `body[3]`, `body[4]`, `body[5]`, `body[10]`, `body[11]`, `body[14]`, `body[16..31]` (24 bytes) |
| bytes skipped | `body[1]` (i=2), `body[6..9]` (i=7..10), `body[12..13]` (i=13..14, the CRC itself), `body[15]` (i=16, the checksum) |

Verified by emulating the loop and comparing against a reference CCITT-FALSE over the same byte sequence
(1000 random bodies, exact match). It does **not** depend on `body[15]`, `body[1]`, `body[6..9]`,
`body[12..13]`. This also matches the app's `drive.Msg._rf_cmd_crc16(payload, chip_id_format=True)` naming
(`chip_id_format` = CRC over the frame that carries a 16-byte chip-id tail).

`0xED` vs `0xEF`: only this CRC check differs. `0xED` computes it and requires it to equal `body[12..13]`,
then jumps to `0x32b4` (the verify). `0xEF` skips the CRC and requires only `bit7(body[12])==0` and
`bit7(body[13])==0`, then falls into `0x32b4` (same verify). No other semantic difference, no side effects
in the CRC loop (registers only).

### 1.2 Example frames for OLD_ID=7, NEW_ID=8

Using node 7's chip id from `dongle_capture_fw10.bin`
(`42 50 30 4a 33 33 34 09 00 57 6d 19 56 06 00 78` — substitute the *current* value from a fresh `0x09` frame of
node 7), `msg_id = 0x8001`, `body[6..8]=0`, `body[9]=x` (sweep variable), `body[12..13]=0`:

**`0xEF` variant (x = 0):**
```
EA EA 23 00 C8 07 01 80 00 00 00 00 AE EF 00 00 08 18 42 50 30 4A 33 33 34 09 00 57 6D 19 56 06 00 78 AF AF
```
body[15] = 0x18 = (0x23 + sum(body[2..14])) & 0xFF.

**`0xED` variant (x = 0):**
```
EA EA 23 00 C8 07 01 80 00 00 00 00 AE ED A1 AB 08 62 42 50 30 4A 33 33 34 09 00 57 6D 19 56 06 00 78 AF AF
```
CRC16 = 0xABA1 -> `body[12]=0xA1, body[13]=0xAB`; body[15] = 0x62.
For any other `x`, only `body[9]`, `body[15]` change (CRC does not cover `body[9]`):
`body[15] = (0x62 + x) & 0xFF`, CRC stays `A1 AB`.

Python reference:
```python
def crc16_ccitt_false(data):
    crc = 0xFFFF
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc

def build_ed(old, new, chip, x, msgid=0x8001):
    b = bytearray(32)
    b[0]=0x23; b[2]=0xC8; b[3]=old; b[4]=msgid&0xFF; b[5]=msgid>>8
    b[9]=x; b[10]=0xAE; b[11]=0xED; b[14]=new; b[16:32]=chip
    cov = bytes(b[0:1]+b[2:6]+b[10:12]+b[14:15]+b[16:32])
    c = crc16_ccitt_false(cov)
    b[12]=c&0xFF; b[13]=c>>8
    b[15]=(0x23+sum(b[2:15]))&0xFF
    return bytes(b)
```

---

## 2. Q2 — which fields are really free, and the tail order

Reading every instruction of the `0x23` handler (`0x324c..0x32d0`, `0x32d0..0x2f6a`) and the shared tail:

| body byte | read by handler? | notes |
|---|---|---|
| `body[0]` | yes | must be `0x23` (dispatch at `0x2b6c`); also seeds CHECK 1/2 (`a5 = s4`) |
| `body[1]` | **no** | not read anywhere on the 0x23 path. The dongle overwrites its low nibble with a sequence counter (`0x202c..0x2052`) — harmless |
| `body[2]` | only via sums | not compared to anything; source node id; free |
| `body[3]` | yes | target: `0x27f0/0x28f0` (pkt[7]==config record+8) and `0x2f28` again |
| `body[4..5]` | only `0x2b74` | read as u16 `pkt[8..9]`; if bit15 set, stored to `[gp-1636]` (msg-id stash), otherwise ignored — free |
| `body[6..9]` | only via sums | never inspected; `body[9]` is the CHECK-2 sweep byte |
| `body[10]` | yes | must be `0xAE` |
| `body[11]` | yes | `0xED` (CRC16) or `0xEF` (no CRC) |
| `body[12..13]` | `ED`: CRC16 compare; `EF`: bit7 of each must be 0 | otherwise unused |
| `body[14]` | yes | new node id, clamped to 14 |
| `body[15]` | yes | must equal CHECK 1 and CHECK 2 |
| `body[16..31]` | passed to verify | `a0 = s0 + 0x14 = &pkt[20] = &body[16]`, the raw bytes, in order |

* No access-code check, no `body[4..9]` key/field, no extra function call on the `0xEF` path: the only calls
  in the handler are `verify` (`0x20005960`) and the shared `0x2954` timestamp store.
* The tail is **not** reordered by the caller: `addi a0, s0, 0x14` + `li a2, 0x10`. Whether `0x20005960`
  compares or transforms them is the only open question (it gets `a0=buf16`, `a1=chip_ptr`, `a2=16`, returns
  nonzero on accept).
* On the **sending** side the status builder copies `[gp-3284]` to `body[0x0b..0x1a]` in order
  (`lhu 0,2,4,...,0xe(a2)` -> `sh 0xb,0xd,...,0x19(a5)`, `0x1fc8..0x2026`), so if `verify` is a plain
  byte compare the correct tail is exactly the 0x09 frame's `body[0x0b..0x1a]` in the same order. A byte/word
  reversal would have to be inside `0x20005960`.

---

## 3. Q3 — is there any response/ack/error frame from the 0x23 handler?

**No.** Every path of the RF handler (accept, verify fail, CRC fail, CHECK-2 fail) ends in the same epilogue:

```
2954: sw  s1, 0(s3)       ; s3 = ptr at gp-3780; *s3 = s1 = timer snapshot (last-RX timestamp)
2958: lwsp ra/s0..s8; addi16sp sp,0x40; ret
```
`0x2954` is reached from nearly every branch (it's the "store timestamp" entry); `0x2958` is the bare return
used by the early type filter. There is no buffer write of a status/ack, no msg-id echo, no response packet
built in `0x27c4..0x3400`. (The only writes in the handler are `*[gp-2496]+8 = new_id` and the dirty flag
`gp-1824 = 1` on success, plus the timestamp.) The `0x0a` frames seen on USB are the periodic config/ack
frames built at `0x21a0..0x2234` from the config struct, not a per-command reply; the dongle's USB ACK
(`0x4ccc..0x4d74`, type nibble `0xf`) is generated by the **dongle** for any valid USB frame and says
nothing about the tracker.

So a USB capture during a sweep will only show the dongle ACKs. The only observable evidence of tracker
side processing is: (a) the node id changing on success, or (b) the tracker going silent if the CHECK-2
table pointer is NULL and the verify ever passes (see §5 note). There is no "reject" frame to look for.

---

## 4. Q4 — resolving `0x20005960` by another route

* `firm_19=0x105a9`, `firm_18=0x101b9`, `firm_16=0x15d74`, `firm_15=0x15c94` — the header length field equals
  the file length in every image, so no image contains an appended second segment. No raw pointer to
  `0x20005960/54/B4` exists in any of them (no function-pointer table / overlay). The address is reached
  only by the three `auipc ra,0x2000x; jalr` call sites in the 0x23/CRC handler.
* `0x20005960` (f19), `0x20005954` (f18), `0x200057B4` (f16) sit in the same `0x2000xxxx` block that the
  dongle also calls (`0x200027E8`, `0x20002CAC`, `0x20002CD8`, `0x200035C8`). That block is not in any
  decrypted image and shifts with the firmware build — it is a separately-loaded/ROM library (same block
  that contains the 16-byte byte-compare at file `0x46B8`/`0x5870` code in the ILM region and the BLE/RF
  helpers). No way to read it from the firmware dumps.
* No AES S-box / rcon constants exist in firm_19 or the dongle (searched `63 7c 77 7b f2 6b 6f c5`,
  `52 09 6a d5 30 36 a5 38`); any AES/CMAC would be inside that library. The 0x23 caller itself contains no
  crypto constants — only `a0=&body[16]`, `a1=*[gp-3284]`, `a2=16`, and a `!=0` accept test.
* Hints about the 16 bytes: besides verify and the 0x09 status frame, the same 16 bytes are used at
  `0xba78..0xbb04` / `0xbd7c..0xbdd0`, where the code adds a 128-bit constant word-wise
  (`{0x3AE2C671, 0x3AE2CA59, 0x3AE2CE41, 0x3AE2D229}`) and hands a copy to a 0x2000xxxx routine; and at
  `0x1ec8..0x1f18` as a 12-halfword XOR pad for the `0x?e` IMU variant. So the buffer is a general 16-byte
  device key/ID, not dedicated to node-ID auth.
* `*(gp+0x386)` (CHECK-2 table pointer, `0xE0080B86`) is zeroed by the reset BSS clear
  (`0xE00800A8..0xE0080CC0`) and I found no store to it in the image; if it is still NULL when the verify
  first passes, the CHECK-2 loop at `0x2bb0` walks from 0 up to `0xE0080B92` and wedges the tracker for a very
  long time. The trackers stayed alive through both sweeps, which is consistent with **no frame passing the
  verify** (or with the slot being initialized by the library).

---

## 5. Q5 — what the dongle's RF TX path does to a forwarded `0x23` frame

Dongle host-frame path (base-0): `main` `0x38ac`; host frame buffer `[gp+0x109c]` (`EA EA|body|AF AF`), body
pointer stored in `*(gp-3752)`; pending flag `*[gp-3754]`.

* Tracker-target frames (`body[3]` 0..0xC7) at `0x48c4..0x48e4`: main ACKs the USB frame (`0x4ccc..0x4d74`),
  sets the pending flag (`0x51c4..0x51d0`, only if not already set), jumps to `0x498c` (per-slot state
  machine) and leaves the body untouched.
* RF TX side (`0x1f40..0x2056`): when `*[gp-3754] != 0` and `(body[3]+0x38)&0xFF > 0x36` (i.e. tracker target)
  it copies the 32-byte body from `u16[gp-1702]` to the RF TX buffer `u16[gp-1822]` (`0x1fe2..0x1ff4`) and
  clears the flag. Then:

```
1ffc: lb   a5, 0(a4)          ; body[0]
      andi a5, a5, 0xf
202c: lbugp a3, gp-3920
2030: lbugp s9, gp-3890
2034: lh   a5, 0(a3)          ; 16-bit seq counter
2038: sext.h a5
203c: addi a2, a5, 1
2040: sext.h a2
2044: sh   a2, 0(a3)          ; bump
2048: lb   a3, 1(a4)          ; body[1]
204c: andi a5, a5, 0xf
204e: andi a3, a3, -0x10
2050: or   a5, a3
2052: sb   a5, 1(a4)          ; *** body[1] = (body[1] & 0xF0) | (seq & 0xF) ***
2056: j    0x1f5c             ; timer-gated call 0x20002CAC = transmit
```

  So for a forwarded frame the **only changed byte is `body[1]` (low nibble)**; `body[0]`, `body[2..31]`
  are transmitted verbatim (the 4-byte RF header is separate). `body[1]` is never read by the tracker's
  0x23 handler (only its high nibble is checked in the RX pre-filter `0x2836`: `(body[1]>>4) <= 2`, which
  stays 0). No command-class-specific rewriting exists for the `0x2x` family.
* (For contrast, dongle-generated frames — `body[3]` in 0xC8..0xFE or nothing pending — take the `0x2008`
  path, which overwrites `body[0..5]`: `body[0]=0`, `body[1]=(old&0xF)`, `body[2]=lp[gp+0x380]`,
  `body[3]=0xFF`, `body[4..5]=0`. That is the broadcast path, not used for our frames.)
* `0x23` addressed to `0xC8` is consumed locally by the dongle handler and never forwarded (see DBG §1).

Also note the tracker's RX pre-filter in front of the dispatcher:
* `0x27f0..0x27fe`: per-slot table byte check (`lbu 0xd([gp+0x380] + (idx&0x3f)) != 0` → drop) — normal RF
  slot state;
* `0x2828..0x283c`: `(body[0]&0xF) <= 7` and `(body[1]>>4) <= 2` (0x23/0 passes);
* `0x2840..0x2852`: **rate limiter** — `if (0x6820 >= timer - *last_rx) { *last_rx = timer; return; }`.
  The timer at `0x80140200` is 16 MHz (the 0x18 builder gates its 60 Hz cadence at `0x1a54` with
  `0x412E0 = 266,976 ticks = 16.686 ms`), so 0x6820 = 26,656 ticks = **1.666 ms**. 25 ms spacing is safe;
  using 30–40 ms is still a good margin.

---

## 6. Concrete next things to try

**A. Cheap re-tries first (each is a 256-candidate sweep over `body[9]`, spacing 30–40 ms):**

1. `body[11]=0xED` with the CRC of §1.2 (`body[12..13]` changes with `body[16..31]`, only `body[9]` and
   `body[15]` vary across the sweep). Keeps everything else identical to the `0xEF` sweep.
2. `body[1]=0` (it is overwritten anyway), `body[2]=0x00` instead of `0xC8`, `body[4..5]=0x0001` (without
   the 0x8000 bit) — these are free fields and rule out any hidden dependency in the library/RF layer.

**B. Tail variants — in case `0x20005960` compares a derived/reordered 16-byte value** (same frame, only
`body[16..31]` and the CRC change; each variant needs its own 256-value CHECK-2 sweep):

| # | tail = |
|---|---|
| 1 | `chip` as-is (already tried; also try with `0xED`) |
| 2 | `chip[::-1]` (byte-reversed) |
| 3 | `b"".join(chip[i:i+4][::-1] for i in range(0,16,4))` (each 32-bit word byte-swapped) |
| 4 | `b"".join(reversed([chip[i:i+4] for i in range(0,16,4)]))` (word order reversed) |
| 5 | `chip` with the words in the order used by the 0xba78 code: `[(w + C) & 0xFFFFFFFF for w,C in zip(words,[0x3AE2C671,0x3AE2CA59,0x3AE2CE41,0x3AE2D229])]` packed LE (the "add-constant" transform the tracker applies to this buffer) |
| 6 | `chip` with only the per-node bytes kept (`chip[9:11]` repeated/zero-padded) — unlikely, skip unless other clues emerge |

**C. What would actually settle it:** the body of `0x20005960`. Options: dump the `0x2000xxxx` block from a
tracker (JTAG/ROM/RAM read), or obtain a working `SyncChangeNodeAddr` frame from a build where the app's
`update_node_id` works (the app string blob shows `SyncChangeNodeAddr.encode` would call
`_rf_cmd_crc16(payload, chip_id_format=True)` → the reference app's frame is the `0xED` layout with the
16-byte tail at `body[16..31]`); comparing that tail with the node's `0x09` chip-id bytes immediately shows
whether the expected 16 bytes are the raw chip id or a transform.

**D. Delivery check:** since the dongle path is command-agnostic and only modifies `body[1]`, if any
host→tracker command from `usb_writes_spawn3.txt` (e.g. `0x20` activate_node to a sleeping node) wakes the
tracker, the generic path works and the problem is the `0x23` payload/verify.
