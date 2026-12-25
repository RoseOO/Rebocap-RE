# Node-ID 0x23 sweep failed — static post-mortem of the dongle forwarding path

Date: 2026-12-25. Static analysis only (no live dongle access, no processes touched).
Companion to `analysis/decomp_nodeid_auth_report.md` (**RPT**) and `analysis/decomp_nodeid_report.md` (**NID**).
All addresses below are file offsets / linked addresses (base 0), decoded with the Andes-aware disassembler
starting at 0 (`rv_xref.py` / base-0 listing), which is the *correct* alignment for `host_firm_10` in the
0x48xx–0x4fxx region (the pre-existing `analysis/host10.lst` was generated from 0x28 and is mis-aligned there).

---

## 0. TL;DR

1. **The dongle's `0x23` handler is a local host-node config command, not a forwarder.** It is only reached
   when `body[3]` is in **`0xC8..0xFE`** (`(body[3]+0x38)&0xFF <= 0x36` at `0x48d0..0x48e4`), it checks
   `body[3] == dongle record+8`, writes `record+8 = min(body[14],14)`, persists, and then jumps to
   `0x48fc`, which **zeroes the 32-byte body** and returns to the main loop. It never calls any RF/queue
   function. Frames with `body[3]` in `0..0xC7` (all tracker targets) never reach the `0x23` handler at all.
2. **Tracker-addressed host frames are forwarded by a different, generic path**: `main` (starts `0x38ac`)
   validates `EA EA | body[32] | AF AF`, sends an ACK to USB, and for `body[3] < 0xC8` leaves the pending
   flag set and goes to the per-node state machine (`0x498c`). The RF-TX side (`0x1f40..0x2056`) then takes
   the pending 32-byte body (`*[gp-3754] != 0`, body pointer from `u16[gp-1702]`) and for
   `body[3] ∉ [0xC8,0xFE]` copies it **verbatim** into the RF TX buffer `[gp-1822]`. So the signed frames
   with `body[3]=7` should have been forwarded to node 7 without needing any host-node change.
3. **The host-node dance in the live test was a no-op (and partly counter-productive):**
   * Phase 0 candidate `body[3]=0xC8`: routed to the dongle handler; if the dongle host node was `0xC8` this
     set it to **7**. Candidates `0..14` never touched the handler.
   * Phase 1 "prep" frames (`body[3]=8, body[14]=7`): `body[3]=8` is outside `0xC8..0xFE`, so they **cannot**
     reach the dongle handler and cannot "park the host node back to 7". They are simply forwarded to RF
     target 8 (harmless; ignored by node 7).
   * Signed frames (`body[3]=7`): also outside `0xC8..0xFE`, so they **cannot** have changed the dongle's
     host node to 8 either. After phase 0 the dongle host node should be **7**, not 8. If it really reads 8,
     that contradicts the code and needs to be re-checked (see §6). Also, because the handler requires
     `body[3] == record+8` while only accepting `body[3] ∈ [0xC8,0xFE]`, once record+8 is changed to a
     tracker id (0..14) the handler is effectively locked out — `0x23` on the dongle is a one-shot
     "0xC8 -> X" command.
4. **So the failure was almost certainly *not* "the dongle dropped the signed frames for lack of host node
   match"**. If the frames were delivered (most likely), the tracker rejected them at the 16-byte verify
   (`0x20005960`, the "signature") or the second checksum. The verify target is still the one piece we cannot
   read (outside the image).
5. **Corrected sequence:** drop the prep frames and the host-node dance; just send the signed frames with
   `body[3]=7` (directly to the tracker), sweeping `body[9]`, `body[11]=0xEF`, `body[12]=body[13]=0`,
   `body[16..31]=chip_id`, `body[15]=(0x23+sum(body[2..14]))&0xFF`. Before re-running, do a delivery check
   (a known-good tracker command to node 7) and, if possible, look for an ack/`0x0a` response to a
   deliberately wrong-signature frame to see whether the tracker is processing the frames at all.

---

## 1. Q1 — does the dongle actually forward `0x23` host frames after `0x4f34..0x4f60`?

