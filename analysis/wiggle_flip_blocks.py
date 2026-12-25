"""Detect sign-flip blocks in the 0x18 stream: a component whose sign disagrees with a
rolling median of its neighbours (magnitude comparable). Reports block lengths and
cross-node / cross-field clustering in time.
"""
import sys, struct, collections, statistics
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames

path = sys.argv[1]
per = collections.defaultdict(list)   # node -> list of (frame_seq, q[4], a[3], m[3])
seq = 0
allframes = []
for off, f in frames(path):
    b = f[2:34]
    if b[0] != 0x18:
        continue
    w, x, y, z = struct.unpack_from('<4h', b, 6)
    ax, ay, az = struct.unpack_from('<3h', b, 14)
    mx, my, mz = struct.unpack_from('<3h', b, 20)
    per[b[2]].append((seq, (w, x, y, z), (ax, ay, az), (mx, my, mz)))
    seq += 1

K = 7
blocks = []  # (node, field, start_idx, end_idx_inclusive, seq0, seq1)
for node, rows in sorted(per.items()):
    n = len(rows)
    names = ['qw', 'qx', 'qy', 'qz', 'ax', 'ay', 'az', 'mx', 'my', 'mz']
    for fi in range(10):
        gi = 0 if fi < 4 else (1 if fi < 7 else 2)
        ci = fi if fi < 4 else (fi - 4 if fi < 7 else fi - 7)
        vals = [r[1 + gi][ci] for r in rows]
        state = []
        for i in range(n):
            nb = [vals[j] for j in range(max(0, i-K), min(n, i+K+1)) if j != i]
            med = statistics.median(nb)
            v = vals[i]
            # flipped if opposite sign to local median and magnitudes within factor 3
            if med != 0 and v * med < 0 and abs(v) > 1000 and abs(v) > 0.3 * abs(med) and abs(v) < 3 * abs(med):
                state.append(1)
            else:
                state.append(0)
        i = 0
        while i < n:
            if state[i]:
                j = i
                while j + 1 < n and state[j+1]:
                    j += 1
                blocks.append((node, names[fi], i, j, rows[i][0], rows[j][0], j - i + 1, vals[i], vals[j]))
                i = j + 1
            else:
                i += 1

print('total flip blocks', len(blocks))
bylen = collections.Counter(min(b[6], 20) for b in blocks)
print('block length histogram (20=20+):', sorted(bylen.items()))
byname = collections.Counter(b[1] for b in blocks)
print('per field:', dict(byname))
bynode = collections.Counter(b[0] for b in blocks)
print('per node:', dict(bynode))
print('\nfirst 40 blocks: node field idx0 idx1 len seq0 seq1  v0 v1')
for b in blocks[:40]:
    print('  n%d %-2s %5d..%5d len=%4d seq=%6d..%6d  %6d -> %6d' % (b[0], b[1], b[2], b[3], b[6], b[4], b[5], b[7], b[8]))
# cross-node clustering: for each block, count blocks of other nodes overlapping in global seq
ov = collections.Counter()
for b in blocks:
    c = 0
    for o in blocks:
        if o[0] != b[0] and not (o[5] < b[4] or o[4] > b[5]):
            c += 1
    ov[min(c, 10)] += 1
print('overlapping blocks from other nodes histogram (10=10+):', sorted(ov.items()))
