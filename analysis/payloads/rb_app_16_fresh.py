# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Check whether tracker histories are advancing; sample Quat/Acc now vs later; wrap native funcs for 5 s.
import gc, json, os, sys, time, threading, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_16.json")
res = {"errors": {}, "snap": {}}

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]

    def snap(tag):
        s = {}
        for node in (0, 7):
            for ht in ("Quat", "Acc", "Gyro", "Mag", "OriginGyro"):
                try:
                    arr = w.get_hist(node, getattr(rw.HistType, ht), 4)
                    s["%s_n%d_%s" % (tag, node, ht)] = np.array2string(np.asarray(arr).reshape(-1)[:16], precision=5)
                except Exception as e:
                    s["%s_n%d_%s" % (tag, node, ht)] = "ERR %r" % (e,)
        try:
            m = w.get_slow_update_msg(0, 8)
            s[tag + "_slow0"] = {"acc": np.array2string(m.acc_avg, precision=5), "mag": np.array2string(m.mag_avg, precision=5),
                                 "mag_scale": m.mag_scale, "mag_norm": m.mag_norm_avg, "battery": m.battery_voltage,
                                 "ts": m.update_ts, "q": getattr(m, "node_quality", None)}
        except Exception as e:
            s[tag + "_slow0"] = "ERR %r" % (e,)
        try:
            s[tag + "_last_pose"] = repr(p.pose_driver.last_pose)[:200]
            s[tag + "_frame"] = repr(p.pose_driver.current_frame_num)
        except Exception:
            pass
        return s

    ns = {}
    exec("import numpy as np", ns)
    res["snap"].update(snap("t0"))
    time.sleep(0.35)
    res["snap"].update(snap("t1"))
    time.sleep(0.35)
    res["snap"].update(snap("t2"))

    # wrap native module functions for 5 s to catch occasional calls
    import rebocap_py
    counts = {}
    names = ["rebocap_get_pos_and_q", "rebocap_get_state", "rebocap_get_hist", "rebocap_get_slow_update_msg",
             "rebocap_update_setting", "rebocap_get_alive_nodes", "rebocap_get_skeleton_from_ws", "rebocap_get_current_frame",
             "rebocap_copy_hmd_history", "rebocap_get_hmd_position_and_angle", "rebocap_update_pc_offset"]
    saved = {}

    def wrap(nm, orig):
        def f(*a, **k):
            counts[nm] = counts.get(nm, 0) + 1
            return orig(*a, **k)
        return f

    for n in names:
        try:
            orig = getattr(rebocap_py, n)
            saved[n] = orig
            setattr(rebocap_py, n, wrap(n, orig))
        except Exception:
            pass
    time.sleep(5.0)
    for n, orig in saved.items():
        try:
            setattr(rebocap_py, n, orig)
        except Exception:
            pass
    res["native_counts_5s"] = counts
    res["snap"].update(snap("t3"))
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
