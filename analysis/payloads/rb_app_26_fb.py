# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Enumerate rebocap_fb FlatBuffer table accessors (native<->Python schema).
import json, os, sys, types, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_26.json")
res = {"fb": {}, "errors": {}}
try:
    for modname, clsname in (("rebocap_fb.States", "States"), ("rebocap_fb.State", "State"), ("rebocap_fb.FrameData", "FrameData"),
                             ("rebocap_fb.SensorData", "SensorData"), ("rebocap_fb.CalibrationData", "CalibrationData"),
                             ("rebocap_fb.SlowUpdateMsg", "SlowUpdateMsg"), ("rebocap_fb.EulerMsg", "EulerMsg"),
                             ("rebocap_fb.QuaternionF", "QuaternionF"), ("rebocap_fb.Martix3F", "Martix3F"),
                             ("rebocap_fb.Vec3F", "Vec3F"), ("rebocap_fb.Vec3U8", "Vec3U8"), ("rebocap_fb.Vec4U8", "Vec4U8"),
                             ("rebocap_fb.Vec16U8", "Vec16U8")):
        m = importlib.import_module(modname)
        cls = getattr(m, clsname)
        names = [n for n in dir(cls) if not n.startswith("_")]
        res["fb"][clsname] = {"methods": names}
except Exception:
    res["errors"]["fb"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
