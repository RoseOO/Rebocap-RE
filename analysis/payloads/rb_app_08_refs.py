# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Find who references the callback bound methods; dump varnames/docs for calibration-related methods.
import gc, json, os, sys, types, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_08.json")
res = {"referrers": {}, "varnames": {}, "docs": {}, "modules": {}}


def brief(o):
    try:
        t = type(o)
        s = repr(o)[:300]
    except Exception as e:
        s = "<repr err %r>" % (e,)
        t = None
    return "%s.%s :: %s" % (getattr(t, "__module__", "?"), getattr(t, "__name__", "?"), s)


def varnames_of(fn):
    for cand in (fn, getattr(fn, "im_func", None), getattr(fn, "__func__", None)):
        if cand is None:
            continue
        try:
            c = cand.__code__
            return {"owner": type(cand).__name__, "argcount": getattr(c, "co_argcount", None),
                    "varnames": list(c.co_varnames), "flags": getattr(c, "co_flags", None)}
        except Exception:
            continue
    return None


try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    cb = w.update_rotation_func_callback
    for label, obj in (("update_rotation_func_callback", cb), ("cb.im_func", getattr(cb, "im_func", None)),
                       ("w.callback", w.callback), ("w.euler_callback", w.euler_callback),
                       ("w.usb_callback", w.usb_callback), ("w.frame_process", w.frame_process),
                       ("worker_class", rw.RebornCapWorker)):
        if obj is None:
            continue
        try:
            refs = gc.get_referrers(obj)
            res["referrers"][label] = [brief(r) for r in refs[:30]]
        except Exception:
            res["referrers"][label] = traceback.format_exc().splitlines()[-1]
    # ReadUtil methods varnames
    import drive.pri_driver as pd
    ru = p.read_util
    for n in ("send_acc_offsets", "send_acc_trans", "send_gyro_offsets", "send_gyro_trans", "send_mag_offsets",
              "send_mag_trans", "send_reset_orientation", "send_update_mag_reject", "send_update_use_legacy_ahrs",
              "send_sync_float3", "send_trans", "send_one_frame", "send_msg_list", "send_with_msgs_with_retry",
              "update_node_id", "update_freq", "change_ahrs_to_9ahrs_new", "change_ahrs_to_9axis",
              "change_ahrs_to_gyro_acc_only", "change_ahrs_to_gyro_acc_only_new", "change_ahrs_to_gyro_only",
              "change_and_verify_merge_status", "restore_merge_statuses", "regist_rotation_update", "otp_update"):
        try:
            fn = getattr(pd.ReadUtil, n)
            vn = varnames_of(fn)
            if vn:
                res["varnames"]["ReadUtil." + n] = vn
            doc = getattr(fn, "__doc__", None)
            if doc:
                res["docs"]["ReadUtil." + n] = str(doc)[:1000]
        except Exception:
            res["varnames"]["ReadUtil." + n] = traceback.format_exc().splitlines()[-1]
    # module-level pri_driver functions
    for n in dir(pd):
        if n.startswith("_"):
            continue
        v = getattr(pd, n, None)
        if callable(v) and not isinstance(v, type) and not isinstance(v, types.ModuleType):
            vn = varnames_of(v)
            if vn and vn.get("argcount") is not None:
                res["varnames"]["pri." + n] = vn
    # Msg classes
    try:
        m = importlib.import_module("drive.Msg")
        res["modules"]["drive.Msg"] = {}
        for n in dir(m):
            v = getattr(m, n)
            if isinstance(v, type) and getattr(v, "__module__", "") == "drive.Msg":
                init = varnames_of(getattr(v, "__init__", None))
                res["modules"]["drive.Msg"][n] = {"init": init, "doc": str(getattr(v, "__doc__", ""))[:300],
                                                   "dir": [x for x in dir(v) if not x.startswith("__")][:40]}
    except Exception:
        res["modules"]["drive.Msg_err"] = traceback.format_exc()
    # ui_manager class surface
    try:
        um = importlib.import_module("manager.ui_manager")
        res["modules"]["ui_manager.names"] = [n for n in dir(um) if not n.startswith("__")]
        for n in dir(um):
            v = getattr(um, n)
            if isinstance(v, type) and getattr(v, "__module__", "") == "manager.ui_manager":
                meths = {}
                for mn in dir(v):
                    if mn.startswith("__"):
                        continue
                    try:
                        raw = getattr(v, mn)
                    except Exception:
                        continue
                    if callable(raw):
                        vn = varnames_of(raw)
                        if vn:
                            meths[mn] = vn
                res["modules"]["ui_manager." + n] = meths
    except Exception:
        res["modules"]["ui_manager_err"] = traceback.format_exc()
    # PoseManager key methods varnames (already partly in 02); also PoseDriver methods
    try:
        pdt = importlib.import_module("drive.PoseDriveTemp")
        cls = pdt.PoseDriver
        meths = {}
        for mn in dir(cls):
            if mn.startswith("__"):
                continue
            try:
                raw = getattr(cls, mn)
            except Exception:
                continue
            if callable(raw):
                vn = varnames_of(raw)
                if vn:
                    meths[mn] = vn["varnames"]
        res["modules"]["PoseDriver.methods"] = meths
    except Exception:
        res["modules"]["PoseDriver_err"] = traceback.format_exc()
    # common.config methods
    try:
        cc = importlib.import_module("common.config")
        res["modules"]["common.config.names"] = [n for n in dir(cc) if not n.startswith("__")]
        cfg = pdt.setting
        res["modules"]["config_get"] = {}
        for n in ("get", "get_config", "toDict", "encode_params", "register_callback", "load", "save"):
            try:
                res["modules"]["config_get"][n] = varnames_of(getattr(type(cfg), n, None))
            except Exception:
                pass
        try:
            res["modules"]["config_toDict"] = repr(cfg.toDict())[:6000]
        except Exception:
            res["modules"]["config_toDict_err"] = traceback.format_exc()
        try:
            res["modules"]["config_get_config"] = repr(cfg.get_config())[:6000]
        except Exception:
            res["modules"]["config_get_config_err"] = traceback.format_exc()
        try:
            res["modules"]["config_vars"] = {k: repr(v)[:200] for k, v in vars(cfg).items()}
        except Exception:
            res["modules"]["config_vars_err"] = traceback.format_exc()
    except Exception:
        res["modules"]["common.config_err"] = traceback.format_exc()
except Exception:
    res["errors"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
