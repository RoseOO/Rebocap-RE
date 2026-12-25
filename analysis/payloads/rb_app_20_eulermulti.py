# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Open euler update for node 7 then node 0; capture data_bytes headers per node.
import gc, json, os, sys, time, threading, traceback, struct

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_20.json")
res = {"logs": [], "errors": {}, "counts": {}}

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    orig_cb = w.update_rotation_func_callback
    logs = []
    counts = {}

    def wrapper(data_bytes):
        counts["cb"] = counts.get("cb", 0) + 1
        raw = bytes(data_bytes)
        key = raw.hex()
        if counts.get(key, 0) < 2 and len(logs) < 14:
            counts[key] = counts.get(key, 0) + 1
            logs.append({"t": time.time(), "len": len(raw), "hex": raw.hex(),
                         "u16": struct.unpack_from("<H", raw, 0)[0] if len(raw) >= 2 else None,
                         "f32_after": list(struct.unpack_from("<4f", raw, 2)) if len(raw) >= 18 else None,
                         "thread": threading.current_thread().name, "phase": phase[0]})
        return orig_cb(data_bytes)

    phase = ["init"]
    w.update_rotation_func_callback = wrapper
    phase[0] = "open7"
    try:
        w.open_euler_update(7)
    except Exception:
        res["errors"]["open7"] = traceback.format_exc()
    time.sleep(0.35)
    phase[0] = "open7+open0"
    try:
        w.open_euler_update(0)
    except Exception:
        res["errors"]["open0"] = traceback.format_exc()
    time.sleep(0.35)
    phase[0] = "close"
    try:
        w.set_switch(rw.ControlSwitch.SWITCH_CLOSE_EULER_NODE, True)
    except Exception:
        res["errors"]["close"] = traceback.format_exc()
    time.sleep(0.25)
    c1 = counts.get("cb", 0)
    time.sleep(0.25)
    res["counts"] = {"cb_total": counts.get("cb", 0), "cb_at_close": c1}
    w.update_rotation_func_callback = orig_cb
    res["logs"] = logs
except Exception:
    res["errors"]["main"] = traceback.format_exc()
    try:
        w.update_rotation_func_callback = orig_cb
    except Exception:
        pass

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
