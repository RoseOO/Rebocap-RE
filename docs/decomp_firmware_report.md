# Rebocap tracker (`firm_19`) and dongle (`host_firm_10`) firmware — static RE report

Date: 2026-12-25  
Scope: `decrypted/firm_19.bin` (v19, 66,985 B), `decrypted/host_firm_10.bin` (v10, 23,233 B),
cross-checks against `firm_18.bin`, `host_firm_9.bin` and the raw dongle captures in `analysis/`.
Static analysis only; no device or app process was touched.

Helper scripts written for this analysis (all in `analysis/`):

| script | purpose |
|---|---|
| `decomp_lib.py` | capstone wrapper (RV32 + C) |
| `decomp_riscv.py` | alignment-aware RISC-V decoder **with Andes AndeStar V5 custom instructions** (`edecode` layer: `lbugp/lhgp/swgp/sbgp`, `bfos/bfoz`, `beqc/bnec/bbs/bbc`, `lea`) |
| `decomp_disasm_all.py` | full-image `.lst` dumper (base 0) -> `firm19.lst`, `firm18.lst`, `host10.lst`, `host9.lst` |
| `decomp_consts.py` | resolve `lui 0x2001x` + `flw` literal-pool float constants |
| `decomp_xrefs.py`, `decomp_findaddr.py`, `decomp_findabs.py` | call/auipc/lui xref finders |
| `decomp_float_regions.py`, `decomp_scan_sh.py` | code-pattern scanners |
| `wiggle_quat_stats.py`, `wiggle_flip_dump.py`, `wiggle_flip_blocks.py`, `wiggle_flip_corr.py`, `wiggle_signmap.py`, `wiggle_header_stats.py` | capture analysis of the 0x18 stream / sign flips |
| `stream_compare.py`, `stream_types_dump.py` | per-type frame structure dumps |
| `firm_diff_ranges.py` | block-level firmware diff |

---

## 0. TL;DR

* **The 0x18 quaternion is fused on the tracker.** `firm_19` contains a full single-precision
  AHRS/fusion implementation (sqrt, normalise, cross products, quaternion rotation, sin/cos/atan2,
  accel-norm gating, gyro-bias auto-cal). The quaternion is scaled by **30000.0**, converted with
  `fcvt.w.s rtz`, sign-extended with Andes `BFOS` (`sext.h`) and stored as int16 into a **256-entry
  ring table in RAM** (`gp-4048 = 0xE007F7C4`).
* **The 0x18 packet is assembled by a slot-scheduler-driven function at `0x19dc`** (ILM copy/alias
  region, linked at file offset = address). It builds the 32-byte body directly in the RF TX buffer
  at `gp+0x480 = 0xE0080C14`: type nibble `8` (+ optional bit4 / bit7 → `0x18/0x08/0x98`), counter
  nibble, node id, **accel/mag = averaged int16 sums divided by a sample count**, **quaternion =
  4 int16 copied from the ring table**, plus 3 further int16.
* **The sign flips are not an RF-transport or dongle artefact and not a packing bug.** In the
  captures each scalar (w/x/y/z, ax/ay/az, mx/my/mz) flips sign **independently**, the flipped value
  is an exact two's-complement negation of a smoothly evolving magnitude, and *accel and mag flip
  just as often as the quaternion*. That can only be produced by the tracker's own data production
  before/while the 0x18 body is assembled (per-axis sign multiplier or signed-sample reconstruction).
  The exact instruction that introduces the negated value was **not** located; what was ruled out
  and what remains is documented in §5.
* **0x09 in v10 = 0x19 in v9, 0xE9 = 0xF9, 0xED = 0xFD**: these are status/config records
  (~40 Hz, 2 of every 3 IMU slots), *not* IMU data. The renumbering is the tracker firmware
  clearing **bit 4** of the type byte for the status family; the dongle forwards the 32-byte body
  and only masks bit 4 locally when classifying (`andi a5,a5,0xef; beq a5,0xe9`).
  The dongle does **not** transform the IMU payload.
* **v19 vs v18**: a full rebuild (different code layout, ~1 KB larger, half the 32-byte code blocks
  moved). v19 introduces new fusion constants (`cos 3° = 0.99863`, `0.96945`, `1/70 = 0.014286`)
  and clears bit 4 on status frames; the 0x18 builder is structurally the same.
* Capture notes correction: `body[3]` of 0x18 is **not** a frame counter — it is a 47..85 range
  link-quality/RSSI-like value. The counter is the **low nibble of `body[1]`** (mod 16, straight
  from the builder). The upper nibble of `body[1]` is a small tag (mostly 0/1, sometimes 2).

