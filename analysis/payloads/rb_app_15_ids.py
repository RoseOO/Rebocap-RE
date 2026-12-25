# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Dump object ids to correlate with Frida hooks; also snapshot pose pipeline state.
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_15.json")
res = {"ids": {}, "pose": {}, "errors": {}}

try:
    import manager.poseManager as pm
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    for label, fn in (("w.callback", lambda: w.callback), ("w.callback.im_func", lambda: w.callback.im_func),
                      ("w.euler_callback", lambda: w.euler_callback), ("w.usb_callback", lambda: w.usb_callback),
                      ("w.frame_process", lambda: w.frame_process),
                      ("p.rotation_update", lambda: p.rotation_update),
                      ("p.rotation_update.im_func", lambda: p.rotation_update.im_func),
                      ("p", lambda: p), ("w", lambda: w), ("p.pose_driver", lambda: p.pose_driver),
                      ("p.read_util", lambda: p.read_util), ("w.update_rotation_func_callback", lambda: w.update_rotation_func_callback)):
        try:
            v = fn()
            res["ids"][label] = hex(id(v))
            res["ids"][label + ".type"] = type(v).__name__
            res["ids"][label + ".repr"] = repr(v)[:200]
        except Exception as e:
            res["ids"][label] = "ERR %r" % (e,)
    pd = p.pose_driver
    for n in ("last_pose", "last_real_pose", "current_frame_num", "last_angle_diff", "leg_angle"):
        v = getattr(pd, n, None)
        res["pose"][n] = ("ndarray %s %s" % (v.shape, np.array2string(v.reshape(-1)[:12], precision=4))) if isinstance(v, np.ndarray) else repr(v)[:200]
    rp = p.rebo_3d_pipe
    for n in ("connected", "got_ucs", "last_update_ts", "hmd_status_running", "msg_q"):
        res["pose"]["pipe." + n] = repr(getattr(rp, n, None))[:200]
    res["pose"]["now"] = time.time()
    res["pose"]["w.cb"] = repr(w.update_rotation_func_callback)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
