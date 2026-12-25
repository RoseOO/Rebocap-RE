import sys, struct, collections
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames
path = sys.argv[1]; node = int(sys.argv[2]); a = int(sys.argv[3]); b = int(sys.argv[4])
rows = []
for off, f in frames(path):
    bd = f[2:34]
    if bd[0] != 0x18 or bd[2] != node:
        continue
    v = struct.unpack_from('<10h', bd, 6)
    rows.append((off, bd[1], bd[3], v))
print('idx  hdr cnt | qw qx qy qz | ax ay az | mx my mz   (values of rows a..b)')
for i in range(a, min(b, len(rows))):
    off, hdr, cnt, v = rows[i]
    print('%5d %02x %3d | %6d %6d %6d %6d | %6d %6d %6d | %6d %6d %6d' % (i, hdr, cnt, *v))
