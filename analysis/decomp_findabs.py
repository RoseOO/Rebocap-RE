"""Find absolute address construction (lui reg,hi [+ addi reg,reg,lo] or auipc) in a .lst.
Usage: python decomp_findabs.py <lst> <hexaddr> [hexaddr...]
Also finds auipc sequences with memory-form offsets.
"""
import sys, re
lst = sys.argv[1]
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        ins.append((int(m.group(1), 16), m.group(3), m.group(4)))
targets = set(int(t, 16) for t in sys.argv[2:])
lui = {}
for k, (a, mn, op) in enumerate(ins):
    if mn == 'lui':
        r, imm = op.split(',')
        lui[r.strip()] = int(imm, 16) << 12
        continue
    if mn == 'auipc':
        r, imm = op.split(',')
        lui[r.strip()] = (a + (int(imm, 16) << 12)) & 0xffffffff
        continue
    handled = False
    if mn == 'addi':
        parts = [p.strip() for p in op.split(',')]
        if len(parts) == 3 and parts[1] in lui:
            base = lui[parts[1]]
            try: off = int(parts[2], 16)
            except ValueError: off = 0
            t = (base + off) & 0xffffffff
            if t in targets:
                print('%08x: %s %s -> %08x' % (a, mn, op, t))
            handled = True
    for r, base in list(lui.items()):
        m = re.search(r'(-?0x[0-9a-f]+)\(' + re.escape(r) + r'\)', op)
        if m:
            off = int(m.group(1), 16)
            if off >= 0x80000000: off -= 0x100000000
            t = (base + off) & 0xffffffff
            if t in targets:
                print('%08x: %s %s -> %08x' % (a, mn, op, t))
    # invalidate destination register for common writes
    if mn in ('addi', 'add', 'lw', 'flw', 'lb', 'lbu', 'lh', 'lhu', 'mv', 'c.mv', 'c.lw', 'c.lwsp', 'c.flw', 'c.flwsp', 'andi', 'ori', 'xori', 'slli', 'srli', 'sub', 'mul', 'divu', 'remu', 'mulhu', 'li', 'c.li', 'c.lui', 'lui', 'auipc'):
        r = op.split(',')[0].strip()
        if r in lui and not (mn == 'addi' and r in op.split(',')[1:2]):
            lui.pop(r, None)
        if mn == 'addi' and handled:
            pass
