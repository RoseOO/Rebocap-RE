"""Analyse 0x18 frames in a raw dongle capture for quaternion sign flips / norm anomalies."""
import sys, struct, collections, math

def frames(path):
    d = open(path, 'rb').read()
    i = 0
    n = len(d)
    while True:
        j = d.find(b'\xae\xae', i)
        if j < 0 or j + 36 > n:
            break
        f = d[j:j+36]
        if f[34:36] == b'\xfa\xfa':
            yield j, f
            i = j + 36
        else:
            i = j + 2

def stats(path, dump_node=None, maxdump=400):
    per = collections.defaultdict(list)
    types = collections.Counter()
    for off, f in frames(path):
        b = f[2:34]
        t = b[0]
        types[t] += 1
        if t != 0x18:
            continue
        node = b[2]
        w, x, y, z = struct.unpack_from('<4h', b, 6)
        ax, ay, az = struct.unpack_from('<3h', b, 14)
        mx, my, mz = struct.unpack_from('<3h', b, 20)
        per[node].append((off, b[1], b[3], w, x, y, z, ax, ay, az, mx, my, mz))
    print(path, 'types', {hex(k): v for k, v in sorted(types.items())})
    for node, rows in sorted(per.items()):
        flips = collections.Counter()
        prev = None
        norms = []
        for r in rows:
            w, x, y, z = r[3:7]
            norms.append(math.sqrt(w*w+x*x+y*y+z*z))
            if prev:
                for k, name in enumerate('wxyz'):
                    if r[3+k] * prev[3+k] < 0 and abs(r[3+k]) > 6000 and abs(prev[3+k]) > 6000:
                        flips[name] += 1
            prev = r
        norms.sort()
        print(' node %2d n=%4d norm med=%.0f min=%.0f max=%.0f  bigsignflips=%s' % (
            node, len(rows), norms[len(norms)//2], norms[0], norms[-1], dict(flips)))
        if dump_node == node:
            for r in rows[:maxdump]:
                print('   off=%d sub=%02x cnt=%3d q=%6d %6d %6d %6d a=%6d %6d %6d m=%6d %6d %6d' % (
                    r[0], r[1], r[2], *r[3:13]))

if __name__ == '__main__':
    p = sys.argv[1]
    dn = int(sys.argv[2]) if len(sys.argv) > 2 else None
    stats(p, dn)
