# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Thread stacks + rotation callback capture with different registration paths.
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_06.json")
res = {"threads": [], "rot": [], "errors": {}}


def thread_stacks():
    out = []
    frames = sys._current_frames()
    names = {t.ident: t.name for t in threading.enumerate()}
    for tid, frame in frames.items():
        st = traceback.format_stack(frame, limit=25)
        out.append({"tid": tid, "thread_name": names.get(tid, "?"), "stack": [s.strip().replace("\n", " | ")[:400] for s in st]})
    return out


res["threads"] = thread_stacks()

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
    ru = p.read_util
    orig_cb = w.update_rotation_func_callback
    log = []

    def make_wrapper(tag, counter):
        def wrapper(data_bytes, *a, **k):
            counter["n"] += 1
            try:
                mv = memoryview(data_bytes)
                raw = mv.tobytes()
                if len(log) < 40:
                    log.append({"tag": tag, "n": counter["n"], "type": type(data_bytes).__name__, "len": len(raw),
                                "hex": raw[:1024].hex(), "thread": threading.current_thread().name,
                                "extra": [repr(x)[:100] for x in a], "dt": time.time()})
            except Exception as e:
                if len(log) < 40:
                    log.append({"tag": tag, "err": repr(e)})
            return orig_cb(data_bytes)

        return wrapper

    c1 = {"n": 0, "tag": "w.regist"}
    c2 = {"n": 0, "tag": "ru.regist"}
    c3 = {"n": 0, "tag": "attr"}
    w.regist_rotation_update(make_wrapper("w.regist", c1))
    res["rot"].append({"set": "w.regist", "now_cb": repr(w.update_rotation_func_callback)})
    time.sleep(1.0)
    res["rot"].append({"after_1s_w_regist": c1["n"]})
    try:
        rv = ru.regist_rotation_update(make_wrapper("ru.regist", c2))
        res["rot"].append({"ru.regist_result": repr(rv), "now_cb": repr(w.update_rotation_func_callback)})
    except Exception:
        res["errors"]["ru.regist"] = traceback.format_exc()
    time.sleep(1.0)
    res["rot"].append({"after_1s_ru_regist": c2["n"], "c1": c1["n"]})
    try:
        w.regist_rotation_update(orig_cb)
        res["rot"].append({"restored": repr(w.update_rotation_func_callback)})
    except Exception:
        res["errors"]["restore"] = traceback.format_exc()
    res["rot"].append({"log": log})
    res["threads_after"] = thread_stacks()
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