---

## 1. Image layout, addressing and tooling notes

* Image header: 40 bytes (`0x00..0x27`), reset code at file offset `0x28`. **Code is linked at
  address 0 (file offset == linked address)** for the normal code; reset code copies two small
  sections to ILM at `0xE0000000` (`src - 0x1D0` and `src - 0x218`), and calls ILM helpers through
  `auipc ra, 0xdfff? ; jalr` (targets `0xE000xxxx`). `gp` is set to **`0xE0080794`**.
* **Float literal pools**: `lui r, 0x2001x` + `flw`/`lw` addresses `0x2000xxxx` map to **file offset
  `0xxxx`** (e.g. `lui a5,0x20010; flw fa5,-0x3d0(a5)` -> `0x2000FC30` -> file `0xFC30` = `1e-7`).
* **Andes V5 custom instructions**: ~1500 32-bit words in `firm_19` are not standard RISC-V and
  capstone 5.0.7 reports them as invalid. They were decoded with the encodings from Renode's
  `Andes_AndeStarV5Extension.cs`:
  * `LBGP/LBUGP/LHGP/LHUGP/LWGP/SBGP/SHGP/SWGP` — GP-relative loads/stores (these dominate the
    tracker code, e.g. `lbugp a1, 0xfffff030(gp)` = load from `gp-4048 = 0xE007F7C4`).
  * `BFOS/BFOZ` — bit-field extract/insert *and* sign/zero-extension idioms:
    `bfos rd,rs,15,0` = `sext.h`, `bfos rd,rs,7,0` = `sext.b`, `bfoz rd,rs,0,7` = `(rs&1)<<7`,
    `bfoz rd,rs,3,10` = `(rs&0xff)<<3`.
  * `BEQC/BNEC/BBS/BBC` — compare-with-constant / bit-test branches (the `beqc r, K, off` in the
    listings are printed with *decimal* K), `LEA.*`.
  Without this layer the packet-builder code is unreadable — `.byte`/`INVALID` noise was the reason
  earlier sweeps looked desynchronised.

---

## 2. Tracker v19 — the 0x18 packet builder (`fcn.000019dc` … `0x2250`)

`0x19dc` is a scheduler + builder function entered from the RF/TX path. First part (`0x19dc..0x1b20`)
increments a 4-bit slot counter and compares it against `(phase+13)%15`, `(phase+14)%15`, `phase`
(computed with the classic `0x88889` magic multiply) to decide whether this slot sends an IMU frame
(type nibble 8), a status frame (nibble 9, §3) or a config frame (nibble 0xa). This gives the
observed 3:2 ratio of IMU (60 Hz) to status (40 Hz) frames.

### 2.1 Type byte and header (`0x1c64..0x1d40`)

```
# a2 = RF TX buffer = lbgp 0x480(gp) = 0xE0080C14
1cbc: lbgp   a2, 0x480(gp)
1cc4: lh     a5, 0(a2)          ; word0 = [type][body1]
1cc8: andi   a5, a5, -0x10
1cca: ori    a5, a5, 8          ; type low nibble = 8
1cce: sh     a5, 0(a2)
1cd2: lh     a5, 0(a2)
1cd8: andi   a5, a5, -0x61      ; clear bits 5,6
1ce0: lbugp  a5, -3972(gp)      ; flag byte
1cec: seqz   a5, a5             ; bit4 = (flag == 0)
1cf2: slli   a5, a5, 4
1cf4: or     a5, a5, a0
1cf8: sh     a5, 0(a2)          ; -> 0x18 or 0x08
...
1d08: bfoz   a6, a6, 8, 11      ; bits 11:8 = (counter & 0xf) << 8  -> body[1] low nibble
1d14: sh     a5, 0(a2)
1d20: lhu    a6, 0(a0)          ; counter word
1d24: bfoz   a5, a5, 11, 0
1d28: sh     a5, 0(a2)
1d2c: sb     a1, 2(a2)          ; body[2] = node number
...
1de0: lbugp  a1, -3916(gp)      ; flag byte
1de4: lb     a0, 0(a1)
1dec: bfoz   a0, a0, 0, 7       ; (flag & 1) << 7
1df0: andi   a5, a5, -0x81
1df4: or     a5, a5, a0
1df6: sh     a5, 0(a2)          ; bit7 of type -> 0x98 / 0x88
```

Cross-check with the captures (v9, dongle fw9): the same family shows up as `0x18` (normal),
`0x08`, `0x98`, `0x88` — exactly the four combinations of bit4/bit7 that this code produces.
`body[4:6]` is always 0 and comes from the buffer area not written here.

