# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Safe brute-force of ReadUtil.update_node_id argument acceptance with dummy workers (no native calls).
import json, os, sys, traceback, importlib, gc, types

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_34.json")
res = {"cases": [], "errors": {}, "env": {}}

pd = importlib.import_module("drive.pri_driver")
DM = importlib.import_module("drive.Msg")
res["env"]["has_worker_mod"] = "rebocap_worker" in sys.modules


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


NAMES = ("MsgSyncFreqNodeId", "SyncChangeNodeAddr", "MsgSyncData")
orig = {n: getattr(pd, n, None) for n in NAMES if hasattr(pd, n)}


def one(origin, new, stop_run=None, alive=(0, 1, 2, 3, 4, 7), chip=b"\x11" * 16, acc=0x12345678):
    sink, sent, wlog = [], [], []

    class W(object):
        def __getattr__(self, name):
            def f(*a, **kw):
                wlog.append([name, repr(a)[:100]])
                if name == "get_alive_nodes":
                    return list(alive)
                if name in ("get_chip_id",):
                    return {i: chip for i in alive}
                if name in ("get_freq_offset",):
                    return {i: 0 for i in alive}
                return None
            return f

    for name, cls in orig.items():
        rec = Recorder(cls, name, sink)
        setattr(pd, name, rec)
        setattr(DM, name, rec)
    try:
        inst = pd.ReadUtil()
        inst.workers = W()
        if stop_run is not None:
            inst.stop_run = stop_run
        inst.get_alive_nodes = lambda *a, **k: list(alive)
        for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list", "send_restart", "send_shutdown", "send_host_restart", "gen_msg_id"):
            if hasattr(inst, meth):
                def mk(meth):
                    def fake(*a, **kw):
                        sent.append({"meth": meth, "args": repr(a)[:700], "kwargs": repr(kw)[:300]})
                        if meth == "gen_msg_id":
                            return 0x8001
                        return (True, [])
                    return fake
                setattr(inst, meth, mk(meth))
        try:
            r = inst.update_node_id(origin, new)
            return {"o": origin, "n": new, "ok": True, "ret": repr(r)[:300], "ctor": sink, "sent": sent, "wlog": wlog}
        except Exception:
            tb = traceback.format_exc().strip().splitlines()
            return {"o": origin, "n": new, "ok": False, "exc": tb[-4:], "ctor": sink, "sent": sent, "wlog": wlog}
    finally:
        for name, cls in orig.items():
            setattr(pd, name, cls)
            setattr(DM, name, cls)


try:
    for stop in (None, False, True):
        for o_, n_, alive in ((3, 5, (0, 1, 2, 3, 4, 7)), (3, 5, ()), (0, 8, (0, 1, 2, 3, 4, 7)), (3, 3, (0, 1, 2, 3, 4, 7))):
            c = one(o_, n_, stop, alive)
            c["stop_run"] = stop
            c["alive"] = list(alive)
            res["cases"].append(c)
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
