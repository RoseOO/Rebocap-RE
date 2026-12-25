# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Dump the native x86 code of selected Nuitka compiled functions to %TEMP%\rb_app_37_code.
import json, os, sys, traceback, importlib, ctypes

TMP = os.environ.get("LOCALAPPDATA", os.path.expanduser("~")) + "\\Temp"
OUTDIR = os.path.join(TMP, "rb_app_37_code")
PROG = os.path.join(TMP, "rb_app_37_prog.txt")


def prog(s):
    try:
        with open(PROG, "a", encoding="utf-8") as f:
            f.write(s + "\n")
    except Exception:
        pass


prog("start")
res = {}
try:
    os.makedirs(OUTDIR, exist_ok=True)
    prog("makedirs ok " + OUTDIR)
    pd = importlib.import_module("drive.pri_driver")
    DM = importlib.import_module("drive.Msg")
    prog("imports ok")
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetModuleHandleW.restype = ctypes.c_void_p
    k32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    base = k32.GetModuleHandleW("rebocap.exe")
    res["base"] = hex(base or 0)
    prog("base " + res["base"])
except Exception:
    prog("early err " + traceback.format_exc())


def func_ptr(f):
    buf = (ctypes.c_uint64 * 24).from_address(id(f))
    return buf[15], buf[16]


def dump(label, f, n=0x500):
    try:
        p15, p16 = func_ptr(f)
        d = {"p15": hex(p15), "p16": hex(p16)}
        for tag, p in (("c15", p15), ("c16", p16)):
            try:
                b = ctypes.string_at(p, n)
                with open(os.path.join(OUTDIR, "%s_%s.bin" % (label, tag)), "wb") as fh:
                    fh.write(b)
                d[tag] = {"rva": hex(p - (base or 0)), "head": b[:16].hex()}
            except Exception as e:
                d[tag] = "ERR %r" % (e,)
        res[label] = d
        prog("dumped " + label + " " + repr(d)[:200])
    except Exception:
        res[label] = traceback.format_exc()
        prog("err " + label + " " + traceback.format_exc())


try:
    dump("update_node_id", pd.ReadUtil.update_node_id)
    dump("update_freq_offset", pd.ReadUtil.update_freq_offset)
    dump("Freq_init", DM.MsgSyncFreqNodeId.__init__)
    dump("Freq_encode", DM.MsgSyncFreqNodeId.encode)
    dump("Addr_init", DM.SyncChangeNodeAddr.__init__)
    dump("Addr_encode", DM.SyncChangeNodeAddr.encode)
    dump("Data_encode", DM.MsgSyncData.encode)
except Exception:
    prog("dump err " + traceback.format_exc())

try:
    with open(os.path.join(TMP, "rb_app_37.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, default=str)
    prog("done")
except Exception:
    prog("write err " + traceback.format_exc())
