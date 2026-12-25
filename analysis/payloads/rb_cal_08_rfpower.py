# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Find the valid range of ReadUtil.send_update_rf_power(rf_show_power, nodes).
import gc, json, os, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_08.json")
res = {"range": {}, "errors": {}}
try:
    import importlib
    pm = importlib.import_module("manager.poseManager")
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    ru = p.read_util
    captured = []

    def rec(kind, msgs):
        captured.extend(msgs)

    def fake_send_msg_list(msgs, *a, **kw):
        rec("send_msg_list", msgs)
        return ([], [])

    def fake_broadcast(msgs, *a, **kw):
        rec("broad_cast_msg_list", msgs)
        return [], True

    def fake_send_one_frame(data, *a, **kw):
        return 0

    cls = type(ru)
    setattr(cls, "send_msg_list", lambda self, *a, **k: fake_send_msg_list(*a, **k))
    setattr(cls, "broad_cast_msg_list", lambda self, *a, **k: fake_broadcast(*a, **k))
    setattr(cls, "send_one_frame", lambda self, *a, **k: fake_send_one_frame(*a, **k))
    for v in list(range(-2, 41)) + [50, 100, 255]:
        before = len(captured)
        try:
            ru.send_update_rf_power(v, [0])
            msgs = captured[before:]
            ent = {"ok": True}
            if msgs:
                try:
                    ent["wire"] = msgs[0].rf_power_value if hasattr(msgs[0], "rf_power_value") else None
                    ent["vars"] = {k: repr(x)[:80] for k, x in vars(msgs[0]).items()}
                    ent["enc"] = bytes(msgs[0].encode()).hex()
                except Exception as e:
                    ent["enc_err"] = repr(e)
            res["range"][str(v)] = ent
        except Exception:
            res["range"][str(v)] = {"ok": False, "err": traceback.format_exc().splitlines()[-1]}
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, default=str)
