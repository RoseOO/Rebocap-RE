#!/usr/bin/env python3
"""
Rebocap RX dongle -> stock SlimeVR Server bridge (no Rebocap app).

Reads the WinUSB dongle directly, decodes the 0x18 IMU frames
(quaternion W/X/Y/Z as int16 LE at frame bytes 8..15) and feeds each Rebocap
tracker into SlimeVR as a normal UDP tracker device on port 6969.

Frame layout (36 bytes, from the Sinew protocol reverse engineering, shifted
for the vendor-mode USB framing):

    AE AE | body (32 bytes) | FA FA
    body[0]     0x18 (main IMU, ~62.5 Hz per tracker)
    body[1]     sub-sensor / counter
    body[2]     Rebocap NodeNumber 0..14 (body-part index)
    body[3]     per-frame counter
    body[4..5]  status (LE)
    body[6..13] quaternion W,X,Y,Z  (4 x int16 LE, normalise to unit)
    body[14..19] accelerometer X,Y,Z (int16 LE, uncalibrated)
    body[20..25] magnetometer X,Y,Z  (int16 LE)
    body[26..28] hub ASCII ("334"/"342"/...)
    body[29]    tracker index
    body[30..31] per-channel constant (00 00)

SlimeVR UDP protocol (server TrackersUDPServer, default port 6969):
    every packet: u32 BE packetId | u64 BE packetNumber | payload
    id 3  handshake:  board/imu/mcu i32, 12B imu info, proto i32, fw len+str, 6B MAC
    id 15 sensor info: sensorId u8, status u8, imuType u8, sensorConfig u16 BE,
                       restCal u8, trackerPosition u8, trackerDataType u8
    id 17 rotation:    sensorId u8, dataType u8 (=1), qx,qy,qz,qw f32 BE, cal u8

The server auto-creates a tracker for each UDP connection once the MAC is in
`knownDevices` in vrconfig.yml (or after the user approves the new-device popup).
"""

from __future__ import annotations

import argparse
import collections
import itertools
import math
import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rebocap_usb import RebocapDongle  # noqa: E402

# Rebocap NodeNumber -> SlimeVR TrackerPosition.id
NODE_TO_SLIMEVR_POSITION = {
    0: 5,    # Waist       -> WAIST
    1: 7,    # Left Upper Leg  -> LEFT_UPPER_LEG
    2: 8,    # Right Upper Leg -> RIGHT_UPPER_LEG
    3: 9,    # Left Lower Leg  -> LEFT_LOWER_LEG
    4: 10,   # Right Lower Leg -> RIGHT_LOWER_LEG
    5: 11,   # Left Foot       -> LEFT_FOOT
    6: 12,   # Right Foot      -> RIGHT_FOOT
    7: 4,    # Chest           -> CHEST
    8: 1,    # Head            -> HEAD
    9: 15,   # Left Upper Arm  -> LEFT_UPPER_ARM
    10: 16,  # Right Upper Arm -> RIGHT_UPPER_ARM
    11: 13,  # Left Lower Arm  -> LEFT_LOWER_ARM
    12: 14,  # Right Lower Arm -> RIGHT_LOWER_ARM
    13: 17,  # Left Hand       -> LEFT_HAND
    14: 18,  # Right Hand      -> RIGHT_HAND
}

SLIMEVR_BOARD_TYPE = 4      # BoardType.CUSTOM
SLIMEVR_IMU_TYPE = 9        # IMUType.ICM20948 (display only, data is already fused)
SLIMEVR_MCU_TYPE = 0        # MCUType.UNKNOWN
SLIMEVR_PROTOCOL_VERSION = 20
SLIMEVR_FIRMWARE = b"rebocap-dongle"

WAKE_CMD_ID = 0x27
ACTIVATE_CMD_ID = 0x20


def make_host_frame(cmd: int, target: int, msg_num: int, payload: bytes = b"", work_bit: bool = False) -> bytes:
    """36-byte host -> dongle frame (EA EA ... AF AF)."""
    if len(payload) > 22:
        raise ValueError("payload too long")
    payload = payload + b"\x00" * (22 - len(payload))
    mn = (msg_num & 0x7FFF) | (0x8000 if work_bit else 0)
    return b"\xea\xea" + bytes([cmd, 0x00, 0xC8, target]) + struct.pack("<H", mn) + b"\x00\x00\x00\x00" + payload + b"\xaf\xaf"


