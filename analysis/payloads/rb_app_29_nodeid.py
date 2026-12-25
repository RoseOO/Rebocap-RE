# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Offline encode experiments for node-id / freq / addr messages + ReadUtil/UiManager introspection.
import json, os, sys, types, traceback, importlib, gc

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_29.json")
res = {"trials": {}, "errors": {}, "msg_classes": [], "consts": {}, "readutil": {}, "ui": {}, "grep": {}}


def enc(name, args):
    try:
        M = importlib.import_module("drive.Msg")
        cls = getattr(M, name)
        obj = cls(*args)
        out = {"args": repr(args)[:300], "vars": {}, "enc": None}
        try:
            out["vars"] = {k: repr(v)[:160] for k, v in vars(obj).items()}
        except Exception as e:
            out["vars"] = "ERR %r" % (e,)
        for meth in ("encode",):
            if hasattr(obj, meth):
                try:
                    e = getattr(obj, meth)()
                    if isinstance(e, (bytes, bytearray)):
                        out["enc"] = bytes(e).hex()
                        out["enc_len"] = len(e)
                    else:
                        out["enc"] = repr(e)[:400]
                except Exception as e:
                    out["enc"] = "ERR %r" % (e,)
        # try to list class-level dicts / attributes that might reveal layout
        res["trials"][name + " " + repr(args)[:140]] = out
    except Exception:
        res["trials"][name + " " + repr(args)[:140]] = {"ERR": traceback.format_exc()}


try:
    M = importlib.import_module("drive.Msg")
    res["msg_classes"] = [n for n in dir(M) if not n.startswith("_")]
    for n in dir(M):
        if n.startswith("_"):
            continue
        try:
            v = getattr(M, n)
        except Exception:
            continue
        if isinstance(v, (int, float, str, bytes, tuple, list, dict, bool)):
            res["consts"][n] = repr(v)[:200]
        elif callable(v) and not isinstance(v, type):
            for cand in (v, getattr(v, "im_func", None), getattr(v, "__func__", None)):
                if cand is None:
                    continue
                try:
                    res["consts"].setdefault("_funcs", {})[n] = list(cand.__code__.co_varnames)
                    break
                except Exception:
                    pass
except Exception:
    res["errors"]["msg"] = traceback.format_exc()

# ---- MsgSyncFreqNodeId: freq, node_id, msg_id, ch_node_id, freq_offset, cmd, target_node_id, target_rssi, target_chip_id, pkg_type
for pkg in (0x27, 0x21, 0x31, 0x37, 0x33, 0x0d, 0x18):
    enc("MsgSyncFreqNodeId", (2405, 0, 0x8001, 7, 0, 3, 0xC8, -40, bytes(range(16)), pkg))
enc("MsgSyncFreqNodeId", (2405, 0, 0x8001, 7, 0, 3, 3, -40, bytes(range(16)), 0x27))
enc("MsgSyncFreqNodeId", (2410, 0, 0x8001, 7, 5, 0, 0xC8, -50, bytes(range(16)), 0x21))
enc("MsgSyncFreqNodeId", (2400, 3, 7, 11, -2, 1, 5, 0, bytes(16), 0x27))
enc("MsgSyncFreqNodeId", (2400, 3, 7, 11, -2, 2, 5, 0, bytes(range(16)), 0x21))
enc("MsgSyncFreqNodeId", (2400, 3, 7, 11, -2, 4, 5, 0, bytes(range(16)), 0x27))
# keyword form to remove positional ambiguity
try:
    M = importlib.import_module("drive.Msg")
    for kw in (
        dict(freq=2405, node_id=0, msg_id=0x8001, ch_node_id=7, freq_offset=0, cmd=3, target_node_id=0xC8, target_rssi=-40, target_chip_id=bytes(range(16)), pkg_type=0x27),
        dict(freq=2405, node_id=0, msg_id=0x8001, ch_node_id=7, freq_offset=0, cmd=3, target_node_id=0xC8, target_rssi=-40, target_chip_id=list(range(16)), pkg_type=0x27),
        dict(freq=2405, node_id=0, msg_id=0x8001, ch_node_id=7, freq_offset=0, cmd=3, target_node_id=0xC8, target_rssi=-40, target_chip_id=None, pkg_type=0x27),
    ):
        try:
            o = M.MsgSyncFreqNodeId(**kw)
            res["trials"]["KW MsgSyncFreqNodeId " + repr(kw)[:150]] = {"vars": {k: repr(v)[:160] for k, v in vars(o).items()}, "enc": bytes(o.encode()).hex()}
        except Exception:
            res["trials"]["KW MsgSyncFreqNodeId " + repr(kw)[:150]] = {"ERR": traceback.format_exc()}
except Exception:
    res["errors"]["kw1"] = traceback.format_exc()

# ---- SyncChangeNodeAddr: pkg_type, cmd, node_id, target_node_id, msg_id, ch_node_id, access_code, target_chip_id
for pkg in (0x27, 0x21, 0x31, 0x37, 0x33):
    for cmd in (0, 1, 2, 3):
        enc("SyncChangeNodeAddr", (pkg, cmd, 0, 0xC8, 0x8001, 7, 0x12345678, bytes(range(16))))