### 2.2 Accel and mag: averaged int16 (`0x1d3c..0x1dc0`)

```
1d42: lbugp  a5, -3444(gp)      ; pointer to accumulate struct:
1d4e: lw     t5, 0x24(a5)       ;   count
1d56: lw     t4, 0x0(a5)  lw t3, 4(a5)  lw a7, 8(a5)
1d68: lw     a7, 8(a5)    lw s1, 0xc(a5) lw t2, 0x10(a5) lw t0, 0x14(a5)
1d62: lw     a6, 0x18(a5) lw a0, 0x1c(a5) lw a1, 0x20(a5)
1d5e: div    t4, t4, t5   ... (13 signed divisions by count)
1d84: sh     t3, 0x0e(a2)       ; ax = sum0/count
1d90: sh     a5, 0x10(a2)       ; ay
1d9c: sh     a6, 0x12(a2)       ; az
1da8: sh     a5, 0x14(a2)       ; mx
1db4: sh     a1, 0x16(a2)       ; my
1dc0: sh     a5, 0x18(a2)       ; mz
       (three more sums/count -> *t6, another output buffer)
```

So bytes `0x0e..0x19` of the body are **means** of accel and mag accumulators, `sext.h` applied
after each division. This matches the 0x18 layout (accel 14..19, mag 20..25).

### 2.3 Quaternion: 8-byte lookup in a RAM ring table (`0x1e02..0x1e60`)

```
1e02: lb     a0, 0(a5)          ; a5 = gp-3832 ; index byte (0..255)
1e06: lbugp  a1, -4048(gp)      ; table base 0xE007F7C4
1e0a: bfoz   a0, a0, 3, 10      ; (a0 & 0xff) << 3      ; entry*8
1e0e: add    a0, a0, a1
1e10: lh     a0, 0(a0)   ; sext.h ; w
1e18: sh     a0, 6(a2)
1e1c..1e32:  lh 2(a0) -> sh 8(a2)   ; x
1e36..1e48:  lh 4(a0) -> sh 0xa(a2) ; y
1e4c..1e5e:  lh 6(a0) -> sh 0xc(a2) ; z
```

The table (`gp-4048`, 256 entries × 4 int16) is written by the fusion task:

```
9d40: lb     s8, 0(s5)          ; byte at s5 (next write offset - 1)
9d46: addi   s8, s8, 1
9d56: add    s8, s8, s2         ; s2 = lbgp -4048(gp)  (loaded at 9a0a)
9d84: flw    fa4, 0xdc4(a0)     ; 30000.0f  (0x2000FDC4)
9d8a: fmul.s fa4, fa4, fa1      ; q.w * 30000
9d96: fcvt.w.s a5, fa4, rtz
9da2: bfos   a5, a5, 15, 0      ; sext.h
9da6: sh     a5, 0(s8)          ; w
9db6/9dbe/9dc6: sh -> 2(s8), 4(s8), 6(s8)   ; x,y,z
```

(second copy of the same conversion at `0xa360..0xa41c` after normalising the quaternion by its
norm `fs10`, then `j 0x9d80`.) The negative-value handling is the plain `bfos/sext.h` of the
`fcvt.w.s` result — no negation, no saturation.

### 2.4 The last 6 bytes

```
1e6c..1ea0: lh 0/2/4(a6) -> sh 0x1a(a2), 0x1c(a2), 0x1e(a2)   ; 3 more int16 from gp-3840
```
In every received 0x18 frame bytes `26..31` are a **per-node constant identical across captures
and across tracker/dongle firmware versions** (node 0: `33 33 34 32 03 00`, nodes 1/2/4:
`33 33 34 0a 00 00`, nodes 3/7: `33 33 34 09 00 00`; note the ASCII "334"/"342" hub suffix).
The same per-node 6 bytes appear in the dongle's own 0x19/0x09 status frames and are unchanged
between dongle fw9 and fw10, so they are most likely stamped by the dongle/session layer; the 3
int16 the tracker puts at 0x1a/0x1c/0x1e are either overwritten there or are part of a
tracker-side "hub id" constant. This does not affect the IMU fields (quat/accel/mag end at body
byte 25).

### 2.5 Second, XOR-obfuscated IMU variant (`0x1ee4..0x1f18`)

```
1eb6: lh     a5, 0(a2)
1eba: andi   a5, a5, -0x10
1ebc: ori    a5, a5, 0xe          ; type low nibble = 0xe
1ec0: sh     a5, 0(a2)
...
1ef0: lh     a4, 0(a1)            ; body[6 + 2*i]
1ef4: lh     a6, 0x1e(a2)         ; key1 = body[30:31]
1ef8: add    a0, a7
1efa: lh     a0, 0(a0)            ; key2 = *(int16*)(a7)
1efe: xor    a4, a4, a6
1f04: xor    a4, a4, a0
1f06: sh     a4, 0(a1)            ; loop i = 0..N over the vector words
```

