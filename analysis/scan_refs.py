"""One-pass scan of .text for RIP-relative memory references; cache to refs_cache.pkl.
Also builds a map of all direct call/jmp targets: calls_cache.pkl (caller -> set of targets)."""
import pickle
import sys
import time
from collections import defaultdict

import capstone
from native_re import Bin

OUT_REFS = r'C:\Users\Rose\src\rebocap\analysis\refs_cache.pkl'
OUT_CALLS = r'C:\Users\Rose\src\rebocap\analysis\calls_cache.pkl'


def main():
    b = Bin()
    t = b.sec('.text')
    code = b.d[t['ro']:t['ro'] + t['rs']]
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    md.detail = True
    refs = defaultdict(list)   # target -> [(insn_addr, mnem, op_str)]
    calls = defaultdict(set)   # caller_func -> set(target)
    st = time.time()
    n = 0
    RIP = capstone.x86.X86_REG_RIP
    tv0 = t['va']
    for fb, fe in b.funcs:
        blob = code[fb - tv0:fe - tv0]
        for insn in md.disasm(blob, fb):
            n += 1
            ops = insn.operands
            if not ops:
                continue
            for op in ops:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.base == RIP:
                    tgt = insn.address + insn.size + op.mem.disp
                    refs[tgt].append((insn.address, insn.mnemonic, insn.op_str))
            if insn.mnemonic in ('call', 'jmp') and ops[0].type == capstone.x86.X86_OP_IMM:
                calls[fb].add(ops[0].imm)
    print('insns', n, 'refs', len(refs), 'secs', time.time() - st)
    pickle.dump(dict(refs), open(OUT_REFS, 'wb'))
    pickle.dump({k: v for k, v in calls.items()}, open(OUT_CALLS, 'wb'))


if __name__ == '__main__':
    main()
