# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Capture the calibration cache record schema (read-only): PoseManager._capture_calibration_record().
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_27.json")
res = {"errors": {}}


def summ(v, depth=0):
    if depth > 3:
        return "<%s>" % type(v).__name__
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, (bytes, bytearray)):
        return {"bytes": len(v), "hex": bytes(v)[:96].hex()}
    if isinstance(v, np.ndarray):
        return {"ndarray": list(v.shape), "dtype": str(v.dtype), "vals": np.array2string(v.reshape(-1)[:16], precision=5)}
    if isinstance(v, dict):
        return {str(k): summ(x, depth + 1) for k, x in list(v.items())[:40]}
    if isinstance(v, (list, tuple)):
        return [summ(x, depth + 1) for x in list(v)[:20]]
    return "<%s> %s" % (type(v).__module__ + "." + type(v).__name__, repr(v)[:200])


try:
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    rec = p._capture_calibration_record()
    res["record_type"] = type(rec).__name__
    res["record"] = summ(rec, 0)
    if isinstance(rec, dict):
        res["record_keys"] = list(rec.keys())
except Exception:
    res["errors"]["capture"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