### 1.1 The `0x23` handler ends in the idle loop, not in a forward

`host_firm_10` (base-0 decode):

```
4f20: andi  a2, a2, 0xf0
4f24: beqc  a2, 0x10, 0x5178        ; 0x13 freq
4f28: sbgp  s9, gp+-1842
4f2c: beqc  a2, 0x20, 0x4f34        ; 0x23
4f30: j     0x48fc                  ; other high nibbles -> drop/idle
4f34: lbgp  a2, 0x378(gp)           ; dongle host record
4f38: lbu   a2, 8(a2)               ; record+8 = host node id
4f3c: bne   a2, a3, 0x48fc          ; a3 = body[3]; must equal host node, else idle
4f40: lb    a5, 0xe(a4)             ; body[14] = new id
4f44..4f4e: clamp to 14
4f50: lbgp  s0, 0x378(gp)
4f54: sb    a5, 8(s0)               ; record+8 = new id   (RAM, immediate)
4f58: sbgp  s9, gp+-1842
4f5c: sw    a5, 0x2c(sp)
4f60: jal   0x2dd0                  ; persist record to flash 0x8F000
4f64: lwsp  s0, 0x34(sp)
4f66: lwsp  a5, 0x2c(sp)            ; a5 = new id
4f68: lw    a4, 0(s0)               ; a4 = body pointer
4f6a: j     0x48fc                  ; *** back to main's idle/state dispatch ***
```

`0x48fc` (reached by every handler end, drop and idle):

```
48fc..4918: sw zero, 0..0x1c(a4)    ; *** zero the 32-byte host body at a4 ***
491c: lb a4, 0(a5)                  ; a5 = a small index -> per-slot state byte (RAM at addr 0..)
...  state machine; a5 = new node id here, byte at addr 0..14 is parsed/updated ...
4980: sb 8, 0x143(0x80140...); j 0x47b0   ; back to main loop head
```

There is **no call to the RF/queue code** in the `0x23` handler path: the only call is `0x2dd0` (flash
persist), and the frame body is then zeroed at `0x48fc`. Compare the socket/other handlers: they also end
at `0x48fc`; host frames only reach RF through the pending-body mechanism below.

### 1.2 Who reaches the dispatcher at `0x4dd8`?

Only `0x48f8`. The gate is at `0x48c4..0x48f8` (main, after a valid `EA EA..AF AF` 36-byte host frame was
ACKed via `0x4ccc..0x4d7e`):

```
48c4: lwsp  a0, 0x20(sp)            ; ptr to pending/active byte (global at gp-3754)
48c6: lb    a5, 0(a0)
48ce: beqz  a5, 0x498c              ; no frame pending handling -> per-slot state machine
48d0: lwsp  a1, 0x34(sp)            ; struct whose [0] = body pointer
48d2: li    a2, 0x36
48d6: lw    a4, 0(a1)               ; a4 = body
48d8: lbu   a3, 3(a4)               ; a3 = body[3] = target
48dc: addi  a5, a3, 0x38
48e0: andi  a5, a5, 0xff
48e4: bltu  a2, a5, 0x498c          ; if 0x36 < (body[3]+0x38)&0xff -> 0x498c
48e8: lw    a1, 0x20(sp); li a2, 0xC8
48f0: sb    zero, 0(a1)             ; clear the pending flag (dongle-local frame)
48f4: sbgp  s9, gp+-1842
48f8: beq   a3, a2, 0x4dd8          ; body[3] == 0xC8 -> dongle command dispatcher
      ; fallthrough to 0x48fc with a5=(body[3]+0x38)&0xff
```

`0x48e4` is taken (→ `0x498c`) unless `(body[3]+0x38) & 0xFF <= 0x36`, i.e. unless
**`body[3] ∈ [0xC8, 0xFE]`**. Consequences:

* The dispatcher `0x4dd8` (and therefore the `0x23` handler) is **only reachable for `body[3]` in
  `0xC8..0xFE`** (the dongle/OMNI range; `0xC8` = FULL_BODY_HOST_NODEID).