So the tracker also has a *deliberately obfuscated* IMU packet (type `0x?e` / `0x8e` / `0x9e`):
the int16 vector words are XORed with a 16-bit key stored in the body itself plus a per-node key.
This is an encoding variant, not something the 0x18 stream uses (0x18 values are plain int16).
Worth knowing if a capture ever shows `0x?e` frames.

### 2.6 Status frame builder (`0x1f4a..0x20a2`, type nibble 9 → `0x09`/`0x19`/`0xF9`/`0xE9`)

```
1f4e: lh     a2, 0(a5)
1f52: andi   a2, a2, -0x10
1f54: ori    a2, a2, 9            ; type low nibble = 9
1f58: sh     a2, 0(a5)
1f60: andi   a2, a2, -0xe1        ; clears bits 5..7, keeps bit4 as-is
1f68: sb     a1, 2(a5)            ; node
1f70: sh     a2, 9(a5)
1f78..1fc0: byte 7 = packed flag bits (gp-3872, gp-3830, gp-3812, gp-3988) + byte set at 1fa2?
1fc4..1fd4: byte 8 = sext.b(gp-3788)
1fcc..1ff8: lhu *(u16*)(a2+0,2,4,6,8,0xa,0xc,0xe) -> sh 0xb,0xd,0xf,0x11,0x13,0x15,0x17,0x19(a5)
1ff8:       *(u16*)(a6+2)++         ; status sequence counter (a6 = gp-3632)
2022..204a: bytes 0x1b,0x1c,0x1d from struct at gp-2480 ; 0x1e,0x1f from gp bytes
2052..2056: lh a0/a7/t1 from *(a2) ; 205e: beqc a4, 16 -> ...
2062..2086: clamp ±100 check on three int16 (addi +0x64, compare 0xc8)
208a..209e: sext.b -> sb 4(a5), 5(a5), 6(a5)
```

That is the 40 Hz "status" record: a snapshot of counters/flags + 8 int16 + a few bytes. It carries
the tracker firmware version etc. (see DONGLE_NOTES: byte 23 of `0xE9/0xF9` = fw version). It has
nothing to do with the quaternion stream. In the host-visible frames the dongle overwrites the tail
(`"BP0J"`, hub suffix, slot, `06 00 78 00 28 00 06 75`).

### 2.7 "Config" frame builder (`0x21a0..0x2234`, type nibble 0xa → `0x0a`)

Sets type nibble `0xa`, bit4 from `a0<<4`, byte 2 = node, byte 0x1f from `*(u8*)(a2+0x91)` (bit7)
and `*(u8*)(a2+0x92)` (bit7), then copies 8 words (0x1b..0x34) from the config struct into the
body when `a7` is 1/2/4. This is the 0x0a config/ack packet.

### 2.8 Raw burst frames `0x1a / 0x2a / 0x3a`

Built elsewhere (the `beqc` type-constant table has cases 0x11, 0x19, 0x31, 0x41...), not decoded in
detail. From the captures they occur at ~3 Hz/node, are 32 bytes, and their content is **not**
plain int16 vectors (byte distribution looks compressed/delta-coded). They are low-rate and not
needed for quaternion streaming.

---

## 3. Tracker v19 — where the quaternion comes from (fusion pipeline)

### 3.1 Sensor ingest → fusion task (`0x97xx..0xa460`)

The large function around `0x95xx..0xa460` is the periodic IMU processing task. Key points:

* It reads the latest raw IMU struct (int16 samples at offsets `8,0xa,0xc` and `0xf,0x11,0x13` —
  note the odd offsets, a packed byte-level record) and converts them to float
  (`fcvt.s.w`, with explicit `fneg.s` on the 3rd component of each triple at `0x9a4c`/`0x9a84` —
  a **fixed axis-sign convention**, not data-dependent).
