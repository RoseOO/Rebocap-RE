"""RISC-V branch/call xref helper for decrypted firmware using decomp_riscv (Andes-aware).

Usage:
  python rv_xref.py <firmware.bin> to <target_hex> [<target_hex> ...]     # who branches/calls target
  python rv_xref.py <firmware.bin> range <lo_hex> <hi_hex>                # branches landing in range
  python rv_xref.py <firmware.bin> dis <lo_hex> <hi_hex>                  # linear disasm
  python rv_xref.py <firmware.bin> from <lo_hex> <hi_hex>                 # branches/calls originating in range
"""
import sys, os, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import decomp_riscv as dr

CORPUS = {}
BR = ('beq', 'bne', 'blt', 'bge', 'bltu', 'bgeu', 'beqc', 'bnec', 'bbs', 'bbc', 'bbs?', 'j', 'jal', 'c.j', 'c.jal',
      'c.beqz', 'c.bnez', 'c.beq', 'c.bne')


def load(fn):
    if fn not in CORPUS:
        d = open(fn, 'rb').read()
        CORPUS[fn] = dr.disasm(d, 0, 0, len(d))
    return CORPUS[fn]


def parse_ops(op):
    return [x.strip() for x in re.split(r',(?![^()]*\))', op)]


def tgt(a, mn, op):
    if mn not in BR:
        return None
    ops = parse_ops(op)
    last = ops[-1]
    try:
        v = int(last, 16)
    except ValueError:
        return None
    if mn in ('beqc', 'bnec', 'bbs', 'bbc', 'bbs?'):
        return a + v
    if mn in ('j', 'c.j', 'jalr'):
        return a + v if mn != 'jalr' else None
    if mn == 'jal' and len(ops) == 2:
        return a + v
    if mn == 'jal' and len(ops) == 1:
        return a + v
    if mn.startswith(('beq', 'bne', 'blt', 'bge', 'c.beq', 'c.bne')):
        return a + v
    return None


def main():
    fn, cmd = sys.argv[1], sys.argv[2]
    ins = load(fn)
    if cmd == 'to':
        targets = set(int(x, 16) for x in sys.argv[3:])
        for a, sz, h, mn, op in ins:
            t = tgt(a, mn, op)
            if t in targets:
                print('XREF %06x -> %06x : %s %s' % (a, t, mn, op))
    elif cmd == 'from':
        lo, hi = int(sys.argv[3], 16), int(sys.argv[4], 16)
        for a, sz, h, mn, op in ins:
            if lo <= a < hi:
                t = tgt(a, mn, op)
                if t is not None:
                    print('%06x -> %06x : %s %s' % (a, t, mn, op))
    elif cmd == 'range':
        lo, hi = int(sys.argv[3], 16), int(sys.argv[4], 16)
        for a, sz, h, mn, op in ins:
            t = tgt(a, mn, op)
            if t is not None and lo <= t < hi:
                print('XREF %06x -> %06x : %s %s' % (a, t, mn, op))
    elif cmd == 'dis':
        lo, hi = int(sys.argv[3], 16), int(sys.argv[4], 16)
        for a, sz, h, mn, op in ins:
            if lo <= a < hi:
                print('%06x: %-10s %-8s %s' % (a, h, mn, op))


if __name__ == '__main__':
    main()
