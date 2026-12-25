import sys, struct, collections, statistics
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames
path = sys.argv[1]; node = int(sys.argv[2]) if len(sys.argv) > 2 else 0
hi = collections.Counter(); b3 = collections.Counter(); b4 = collections.Counter(); b0 = collections.Counter()
rows = []
for off, f in frames(path):
    bd = f[2:34]
    if bd[0] != 0x18 or bd[2] != node: continue
    hi[bd[1] >> 4] += 1; b3[bd[3]] += 1; b0[bd[1] & 15] += 1
    b4[struct.unpack_from('<H', bd, 4)[0]] += 1
    rows.append(bd)
print('hi nibble of body[1]:', sorted(hi.items()))
print('body[1]&15:', sorted(b0.items()))
print('body[3]:', sorted(b3.items()))
print('body[4:6]:', sorted(b4.items())[:20])
# correlation: hi nibble vs index parity
c = collections.Counter((bd[1] >> 4, i & 1) for i, bd in enumerate(rows))
print('hi,nibble vs index parity:', sorted(c.items()))
