"""Find auipc-based references to a target address in a .lst.
Usage: python decomp_findaddr.py <lst> <hexaddr> [hexaddr...]
Looks for `auipc r, hi` followed within 8 insns by an insn using `r` with offset lo (addi/lw/sw/lb/...).
Reports pc-relative result.
"""
import sys, re
lst = sys.argv[1]
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        ins.append((int(m.group(1), 16), m.group(3), m.group(4)))
targets = set(int(t, 16) for t in sys.argv[2:])
pend = {}
for k, (a, mn, op) in enumerate(ins):
    if mn == 'auipc':
        r, imm = op.split(',')
        imm = int(imm, 16)
        pend[r.strip()] = ((a + (imm << 12)) & 0xffffffff, a)
    else:
        # check any pending auipc reg used as base with imm
        for r, (base, pca) in list(pend.items()):
            off = None
            m = re.search(r'(-?0x[0-9a-f]+)\(' + re.escape(r) + r'\)', op)
            if m:
                off = int(m.group(1), 16)
            elif mn == 'addi':
                parts = [p.strip() for p in op.split(',')]
                if len(parts) == 3 and parts[1] == r:
                    try: off = int(parts[2], 16)
                    except ValueError: off = None
            if off is not None and mn not in ('auipc',):
                if off >= 0x80000000: off -= 0x100000000
                t = (base + off) & 0xffffffff
                if t in targets:
                    print('%08x: %s %s   -> %08x (auipc @ %08x)' % (a, mn, op, t, pca))
        # invalidate written regs (simple)
        if mn in ('addi', 'lui', 'lw', 'flw', 'add', 'mv', 'c.mv', 'c.lw', 'c.lwsp', 'lwsp') and ',' in op:
            r = op.split(',')[0].strip()
            if mn != 'lw' and mn != 'flw' or True:
                pend.pop(r, None)
