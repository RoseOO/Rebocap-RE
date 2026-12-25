"""Verify the native whitening/un-whitening of 0x18 frames using the chip-id/key from 0x09 frames.
Native (0x1f4800) XORs body[6..0x1d] with:
   key = body[0x1e:0x20] (u16, repeated)
   pad = state.chip_id (16 bytes, = last 0x09 frame body[0xb:0x1b])
   body[6..0x15] ^= pad[0..15] ^ key(repeated 8x)
   body[0x16..0x1d] ^= pad[0..7] ^ key(repeated 4x)
Usage: python verify_whiten.py <capture.bin>
"""
import struct
import sys


def frames(data):
    i = 0
    n = len(data)
    while i + 36 <= n:
        if data[i] == 0xAE and data[i + 1] == 0xAE and data[i + 34] == 0xFA and data[i + 35] == 0xFA:
            yield data[i + 2:i + 34]
            i += 36
        else:
            i += 1


def unwhite(body, chip16):
    b = bytearray(body)
    key = struct.unpack_from('<H', b, 0x1e)[0]
    k = struct.pack('<H', key)
    # 8 words at 6..0x15
    for i in range(16):
        b[6 + i] ^= chip16[i] ^ k[i & 1]
    # 4 words at 0x16..0x1d
    for i in range(8):
        b[0x16 + i] ^= chip16[i] ^ k[i & 1]
    return bytes(b)


def qnorm(body):
    q = struct.unpack_from('<4h', body, 6)
    return q, (sum(x * x for x in q) ** 0.5) / 30000.0


def main():
    data = open(sys.argv[1], 'rb').read()
    chip = {}          # node -> 16-byte key (state+0xd)
    raw_ok = un_ok = 0
    shown = 0
    for body in frames(data):
        t = body[0]
        lo = t & 0xf
        node = body[2]
        if lo == 9 and (t & 0xe0) != 0xe0:
            if node < 0xf:
                chip[node] = body[0xb:0x1b]
            continue
        if lo == 8 and node < 0xf:
            q, n_raw = qnorm(body)
            key = chip.get(node, b'\0' * 16)
            ub = unwhite(body, key)
            uq, n_un = qnorm(ub)
            raw_ok += 0.99 <= n_raw <= 1.01
            un_ok += 0.99 <= n_un <= 1.01
            if shown < 12:
                shown += 1
                print('node %2d t=%02x rawq=%s |raw|=%.3f  unhitened q=%s |q|=%.3f key_body1e=%04x' % (
                    node, t, q, n_raw, uq, n_un, struct.unpack_from('<H', body, 0x1e)[0]))
    print('raw quat norm in [0.99,1.01]:', raw_ok, ' un-whitened:', un_ok, ' nodes with chip:', sorted(chip))


if __name__ == '__main__':
    main()
