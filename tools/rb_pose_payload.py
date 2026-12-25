# Runs INSIDE Rebocap's embedded Python 3.8 (via rb_pyinject.py).
# Looks for per-node orientation data in PoseManager/PoseDriver and native getters.
import gc, json, os, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_pose.json")
res = {}

def summarize(obj, limit=60):
    d = {}
    for n in dir(obj):
        if n.startswith("__"):
            continue
        try:
            v = getattr(obj, n)
        except Exception as e:
            continue
        if callable(v):
            continue
        if isinstance(v, (int, float, str, bool, type(None))):
            d[n] = v
        elif isinstance(v, np.ndarray):
            d[n] = "ndarray%s %s" % (v.shape, np.array2string(v.reshape(-1)[:16], precision=5))
        elif isinstance(v, dict):
            d[n] = "dict(%d): %s" % (len(v), repr(v)[:400])
        elif isinstance(v, (list, tuple)):
            d[n] = "%s(%d): %s" % (type(v).__name__, len(v), repr(v)[:400])
        else:
            d[n] = "<%s> %s" % (type(v).__name__, repr(v)[:160])
        if len(d) > limit:
            break
    return d

try:
    import manager.poseManager as pm
    poses = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)]
    pose = poses[0]
    res["pose_signals"] = summarize(pose.signals) if getattr(pose, "signals", None) is not None else None
    pd = getattr(pose, "pose_driver", None)
    res["pose_driver_type"] = type(pd).__name__ if pd is not None else None
    res["pose_driver"] = summarize(pd) if pd is not None else None
    ru = getattr(pose, "read_util", None)
    res["read_util"] = summarize(ru) if ru is not None else None
    for name in ("root_apose_quat", "hmd_apose_quat"):
        try:
            q = getattr(pose, name)
            res[name] = {"type": type(q).__name__, "dir": [x for x in dir(q) if not x.startswith("_")], "repr": repr(q)}
        except Exception:
            res[name + "_err"] = traceback.format_exc()
except Exception:
    res["pose_err"] = traceback.format_exc()

try:
    import rebocap_worker
    workers = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)]
    w = workers[0]
    for fn in ("get_alive_nodes", "get_state", "get_nodes_battery", "get_nodes_battery_percent",
               "get_nodes_register_check", "get_nodes_quality", "get_sync_diff", "get_usb_msg",
               "get_euler_msg", "get_hmd_sampled_rate"):
        if hasattr(w, fn):
            try:
                res["w." + fn] = repr(getattr(w, fn)())[:800]
            except Exception:
                res["w." + fn + "_err"] = traceback.format_exc().splitlines()[-1]
    sd = getattr(w, "state_dict", None)
    res["state_dict"] = repr(sd)[:1500]
except Exception:
    res["worker_err"] = traceback.format_exc()

try:
    import rebocap_py
    docs = {}
    for fn in ("rebocap_get_pos_and_q", "rebocap_get_alive_nodes", "rebocap_get_skeleton_from_ws",
               "rebocap_open_vmc", "rebocap_open_websocket_server", "rebocap_worker_open",
               "rebocap_get_state", "rebocap_get_nodes_battery"):
        try:
            docs[fn] = repr(getattr(rebocap_py, fn).__doc__)
        except Exception as e:
            docs[fn] = "err %r" % (e,)
    res["docs"] = docs
except Exception:
    res["docs_err"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
