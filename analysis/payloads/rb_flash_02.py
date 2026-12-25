# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
import json, os, traceback
OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_flash_02.json")
res = {"enc": {}, "errors": {}}
try:
    import drive.Msg as M
    def enc(label, fn, *a, **kw):
        try:
            m = fn(*a, **kw)
            res["enc"][label] = {"vars": {k: repr(v)[:120] for k, v in vars(m).items()}, "enc": bytes(m.encode()).hex()}
        except Exception as e:
            res["enc"][label] = "ERR %r" % (e,)
    # MsgSyncFlashCMD(node_id, msg_id, cmd, bin_version, hash_value, seg_offest, total_seg_num, target_node_id, pkg_type)
    for cmd in (1, 2, 3, 4, 5, 6, 7):
        enc("cmd%d" % cmd, M.MsgSyncFlashCMD, 0xC8, 0x8001, cmd, 19, 0x11223344, 0x1000, 7, 3, 5)
    enc("cmd_ver", M.MsgSyncFlashCMD, 0xC8, 0x8002, 1, 19, 0x22, 0x200, 2, 3, 5)
    # MsgSyncFlashData(node_id, msg_id, data, all_offset, seg_offset, target_node_id, pkg_type)
    data = bytes(range(16))
    for pkg in (4, 5):
        enc("data_pkg%d" % pkg, M.MsgSyncFlashData, 0xC8, 0x8001, data, 0x1000, 0x200, 3, pkg)
    enc("data_long", M.MsgSyncFlashData, 0xC8, 0x8002, bytes(range(200)), 0x1234, 0x5678, 7, 4)
except Exception:
    res["errors"]["main"] = traceback.format_exc()
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, default=str)
