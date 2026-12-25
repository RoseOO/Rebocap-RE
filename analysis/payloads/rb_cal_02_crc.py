# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Second calibration capture: systematic MsgSyncData variations (for checksum analysis),
# MsgSyncDataTrans with numpy input, and ReadUtil senders with numpy data.
import gc, json, os, sys, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_02.json")
res = {"direct": {}, "calls": {}, "errors": {}, "msg_module": {}}


def hexof(b):
    try:
        return bytes(b).hex()
    except Exception:
        return repr(b)


try:
    import drive.Msg as M
    res["msg_module"]["names"] = [n for n in dir(M) if not n.startswith("__")]
    res["msg_module"]["classes"] = [n for n in dir(M) if isinstance(getattr(M, n), type)]

    def enc(label, fn, *a, **kw):
        try:
            m = fn(*a, **kw)
            res["direct"][label] = {"enc": hexof(m.encode()), "vars": {k: repr(v)[:160] for k, v in vars(m).items()}}
        except Exception as e:
            res["direct"][label] = "ERR %r" % (e,)

    base = (1, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), 4, 1.0, 0)
    enc("base", M.MsgSyncData, *base)
    for tgt in (0, 1, 7):
        enc("tgt%d" % tgt, M.MsgSyncData, 1, 5, 0xC8, tgt, 0x8001, (0.0, 0.0, 0.0), 4, 1.0, 0)
    for mid in (0x8001, 0x8002, 0x8003, 0x8000, 0x0001, 0x0101):
        enc("mid%04x" % mid, M.MsgSyncData, 1, 5, 0xC8, 3, mid, (0.0, 0.0, 0.0), 4, 1.0, 0)
    for mm in (0, 1, 2, 3, 4):
        enc("merge%d" % mm, M.MsgSyncData, 1, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), mm, 1.0, 0)
    for sc in (0.0, 1.0, 2.0, 0.5):
        enc("scale%r" % sc, M.MsgSyncData, 1, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), 4, sc, 0)
    for rej in (0, 1, 39, 45, 255):
        enc("rej%d" % rej, M.MsgSyncData, 1, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), 4, 1.0, rej)
    for f3 in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0), (0.1, 0.2, 0.3)):
        enc("f3%r" % (f3,), M.MsgSyncData, 1, 5, 0xC8, 3, 0x8001, f3, 4, 1.0, 0)
    for cmd in (1, 2, 3, 4, 5):
        enc("cmd%d" % cmd, M.MsgSyncData, 1, cmd, 0xC8, 3, 0x8001, (0.1, 0.2, 0.3), 4, 2.0, 39)
    for pkg in (0, 1, 0x21):
        enc("pkg%r" % pkg, M.MsgSyncData, pkg, 5, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), 4, 1.0, 0)
    # DataTrans with numpy
    mat = np.array([[1.0, 0.01, 0.02], [0.03, 1.0, 0.04], [0.05, 0.06, 1.0]], dtype=np.float32)
    for cmd in (6, 7, 8):
        enc("trans_cmd%d" % cmd, M.MsgSyncDataTrans, 1, cmd, 0xC8, 3, 0x8001, mat)
        enc("trans_cmd%d_cmd0" % cmd, M.MsgSyncDataTrans, 1, cmd, 0xC8, 3, 0x8001, np.eye(3, dtype=np.float32))
    # Orientation variations
    for pair in ((1.0, 2.0), (0.0, 0.0), (1.5, 0.5)):
        enc("orient%r" % (pair,), M.MsgSyncOrientation, 3, 0x8001, pair[0], pair[1], 0xC8, 7)
    # AHRS mode variations
    for legacy in (False, True, 0, 1, 10):
        enc("ahrs%r" % legacy, M.MsgSyncAHRSMode, 3, 0xC8, 0x8001, legacy, 1, 10)
    # RGB variations: (node_id, target_node_id, msg_id, r, g, b, pkg_type, cmd)
    enc("rgb", M.MsgSyncRGB, 0xC8, 3, 0x8001, 10, 20, 30, 1, 4)
    enc("rgb2", M.MsgSyncRGB, 3, 0xC8, 0x8001, 0, 0, 0, 1, 4)
except Exception:
    res["errors"]["direct"] = traceback.format_exc()

# ---- ReadUtil senders with numpy ----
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
            try:
                setattr(cls, name, fn)
            except Exception as e:
                res["errors"]["patchcls:" + name] = repr(e)
    except Exception:
        pass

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

    off = {0: np.array([42.45053, 14.04753, -24.11387], dtype=np.float32),
           3: np.array([1.5, 2.5, -3.5], dtype=np.float32)}
    attempt("send_acc_offsets", ru.send_acc_offsets, off)
    attempt("send_gyro_offsets", ru.send_gyro_offsets, off)
    attempt("send_mag_offsets_scalar", ru.send_mag_offsets, off, np.float32(2.0))
    attempt("send_mag_offsets_dict", ru.send_mag_offsets, off, {0: np.float32(2.0862), 3: np.float32(1.98)})
    pos = np.array([[1.0, 0.01, 0.02], [0.03, 1.0, 0.04], [0.05, 0.06, 1.0]], dtype=np.float32)
    neg = np.array([[1.1, 0.01, 0.02], [0.03, 1.1, 0.04], [0.05, 0.06, 1.1]], dtype=np.float32)
    for nm in ("send_acc_trans", "send_gyro_trans", "send_mag_trans"):
        attempt(nm + "_tuple", getattr(ru, nm), {3: (pos, neg)})
        attempt(nm + "_sep", getattr(ru, nm), {3: (pos, neg)})
    attempt("send_reset_orientation", ru.send_reset_orientation, {3: (2.0, 1.0)}, None)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