* For `body[3]` in `0..0xC7` (all real trackers) the code jumps to `0x498c` with `a5 = body[3]+0x38`, a
  per-node slot state byte (indexed into low RAM, 0x38..0x46), and **leaves the pending flag set** so the
  RF-TX side can forward the frame.
* At `0x48f8` `a3` is compared to `0xC8`, so the only frames that ever enter `0x4dd8` in practice are
  those with `body[3] == 0xC8`; the `0x4f3c` check against `record+8` therefore only passes while
  `record+8 == 0xC8`. After one accepted `0x23` sets `record+8` to 0..14, no further frame can satisfy both
  `body[3] ∈ [0xC8,0xFE]` and `body[3] == record+8`. (The other dispatcher commands, e.g. `0x27` wake_up at
  `0x4f6c`, do not compare `record+8`; only `0x23` does.)

### 1.3 The generic host→RF forwarding path

* Host frame reception (USB OUT): callback at `0x311c..0x3154` copies up to `0x24` bytes of the OUT packet
  into the frame buffer `[gp+0x109c]` (template check at `0x4ccc`: `[0]==[1]==0xEA`, `[0x22]==[0x23]==0xAF`).
* `main` (0x38ac) link: `[sp+0x38] = [gp+0x109c]` (frame start, `0x4394/0x43a2`), body pointer = frame+2
  stored into `*(gp-3752)` (`0x4410`, that struct is `[sp+0x34]`), `[sp+0x20] = [gp-3754]` (flag/state ptr).
* After the host-frame ACK (`0x4d74` → `0x2ed4` = USB IN send of the `AE AE` reply built at `[gp+0x4c]`):
  for target `0..0xC7` main runs `0x498c` (per-node state machine) **without clearing the pending flag**.
* RF TX side (`0x1f40..0x2056`, reached from the timer/BLE event at `0x1f88..0x1fac`):

```
1fb4: lbgp  a2, gp-3754             ; ptr to pending flag
1fbc: lb    a5, 0(a2); beqz a5, 0x2004   ; nothing pending -> build dongle's own frame
1fc6: lhugp a5, gp-1702             ; a5 = 16-bit pointer to pending body buffer
1fca: lb    a3, 3(a5)               ; a3 = body[3]
1fd2: addi  a3, a3, 0x38; andi a3, 0xff
1fda: lhugp a4, gp-1822             ; a4 = 16-bit pointer to RF TX buffer
1fde: bgeu  a1(0x36), a3, 0x2008    ; body[3] in 0xC8..0xFE -> dongle-generated frame instead
1fe2..1ff4: copy 8 words (32 bytes) from a5 to a4, zeroing the source
1ff8: sb    zero, 0(a2)             ; clear pending flag
1ffc: lb    a5, 0(a4); andi 0xf
202c..2052: header byte 1 low nibble = body[0]&0xf, bump a sequence counter, j 0x1f5c
1f5c..1f84: timer-gated call 0x20002CAC (the shared 0x2000xxxx RF/BLE library) = transmit
```

So host frames addressed to a tracker are forwarded **verbatim** (32-byte body, only the RF header type nibble
and a sequence counter are set at `0x202c..0x2052`). The tracker receives `pkt[4..35] == body[0..31]`, so
`pkt[7]=body[3]=7`, `body[10]` at `pkt[14]` etc. — the offsets assumed in RPT are right.

**Caveat / confidence:** the `u16[gp-1702]` / `u16[gp-1822]` pointers are 16-bit, so the pending-body buffer
and RF-TX buffer live in low memory (0x0000..0xFFFF; this firmware also uses low RAM addresses 0x00..0x46 as
the per-slot state array, and code is linked at 0 via a flash/ILM window). I could not fully identify where
`u16[gp-1702]` is initialised, so I cannot 100% exclude that this RF-TX path only ever carries a subset of
frames. But structurally it is the only host→RF path, it is not command-filtered, and it explicitly tests
`body[3]` to decide "host frame to forward" vs "dongle frame".

---

