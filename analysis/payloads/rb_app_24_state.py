# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Per-node get_state(): State flatbuffer scalars + TrackerCalibrationData.
import gc, json, os, time, traceback
import numpy as np

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_24.json")
res = {"nodes": {}, "errors": {}}


def vec(v):
    try:
        return [v.Get(i) if hasattr(v, "Get") else None for i in range(16)]
    except Exception:
        pass
    try:
        out = []
        for i in range(16):
            try:
                out.append(v.Get(i))
            except Exception:
                break
        return out
    except Exception:
        return repr(v)


try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    for node in w.get_alive_nodes():
        ent = {}
        try:
            st, cal = w.get_state(node)
            s = {}
            for name in ("NodeId", "BatteryVoltage", "MergeStatus", "RegisterCheck", "RssiHostRxThis", "RssiRxFromHost",
                         "UseLegacyAhrs", "MagStrictValue", "PowerLevel", "HardwareCheck", "CurrentCounter", "AccessCode",
                         "FlashError", "FrameDataListLength", "VelStaticCounter"):
                try:
                    s[name] = getattr(st, name)()
                except Exception as e:
                    s[name] = "<err %r>" % (e,)
            try:
                cid = st.ChipId()
                s["ChipId"] = {"dir": [x for x in dir(cid) if not x.startswith("_")], "repr": repr(cid)[:200]}
                for m in ("Data", "Length", "Get"):
                    try:
                        v = getattr(cid, m)()
                        s["ChipId_" + m] = repr(v)[:200]
                    except Exception as e:
                        pass
            except Exception as e:
                s["ChipId_err"] = repr(e)
            for vn in ("Freq", "Rgb", "HostVel"):
                try:
                    v = getattr(st, vn)()
                    d = {}
                    for m in ("X", "Y", "Z", "W", "R", "G", "B", "Data", "Length", "Get"):
                        try:
                            d[m] = getattr(v, m)()
                        except Exception:
                            pass
                    s[vn] = d if d else repr(v)[:200]
                except Exception as e:
                    s[vn + "_err"] = repr(e)
            ent["state"] = s
            c = {}
            for k in ("acc_offset", "gyro_offset", "mag_offset", "mag_scale", "align_q",
                      "acc_trans_pos", "acc_trans_neg", "gyro_trans_pos", "gyro_trans_neg", "mag_trans_pos", "mag_trans_neg"):
                try:
                    v = getattr(cal, k)
                    if isinstance(v, np.ndarray):
                        c[k] = np.array2string(v, precision=5, max_line_width=200)
                    else:
                        c[k] = repr(v)
                except Exception as e:
                    c[k] = "<err %r>" % (e,)
            ent["calibration"] = c
        except Exception:
            ent["err"] = traceback.format_exc()
        res["nodes"][str(node)] = ent
    ru = p.read_util
    res["ru_align_q"] = [repr(x) for x in ru.align_q]
    res["ru_tpose_ucs_i"] = [repr(x) for x in ru.tpose_ucs_i]
    res["ru_ref"] = (repr(ru.reference_ucs), repr(ru.reference_down))
    # calibration cache internals
    cache = p.cache
    res["cache"] = {k: repr(v)[:300] for k, v in vars(cache).items() if k not in ("staticMetaObject",)}
    try:
        res["cache_handle"] = repr(cache.handle())[:2000]
    except Exception:
        res["cache_handle_err"] = traceback.format_exc()
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
