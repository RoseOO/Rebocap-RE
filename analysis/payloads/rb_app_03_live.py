# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Live object / class / module inspection around calibration & orientation.
import gc, json, os, sys, types, traceback, importlib

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_03.json")
res = {"all_modules": {}, "classes": {}, "objects": {}, "pose": {}, "worker": {}, "errors": {}}


def safe(fn, default=None, limit=2000):
    try:
        v = fn()
        s = repr(v)
        return s[:limit]
    except Exception as e:
        return "<err %r>" % (e,)


def classify(v, depth=0, maxdepth=2):
    if v is None or isinstance(v, (bool, int, float, str)):
        return repr(v)[:300]
    if isinstance(v, bytes):
        return "bytes(%d):%s" % (len(v), v[:64].hex())
    if isinstance(v, dict):
        if depth >= maxdepth:
            return "dict(%d):%s" % (len(v), repr(list(v.items())[:8])[:400])
        return {str(k): classify(x, depth + 1, maxdepth) for k, x in list(v.items())[:40]}
    if isinstance(v, (list, tuple, set, frozenset)):
        if depth >= maxdepth:
            return "%s(%d):%s" % (type(v).__name__, len(v), repr(list(v)[:8])[:400])
        return [classify(x, depth + 1, maxdepth) for x in list(v)[:40]]
    try:
        import numpy as np
        if isinstance(v, np.ndarray):
            a = np.array2string(v.reshape(-1)[:24], precision=6, suppress_small=False)
            return "ndarray shape=%s dtype=%s %s" % (v.shape, v.dtype, a)
    except Exception:
        pass
    mod = type(v).__module__
    name = type(v).__name__
    if mod.startswith(("builtins", "PySide6", "shiboken6")):
        return "<%s.%s> %s" % (mod, name, repr(v)[:120])
    # app object: shallow attribute summary
    if depth >= maxdepth:
        return "<%s.%s @%x>" % (mod, name, id(v))
    d = {}
    for n in dir(v):
        if n.startswith("__"):
            continue
        try:
            x = getattr(v, n)
        except Exception as e:
            continue
        if callable(x):
            continue
        d[n] = classify(x, depth + 1, maxdepth)
        if len(d) >= 60:
            break
    return {"__type__": "%s.%s" % (mod, name), "attrs": d}


# 1. all non-stdlib modules
for name, mod in sorted(sys.modules.items()):
    if mod is None:
        continue
    f = str(getattr(mod, "__file__", "") or "")
    if "Rebocap" in f or name.startswith(("common", "setting", "rebocap", "manager", "drive", "views", "utils")):
        res["all_modules"][name] = f

# 2. classes from rebocap_worker and other key modules
try:
    import rebocap_worker as rw
    for cn in ("TrackerState", "TrackerFrameData", "TrackerSensorData", "TrackerCalibrationData",
               "SlowUpdateMsg", "EulerMsg", "HistType", "ConfigValue", "ConfigDoubleValue",
               "ControlSwitch", "RebornCapWorker"):
        cls = getattr(rw, cn, None)
        if cls is None:
            continue
        info = {"doc": str(getattr(cls, "__doc__", ""))[:1000]}
        try:
            info["dir"] = [x for x in dir(cls) if not x.startswith("__")]
        except Exception:
            pass
        try:
            info["annotations"] = {k: str(v) for k, v in getattr(cls, "__annotations__", {}).items()}
        except Exception:
            pass
        try:
            info["dict"] = {k: str(v)[:200] for k, v in list(vars(cls).items())[:80] if k not in ("__dict__", "__weakref__", "__doc__")}
        except Exception:
            pass
        try:
            init = cls.__init__
            info["init"] = {"type": type(init).__name__, "varnames": safe(lambda: list(init.__code__.co_varnames)), "doc": str(init.__doc__)[:500]}
        except Exception:
            pass
        res["classes"]["rw." + cn] = info
    res["rw_HMD_HISTORY_DTYPE"] = str(getattr(rw, "HMD_HISTORY_DTYPE", None))
    # instances of TrackerState / SlowUpdateMsg etc.
    for cn in ("TrackerState", "TrackerFrameData", "TrackerSensorData", "TrackerCalibrationData", "SlowUpdateMsg", "EulerMsg"):
        cls = getattr(rw, cn, None)
        if cls is None:
            continue
        try:
            insts = [o for o in gc.get_objects() if isinstance(o, cls)]
        except Exception:
            insts = []
        res["objects"]["instances_" + cn] = len(insts)
        if insts and cn != "TrackerState":
            res["objects"]["sample_" + cn] = classify(insts[0], 0, 2)
except Exception:
    res["errors"]["rw"] = traceback.format_exc()

# 3. other modules of interest
for mn in ("common.config", "common.setting", "drive.filters", "manager.calibration_cache",
           "manager.calibration_steps", "manager.adaptive_calibration", "manager.calibration_session",
           "manager.calibration_recovery", "manager.device_status", "manager.device_feature_updates",
           "manager.tap_detection_manager", "manager.recording_manager", "manager.ui_manager"):
    try:
        m = importlib.import_module(mn)
    except Exception as e:
        res["errors"]["import:" + mn] = repr(e)
        continue
    info = {"dir": [x for x in dir(m) if not x.startswith("__")]}
    res["classes"][mn] = info

