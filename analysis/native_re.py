"""Helper library for static RE of analysis/bins/rebocap_py.pyd (x86-64 PE, capstone).

No external deps beyond capstone.  Usage from other scripts:
    from native_re import Bin
    b = Bin()
    b.rva2off(0x150980), b.xrefs_to_rva(rva), b.func_of(rva), b.disasm(rva, n)
Run as CLI for quick queries:
    python native_re.py str <substring>          # find string(s) and all code xrefs
    python native_re.py dis <rva_hex> <nbytes>   # linear disasm with call/string annotations
    python native_re.py func <rva_hex>           # disasm whole function (by .pdata bounds)
    python native_re.py around <rva_hex> [n]     # disasm around address, show function bounds
    python native_re.py xref <rva_hex>           # find code refs to an address (lea/mov RIP-rel, imm64, ptr)
    python native_re.py calls <rva_hex>          # list call targets inside function, annotated
"""
import struct
import sys
import bisect

import capstone

PATH = r'C:\Users\Rose\src\rebocap\analysis\bins\rebocap_py.pyd'
IB = 0x180000000


class Bin:
    def __init__(self, path=PATH):
        self.path = path
        self.d = d = open(path, 'rb').read()
        self.pe = pe = struct.unpack_from('<I', d, 0x3c)[0]
        self.nsec = struct.unpack_from('<H', d, pe + 6)[0]
        optsz = struct.unpack_from('<H', d, pe + 20)[0]
        self.base = struct.unpack_from('<Q', d, pe + 24 + 24)[0]
        sh = pe + 24 + optsz
        self.secs = []
        for i in range(self.nsec):
            o = sh + 40 * i
            name = d[o:o + 8].rstrip(b'\0').decode('latin1')
            vs, va, rs, ro = struct.unpack_from('<IIII', d, o + 8)
            self.secs.append(dict(name=name, va=va, vs=vs, ro=ro, rs=rs))
        self._md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        self._md.detail = True
        self.imports = {}       # IAT slot RVA -> 'module!name'
        self.iat_slots = {}     # IAT slot RVA -> (module, name)  (all thunks incl delay?)
        self._parse_imports()
        self._parse_pdata()
        self._strcache = {}

    # ---------- address translation ----------
    def rva2off(self, rva):
        for s in self.secs:
            if s['va'] <= rva < s['va'] + max(s['vs'], s['rs']):
                return rva - s['va'] + s['ro']
        raise ValueError(hex(rva))

    def off2rva(self, off):
        for s in self.secs:
            if s['ro'] <= off < s['ro'] + s['rs']:
                return off - s['ro'] + s['va']
        raise ValueError(hex(off))

    def in_text(self, rva):
        t = self.sec('.text')
        return t['va'] <= rva < t['va'] + t['vs']

    def sec(self, name):
        for s in self.secs:
            if s['name'] == name:
                return s
        raise KeyError(name)

    def sec_ranges(self):
        return [(s['va'], s['va'] + max(s['vs'], s['rs']), s['name']) for s in self.secs]

    def read(self, rva, n):
        o = self.rva2off(rva)
        return self.d[o:o + n]

    # ---------- imports ----------
    def _parse_imports(self):
        d = self.d
        # data directories start at pe+24+112 for PE32+
        dd = self.pe + 24 + 112
        imp_rva, imp_sz = struct.unpack_from('<II', d, dd + 8 * 1)
        if not imp_rva:
            return
        o = self.rva2off(imp_rva)
        while True:
            oft, ts, fc, name_rva, ft = struct.unpack_from('<IIIII', d, o)
            if not name_rva and not ft:
                break
            mod = self.cstr(name_rva)
            t_o = self.rva2off(oft if oft else ft)
            f_o = self.rva2off(ft)
            k = 0
            while True:
                ent = struct.unpack_from('<Q', d, t_o + 8 * k)[0]
                slot = struct.unpack_from('<Q', d, f_o + 8 * k)[0]
                if ent == 0:
                    break
                if ent & (1 << 63):
                    name = 'ord_%d' % (ent & 0xffff)
                else:
                    name = self.cstr((ent & 0x7fffffff) + 2)
                self.imports[ft + 8 * k] = '%s!%s' % (mod, name)
                k += 1
            o += 20

    def cstr(self, rva, maxlen=400):
        try:
            o = self.rva2off(rva)
        except ValueError:
            return ''
        e = self.d.find(b'\0', o, o + maxlen)
        if e < 0:
            e = o + maxlen
        return self.d[o:e].decode('latin1')

    # ---------- pdata ----------
    def _parse_pdata(self):
        d = self.d
        try:
            s = self.sec('.pdata')
        except KeyError:
            self.funcs = []
            return
        n = s['vs'] // 12
        o = s['ro']
        f = []
        for i in range(n):
            b, e, u = struct.unpack_from('<III', d, o + 12 * i)
            if b:
                f.append((b, e))
        f.sort()
        # MSVC splits functions into adjacent .pdata chunks (funclets / EH regions);
        # merge entries whose ranges touch exactly so func_bounds covers the whole function.
        m = []
        for b, e in f:
            if m and b == m[-1][1]:
                m[-1] = (m[-1][0], e)
            else:
                m.append((b, e))
        self.raw_pdata = f
        self.funcs = m
        self._fstarts = [x[0] for x in m]
        self._fends = [x[1] for x in m]

    def func_bounds(self, rva):
        """Return (start,end) of .pdata function containing rva, or None."""
        if not self.funcs:
            return None
        i = bisect.bisect_right(self._fstarts, rva) - 1
        if i >= 0 and self._fends[i] > rva:
            return self.funcs[i]
        return None

    def func_of(self, rva):
        fb = self.func_bounds(rva)
        return fb[0] if fb else None

    # ---------- strings ----------
    def find_strings(self, needle, minlen=4):
        """Find ASCII/UTF-8 occurrences of needle in the file; return list of (rva, fullstring)."""
        nb = needle.encode() if isinstance(needle, str) else needle
        out = []
        st = 0
        while True:
            j = self.d.find(nb, st)
            if j < 0:
                break
            st = j + 1
            if j in self._strcache:
                rva, s = self._strcache[j]
                out.append((rva, s))
                continue
            # widen to printable string
            a = j
            while a > 0 and 32 <= self.d[a - 1] < 127 and j - a < 300:
                a -= 1
            b = j + len(nb)
            while b < len(self.d) and 32 <= self.d[b] < 127 and b - j < 400:
                b += 1
            try:
                rva = self.off2rva(j)
            except ValueError:
                continue
            s = self.d[a:b].decode('latin1')
            self._strcache[j] = (rva, s)
            out.append((rva, s))
        return out

    # ---------- xrefs ----------
    def xrefs_to_rva(self, target, also_ptr=True):
        """Scan .text for RIP-relative memory operands resolving to target.
        Returns list of (insn_rva, mnemonic, op_str).  Also searches raw 8-byte pointers in
        non-text sections and 4-byte relative displacements in .text (call/jmp/lea rel32)."""
        res = []
        t = self.sec('.text')
        d = self.d
        # Fast filter: find 4-byte little-endian values equal to target - (insn_end)
        # insn_end varies, so do a linear capstone pass over text (43 MB, ~5-10 s).
        code = d[t['ro']:t['ro'] + t['rs']]
        md = self._md
        # cheap prefilter: disp32 present
        for insn in md.disasm(code, t['va']):
            for op in insn.operands:
                if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                    if insn.address + insn.size + op.mem.disp == target:
                        res.append((insn.address, insn.mnemonic, insn.op_str))
                elif op.type == capstone.x86.X86_OP_IMM and op.imm == target:
                    res.append((insn.address, insn.mnemonic, insn.op_str))
        if also_ptr:
            pat64 = struct.pack('<Q', IB + target)
            pat32 = struct.pack('<I', target)
            for s in self.secs:
                if s['name'] == '.text':
                    continue
                blob = d[s['ro']:s['ro'] + s['rs']]
                st = 0
                while True:
                    j = blob.find(pat64, st)
                    if j < 0:
                        break
                    res.append((s['va'] + j, 'ptr64', '->' + hex(target)))
                    st = j + 1
                if s['name'] in ('.rdata', '.data'):
                    st = 0
                    while True:
                        j = blob.find(pat32, st)
                        if j < 0:
                            break
                        res.append((s['va'] + j, 'ptr32', '->' + hex(target)))
                        st = j + 1
        return res

    # ---------- disasm ----------
    def annotate(self, insn):
        """Extra comment for an instruction: string literal, import name, target function."""
        notes = []
        md = self._md
        for op in insn.operands:
            if op.type == capstone.x86.X86_OP_MEM and op.mem.base == capstone.x86.X86_REG_RIP:
                tgt = insn.address + insn.size + op.mem.disp
                if tgt in self.imports:
                    notes.append('IAT ' + self.imports[tgt])
                else:
                    for a, e, nm in self.sec_ranges():
                        if a <= tgt < e:
                            s = self.cstr(tgt, 120)
                            pr = sum(1 for c in s if 32 <= ord(c) < 127)
                            if len(s) >= 3 and pr == len(s):
                                notes.append('str@%x %r' % (tgt, s[:110]))
                            else:
                                notes.append('data@%x(.%s)' % (tgt, nm))
                            break
            elif op.type == capstone.x86.X86_OP_IMM and insn.mnemonic in ('call', 'jmp'):
                if op.imm in self.imports:
                    notes.append('IAT ' + self.imports[op.imm])
        return notes

    def disasm(self, rva, n=None, end=None, annotate=True):
        if end is None:
            end = rva + (n or 64)
        code = self.read(rva, end - rva)
        out = []
        for insn in self._md.disasm(code, rva):
            line = '%08x  %-24s %-8s %s' % (insn.address, insn.bytes.hex(), insn.mnemonic, insn.op_str)
            if annotate:
                a = self.annotate(insn)
                if a:
                    line += '    ; ' + ' | '.join(a)
            out.append(line)
        return '\n'.join(out)

    def disasm_func(self, rva, annotate=True):
        fb = self.func_bounds(rva)
        if not fb:
            return self.disasm(rva, 200, annotate=annotate)
        return self.disasm(fb[0], end=fb[1], annotate=annotate)

    def calls_in(self, rva):
        fb = self.func_bounds(rva)
        if not fb:
            return []
        code = self.read(fb[0], fb[1] - fb[0])
        out = []
        for insn in self._md.disasm(code, fb[0]):
            if insn.mnemonic == 'call':
                out.append((insn.address, insn.op_str, insn.address + insn.size + insn.operands[0].imm if insn.operands and insn.operands[0].type == capstone.x86.X86_OP_IMM and False else None))
        return out


