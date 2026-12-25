import sys, struct, collections
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames
path = sys.argv[1]; nshow = int(sys.argv[2]) if len(sys.argv) > 2 else 3
seen = collections.Counter()
for off, f in frames(path):
    b = f[2:34]
    t = b[0]
    if seen[t] < nshow:
        seen[t] += 1
        print('off=%7d type=%02x body=%s' % (off, t, b.hex()))
        print('           u16[16]=%s' % ' '.join('%5d' % v for v in struct.unpack('<16h', b)))
print('bytes 26..31 (hub/slot):', collections.Counter(f[2+26:2+32] for _, f in frames(path)).most_common(8))
