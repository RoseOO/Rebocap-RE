# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Brute-force which (origin,new) args pass update_node_id's assert; record constructor calls and send calls.
import json, os, sys, traceback, importlib, gc

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_33.json")
res = {"cases": [], "errors": {}, "attrs": {}, "live": {}}

pd = importlib.import_module("drive.pri_driver")
DM = importlib.import_module("drive.Msg")

ru_live = None
for o in gc.get_objects():
    try:
        if isinstance(o, pd.ReadUtil):
            ru_live = o
            break
    except Exception:
        pass

w = getattr(ru_live, "workers", None) if ru_live else None
try:
    res["io_status"] = repr(w.get_io_status()) if w else "no worker"
except Exception:
    res["io_status"] = traceback.format_exc()
if w is not None:
    try:
        res["live"]["alive_nodes"] = repr(w.get_alive_nodes())
    except Exception:
        res["live"]["alive_nodes_err"] = traceback.format_exc()
    for n in ("get_chip_id", "get_host_freq", "get_freq_offset", "get_sync_diff"):
        try:
            fn = getattr(w, n)
            try:
                r = fn()
            except TypeError:
                r = fn(0)
            res["live"][n] = repr(r)[:300]
        except Exception:
            res["live"][n + "_err"] = traceback.format_exc()[-300:]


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
                entry["enc_err"] = (traceback.format_exc().strip().splitlines() or [""])[-1]
            self._sink.append(entry)
            return o
        except Exception:
            entry["init_err"] = (traceback.format_exc().strip().splitlines() or [""])[-1]
            self._sink.append(entry)
            raise


NAMES = ("MsgSyncFreqNodeId", "SyncChangeNodeAddr", "MsgSyncData", "MsgSyncChipAndManufactor")
orig = {n: getattr(pd, n, None) for n in NAMES if hasattr(pd, n)}


def one(origin, new, stop_run=False):
    sink, sent = [], []
    for name, cls in orig.items():
        rec = Recorder(cls, name, sink)
        setattr(pd, name, rec)
        setattr(DM, name, rec)
    try:
        inst = pd.ReadUtil()
        if ru_live is not None:
            inst.workers = ru_live.workers
            inst.stop_run = ru_live.stop_run
        if stop_run is not None and hasattr(inst, "stop_run"):
            inst.stop_run = stop_run
        for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list", "send_restart", "send_shutdown", "send_host_restart"):
            if hasattr(inst, meth):
                def mk(meth):
                    def fake(*a, **kw):
                        sent.append({"meth": meth, "args": repr(a)[:700], "kwargs": repr(kw)[:300]})
                        return (True, [])
                    return fake
                setattr(inst, meth, mk(meth))
        try:
            r = inst.update_node_id(origin, new)
            return {"o": origin, "n": new, "ok": True, "ret": repr(r)[:300], "ctor": sink, "sent": sent}
        except Exception:
            tb = traceback.format_exc().strip().splitlines()
            return {"o": origin, "n": new, "ok": False, "exc": tb[-3:] if len(tb) > 3 else tb, "ctor": sink, "sent": sent}
    finally:
        for name, cls in orig.items():
            setattr(pd, name, cls)
            setattr(DM, name, cls)


try:
    for stop in (True, False):
        for o_ in (3, 7):
            for n_ in (5, 0, 15):
                res["cases"].append(one(o_, n_, stop))
    # full sweep only if any passes
    if any(c.get("ok") or ("AssertionError" not in repr(c.get("exc"))) for c in res["cases"]):
        for o_ in range(15):
            for n_ in range(15):
                if o_ == n_:
                    continue
                c = one(o_, n_, None)
                if c.get("ok") or c.get("ctor") or c.get("sent") or "AssertionError" not in repr(c.get("exc")):
                    res["cases"].append(c)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

# update_freq variants
try:
    inst = pd.ReadUtil()
    if ru_live is not None:
        inst.workers = ru_live.workers
    sink, sent = [], []
    for name, cls in orig.items():
        rec = Recorder(cls, name, sink)
        setattr(pd, name, rec); setattr(DM, name, rec)
    for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list"):
        if hasattr(inst, meth):
            def mk(meth):
                def fake(*a, **kw):
                    sent.append({"meth": meth, "args": repr(a)[:700], "kwargs": repr(kw)[:300]})
                    return (True, [])
                return fake
            setattr(inst, meth, mk(meth))
    for f in (2405, [0, 40, 80, 0], __import__("numpy").array([0, 40, 80, 0], dtype="uint8")):
        try:
            r = inst.update_freq(f, [0, 1, 3])
            res.setdefault("freq", []).append({"f": repr(f), "ret": repr(r)[:200], "ctor": list(sink), "sent": list(sent)})
        except Exception:
            res.setdefault("freq", []).append({"f": repr(f), "exc": traceback.format_exc()[-400:], "ctor": list(sink), "sent": list(sent)})
        del sink[:]; del sent[:]
except Exception:
    res["errors"]["freq"] = traceback.format_exc()
finally:
    for name, cls in orig.items():
        setattr(pd, name, cls); setattr(DM, name, cls)

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
