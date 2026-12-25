# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Third capture: _rf_cmd_crc16 behaviour, MsgSyncData CRC applicability per cmd,
# and MsgSyncDataTrans packed encoding experiments.
import json, os, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_03.json")
res = {"crc": {}, "data_cmds": {}, "trans": {}, "errors": {}}


def hexof(b):
    try:
        return bytes(b).hex()
    except Exception:
        return repr(b)


try:
    import drive.Msg as M
    fn = getattr(M, "_rf_cmd_crc16", None)
    res["crc"]["type"] = repr(type(fn))
    try:
        res["crc"]["varnames"] = list(fn.__code__.co_varnames)
        res["crc"]["argcount"] = fn.__code__.co_argcount
    except Exception as e:
        res["crc"]["varnames_err"] = repr(e)
    tests = [b"", b"\x00", b"\x01", b"\x00\x00", b"\x01\x00", b"\xff", b"\x00" * 10, b"\x01" * 10,
             bytes(range(10)), bytes(range(30)), bytes.fromhex("5100c80301800000000000000000000000000000000004000000803f0000")]
    for t in tests:
        try:
            r = fn(t)
            res["crc"]["call:" + t.hex()] = {"type": type(r).__name__, "repr": repr(r)[:200]}
        except Exception as e:
            res["crc"]["call:" + t.hex()] = "ERR %r" % (e,)
    # maybe it takes more args; try common signatures via inspect
    import inspect
    try:
        res["crc"]["sig"] = str(inspect.signature(fn))
    except Exception as e:
        res["crc"]["sig_err"] = repr(e)
except Exception:
    res["errors"]["crc"] = traceback.format_exc()

try:
    import drive.Msg as M
    for cmd in range(0, 13):
        try:
            m = M.MsgSyncData(1, cmd, 0xC8, 3, 0x8001, (0.0, 0.0, 0.0), 4, 1.0, 0)
            b = bytes(m.encode())
            res["data_cmds"]["cmd%d" % cmd] = b.hex()
        except Exception as e:
            res["data_cmds"]["cmd%d" % cmd] = "ERR %r" % (e,)
    # trans experiments: identity and basis matrices, and varying scale
    def enc_trans(label, mat, cmd=6, pkg=1):
        try:
            m = M.MsgSyncDataTrans(pkg, cmd, 0xC8, 3, 0x8001, np.array(mat, dtype=np.float32))
            b = bytes(m.encode())
            res["trans"][label] = {"enc": b.hex(), "vars": {k: repr(v)[:260] for k, v in vars(m).items()}}
        except Exception as e:
            res["trans"][label] = "ERR %r" % (e,)
    I = np.eye(3, dtype=np.float32)
    Z = np.zeros((3, 3), dtype=np.float32)
    # trans_data is flattened 12 floats: pos 3x3 then neg diag 3
    enc_trans("identity", list(np.eye(3).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("zero_pos", list(np.zeros((3, 3)).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("zero_all", list(np.zeros((3, 3)).reshape(-1)) + [0.0, 0.0, 0.0])
    enc_trans("diag2", list(np.diag([2.0, 2.0, 2.0]).reshape(-1)) + [2.0, 2.0, 2.0])
    enc_trans("diag_half", list(np.diag([0.5, 0.5, 0.5]).reshape(-1)) + [0.5, 0.5, 0.5])
    enc_trans("diag_neg", list(np.diag([-1.0, 1.0, 1.0]).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("one_off", list(np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("row0", list(np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]], dtype=np.float32).reshape(-1)) + [0.0, 0.0, 0.0])
    enc_trans("cross1", list(np.array([[1.0, 0.125, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("cross2", list(np.array([[1.0, 0.0, 0.0], [0.125, 1.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("cross3", list(np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.125, 0.0, 1.0]], dtype=np.float32).reshape(-1)) + [1.0, 1.0, 1.0])
    enc_trans("neg_not_diag", list(np.eye(3).reshape(-1)) + [0.9, 0.8, 0.7])
    enc_trans("cmd7", list(np.eye(3).reshape(-1)) + [1.0, 1.0, 1.0], cmd=7)
    enc_trans("cmd8", list(np.eye(3).reshape(-1)) + [1.0, 1.0, 1.0], cmd=8)
    enc_trans("pkg33", list(np.eye(3).reshape(-1)) + [1.0, 1.0, 1.0], pkg=33)
    enc_trans("pkg0", list(np.eye(3).reshape(-1)) + [1.0, 1.0, 1.0], pkg=0)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
