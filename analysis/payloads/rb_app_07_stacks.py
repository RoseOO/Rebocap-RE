# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Sample thread stacks at high rate to find the live data path / rotation callback chain.
import gc, json, os, sys, time, threading, traceback

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_07.json")
res = {"sigs": [], "current_frame": {}, "errors": {}}

sigs = {}
t_end = time.time() + 1.2
n_samp = 0
while time.time() < t_end:
    frames = sys._current_frames()
    for tid, frame in frames.items():
        if tid == threading.get_ident():
            continue
        try:
            st = traceback.extract_stack(frame, limit=30)
        except Exception:
            continue
        names = tuple("%s:%s:%d:%s" % (os.path.basename(f.filename), f.name, f.lineno, (f.line or "")[:80]) for f in st[-8:])
        key = (tid, names)
        if key not in sigs:
            sigs[key] = {"tid": tid, "thread": threading.current_thread().name, "count": 0, "stack": list(names)}
        sigs[key]["count"] += 1
    n_samp += 1
    time.sleep(0.001)

res["n_samples"] = n_samp
res["sigs"] = [{"tid": k[0], "count": v["count"], "stack": v["stack"]} for k, v in sorted(sigs.items(), key=lambda kv: (kv[0][0], -kv[1]["count"]))]

# Rename thread ids
tnames = {t.ident: t.name for t in threading.enumerate()}
for s in res["sigs"]:
    s["thread"] = tnames.get(s["tid"], "?")
res["thread_names"] = tnames
res["threads_now"] = [{"ident": t.ident, "name": t.name, "daemon": t.daemon, "alive": t.is_alive()} for t in threading.enumerate()]

try:
    import rebocap_worker as rw
    import manager.poseManager as pm
    w = [o for o in gc.get_objects() if isinstance(o, rw.RebornCapWorker)][0]
    cf = w.rebocap_get_current_frame()
    if cf is None:
        res["current_frame"] = None
    else:
        res["current_frame"] = {"type": type(cf).__module__ + "." + type(cf).__name__, "dir": [x for x in dir(cf) if not x.startswith("_")], "repr": repr(cf)[:300]}
        d = {}
        try:
            for k, v in vars(cf).items():
                d[k] = repr(v)[:300]
        except Exception:
            pass
        res["current_frame"]["vars"] = d
        for n in ("shape", "dtype", "size"):
            try:
                res["current_frame"][n] = repr(getattr(cf, n))
            except Exception:
                pass
except Exception:
    res["errors"]["current_frame"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
