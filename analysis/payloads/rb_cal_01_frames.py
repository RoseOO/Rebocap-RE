# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Capture the exact 32-byte bodies of calibration-related host->dongle messages
# WITHOUT writing anything to USB: ReadUtil's senders are called with the real
# current calibration values, and the low-level send functions are monkeypatched
# to record the message objects instead of transmitting them.
import gc, json, os, sys, time, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_01.json")
res = {"direct": {}, "calls": {}, "errors": {}}


def hexof(b):
    try:
        return bytes(b).hex()
    except Exception:
        return repr(b)


def encode_msg(m):
    d = {"cls": type(m).__name__, "vars": {k: repr(v)[:200] for k, v in vars(m).items()}}
    try:
        d["enc"] = hexof(m.encode())
    except Exception as e:
        d["enc_err"] = repr(e)
    return d


# ---- 1. direct encoding experiments with drive.Msg classes ----
try:
    import drive.Msg as M
    trials = []
    # RGB variants
    for args in ((0, 0xC8, 7, 10, 20, 30, 0x41, 4), (0xC8, 3, 7, 10, 20, 30, 0x31, 4),
                 (3, 0xC8, 7, 10, 20, 30, 0x41, 4)):
        trials.append(("MsgSyncRGB", args))
    # DataTrans with different cmds / pkgs
    for cmd in (6, 7, 8, 1, 2, 3, 5):
        for pkg in (0x21, 0x31, 0x41, 0x27):
            trials.append(("MsgSyncDataTrans", (pkg, cmd, 0, 0xC8, 9, [[1.0, 0.01, 0.02], [0.03, 1.0, 0.04], [0.05, 0.06, 1.0]])))
    for name, args in trials:
        try:
            m = getattr(M, name)(*args)
            res["direct"]["%s%r" % (name, args)] = encode_msg(m)
        except Exception as e:
            res["direct"]["%s%r" % (name, args)] = "ERR %r" % (e,)
    for meth in ("get_float_3_cmds", "get_trans_cmds"):
        try:
            res["direct"]["MsgSyncDataCmd." + meth] = repr(getattr(M.MsgSyncDataCmd, meth)())
        except Exception as e:
            res["direct"]["MsgSyncDataCmd." + meth] = "ERR %r" % (e,)
except Exception:
    res["errors"]["direct"] = traceback.format_exc()

