"""One-pass scan: index all memory operands with small displacement (0..0x500) by displacement.
Saves fields_cache.pkl: {disp: [(insn_addr, mnemonic, op_str), ...]} for non-RIP base regs.
Usage: python scan_fields.py [maxdisp]"""
import pickle
import sys
import time
from collections import defaultdict

import capstone
from native_re import Bin

OUT = r'C:\Users\Rose\src\rebocap\analysis\fields_cache.pkl'


def main():
    maxd = int(sys.argv[1], 0) if len(sys.argv) > 1 else 0x500
    b = Bin()
    t = b.sec('.text')
    code = b.d[t['ro']:t['ro'] + t['rs']]
    tv0 = t['va']
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    idx = defaultdict(list)
    st = time.time()
    n = 0
    RIP = capstone.x86.X86_REG_RIP
    MEM = capstone.x86.X86_OP_MEM
    for fb, fe in b.funcs:
        for insn in md.disasm(code[fb - tv0:fe - tv0], fb):
            for op in insn.operands:
                if op.type == MEM and op.mem.base != RIP and op.mem.index == 0:
                    d = op.mem.disp
                    if 0 <= d <= maxd:
                        idx[d].append((insn.address, insn.mnemonic, insn.op_str))
                        n += 1
    print('memops', n, 'disps', len(idx), 'secs', round(time.time() - st, 1))
    pickle.dump(dict(idx), open(OUT, 'wb'))


if __name__ == '__main__':
    main()
