# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Sample HistType.Quat for all alive nodes a few times.
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_22.json")
res = {"samples": [], "errors": {}}
try:
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    alive = list(w.get_alive_nodes())
    res["alive"] = alive
    for i in range(4):
        ent = {"t": time.time(), "quats": {}, "acc": {}, "mag": {}}
        for node in alive:
            ent["quats"][str(node)] = np.asarray(w.get_hist(node, rw.HistType.Quat, 1), dtype=np.float32).reshape(-1).tolist()
            ent["acc"][str(node)] = np.asarray(w.get_hist(node, rw.HistType.Acc, 1), dtype=np.float32).reshape(-1).tolist()
            ent["mag"][str(node)] = np.asarray(w.get_hist(node, rw.HistType.Mag, 1), dtype=np.float32).reshape(-1).tolist()
        res["samples"].append(ent)
        time.sleep(0.1)
except Exception:
    res["errors"]["main"] = traceback.format_exc()
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f)
