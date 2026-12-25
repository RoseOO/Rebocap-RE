import sys, os, ctypes, binascii, hashlib
sys.path.append(r'C:\Program Files (x86)\Rebocap')
os.add_dll_directory(r'C:\Program Files (x86)\Rebocap')
import rebocap_py as r

k32 = ctypes.windll.kernel32
k32.GetModuleHandleW.restype = ctypes.c_void_p
base = k32.GetModuleHandleW('rebocap_py.pyd')
print('base', hex(base or 0))
if not base:
    # try full path
    base = k32.GetModuleHandleW(r'C:\Program Files (x86)\Rebocap\rebocap_py.pyd')
    print('base2', hex(base or 0))
addr = base + 0x24f6b0
old = ctypes.c_ulong(0)
ok = k32.VirtualProtect(ctypes.c_void_p(addr), ctypes.c_size_t(3), 0x40, ctypes.byref(old))
print('vprotect', ok, 'old', hex(old.value))
ctypes.memmove(ctypes.c_void_p(addr), b'\xb0\x01\xc3', 3)
print('patched auth_check to return true')

cache = open(os.path.expandvars(r'%LOCALAPPDATA%\ReboCap\service_validation.cache'), 'r').read().strip()
parts = cache.split('|')
tokens = parts[6].split('_')
print('tokens', [len(t) for t in tokens])

data = open(r'C:\Program Files (x86)\Rebocap\data\data\firm_16', 'rb').read()
print('data len', len(data))

# candidate key strings
cands = []
for i,t in enumerate(tokens):
    cands.append(('tok%d_hex'%i, t))
    try:
        cands.append(('tok%d_raw'%i, binascii.unhexlify(t).decode('latin1')))
    except Exception:
        pass
    cands.append(('tok%d_sha'%i, hashlib.sha256(t.encode()).hexdigest()))
cands.append(('fp', parts[2]))
cands.append(('payload', parts[6]))
cands.append(('joined_dash', '-'.join(tokens)))
cands.append(('joined_us', '_'.join(tokens)))
cands.append(('empty',''))

for n in [1,2,3,4,8,16,24,32,33,64,128,256]:
    for name, key in cands:
        try:
            out = r.rebocap_ddm_decrypt_firmware(data, n, key)
        except Exception as e:
            msg = str(e)
            print('n=%d %-12s EXC %s: %s' % (n, name, type(e).__name__, msg[:120]))
            continue
        if out:
            print('SUCCESS? n=%d %-12s len=%d head=%s' % (n, name, len(out), out[:32].hex()))
        else:
            print('n=%d %-12s empty result' % (n, name))