class HostCommandState:
    def __init__(self):
        self.msg = 0

    def next(self) -> int:
        self.msg = (self.msg + 1) & 0x7FFF
        return self.msg

    def wake_up(self) -> bytes:
        # payload: 00 00 b4 00 + zeros (same as captured Rebocap wake_up frame)
        return make_host_frame(WAKE_CMD_ID, 0xC8, self.next(), b"\x00\x00\xb4\x00", work_bit=False)

    def activate(self, node: int) -> bytes:
        return make_host_frame(ACTIVATE_CMD_ID, node & 0x0F, self.next(), b"", work_bit=True)


def slimevr_packet(packet_id: int, number: int, payload: bytes = b"") -> bytes:
    return struct.pack(">IQ", packet_id, number) + payload


# Server applies AXES_OFFSET = rotation(-90 deg about X) to every UDP rotation.
# We pre-multiply by its inverse (+90 deg about X) so the server ends up storing
# exactly the quaternion we computed here.
_AXES_INV = (0.5 ** 0.5, 0.5 ** 0.5, 0.0, 0.0)  # (w, x, y, z) for +90 deg X


def _qmul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
    )


_SIGN_VARIANTS = [tuple(s) for s in itertools.product((1.0, -1.0), repeat=4)]


def _q_angle(a, b) -> float:
    """Rotation angle in degrees between unit quaternions a and b (w,x,y,z)."""
    d = abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3])
    return math.degrees(2.0 * math.acos(min(1.0, d)))


class QuatFilter:
    """Clean up Rebocap tracker quaternion glitches observed during motion.

    The trackers occasionally emit quaternions with a subset of the four
    components' signs flipped (and the flipped state can persist for a few
    frames), plus occasional single-frame outliers / jumps.  Raw packets have
    no CRC, so corrupted frames go straight through.

    Per node:
      1. pick the component-sign variant closest to the current output
         (silently repairs +/- component sign flips),
      2. accept it if it is within `gate_deg` of the current output,
      3. otherwise hold the current output until the new orientation is
         confirmed by `confirm_frames` self-consistent samples, or until
         `hold_timeout` frames have passed (so real fast motion still gets
         through after at most ~0.3-0.5 s).
    """

    def __init__(self, gate_deg: float = 28.0, confirm_frames: int = 3,
                 pair_deg: float = 16.0, hold_timeout: int = 25):
        self.gate = gate_deg
        self.confirm = max(1, confirm_frames)
        self.pair = pair_deg
        self.timeout = hold_timeout
        self.cur = None
        self.pending = []
        self.dropped = 0
        self.flip_fixed = 0

    @staticmethod
    def _normalize(q):
        n = math.sqrt(sum(c * c for c in q))
        if n < 1e-6:
            return None
        return tuple(c / n for c in q)

    @staticmethod
    def _nearest_sign(q, ref):
        best = None
        best_dot = -1.0
        for s in _SIGN_VARIANTS:
            c = (q[0] * s[0], q[1] * s[1], q[2] * s[2], q[3] * s[3])
            d = abs(c[0] * ref[0] + c[1] * ref[1] + c[2] * ref[2] + c[3] * ref[3])
            if d > best_dot:
                best_dot = d
                best = c
        if best[0] * ref[0] + best[1] * ref[1] + best[2] * ref[2] + best[3] * ref[3] < 0:
            best = (-best[0], -best[1], -best[2], -best[3])
        return best

    def update(self, q):
        """Feed a unit quaternion (w,x,y,z); returns the cleaned quaternion to forward."""
        q = self._normalize(q)
        if q is None:
            return self.cur
        if self.cur is None:
            self.cur = q
            return self.cur

        u = self._nearest_sign(q, self.cur)
        # Did sign repair actually change the incoming quaternion?
        if abs(u[0] - q[0]) + abs(u[1] - q[1]) + abs(u[2] - q[2]) + abs(u[3] - q[3]) > 0.5:
            self.flip_fixed += 1

        if _q_angle(u, self.cur) <= self.gate:
            self.cur = u
            self.pending.clear()
            return self.cur

        self.pending.append(u)
        if len(self.pending) >= self.confirm:
            window = self.pending[-self.confirm:]
            ok = all(
                _q_angle(window[a], window[b]) <= self.pair
                for a in range(len(window)) for b in range(a + 1, len(window))
            )
            if ok:
                self.cur = window[-1]
                self.pending.clear()
                return self.cur
        if len(self.pending) >= self.timeout:
            self.cur = self.pending[-1]
            self.pending.clear()
            return self.cur

        self.dropped += 1
        return self.cur  # hold the last good orientation


