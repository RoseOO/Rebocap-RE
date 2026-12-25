# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Capture ReadUtil.send_shutdown / send_restart frames (monkeypatched transport).
import gc, json, os, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_07.json")
res = {"calls": {}, "errors": {}}


def hexof(b):
    try:
        return bytes(b).hex()
    except Exception:
        return repr(b)


try:
    import importlib
    pm = importlib.import_module("manager.poseManager")
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    ru = p.read_util
    captured = []

    def rec(kind, msgs):
        lst = []
        for m in msgs:
            d = {"cls": type(m).__name__, "vars": {k: repr(v)[:200] for k, v in vars(m).items()}}
            try:
                d["enc"] = hexof(m.encode())
            except Exception as e:
                d["enc_err"] = repr(e)
            lst.append(d)
        captured.append({"kind": kind, "msgs": lst})

    def fake_send_msg_list(msgs, *a, **kw):
        rec("send_msg_list", msgs)
        return ([], [])

    def fake_broadcast(msgs, *a, **kw):
        rec("broad_cast_msg_list", msgs)
        return [], True

    def fake_send_one_frame(data, *a, **kw):
        captured.append({"kind": "send_one_frame", "data": hexof(data)})
        return 0

    cls = type(ru)
    for name, fn in (("send_msg_list", lambda self, *a, **k: fake_send_msg_list(*a, **k)),
                     ("broad_cast_msg_list", lambda self, *a, **k: fake_broadcast(*a, **k)),
                     ("send_one_frame", lambda self, *a, **k: fake_send_one_frame(*a, **k))):
        try:
            setattr(cls, name, fn)
        except Exception as e:
            res["errors"]["patchcls:" + name] = repr(e)

    def attempt(label, fn, *a, **kw):
        before = len(captured)
        entry = {}
        try:
            r = fn(*a, **kw)
            entry["ret"] = repr(r)[:200]
        except Exception:
            entry["err"] = traceback.format_exc().splitlines()[-2:]
        entry["captured"] = captured[before:]
        res["calls"][label] = entry

    attempt("shutdown_0", ru.send_shutdown, [0])
    attempt("shutdown_03", ru.send_shutdown, [0, 3])
    attempt("shutdown_none", ru.send_shutdown, None)
    attempt("shutdown_all", ru.send_shutdown, [0, 1, 2, 3, 4, 7])
    attempt("restart_03", ru.send_restart, [0, 3])
    # rf power valid values
    for v in (1, 10, 20, 28, 50, 60, 80, 90):
        attempt("rfpower_%r" % v, ru.send_update_rf_power, v, [0])
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
