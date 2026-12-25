"""Query helper using cached xrefs (run scan_refs.py first).
  python q.py str <substr>            strings + code xrefs (+ containing function)
  python q.py x <hexrva>              code xrefs to rva
  python q.py f <hexrva> [maxbytes]   disasm function containing rva
  python q.py d <hexrva> <nbytes>     disasm n bytes at rva
  python q.py callers <hexfunc>       functions that call func (direct)
  python q.py callees <hexfunc>       call/jmp targets from func, annotated
  python q.py strrefs <hexfunc>       all string refs inside a function
"""
import pickle
import sys

import capstone
from native_re import Bin

CACHE = r'C:\Users\Rose\src\rebocap\analysis\refs_cache.pkl'
CCACHE = r'C:\Users\Rose\src\rebocap\analysis\calls_cache.pkl'

_b = None
_refs = None
_calls = None


def B():
    global _b, _refs, _calls
    if _b is None:
        _b = Bin()
        _refs = pickle.load(open(CACHE, 'rb'))
        _calls = pickle.load(open(CCACHE, 'rb'))
    return _b, _refs, _calls


def describe_target(b, tgt):
    for a, e, nm in b.sec_ranges():
        if a <= tgt < e:
            if nm == '.rdata' or nm == '.data':
                s = b.cstr(tgt, 140)
                pr = sum(1 for c in s if 32 <= ord(c) < 127)
                if len(s) >= 2 and pr == len(s):
                    return '%r' % s
            return '(.%s)' % nm
    if tgt in b.imports:
        return 'IAT ' + b.imports[tgt]
    return ''


def dis(b, rva, n=None, end=None, out=print):
    if end is None:
        end = rva + (n or 64)
    code = b.read(rva, end - rva)
    for insn in b._md.disasm(code, rva):
        line = '%08x  %-24s %-8s %s' % (insn.address, insn.bytes.hex(), insn.mnemonic, insn.op_str)
        notes = []
        for op in insn.operands:
            if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                tgt = insn.address + insn.size + op.mem.disp
                if tgt in b.imports:
                    notes.append('IAT ' + b.imports[tgt])
                else:
                    notes.append('%x %s' % (tgt, describe_target(b, tgt)))
            elif op.type == capstone.x86.X86_OP_IMM and insn.mnemonic in ('call', 'jmp'):
                if op.imm in b.imports:
                    notes.append('IAT ' + b.imports[op.imm])
                else:
                    fb = b.func_bounds(op.imm)
                    if fb and fb[0] == op.imm:
                        notes.append('func %x' % fb[0])
        if notes:
            line += '    ; ' + ' | '.join(notes)
        out(line)


def fstr(b, refs, frva):
    fb = b.func_bounds(frva)
    if not fb:
        return []
    out = []
    for tgt, sites in refs.items():
        for (a, m, o) in sites:
            if fb[0] <= a < fb[1]:
                ds = describe_target(b, tgt)
                if ds.startswith("'") or ds.startswith('"'):
                    out.append((a, ds))
    return sorted(out)


def main():
    b, refs, calls = B()
    cmd = sys.argv[1]
    if cmd == 'str':
        needle = sys.argv[2]
        for rva, s in b.find_strings(needle):
            sites = refs.get(rva, [])
            if not sites and cmd == 'str':
                pass
            print('STR %x %r  (%d xrefs)' % (rva, s[:120], len(sites)))
            for (a, m, o) in sites:
                fa = b.func_of(a)
                print('   XREF %x  func=%s' % (a, hex(fa) if fa else '?'))
    elif cmd == 'x':
        rva = int(sys.argv[2], 16)
        for (a, m, o) in refs.get(rva, []):
            print('%x %s %s func=%s' % (a, m, o, hex(b.func_of(a) or 0)))
    elif cmd == 'f':
        rva = int(sys.argv[2], 16)
        fb = b.func_bounds(rva)
        print('; func', [hex(x) for x in fb] if fb else None)
        if fb:
            dis(b, fb[0], end=fb[1])
        else:
            dis(b, rva, 160)
    elif cmd == 'd':
        rva = int(sys.argv[2], 16)
        n = int(sys.argv[3], 0)
        dis(b, rva, n)
    elif cmd == 'callers':
        frva = int(sys.argv[2], 16)
        for f, tgts in calls.items():
            if frva in tgts:
                print('caller func %x' % f)
    elif cmd == 'callees':
        frva = int(sys.argv[2], 16)
        fb = b.func_bounds(frva)
        if not fb:
            print('no func'); return
        for t in sorted(calls.get(fb[0], [])):
            if t in b.imports:
                print('  %x IAT %s' % (t, b.imports[t]))
            else:
                print('  %x' % t)
    elif cmd == 'strrefs':
        frva = int(sys.argv[2], 16)
        for a, ds in fstr(b, refs, frva):
            print('%x %s' % (a, ds))


if __name__ == '__main__':
    main()