## 2. Q2 — `0x2dd0` persist, timing, and when record+8 changes

* `record+8` is written **immediately in RAM** at `0x4f54`, before `0x2dd0` is called.
* `0x2dd0` is a 16-byte flash save of the dongle record to slot `0x8F000` (calls `0x2930` then the flash
  write function pointer at `[gp+0x188+0x1f0]` with `a0=0x8F000, a1=0x10, a2=record` (`0x2dd0..0x2dfa`)).
  It is a normal flash write (single page, no ACK to the host from this call); it does not send anything to
  RF and does not touch the RF path. A flash page write typically takes a few ms; `[gp+0x23]` is only lost
  if the dongle is reset during it.
* Nothing in the `0x23` handler is asynchronous. 20-35 ms spacing is far above the processing time of the
  handler; the only rate limit in the generic forward path is the single-slot pending mailbox (next section),
  not the persist.
* Note again: for the user's phase-1 frames (`body[3]=7` or `8`) `0x2dd0` is never called at all.

---

## 3. Q3 — is 15-20 ms too fast, and can "prep" frames clobber the tracker?

* **Tracker side rate:** the `0x23` handler is a straight-line function in the RF receive dispatch
  (`firm_19:0x27c4..0x33xx`, `0x324c` handler, called from `0x2b64/0x2b70`). It has no time window, no
  state machine and no persistence wait in the receive path; the record save is deferred via the dirty flag
  `gp-1824` (`0x2f62`) and done later by the periodic routine at `0xc8d0`. Sub-50 ms spacing is not a
  problem for the tracker.
* **Dongle side mailbox:** the pending host frame is a single slot (`[gp-3754]` flag + one body buffer). If
  a new USB OUT frame arrives before the RF-TX event consumed the previous one, the buffer is overwritten
  (the USB OUT callback `0x311c` only checks the length word, not the pending flag). At 15-20 ms and a
  1-2 ms RF-TX tick this is unlikely for most candidates, but it is a possible source of occasional loss —
  it cannot explain all 256 failing.
* **Prep frames (`body[3]=8, body[10..13]=0, body[14]=7, body[15]=checksum, body[16..31]=0`):**
  * dongle: `body[3]=8` is not in `0xC8..0xFE` → dongle-local `0x23` handler not invoked; frame is forwarded
    to RF target 8 and ignored by node 7.
  * if it were delivered to a tracker with id 8: `body[10]=0 != 0xAE` → CRC16 alternate path:
    `0x2c10..0x2c6c` computes CRC16 over the packet and compares with `body[0x1e]|body[0x1f]<<8` (=0).
    On mismatch it falls to `0x2c70`: `bnez t3/t1` false (both 0) → `0x2c78`: `a5=0xa; s4==0x23` →
    `0x2b94`: `body[10]==body[13]` (0==0) → `0x31ec`: bit7 checks, then scans `body[0x16..0x1d]` for any
    nonzero; all zero → `0x3414`: `body[0x10]` must be in `0x45..0x7c` or `0xAF`; it is 0 → reject at
    `0x3434 -> 0x2ba4` (a0=0 → CHECK2 → epilogue `0x2954`). **No state change, no clobber.**
  * The phase-0 candidate `body[3]=7` frame has the same shape and is likewise a harmless reject on node 7.
* Conclusion: the prep frames cannot have reset or damaged anything; they only consumed RF airtime and USB
  mailbox slots. The 15 ms prep→signed gap is not a problem either.

---

## 4. Q4 — re-examining the verify and the fields on the `0xEF` path

What the `0x23` handler actually checks in `firm_19` (corrected, see RPT §2.1):