def transform_quat(w: float, x: float, y: float, z: float, mode: str):
    """Map the raw Rebocap tracker quaternion (w,x,y,z) to SlimeVR's Y-up world.

    'rebocap' (default): the tracker quaternion is a left-handed Y-up world
    rotation relative to SlimeVR/OpenGL; mirroring X (w,-x,y,z) makes it a
    proper right-handed rotation, then we cancel the server-side -90 deg X
    IMU offset.  This matched gravity from the raw accelerometer best
    (~28 deg mean residual from uncalibrated accel vs ~50 deg for raw).
    'raw': send the tracker quaternion unchanged (server applies its offset).
    'conj': send the inverse rotation, adjusted for the server offset.
    """
    if mode == "raw":
        return w, x, y, z
    if mode == "conj":
        w, x, y, z = w, -x, -y, -z
        return _qmul(_AXES_INV, (w, x, y, z))
    # 'rebocap'
    w, x, y, z = w, -x, y, z
    return _qmul(_AXES_INV, (w, x, y, z))


class SlimeVRNode:
    """One Rebocap tracker exposed to SlimeVR as its own UDP tracker device."""

    def __init__(self, node: int, host: str, port: int, filter_kwargs: dict | None = None):
        self.node = node
        self.host = host
        self.port = port
        self.qfilter = QuatFilter(**(filter_kwargs or {}))
        self.tracker_fw = None          # tracker firmware version parsed from status frames (0xE9/0xF9 byte 25)
        self.last_mag = None            # latest raw magnetometer vector (mx,my,mz) from 0x18 frame[22..27]
        self.last_mag_time = 0.0
        self.position = NODE_TO_SLIMEVR_POSITION.get(node)
        self.mac = bytes([0x02, 0x52, 0x43, 0x00, node & 0xFF, 0x00])  # 02:52:43:00:NN:00
        self.mac_str = ":".join(f"{b:02X}" for b in self.mac)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.setblocking(False)
        self.number = 0
        self.connected = False
        self.last_handshake = 0.0
        self.last_sensor_info = 0.0
        self.last_rx = 0.0
        self.sensor_info_sent = 0
        self.frames = 0
        self.last_quat = None

    def _send(self, packet_id: int, payload: bytes = b"") -> None:
        self.number += 1
        try:
            self.sock.sendto(slimevr_packet(packet_id, self.number, payload), (self.host, self.port))
        except OSError:
            pass

    def firmware_string(self) -> bytes:
        # SlimeVR shows this string as the device firmware version.
        if self.tracker_fw:
            return f"rebocap-dongle-t{self.tracker_fw}".encode()
        return SLIMEVR_FIRMWARE

    def handshake(self, now: float) -> None:
        fw = self.firmware_string()
        payload = (
            struct.pack(">iii", SLIMEVR_BOARD_TYPE, SLIMEVR_IMU_TYPE, SLIMEVR_MCU_TYPE)
            + b"\x00" * 12
            + struct.pack(">i", SLIMEVR_PROTOCOL_VERSION)
            + bytes([len(fw) + 1]) + fw + b"\x00"
            + self.mac
        )
        self._send(3, payload)
        self.last_handshake = now

    def set_tracker_fw(self, version: int, now: float) -> None:
        """Tracker firmware version learned from an 0xE9/0xF9 status frame."""
        if version and version != self.tracker_fw:
            self.tracker_fw = version
            if self.connected:
                # Re-handshake on the same socket: SlimeVR updates firmwareVersion
                # for the existing connection (it keys connections by address/MAC).
                self.handshake(now)
                self.last_rx = now

    def sensor_info(self) -> None:
        payload = bytes([
            0,                                      # sensorId
            1,                                      # status = OK
            SLIMEVR_IMU_TYPE & 0xFF,                # imuType
            0x00, 0x03,                             # sensorConfig: bit1 supported | bit0 enabled (magnetometer)
            1,                                      # hasCompletedRestCalibration
            self.position if self.position is not None else 0,
            0,                                      # trackerDataType = ROTATION
        ])
        self._send(15, payload)
        self.last_sensor_info = time.time()
        self.sensor_info_sent += 1

    def rotation(self, x: float, y: float, z: float, w: float) -> None:
        payload = bytes([0, 1]) + struct.pack(">4f", x, y, z, w) + bytes([0])
        self._send(17, payload)
        self.frames += 1
        self.last_quat = (w, x, y, z)

    def poll(self, now: float) -> None:
        # Drain responses.  Any inbound datagram means the server accepted the
        # handshake (unknown devices are silently ignored until approved).
        got = False
        while True:
            try:
                data, _ = self.sock.recvfrom(2048)
            except (BlockingIOError, OSError):
                break
            if data:
                got = True
        if got:
            self.last_rx = now
            if not self.connected:
                self.connected = True
                self.sensor_info_sent = 0
                self.sensor_info()
        if self.connected and now - self.last_rx > 3.0:
            self.connected = False  # server restarted or dropped us
        if not self.connected and now - self.last_handshake > 0.5:
            self.handshake(now)
        if self.connected and self.sensor_info_sent < 2 and now - self.last_sensor_info > 0.4:
            self.sensor_info()


