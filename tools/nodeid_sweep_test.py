#!/usr/bin/env python3
"""Standalone Rebocap node-ID change experiment (0x23 authenticated frame).

Opens the USB dongle directly (stop SlimeVR / close the Rebocap app first),
captures a node's 16-byte chip ID from its 0x09/0x19 frames, then sends the
0x23 node-ID change frame while sweeping the free CHECK-2 byte body[9].

  python nodeid_sweep_test.py --old 7 --new 8
  python nodeid_sweep_test.py --old 7 --new 8 --variant rev
  python nodeid_sweep_test.py --old 7 --new 8 --variant zeros --no-revert

If the tracker moves to the new ID the script stops the sweep, prints the
accepted CHECK-2 byte, and (unless --no-revert) sweeps it back to the old ID.
"""
from __future__ import annotations

import argparse
import collections
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rebocap_usb import RebocapDongle  # noqa: E402

# wake_up (same as tools/rebocap_capture.py START_CMD)
WAKE = bytes.fromhex(
    "ea ea 27 00 c8 c8 01 00 00 00 00 00 00 00 b4 00 "
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 "
    "00 00 af af"
)


def wrap(body: bytes) -> bytes:
    assert len(body) == 32
    return b"\xea\xea" + body + b"\xaf\xaf"


def normal_frame(old: int, new: int) -> bytes:
    """Working uncrypted 0x23 normal-variant frame (verified live on fw v19)."""
    b = bytearray(32)
    b[0] = 0x23
    b[3] = old & 0xFF
    b[14] = new & 0xFF
    b[15] = (0x23 + sum(b[2:15])) & 0xFF
    data = bytes(b[i] for i in range(30) if i != 1 and not 6 <= i <= 9)
    b[30:32] = crc16_ccitt_false(data).to_bytes(2, "little")
    return wrap(bytes(b))


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def tail_variant(chip: bytes, variant: str) -> bytes:
    chip = bytes(chip)
    if variant == "chip":
        return chip
    if variant == "rev":
        return chip[::-1]
    if variant == "wordswap":
        return b"".join(chip[i:i + 4][::-1] for i in range(0, 16, 4))
    if variant == "wordrev":
        return b"".join(reversed([chip[i:i + 4] for i in range(0, 16, 4)]))
    if variant == "addconst":
        import struct
        words = struct.unpack("<4I", chip)
        consts = (0x3AE2C671, 0x3AE2CA59, 0x3AE2CE41, 0x3AE2D229)
        return struct.pack("<4I", *[(w + c) & 0xFFFFFFFF for w, c in zip(words, consts)])
    if variant == "halfswap":
        return b"".join(chip[i:i + 2][::-1] for i in range(0, 16, 2))
    if variant == "halfrev":
        return b"".join(reversed([chip[i:i + 2] for i in range(0, 16, 2)]))
    if variant == "not":
        return bytes((~b) & 0xFF for b in chip)
    if variant == "zeros":
        return bytes(16)
    if variant == "ones":
        return bytes([0xFF] * 16)
    raise ValueError(variant)


def nodeid_body(old: int, new: int, chip: bytes, x: int, msg: int, variant: str = "chip",
                mode: str = "ef", body2: int = 0xC8, msg_highbit: bool = True) -> bytes:
    b = bytearray(32)
    b[0] = 0x23
    b[1] = 0
    b[2] = body2 & 0xFF
    b[3] = old & 0xFF
    mid = ((0x8000 if msg_highbit else 0) | (msg & 0x7FFF))
    b[4] = mid & 0xFF
    b[5] = (mid >> 8) & 0xFF
    b[9] = x & 0xFF
    b[10] = 0xAE
    b[11] = 0xED if mode == "ed" else 0xEF
    b[12] = 0
    b[13] = 0
    b[14] = new & 0xFF
    b[16:32] = tail_variant(chip, variant)
    if mode == "ed":
        # CRC-16/CCITT-FALSE over body[0], body[2..5], body[10..11], body[14], body[16..31]
        covered = bytes([b[0]]) + bytes(b[2:6]) + bytes(b[10:12]) + bytes(b[14:15]) + bytes(b[16:32])
        crc = crc16_ccitt_false(covered)
        b[12] = crc & 0xFF
        b[13] = (crc >> 8) & 0xFF
    b[15] = (0x23 + sum(b[2:15])) & 0xFF
    return bytes(b)


def extract_frames(stream: bytearray) -> list[bytes]:
    out = []
    while True:
        s = stream.find(b"\xae\xae")
        if s < 0:
            if len(stream) > 1:
                del stream[:-1]
            break
        if len(stream) - s < 36:
            if s:
                del stream[:s]
            break
        if stream[s + 34:s + 36] == b"\xfa\xfa":
            out.append(bytes(stream[s:s + 36]))
            del stream[:s + 36]
        else:
            del stream[:s + 1]
    return out


def poll(d: RebocapDongle, stream: bytearray, chip_by_node: dict[int, bytes], limit: float = 0.05,
         last_seen: dict[int, float] | None = None) -> list[bytes]:
    frames = []
    end = time.time() + limit
    while time.time() < end:
        pkt = d.read(10)
        if not pkt:
            continue
        stream.extend(pkt)
        for f in extract_frames(stream):
            frames.append(f)
            t = f[2]
            node = f[4]
            if last_seen is not None and node < 15 and ((t & 0x0F) == 8 or (t & 0x0F) == 9):
                last_seen[node] = time.time()
            if (t & 0x0F) == 9 and (t & 0xE0) != 0xE0 and node < 15:
                chip_by_node[node] = bytes(f[13:29])
    return frames


