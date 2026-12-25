# Rebocap v19/v10: `0x20` activation versus RF wake

**Result:** Neither `0x20` nor `0x27` can revive a v19 tracker that has reached the software halt after `0x07`. The two commands have different destinations and jobs: app `0x27` is a dongle host-presence update; `0x20` is a unicast tracker handshake handled by an already running RF receiver and fusion task. A quiet node is not evidence of either a handshake requirement or a hardware halt.

## Evidence

Offline review of `decrypted/firm_19.bin` (66,985 bytes, SHA-256 `09f542a73b4480d33b8738b45a6d0449683c6270da7bf9923d4170c05a222867`) and `decrypted/host_firm_10.bin` (23,233 bytes, SHA-256 `4afa722332b634ab93ea7081f36fa4dc6b26763be4fb2cc6b9e52b388c5aaca6`), with the existing `firm19.lst` and `host10.lst` disassemblies. All code addresses here are file offsets unless prefixed `0x2000` or `0xE000`. App bytes and times come from `usb_writes_spawn3.json` (decoded directly into 32-byte bodies), with `usb_writes_spawn2.json` and `usb_writes_log.json` as controls. No new process or hardware activity.

## Tracker v19

**Proven by control flow:**

- The RF receiver sees the USB body beginning at `pkt+4`. The destination is `body[3]`, compared with the configured node in `0x28e0..0x28f0`. Matching an individual node reaches dispatch; with the app's `0x8000` work bit, a nonmatching individual node exits at `0x2900 → 0x2b88` without staging. Even where a packet can reach the dispatcher with a nonmatching destination, the staging code rechecks it at `0x2922`. There is no broadcast `0x20`.
- Low nibble zero with a **nonzero** high nibble reaches the 32-byte staging copy at `0x2914..0x2950`. `0x00` skips the copy. An already pending command (`staged[0] & 0xf0 != 0`) is not overwritten. The app's work bit also causes the msg ID to be stored at `gp-1636` on the normal unicast path (`0x2b74..0x2b84`); this is before authentication and is not a success signal.
- The fusion task dispatches the staged frame on `gp-3922` at `0xa598..0xa5d4`. For `0x20`, state 0 consumes `body[10..15]` and also **`body[28..31]`** before starting the device-side transform (`0xba78..0xbb20`, `0xbffc..0xc022`). The latter branch is specific to high nibble `0x20`. Interrupt code increments the state (`0x3cdc..0x3cf4`, `0x3d2e..0x3d48`); the command does not encode this internal state number.
- State 2 resets the handshake state and compares an 8-byte derived value against `body[16..23]` (`0xbf98..0xbfc4`). `0x5870` returns `1` for equality, `0` otherwise. The high nibble selects the outcome handler **after** comparison: `0x20 → 0xc0f0`, `0x10 → 0xc088`; other high nibbles clear the pending command at `0xbfd8`. On the `0x20` branch, a match selects `0x75`; a mismatch takes the threshold-dependent path that may write `0x29` or retain the prior value (`0xc0f0..0xc132`). The result is stored locally at `gp-1948`; both paths go through the staging clear. There is no immediate RF reply builder on this path. State 4 has a separate compare at `0xad60..0xad94`, against a RAM block rather than `body[16..23]`; its existence does not imply a four-message host exchange.
- The device-side calculation uses the 16-byte identity buffer at `gp-3284`, also placed in periodic status `0x09`/`0x19` at `body[11..26]` (`0x1fc8..0x2026`). Boot passes this buffer to `0x463c` at `0xc7b8..0xc7c4`; the visible initialization reads it through a wrapper issuing SPI command `0x4b` (`0x46ac → 0x44e8..0x4510`, on supported flash IDs). `0x4b` is consistent with a flash unique-ID read. This establishes an identity input independent of the node number and separate from the node settings record, not a standalone token carried by that status frame.

**Interpretation and limits:** The identity input, staged dynamic fields, compare, and app AES registration symbols support a device-bound registration/authentication exchange. The normal authorization producer, exact credential lifecycle, and any additional key/OTP provisioning were not established. I did not derive a method to synthesize or bypass activation credentials. No tracker-originated random challenge packet was identified in the retained evidence; the visible app registration code references a host-side `rand_data` value. An all-zero frame still reaches the staging code on a receptive node if correctly typed and addressed; it has no acceptance exception at comparison. This does not rule out unrelated RF/timing side effects of receiving a packet. The old v9 bridge note that zero activation “works” did not isolate it from the dongle heartbeat and does not prove v19 handshake acceptance.

## Dongle v10 and app traffic

**Proven:** For tracker destinations 0–14 the pending USB body takes the generic forwarding path (`0x48c4..0x48e4`, `0x1fb4..0x2002`). The RF staging copy transfers all 32 bytes; the only visible post-copy rewrite is link metadata in `body[1]` (`0x202c..0x2052`, also `0x17c4..0x1804`). The dongle neither supplies nor computes activation payload bytes on this path. The USB `0x?f` reply is built before tracker processing (`0x4ccc..0x4d74`) and echoes the low 15 msg-ID bits; it confirms a USB management transaction, not tracker receipt, handshake acceptance, or renewed streaming.

App `0x27` has `body[3] = 0xc8`. This target clears the RF pending flag and takes the local dispatcher (`0x48e8..0x48f8 → 0x4dd8`). Its low-nibble-7 handler reads a **32-bit little-endian** delay at `body[12..15]` and adds it to the dongle seconds counter (`0x4f84..0x4f94`; seconds counter at `0x484c → 0x4bc8`, comparison at `0x4c66..0x4c76`). The captured value is 180. The command itself does not cross RF. Do not retarget it to a tracker as a wake attempt: in tracker firmware, any accepted low-nibble-7 frame with `body[11] == 0` requests shutdown, including a broadcast addressed to `0xff`.