# ---- 2. call ReadUtil high-level senders with monkeypatched transport ----
try:
    import importlib
    pm = importlib.import_module("manager.poseManager")
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    ru = p.read_util
    captured = []

    def rec(kind, msgs):
        try:
            lst = []
            for m in msgs:
                lst.append(encode_msg(m))
            captured.append({"kind": kind, "msgs": lst})
        except Exception as e:
            captured.append({"kind": kind, "err": repr(e), "raw": repr(msgs)[:300]})

    def fake_send_msg_list(msgs, cancel_event=None, must_ack=True, **kw):
        rec("send_msg_list", msgs)
        return True

    def fake_broadcast(msgs, alive_nodes=None, check_reboot=True, *a, **kw):
        rec("broad_cast_msg_list", msgs)
        return [], (True, [])

    def fake_send_one_frame(data, *a, **kw):
        captured.append({"kind": "send_one_frame", "data": hexof(data)})
        return True

    for name in ("send_msg_list", "broad_cast_msg_list", "send_one_frame"):
        try:
            setattr(ru, name, {"send_msg_list": fake_send_msg_list, "broad_cast_msg_list": fake_broadcast,
                               "send_one_frame": fake_send_one_frame}[name])
        except Exception as e:
            res["errors"]["patch:" + name] = repr(e)
    # also patch at class level in case Nuitka methods bypass instance dict
    try:
        cls = type(ru)
        for name, fn in (("send_msg_list", lambda self, *a, **k: fake_send_msg_list(*a, **k)),
                         ("broad_cast_msg_list", lambda self, *a, **k: fake_broadcast(*a, **k)),
                         ("send_one_frame", lambda self, *a, **k: fake_send_one_frame(*a, **k))):
            try:
                setattr(cls, name, fn)
            except Exception as e:
                res["errors"]["patchcls:" + name] = repr(e)
    except Exception:
        pass

    # get current calibration data per alive node
    w = p.worker if hasattr(p, "worker") else None
    cal = {}
    try:
        from drive.pri_driver import ReadUtil as _RU  # noqa
    except Exception:
        pass
    try:
        for node in (0, 1, 2, 3, 4, 7):
            try:
                st = w.get_state(node)
                # st is TrackerState; calibration may be an attribute or tuple
                c = getattr(st, "calibration", None) or getattr(st, "calibrationData", None)
                cal[node] = c
            except Exception:
                pass
    except Exception:
        pass
    res["cal_types"] = {str(k): type(v).__name__ for k, v in cal.items()}
    res["pm_worker_attrs"] = [a for a in dir(p) if "work" in a.lower() or "read" in a.lower() or "driver" in a.lower()]

    def attempt(label, fn, *a, **kw):
        before = len(captured)
        entry = {}
        try:
            r = fn(*a, **kw)
            entry["ret"] = repr(r)[:300]
        except Exception:
            entry["err"] = traceback.format_exc().splitlines()[-3:]
        entry["captured"] = captured[before:]
        res["calls"][label] = entry

    attempt("send_update_rgb", ru.send_update_rgb, 10, 20, 30, [0, 3])
    attempt("send_update_mag_reject(45)", ru.send_update_mag_reject, 45, [0])
    attempt("send_update_use_legacy_ahrs(True)", ru.send_update_use_legacy_ahrs, True, [0])
    try:
        attempt("change_ahrs_to_9ahrs_new", ru.change_ahrs_to_9ahrs_new, [0], None)
        attempt("change_ahrs_to_9axis", ru.change_ahrs_to_9axis, [0], None)
        attempt("change_ahrs_to_gyro_acc_only_new", ru.change_ahrs_to_gyro_acc_only_new, [0], None)
        attempt("change_ahrs_to_gyro_acc_only", ru.change_ahrs_to_gyro_acc_only, [0], None)
        attempt("change_ahrs_to_gyro_only", ru.change_ahrs_to_gyro_only, [0], None)
    except Exception:
        res["errors"]["ahrs"] = traceback.format_exc()
    # reset orientation: try shape guesses
    for guess in ({0: (1.0, 2.0)}, {0: [1.0, 2.0]}, {0: {"mag_norm": 1.0, "acc_norm": 2.0}},
                  [(0, 1.0, 2.0)], {0: (2.0, 1.0)}):
        attempt("send_reset_orientation%r" % (guess,), ru.send_reset_orientation, guess, None)
    # sensor calibration senders: try dict-of-vectors and dict-of-pairs using real cal
    off = {0: (42.45053, 14.04753, -24.11387), 1: (1.0, 2.0, 3.0)}
    attempt("send_acc_offsets(dict)", ru.send_acc_offsets, off)
    attempt("send_gyro_offsets(dict)", ru.send_gyro_offsets, off)
    attempt("send_mag_offsets(dict,scalar)", ru.send_mag_offsets, off, 2.0)
    attempt("send_mag_offsets(dict,dict)", ru.send_mag_offsets, off, {0: 2.0, 1: 2.0})
    trans = {0: ([[1.0, 0.01, 0.02], [0.03, 1.0, 0.04], [0.05, 0.06, 1.0]], [[1.1, 0.01, 0.02], [0.03, 1.1, 0.04], [0.05, 0.06, 1.1]])}
    for nm in ("send_acc_trans", "send_gyro_trans", "send_mag_trans"):
        attempt(nm + "(dict tuple)", getattr(ru, nm), trans)
        attempt(nm + "(dict flat)", getattr(ru, nm), {0: [[1.0, 0.01, 0.02], [0.03, 1.0, 0.04], [0.05, 0.06, 1.0]]})
    # low-level helpers
    attempt("send_sync_float3", ru.send_sync_float3, {0: (0.1, 0.2, 0.3)}, 0x21, 2.0, 39)
    attempt("send_trans", ru.send_trans, trans, 6)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