def _cli():
    b = Bin()
    if len(sys.argv) < 2:
        print(__doc__)
        return
    cmd = sys.argv[1]
    if cmd == 'str':
        needle = sys.argv[2]
        for rva, s in b.find_strings(needle):
            print('STR %x %r' % (rva, s))
            for x in b.xrefs_to_rva(rva, also_ptr=False):
                fa = b.func_of(x[0])
                print('   XREF %x %s %s   func=%s' % (x[0], x[1], x[2], hex(fa) if fa else '?'))
            for x in b.xrefs_to_rva(rva, also_ptr=True):
                if x[1] in ('ptr64', 'ptr32'):
                    print('   PTR %x %s' % (x[0], x[1]))
    elif cmd == 'dis':
        rva = int(sys.argv[2], 16)
        n = int(sys.argv[3], 0) if len(sys.argv) > 3 else 128
        print(b.disasm(rva, n))
    elif cmd == 'func':
        rva = int(sys.argv[2], 16)
        fb = b.func_bounds(rva)
        print('; func', [hex(x) for x in fb] if fb else None)
        print(b.disasm_func(rva))
    elif cmd == 'around':
        rva = int(sys.argv[2], 16)
        n = int(sys.argv[3], 0) if len(sys.argv) > 3 else 160
        fb = b.func_bounds(rva)
        print('; func', [hex(x) for x in fb] if fb else None)
        print(b.disasm(rva, n))
    elif cmd == 'xref':
        rva = int(sys.argv[2], 16)
        for x in b.xrefs_to_rva(rva):
            fa = b.func_of(x[0])
            print('%x %s %s  func=%s' % (x[0], x[1], x[2], hex(fa) if fa else '?'))
    elif cmd == 'calls':
        rva = int(sys.argv[2], 16)
        fb = b.func_bounds(rva)
        print('; func', [hex(x) for x in fb] if fb else None)
        code = b.read(fb[0], fb[1] - fb[0])
        for insn in b._md.disasm(code, fb[0]):
            if insn.mnemonic in ('call', 'jmp') and insn.operands and insn.operands[0].type == capstone.x86.X86_OP_IMM:
                tgt = insn.operands[0].imm
                note = b.imports.get(tgt, '')
                print('%x: %s %s %s' % (insn.address, insn.mnemonic, insn.op_str, note))
            elif insn.mnemonic == 'call':
                print('%x: call %s' % (insn.address, insn.op_str))
    else:
        print(__doc__)


if __name__ == '__main__':
    _cli()
