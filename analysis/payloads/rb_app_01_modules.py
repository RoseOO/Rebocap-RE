# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Inventory: app modules, worker/PoseManager objects, function metadata.
import gc, json, os, sys, types, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_01.json")
res = {"modules": {}, "objects": {}, "functions": {}, "errors": {}}

APP_PREFIXES = ("rebocap", "manager", "drive", "views", "utils", "util", "core", "ui",
                "skeleton", "pose", "math", "filter", "ahrs", "calib", "config", "window")


def describe_func(fn):
    d = {"type": type(fn).__name__}
    for attr in ("__module__", "__name__", "__qualname__", "__doc__", "__text_signature__"):
        try:
            v = getattr(fn, attr, None)
            if v is not None:
                d[attr] = str(v)[:800]
        except Exception as e:
            pass
    try:
        d["dir"] = [x for x in dir(fn) if not x.startswith("__") or x in ("__code__", "__wrapped__", "__closure__")]
    except Exception:
        pass
    return d


for name, mod in sorted(sys.modules.items()):
    if mod is None:
        continue
    low = name.lower()
    if not (low == "rebocap_worker" or low.startswith(APP_PREFIXES)):
        continue
    if low.startswith(("manager.poseManager", "rebocap_worker", "drive", "rebocap_fb", "views.hardware_panel", "manager.firmware_manager")) or low in ("rebocap_worker",):
        info = {"file": str(getattr(mod, "__file__", None)), "names": {}}
        for n in sorted(dir(mod)):
            if n.startswith("__"):
                continue
            try:
                v = getattr(mod, n)
            except Exception as e:
                info["names"][n] = "<err %r>" % (e,)
                continue
            if isinstance(v, types.ModuleType):
                info["names"][n] = "module:%s" % v.__name__
            elif isinstance(v, type):
                info["names"][n] = "class:%s.%s" % (getattr(v, "__module__", "?"), n)
            elif callable(v):
                info["names"][n] = "callable:%s" % type(v).__name__
            else:
                info["names"][n] = "%s:%s" % (type(v).__name__, str(v)[:120])
        res["modules"][name] = info
    else:
        res["modules"][name] = {"file": str(getattr(mod, "__file__", None))}

try:
    res["py_version"] = sys.version
    res["exe"] = sys.executable
    res["cwd"] = os.getcwd()
    res["sys_path"] = list(sys.path)
except Exception:
    res["errors"]["sys"] = traceback.format_exc()

# worker + pose manager objects
try:
    import rebocap_worker
    workers = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)]
    res["objects"]["worker_count"] = len(workers)
    if workers:
        w = workers[0]
        wi = {"class_module": w.__class__.__module__, "class_name": w.__class__.__name__,
              "class_dir": [x for x in dir(w.__class__) if not x.startswith("__")],
              "instance_dict_keys": list(getattr(w, "__dict__", {}).keys())}
        res["objects"]["worker"] = wi
        for n in wi["class_dir"]:
            try:
                v = getattr(w, n)
            except Exception as e:
                res["functions"]["worker." + n] = {"err": repr(e)}
                continue
            if callable(v):
                res["functions"]["worker." + n] = describe_func(v)
except Exception:
    res["errors"]["worker"] = traceback.format_exc()

try:
    import manager.poseManager as pm
    poses = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)]
    res["objects"]["pose_count"] = len(poses)
    if poses:
        p = poses[0]
        pi = {"class_module": p.__class__.__module__, "class_name": p.__class__.__name__,
              "class_dir": [x for x in dir(p.__class__) if not x.startswith("__")],
              "instance_dict_keys": list(getattr(p, "__dict__", {}).keys())}
        res["objects"]["pose"] = pi
        for n in pi["class_dir"]:
            try:
                v = getattr(p, n)
            except Exception as e:
                res["functions"]["pose." + n] = {"err": repr(e)}
                continue
            if callable(v):
                res["functions"]["pose." + n] = describe_func(v)
except Exception:
    res["errors"]["pose"] = traceback.format_exc()

try:
    import drive.pri_driver as pd
    res["objects"]["pri_driver_classes"] = [n for n in dir(pd) if not n.startswith("__")]
    for clsname in ("ReadUtil", "PriDriver", "Driver"):
        cls = getattr(pd, clsname, None)
        if cls is not None:
            res["functions"]["pri." + clsname] = {"class_dir": [x for x in dir(cls) if not x.startswith("__")]}
except Exception:
    res["errors"]["pri_driver"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
