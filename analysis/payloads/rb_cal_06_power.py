# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Capture tracker shutdown/restart/power host-message encodings (no USB traffic).
import gc, json, os, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_06.json")
res = {"direct": {}, "calls": {}, "errors": {}}


def hexof(b):
    try:
        return bytes(b).hex()
    except Exception:
        return repr(b)


try:
    import drive.Msg as M

    def enc(label, fn, *a, **kw):
        try:
            m = fn(*a, **kw)
            res["direct"][label] = {"enc": hexof(m.encode()), "vars": {k: repr(v)[:200] for k, v in vars(m).items()}}
        except Exception as e:
            res["direct"][label] = "ERR %r" % (e,)

    # MsgSyncShutDown(node_id, msg_id, restart, target_node_id, cmd, shutdown_sec, pkg_type)
    for node_id in (0xC8, 3):
        for restart in (False, True, 0, 1, 2):
            for sec in (0, 1, 5, 30, 60):
                for pkg in (1, 7):
                    enc("shutdown_n%r_r%r_s%r_p%r" % (node_id, restart, sec, pkg), M.MsgSyncShutDown, node_id, 0x8001, restart, 3, 7, sec, pkg)
    # MsgSyncRFPower(node_id, target_node_id, msg_id, rf_power_value, pkg_type, cmd)
    for pwr in (0, 1, 2, 3, 4, 8, 16):
        enc("rfpower_%r" % pwr, M.MsgSyncRFPower, 0xC8, 3, 0x8001, pwr, 1, 9)
except Exception:
    res["errors"]["direct"] = traceback.format_exc()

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

    try:
        cls = type(ru)
        for name, fn in (("send_msg_list", lambda self, *a, **k: fake_send_msg_list(*a, **k)),
                         ("broad_cast_msg_list", lambda self, *a, **k: fake_broadcast(*a, **k)),
                         ("send_one_frame", lambda self, *a, **k: fake_send_one_frame(*a, **k))):
            setattr(cls, name, fn)
    except Exception as e:
        res["errors"]["patchcls"] = repr(e)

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

    attempt("send_shutdown_0_false", ru.send_shutdown, [0], False)
    attempt("send_shutdown_0_true", ru.send_shutdown, [0], True)
    attempt("send_shutdown_03_false", ru.send_shutdown, [0, 3], False)
    attempt("send_shutdown_037", ru.send_shutdown, [0, 3, 7], False)
    attempt("send_shutdown_all", ru.send_shutdown, [0, 1, 2, 3, 4, 7], False)
    attempt("send_restart_0", ru.send_restart, [0])
    attempt("send_restart_037", ru.send_restart, [0, 3, 7])
    attempt("send_host_shutdown", ru.send_host_shutdown)
    attempt("send_host_restart", ru.send_host_restart)
    attempt("send_update_rf_power_0", ru.send_update_rf_power, 0, [0])
    attempt("send_update_rf_power_100", ru.send_update_rf_power, 100, [0])
    attempt("send_update_rf_power_neg", ru.send_update_rf_power, -10, [0])
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
