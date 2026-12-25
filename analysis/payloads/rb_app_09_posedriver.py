# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Enumerate all callables on PoseDriver instance / MRO with varnames; search class methods across app modules.
import gc, json, os, sys, types, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_09.json")
res = {"method_sets": {}, "search": {}, "errors": {}}


def vn_of(raw):
    for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
        if cand is None:
            continue
        try:
            c = cand.__code__
            v = list(c.co_varnames)
            if v:
                return {"owner": type(cand).__name__, "argcount": getattr(c, "co_argcount", None), "varnames": v}
        except Exception:
            continue
    return None


try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    pd = p.pose_driver
    res["pd_type"] = type(pd).__module__ + "." + type(pd).__name__
    res["pd_mro"] = [c.__module__ + "." + c.__name__ for c in type(pd).__mro__]
    res["pd_dir"] = [n for n in dir(pd) if not n.startswith("__")]
    ms = {}
    for n in dir(pd):
        if n.startswith("__"):
            continue
        try:
            raw = getattr(pd, n)
        except Exception:
            continue
        if callable(raw):
            vn = vn_of(raw)
            if vn:
                ms[n] = vn
    res["method_sets"]["PoseDriver"] = ms
    # PoseManager all callables (own methods) with varnames
    ms2 = {}
    for n in dir(pm.PoseManager):
        if n.startswith("__"):
            continue
        try:
            raw = getattr(pm.PoseManager, n)
        except Exception:
            continue
        if callable(raw) and not isinstance(raw, type):
            vn = vn_of(raw)
            if vn:
                ms2[n] = vn
    res["method_sets"]["PoseManager"] = ms2
except Exception:
    res["errors"]["main"] = traceback.format_exc()

# Search classes across app modules for interesting method names / globals
PATTERNS = ("ahrs", "mag", "calib", "quat", "orient", "slerp", "yaw", "fuse", "filter", "align", "drift", "grav", "anti", "smooth", "pose_update", "rotation_update", "update_rotation", "update_pose", "update_quat")
import re
pat = re.compile("|".join(PATTERNS), re.I)
for name, mod in sorted(sys.modules.items()):
    if mod is None or not name.startswith(("rebocap", "manager", "drive", "views", "common")):
        continue
    try:
        names = dir(mod)
    except Exception:
        continue
    hits = []
    for n in names:
        if n.startswith("__"):
            continue
        try:
            v = getattr(mod, n)
        except Exception:
            continue
        if isinstance(v, types.ModuleType):
            continue
        if callable(v):
            vn = vn_of(v)
            if vn and pat.search(n):
                hits.append({"name": n, "type": type(v).__name__, "argcount": vn["argcount"], "varnames": vn["varnames"][:80]})
            elif isinstance(v, type) and pat.search(n):
                hits.append({"name": n, "type": "class"})
        elif pat.search(n) and not isinstance(v, (types.FunctionType, types.BuiltinFunctionType, types.MethodType)) and not callable(v):
            try:
                s = repr(v)
                if len(s) < 400:
                    hits.append({"name": n, "value": s})
            except Exception:
                pass
    if hits:
        res["search"][name] = hits

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