# 4. instances of calibration-related classes
for mn, cns in (("manager.calibration_cache", ("CalibrationCache",)),
                ("manager.calibration_steps", ("CalibrationSteps", "AdaptivePoseHistory")),
                ("manager.adaptive_calibration", ("AdaptivePoseHistory",)),
                ("manager.calibration_session", ("CalibrationSession",)),
                ("manager.calibration_recovery", ("CalibrationRecovery",)),
                ("manager.device_status", ("DeviceStatus",)),
                ("manager.device_feature_updates", ("DeviceFeatureUpdates",))):
    try:
        m = importlib.import_module(mn)
    except Exception:
        continue
    for cn in cns:
        cls = getattr(m, cn, None)
        if cls is None:
            continue
        try:
            insts = [o for o in gc.get_objects() if isinstance(o, cls)]
        except Exception:
            insts = []
        res["objects"]["instances_%s.%s" % (mn, cn)] = len(insts)
        if insts:
            res["objects"]["sample_%s.%s" % (mn, cn)] = classify(insts[0], 0, 2)
            # class methods varnames
            methods = {}
            for n in dir(cls):
                if n.startswith("__"):
                    continue
                try:
                    raw = getattr(cls, n)
                except Exception:
                    continue
                if callable(raw) and not isinstance(raw, type):
                    vn = None
                    for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                        if cand is None:
                            continue
                        try:
                            vn = list(cand.__code__.co_varnames)
                            break
                        except Exception:
                            pass
                    methods[n] = vn
            res["classes"]["%s.%s.methods" % (mn, cn)] = methods

# 5. PoseManager live fields
try:
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    for n in ("read_util", "pose_driver", "signals", "calibration", "calibration_controls",
              "sensor_calibration_preflight", "cache", "node_reset_data_dict", "root_apose_quat",
              "hmd_apose_quat", "origin_t_pose_ucs", "replace_config", "height_offset",
              "assume_body_height", "dst", "thread_pool", "tap_detection", "render_3d", "rebo_3d_pipe"):
        try:
            v = getattr(p, n)
        except Exception as e:
            res["pose"][n] = "<err %r>" % (e,)
            continue
        res["pose"][n] = classify(v, 0, 2)
    # raw dict contents of read_util / calibration
    try:
        ru = p.read_util
        res["pose"]["read_util_vars"] = {k: classify(v, 0, 2) for k, v in vars(ru).items()}
    except Exception:
        res["errors"]["read_util_vars"] = traceback.format_exc()
    try:
        cal = p.calibration
        res["pose"]["calibration_vars"] = {k: classify(v, 0, 2) for k, v in vars(cal).items()}
    except Exception:
        res["errors"]["calibration_vars"] = traceback.format_exc()
except Exception:
    res["errors"]["pose"] = traceback.format_exc()

# 6. worker live state
try:
    import rebocap_worker
    w = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)][0]
    for n in ("q", "usb_q", "state_dict", "update_rotation_func_callback", "label_data", "ptr", "debug_mode"):
        try:
            v = getattr(w, n)
        except Exception as e:
            res["worker"][n] = "<err %r>" % (e,)
            continue
        if n in ("q", "usb_q"):
            res["worker"][n] = {"qsize": safe(lambda: v.qsize()), "unfinished_tasks": safe(lambda: v.unfinished_tasks), "maxsize": v.maxsize}
        else:
            res["worker"][n] = classify(v, 0, 1)
    for fn in ("get_io_status", "get_alive_nodes", "get_host_freq", "get_nodes_battery",
               "get_nodes_battery_percent", "get_nodes_register_check", "get_nodes_quality",
               "get_nodes_hardware_check", "get_available_ports", "get_usb_msg", "get_euler_msg",
               "get_slow_update_msg", "get_state"):
        try:
            f = getattr(w, fn)
        except Exception:
            continue
        if fn in ("get_usb_msg", "get_euler_msg", "get_slow_update_msg", "get_state"):
            vn = safe(lambda: list(f.__code__.co_varnames))
            res["worker"]["sig_" + fn] = vn
            continue
        res["worker"][fn] = safe(lambda: f())
    res["worker"]["class_methods_varnames"] = {}
    for n in ("callback", "frame_process", "euler_callback", "euler_callback_v1", "update_rotation_func_callback",
              "regist_rotation_update", "get_hist", "get_slow_update_msg", "get_euler_msg", "get_state",
              "get_usb_msg", "usb_callback", "set_switch", "update_setting", "update_mocap_params",
              "update_head_angle_calibration", "open", "write", "send_acc_offsets"):
        try:
            f = getattr(w, n)
            res["worker"]["class_methods_varnames"][n] = safe(lambda: list(f.__code__.co_varnames))
        except Exception:
            pass
except Exception:
    res["errors"]["worker"] = traceback.format_exc()

# 7. setting (common.config.Config) live values
try:
    import drive.PoseDriveTemp as pdt
    cfg = pdt.setting
    res["objects"]["setting_type"] = type(cfg).__module__ + "." + type(cfg).__name__
    res["objects"]["setting_dir"] = [x for x in dir(cfg) if not x.startswith("__")]
    d = {}
    for n in dir(cfg):
        if n.startswith("__"):
            continue
        try:
            v = getattr(cfg, n)
        except Exception as e:
            continue
        if callable(v):
            continue
        if isinstance(v, (int, float, str, bool, type(None), list, tuple, dict)):
            d[n] = repr(v)[:600]
    res["objects"]["setting_values"] = d
except Exception:
    res["errors"]["setting"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