* It calls the filter core at `0x75f8` (`0x9ef4: jal -0x28fc`):
  * `0x75f8..0x7cxx` AHRS update. Highlights:
    * computes `sqrt(sum(v^2))` of a 3-vector (`0x7664 fsqrt.s`), compares its square against
      `0.95` (`0xfc34`) and `1.05` (`0xfc38`) → **accel-norm plausibility gate**;
    * `|x| <= 0.4275` (`0xfc3c`) test for a component; `3.14` (`0xfc40`) and `9.80665` (`0xfc44`);
    * `0x7580` = vec3 normalise (sqrt of sum of squares, divide each component); called at
      `0x78a4`, `0x794c`;
    * `0x78f2/0x7902` clamp to `±1.0` and `-0.5`/`0.5` polynomial-ish code → likely `acos`/`atan2`
      helpers (`0x7dac`, `0x7e84` are called right after) — i.e. an **error-angle** feedback
      (Mahony/Madgwick-style correction with axis-angle rotation of the quaternion);
    * state struct at `s0` holds: floats `0x14a` (stillness/gyro threshold), `0x186`, `0x18a`,
      `0x196` (accumulators), u16 counter `0x17e`, flags `0x183/0x184/0x185`;
      at `0x77a4..0x77d8`: accumulates dt into `0x18a`/`0x196` and calls `0x7e84`/`0x7dac` —
      **stationary gyro-bias estimation** path;
    * thresholds `0.9961947` (cos 5°) `0xfc48`, `0.9986295` (cos 3°) `0xfc50`, `0.9694453` `0xfc4c`,
      `1/70 = 0.01428571` `0xfc54`, `1e-6` `0xfc58`; angles `1.22173` (70°), `0.2618` (15°),
      `0.122173` (7°), `0.08727` (5°), `0.17453` (10°), `0.0349` (2°), `0.008727` (0.5°),
      `0.004625`, `0.2251`, `0.18277`, `0.27416` — a table of angular gates / gain schedule.
  * `0x67f4` (called at `0x784c`) and `0x7580` (called `0x78a4`, `0x794c`) are quaternion→matrix /
    rotate helpers.
* Back in the task: rotation of the measured vector into the earth frame, a second normalise
  (`0x9e4c..0x9e84`), then the quaternion is normalised by its norm and passed to the int16
  conversion of §2.3 (`30000.0`, `0xa360..0xa41c` → `0x9d80`), which also bumps the ring-table
  write offset.
* Accel and mag accumulated sums for the 0x18 body come from another struct (`gp-3444`, sums and
  count), divided at packet-build time (§2.2).

**Answer to Q1:** the quaternion is computed onboard (a custom Mahony/Madgwick-style complementary
filter with accel-norm gating, error-angle feedback, gyro-bias auto-calibration, mag/9-axis
correction, float32 math, no DMP usage, no raw forwarding). The 0x18 payload is a compact int16
representation: quat ×30000 from the ring table, accel/mag as averages of int16 accumulators.
The IMU part number was not identified (no WHO_AM_I string/register signature decoded; the
register writes around `0xcd00..0xd1c0` are peripheral/analog trim registers, not an obvious IMU
ID check).

---

## 4. Dongle v10 vs v9 and the meaning of 0x09

Captures (raw dongle EP 0x84):

| type in v9 capture (fw9 dongle) | type in v10 capture (fw10 dongle) | rate | content |
|---|---|---|---|
| `0x18` (+ rare `0x08`,`0x98`,`0x88`) | `0x18` | 60 Hz/node | live IMU: quat/accel/mag |
| `0x19` | **`0x09`** | 40 Hz/node (2/3 of IMU rate) | status/config record (not IMU) |
| `0xF9` | **`0xE9`** | ~3 Hz/node | status/command ack (byte 23 = fw version) |
| `0xFD` | **`0xED`** | rare | status variant |
| `0x1A`,`0x2A`,`0x3A` | same | ~3 Hz/node | bursts |
| `0x0A` | same | rare | config/ack |
| `0x1D`,`0x2D`,`0x3D` | same | periodic | offline filler |

* The only differences are the **clearing of bit 4 (`0x10`)** on the `0x19/0xF9/0xFD` family.
  In `host_firm_10` the USB-RX classification code checks the type with bit 4 masked off:
  `0x1944: andi a5,a5,0xef ; 0x1948: beq a5,t3(0xe9)` — the dongle treats `0xE9` and `0xF9`
  identically. The bit-4 difference is produced on the **tracker** side (firm_19's status builder
  leaves bit4=0; v18 set it), not by the dongle.
* **The dongle is a forwarder.** `host_firm_10` copies the 32-byte body from the RF receive ring
  into the USB IN FIFO; no quaternion/accel/mag arithmetic was found in the dongle (its only FP
  code is the VSense/math helpers, 36 float instructions total).
  The 36-byte USB framing `AE AE | body | FA FA` delimiters are not present as constants in either
  dongle image (they are added by the RF/USB FIFO layer or a template outside the code we decoded);
  the body itself is passed through verbatim.
