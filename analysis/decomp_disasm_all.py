"""Alignment-aware linear disassembly of a Rebocap TLSR9 image with Andes custom-insn annotation.
Usage: python decomp_disasm_all.py <image> <out.lst>
"""
import sys, collections, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from decomp_riscv import disasm

fn = sys.argv[1]; out = sys.argv[2]
d = open(fn, 'rb').read()
insns = disasm(d, 0x28, 0)
with open(out, 'w', encoding='utf-8') as f:
    for a, sz, b, mn, op in insns:
        f.write('%08x: %-16s %-9s %s\n' % (a, b, mn, op))
print(fn, 'insns', len(insns), 'invalid', sum(1 for x in insns if x[3].startswith('INVALID')), '->', out)
