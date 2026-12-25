# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Dump rebocap_py native surface + get_hist/get_state/get_slow_update_msg/get_euler_msg/get_usb_msg samples.
import gc, json, os, sys, types, traceback, inspect

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_04.json")
res = {"native": {}, "errors": {}, "samples": {}}

try:
    import rebocap_py
    for n in sorted(dir(rebocap_py)):
        if n.startswith("__"):
            continue
        try:
            v = getattr(rebocap_py, n)
        except Exception as e:
            res["native"][n] = "<err %r>" % (e,)
            continue
        d = {"type": type(v).__name__}
        if callable(v):
            d["doc"] = str(getattr(v, "__doc__", None))[:1500]
            try:
                d["text_sig"] = str(getattr(v, "__text_signature__", None))
            except Exception:
                pass
        else:
            d["repr"] = repr(v)[:300]
        res["native"][n] = d
except Exception:
    res["errors"]["native"] = traceback.format_exc()


def jsonable(v, depth=0):
    if depth > 3:
        return repr(v)[:200]
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, bytes):
        return {"bytes_len": len(v), "hex": v[:512].hex()}
    if isinstance(v, dict):
        return {str(k): jsonable(x, depth + 1) for k, x in list(v.items())[:80]}
    if isinstance(v, (list, tuple)):
        return [jsonable(x, depth + 1) for x in list(v)[:64]]
    try:
        import numpy as np
        if isinstance(v, np.ndarray):
            return {"ndarray": list(v.shape), "dtype": str(v.dtype), "values": jsonable(v.reshape(-1)[:96].tolist(), depth + 1)}
    except Exception:
        pass
    return {"__type__": type(v).__module__ + "." + type(v).__name__, "repr": repr(v)[:300]}


try:
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    hist_types = [n for n in dir(rw.HistType) if not n.startswith("_")]
    res["samples"]["HistType_members"] = {n: jsonable(getattr(rw.HistType, n)) for n in hist_types}
    for ht in hist_types:
        val = getattr(rw.HistType, ht)
        for hl in (3,):
            try:
                r = w.get_hist(0, val, hl)
                res["samples"]["get_hist(node0,%s,%d)" % (ht, hl)] = jsonable(r)
            except Exception:
                res["samples"]["get_hist(node0,%s,%d)" % (ht, hl)] = traceback.format_exc().splitlines()[-1]
    for node in (0, 7):
        for avg in (8, 32):
            try:
                res["samples"]["slow(node%d,avg%d)" % (node, avg)] = jsonable(w.get_slow_update_msg(node, avg))
            except Exception:
                res["samples"]["slow(node%d,avg%d)" % (node, avg)] = traceback.format_exc().splitlines()[-1]
        try:
            res["samples"]["euler(node%d)" % node] = jsonable(w.get_euler_msg(node))
        except Exception:
            res["samples"]["euler(node%d)" % node] = traceback.format_exc().splitlines()[-1]
        try:
            res["samples"]["state(node%d)" % node] = jsonable(w.get_state(node))
        except Exception:
            res["samples"]["state(node%d)" % node] = traceback.format_exc().splitlines()[-1]
    for node in (0, 7, 5):
        try:
            res["samples"]["state(node%d)" % node] = jsonable(w.get_state(node))
        except Exception:
            res["samples"]["state(node%d)" % node] = traceback.format_exc().splitlines()[-1]
    for i in range(3):
        try:
            res["samples"]["usb_msg_%d" % i] = jsonable(w.get_usb_msg())
        except Exception:
            res["samples"]["usb_msg_%d" % i] = traceback.format_exc().splitlines()[-1]
except Exception:
    res["errors"]["samples"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
