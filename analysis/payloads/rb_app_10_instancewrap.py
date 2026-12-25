# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Wrap worker instance attributes to observe which are called from native/Python threads, and capture payloads.
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_10.json")
res = {"logs": [], "counts": {}, "errors": {}}

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    logs = []
    counts = {}
    t0 = time.time()

    def wrap(name, orig, maxlog=8):
        def wrapper(*args, **kwargs):
            counts[name] = counts.get(name, 0) + 1
            if counts[name] <= maxlog:
                ent = {"name": name, "n": counts[name], "dt": round(time.time() - t0, 4),
                       "thread": threading.current_thread().name,
                       "argc": len(args), "kw": list(kwargs.keys())}
                for i, a in enumerate(args[:4]):
                    if isinstance(a, (bytes, bytearray, memoryview)):
                        raw = bytes(a)
                        ent["arg%d_bytes" % i] = {"len": len(raw), "hex": raw[:512].hex()}
                    else:
                        ent["arg%d" % i] = repr(a)[:300]
                for k, v in kwargs.items():
                    ent["kw_" + k] = repr(v)[:200]
                logs.append(ent)
            return orig(*args, **kwargs)
        return wrapper

    names = ["callback", "frame_process", "euler_callback", "euler_callback_v1", "usb_callback",
             "get_state", "get_hist", "get_slow_update_msg", "get_euler_msg", "get_usb_msg",
             "get_skeleton_from_ws", "get_alive_nodes", "rebocap_get_current_frame"]
    saved = {}
    for n in names:
        try:
            orig = getattr(w, n)
            saved[n] = orig
            setattr(w, n, wrap(n, orig))
        except Exception as e:
            res["errors"]["set_" + n] = repr(e)
    # also wrap pose_driver attribute? Not yet.
    time.sleep(1.5)
    for n, orig in saved.items():
        try:
            setattr(w, n, orig)
        except Exception as e:
            res["errors"]["restore_" + n] = repr(e)
    res["counts"] = counts
    res["logs"] = logs
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
