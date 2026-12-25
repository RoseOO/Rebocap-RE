"""Helpers for static RISC-V disassembly of Rebocap TLSR9 firmware images.
Usage: python analysis\decomp_lib.py <image> disasm <start_off> <end_off> [base]
       python analysis\decomp_lib.py <image> xref <hexaddr>
"""
import sys, struct
import capstone

BASE_ILM = 0xE0000000
BASE_FLASH = 0x00000000

def load(name):
    return open(name, 'rb').read()

def md():
    m = capstone.Cs(capstone.CS_ARCH_RISCV, capstone.CS_MODE_RISCV32 | capstone.CS_MODE_RISCVC)
    m.detail = True
    return m

def dis(d, start, end, base=BASE_ILM, off0=0x28):
    # off0: file offset that maps to 'base'
    m = md()
    s = max(start, off0)
    out = []
    for i in m.disasm(d[s:end], base + (s - off0)):
        out.append(i)
    return out

def fmt(i):
    return "%08x: %-16s %-8s %s" % (i.address, i.bytes.hex(), i.mnemonic, i.op_str)

if __name__ == '__main__':
    fn = sys.argv[1]
    d = load(fn)
    cmd = sys.argv[2]
    if cmd == 'disasm':
        start = int(sys.argv[3], 0); end = int(sys.argv[4], 0)
        base = int(sys.argv[5], 0) if len(sys.argv) > 5 else BASE_ILM
        for i in dis(d, start, end, base):
            print(fmt(i))
