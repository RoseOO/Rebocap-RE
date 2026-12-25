# Dongle host-node id (record+8) and the 0x23 sweeps — does host-node=7 break forwarding?

Date 2026-12-25. Static only (`decrypted/host_firm_10.bin`, `decrypted/firm_19.bin`, native report, captures).
Dongle/tracker addresses are base-0 file offsets (correct alignment for the dongle 0x48xx–0x4fxx region;
`analysis/host10.lst` was generated from 0x28 and is drifted there, so do not use it for these RVAs).
Companion to `decomp_nodeid_auth_report.md` (RPT), `decomp_nodeid_auth_debug.md` (DBG), `decomp_nodeid_next.md` (NEXT).

---

## 0. Answer in one paragraph

**No — the dongle host-node id (record+8 = 7) does not affect host→tracker forwarding and cannot explain the
failed 0x23 sweeps.** In the whole dongle image, record+8 is read in exactly two places: the `0x23` gate
(`0x4f38`) and the builder of the periodic **type-`0x0d` host-bound status frame** (`0x4b0e`, written to
`body[2]` of that frame, which goes to USB via `0x2f14`→`0x2ed4`, never to RF). The host→RF path
(`0x48c4..0x498c` in main, the RF TX ISR `0x1f40..0x2056`, and the RF transmit trigger at `0x17c4`) never
touches `[gp+0x378]` (record). Forwarded frames keep `body[0]`, `body[2..31]` verbatim (only `body[1]`'s low
nibble is replaced by a counter), and the tracker's 0x23 handler/prefilter never looks at the header or at
the dongle's host node. Host-node=7 only disables the dongle's own `0x23` handler (locked out as predicted)
and changes `body[2]` of the dongle's `0x0d` frames from `0xC8` to `7` (the native core treats nibble `0xd`
as "class 5 offline filler", so it is harmless). A power cycle keeps 7; no host command found resets record+8
to `0xC8` (see §2), but it is not needed for tracker node-ID changes.

---

## 1. Where record+8 is used (Q1)

