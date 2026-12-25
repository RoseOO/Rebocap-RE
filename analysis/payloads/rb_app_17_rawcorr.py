# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Sample histories repeatedly with timestamps for correlation with rb_rawhook raw 0x18 frames.
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_17.json")
res = {"samples": [], "errors": {}}
try:
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    nodes = [0, 7, 1]
    types = ["Quat", "OriginACC", "OriginMag", "OriginGyro", "Acc", "Mag", "Gyro", "EarthAcc"]
    t_end = time.time() + 2.5
    while time.time() < t_end:
        t = time.time()
        ent = {"t": t}
        for node in nodes:
            for ht in types:
                try:
                    arr = np.asarray(w.get_hist(node, getattr(rw.HistType, ht), 2), dtype=np.float32)
                    ent["n%d_%s" % (node, ht)] = arr.tolist()
                except Exception as e:
                    ent["n%d_%s" % (node, ht)] = "ERR"
        res["samples"].append(ent)
        time.sleep(0.04)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f)
