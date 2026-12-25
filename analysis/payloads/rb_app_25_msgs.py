# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Inspect drive.Msg message classes (wire format helpers) and ReadUtil class attributes.
import json, os, sys, types, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_25.json")
res = {"classes": {}, "errors": {}}

try:
    m = importlib.import_module("drive.Msg")
    for name in ("MsgSyncBase", "MsgSyncData", "MsgSyncOrientation", "MsgSyncAHRSMode", "MsgSyncDataTrans",
                 "MsgSyncDataCmd", "MsgSyncFreqNodeId", "MsgSyncRGB", "MsgSyncRFPower", "MsgSyncShutDown",
                 "MsgSensorData", "MsgTxDataExtra", "MsgTxDataExtra1", "MsgTxDataExtraV2", "MsgTxDataExtraV2_1",
                 "MsgUSBDataReply", "MsgHardwareInfo"):
        cls = getattr(m, name, None)
        if cls is None:
            continue
        info = {"methods": {}, "class_attrs": {}}
        for n in dir(cls):
            if n.startswith("__") and n != "__init__":
                continue
            try:
                raw = getattr(cls, n)
            except Exception:
                continue
            if callable(raw):
                for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                    if cand is None:
                        continue
                    try:
                        info["methods"][n] = list(cand.__code__.co_varnames)
                        break
                    except Exception:
                        pass
            elif not isinstance(raw, (staticmethod, classmethod, property)):
                try:
                    r = repr(raw)
                    if len(r) < 200:
                        info["class_attrs"][n] = r
                except Exception:
                    pass
        res["classes"][name] = info
    # module-level constants
    consts = {}
    for n in dir(m):
        if n.startswith("_"):
            continue
        v = getattr(m, n)
        if isinstance(v, (int, float, str, bool, bytes, tuple, list, dict)):
            consts[n] = repr(v)[:200]
    res["msg_consts"] = consts
except Exception:
    res["errors"]["msg"] = traceback.format_exc()

try:
    pd = importlib.import_module("drive.pri_driver")
    ru_cls = pd.ReadUtil
    attrs = {}
    for n in dir(ru_cls):
        if n.startswith("__"):
            continue
        v = getattr(ru_cls, n)
        if callable(v) or isinstance(v, type) or isinstance(v, types.ModuleType):
            continue
        attrs[n] = repr(v)[:200]
    res["ReadUtil_class_attrs"] = attrs
    res["ReadUtil_mro"] = [c.__module__ + "." + c.__name__ for c in ru_cls.__mro__]
except Exception:
    res["errors"]["ru"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
