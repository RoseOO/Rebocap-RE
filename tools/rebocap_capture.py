#!/usr/bin/env python3
"""
Capture raw EP 0x84 frames from a Rebocap RX dongle without the Rebocap app.

Usage:
    python rebocap_capture.py --seconds 10 --out ../../analysis/usb_frames.bin
    python rebocap_capture.py --seconds 10 --analyze

Frame layout observed so far (all little endian):
    AE AE | type u8 | sequence u8 | ... payload ... | FA FA
Total frame length is 36 bytes for the frames seen on current firmware.
"""

from __future__ import annotations

import argparse
import binascii
import collections
import os
import struct
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rebocap_usb import RebocapDongle  # noqa: E402

# Host -> dongle start/enable command captured from the Rebocap app (EP 0x05).
# Once written, the dongle starts polling all paired trackers and streaming
# 0x18/0x19/0x1d sensor/status packets.  Without it the dongle only emits idle
# 0x1d keepalives.
START_CMD = bytes.fromhex(
    "ea ea 27 00 c8 c8 01 00 00 00 00 00 00 00 b4 00 "
    "00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 00 "
    "00 00 af af"
)


def frame_len(frame: bytes) -> int:
    return len(frame)


def parse_frames(blob: bytes) -> list[bytes]:
    """Split a raw capture into frames (AE AE ... FA FA), resyncing on garbage."""
    frames = []
    i = 0
    n = len(blob)
    while i < n - 1:
        if blob[i] == 0xAE and blob[i + 1] == 0xAE:
            j = blob.find(b"\xfa\xfa", i + 3)
            if j == -1:
                break
            frames.append(blob[i : j + 2])
            i = j + 2
        else:
            i += 1
    return frames


def analyze(frames: list[bytes], verbose: int = 6) -> None:
    by_type: dict[int, list[bytes]] = collections.defaultdict(list)
    for f in frames:
        if len(f) >= 5:
            by_type[f[2]].append(f)
    print(f"frames={len(frames)} types={len(by_type)}")
    for t, fs in sorted(by_type.items()):
        lens = collections.Counter(len(f) for f in fs)
        print(f"\n== type 0x{t:02x} ({t}) count={len(fs)} lengths={dict(lens)}")
        for f in fs[:verbose]:
            print("  " + f.hex(" "))
            print("    " + " ".join(f"{b:02x}" for b in f))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--out", default=None, help="write raw frames (length-prefixed) to file")
    ap.add_argument("--analyze", action="store_true")
    ap.add_argument("--verbose", type=int, default=6)
    ap.add_argument("--path", default=None)
    ap.add_argument("--no-start", action="store_true", help="do not send the start/enable command to the dongle")
    args = ap.parse_args()

    frames: list[bytes] = []
    with RebocapDongle(args.path, read_timeout_ms=200) as d:
        print("opened", d.path)
        print("pipes", [(hex(p), t, m) for p, t, m in d.pipes])
        if not args.no_start:
            r = d.write(START_CMD)
            print("start cmd ->", "ok" if r else "failed")
            time.sleep(0.15)
        t0 = time.time()
        last_report = t0
        while time.time() - t0 < args.seconds:
            pkt = d.read()
            if not pkt:
                continue
            now = time.time()
            frames.append(pkt)
            if now - last_report >= 1.0:
                last_report = now
                print(f"t={now - t0:5.1f}s frames={len(frames)} last={len(pkt)}B")
    print(f"captured {len(frames)} packets in {args.seconds}s")

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "wb") as fh:
            for f in frames:
                fh.write(struct.pack("<H", len(f)) + f)
        print("wrote", args.out)

    if args.analyze:
        # normalize to concatenated bytes so parse_frames can re-split
        analyze(frames, verbose=args.verbose)


if __name__ == "__main__":
    main()
