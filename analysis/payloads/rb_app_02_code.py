# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Dump __code__-level metadata (consts, names, varnames, bytecode) for Nuitka compiled functions.
import gc, json, os, sys, types, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_02.json")
res = {"code": {}, "errors": {}, "module_dirs": {}}


def summarize_const(c, depth=0):
    if depth > 4:
        return "<...>"
    t = type(c).__name__
    if isinstance(c, str):
        return c[:600] if len(c) <= 600 else c[:600] + ("...(%d)" % len(c))
    if isinstance(c, (int, float, bool, type(None))):
        return c
    if isinstance(c, (bytes, bytearray)):
        return {"bytes_len": len(c), "hex": bytes(c[:200]).hex()}
    if isinstance(c, tuple):
        if len(c) > 64:
            return {"tuple_len": len(c), "head": [summarize_const(x, depth + 1) for x in c[:64]]}
        return [summarize_const(x, depth + 1) for x in c]
    if isinstance(c, frozenset):
        return {"frozenset": [summarize_const(x, depth + 1) for x in list(c)[:64]]}
    if hasattr(c, "co_code"):
        return code_info(c, depth + 1)
    return "<%s %r>" % (t, str(c)[:120])


def code_info(code, depth=0):
    d = {"code_type": type(code).__name__, "code_dir": [x for x in dir(code) if not x.startswith("__")][:80]}
    for attr in ("co_name", "co_filename", "co_firstlineno", "co_argcount", "co_posonlyargcount",
                 "co_kwonlyargcount", "co_nlocals", "co_stacksize", "co_flags"):
        try:
            d[attr] = getattr(code, attr)
        except Exception as e:
            d[attr] = "<err %r>" % (e,)
    for attr in ("co_varnames", "co_names", "co_freevars", "co_cellvars"):
        try:
            d[attr] = list(getattr(code, attr))
        except Exception as e:
            d[attr] = "<err %r>" % (e,)
    try:
        d["co_consts"] = [summarize_const(x, depth + 1) for x in code.co_consts]
    except Exception as e:
        d["co_consts_err"] = repr(e)
    try:
        bc = code.co_code
        d["co_code_len"] = len(bc)
        d["co_code_hex"] = bytes(bc).hex() if depth == 0 else ("<%d bytes>" % len(bc))
    except Exception as e:
        d["co_code_err"] = repr(e)
    return d


def func_entry(fn, name):
    ent = {"label": name, "pytype": type(fn).__name__}
    target = fn
    # compiled_method wraps a compiled_function in im_func
    for attr in ("im_func", "__func__", "__wrapped__"):
        try:
            t = getattr(fn, attr, None)
            if t is not None and t is not fn:
                ent["has_" + attr.strip("_")] = type(t).__name__
        except Exception:
            pass
    code = None
    for cand in (fn, getattr(fn, "im_func", None), getattr(fn, "__func__", None), getattr(fn, "__wrapped__", None)):
        if cand is None:
            continue
        try:
            c = getattr(cand, "__code__", None)
            if c is not None:
                code = c
                ent["code_owner"] = type(cand).__name__
                break
        except Exception:
            pass
    if code is not None:
        ent["code"] = code_info(code)
    else:
        ent["no_code"] = True
        try:
            ent["dir"] = [x for x in dir(fn) if not x.startswith("__")]
        except Exception:
            pass
        try:
            ent["im_func_dir"] = [x for x in dir(getattr(fn, "im_func", None)) if not x.startswith("__")]
        except Exception:
            pass
    return ent


def dump_class_methods(cls, prefix):
    for n in sorted(dir(cls)):
        if n.startswith("__"):
            continue
        try:
            raw = getattr(cls, n)
        except Exception as e:
            continue
        if not callable(raw):
            continue
        if isinstance(raw, (types.FunctionType, types.BuiltinFunctionType, types.MethodType)) or type(raw).__name__ in ("compiled_function", "compiled_method"):
            try:
                res["code"][prefix + "." + n] = func_entry(raw, prefix + "." + n)
            except Exception:
                res["errors"][prefix + "." + n] = traceback.format_exc()


def dump_module(mod, prefix):
    try:
        names = sorted(dir(mod))
    except Exception:
        names = []
    res["module_dirs"][prefix] = {"dir_count": len(names), "names": names[:200]}
    for n in names:
        if n.startswith("__"):
            continue
        try:
            v = getattr(mod, n)
        except Exception:
            continue
        if callable(v) and not isinstance(v, type) and not isinstance(v, types.ModuleType):
            try:
                res["code"][prefix + "." + n] = func_entry(v, prefix + "." + n)
            except Exception:
                res["errors"][prefix + "." + n] = traceback.format_exc()


