import sys, struct, collections, math
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames

path = sys.argv[1]; node = int(sys.argv[2]); win = int(sys.argv[3]) if len(sys.argv) > 3 else 8
rows = []
for off, f in frames(path):
    b = f[2:34]
    if b[0] == 0x18 and b[2] == node:
        w, x, y, z = struct.unpack_from('<4h', b, 6)
        ax, ay, az = struct.unpack_from('<3h', b, 14)
        mx, my, mz = struct.unpack_from('<3h', b, 20)
        rows.append((off, b[1], b[3], w, x, y, z, ax, ay, az, mx, my, mz))
print('node', node, 'n', len(rows))
ev = []
for i in range(1, len(rows)):
    a, c = rows[i-1], rows[i]
    for k, name in enumerate('wxyz'):
        if c[3+k] * a[3+k] < 0 and abs(c[3+k]) > 6000 and abs(a[3+k]) > 6000:
            ev.append((i, name, c[3+k] - a[3+k]))
print('events', len(ev))
printed = set()
for i, name, dv in ev[:12]:
    if any(abs(i-p) < 2*win for p in printed):
        continue
    printed.add(i)
    print('--- event at row %d comp %s d=%d' % (i, name, dv))
    for r in rows[max(0,i-win):i+win]:
        print('  %s sub=%02x cnt=%3d q=%6d %6d %6d %6d a=%6d %6d %6d m=%6d %6d %6d' % (
            '*' if r is rows[i] else ' ', r[1], r[2], *r[3:13]))
