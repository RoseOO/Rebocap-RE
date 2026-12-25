# Rebocap Dongle Protocol + SlimeVR Bridge Notes

Status: **working** (2026-12-25).  Rebocap RX dongle on firmware v9 (WinUSB vendor mode),
no Rebocap app or Rebocap driver needed to read it.

## Device / USB

- PnP: `USB\VID_248A&PID_8002\REBOCAPRX`, bus description `rebocap_rx_v1`
- Stock `winusb.inf`; vendor-class interface 0 with two bulk endpoints (64-byte packets):
  - `0x84` IN  - stream of 36-byte RF frames
  - `0x05` OUT - host -> dongle commands
- Open with `CreateFileW(path, GENERIC_READ|GENERIC_WRITE, share rw, OPEN_EXISTING,
  FILE_FLAG_OVERLAPPED)` + `WinUsb_Initialize` (non-overlapped fails with error 6).
- `tools/rebocap_usb.py` = ctypes WinUSB plumbing; `tools/rebocap_capture.py` = capture tool.

Only one process can hold the dongle: the Rebocap app must be closed.

## Host -> dongle commands (EP 0x05)

36-byte frames: `EA EA | cmd | 00 | C8 | target | msgNum u16 LE | 00000000 | payload 22B | AF AF`
(target `0xC8` = dongle/OMNI; `msgNum` bit 0x8000 = tracker-work flag; payload bytes 12..33 are zero-padded).

- `0x27 wake_up` (target C8, work bit clear): payload `00 00 b4 00` + zeros.
  First write the app sends after attaching, then a periodic ~30 s heartbeat.
  One wake_up makes all paired trackers start streaming 0x18/0x19/0x1d frames.
- `0x20 activate_node` (target = NodeNumber 0..14, work bit set): all-zero 22-byte payload
  works for already-paired trackers; used to wake a silent/sleeping tracker.
- Other commands (from public RE, not all exercised here): `0x07 shutdown_node`,
  `0x13 comm channel/reset`, `0x21 gyro cal`, `0x31 anti-mag strength`, `0x41 set_rgb`,
  `0x91 tx power`, `0xa1 anti-mag toggle`, `0x04/0x15/0x25/0x35` firmware update.

Trackers stop streaming ~3 minutes after a single wake_up; a periodic wake_up
(every 15 s in the bridge) plus activate_node for silent trackers keeps them alive.
If a tracker is fully powered off it needs a physical button press.

## Dongle -> host frame format (EP 0x84)

36 bytes: `AE AE | body[32] | FA FA`.

Field offsets inside `frame` (the parser in Rebocap's native DLL looks for `AE AE`
at +0, `FA FA` at +0x22 and copies `frame[2:34]` as the 32-byte body):

| frame bytes | body bytes | meaning |
|---|---|---|
| 2 | 0 | packet type (`0x18` main IMU @ ~62.5 Hz per tracker, `0x19` extended IMU, `0x1a` burst, `0x1d` status/offline filler, `0x0a`, `0xf9`, ...) |
| 3 | 1 | sub-sensor + flags (upper nibble sub-sensor 0..2, bit0 session bit, bits1..3 counter) |
| 4 | 2 | **Rebocap NodeNumber 0..14** (body-part index; `0xC8` = OMNI) |
| 5 | 3 | per-frame counter (wraps at 256) |
| 6-7 | 4-5 | status (LE) - usually 0 |
| 8-15 | 6-13 | **quaternion W, X, Y, Z as 4x int16 LE** (unnormalised; divide by norm) |
| 16-21 | 14-19 | accelerometer X, Y, Z (int16 LE; uncalibrated; nominal 16384 LSB/g) |
| 22-27 | 20-25 | magnetometer X, Y, Z (int16 LE, per-node hard-iron offset) |
| 28-30 | 26-28 | hub suffix ASCII (varies per session, e.g. "334", "342") |
| 31 | 29 | tracker RF-slot index |
| 32-33 | 30-31 | per-channel constant (`00 00`) |
| 34-35 | - | `FA FA` footer |

Offline filler signature (tracker asleep/off): body bytes 4..11 = `c8 8e 76 a3 65 00 28 50`
(e.g. `AE AE 1D 00 C8 8E 76 A3 65 00 28 50 ...`). Drop these.

Confirmed against the public protocol RE at <https://github.com/sinew-mocap/driver>
(`core/spec/Sinew/Protocol/*.lean`, `core/sinew_protocol.c`); the parser's 36-byte
frame (`FA FA AE AE` sync from previous footer + current header) is the same stream
shifted: their byte N = our frame byte N-2.

The tracker's quaternion is already fused on the tracker (pitch/roll from accel,
yaw from mag/gyro); raw accel is uncalibrated.  So the bridge just normalises and
forwards the quaternion - no host AHRS needed.

NodeNumber -> body part (Rebocap / SlimeVR TrackerPosition id):

```
0 Waist(5)  1 LeftUpperLeg(7)  2 RightUpperLeg(8)  3 LeftLowerLeg(9)  4 RightLowerLeg(10)
5 LeftFoot(11)  6 RightFoot(12)  7 Chest(4)  8 Head(1)  9 LeftUpperArm(15)
10 RightUpperArm(16)  11 LeftLowerArm(13)  12 RightLowerArm(14)  13 LeftHand(17)  14 RightHand(18)
```

## SlimeVR bridge

`tools/rebocap_slimevr_bridge.py` opens the dongle, decodes every `0x18` frame and
feeds each node into stock SlimeVR Server (UDP tracker protocol, port 6969):

- one UDP socket / connection per Rebocap node, MAC `02:52:43:00:NN:00`
- handshake (packet 3, board CUSTOM, firmware "rebocap-dongle", protocol 20)
- sensor info (packet 15) with trackerPosition = body part (auto-assigns trackers)
- rotation data (packet 17, dataType NORMAL) at tracker rate (~60 Hz)
- periodic wake_up (15 s) + activate_node for silent nodes

SlimeVR only accepts UDP devices whose MAC is known: either accept the new-device
prompt once per tracker in the SlimeVR UI, or add the MACs under `knownDevices:`
in `%APPDATA%\dev.slimevr.SlimeVR\vrconfig.yml` (already done on this machine;
backup: `vrconfig.yml.bak_rebocap_bridge`).

Usage / notes: `tools/README_BRIDGE.md`.  Verified on SlimeVR Server v21.1.0:
all six nodes connected and were auto-assigned to WAIST, LEFT_UPPER_LEG,
RIGHT_UPPER_LEG, LEFT_LOWER_LEG, RIGHT_LOWER_LEG and CHEST at ~63 Hz.

## Other tools

- `tools/rebocap_capture.py` - raw 0x18 capture (`--no-start` to skip wake cmd)
- `tools/rb_pyinject.py` + payloads - run Python inside the running Rebocap app (Frida)
- `tools/rb_hook_usb.py` - log WinUSB writes/reads of the running app (used to capture wake_up)
- `tools/rb_rawhook.py` - capture raw frames from inside the running app
