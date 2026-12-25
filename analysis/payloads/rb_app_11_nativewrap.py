# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Wrap rebocap_py module-level native functions to observe which are used by the app and with what args/results.
import gc, json, os, sys, time, threading, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_11.json")
res = {"counts": {}, "logs": [], "errors": {}}


def summ(v, depth=0):
    if depth > 2:
        return repr(v)[:120]
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return {"bytes": len(b), "hex": b[:256].hex()}
    if isinstance(v, np.ndarray):
        return {"ndarray": list(v.shape), "dtype": str(v.dtype), "head": np.array2string(v.reshape(-1)[:24], precision=5)[:500]}
    if isinstance(v, (list, tuple)):
        return [summ(x, depth + 1) for x in list(v)[:20]]
    if isinstance(v, dict):
        return {str(k): summ(x, depth + 1) for k, x in list(v.items())[:20]}
    return "<%s> %s" % (type(v).__name__, repr(v)[:160])


try:
    import rebocap_py, rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    t0 = time.time()
    counts = {}
    logs = []
    saved = {}

    def wrap(name, orig, maxlog=4):
        def wrapper(*args, **kwargs):
            counts[name] = counts.get(name, 0) + 1
            n = counts[name]
            if n <= maxlog:
                ent = {"name": name, "n": n, "dt": round(time.time() - t0, 4),
                       "thread": threading.current_thread().name,
                       "args": [summ(a) for a in args[:8]], "kwargs": {k: summ(v) for k, v in list(kwargs.items())[:12]}}
                try:
                    r = orig(*args, **kwargs)
                    ent["ret"] = summ(r)
                    logs.append(ent)
                    return r
                except Exception as e:
                    ent["call_err"] = repr(e)
                    logs.append(ent)
                    raise
            return orig(*args, **kwargs)
        return wrapper

    targets = ["rebocap_get_pos_and_q", "rebocap_get_hist", "rebocap_get_state", "rebocap_get_slow_update_msg",
               "rebocap_update_setting", "rebocap_update_mocap_params", "rebocap_update_head_angle_calibration",
               "rebocap_open_euler_update", "rebocap_set_switch", "rebocap_write_msg", "rebocap_get_current_frame",
               "rebocap_get_skeleton_from_ws", "rebocap_get_hmd_position_and_angle",
               "rebocap_get_hmd_quat_with_smpl_space", "rebocap_get_alive_nodes", "rebocap_get_io_status",
               "rebocap_open_vmc", "rebocap_open_websocket_server", "rebocap_acc_parameters_ready",
               "rebocap_copy_hmd_history", "rebocap_get_thread_ids", "rebocap_change_vmc_scale",
               "rebocap_change_vmc_reset_ts", "rebocap_update_pc_offset", "rebocap_update_replace_nodes"]
    for n in targets:
        try:
            orig = getattr(rebocap_py, n)
        except AttributeError:
            continue
        saved[n] = orig
        setattr(rebocap_py, n, wrap(n, orig))
    time.sleep(1.6)
    for n, orig in saved.items():
        try:
            setattr(rebocap_py, n, orig)
        except Exception as e:
            res["errors"]["restore_" + n] = repr(e)
    res["counts"] = counts
    res["logs"] = logs
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
