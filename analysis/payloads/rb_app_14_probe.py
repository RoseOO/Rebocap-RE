# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Check pose pipeline state; probe native function signatures by trial calls.
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_14.json")
res = {"probe": {}, "pose": {}, "errors": {}}


def summ(v, depth=0):
    if depth > 2:
        return repr(v)[:160]
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (bytes, bytearray, memoryview)):
        b = bytes(v)
        return {"bytes": len(b), "hex": b[:128].hex()}
    if isinstance(v, np.ndarray):
        return {"ndarray": list(v.shape), "dtype": str(v.dtype), "head": np.array2string(v.reshape(-1)[:24], precision=5)[:400]}
    if isinstance(v, (list, tuple)):
        return [summ(x, depth + 1) for x in list(v)[:20]]
    if isinstance(v, dict):
        return {str(k): summ(x, depth + 1) for k, x in list(v.items())[:20]}
    return "<%s> %s" % (type(v).__name__, repr(v)[:160])


try:
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    pd = p.pose_driver
    for n in ("last_pose", "last_real_pose", "current_frame_num", "last_angle_diff", "leg_angle", "static_counter", "not_static_counter", "seg_acc"):
        try:
            res["pose"][n] = summ(getattr(pd, n))
        except Exception as e:
            res["pose"][n] = repr(e)
    rp = p.rebo_3d_pipe
    for n in ("connected", "got_ucs", "last_update_ts", "hmd_status_running", "align_yaw", "msg_q", "calibration_aligned_offset"):
        try:
            res["pose"]["pipe." + n] = summ(getattr(rp, n))
        except Exception as e:
            res["pose"]["pipe." + n] = repr(e)
    res["pose"]["now"] = time.time()
except Exception:
    res["errors"]["pose"] = traceback.format_exc()

try:
    import rebocap_py
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    P = w.ptr
    trials = [
        ("rebocap_get_pos_and_q", [P]),
        ("rebocap_get_pos_and_q", []),
        ("rebocap_get_pos_and_q", [P, 0]),
        ("rebocap_get_current_frame", [P]),
        ("rebocap_get_current_frame", []),
        ("rebocap_update_setting", []),
        ("rebocap_update_mocap_params", [P]),
    ]
    for fn, args in trials:
        key = "%s(%s)" % (fn, ",".join(type(a).__name__ if not isinstance(a, int) else "int" for a in args))
        try:
            f = getattr(rebocap_py, fn)
            r = f(*args)
            res["probe"][key] = summ(r)
        except Exception as e:
            res["probe"][key] = "EXC " + repr(e)[:300]
except Exception:
    res["errors"]["probe"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
