import sys, struct
sys.path.insert(0, r'C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\pylibs')
import pefile
path=r'C:\Program Files (x86)\Rebocap\rebocap_py.pyd'
pe=pefile.PE(path, fast_load=True)
ib=pe.OPTIONAL_HEADER.ImageBase
data=open(path,'rb').read()
def off2rva(o): return pe.get_rva_from_offset(o)
def va(o): return ib+off2rva(o)
strings=['node id add suc!!!!!!!!!!!!! %d','chip id not same, update now:%d','node_id=','access_code=','chip_id_init=','chip_id=','register_check=','flash_error=']
text=next(s for s in pe.sections if s.Name.startswith(b'.text'))
tstart=text.PointerToRawData; tend=tstart+text.SizeOfRawData
for s in strings:
    idx=data.find(s.encode())
    if idx<0: print(s,'not found'); continue
    tv=va(idx)
    print('STRING',repr(s),'off',idx,'va',hex(tv))
    hits=[]
    for i in range(tstart,tend-7):
        if data[i] not in (0x48,0x4c): continue
        if data[i+1] not in (0x8d,0x8b): continue
        if (data[i+2]&0xc7)!=0x05: continue
        disp=struct.unpack_from('<i',data,i+3)[0]
        tgt=ib+off2rva(i)+7+disp
        if tgt==tv: hits.append(i)
    print('  direct hits',len(hits),[hex(va(h)) for h in hits[:10]])
    # pointer table hits
    pat=struct.pack('<Q',tv)
    ptrs=[]; st=0
    while True:
        j=data.find(pat,st)
        if j<0: break
        ptrs.append(j); st=j+1
    print('  pointer hits',len(ptrs),[hex(va(p)) for p in ptrs[:10]])
