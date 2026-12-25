import sys, re, collections
lst = sys.argv[1]
ins = []
for line in open(lst, encoding='utf-8'):
    m = re.match(r'([0-9a-f]{8}): (\S*)\s+(\S+)\s*(.*)', line.rstrip('\n'))
    if m:
        a = int(m.group(1), 16)
        ins.append((a, m.group(2), m.group(3), m.group(4)))
# cluster float instructions
fl = [x for x in ins if x[2].startswith('f') and x[2] not in ('fence.i',)]
clusters = []
for x in fl:
    if clusters and x[0] - clusters[-1][1] < 0x100:
        clusters[-1][1] = x[0]; clusters[-1][2] += 1
    else:
        clusters.append([x[0], x[0], 1])
print('float insns', len(fl))
for c in clusters:
    if c[2] >= 10:
        print('  %06x - %06x  count=%d' % (c[0], c[1], c[2]))
# call targets
calls = collections.Counter()
for i, x in enumerate(ins):
    if x[2] == 'jal' and x[3].startswith('ra,'):
        calls[int(x[3].split(',')[1], 16)] += 1
print('top direct call targets:')
for t, c in calls.most_common(40):
    print('  %06x %d' % (t, c))
