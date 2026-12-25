# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Probe MsgSyncFreqNodeId / SyncChangeNodeAddr with numpy arrays and type variants.
import json, os, sys, traceback, importlib
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", "Temp"), "rb_app_38.json")
PROG = os.path.join(os.environ.get("LOCALAPPDATA", "Temp"), "rb_38_prog.txt")
res = {"trials": {}}
_pf = open(PROG, "w")
def w(s):
    _pf.write(s + "\n")
    _pf.flush()
w("start")
M = importlib.import_module("drive.Msg")
w("msg imported")


def tb_last():
    tb = traceback.format_exc().strip().splitlines()
    return " | ".join(tb[-2:])[:300]


def t(label, fn):
    w("trial " + label)
    try:
        o = fn()
    except Exception:
        res["trials"][label] = {"init_err": tb_last()}
        w("  init_err " + res["trials"][label]["init_err"])
        return None
    d = {"vars": {k: repr(v)[:160] for k, v in vars(o).items()}}
    try:
        e = o.encode()
        d["enc"] = e.hex() if isinstance(e, (bytes, bytearray)) else repr(e)[:300]
        d["enc_len"] = len(e) if isinstance(e, (bytes, bytearray)) else None
    except Exception:
        d["enc_err"] = tb_last()
    res["trials"][label] = d
    w("  -> " + repr(d)[:260])
    return o


FREQ = np.array([0, 40, 80, 0], dtype=np.uint8)
FREQ2 = np.array([10, 20, 30, 40], dtype=np.uint8)
CHIP = np.arange(16, dtype=np.uint8)
CHIPB = bytes(range(16))

# --- Freq: minimal kwargs as seen from update_freq_offset
t("Fmin", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=1, freq_offset=3, cmd=4))
t("Fmin_off0", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=1, freq_offset=0, cmd=4))
t("Fmin_off1", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=1, freq_offset=1, cmd=4))
t("Ffull", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=3, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))
t("Ffull_chipb", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=3, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=CHIPB, pkg_type=0x27))
t("Ffull_list", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=3, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=list(range(16)), pkg_type=0x27))
t("Ffull_ch0", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=0, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))
t("Ffull_targ3", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=3, msg_id=0x8001, freq_offset=0, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))
t("Ffull_targc8", lambda: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=0xC8, msg_id=0x8001, freq_offset=0, cmd=4, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))
for cmd in (0, 1, 2, 3, 4, 5):
    t("Fcmd%d" % cmd, lambda cmd=cmd: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=0, cmd=cmd, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))
for pkg in (0x27, 0x21, 0x31, 0x37, 0x33, 0x07, 0x17, 0x77):
    t("Fpkg%02x" % pkg, lambda pkg=pkg: M.MsgSyncFreqNodeId(freq=FREQ, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=0, cmd=3, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=pkg))
t("Ffreq2", lambda: M.MsgSyncFreqNodeId(freq=FREQ2, node_id=200, target_node_id=5, msg_id=0x8001, freq_offset=0, cmd=3, ch_node_id=7, target_rssi=-40, target_chip_id=CHIP, pkg_type=0x27))

# --- SyncChangeNodeAddr
for acc_name, acc in (("int", 0x12345678), ("bytes4", b"\x78\x56\x34\x12"), ("np4", np.array([0x78, 0x56, 0x34, 0x12], dtype=np.uint8)), ("np16", np.arange(16, dtype=np.uint8)), ("str", "12345678")):
    for chip_name, chip in (("np16", CHIP), ("bytes", CHIPB), ("list", list(range(16)))):
        t("A_acc%s_chip%s" % (acc_name, chip_name), lambda acc=acc, chip=chip: M.SyncChangeNodeAddr(pkg_type=0x27, cmd=3, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=acc, target_chip_id=chip))
t("A_cmd0", lambda: M.SyncChangeNodeAddr(pkg_type=0x27, cmd=0, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=CHIP))
t("A_cmd1", lambda: M.SyncChangeNodeAddr(pkg_type=0x27, cmd=1, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=CHIP))
t("A_cmd2", lambda: M.SyncChangeNodeAddr(pkg_type=0x27, cmd=2, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=CHIP))
t("A_pkg21", lambda: M.SyncChangeNodeAddr(pkg_type=0x21, cmd=3, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=CHIP))
t("A_pkg31", lambda: M.SyncChangeNodeAddr(pkg_type=0x31, cmd=3, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7, access_code=0x12345678, target_chip_id=CHIP))
t("A_node3_t5", lambda: M.SyncChangeNodeAddr(pkg_type=0x27, cmd=3, node_id=3, target_node_id=5, msg_id=0x8001, ch_node_id=11, access_code=0x12345678, target_chip_id=CHIP))
w("done")
_pf.close()
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