# import everything explicitly first so lazy Nuitka modules materialize
import importlib
modnames = ["rebocap_worker", "manager.poseManager", "drive.pri_driver", "drive.filters",
            "drive.cal_analyse", "drive.cal_util", "drive.PoseDriveTemp", "drive.Msg",
            "drive.utils", "drive.system_utils", "drive.rebo3d_driver_pipe",
            "manager.calibration_cache", "manager.calibration_session", "manager.calibration_steps",
            "manager.adaptive_calibration", "manager.calibration_recovery", "manager.device_status",
            "manager.device_feature_updates", "manager.poseManager", "views.hardware_panel"]
mods = {}
for mn in modnames:
    try:
        mods[mn] = importlib.import_module(mn)
    except Exception:
        res["errors"]["import:" + mn] = traceback.format_exc()

try:
    import rebocap_worker
    w = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)][0]
    for n in ("update_rotation_func_callback", "callback", "frame_process", "euler_callback",
              "euler_callback_v1", "regist_rotation_update", "get_hist", "get_slow_update_msg",
              "get_euler_msg", "get_state", "usb_callback", "get_usb_msg", "set_switch",
              "update_head_angle_calibration", "update_mocap_params", "update_pc_offset",
              "update_setting", "set_replace_nodes", "open", "write", "open_port", "acc_parameters_ready"):
        try:
            v = getattr(w, n)
            res["code"]["worker." + n] = func_entry(v, "worker." + n)
        except Exception:
            res["errors"]["worker." + n] = traceback.format_exc()
    res["code"]["_worker_attrs"] = {}
    for n in ("q", "usb_q", "state_dict", "update_rotation_func_callback", "label_data", "ptr", "debug_mode"):
        try:
            v = getattr(w, n)
            res["code"]["_worker_attrs"][n] = {"type": type(v).__module__ + "." + type(v).__name__, "repr": repr(v)[:400], "dir": [x for x in dir(v) if not x.startswith("__")][:60]}
        except Exception:
            res["code"]["_worker_attrs"][n] = {"err": traceback.format_exc()}
except Exception:
    res["errors"]["worker_obj"] = traceback.format_exc()

try:
    import manager.poseManager as pm
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    for n in ("rotation_update", "change_rotation_update_id", "pose_calibrate", "pose_calibrate_async",
              "pose_calibrate_advanced", "calibrate_sensor_space", "calculate_rucs_sensor_space_v1",
              "calculate_rucs_sensor_space_v2", "get_new_global_r_by_sensor_r", "convert_sensor_space_to_smpl_space",
              "get_last_stable_quat", "get_last_stable_value", "get_last_stable_value_norm",
              "get_stable_avg", "get_stable_mag_norm", "get_axis_stable_avg", "get_head_angle_for_single_node",
              "get_head_angle_for_single_node_", "get_head_angle_for_single_node_v1", "get_head_angle_for_single_node_v2",
              "update_config_call_back", "on_mag_assist_toggled", "change_tpose_ucs_legs", "_capture_calibration_record",
              "_restore_calibration_record", "_apply_cached_record", "_save_data", "check_connection",
              "get_arm_r", "get_elbow_wrist_r"):
        try:
            v = getattr(p, n)
            res["code"]["pose." + n] = func_entry(v, "pose." + n)
        except Exception:
            res["errors"]["pose." + n] = traceback.format_exc()
except Exception:
    res["errors"]["pose_obj"] = traceback.format_exc()

try:
    import drive.pri_driver as pd
    for clsname in ("ReadUtil", "RebornCapWorker", "TrackerCalibrationData"):
        cls = getattr(pd, clsname, None)
        if cls is not None:
            dump_class_methods(cls, "pri." + clsname)
    for fn in ("fix_param_acc_scale", "fix_param_acc_scale_d", "fix_param_d2r", "fix_param_gyro_scale",
               "fix_param_gyro_scale_d", "fix_param_mag_scale", "fix_param_vel_scale_d"):
        try:
            res["code"]["pri." + fn] = func_entry(getattr(pd, fn), "pri." + fn)
        except Exception:
            res["errors"]["pri." + fn] = traceback.format_exc()
except Exception:
    res["errors"]["pri_mod"] = traceback.format_exc()

for mn in ("drive.filters", "drive.cal_analyse", "drive.cal_util", "drive.PoseDriveTemp", "drive.Msg",
           "drive.utils", "drive.rebo3d_driver_pipe", "manager.calibration_cache", "manager.calibration_session",
           "manager.calibration_steps", "manager.adaptive_calibration", "manager.calibration_recovery",
           "manager.device_status", "manager.device_feature_updates"):
    if mn in mods:
        dump_module(mods[mn], mn)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
