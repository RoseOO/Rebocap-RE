# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Fourth capture: probe _rf_cmd_crc16 with systematic inputs; probe MsgSyncDataTrans
# scalar mapping with value sweeps per field position.
import json, os, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_cal_04.json")
res = {"crc": {}, "trans": {}, "errors": {}}

try:
    import drive.Msg as M
    fn = M._rf_cmd_crc16
    # minimum length probing
    for n in (0, 1, 2, 4, 8, 16, 20, 24, 28, 29, 30, 31, 32, 33, 34, 36):
        try:
            r = fn(bytes(n))
            res["crc"]["zeros_len%d" % n] = [r, repr(r)]
        except Exception as e:
            res["crc"]["zeros_len%d" % n] = "ERR %r" % (e,)
    # single-bit probes on 32-byte and 30-byte arrays (linearity test)
    for n in (30, 32, 34, 36):
        base = bytes(n)
        r0 = fn(base)
        probes = []
        for pos in range(min(n, 32)):
            b = bytearray(base); b[pos] = 1
            probes.append((pos, fn(bytes(b))))
        res["crc"]["single1_len%d" % n] = {"base": r0, "probes": probes}
    # chip_id_format flag
    for flag in (False, True):
        res["crc"]["flag%r_zero32" % flag] = fn(bytes(32), flag)
        b = bytes(range(32))
        res["crc"]["flag%r_range32" % flag] = fn(b, flag)
        b2 = bytearray(32); b2[0] = 0x51; b2[2] = 0xC8; b2[3] = 3; b2[4] = 1; b2[5] = 0x80
        res["crc"]["flag%r_sample" % flag] = fn(bytes(b2), flag)
    # a couple of 32-byte random-ish probes
    res["crc"]["range32_raw"] = fn(bytes(range(1, 33)))
    res["crc"]["ff32"] = fn(bytes([255] * 32))
    res["crc"]["sample32"] = fn(bytes.fromhex("5100c80301800000000000000000000000000000000004000000803f0000c7e3"))
except Exception:
    res["errors"]["crc"] = traceback.format_exc()

try:
    import drive.Msg as M

    def enc_trans(label, vals, cmd=6):
        arr = np.array(vals, dtype=np.float32)
        try:
            m = M.MsgSyncDataTrans(1, cmd, 0xC8, 3, 0x8001, arr)
            b = bytes(m.encode())
            res["trans"][label] = b[8:].hex()
        except Exception as e:
            res["trans"][label] = "ERR %r" % (e,)

    def sweep(index, values, base=None):
        if base is None:
            base = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
        for v in values:
            arr = list(base)
            arr[index] = v
            enc_trans("i%d_v%r" % (index, v), arr)

    sweep(0, [0.0, 0.25, 0.5, 0.75, 0.9, 0.95, 0.99, 1.0, 1.01, 1.05, 1.1, 1.2, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0, -1.0, -0.5])
    sweep(1, [-1.0, -0.5, -0.25, -0.125, -0.1, -0.0625, -0.01, -0.001, 0.0, 0.001, 0.01, 0.0625, 0.1, 0.125, 0.25, 0.5, 1.0])
    sweep(2, [-0.5, -0.125, 0.0, 0.125, 0.5])
    sweep(3, [-0.125, 0.0, 0.125])
    sweep(9, [0.5, 0.8, 0.85, 0.88, 0.9, 0.95, 0.99, 1.0, 1.01, 1.1, 1.2, 1.5, 2.0, 3.0, 0.0, -1.0])
    # vary neg diag 3 values separately to check which output word each maps to
    for idx in (9, 10, 11):
        arr = [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0]
        arr[idx] = 1.5
        enc_trans("pos%d_v1.5" % idx, arr)
    # cmd variations to see if mapping depends on cmd (acc/gyro/mag)
    for cmd in (6, 7, 8):
        enc_trans("cmd%d_i0_v2" % cmd, [2.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0], cmd=cmd)
    # msg id / target variation (does trans payload depend on msg id? probably header only)
    m = M.MsgSyncDataTrans(1, 6, 0xC8, 5, 0x8002, np.array([1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0], dtype=np.float32))
    res["trans"]["hdr_tgt5_mid8002"] = bytes(m.encode()).hex()
except Exception:
    res["errors"]["trans"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