| step | code | condition |
|---|---|---|
| range | `0x324c/0x3256` | `body[3] <= 14`, `body[14] <= 14` (target/new) |
| CHECK 1 | `0x325a..0x3280` | `body[15] == (0x23 + Σ body[2..14]) & 0xFF` |
| envelope | `0x3284..0x32a0` | `body[10] == 0xAE`, `body[11] ∈ {0xED, 0xEF}` |
| `0xED` branch | `0x3300..0x3368` | CRC16 (poly 0x1021, over most packet bytes, skipping indices) must equal `body[12]\|body[13]<<8`, then falls to the verify |
| `0xEF` branch | `0x32a4..0x32b0` | only `bit7(body[12])==0` and `bit7(body[13])==0`; no CRC, no other use of `body[12..13]` |
| verify 1 | `0x32b4..0x32cc` | `verify(body+0x14, *[gp-3284], 0x10) != 0` (target `0x20005960`); 0 → reject |
| dispatch | `0x32d0 -> 0x2b74 -> 0x2904 -> 0x2b04 -> 0x2ba4` | body[0]&0xf == 3 path (match only) |
| CHECK 2 | `0x2ba4..0x2bc4` | `body[15] == (0x23 + Σ12 table[*(gp+0x386)..gp+0x392]) & 0xFF`; fail → `0x2954` (ack, no change) |
| high nibble | `0x2bc8..0x2bd8` | `a0 != 0`; `(body[0]&0xf0)==0x20` → `0x2f28` |
| target again | `0x2f28` | `body[3] == current node id` |
| verify 2 | `0x2f2c..0x3240` | `body[10]==0xAE` → `verify(...)` again; nonzero → apply |
| apply | `0x2f38..0x2f66` | `new = min(body[14],14)`; `*[gp-2496]+8 = new`; dirty flag `gp-1824=1`; ack |

* **`0xED` vs `0xEF`**: `0xED` = "CRC16 + verify"; `0xEF` = "no CRC, only bit7 clear, + verify". Both run
  the identical verify and the identical CHECK2/apply. There is **no access-code check** in this handler;
  `body[4..9]` (msg id + 4 free bytes) and `body[12..13]` on the `0xEF` path are not inspected. `0xEF` with
  `body[12]=body[13]=0` is the right choice (the test used that).
* **Verify:** `0x20005960` lies in the shared `0x2000xxxx` library (same region the dongle calls at
  `0x20002CAC/0x20002CD8/0x200027E8/0x200035C8` for its BLE/RF stack), which is **not in the decrypted
  image**. Its three arguments (`a0=body+16`, `a1=*[gp-3284]`, `a2=16`) and boolean result (nonzero=match)
  are consistent with a constant-time 16-byte `memcmp`, but a keyed transform (e.g. AES-based) with the same
  signature is not excluded. Nothing else in the handler gives a clue (no output buffer, no other inputs).
  If the frames were delivered, this is the prime suspect.
* One more possibility to keep in mind: `*(gp+0x386)` is in BSS (`0xE0080B86`); I could not find the code
  that initialises it. If it were left NULL, the CHECK2 loop would run from address 0 to `0xE0080B92` and
  hang the tracker on the first frame that passes the verify — it did not hang, which would be consistent
  with **no frame passing the verify** (or with a sane table pointer). Not conclusive, but it means the
  CHECK2 sweep is only exercised once the verify passes.

---

## 5. Q5 — the `body[3] == record+8` gate, and what `0x23` is on the dongle

* The gate is at `0x4f34..0x4f3c` (before any write/forward): `record+8` is compared to `a3 = body[3]`.
* The write `record+8 = clamp(body[14])` (`0x4f54`) and `0x2dd0` persist happen **only after** the gate
  passes. Then control returns to `0x48fc` (body zeroed); there is no forward.
* The dispatcher is reached only for `body[3] ∈ [0xC8,0xFE]` (see §1.2). So the dongle's `0x23` is:
  "if target is 0xC8-range and equals my host-node id, set my host-node id to body[14] and persist; done."
  It is **not** the mechanism by which a tracker's node ID is changed. A tracker's node ID can only be
  changed by a `0x23` body addressed to the tracker (`body[3] = OLD_ID`), which the dongle forwards
  generically (via the pending-body/RF-TX path in §1.3) and does not process locally.
* That also means the dongle host-node id is **not** a precondition for forwarding a tracker-addressed
  `0x23`: the forwarding path at `0x1fb4` looks only at `body[3]` being `< 0xC8`.