def sweep(d: RebocapDongle, stream: bytearray, chip_by_node: dict[int, bytes], old: int, new: int,
          chip: bytes, variant: str, spacing: float, msg_start: int, max_x: int = 256,
          mode: str = "ef", body2: int = 0xC8, msg_highbit: bool = True, verbose: bool = True) -> tuple[bool, int]:
    msg = msg_start
    last_seen: dict[int, float] = {}
    poll(d, stream, chip_by_node, 0.05, last_seen)
    gaps: list[tuple[int, float]] = []
    for x in range(max_x):
        body = nodeid_body(old, new, chip, x, msg, variant, mode, body2, msg_highbit)
        msg = (msg + 1) & 0x7FFF or 1
        if d.write(wrap(body)) is None:
            print(f"  write failed at x={x}")
            break
        poll(d, stream, chip_by_node, spacing, last_seen)
        # success detection: the chip id now shows up as node `new`
        if chip_by_node.get(new) == bytes(chip):
            if verbose:
                print(f"  SUCCESS: node {old} -> {new} confirmed (CHECK-2 byte x={x})")
            return True, x
        now = time.time()
        gap = now - last_seen.get(old, now)
        if gap > 0.20:
            gaps.append((x, gap))
            if verbose:
                print(f"  NOTE: node {old} silent for {gap*1000:.0f} ms after x={x}")
        if verbose and x % 32 == 31:
            print(f"  sent x={x} ({new} present: {new in chip_by_node})")
    if verbose and gaps:
        print(f"  old node dropouts during sweep: {gaps[:12]} (total {len(gaps)})")
    return False, -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", type=int, required=True)
    ap.add_argument("--new", type=int, required=True)
    ap.add_argument("--variant", choices=["chip", "rev", "wordswap", "wordrev", "addconst", "halfswap", "halfrev", "not", "zeros", "ones"], default="chip")
    ap.add_argument("--mode", choices=["ef", "ed", "normal"], default="normal")
    ap.add_argument("--body2", type=lambda s: int(s, 0), default=0xC8)
    ap.add_argument("--no-msg-highbit", action="store_true")
    ap.add_argument("--spacing", type=float, default=0.03)
    ap.add_argument("--no-revert", action="store_true")
    ap.add_argument("--print-frame", action="store_true", help="print one frame hex and exit (no dongle needed)")
    args = ap.parse_args()
    msg_highbit = not args.no_msg_highbit
    if args.print_frame:
        chip = bytes(range(16))
        body = nodeid_body(args.old, args.new, chip, 0, 1, args.variant, args.mode, args.body2, msg_highbit)
        print(wrap(body).hex())
        return 0

    stream = bytearray()
    chip_by_node: dict[int, bytes] = {}
    with RebocapDongle(read_timeout_ms=20) as d:
        print("opened", d.path)
        d.write(WAKE)
        poll(d, stream, chip_by_node, 1.0)
        if args.old not in chip_by_node:
            print(f"node {args.old} not seen; active nodes: {sorted(chip_by_node)}")
            return 1
        chip = chip_by_node[args.old]
        print(f"node {args.old} chip id: {chip.hex()}  (nodes seen: {sorted(chip_by_node)})")
        if args.mode == "normal":
            frame = normal_frame(args.old, args.new)
            print("normal frame:", frame.hex())
            for _ in range(3):
                d.write(frame)
                poll(d, stream, chip_by_node, 0.07)
            poll(d, stream, chip_by_node, 0.7)
            if chip_by_node.get(args.new) != bytes(chip):
                print("normal mode: no confirmation; nodes now:", sorted(chip_by_node))
                return 2
            print(f"SUCCESS: node {args.old} -> {args.new} (normal 0x23 frame)")
            if not args.no_revert:
                rframe = normal_frame(args.new, args.old)
                for _ in range(3):
                    d.write(rframe)
                    poll(d, stream, chip_by_node, 0.07)
                poll(d, stream, chip_by_node, 0.7)
                if chip_by_node.get(args.old) != bytes(chip):
                    print("REVERT FAILED; nodes now:", sorted(chip_by_node))
                    return 3
                print(f"reverted to node {args.old}")
            return 0
        ok, x = sweep(d, stream, chip_by_node, args.old, args.new, chip, args.variant, args.spacing,
                      msg_start=0x100, max_x=256, mode=args.mode, body2=args.body2, msg_highbit=msg_highbit)
        if not ok:
            print("sweep finished without confirmation; nodes now:", sorted(chip_by_node))
            return 2
        # confirm a few frames under the new id
        poll(d, stream, chip_by_node, 0.5)
        print("chip id now at node", args.new)
        if not args.no_revert:
            print(f"reverting {args.new} -> {args.old} ...")
            ok2, x2 = sweep(d, stream, chip_by_node, args.new, args.old, chip, args.variant, args.spacing,
                            msg_start=0x101, max_x=256, mode=args.mode, body2=args.body2, msg_highbit=msg_highbit)
            if not ok2:
                print("REVERT FAILED - tracker still at", args.new)
                return 3
            poll(d, stream, chip_by_node, 0.5)
            print(f"reverted to node {args.old} (CHECK-2 byte x={x2})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
