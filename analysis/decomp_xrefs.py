"""Find direct calls/branches and auipc+jalr call targets in a .lst produced by decomp_disasm_all.py.
Usage: python decomp_xrefs.py <lst> <hexaddr> [hexaddr...]
Also:  python decomp_xrefs.py <lst> --calls   (list all auipc+jalr computed call targets)
"""
import sys, re
lst = sys.argv[1]
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        ins.append([int(m.group(1), 16), m.group(2), m.group(3), m.group(4)])
addr2i = {x[0]: k for k, x in enumerate(ins)}

def resolve_jalr(k):
    # look back up to 4 insns for auipc writing the same reg as jalr base
    a, b, mn, op = ins[k]
    if mn != 'jalr':
        return None
    parts = [p.strip() for p in op.split(',')]
    if len(parts) < 2:
        return None
    base = parts[1]
    for j in range(k - 1, max(-1, k - 6), -1):
        a2, b2, mn2, op2 = ins[j]
        if mn2 == 'auipc' and op2.startswith(base + ','):
            imm = int(op2.split(',')[1], 16)
            if imm >= 0x80000000: imm -= 0x100000000
            v = (a2 + (imm << 12)) & 0xffffffff
            off = int(parts[2], 16) if len(parts) > 2 else 0
            if off >= 0x80000000: off -= 0x100000000
            return (v + off) & 0xffffffff, j
    return None

def jal_target(x):
    s = x[3].split(',')[-1].strip()
    v = int(s, 16)
    if s.startswith('-'):
        return (x[0] + v) & 0xffffffff
    return v

calls = []
for k, x in enumerate(ins):
    if x[2] in ('jal', 'j', 'c.j', 'jalr', 'c.jalr'):
        calls.append(k)

if '--calls' in sys.argv:
    import collections
    cnt = collections.Counter()
    for k in calls:
        x = ins[k]
        if x[2] == 'jal':
            t = jal_target(x)
            cnt[t] += 1
        elif x[2] == 'jalr':
            r = resolve_jalr(k)
            if r: cnt[r[0]] += 1
    for t, c in cnt.most_common(100):
        print('%08x %d' % (t, c))
else:
    targets = set(int(t, 16) for t in sys.argv[2:])
    for k in calls:
        x = ins[k]
        if x[2] == 'jal':
            t = jal_target(x)
            if t in targets:
                print('call site %08x -> %08x  (%s %s)' % (x[0], t, x[2], x[3]))
        elif x[2] == 'jalr':
            r = resolve_jalr(k)
            if r and r[0] in targets:
                print('call site %08x -> %08x  (auipc at %08x)' % (x[0], r[0], ins[r[1]][0]))
