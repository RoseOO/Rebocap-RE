# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Fifth capture: anti-magnetic / AHRS writes, orientation message semantics,
# calibration/UI method varnames, cal_util introspection. No USB traffic.
import gc, json, os, sys, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_05.json")
res = {"direct": {}, "calls": {}, "meta": {}, "errors": {}}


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

    # orientation: distinct values to learn parameter->byte mapping
    for mag, acc in ((7.0, 3.0), (0.25, 0.75)):
        enc("orient_mag%r_acc%r" % (mag, acc), M.MsgSyncOrientation, 3, 0x8001, mag, acc, 0xC8, 7)
    # AHRS mode values
    for v in (False, True, 0, 1, 10):
        enc("ahrs_%r" % v, M.MsgSyncAHRSMode, 3, 0xC8, 0x8001, v, 1, 10)
    # mag reject via MsgSyncData cmd 5 distinct merge/scale/reject combos
    for merge in (0, 4):
        enc("sync_merge%d_rej%d" % (merge, 12), M.MsgSyncData, 1, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), merge, 1.0, 12)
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

    for val in (0, 1, 5, 10, 12, 20, 25, 30, 35, 38, 39, 40, 41, 50, 100, 255):
        attempt("mag_reject_%r" % val, ru.send_update_mag_reject, val, [0])
    # try float / numpy / dict variants
    attempt("mag_reject_float", ru.send_update_mag_reject, 12.0, [0])
    attempt("mag_reject_np", ru.send_update_mag_reject, np.int32(12), [0])
    attempt("mag_reject_two", ru.send_update_mag_reject, 12, [0, 3])
    for b in (False, True, 0, 1, 10):
        attempt("legacy_ahrs_%r" % b, ru.send_update_use_legacy_ahrs, b, [0])
    # reset orientation pairs
    for pair in ((1.0, 2.0), (7.0, 3.0)):
        attempt("reset_orient_%r" % (pair,), ru.send_reset_orientation, {0: pair}, None)

    # meta: calibration-related method varnames on UiManager / PoseManager / ReadUtil / cal_util
    def varnames_of(obj, filt):
        out = {}
        for n in dir(obj):
            if n.startswith("__") or not any(k in n.lower() for k in filt):
                continue
            try:
                raw = getattr(obj, n)
            except Exception:
                continue
            if not callable(raw):
                continue
            for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                if cand is None:
                    continue
                try:
                    out[n] = list(cand.__code__.co_varnames)
                    break
                except Exception:
                    pass
        return out

    filt = ("calib", "stable", "reset", "orient", "mag", "gyro", "acc", "anti", "ahrs", "merge", "ahrs", "ellipsoid", "reject", "legacy", "clean")
    try:
        import manager.ui_manager as um
        ui_cls = getattr(um, "UiManager", None)
        if ui_cls is None:
            objs = [o for o in gc.get_objects() if type(o).__name__ == "UiManager"]
            ui_cls = type(objs[0]) if objs else None
        if ui_cls is not None:
            res["meta"]["UiManager"] = varnames_of(ui_cls, filt)
    except Exception:
        res["errors"]["ui"] = traceback.format_exc()
    try:
        res["meta"]["PoseManager"] = varnames_of(type(p), filt)
    except Exception:
        res["errors"]["pm"] = traceback.format_exc()
    try:
        res["meta"]["ReadUtil"] = varnames_of(type(ru), ("send_", "calib", "reset", "mag", "gyro", "acc", "ahrs", "node"))
    except Exception:
        res["errors"]["ru"] = traceback.format_exc()
    try:
        import drive.cal_util as cu
        res["meta"]["cal_util"] = varnames_of(cu, ("",))
    except Exception:
        res["errors"]["cu"] = traceback.format_exc()
    # current config anti-mag-related values
    try:
        import drive.PoseDriveTemp as pdt
        d = pdt.setting.toDict()
        pick = {}
        for g, vals in d.items():
            if isinstance(vals, dict):
                for k, v in vals.items():
                    if any(s in k.lower() for s in ("mag", "anti", "ahrs", "magnet", "strict")):
                        pick[g + "." + k] = repr(v)[:120]
        res["meta"]["config"] = pick
    except Exception:
        res["errors"]["cfg"] = traceback.format_exc()
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
