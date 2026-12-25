# Runs INSIDE Rebocap's embedded Python 3.8 (via rb_pyinject.py).
# Dumps the native module surface and PoseManager/worker state to a JSON file.
import gc, json, os, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_introspect.json")
res = {}
try:
    import rebocap_py
    res["rebocap_py_dir"] = sorted([n for n in dir(rebocap_py) if not n.startswith("__")])
except Exception:
    res["rebocap_py_err"] = traceback.format_exc()

try:
    import manager.poseManager as pm
    poses = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)]
    res["pose_managers"] = len(poses)
    if poses:
        p = poses[0]
        attrs = {}
        for n in dir(p):
            if n.startswith("__"):
                continue
            try:
                v = getattr(p, n)
            except Exception as e:
                v = "<err %r>" % (e,)
            if isinstance(v, (int, float, str, bool, type(None))):
                attrs[n] = v
            elif isinstance(v, dict):
                attrs[n] = {str(k): repr(x)[:200] for k, x in list(v.items())[:20]}
            elif isinstance(v, (list, tuple)):
                attrs[n] = [repr(x)[:200] for x in v[:20]]
            else:
                attrs[n] = "<%s>" % type(v).__name__
        res["pose_attrs"] = attrs
except Exception:
    res["pose_err"] = traceback.format_exc()

try:
    import rebocap_worker
    workers = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)]
    res["workers"] = len(workers)
    if workers:
        w = workers[0]
        attrs = {}
        for n in dir(w):
            if n.startswith("__"):
                continue
            try:
                v = getattr(w, n)
            except Exception as e:
                v = "<err %r>" % (e,)
            if isinstance(v, (int, float, str, bool, type(None))):
                attrs[n] = v
            elif isinstance(v, (list, tuple)):
                attrs[n] = [repr(x)[:200] for x in v[:20]]
            else:
                attrs[n] = "<%s>" % type(v).__name__
        res["worker_attrs"] = attrs
except Exception:
    res["worker_err"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
