# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Intercept Msg class construction + send_one_frame while calling ReadUtil.update_node_id / update_freq* offline.
import json, os, sys, traceback, importlib, gc

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_31.json")
res = {"live": {}, "calls": {}, "errors": {}}

pd = importlib.import_module("drive.pri_driver")
DM = importlib.import_module("drive.Msg")
worker_mod = importlib.import_module("rebocap_worker")

# live ReadUtil instance
ru = None
for o in gc.get_objects():
    try:
        if isinstance(o, pd.ReadUtil):
            ru = o
            break
    except Exception:
        pass
try:
    res["io_status"] = repr(worker_mod.worker.get_io_status()) if hasattr(worker_mod, "worker") else "no worker"
except Exception:
    res["io_status"] = traceback.format_exc()

if ru is not None:
    d = {}
    for k, v in list(vars(ru).items()):
        r = repr(v)
        d[k] = r[:300] + ("..." if len(r) > 300 else "")
    res["live"]["ReadUtil_attrs"] = d
    res["live"]["ReadUtil_type"] = str(type(ru))

# __init__ varnames
for cand in (pd.ReadUtil.__init__,):
    for c in (cand, getattr(cand, "im_func", None), getattr(cand, "__func__", None)):
        if c is None:
            continue
        try:
            res["live"]["ReadUtil_init_varnames"] = list(c.__code__.co_varnames)
            break
        except Exception:
            pass

# Save originals
orig = {}
for name in ("MsgSyncFreqNodeId", "SyncChangeNodeAddr", "MsgSyncData", "MsgSyncFlashCMD", "MsgSyncFlashData", "MsgSyncShutDown", "MsgSyncRGB"):
    if hasattr(pd, name):
        orig[name] = getattr(pd, name)


class Recorder(object):
    def __init__(self, real, name, sink):
        self._real = real
        self._name = name
        self._sink = sink

    def __call__(self, *a, **kw):
        entry = {"name": self._name, "args": repr(a)[:800], "kwargs": repr(kw)[:800]}
        try:
            o = self._real(*a, **kw)
            entry["vars"] = {k: repr(v)[:200] for k, v in vars(o).items()}
            try:
                e = o.encode()
                entry["enc"] = e.hex() if isinstance(e, (bytes, bytearray)) else repr(e)[:300]
            except Exception:
                entry["enc_err"] = traceback.format_exc()
            self._sink.append(entry)
            return o
        except Exception:
            entry["init_err"] = traceback.format_exc()
            self._sink.append(entry)
            raise


def get_ru():
    if ru is not None:
        return ru
    return pd.ReadUtil()


def run_case(label, fn):
    sink = []
    saved = {}
    for name, cls in orig.items():
        saved[name] = getattr(pd, name, None)
        setattr(pd, name, Recorder(cls, name, sink))
    # also patch drive.Msg attributes
    for name, cls in orig.items():
        setattr(DM, name, Recorder(cls, name, sink))
    inst = get_ru()
    # patch send methods on instance to avoid any device I/O
    sent = []
    patched = []
    for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list", "send_restart", "send_shutdown", "send_host_restart"):
        if hasattr(inst, meth):
            try:
                orig_m = getattr(inst, meth)
                patched.append((meth, orig_m, meth in inst.__dict__))
                def mk(meth):
                    def fake(*a, **kw):
                        sent.append({"meth": meth, "args": repr(a)[:500], "kwargs": repr(kw)[:300]})
                        return (True, [])
                    return fake
                setattr(inst, meth, mk(meth))
            except Exception:
                pass
    try:
        r = fn(inst)
        res["calls"][label] = {"ret": repr(r)[:400], "ctor_calls": sink, "send_calls": sent}
    except Exception:
        res["calls"][label] = {"exc": traceback.format_exc(), "ctor_calls": sink, "send_calls": sent}
    finally:
        for meth, orig_m, in_dict in patched:
            try:
                if in_dict:
                    setattr(inst, meth, orig_m)
                else:
                    delattr(inst, meth)
            except Exception:
                pass
        for name, cls in orig.items():
            setattr(pd, name, cls)
            setattr(DM, name, cls)


if ru is not None:
    run_case("update_node_id(3, 5)", lambda r: r.update_node_id(3, 5))
    run_case("update_node_id(7, 0)", lambda r: r.update_node_id(7, 0))
    run_case("update_node_id(0, 8)", lambda r: r.update_node_id(0, 8))
    run_case("update_node_id(1, 2)", lambda r: r.update_node_id(1, 2))
    run_case("update_freq(2405)", lambda r: r.update_freq(2405))
    run_case("update_freq_offset(3, 5)", lambda r: r.update_freq_offset(3, 5))
    run_case("update_host_freq(2405)", lambda r: r.update_host_freq(2405))

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
