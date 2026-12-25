import sys, capstone
sys.path.insert(0, r'C:\Users\Rose\src\rebocap\analysis')
from decomp_lib import *
for fn in ['firm_19','firm_18','host_firm_10','host_firm_9']:
    d=load(r'C:\Users\Rose\src\rebocap\decrypted\%s.bin'%fn)
    print('==',fn,len(d),d[:40].hex())
    m=md()
    for i in m.disasm(d[0x28:0x28+0xc0],0x28):
        print('  %04x %-12s %s %s'%(i.address,i.bytes.hex(),i.mnemonic,i.op_str))
    print()