`[gp+0x378]` is the 16-byte dongle record `{u32 magic 0x0EA3B8AC, u32 0x65A3768E, u8 host_node (+8),
u8 freq[4] (+9..+0xC), ...}` (same layout as the tracker's record). Summary of every `lbugp/lbgp 0x378(gp)`
reference in `host_firm_10`:

| RVA | field read | use |
|---|---|---|
| `0x16c4`, `0x1704` | `+9` (freq byte) | channel/frequency helper |
| `0x2dee` | whole record | flash persist (called from `0x2dd0`) |
| `0x3ef0..0x3f50` | magic/init | boot init: reads `0x8F000`; if magic != `0x0EA3B8AC`, writes defaults (`+8 = lb 0x7c(s3)`, `+9..+0xC = 0x0502F800`) and persists |
| `0x44fa`, `0x451c` | `+9`, `+4` | freq/channel helper |
| `0x4af6/0x4b02/0x4b0a` → `0x4b0e/0x4b12/0x4b16` | **`+8`**, `+4`, `+9..+0xC` | **type-`0x0d` frame builder** |
| `0x4f34/0x4f50` | **`+8`** | **`0x23` gate** |
| `0x5184/0x5188` | `+9..+0xC` | `0x13` frequency update |

No other instruction reads `+8`. In particular the forward path does **not**:

### 1.1 Forwarding path recap (host addresses 0..0xC7)

* main (`0x38ac`): valid `EA EA | body[32] | AF AF` host frame (USB OUT → `[gp+0x109c]`, callback `0x311c`)
  is ACKed to USB (`0x4ccc..0x4d74`) and a pending flag is latched (`0x51c4..0x51d0`, `*[gp-3754]=1`).
  `0x48c4..0x48e4`: if `body[3]` is **not** in `0xC8..0xFE`, it jumps to `0x498c` (per-slot state machine)
  and leaves the flag set — **no record access, no command filtering**.
* RF TX ISR (`0x1f40..0x2056`): when `*[gp-3754] != 0` and `(body[3]+0x38)&0xFF > 0x36` (body[3] 0..0xC7):
  copies 32 bytes from the pending body pointer (`u16[gp-1702]`) to the RF TX body buffer (`u16[gp-1822]`),
  clears the flag (`0x1fe2..0x1ff8`), then sets only `body[1] = (body[1]&0xF0) | (seq&0xF)` (`0x2048..0x2052`)
  and re-enters the timer-gated `0x20002CAC` call (`0x1f5c..0x1f84`).
* RF transmit trigger (`0x17c4..0x1804`): reads the counter at `gp-4096`, writes the channel word to
  `0x80100448`, sets bit0 of `0x80100444`; reads/writes only `body[1]` of `[gp-1822]`
  (`lhugp a2,gp-1822; lb a4,1(a2); ... sb a4,1(a2)`), **no record access**.
* Nothing here reads `[gp+0x378]`, `[gp+0x380]` (that byte at `0x2020` is only used in the *non-pending*
  dongle-generated broadcast path: `body[0]=0, body[1]&0xF, body[2]=lp[gp+0x380], body[3]=0xFF, body[4..5]=0`),
  or `body[2]` of the host frame.

### 1.2 The type-`0x0d` frame (the only place record+8 is visible)

Built every ~31 ms in main (`0x4860` -> `0x4ad4..0x4bc0`, period constant `0x7A120` = 500,000 ticks =
31.25 ms at 16 MHz), using the global temp pointer `s11` and the table at `0x20005A1C`:

```
4b0e: lb  s2, 8(a1)        ; s2 = record+8 (host node id)
4b12: lw  s3, 4(a0)        ; s3 = record+4 = 0x65A3768E
4b16: lw  s8, 9(a2)        ; s8 = record+9..0xC (freq)
4b1a: ori t0, t0, 0xd      ; type nibble d
4b42: sb  s2, 2(a5)        ; frame[2]  = host node id
4b46: sw  s3, 3(a5)        ; frame[3..6] = 0x65A3768E
4b4e: sw  s8, 7(a5)        ; frame[7..0xa] = freq
...   frame[0xb..0x1d] from table 0x20005A1C, frame[0x1e..0x1f] = 0x000a ...
4bc0: jal 0x2f14           ; queue 32-byte frame for USB IN (NOT RF)
```

`0x2f14` copies the 32-byte frame into the USB-IN ring `[gp-3736]` (`memcpy 0x55dc`) and the pending slot
`[gp+0x28]+2`, then sends it with `0x2ed4` (USB IN, `0x8010081c/824` FIFO). This is exactly the `0x0d`
frame family seen on USB in the captures, e.g.

```
0d 00 c8 8e 76 a3 65 00 28 50 00 a6 a6 9f 00 ff ff ff ff ff 00 00 ff 00 00 00 00 00 00 00 09 00
^type  ^body[2]=0xC8 == record+8 (the host node id seen on USB), body[3..6]=8e 76 a3 65 = record+4
```

So **record+8 is observable on USB**: after the live test changed it to 7, every `0x0d`/`0x2d`/`0x3d` frame
the dongle sends to the host should show `body[2]=7` (if a capture still shows `0xC8`, the dongle did not
change record+8). The native core classifies low nibble `0xd` as "class 5 offline/filler" (see
`decomp_native_report.md`, `0x150e1a`), so those frames with `body[2]=7` do not disturb node 7's state.
Trackers never receive the `0x0d` frame (only the USB-IN path uses `[gp-3736]`; and the tracker RX
pre-filter at `0x2832` rejects low nibbles > 7 anyway).

**Conclusion Q1:** record+8 = 7 does not stamp/alter/drop forwarded host commands. The generic path is
command- and record-agnostic; the tracker sees the same bytes it would have seen with record+8 = 0xC8
(except `body[1]` low nibble, which the tracker's 0x23 handler never reads).

---

## 2. Restoring the host node to 0xC8 / factory defaults (Q2)

* **`0x23`**: `0x4f40..0x4f54` clamps `body[14]` to `<= 14` (`bgeu 14, x` else `x=14`). Cannot set 0xC8.
  Worse, the handler is only reachable for `body[3] ∈ [0xC8,0xFE]` while it requires `body[3] == record+8`,
  so once record+8 is 7 the handler is permanently locked out.
* **`0x13` (freq)**: `0x5178..0x51b4` checks `body[10]==body[13]`, copies/clamps `body[10..13]` into
  `record+9..+0xC` and persists (`0x2dd0`). Does **not** touch `+8`.
* **`0x27`/`0x07` (low nibble 7, `0x4f6c`)** and **`0x13` / `0x43` / `0x53`**: no record+8 write.
* **Low-nibble-4 command (`0x04`? at `0x508c`)**: XOR-checks `body[0xa..0x1f]` and copies 16 bytes
  `body[0xa..0x19]` into a table at `[gp+0x428] + (body[0x1b]<<4)`; not the record.
* **Low-nibble-5 commands (`0x15`→`0x5280`, `0x25`→`0x4e18`, `0x35`→`0x5200`)**: the dongle's own firmware
  update/segment state machine (same family as the tracker OTA: start-new-segment / check-and-write /
  check-and-confirm). No code path there writes the 16-byte record at `0x8F000`; I found no erase/reset of
  `0x8F000` or `0x8E000` reachable from host commands.
* **Boot / power cycle**: `0x3eec..0x3f38` reads flash `0x8F000` into the record; if `record[0] == 0x0EA3B8AC`
  it is kept as-is. The only way the default is re-applied is if the magic at `0x8F000` is invalid — then
  `0x3f1c: lb a4, 0x7c(s3); 0x3f30: sb a4, 8(record)` and persist. There is no host command that
  invalidates/erases `0x8F000`, so **a power cycle keeps host node = 7**.
* **Factory reset**: no such handler exists in `host_firm_10` (the dispatcher only handles low nibbles
  3, 4, 5, 7; everything else falls to `0x48fc`).

**Practical consequence:** record+8 cannot be restored to 0xC8 over USB with the shipped dongle firmware.
It does not matter for tracker node-ID changes (see §1). The only lost feature is issuing `0x23` *to the
dongle* again (and the dongle's `0x0d` frames now carry `body[2]=7`). To confirm what the dongle currently
thinks its host node is, capture the USB stream and read `body[2]` of any `0x0d`/`0x2d`/`0x3d` frame.

---

## 3. Tracker RF RX prefilters and the 4-byte RF header (Q3)

`firm_19` RF receive handler (starts `0x27c4`, invoked per received RF packet; `s0` = `[gp+0x380]` RF packet
base, packet layout `[0..3]=RF header, [4..35]=body[0..31]`):

```
27de..27e8:  interrupt/flag latch (no frame data)
27ec: lb  a4, -0x7fa(0x80141)      ; hardware slot/channel index
27f0: lbgp s0, 0x380(gp)           ; RF packet/table base
27f4: andi a4, a4, 0x3f
27f8: add a4, s0
27fa: lbu a4, 0xd(a4)              ; per-slot table byte
27fe: bnez a4, 0x2958              ; nonzero -> return without processing
2806: lw  s1, 0x200(0x80140)       ; timer (16 MHz)
2812: lw  a3, 4(s0)                ; body[0..3] as a word
282a: andi a2, a3, 0xf             ; body[0] & 0xF
282e: lbu a5, 0xc(...)             ; per-slot byte
2832: bltu 7, a2, 0x2958           ; low nibble > 7 -> return (0x23 passes)
2836: bfoz a3, a3, 15, 12          ; (body[1] >> 4)
283c: bltu 2, a3, 0x2958           ; body[1] high nibble > 2 -> return (0 -> passes)
2840..2852: rate limiter: if 0x6820 >= timer - *last_rx { *last_rx = timer; return; }   ; 26656 ticks = 1.666 ms
2856..28dc: RF config/timer bookkeeping, then
28e0: lbugp s5, gp-2496            ; tracker config record
28e4: lbu  s7, 7(s0)               ; body[3] = target
28e8: lbu  s8, 8(s5)               ; tracker's own node id
28ec: lbu  s4, 4(s0)               ; body[0]
28f0: beq  s7, s8, 0x2b64          ; target == me -> dispatch (0x2b64 -> 0x324c for 0x23)
      ; else broadcast/misc path
```

* The **4-byte RF header (`pkt[0..3]`, i.e. bytes below `s0+4`) is never read** by the 0x23 path or the
  prefilters; it is generated by the shared RF library (channel word at `0x80100448`, trigger at
  `0x80100444` bit0, call `0x20002CAC`); the dongle's forwarding code only writes the 32-byte body buffer.
* `0x27f0`'s per-slot check uses the hardware slot index and the table at `[gp+0x380]`; it is the same for
  every host frame (0x20 activate, 0x41 RGB, 0x51 merge mode ...). If a tracker still streams and accepts
  those commands, the check passes for our frames too. Nothing there depends on the dongle's record+8.
* **Target check:** `pkt[7] == tracker's own config record+8` (the tracker's node id, 7), not the dongle's
  host node. The dongle's host node (7) is not present in the forwarded frame at all.
* Rate limiter is 1.666 ms (16 MHz tick, confirmed via the 60 Hz constant `0x412E0` in the 0x18 builder),
  so 25–80 ms spacing is fine.

**Conclusion Q3:** a signed `0x23` with `body[3]=7` is not dropped because the dongle host node is 7. The
pre-dispatch gates that apply are only: slot-table byte at `0x27fa` (same for all host frames), type nibble
`3 <= 7`, `body[1]` high nibble `<= 2`, the 1.67 ms de-dup gap, and `pkt[7] == 7`.

---

## 4. Host command whose effect is observable (Q4)

No tracker frame echoes the host command/msg-id (`0x0a` frames are the periodic config frames from
`0x21a0..0x2234`; the dongle's USB ACK at `0x4ccc..0x4d74` is generated by the dongle for any valid USB
frame, independent of the tracker). So the cleanest delivery check is an effect on the tracker itself:

**RGB LED (cmd 4, `0x41`)** — human-visible, reversible, uses the same generic forward path:
```
body[0]=0x41 (pkg_type=1, cmd=4), body[1]=0, body[2]=0xC8, body[3]=7 (node 7),
body[4..5]= msg_id LE (e.g. 0x8001 -> 01 80), body[6..28]=0, body[29..31]=R,G,B
```
For red (255,0,0), frame:
```
EA EA 41 00 C8 07 01 80 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00
      00 00 00 00 00 00 00 FF 00 00 AF AF
```
(i.e. body hex `4100c80701800000000000000000000000000000000000000000000000ff0000`). Confirmed encoder
example from the app: `4100c803038000000000000000000000000000000000000000000000000a141e` (node 3, RGB 10,20,30).
If the LED changes → host→tracker forwarding works for a target-7 frame → the 0x23 failure is in the
payload/verify, not delivery.

Other options:
* **Merge mode (`0x51`, cmd 5)** with the documented CRC (`0x5100c8030180...` example in
  `calibration_protocol.md`) — known to work via the bridge/calibrator; observable as an AHRS behaviour
  change in the app. Also traverses the same path.
* **`0x07` shutdown**: makes the tracker stop streaming (clearly visible in USB), but per DONGLE_NOTES a
  powered-off tracker needs a physical button press to wake — use only on a spare, not on node 7.
* For confirming the dongle host node itself: capture USB and read `body[2]` of the next `0x0d`/`0x2d`/`0x3d`
  frame (now expected to be `7`).

---

## 5. Where this leaves the 0x23 sweeps

The host-node=7 hypothesis is ruled out by the code: no forwarded host frame carries or is filtered by the
dongle's record+8. The sweeps reached (or would reach) the tracker with the exact bytes sent. The remaining
candidates are unchanged from NEXT: (1) `0x20005960` is not a plain 16-byte compare with the `0x09` chip-id
bytes (the only unread piece of code), or (2) an issue in the frame itself (e.g. CHECK-2 table sum / the
expected 16-byte value being a transform). Run the RGB test first to confirm delivery, then continue with
the `0xED`/tail-variant sweeps from NEXT.
