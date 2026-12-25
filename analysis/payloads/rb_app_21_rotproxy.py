# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Discover which attributes/functions PoseManager.rotation_update touches, by proxying
# PoseManager instance attributes and poseManager module globals while euler update is active.
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_21.json")
res = {"logs": [], "errors": {}, "counts": {}}

logs = []
counts = {}


def log(msg):
    if len(logs) < 200:
        logs.append({"t": time.time(), "thread": threading.current_thread().name, "msg": msg})


class Proxy(object):
    def __init__(self, label, obj):
        object.__setattr__(self, "_label", label)
        object.__setattr__(self, "_obj", obj)

    def __getattr__(self, name):
        obj = object.__getattribute__(self, "_obj")
        label = object.__getattribute__(self, "_label")
        counts[label + "." + name] = counts.get(label + "." + name, 0) + 1
        v = getattr(obj, name)
        if callable(v):
            def call(*a, **k):
                counts[label + "." + name + "()"] = counts.get(label + "." + name + "()", 0) + 1
                if len(logs) < 200:
                    logs.append({"t": time.time(), "thread": threading.current_thread().name,
                                 "msg": "%s.%s(%s)" % (label, name, ", ".join([type(x).__name__ for x in a[:4]]))})
                return v(*a, **k)
            return call
        return v

    def __setattr__(self, name, value):
        object.__getattribute__(self, "_obj").__setattr__(name, value)

    def __getitem__(self, k):
        obj = object.__getattribute__(self, "_obj")
        label = object.__getattribute__(self, "_label")
        counts[label + "[]"] = counts.get(label + "[]", 0) + 1
        return obj[k]

    def __call__(self, *a, **k):
        obj = object.__getattribute__(self, "_obj")
        label = object.__getattribute__(self, "_label")
        counts[label + "()"] = counts.get(label + "()", 0) + 1
        if len(logs) < 200:
            logs.append({"t": time.time(), "thread": threading.current_thread().name, "msg": "%s()" % label})
        return obj(*a, **k)


try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    orig_cb = w.update_rotation_func_callback

    def cb(data_bytes):
        counts["__rotation_update__"] = counts.get("__rotation_update__", 0) + 1
        if counts["__rotation_update__"] <= 3:
            logs.append({"t": time.time(), "thread": threading.current_thread().name, "msg": "rotation_update(%d bytes)" % len(data_bytes)})
        return orig_cb(data_bytes)

    # proxy instance attrs
    saved = {}
    for name in ("pose_driver", "read_util", "rebo_3d_pipe", "mw", "mf", "calibration", "cache", "signals",
                 "recording", "cali_panel", "calibration_controls", "tap_detection", "node_reset_data_dict",
                 "root_apose_quat", "hmd_apose_quat", "replace_config"):
        try:
            v = p.__dict__.get(name)
            if v is None:
                continue
            saved[name] = v
            p.__dict__[name] = Proxy("p." + name, v)
        except Exception as e:
            res["errors"]["set_" + name] = repr(e)

    # proxy module globals in poseManager
    saved_mod = {}
    for name in ("struct", "np", "quaternion", "time", "PoseDriver", "get_vector_rotation_diff"):
        try:
            v = getattr(pm, name)
            saved_mod[name] = v
            setattr(pm, name, Proxy("pm." + name, v))
        except Exception as e:
            pass

    w.update_rotation_func_callback = cb
    w.open_euler_update(0)
    time.sleep(0.5)
    try:
        w.set_switch(rw.ControlSwitch.SWITCH_CLOSE_EULER_NODE, True)
    except Exception:
        pass
    time.sleep(0.15)
    w.update_rotation_func_callback = orig_cb
    # restore
    for name, v in saved.items():
        try:
            p.__dict__[name] = v
        except Exception:
            pass
    for name, v in saved_mod.items():
        try:
            setattr(pm, name, v)
        except Exception:
            pass
    res["counts"] = counts
    res["logs"] = logs
except Exception:
    res["errors"]["main"] = traceback.format_exc()
    for name, v in locals().get("saved", {}).items():
        try:
            p.__dict__[name] = v
        except Exception:
            pass
    for name, v in locals().get("saved_mod", {}).items():
        try:
            setattr(pm, name, v)
        except Exception:
            pass
    try:
        w.update_rotation_func_callback = orig_cb
    except Exception:
        pass

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