enc("SyncChangeNodeAddr", (0x27, 3, 3, 5, 0x8001, 7, 0, bytes(range(16))))
enc("SyncChangeNodeAddr", (0x27, 3, 3, 5, 0x8001, 7, 0, list(range(16))))
try:
    M = importlib.import_module("drive.Msg")
    o = M.SyncChangeNodeAddr(**dict(pkg_type=0x27, cmd=3, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=bytes(range(16))))
    res["trials"]["KW SyncChangeNodeAddr"] = {"vars": {k: repr(v)[:160] for k, v in vars(o).items()}, "enc": bytes(o.encode()).hex()}
except Exception:
    res["trials"]["KW SyncChangeNodeAddr"] = {"ERR": traceback.format_exc()}

# ---- other node/freq/addr-ish classes
try:
    M = importlib.import_module("drive.Msg")
    for name in ("MsgSyncChipAndManufactor", "MsgSyncFlashCMD", "MsgSyncFlashData", "MsgSyncShutDown", "MsgSyncRFPower", "MsgUSBDataReply", "MsgHardwareInfo"):
        cls = getattr(M, name, None)
        if cls is None:
            continue
        info = {"varnames": {}}
        for n in dir(cls):
            if n.startswith("__") and n != "__init__":
                continue
            try:
                raw = getattr(cls, n)
            except Exception:
                continue
            for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                if cand is None:
                    continue
                try:
                    info["varnames"][n] = list(cand.__code__.co_varnames)
                    break
                except Exception:
                    pass
        res["msg_classes_info"] = res.get("msg_classes_info", {})
        res["msg_classes_info"][name] = info
except Exception:
    res["errors"]["other"] = traceback.format_exc()

# ---- ReadUtil methods varnames
try:
    pd = importlib.import_module("drive.pri_driver")
    cls = pd.ReadUtil
    for n in dir(cls):
        if n.startswith("__"):
            continue
        raw = getattr(cls, n)
        for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
            if cand is None:
                continue
            try:
                c = cand.__code__
                res["readutil"][n] = {"argcount": c.co_argcount, "varnames": list(c.co_varnames), "firstlineno": getattr(c, "co_firstlineno", None)}
                break
            except Exception:
                pass
except Exception:
    res["errors"]["ru"] = traceback.format_exc()

# ---- UiManager / HardwarePanel / other classes: method names of interest
PAT = ("node", "addr", "freq", "id", "replace", "swap", "rebind", "regist", "sign", "otp", "hardware", "pair", "bind")
try:
    for modname in ("manager.ui_manager", "views.hardware_panel", "manager.poseManager", "manager.firmware_manager", "manager.device_status", "manager.tap_detection_manager"):
        try:
            mod = importlib.import_module(modname)
        except Exception:
            continue
        for cname in dir(mod):
            c = getattr(mod, cname)
            if not isinstance(c, type):
                continue
            if c.__module__ != modname:
                continue
            methods = {}
            for n in dir(c):
                if n.startswith("__"):
                    continue
                raw = getattr(c, n)
                for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                    if cand is None:
                        continue
                    try:
                        cobj = cand.__code__
                    except Exception:
                        continue
                    vn = list(cobj.co_varnames)
                    if any(p in n.lower() for p in PAT) or any(p in " ".join(vn).lower() for p in ("ch_node", "new_node", "origin_node", "ch_new", "node_addr", "target_chip", "access_code")):
                        methods[n] = {"argcount": cobj.co_argcount, "varnames": vn, "firstlineno": getattr(cobj, "co_firstlineno", None)}
                    break
            if methods:
                res["ui"].setdefault(modname, {})[cname] = methods
except Exception:
    res["errors"]["ui"] = traceback.format_exc()

# ---- all modules in sys.modules: class/function names containing change_node/update_node/node_addr/change_addr
try:
    hits = {}
    for mn, mod in list(sys.modules.items()):
        if mod is None:
            continue
        try:
            names = dir(mod)
        except Exception:
            continue
        for n in names:
            ln = n.lower()
            if any(k in ln for k in ("change_node", "update_node", "node_addr", "change_addr", "node_id", "update_freq", "change_freq", "host_node", "swap")):
                hits.setdefault(mn, []).append(n)
    res["grep"]["module_names"] = hits
except Exception:
    res["errors"]["grep"] = traceback.format_exc()

# ---- live objects of interest: find HardwarePanel / UiManager instances, list attrs mentioning node id
try:
    live = {}
    for o in gc.get_objects():
        try:
            cn = type(o).__name__
        except Exception:
            continue
        if cn in ("HardwarePanel", "UiManager", "PoseManager", "DeviceStatus", "FirmwareManager"):
            d = {}
            for k, v in list(getattr(o, "__dict__", {}).items()):
                kl = k.lower()
                if any(p in kl for p in ("node", "addr", "freq", "chip", "replace", "change", "id")):
                    r = repr(v)
                    if len(r) < 400:
                        d[k] = r
            # methods bound to this obj with relevant names
            ms = []
            for n in dir(o):
                if any(p in n.lower() for p in ("change_node", "update_node", "node_addr", "change_addr", "node_id", "update_freq", "change_freq", "rebind", "swap", "set_node")):
                    ms.append(n)
            live.setdefault(cn, []).append({"attrs": d, "methods": ms, "id": id(o)})
    res["grep"]["live"] = live
except Exception:
    res["errors"]["live"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
