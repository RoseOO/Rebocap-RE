# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Try enabling per-node euler update (native euler_callback path) and observe callbacks/data formats.
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_18.json")
res = {"logs": [], "counts": {}, "errors": {}}

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    logs = []
    counts = {}
    t0 = time.time()

    def wrap(name, orig, maxlog=4):
        def wrapper(*args, **kwargs):
            counts[name] = counts.get(name, 0) + 1
            if counts[name] <= maxlog:
                ent = {"name": name, "n": counts[name], "dt": round(time.time() - t0, 4),
                       "thread": threading.current_thread().name, "argc": len(args)}
                for i, a in enumerate(args[:4]):
                    if isinstance(a, (bytes, bytearray, memoryview)):
                        raw = bytes(a)
                        ent["arg%d_bytes" % i] = {"len": len(raw), "hex": raw[:512].hex()}
                    else:
                        ent["arg%d" % i] = repr(a)[:200]
                logs.append(ent)
            return orig(*args, **kwargs)
        return wrapper

    names = ["euler_callback", "euler_callback_v1", "callback", "frame_process", "update_rotation_func_callback", "usb_callback"]
    saved = {}
    for n in names:
        try:
            o = getattr(w, n)
            saved[n] = o
            setattr(w, n, wrap(n, o))
        except Exception as e:
            res["errors"]["set_" + n] = repr(e)

    # try enabling euler update for node 0
    for fn, args in (("open_euler_update", (0,)),):
        try:
            rv = getattr(w, fn)(*args)
            res["open_euler_update"] = repr(rv)
        except Exception:
            res["errors"][fn] = traceback.format_exc()
    time.sleep(1.2)
    # capture euler msg / hist while active
    try:
        e = w.get_euler_msg(0)
        res["get_euler_msg_0"] = {k: repr(v)[:200] for k, v in vars(e).items()} if hasattr(e, "__dict__") else repr(e)
    except Exception:
        res["get_euler_msg_0"] = traceback.format_exc().splitlines()[-1]
    try:
        rv = w.set_switch(rw.ControlSwitch.SWITCH_CLOSE_EULER_NODE, True)
        res["close_euler_switch"] = repr(rv)
    except Exception:
        res["errors"]["close_switch"] = traceback.format_exc()
    time.sleep(0.3)
    for n, o in saved.items():
        try:
            setattr(w, n, o)
        except Exception as e:
            res["errors"]["restore_" + n] = repr(e)
    res["counts"] = counts
    res["logs"] = logs
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
