# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Inspect flash/OTA message classes and encoders (no USB traffic).
import json, os, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_flash_01.json")
res = {"classes": {}, "enc": {}, "readutil": {}, "errors": {}}

try:
    import drive.Msg as M
    names = [n for n in dir(M) if "Flash" in n or "flash" in n or "Chip" in n or "DDM" in n or "OTA" in n or "Ota" in n]
    res["classes"]["names"] = names
    for n in names:
        obj = getattr(M, n)
        if isinstance(obj, type):
            info = {}
            for m in dir(obj):
                if m.startswith("__") and m != "__init__":
                    continue
                try:
                    raw = getattr(obj, m)
                    for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                        if cand is None:
                            continue
                        try:
                            info[m] = list(cand.__code__.co_varnames)
                            break
                        except Exception:
                            pass
                except Exception:
                    pass
            res["classes"][n] = info
except Exception:
    res["errors"]["classes"] = traceback.format_exc()

try:
    import drive.Msg as M

    def enc(label, fn, *a, **kw):
        try:
            m = fn(*a, **kw)
            res["enc"][label] = {"vars": {k: repr(v)[:160] for k, v in vars(m).items()}, "enc": bytes(m.encode()).hex()}
        except Exception as e:
            res["enc"][label] = "ERR %r" % (e,)

    if hasattr(M, "MsgSyncFlashCMD"):
        # try likely constructor permutations
        for args in ((0xC8, 0x8001, 1, 0, 0, 0, 0, 0), (1, 0xC8, 0x8001, 0, 0, 0, 0, 0), (0xC8, 1, 0x8001, 0, 0, 0)):
            enc("FlashCMD%r" % (args,), M.MsgSyncFlashCMD, *args)
    if hasattr(M, "MsgSyncFlashData"):
        for args in ((0xC8, 0x8001, 1, 0, 0, b"\x00" * 4), (0xC8, 1, 0x8001, 0, b"\x00" * 4)):
            enc("FlashData%r" % (args,), M.MsgSyncFlashData, *args)
except Exception:
    res["errors"]["enc"] = traceback.format_exc()

try:
    import gc, importlib
    pm = importlib.import_module("manager.poseManager")
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    ru = p.read_util
    for name in ("otp_update", "otp_update_one_segment", "otp_update_one_segment_host", "my_hash_sign", "send_hardware_sign"):
        raw = getattr(type(ru), name, None)
        info = {}
        for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
            if cand is None:
                continue
            try:
                code = cand.__code__
                info = {"varnames": list(code.co_varnames), "argcount": code.co_argcount, "defaults": repr(getattr(cand, "__defaults__", None))[:200]}
                break
            except Exception:
                pass
        res["readutil"][name] = info
except Exception:
    res["errors"]["readutil"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, default=str)
