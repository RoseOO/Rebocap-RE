# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Calibration data / per-node state / config snapshot.
import gc, json, os, sys, time, traceback, importlib
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_23.json")
res = {"errors": {}}


def arr_repr(a):
    try:
        return np.array2string(np.asarray(a), precision=5, suppress_small=False, max_line_width=200)
    except Exception:
        return repr(a)


try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    alive = list(w.get_alive_nodes())
    res["alive"] = alive
    res["cwd"] = os.getcwd()
    cache_path = os.path.join(os.getcwd(), "data", "cache_sensor_calibrate_data.pkl")
    res["cache_file_exists"] = os.path.exists(cache_path)
    try:
        res["cwd_data_files"] = sorted(os.listdir(os.path.join(os.getcwd(), "data")))[:80]
    except Exception as e:
        res["cwd_data_files"] = repr(e)
    nodes = {}
    for node in alive:
        ent = {}
        try:
            st, cal = w.get_state(node)
            ent["state"] = {
                "NodeId": st.NodeId(), "BatteryVoltage": st.BatteryVoltage(), "ChipId": [st.ChipId(i) for i in range(16)],
                "Freq": [st.Freq(i) for i in range(4)], "MergeStatus": st.MergeStatus(), "RegisterCheck": st.RegisterCheck(),
                "RssiHostRxThis": st.RssiHostRxThis(), "RssiRxFromHost": st.RssiRxFromHost(),
                "UseLegacyAhrs": st.UseLegacyAhrs(), "MagStrictValue": st.MagStrictValue(), "PowerLevel": st.PowerLevel(),
                "HardwareCheck": st.HardwareCheck(), "CurrentCounter": st.CurrentCounter(), "AccessCode": st.AccessCode(),
                "FlashError": st.FlashError(), "FrameDataListLength": st.FrameDataListLength(),
                "VelStaticCounter": st.VelStaticCounter(),
            }
            try:
                ent["state"]["Rgb"] = [st.Rgb(i) for i in range(3)]
                ent["state"]["HostVel"] = [st.HostVel(i) for i in range(3)]
            except Exception:
                pass
            ent["calibration"] = {
                "acc_offset": arr_repr(cal.acc_offset) if hasattr(cal, "acc_offset") else None,
                "gyro_offset": arr_repr(cal.gyro_offset) if hasattr(cal, "gyro_offset") else None,
                "mag_offset": arr_repr(cal.mag_offset) if hasattr(cal, "mag_offset") else None,
                "mag_scale": getattr(cal, "mag_scale", None),
                "align_q": repr(getattr(cal, "align_q", None)),
            }
            try:
                for k in ("acc_trans_pos", "acc_trans_neg", "gyro_trans_pos", "gyro_trans_neg", "mag_trans_pos", "mag_trans_neg"):
                    ent["calibration"][k] = arr_repr(getattr(cal, k))
            except Exception:
                pass
        except Exception:
            ent["err"] = traceback.format_exc().splitlines()[-1]
        try:
            slow = w.get_slow_update_msg(node, 16)
            ent["slow16"] = {"acc_avg": arr_repr(slow.acc_avg), "gyro_avg": arr_repr(slow.gyro_avg), "mag_avg": arr_repr(slow.mag_avg),
                             "mag_norm_avg": slow.mag_norm_avg, "mag_scale": slow.mag_scale, "battery_voltage": slow.battery_voltage,
                             "node_quality": getattr(slow, "node_quality", None), "rssi_host_rx_this": slow.rssi_host_rx_this,
                             "rssi_rx_from_host": slow.rssi_rx_from_host}
        except Exception:
            ent["slow_err"] = traceback.format_exc().splitlines()[-1]
        nodes[str(node)] = ent
    res["nodes"] = nodes
    ru = p.read_util
    res["read_util"] = {
        "align_q": [repr(x) for x in ru.align_q],
        "tpose_ucs_i": [repr(x) for x in ru.tpose_ucs_i],
        "reference_ucs": repr(ru.reference_ucs), "reference_down": repr(ru.reference_down),
        "current_read_nodes": [repr(x) for x in ru.current_read_nodes],
        "cache_nodes": repr(ru.cache_nodes),
        "send_data_buff_hex": bytes(ru.send_data_buff).hex(),
        "com": ru.com, "baud": ru.baud, "sample_rate": ru.sample_rate, "total_nodes": ru.total_nodes,
        "global_msg_id": ru.global_msg_id, "frame_counter": ru.frame_counter,
    }
except Exception:
    res["errors"]["main"] = traceback.format_exc()

# config groups
try:
    import drive.PoseDriveTemp as pdt
    cfg = pdt.setting
    d = cfg.toDict()
    keys = ("com", "pc", "vr", "capP_o", "com1", "pc1")
    res["config_groups"] = {}
    for g, vals in d.items():
        if isinstance(vals, dict):
            pick = {k: v for k, v in vals.items() if any(s in k.lower() for s in ("cal", "axis", "ahrs", "mag", "filter", "adaptive", "cache", "nine", "six", "acc", "gyro", "height", "ground", "ik", "mirror", "reset", "chest", "slant", "head"))}
            res["config_groups"][g] = pick
except Exception:
    res["errors"]["config"] = traceback.format_exc()

# calibration / adaptive control classes
for mn, cns in (("common.acc_calibration", ("AccCalibrationStore",)),
                ("manager.calibration_steps", ("CalibrationSteps", "AdaptivePoseHistory")),
                ("manager.adaptive_calibration", ("AdaptivePoseHistory",)),
                ("manager.calibration_cache", ("CalibrationCache",)),
                ("manager.calibration_session", ("CalibrationSession",)),
                ("common.calibration_audio", ("CalibrationAudio",))):
    try:
        m = importlib.import_module(mn)
    except Exception as e:
        res["errors"]["import:" + mn] = repr(e)
        continue
    for cn in cns:
        cls = getattr(m, cn, None)
        if cls is None:
            continue
        info = {"module_globals": [n for n in dir(m) if not n.startswith("__")]}
        meths = {}
        for n in dir(cls):
            if n.startswith("__"):
                continue
            try:
                raw = getattr(cls, n)
            except Exception:
                continue
            if callable(raw):
                for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
                    if cand is None:
                        continue
                    try:
                        meths[n] = list(cand.__code__.co_varnames)
                        break
                    except Exception:
                        pass
        info["methods"] = meths
        res["classes_%s.%s" % (mn, cn)] = info

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
