"""Byte-diff two Rebocap decrypted firmware images; report changed ranges."""
import sys
a = open(sys.argv[1], 'rb').read(); b = open(sys.argv[2], 'rb').read()
n = min(len(a), len(b))
print('sizes', len(a), len(b))
# simple sequence matcher on 16-byte blocks
BL = 16
ia = {}  # block -> list of offsets in a
for i in range(0, len(a) - BL + 1, BL):
    ia.setdefault(a[i:i+BL], []).append(i)
j = 0; runs = []; cur = None
same = 0
while j + BL <= len(b):
    blk = b[j:j+BL]
    if blk in ia:
        # pick nearest offset in a
        cand = min(ia[blk], key=lambda x: abs(x - j))
        if cur is not None:
            runs.append(cur); cur = None
        j += BL; same += BL
    else:
        if cur is None: cur = [j, j + BL]
        else: cur[1] = j + BL
        j += BL
if cur: runs.append(cur)
print('matched bytes in blocks >=16:', same, ' change runs:', len(runs), ' changed bytes:', sum(r[1]-r[0] for r in runs))
for r in runs:
    if r[1]-r[0] >= 8:
        print('  %05x..%05x  len=%d' % (r[0], r[1], r[1]-r[0]))