* The dongle does stamp session/node metadata into the per-node tail (hub suffix "334"/"342",
  slot/const bytes, `"BP0J"`, `06 00 78 00 28 00 06 75`) which is identical across fw9/fw10 for the
  same node.
* `host_firm_10` is a rebuild on **Telink SDK V4.1.0** (v9: V3.9.0), strings changed
  (`REBOCAP Ltd, Co`, `Rebocap Rx GEN1`), debug strings (`rx len`, `tx:`) removed, USB descriptors
  reworked (`0x3b50..0x3cb0`), plus a `doc.rebocap.com/` string. Command dispatcher around
  `0x48a0..0x4d00` handles the `EA EA … AF AF` 36-byte host frames and forwards to trackers.

---

## 5. Why the 0x18 quaternion components flip sign — evidence

### 5.1 What the captures show (`dongle_capture_wiggle.bin`, 6 nodes, ~180 s, violent shaking)

Method (`wiggle_flip_blocks.py`, `wiggle_flip_corr.py`, `wiggle_signmap.py`): for every scalar of
every 0x18 frame, compare its sign to the median of ±7 neighbours; a "flip" is a sample whose sign
opposes the neighbourhood at comparable magnitude (>1000, 0.3×..3× median).

* **Flips hit every scalar type, not just the quaternion**:

  | field | qw | qx | qy | qz | ax | ay | az | mx | my | mz |
  |---|---|---|---|---|---|---|---|---|---|---|
  | flip blocks | 15 | 13 | 10 | 38 | 354 | 908 | 94 | 756 | 68 | 16 |

  (Mostly 1–3 sample blocks, up to ~14; 2272 blocks total across 6 nodes in 180 s.)
* In the static capture (`dongle_capture_fw10.bin`, fw10 + v19 trackers) there are **zero** flips
  and norms are rock steady (e.g. node 0: 38759 ± 3 counts).
* **Per-scalar independence**: 3886 frames have exactly 1 field flipped, 138 have 2, 12 have 3.
  Example (node 0, frames 8520–8528): `my` flips −20500→+20550 for ~15 frames; `ax` alternates
  +25065/−25018 for single samples; at frame 8566 `qx`, `ax`, `ay` flip together while `qw`,`qz`
  stay smooth. Quaternion `q.y` holds a negative sign for 34 frames (8524–8557), then positive
  for 10, then negative again — while |q.y| stays ~13400–13900 and w/x/z evolve smoothly.
* **The flipped value is an exact two's-complement negation of a smooth trajectory**
  (e.g. `+25065 → −25018`, `−20544 → +20550`, `+13760 → −13353 → … → +13466`). It is *not* a
  sign-bit-only flip of the two's-complement word (that would give `+25065 → −7768`), *not* a
  16-bit wrap (difference would be ≈65536), *not* saturation, *not* a stale/duplicated frame
  (values keep drifting smoothly with the true signal), and *not* quaternion double-cover `q → −q`
  (only one component changes).
* **No correlation with header fields**: flipped frames are spread evenly over `body[1]` upper
  nibble 0/1/2 and over the counter parity; there is no counter jump or packet-loss signature at
  flip boundaries (flips occur mid-stream).
* **Quaternion norm is not constant during motion** (min 9058, max 56805 counts around the static
  ~38000), independently of the flips (negating a component never changes the norm). So the
  fusion output is only normalised on some path; the transmitted "quaternion" norm drifts under
  high dynamics.
