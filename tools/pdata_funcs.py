import sys, struct
sys.path.insert(0, r'C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\pylibs')
import pefile
path=r'C:\Program Files (x86)\Rebocap\rebocap_py.pyd'
pe=pefile.PE(path, fast_load=True)
ib=pe.OPTIONAL_HEADER.ImageBase
data=open(path,'rb').read()
pdata=next(s for s in pe.sections if s.Name.startswith(b'.pdata'))
poff=pdata.PointerToRawData; plen=pdata.SizeOfRawData
entries=[]
for i in range(0,plen,12):
    b,e,u=struct.unpack_from('<III',data,poff+i)
    if b==0 and e==0: continue
    entries.append((b,e,u))
print('entries',len(entries))
def find_func(rva):
    for b,e,u in entries:
        if b<=rva<e: return b,e,u
    return None
for name,rva in [('node_id_add',0x48453a),('chip_id_compare',0x48da03),('node_state_dump',0x47e9c2),('node_state_dump2',0x47eef9),('node_state_dump3',0x47ee0e)]:
    f=find_func(rva)
    print(name,hex(ib+rva),'func', None if not f else (hex(ib+f[0]),hex(ib+f[1]),hex(f[2])))