def iter_frames(buf: bytearray, data: bytes) -> list[bytes]:
    """Append bytes and extract complete AE AE ... FA FA frames."""
    buf.extend(data)
    out = []
    while True:
        start = buf.find(b"\xae\xae")
        if start < 0:
            if len(buf) > 1:
                del buf[:-1]
            break
        if start:
            del buf[:start]
        if len(buf) < 36:
            break
        # Require a plausible header: frame type in known set or at least sync + footer
        if buf[34] == 0xFA and buf[35] == 0xFA:
            out.append(bytes(buf[:36]))
            del buf[:36]
        else:
            del buf[:1]
    return out


def decode_rotation(frame: bytes):
    """Return (node, (w,x,y,z), (ax,ay,az), (mx,my,mz)) or None if not a valid 0x18 frame."""
    if frame[0] != 0xAE or frame[1] != 0xAE or frame[34] != 0xFA or frame[35] != 0xFA:
        return None
    ftype = frame[2]
    # Only 0x18 carries the live per-tracker quaternion stream.  Do NOT match
    # on the low nibble alone: 0xF9 (firmware/config response, ~3 Hz per node)
    # and 0x19 share the 9 nibble but their bytes 8..15 are not a live
    # quaternion - feeding them made every tracker "spin" periodically.
    if ftype != 0x18:
        return None
    node = frame[4]
    if node > 14:
        return None
    w, x, y, z = struct.unpack_from("<4h", frame, 8)
    n = (w * w + x * x + y * y + z * z) ** 0.5
    if n < 1000:  # bogus / offline
        return None
    q = (w / n, x / n, y / n, z / n)
    ax, ay, az = struct.unpack_from("<3h", frame, 16)
    mx, my, mz = struct.unpack_from("<3h", frame, 22)
    return node, q, (ax, ay, az), (mx, my, mz)


