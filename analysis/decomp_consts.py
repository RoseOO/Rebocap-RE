"""Dump referenced float constants (lui reg,hi ; flw f, lo(reg)) from a .lst.
Assumes literal-pool addresses 0x2000xxxx map to file offset xxxx (as observed in firm_19/18).
Usage: python decomp_consts.py <image> <lst> [lo hi]
"""
import sys, re, struct
img, lst = sys.argv[1], sys.argv[2]
lo = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0
hi = int(sys.argv[4], 16) if len(sys.argv) > 4 else 0x20000000
d = open(img, 'rb').read()
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        ins.append((int(m.group(1), 16), m.group(3), m.group(4)))
regs = {}
refs = {}
for a, mn, op in ins:
    if mn == 'lui':
        r, imm = op.split(',')
        regs[r.strip()] = int(imm, 16) << 12
    elif mn == 'flw':
        m = re.match(r'(\S+),\s*(-?0x[0-9a-f]+)\((\S+)\)', op)
        if m and m.group(3) in regs:
            addr = (regs[m.group(3)] + int(m.group(2), 16)) & 0xffffffff
            refs.setdefault(addr, []).append(a)
    elif mn in ('addi', 'c.addi') and ',' in op:
        # invalidate reg if written
        r = op.split(',')[0].strip()
        if r in regs and mn == 'addi': del regs[r]
for addr in sorted(refs):
    off = addr - 0x20000000
    if not (0 <= off <= len(d) - 4): continue
    f = struct.unpack_from('<f', d, off)[0]
    u = struct.unpack_from('<I', d, off)[0]
    if lo <= addr <= hi:
        print('%08x (off %05x) = %08x  %-14.7g  refs=%s' % (addr, off, u, f, ','.join('%x' % x for x in refs[addr][:6])))