**Why the user saw "dongle host node now 8":** the code cannot produce that from the phase-1 frames
(`body[3]=7/8` never reach the handler). If it really is 8, check how it was measured; likely candidates:
it was already 8 before the test (e.g. the factory/flash record at 0x8F000 was never 0xC8, so phase 0's
`body[3]=0xC8` candidate never matched and nothing changed), or the "host node" being read is another
field. The host-node value is not visible over USB directly; the dongle only uses it in its own RF sync
packet and in the `0x23` gate.

---

## 6. Corrected frame sequence and concrete next diagnostics

### 6.1 Corrected `0x23` sweep (no host-node dance, no prep frames)

```
EA EA | body[32] | AF AF            (to EP 0x05, 36 bytes)
body[0]=0x23  body[1]=0x00  body[2]=0xC8  body[3]=OLD_ID (7)
body[4..5]=msg_id (0x8000|seq), body[6..8]=0
body[9]=x  (x = 0..255; the only byte swept)
body[10]=0xAE  body[11]=0xEF  body[12]=0x00  body[13]=0x00
body[14]=NEW_ID (8)
body[15]=(0x23 + sum(body[2..14])) & 0xFF      ; recomputed for each x
body[16..31]=CHIP_ID = node 7's body[0x0b..0x1a] from a 0x09/0x19 frame
```

The dongle forwards these to RF target 7 (verified path in §1.3); the tracker applies the change on the one
candidate where `sum(body[2..14]) == sum12(table)`. Send at ~20-30 ms spacing, single frames.

### 6.2 Diagnostics if it still fails

1. **Delivery check (do first, cheap):** send a known-good tracker-targeted host command to node 7 with an
   observable effect, e.g. `0x20 activate_node` (target 7, 22-byte payload all zero or the app's payload from
   `usb_writes_spawn3.txt`) after the tracker is silent, or `0x21` gyro-cal and watch for the ack/`0x0a`
   frames. If that does not arrive either, the generic host→RF path has an additional gate (then look at
   `u16[gp-1702]`/the pending mailbox in a live USB capture); if it does, forwarding works and the problem is
   the `0x23` payload.
2. **Ack probe for the verify:** send one `0x23` frame to node 7 with a deliberately wrong tail (e.g.
   `body[16..31]=0`) and a distinctive `msg_id`, and watch the USB IN stream for an ack/config frame from
   node 7 correlated with that msg id. Every handled RF frame stores an ack (`sw s1,0(s3)` at `0x2954`)
   regardless of accept/reject, so if the dongle surfaces such an ack you can tell "tracker received and
   rejected" from "never arrived" without changing state.
3. **If delivery is confirmed and the correct chip-ID tail still never applies**, then `0x20005960` is not a
   plain compare with `body[0x0b..0x1a]`. The only ways forward are then: (a) find/read the `0x2000xxxx`
   library (ROM/RAM dump of the tracker, or the same library blob inside a Rebocap firmware package if one
   contains it), or (b) capture a valid `SyncChangeNodeAddr` / `MsgSyncChipAndManufactor` frame from a
   working app build and compare `body[16..31]` with the node's `0x0b..0x1a`.
4. Before any further `0x23` testing, confirm the dongle host-node state. If it is 7 (as predicted) the
   `0x23`-to-0xC8 path is locked out until the dongle record is reset; this does not matter for tracker
   forwarding, which does not use it.

### 6.3 What is *not* the cause (ruled out statically)

* the CHECK-2 sweep direction/range (any 8-bit table sum is hit by sweeping `body[9]`; wrong candidates are
  silently dropped with no state change);
* `0xEF` vs `0xED` (both are valid; `0xEF` skips only the CRC16);
* `body[4..9]` / `body[12..13]` values (not inspected besides the `body[4..5]` msg-id sign bit at `0x2b74`);
* the 15 ms prep→signed gap (no time window in the handler; persist is only triggered for dongle-local
  frames);
* the prep frames clobbering the tracker (they fail CRC16/format checks and are rejected with no write).