def main() -> None:
    ap = argparse.ArgumentParser(description="Rebocap RX dongle -> stock SlimeVR Server bridge")
    ap.add_argument("--host", default="127.0.0.1", help="SlimeVR Server address (default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=6969, help="SlimeVR UDP tracker port (default 6969)")
    ap.add_argument("--seconds", type=float, default=0.0, help="run time in seconds (0 = forever)")
    ap.add_argument("--wake-interval", type=float, default=15.0, help="seconds between dongle wake_up commands")
    ap.add_argument("--activate-interval", type=float, default=1.5, help="seconds between activate_node retries for silent nodes")
    ap.add_argument("--no-wake", action="store_true", help="do not send wake/activate host commands (trackers must already be streaming)")
    ap.add_argument("--quat-mode", choices=["rebocap", "raw", "conj"], default="rebocap",
                    help="quaternion frame conversion sent to SlimeVR (default: rebocap)")
    ap.add_argument("--gate-deg", type=float, default=28.0, help="glitch filter: max accepted step per frame (deg)")
    ap.add_argument("--confirm-frames", type=int, default=3, help="glitch filter: frames a jump must persist to be accepted")
    ap.add_argument("--pair-deg", type=float, default=16.0, help="glitch filter: max spread among confirming frames (deg)")
    ap.add_argument("--hold-timeout", type=int, default=25, help="glitch filter: frames to hold before forcing acceptance of a jump")
    ap.add_argument("--no-filter", action="store_true", help="disable the quaternion glitch filter")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--print-quats", action="store_true", help="print decoded quaternions ~1/s per node")
    args = ap.parse_args()

    dev = SlimeVRNode
    nodes: dict[int, SlimeVRNode] = {}

    filter_kwargs = dict(gate_deg=args.gate_deg, confirm_frames=args.confirm_frames,
                         pair_deg=args.pair_deg, hold_timeout=args.hold_timeout)
    pending_fw: dict[int, int] = {}

    def get_node(n: int) -> SlimeVRNode:
        if n not in nodes:
            nodes[n] = SlimeVRNode(n, args.host, args.port, None if args.no_filter else filter_kwargs)
            if n in pending_fw:
                nodes[n].tracker_fw = pending_fw[n]
            print(f"[bridge] registered Rebocap node {n} as SlimeVR device {nodes[n].mac_str} (position id {nodes[n].position})", flush=True)
        return nodes[n]

    hc = HostCommandState()
    buf = bytearray()
    last_seen: dict[int, float] = {}
    last_activate: dict[int, float] = {}
    last_wake = 0.0
    last_report = time.time()
    totals = collections.Counter()

    with RebocapDongle(read_timeout_ms=100) as d:
        print(f"[bridge] dongle opened: {d.path}", flush=True)
        print(f"[bridge] feeding SlimeVR at {args.host}:{args.port}", flush=True)
        t0 = time.time()
        try:
            while True:
                now = time.time()
                if args.seconds and now - t0 >= args.seconds:
                    break
                if not args.no_wake:
                    if now - last_wake >= args.wake_interval:
                        d.write(hc.wake_up())
                        last_wake = now
                        if args.verbose:
                            print("[bridge] sent wake_up", flush=True)
                    # Wake individual trackers that were streaming earlier and
                    # went silent (e.g. inactivity sleep).  Unknown/unused node
                    # numbers are never poked, to avoid RF noise.
                    for n in list(last_seen.keys()):
                        if now - last_seen.get(n, 0.0) > 2.5 and now - last_activate.get(n, 0.0) > args.activate_interval:
                            d.write(hc.activate(n))
                            last_activate[n] = now
                            if args.verbose:
                                print(f"[bridge] sent activate_node({n})", flush=True)

                pkt = d.read(timeout_ms=50)
                if pkt:
                    for frame in iter_frames(buf, pkt):
                        # Status/version frames: 0xF9 on dongle fw v9, 0xE9 on v10.
                        # frame[4] = node id, frame[25] = tracker firmware version (e.g. 16, 19).
                        if frame[2] in (0xE9, 0xF9) and frame[4] <= 14:
                            ver = frame[25]
                            if 1 <= ver <= 250:
                                pending_fw[frame[4]] = ver
                                if frame[4] in nodes:
                                    nodes[frame[4]].set_tracker_fw(ver, now)
                            continue
                        dec = decode_rotation(frame)
                        if dec is None:
                            continue
                        node, (w, x, y, z), acc, mag = dec
                        totals[node] += 1
                        if node not in last_seen:
                            print(f"[bridge] Rebocap node {node} is streaming", flush=True)
                        last_seen[node] = now
                        sv = get_node(node)
                        sv.last_mag = mag
                        sv.last_mag_time = now
                        sv.poll(now)
                        if not args.no_filter:
                            w, x, y, z = sv.qfilter.update((w, x, y, z))
                        if sv.connected:
                            # Convert the tracker quaternion to SlimeVR's Y-up world
                            # (also cancelling the server side -90 deg X offset).
                            w2, x2, y2, z2 = transform_quat(w, x, y, z, args.quat_mode)
                            sv.rotation(x2, y2, z2, w2)
                        elif args.verbose and totals[node] == 1:
                            print(f"[bridge] node {node}: waiting for SlimeVR to accept {sv.mac_str}", flush=True)

                for sv in nodes.values():
                    sv.poll(now)

                if now - last_report >= 5.0:
                    last_report = now
                    if args.print_quats:
                        parts = []
                        for n in sorted(nodes):
                            sv = nodes[n]
                            q = sv.last_quat
                            parts.append(f"n{n}:{'--' if q is None else '({:+.2f},{:+.2f},{:+.2f},{:+.2f})'.format(*q)}")
                        print("[quats] " + " ".join(parts), flush=True)
                    if args.verbose:
                        stats = []
                        for n in sorted(nodes):
                            sv = nodes[n]
                            rate = totals[n]
                            qf = sv.qfilter
                            stats.append(f"n{n}:{sv.connected and 'ok' or 'wait'}:{rate}:hold{qf.dropped}:fix{qf.flip_fixed}")
                        print(f"[bridge] t={now - t0:5.1f}s wxyz=" + " ".join(stats), flush=True)
        except KeyboardInterrupt:
            pass
        finally:
            for sv in nodes.values():
                try:
                    sv.sock.close()
                except Exception:
                    pass
            print(f"[bridge] stopped; frames forwarded: {dict(sorted(totals.items()))}", flush=True)


if __name__ == "__main__":
    main()
