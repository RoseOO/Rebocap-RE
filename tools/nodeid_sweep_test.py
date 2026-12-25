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


def nodeid_body(old: int, new: int, chip: bytes, x: int, msg: int, variant: str = "chip",
                tail_field: int = 11, tail_byte: int = 0xEF, crc: int | None = None) -> bytes:
    b = bytearray(32)
    b[0] = 0x23
    b[1] = 0
    b[2] = 0xC8
    b[3] = old & 0xFF
    mid = 0x8000 | (msg & 0x7FFF)
    b[4] = mid & 0xFF
    b[5] = (mid >> 8) & 0xFF
    b[9] = x & 0xFF
    b[10] = 0xAE
    b[11] = tail_byte & 0xFF
    b[12] = 0
    b[13] = 0
    if crc is not None:
        b[12] = crc & 0xFF
        b[13] = (crc >> 8) & 0xFF
    b[14] = new & 0xFF
    b[15] = (0x23 + sum(b[2:15])) & 0xFF
    if variant == "chip":
        tail = bytes(chip)
    elif variant == "rev":
        tail = bytes(chip)[::-1]
    elif variant == "zeros":
        tail = bytes(16)
    elif variant == "ones":
        tail = bytes([0xFF] * 16)
    else:
        raise ValueError(variant)
    b[16:32] = tail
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


def poll(d: RebocapDongle, stream: bytearray, chip_by_node: dict[int, bytes], limit: float = 0.05) -> list[bytes]:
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
            if (t & 0x0F) == 9 and (t & 0xE0) != 0xE0 and node < 15:
                chip_by_node[node] = bytes(f[13:29])
    return frames


def sweep(d: RebocapDongle, stream: bytearray, chip_by_node: dict[int, bytes], old: int, new: int,
          chip: bytes, variant: str, spacing: float, msg_start: int, max_x: int = 256,
          tail_field: int = 11, tail_byte: int = 0xEF, verbose: bool = True) -> tuple[bool, int]:
    msg = msg_start
    for x in range(max_x):
        body = nodeid_body(old, new, chip, x, msg, variant, tail_field, tail_byte)
        msg += 1
        if d.write(wrap(body)) is None:
            print(f"  write failed at x={x}")
            break
        poll(d, stream, chip_by_node, spacing)
        # success detection: the chip id now shows up as node `new`
        if chip_by_node.get(new) == bytes(chip):
            if verbose:
                print(f"  SUCCESS: node {old} -> {new} confirmed (CHECK-2 byte x={x})")
            return True, x
        if verbose and x % 32 == 31:
            print(f"  sent x={x} ({new} present: {new in chip_by_node})")
    return False, -1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--old", type=int, required=True)
    ap.add_argument("--new", type=int, required=True)
    ap.add_argument("--variant", choices=["chip", "rev", "zeros", "ones"], default="chip")
    ap.add_argument("--spacing", type=float, default=0.025)
    ap.add_argument("--no-revert", action="store_true")
    ap.add_argument("--print-frame", action="store_true", help="print one frame hex and exit (no dongle needed)")
    args = ap.parse_args()
    if args.print_frame:
        chip = bytes(range(16))
        body = nodeid_body(args.old, args.new, chip, 0, 1, args.variant)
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
        ok, x = sweep(d, stream, chip_by_node, args.old, args.new, chip, args.variant, args.spacing, 0x100)
        if not ok:
            print("sweep finished without confirmation; nodes now:", sorted(chip_by_node))
            return 2
        # confirm a few frames under the new id
        poll(d, stream, chip_by_node, 0.5)
        print("chip id now at node", args.new)
        if not args.no_revert:
            print(f"reverting {args.new} -> {args.old} ...")
            ok2, x2 = sweep(d, stream, chip_by_node, args.new, args.old, chip, args.variant, args.spacing, 0x101)
            if not ok2:
                print("REVERT FAILED - tracker still at", args.new)
                return 3
            poll(d, stream, chip_by_node, 0.5)
            print(f"reverted to node {args.old} (CHECK-2 byte x={x2})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