* `0x19/0x09/0xE9` status frames are unaffected (they don't carry IMU data).

### 5.2 What the firmware rules out / leaves open

Ruled out with code evidence:

1. **RF transport / dongle**: the dongle copies the 32-byte body untouched; flips are per-scalar
   and semantically clean (exact negation, smooth magnitude) — a bit error in the air or in the
   FIFO would not reliably negate one int16 per packet while leaving the other 9 intact, nor
   would it persist for blocks of frames with drifting magnitudes. (It also cannot explain why
   accel/mag flip.) The RF packet does have an XOR-obfuscated variant (type `0x?e`, §2.5) but the
   0x18 path does not use it.
2. **Packing/conversion of the quaternion**: the `float → int16` path is
   `fmul ×30000 → fcvt.w.s rtz → bfos sext.h → sh` (`0x9d84..0x9dc6`); no negation and no
   data-dependent sign handling. The packet builder only copies the 4 int16 from the ring table
   (`0x1e02..0x1e5e`). Accel/mag are plain `sum/count` (`0x1d4e..0x1dc0`).
3. **A quaternion-only double-cover/sign-fix bug**: negating a single component is not a valid
   quaternion sign flip, and accel/mag show the same behaviour.

What the evidence *does* establish: the negation is applied to the individual scalar values in the
**tracker's own data path before the 0x18 body is assembled** — the same processed int16 values
that the ring table (quat) and the accumulate struct (accel/mag) hold are already negated for
blocks of frames. In other words it is a tracker-firmware/data-production issue, upstream of the
packet builder, affecting every signed 16-bit channel independently.

What remains unresolved: no explicit conditional negation (`fneg.s` / `neg` / `xori -1`) of
sensor or quaternion values was found in the fusion task (`0x95xx..0xa460`); the only `fneg.s`
there are the fixed axis-sign conversions at `0x9a4c`/`0x9a84`, and the quaternion state has no
negation. Leading candidates, in order:

* **A per-axis sign configuration / mounting-orientation table** applied to raw sensor samples
  (the `fneg.s` at `0x9a4c`/`0x9a84` shows axis signs are applied at ingest; if the sign comes
  from a RAM byte that is also being rewritten by another task/config update, whole blocks of
  samples for one axis get the wrong sign, and the 0x18 accel/mag averages plus the fused
  quaternion derived from those samples flip together). This would naturally produce
  block-structured single-axis inversions with smooth magnitudes.
* **Sensor burst-read / signed-sample reconstruction** (int16 assembled from a packed record with
  a sign/byte lane that occasionally comes from the wrong offset), again per-scalar.
* For the quaternion specifically, a **correction step whose feedback term becomes unstable**
  under high dynamics could flip a component, but it would not explain the independent accel/mag
  flips, and the observed instantaneous sign inversion with unchanged |magnitude| looks more like
  an applied sign than a filter trajectory.

Verification path if more time is available: dump the raw IMU sample buffer and the ring table
at the moment of a flip (debug UART/JTAG or by hooking the 0x1a/0x2a/0x3a raw burst which carries
the un-fused samples) and check whether the inversion already exists in the raw int16 samples.
If yes -> sensor ingest / axis-sign table; if no -> the ring-table write path (`0x9d40`/`0xa3f0`).

---

## 6. Tracker v19 vs v18

* Sizes: 65,977 B (v18) → 66,985 B (v19). Only 547 of 2,092 32-byte code blocks are shared and
  the change runs cover ~45 KB → **a full rebuild/re-layout** (same toolchain family, code grew
  ~1 KB), not a small patch. E.g. the vec3 normalise is at `0x71a0` in v18 and `0x7580` in v19;
  the 0x18 builder is at `0x19dc` in both but its internals shifted.
* Structurally the 0x18 builder is unchanged (same type-nibble-8 logic, same 0x08/0x98 flags,
  same ring-table lookup, same averaged accel/mag, same XOR variant).
* Float constant pool diff (referenced constants): v18-only constants are libm internals; v19
  adds `0.9986295` (cos 3°), `0.9694453`, `0.01428571` (1/70) — i.e. tweaked fusion gates/gains.
* Status frames: v18 emitted `0x19/0xF9` (bit4 set), v19 emits `0x09/0xE9` (bit4 clear). Both
  dongle generations accept both spellings (v10 masks bit 4 when classifying).
* No new sensor type / new config packet family was found in v19; it is a tuning + protocol-bit
  cleanup release.

---

## 7. Calibration and host commands (what was verified)

* **Gyro bias**: the AHRS state (`s0+0x18a`, `s0+0x196` accumulators, threshold `s0+0x14a`,
  counters `0x17e/0x180`) is updated in the stationary path at `0x77a4..0x77d8`; the same
  function has a branch (`0x7750..0x7774`) that zeroes those counters/accumulators (the
  re-calibration/reset path, most likely what host command 0x21 triggers through the tracker's
  RF command handler).
* **Mag / anti-magnetic**: the fusion task contains a 9-axis correction branch controlled by flag
  bytes (`0x145(sp)`, `0x146(sp)` in the task frame, `0x91/0x92` config bytes, mag gating using
  `0.9694`/`0.9986` etc.) and a mag-vector normalise + cross-product step (`0x9c44..`), consistent
  with the app's "anti-magnetic" toggle. No OTP/flash calibration record format was decoded.
* **Commands 0x21 / 0x31 / 0xA1 / 0x41 / 0x91 / 0x27 / 0x20**: the dongle's host-frame parser
  (`host10` `0x48a0..0x4d00`, checking `EA` at byte 0, length 0x24=36, target at byte 3 = 0xC8
  for OMNI) validates and forwards these to the tracker over RF; the tracker dispatches the
  forwarded command in its RF-receive path. The specific per-command handlers inside the tracker
  were not individually decoded (they are folded into the large stripped functions around
  `0x1a00..0x2300` / `0x95xx`); the calibration *state* they act on is the AHRS struct above.
* Tracker identity (`chip_id`/access code) and the per-node hub/slot suffix come from the
  dongle/OTP path (strings `host node:%d, otp_addr:%x` exist in the v9 dongle; v10 reworks
  descriptors and drops the debug strings).

---

## 8. Practical recommendations for the SlimeVR bridge

1. **Treat 0x18 fields as suspect per-scalar**: before using a sample, test the "one component
   negated" hypothesis. With the previous accepted quaternion `q_prev` (normalised), for each
   component `i` compute the quaternion distance with `q` and with `q` having component `i`
   negated; if the negated variant is markedly closer to `q_prev` (or to a gyro-propagated
   prediction), take the negated value. Keep a per-node, per-component sign state with hysteresis
   (flips last 1..15 frames) to avoid oscillating on genuine fast rotations.
2. **Enforce whole-quaternion hemisphere continuity** (`dot(q, q_prev) < 0 → q = −q`) after the
   per-component repair, and **normalise**. Do not trust the transmitted norm: it varies from
   ~0.24× to ~1.5× of nominal during violent motion while statically sitting around 38000 counts
   (not 30000).
3. **Detect and drop corrupted samples**: if `|‖q‖ − norm_baseline|` jumps by more than ~10% in
   one frame, or a component sign is ambiguous (both variants are implausible), hold the previous
   orientation / extrapolate with gyro instead of feeding the glitch into SlimeVR. Smoothing the
   repaired quaternion (SLERP/EMA) on top is cheap insurance.
4. **Ignore 0x09/0x19/0xE9/0xF9 for IMU data** — they are status/config records. Support both
   old and new spellings in the parser (`0x18` with aliases `0x08/0x98/0x88`; status
   `0x09/0x19`, `0xE9/0xF9`, `0xED/0xFD`).
5. **Fix the capture documentation**: `body[3]` of 0x18 is RSSI/link quality (range ~47..85),
   not a frame counter; the counter is `body[1] & 0x0f` (mod 16) and the upper nibble of `body[1]`
   is a 0/1/2 tag. Frame loss cannot be tracked from `body[3]`.
6. If a tracker firmware update to a newer version than v19 becomes available, diff it against
   v19 focusing on the sensor ingest/axis-sign path (`0x9a00..0x9a90`) and the ring-table write
   (`0x9d40`, `0xa3f0`).

---

## 9. Key addresses (firm_19 unless noted)

| address | meaning |
|---|---|
| `0x19dc` | RF slot scheduler + packet builders (0x18 / 0x08 / 0x98 / 0x?e / 0x09 / 0x0a) |
| `0x1cbc` | TX buffer base `gp+0x480` = `0xE0080C14` |
| `0x1cc4..0x1d40` | type byte, counter nibble, node id |
| `0x1d42..0x1dc0` | accel/mag = accumulators / count (6 int16 → body 0x0e..0x19) |
| `0x1de0..0x1df6` | type bit7 (0x80) flag |
| `0x1e02..0x1e5e` | quaternion int16 ×4 from ring table `gp-4048` (`0xE007F7C4`) |
| `0x1e6c..0x1ea0` | 3 extra int16 → body 0x1a/0x1c/0x1e |
| `0x1ea4..0x1f18` | XOR-obfuscated IMU variant (type nibble 0xe) |
| `0x1f4a..0x20a2` | status builder (type nibble 9) |
| `0x21a0..0x2234` | config/ack builder (type nibble 0xa) |
| `0x75f8` | AHRS update (accel gate 0.95..1.05, error-angle correction, gyro-bias cal) |
| `0x7580` | vec3 normalise |
| `0x67f4` | quaternion helper (called from AHRS) |
| `0x9a00..0x9a90` | IMU int16 → float ingest, fixed axis `fneg.s` conventions |
| `0x9d40..0x9dc6` | quaternion float ×30000 → int16 → ring table |
| `0xa360..0xa41c` | quaternion normalise → conversion (`j 0x9d80`) |
| `0x97..0xa4` region | periodic IMU/fusion task, calls AHRS at `0x9ef4` |
| `0xFC30..0xFDCC` | float literal pool (1e-7, 0.95, 1.05, 0.4275, π, 9.80665, cos5°, cos3°, 1/70, 30000, …) |
| `host_firm_10:0x1944` | type classification with `andi 0xef` (0xE9 == 0xF9) |
| `host_firm_10:0x48a0+` | host `EA EA` frame parser / command forwarder |
