# Static helper: parse rebocap_py.pyd PyMethodDef table (absolute pointers, image base 0x180000000)
# and disassemble each wrapper's prologue to find PyArg_ParseTuple format strings / called helpers.
import struct, sys, re
from capstone import Cs, CS_ARCH_X86, CS_MODE_64

P = r"C:\Program Files (x86)\Rebocap\rebocap_py.pyd"
data = open(P, "rb").read()
pe_off = struct.unpack_from("<I", data, 0x3C)[0]
coff = pe_off + 4
nsec = struct.unpack_from("<H", data, coff + 2)[0]
optsz = struct.unpack_from("<H", data, coff + 16)[0]
opt = coff + 20
imgbase = struct.unpack_from("<Q", data, opt + 24)[0]
sec_off = opt + optsz
sections = []
for i in range(nsec):
    o = sec_off + i * 40
    name = data[o:o + 8].rstrip(b"\0").decode("ascii", "replace")
    vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, o + 8)
    sections.append((name, vaddr, vsize, rptr, rsize))


def off2va(off):
    for name, va, vs, rp, rs in sections:
        if rp <= off < rp + rs:
            return imgbase + va + (off - rp)
    return None


def va2off(va):
    if va < imgbase:
        return None
    rva = va - imgbase
    for name, va_, vs, rp, rs in sections:
        if va_ <= rva < va_ + max(vs, rs):
            return rp + (rva - va_)
    return None


def cstr_off(off, n=80):
    e = data.find(b"\0", off)
    return data[off:e].decode("utf-8", "replace")[:n]


def cstr_va(va, n=80):
    o = va2off(va)
    if o is None or not (0 <= o < len(data)):
        return None
    s = cstr_off(o, n)
    if s and all(32 <= ord(c) < 127 or c in "\t\n" for c in s):
        return s
    return None


# Scan .data for PyMethodDef entries: name ptr -> .rdata string "rebocap_*"/"get_init_value"/"init_rebocap_worker"/"destroy_rebocap_worker"
entries = []
for i in range(len(sections)):
    name, va, vs, rp, rs = sections[i]
    if name != ".data":
        continue
    o = rp
    end = min(rp + rs, len(data))
    while o + 32 <= end:
        nptr, fptr, flags, _pad, dptr = struct.unpack_from("<QQIIQ", data, o)
        if imgbase + 0x1000 <= fptr < imgbase + 0x1f98000 and flags in (1, 2, 3, 8, 0x11, 0x12, 0x13):
            s = cstr_va(nptr, 64)
            if s and (s.startswith("rebocap_") or s.startswith("reborn_") or s in ("get_init_value", "init_rebocap_worker", "destroy_rebocap_worker")):
                entries.append({"name": s, "entry_off": o, "va": hex(nptr), "func": fptr, "func_rva": fptr - imgbase, "flags": flags, "doc": cstr_va(dptr, 200)})
                o += 32
                continue
        o += 8

print("found %d method entries" % len(entries))
md = Cs(CS_ARCH_X86, CS_MODE_64)
md.detail = True


def analyze(fn_rva, maxlen=0x200):
    off = va2off(imgbase + fn_rva)
    if off is None:
        return []
    code = data[off:off + maxlen]
    out = []
    for ins in md.disasm(code, imgbase + fn_rva):
        note = []
        if "[rip" in ins.op_str:
            m = re.search(r"\[rip ([+-]) (0x[0-9a-f]+)\]", ins.op_str)
            if m:
                disp = int(m.group(2), 16) * (1 if m.group(1) == "+" else -1)
                tgt = ins.address + ins.size + disp
                s = cstr_va(tgt, 70)
                if s:
                    note.append("str@%x=%r" % (tgt - imgbase, s))
        if ins.mnemonic in ("call", "jmp") and ins.op_str.startswith("0x"):
            try:
                tgt = int(ins.op_str, 16)
                s = cstr_va(tgt, 40)
                note.append("-> %x" % (tgt - imgbase))
            except Exception:
                pass
        if note:
            out.append("  %06x: %-7s %-40s ; %s" % (ins.address - imgbase, ins.mnemonic, ins.op_str, " | ".join(note)))
    return out


if __name__ == "__main__":
    want = sys.argv[1:] if len(sys.argv) > 1 else None
    for e in entries:
        if want and not any(w.lower() in e["name"].lower() for w in want):
            continue
        print("\n=== %s  func_rva=0x%x flags=0x%x doc=%r" % (e["name"], e["func_rva"], e["flags"], e["doc"]))
        for line in analyze(e["func_rva"], 0x160)[:60]:
            print(line)
