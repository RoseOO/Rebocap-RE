import sys, struct, collections
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from wiggle_quat_stats import frames

path = sys.argv[1]; node = int(sys.argv[2]); a = int(sys.argv[3]); b = int(sys.argv[4])
n = 0
for off, f in frames(path):
    body = f[2:34]
    if body[2] != node or body[0] not in (0x18, 0x19, 0x09):
        continue
    t = body[0]
    if t in (0x18,):
        idx = n; n += 1
    else:
        idx = n - 1
    if a <= idx <= b:
        w, x, y, z = struct.unpack_from('<4h', body, 6)
        ax, ay, az = struct.unpack_from('<3h', body, 14)
        mx, my, mz = struct.unpack_from('<3h', body, 20)
        print('off=%7d idx=%4d t=%02x hdr=%02x %02x %02x %02x %02x st=%04x q=%6d %6d %6d %6d a=%6d %6d %6d m=%6d %6d %6d tail=%s' % (
            off, idx, t, body[0], body[1], body[2], body[3], body[4], struct.unpack_from('<H', body, 4)[0],
            w, x, y, z, ax, ay, az, mx, my, mz, body[26:32].hex()))
