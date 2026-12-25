# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Enable euler update for node 0; sample thread stacks to see the Python thread invoking
# update_rotation_func_callback; capture data_bytes; then close.
import gc, json, os, sys, time, threading, traceback, struct

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_19.json")
res = {"logs": [], "stacks": [], "errors": {}, "counts": {}}

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    logs = []
    counts = {}
    rec = {"on": False}

    orig_cb = w.update_rotation_func_callback

    def wrapper(data_bytes):
        counts["cb"] = counts.get("cb", 0) + 1
        if rec["on"] and len(logs) < 12:
            raw = bytes(data_bytes)
            ent = {"t": time.time(), "len": len(raw), "hex": raw.hex(),
                   "u16": struct.unpack_from("<H", raw, 0)[0],
                   "f32_after": list(struct.unpack_from("<4f", raw, 2)) if len(raw) >= 18 else None,
                   "thread": threading.current_thread().name}
            logs.append(ent)
        return orig_cb(data_bytes)

    w.update_rotation_func_callback = wrapper
    w.open_euler_update(0)
    rec["on"] = True
    time.sleep(0.15)
    # sample stacks
    sigs = {}
    t_end = time.time() + 0.8
    me = threading.get_ident()
    while time.time() < t_end:
        frames = sys._current_frames()
        for tid, fr in frames.items():
            if tid == me:
                continue
            try:
                st = traceback.extract_stack(fr, limit=30)
            except Exception:
                continue
            names = tuple("%s:%s:%d" % (os.path.basename(f.filename), f.name, f.lineno) for f in st[-8:])
            key = (tid, names)
            if key not in sigs:
                sigs[key] = {"tid": tid, "count": 0, "stack": list(names), "line": [ (f.line or "")[:100] for f in st[-8:]]}
            sigs[key]["count"] += 1
        time.sleep(0.0005)
    tnames = {t.ident: t.name for t in threading.enumerate()}
    res["stacks"] = [{"tid": k[0], "thread": tnames.get(k[0], "?"), "count": v["count"], "stack": v["stack"], "line": v["line"]} for k, v in sorted(sigs.items(), key=lambda kv: -kv[1]["count"])]
    rec["on"] = False
    time.sleep(0.1)
    # correlating hist at the same time
    import numpy as np
    try:
        q = np.asarray(w.get_hist(0, rw.HistType.Quat, 2))
        res["hist_quat0"] = q.tolist()
    except Exception:
        pass
    # close
    try:
        w.set_switch(rw.ControlSwitch.SWITCH_CLOSE_EULER_NODE, True)
    except Exception:
        res["errors"]["close1"] = traceback.format_exc()
    time.sleep(0.3)
    c_after = counts.get("cb", 0)
    time.sleep(0.3)
    res["counts"] = {"cb_before_close": c_after, "cb_after": counts.get("cb", 0)}
    w.update_rotation_func_callback = orig_cb
    res["logs"] = logs
    res["threads"] = [{"ident": t.ident, "name": t.name} for t in threading.enumerate()]
except Exception:
    res["errors"]["main"] = traceback.format_exc()
    try:
        w.update_rotation_func_callback = orig_cb
    except Exception:
        pass

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
