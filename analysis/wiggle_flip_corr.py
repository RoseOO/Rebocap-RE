import sys, struct, collections, statistics
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames
path = sys.argv[1]
per = collections.defaultdict(list)
for off, f in frames(path):
    b = f[2:34]
    if b[0] != 0x18: continue
    per[b[2]].append((b[1], b[3], struct.unpack_from('<10h', b, 6)))
K = 7
flip_frames = collections.Counter()   # field -> set of indices
for node, rows in sorted(per.items()):
    n = len(rows)
    for fi in range(10):
        gi = 0 if fi < 4 else (1 if fi < 7 else 2)
        ci = fi if fi < 4 else (fi - 4 if fi < 7 else fi - 7)
        vals = [r[2][fi] for r in rows]
        for i in range(n):
            nb = [vals[j] for j in range(max(0, i-K), min(n, i+K+1)) if j != i]
            med = statistics.median(nb); v = vals[i]
            if med != 0 and v * med < 0 and abs(v) > 1000 and abs(v) > 0.3*abs(med) and abs(v) < 3*abs(med):
                flip_frames[(node, fi, i)] = 1
# correlate with header nibble
names = ['qw','qx','qy','qz','ax','ay','az','mx','my','mz']
c = collections.Counter()
for (node, fi, i), _ in flip_frames.items():
    hdr = per[node][i][0]
    c[(names[fi], hdr >> 4)] += 1
print('flip counts by (field, hi nibble):')
for f in names:
    print('  %-2s' % f, {k[1]: v for k, v in sorted(c.items()) if k[0] == f})
# how many fields flip in the same frame
byframe = collections.Counter()
for (node, fi, i) in flip_frames:
    byframe[(node, i)] += 1
print('fields flipping together per frame:', sorted(collections.Counter(byframe.values()).items()))
# frames where q flips: what fraction of all frames? and header distribution overall
allhdr = collections.Counter()
qflip_i = collections.defaultdict(set)
for (node, fi, i) in flip_frames:
    if fi < 4: qflip_i[node].add(i)
for node, rows in per.items():
    for r in rows: allhdr[r[0] >> 4] += 1
print('all frames hi nibble:', dict(sorted(allhdr.items())))
for node, rows in sorted(per.items()):
    qs = qflip_i[node]
    print('node %d: q-flip frames %d / %d; header hi nibble of q-flip frames: %s' % (node, len(qs), len(rows), dict(sorted(collections.Counter(rows[i][0] >> 4 for i in qs).items()))))
