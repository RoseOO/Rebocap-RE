# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Encode sample calibration messages with drive.Msg classes to document wire layout.
import json, os, sys, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_28.json")
res = {"trials": {}, "errors": {}}
try:
    import drive.Msg as M
    trials = []
    # MsgSyncData(pkg_type, cmd, node_id, target_node_id, msg_id, float_3, merge_mode, scale, mag_reject_value)
    for pkg in (0x27, 0x21, 0x31, 1, 0):
        trials.append(("MsgSyncData", (pkg, 1, 0, 0xC8, 7, (0.1, 0.2, 0.3), 4, 2.0, 39)))
    for pkg in (0x27, 0x21, 0x31):
        trials.append(("MsgSyncOrientation", (0, 7, 1.0, 2.0, 0xC8, pkg)))
        trials.append(("MsgSyncAHRSMode", (0, 0xC8, 7, False, pkg, 5)))
    for name, args in trials:
        cls = getattr(M, name)
        try:
            obj = cls(*args)
            enc = obj.encode()
            res["trials"]["%s%r" % (name, args)] = {"obj_vars": {k: repr(v)[:120] for k, v in vars(obj).items()}, "enc_type": type(enc).__name__,
                                                    "enc_len": len(enc) if hasattr(enc, "__len__") else None,
                                                    "enc_hex": bytes(enc).hex() if hasattr(enc, "__len__") else repr(enc)[:200]}
        except Exception as e:
            res["trials"]["%s%r" % (name, args)] = "ERR %r" % (e,)
    # MsgSyncDataTrans(pkg_type, cmd, node_id, target_node_id, msg_id, trans_data)
    for pkg in (0x27, 0x21):
        try:
            obj = M.MsgSyncDataTrans(pkg, 6, 0, 0xC8, 8, [[1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]])
            enc = obj.encode()
            res["trials"]["MsgSyncDataTrans pkg=%r" % pkg] = {"obj_vars": {k: repr(v)[:160] for k, v in vars(obj).items()}, "enc_len": len(enc), "enc_hex": bytes(enc).hex()}
        except Exception as e:
            res["trials"]["MsgSyncDataTrans pkg=%r" % pkg] = "ERR %r" % (e,)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
