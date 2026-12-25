# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Probe constructor/encode type expectations for MsgSyncFreqNodeId and SyncChangeNodeAddr.
import json, os, sys, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_30.json")
res = {"trials": {}, "errors": {}}
M = importlib.import_module("drive.Msg")


def try_call(label, fn):
    try:
        o = fn()
        d = {"vars": {k: repr(v)[:200] for k, v in vars(o).items()}}
        try:
            e = o.encode()
            d["enc"] = e.hex() if isinstance(e, (bytes, bytearray)) else repr(e)[:300]
        except Exception:
            d["enc_err"] = traceback.format_exc()
        res["trials"][label] = d
    except Exception:
        res["trials"][label] = {"init_err": traceback.format_exc()}


# ---- MsgSyncFreqNodeId: vary each arg's type one at a time around a plausible baseline
base = dict(freq=2405, node_id=0, msg_id=0x8001, ch_node_id=7, freq_offset=0, cmd=3,
            target_node_id=0xC8, target_rssi=-40, target_chip_id=bytes(range(16)), pkg_type=0x27)
for k, alts in {
    "freq": [2405, 0, [2405], None],
    "target_chip_id": [bytes(range(16)), list(range(16)), None, 0, bytearray(range(16))],
    "target_rssi": [-40, 40, [40], b"\xd8", None],
    "freq_offset": [0, 1, [0], None],
    "node_id": [0, [0]],
    "ch_node_id": [7, [7]],
    "cmd": [3, [3]],
    "pkg_type": [0x27, [0x27]],
    "target_node_id": [0xC8, [0xC8]],
}.items():
    for alt in alts:
        kw = dict(base)
        kw[k] = alt
        try_call("Freq %s=%r" % (k, alt), lambda kw=kw: M.MsgSyncFreqNodeId(**kw))
# try omitting args to discover defaults
for omit in list(base.keys()):
    kw = dict(base)
    kw.pop(omit)
    try_call("Freq omit %s" % omit, lambda kw=kw: M.MsgSyncFreqNodeId(**kw))

# ---- SyncChangeNodeAddr: pkg_type, cmd, node_id, target_node_id, msg_id, ch_node_id, access_code, target_chip_id
base2 = dict(pkg_type=0x27, cmd=3, node_id=0, target_node_id=0xC8, msg_id=0x8001, ch_node_id=7,
             access_code=0x12345678, target_chip_id=bytes(range(16)))
for k, alts in {
    "access_code": [0x12345678, bytes(4), b"\x78\x56\x34\x12", [0x12345678], None, bytes(range(16))],
    "target_chip_id": [bytes(range(16)), list(range(16)), None, 0, bytearray(range(16))],
    "ch_node_id": [7, [7], bytes([7])],
    "cmd": [3, [3]],
    "pkg_type": [0x27, [0x27]],
    "node_id": [0, [0]],
    "target_node_id": [0xC8, [0xC8]],
    "msg_id": [0x8001, [0x8001]],
}.items():
    for alt in alts:
        kw = dict(base2)
        kw[k] = alt
        try_call("Addr %s=%r" % (k, alt), lambda kw=kw: M.SyncChangeNodeAddr(**kw))
for omit in list(base2.keys()):
    kw = dict(base2)
    kw.pop(omit)
    try_call("Addr omit %s" % omit, lambda kw=kw: M.SyncChangeNodeAddr(**kw))

# ---- also check MsgSyncChipAndManufactor encode with samples
try:
    cls = M.MsgSyncChipAndManufactor
    info = {}
    for n in dir(cls):
        if n.startswith("__") and n != "__init__":
            continue
        raw = getattr(cls, n)
        for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
            if cand is None:
                continue
            try:
                info[n] = list(cand.__code__.co_varnames)
                break
            except Exception:
                pass
    res["ChipAndManufactor_varnames"] = info
except Exception:
    res["errors"]["chip"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
