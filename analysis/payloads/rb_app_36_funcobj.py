# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Inspect Nuitka compiled_function object for ReadUtil.update_node_id and MsgSyncFreqNodeId.encode.
import json, os, sys, traceback, importlib, ctypes, struct

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_36.json")
res = {}
pd = importlib.import_module("drive.pri_driver")
DM = importlib.import_module("drive.Msg")


def dump(label, f):
    d = {"type": str(type(f)), "dir": [n for n in dir(f) if not n.startswith("__")][:80], "repr": repr(f)[:200]}
    for attr in ("m_compiled_function", "m_name", "m_doc", "m_ml", "__code__", "__wrapped__", "__name__", "__doc__", "__dict__", "im_func", "__func__"):
        try:
            v = getattr(f, attr)
            d[attr] = repr(v)[:300]
        except Exception as e:
            d[attr] = "ERR %r" % (e,)
    try:
        addr = id(f)
        buf = (ctypes.c_uint64 * 24).from_address(addr)
        d["mem"] = ["0x%x" % buf[i] for i in range(24)]
    except Exception:
        d["mem_err"] = traceback.format_exc()
    try:
        code = getattr(f, "im_func", None) or f
        code = getattr(code, "__code__", None)
        # The Nuitka fake code object: check its type & memory
        if code is not None:
            d["code_type"] = str(type(code))
            d["code_id"] = hex(id(code))
    except Exception:
        pass
    # raw_module dict
    try:
        d["module_attrs"] = [k for k in vars(pd.ReadUtil) if "update_node_id" in k]
    except Exception:
        pass
    res[label] = d


dump("update_node_id", pd.ReadUtil.update_node_id)
dump("update_freq_offset", pd.ReadUtil.update_freq_offset)
dump("update_freq", pd.ReadUtil.update_freq)
dump("MsgSyncFreqNodeId.__init__", DM.MsgSyncFreqNodeId.__init__)
dump("MsgSyncFreqNodeId.encode", DM.MsgSyncFreqNodeId.encode)
dump("SyncChangeNodeAddr.__init__", DM.SyncChangeNodeAddr.__init__)
dump("SyncChangeNodeAddr.encode", DM.SyncChangeNodeAddr.encode)
try:
    d = DM.MsgSyncFreqNodeId.__init__.__code__
    dd = {}
    for n in dir(d):
        if n.startswith("__"):
            continue
        try:
            dd[n] = repr(getattr(d, n))[:200]
        except Exception as e:
            dd[n] = "ERR %r" % (e,)
    res["__code___attrs"] = dd
except Exception:
    res["__code___attrs"] = traceback.format_exc()

# compile() a normal function to compare type
def normal(a, b):
    return a + b
res["normal_func_code_dir"] = [n for n in dir(normal.__code__) if not n.startswith("__")]

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