**Observed startup writes** (`usb_writes_spawn3.json`):

| Offset | `body[0]` | Source → target | Message ID | Detail |
|---:|---:|---|---:|---|
| 0 ms | `20` | `c8 → 04` | `8001` | nonzero `[10..23]`, zeros `[24..27]`, nonzero `[28..31]` |
| 33 ms | `20` | `c8 → 07` | `8002` | same layout, different payload |
| 1035 ms | `27` | `c8 → c8` | `0003` | `[12..15] = b4 00 00 00` |

Both `0x20` frames have `[6..9] = 00 00 00 00`. **This is a 22-byte payload.** `calibration_protocol.md` §Tracker power describes `[10..29]` with `[30..31]` zero, but its own hex examples and the original capture contradict that. Conversely, two other app captures show only a local `0x27`; the table is one startup sequence, not a required ordering or retry schedule. `WinUsb_WritePipe` success only records a USB write. The files do not include paired input or a second identical-node startup exchange, so they cannot establish activation-result parsing, mandatory timing, or token freshness/cache policy.

**App attribution:** The native core's write API transports encoded bytes (`decomp_native_report.md` §6). Existing introspection identifies `ReadUtil.send_hardware_sign`, `get_chip_id`, random/sign/AES variables and `MsgSyncChipAndManufactor` (`decomp_nodeid_auth_report.md` §5, `decomp_nodeid_report.md` §2.3). This is consistent with the `0x20` wire exchange; the capture did not hook the Python call site and does not prove a literal `ReadUtil.activate_node` method, a pre-flight tracker challenge, or the exact app retry and cache logic. The captured `send_shutdown` / `send_restart` are much better established: `0x07` with a plain msg ID and `body[11] = 0x00` / `0x23`, respectively (`calibration_protocol.md` §Tracker power and the `rb_cal_06_power.py`/`rb_cal_07_power2.py` probes).

## Sleep, loss of streaming, and hardware shutdown

**Proven by v19 control flow:** `0x07` addressed to the local node or `0xff` with `body[11] = 0x00` sets a shutdown request (`0x2ec8..0x2ef0`). The fusion task takes `0xa824 → 0xb4a0 → 0x567c(1) → 0x56f8..0x576c → 0x44d8`; the final ILM routine (`0xE0000398`, file `0x488`) disables interrupts, programs PM registers, and loops at `0x4c8`. The software receiver and fusion task cannot consume another command from that state. The `0x23` restart mode (`body[11]`, not `body[0]`) runs the same final sequence via `0xb6a0 → 0x567c(2)`. Even the task's separate `0xb488 → 0x567c(0)` entry joins that final sequence. No timed tracker wake is encoded by `body[12]` in `0x07`. A reset/power-on event (normally the physical button) is required to resume; no separate RF hardware wake path is demonstrated.

**Engineering inference:** A node can be quiet before that halt, or simply out of range, without a live sensor stream. Fresh valid node-originated telemetry gives positive evidence that RF is operating; silence, dongle nibble-`d` status/filler and dongle USB ACKs provide no positive proof of sleep or recovery. Use accepted live IMU frames to confirm streaming, and attach an offline reason such as `shutdown_requested` or `offline_unknown` rather than inferring hardware sleep from a timeout. Auto-timeout/PM behavior has not been observed with a synchronized v19 RF capture; preserve the distinction between restoring an active link and powering on a halted tracker.

## SlimeVR implementation handoff

Two concrete issues in the current source:

1. `RebocapMessages.activateNode()` calls `baseBody(1, 0, ...)`, so `pkgType | (cmd << 4)` emits **`0x01`**. The HTTP `wake` and `activate` cases call this builder. The manager's periodic silent-node retry at lines 397–401 separately writes a real `0x20` with all zeros, so correcting the endpoint alone would not validate the retry strategy.
2. The builder truncates the payload to 20 bytes. If a supported Rebocap registration producer becomes available, use a single builder requiring all 22 opaque bytes:

   ```kotlin
   fun activationFrame(target: Int, msgId: Int, appPayload: ByteArray): ByteArray {
       require(target in 0..14)
       require(appPayload.size == 22)
       val body = baseBody(0, 2, target, msgId)
       appPayload.copyInto(body, destinationOffset = 10)
       return wrap(body)
   }
   ```

   Exact shape (not a credential): `EA EA | 20 00 C8 NN SL SH 00 00 00 00 | APP_PAYLOAD[22] | AF AF`, where `SL SH` is little-endian `0x8000 | (seq & 0x7fff)`.

For the known-compatible `wake` path, reuse the existing **dongle** heartbeat builder with target `0xc8` and the work bit clear. For sequence 1 the 36 bytes are:

```text
EA EA | 27 00 C8 C8 01 00 00 00 00 00 00 00 B4 00 00 00
        00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 | AF AF
```

Keep the existing 15 s maintenance schedule plus one immediate heartbeat on a `wake` request. Let `node=-1` select observation of known nodes; do not map it to a broadcast `0x20` or a tracker-addressed `0x27`. Report heartbeat delivery as `queued`, then report `streaming` only after fresh valid IMU data from the requested node. After explicit `off`/`restart`, treat v19 as requiring a button/reset and suppress blind activation retries. For other silent nodes, wait on incoming telemetry and report `offline_unknown` if it does not return. An explicit authenticated `activate` operation should be unavailable without a supported producer; do not default to zero or present a USB ACK as recovery. The 33 ms/1002 ms capture gaps are observations, not timeout or retry constants.

No Kotlin or existing files were modified.
