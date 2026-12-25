# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# 1) introspect SlowUpdateMsg / TrackerState / TrackerCalibrationData / flatbuffer State fields
# 2) wrap worker rotation callback for ~1.5 s and record data_bytes samples
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_05.json")
res = {"objs": {}, "rot": {}, "errors": {}}


def dump_obj(o, maxlen=40):
    d = {"__type__": type(o).__module__ + "." + type(o).__name__}
    try:
        v = vars(o)
        d["vars"] = {k: repr(x)[:300] for k, x in list(v.items())[:maxlen]}
    except Exception as e:
        d["vars_err"] = repr(e)
    try:
        out = {}
        for n in dir(o):
            if n.startswith("_"):
                continue
            try:
                x = getattr(o, n)
            except Exception as e:
                continue
            if callable(x):
                continue
            out[n] = repr(x)[:200]
        d["props"] = out
    except Exception as e:
        d["props_err"] = repr(e)
    return d


try:
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    for obj in (w.get_slow_update_msg(0, 8), w.get_slow_update_msg(7, 32)):
        res["objs"]["SlowUpdateMsg"] = dump_obj(obj)
    st = w.get_state(0)
    state_fb, calib = st
    res["objs"]["State"] = dump_obj(state_fb)
    res["objs"]["CalibrationData"] = dump_obj(calib)
    # call all no-arg getters on State
    sget = {}
    for n in dir(state_fb):
        if n.startswith("_"):
            continue
        try:
            x = getattr(state_fb, n)
        except Exception:
            continue
        if callable(x):
            try:
                v = x()
                sget[n] = repr(v)[:300]
            except Exception as e:
                sget[n] = "<err %r>" % (e,)
    res["objs"]["State_getters"] = sget
    # FrameDataList
    try:
        fl = state_fb.FrameDataList()
        res["objs"]["FrameDataList_len"] = len(fl)
        if len(fl):
            fd = fl[0]
            fdd = {}
            for n in dir(fd):
                if n.startswith("_"):
                    continue
                try:
                    x = getattr(fd, n)
                except Exception:
                    continue
                if callable(x):
                    try:
                        fdd[n] = repr(x())[:300]
                    except Exception as e:
                        fdd[n] = "<err %r>" % (e,)
            res["objs"]["FrameData0"] = fdd
            try:
                sd = fd.SensorData()
                res["objs"]["SensorData0"] = {n: repr(getattr(sd, n)()) for n in dir(sd) if not n.startswith("_") and callable(getattr(sd, n, None))}
            except Exception:
                res["objs"]["SensorData0_err"] = traceback.format_exc()
    except Exception:
        res["objs"]["FrameDataList_err"] = traceback.format_exc()
except Exception:
    res["errors"]["objs"] = traceback.format_exc()


# ---- rotation callback capture ----
try:
    import manager.poseManager as pm
    import rebocap_worker as rw
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    orig_cb = w.update_rotation_func_callback
    samples = []
    counts = {"n": 0, "bytes_total": 0, "threads": {}, "types": {}, "lens": {}}
    t0 = time.time()

    def wrapper(data_bytes):
        try:
            counts["n"] += 1
            tn = threading.current_thread().name
            counts["threads"][tn] = counts["threads"].get(tn, 0) + 1
            t = type(data_bytes).__name__
            counts["types"][t] = counts["types"].get(t, 0) + 1
            try:
                mv = memoryview(data_bytes)
                ln = len(mv)
                raw = mv.tobytes() if ln < 4096 else mv[:4096].tobytes()
            except Exception:
                raw = b""
                ln = -1
            counts["lens"][str(ln)] = counts["lens"].get(str(ln), 0) + 1
            counts["bytes_total"] += max(ln, 0)
            if len(samples) < 6:
                samples.append({"dt": time.time() - t0, "type": t, "len": ln, "hex": raw.hex(), "thread": tn})
        except Exception as e:
            if len(samples) < 8:
                samples.append({"err": repr(e)})
        return orig_cb(data_bytes)

    res["rot"]["orig_cb"] = repr(orig_cb)
    try:
        rr = w.regist_rotation_update(wrapper)
        res["rot"]["regist_result"] = repr(rr)
    except Exception:
        res["errors"]["regist"] = traceback.format_exc()
    time.sleep(1.5)
    try:
        rr2 = w.regist_rotation_update(orig_cb)
        res["rot"]["restore_result"] = repr(rr2)
    except Exception:
        res["errors"]["restore"] = traceback.format_exc()
    res["rot"]["counts"] = counts
    res["rot"]["samples"] = samples
except Exception:
    res["errors"]["rot"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
