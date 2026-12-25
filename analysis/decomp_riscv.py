"""RISC-V decoder with Andes AndeStar V5 custom instruction annotation (from Renode's
Andes_AndeStarV5Extension.cs encodings) used by the Rebocap TLSR9 firmware.

Provides disasm_words(data) -> list of (addr, size, bytes_hex, mnemonic, op_str).
"""
import capstone

GP_BASE = 0xE0080794  # set by reset code: auipc gp,0xe0080 ; addi gp,gp,0x794

REGS = ['zero','ra','sp','gp','tp','t0','t1','t2','s0','s1','a0','a1','a2','a3','a4','a5','a6','a7',
        's2','s3','s4','s5','s6','s7','s8','s9','s10','s11','t3','t4','t5','t6']

def bits(v, lo, n):
    return (v >> lo) & ((1 << n) - 1)

def sext(v, n):
    return v - (1 << n) if v & (1 << (n - 1)) else v

def andes_decode(v):
    """Return (mnemonic, op_str) for Andes V5 custom instructions, else None."""
    opc = v & 0x7f
    rd = bits(v, 7, 5); rs1 = bits(v, 15, 5); rs2 = bits(v, 20, 5)
    if opc == 0x0b:  # custom-0
        b1514 = bits(v, 14, 2)
        if b1514 in (0, 2):  # LBGP / LBUGP
            imm = sext((bits(v, 21, 10) << 1) | (bits(v, 14, 1) << 0) | (bits(v, 17, 3) << 12) |
                       (bits(v, 15, 2) << 15) | (bits(v, 31, 1) << 17), 18)
            return ('lbgp' if b1514 == 0 else 'lbugp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rd], imm & 0xffffffff, imm))
        if b1514 == 1:  # ADDIGP
            imm = sext((bits(v, 21, 10) << 1) | (bits(v, 20, 1) << 11) | (bits(v, 17, 3) << 12) |
                       (bits(v, 15, 2) << 15) | (bits(v, 31, 1) << 17), 18)
            return ('addigp', '%s, gp, 0x%x' % (REGS[rd], imm & 0xffffffff))
        if b1514 == 3:  # SBGP
            imm = sext((bits(v, 8, 4) << 1) | (bits(v, 25, 6) << 5) | (bits(v, 7, 1) << 11) |
                       (bits(v, 17, 3) << 12) | (bits(v, 15, 2) << 15) | (bits(v, 31, 1) << 17), 18)
            return ('sbgp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rs2], imm & 0xffffffff, imm))
    if opc == 0x2b:  # custom-1
        b1513 = bits(v, 13, 3)
        if b1513 in (1, 5):  # LHGP / LHUGP
            imm = sext((bits(v, 21, 10) << 1) | (bits(v, 20, 1) << 11) | (bits(v, 17, 3) << 12) |
                       (bits(v, 15, 2) << 15) | (bits(v, 31, 1) << 17), 18)
            return ('lhgp' if b1513 == 1 else 'lhugp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rd], imm & 0xffffffff, imm))
        if b1513 == 2:  # LWGP
            imm = sext((bits(v, 22, 9) << 2) | (bits(v, 20, 1) << 11) | (bits(v, 17, 3) << 12) |
                       (bits(v, 15, 2) << 15) | (bits(v, 21, 1) << 17) | (bits(v, 31, 1) << 18), 19)
            return ('lwgp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rd], imm & 0xffffffff, imm))
        if b1513 == 0:  # SHGP
            imm = sext((bits(v, 8, 4) << 1) | (bits(v, 25, 6) << 5) | (bits(v, 7, 1) << 11) |
                       (bits(v, 17, 3) << 12) | (bits(v, 15, 2) << 15) | (bits(v, 31, 1) << 17), 18)
            return ('shgp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rs2], imm & 0xffffffff, imm))
        if b1513 == 4:  # SWGP
            imm = sext((bits(v, 9, 3) << 2) | (bits(v, 25, 6) << 5) | (bits(v, 7, 1) << 11) |
                       (bits(v, 17, 3) << 12) | (bits(v, 15, 2) << 15) | (bits(v, 8, 1) << 17) |
                       (bits(v, 31, 1) << 18), 19)
            return ('swgp', '%s, 0x%x(gp)  ; gp+%d' % (REGS[rs2], imm & 0xffffffff, imm))
    if opc == 0x5b:  # custom-2
        f3 = bits(v, 12, 3)
        if f3 in (2, 3):  # BFOZ / BFOS bit-field
            msb = bits(v, 26, 5); lsb = bits(v, 20, 5)
            name = 'bfos' if f3 == 3 else 'bfoz'
            note = ''
            if msb == 15 and lsb == 0: note = '  ; sext.h'
            elif msb == 7 and lsb == 0: note = '  ; sext.b'
            elif msb == 31 and lsb == 0: note = '  ; sext.w/full'
            elif msb == 7 and lsb == 0: note = '  ; zext.b'
            elif msb == 15 and lsb == 0: note = '  ; zext.h'
            return (name, '%s, %s, %d, %d%s' % (REGS[rd], REGS[rs1], msb, lsb, note))
        if f3 in (5, 6):  # BEQC / BNEC
            imm = sext((bits(v, 31, 1) << 10) | (bits(v, 25, 5) << 5) | (bits(v, 8, 4) << 1), 11)
            c = (bits(v, 30, 1) << 6) | (bits(v, 7, 1) << 5) | bits(v, 20, 5)
            return ('beqc' if f3 == 5 else 'bnec', '%s, %d, 0x%x' % (REGS[rs1], c, imm))
        if f3 == 7:  # BBS / BBC
            imm = sext((bits(v, 31, 1) << 10) | (bits(v, 25, 5) << 5) | (bits(v, 8, 4) << 1), 11)
            bidx = bits(v, 20, 5)
            # bit30 is imm part in Renode's encoding
            return ('bbs' if (bits(v, 30, 1) or False) else 'bbs?', '%s, bit%d, off=0x%x' % (REGS[rs1], bidx, imm))
        if f3 == 0:
            top = bits(v, 25, 7)
            if top in (0x05, 0x06, 0x07):  # LEA.H/W/D
                sh = {0x05: 1, 0x06: 2, 0x07: 3}[top]
                return ('lea', '%s, %s, %s, <<%d' % (REGS[rd], REGS[rs1], REGS[rs2], sh))
    return None

def disasm(data, start, base, end=None):
    """Return list of (addr, size, hex, mnemonic, op_str) for data[start:end] at address base+start."""
    m = capstone.Cs(capstone.CS_ARCH_RISCV, capstone.CS_MODE_RISCV32 | capstone.CS_MODE_RISCVC)
    out = []
    i = start
    end = len(data) if end is None else min(end, len(data))
    while i + 2 <= end:
        h = data[i] | (data[i+1] << 8)
        size = 4 if (h & 3) == 3 else 2
        if i + size > end: break
        a = base + i
        if size == 4:
            v = int.from_bytes(data[i:i+4], 'little')
            ad = andes_decode(v)
            if ad:
                out.append((a, 4, data[i:i+4].hex(), ad[0], ad[1]))
                i += 4
                continue
        got = list(m.disasm(data[i:i+size], a))
        if got and got[0].size == size:
            x = got[0]
            out.append((a, size, x.bytes.hex(), x.mnemonic, x.op_str))
        else:
            out.append((a, size, data[i:i+size].hex(), 'INVALID%d' % (size * 8), '0x%x' % int.from_bytes(data[i:i+size], 'little')))
        i += size
    return out
