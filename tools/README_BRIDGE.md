# Rebocap dongle -> SlimeVR bridge

Reads the Rebocap RX USB dongle (`VID_248A:PID_8002`, WinUSB) directly and feeds
all powered-on Rebocap trackers into a normal SlimeVR Server.  The Rebocap app
does **not** need to be running (close it first - it locks the dongle).

## Requirements

- Windows, Python 3.10+ (only the standard library is used)
- SlimeVR Server running and listening on UDP 6969 (default)
- Rebocap dongle plugged in; trackers powered on

## Run

```bat
python tools\rebocap_slimevr_bridge.py
```

or double-click `tools\run_bridge.bat`.  Stop with Ctrl+C.

Options:

```
--seconds N         stop after N seconds (default: run forever)
--verbose           log wake/activate commands and per-node status every 5 s
--print-quats       print each node's normalised quaternion (w,x,y,z) every 5 s
--wake-interval S   seconds between dongle wake_up heartbeats (default 15)
--host / --port     SlimeVR server address / UDP port (default 127.0.0.1 6969)
--no-wake           do not send wake/activate commands to the dongle
```

## First run: SlimeVR must know the devices

The bridge presents each Rebocap node as a SlimeVR UDP tracker with MAC
`02:52:43:00:NN:00` (NN = Rebocap node number 00..0E).  SlimeVR ignores unknown
MACs until they are approved:

- accept the "new device" prompt in SlimeVR for each tracker, **or**
- add them under `knownDevices:` in
  `%APPDATA%\dev.slimevr.SlimeVR\vrconfig.yml` (done on this machine, backup is
  `vrconfig.yml.bak_rebocap_bridge`).

Once accepted, the bridge's log shows `nX:ok:<frames>` and SlimeVR lists trackers
auto-assigned to body parts (Waist, Left/Right Upper Leg, Left/Right Lower Leg,
Chest, ...).

## Body-part mapping (Rebocap node -> SlimeVR position)

| Node | Body part | Node | Body part |
|---:|---|---:|---|
| 0 | Waist | 8 | Head |
| 1 | Left Upper Leg | 9 | Left Upper Arm |
| 2 | Right Upper Leg | 10 | Right Upper Arm |
| 3 | Left Lower Leg | 11 | Left Lower Arm |
| 4 | Right Lower Leg | 12 | Right Lower Arm |
| 5 | Left Foot | 13 | Left Hand |
| 6 | Right Foot | 14 | Right Hand |
| 7 | Chest | | |

## Notes

- The bridge sends `wake_up` every 15 s and `activate_node` to trackers that go
  silent, because trackers fall asleep after ~3 minutes without host traffic.
  Fully powered-off trackers still need a physical button press.
- Trackers are identified by the Rebocap NodeNumber in `frame[4]` (no pairing UI
  needed as long as the dongle already has the trackers paired, which is how the
  Rebocap kit ships).
- Orientation: the tracker's on-board fused quaternion is normalised and sent
  as-is.  SlimeVR applies its usual -90 deg X IMU->OpenGL offset.  Use SlimeVR's
  "Mounting Orientation" / reset functions as for any tracker; if an axis comes
  out mirrored or rotated for your trackers, a fixed quaternion pre-multiply can
  be added in `SlimeVRNode.rotation` call.
- Protocol details: `../DONGLE_NOTES.md` and <https://github.com/sinew-mocap/driver>.
