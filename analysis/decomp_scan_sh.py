import sys, re
lst = sys.argv[1]
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        ins.append((int(m.group(1), 16), m.group(3), m.group(4)))
# windows with many halfword stores to small offsets
hits = []
for i, (a, mn, op) in enumerate(ins):
    if mn in ('sh', 'c.sh'):
        m = re.match(r'(\S+),\s*(-?0x[0-9a-f]+)\((\S+)\)', op)
        if m and 0 <= int(m.group(2), 16) < 0x30:
            hits.append(i)
# group
groups = []
for i in hits:
    if groups and i - groups[-1][-1] <= 25:
        groups[-1].append(i)
    else:
        groups.append([i])
for g in groups:
    if len(g) >= 5:
        a0, a1 = ins[g[0]][0], ins[g[-1]][0]
        ops = [ins[i][2] for i in g]
        if any('c.' in o for o in ops) and False: pass
        # skip stack frames (sp)
        if all('(sp)' in ins[i][2] for i in g): continue
        print('%06x..%06x  n=%d' % (a0, a1, len(g)), ' | '.join('%03x:%s' % (ins[i][0] - a0, ins[i][2]) for i in g))
