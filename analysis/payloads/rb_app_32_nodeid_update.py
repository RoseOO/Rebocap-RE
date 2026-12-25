# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Drive ReadUtil.update_node_id / update_freq / update_freq_offset / update_host_freq with recording stubs.
import json, os, sys, traceback, importlib, gc

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_32.json")
res = {"calls": {}, "errors": {}, "attrs": {}}

pd = importlib.import_module("drive.pri_driver")
DM = importlib.import_module("drive.Msg")

ru = None
for o in gc.get_objects():
    try:
        if isinstance(o, pd.ReadUtil):
            ru = o
            break
    except Exception:
        pass

if ru is None:
    ru = pd.ReadUtil()

for k, v in list(vars(ru).items()):
    if k in ("workers", "workers_proxy"):
        continue
    if isinstance(v, (int, float, str, bool, type(None), tuple, list, dict)):
        res["attrs"][k] = repr(v)[:200]

# Probe workers object surface
w = getattr(ru, "workers", None)
res["workers_type"] = str(type(w))
if w is not None:
    res["workers_members"] = [n for n in dir(w) if not n.startswith("__")][:200]


class Proxy(object):
    def __init__(self, real, log):
        self._real = real
        self._log = log

    def __getattr__(self, name):
        log = self._log
        real = self._real
        try:
            attr = getattr(real, name)
        except Exception as e:
            log.append({"getattr": name, "err": repr(e)})
            raise
        if callable(attr):
            def wrapper(*a, **kw):
                rec = {"meth": name, "args": repr(a)[:300], "kwargs": repr(kw)[:200]}
                log.append(rec)
                try:
                    r = attr(*a, **kw)
                    rec["ret"] = repr(r)[:200]
                    return r
                except Exception as e:
                    rec["exc"] = repr(e)
                    raise
            return wrapper
        log.append({"attr": name, "val": repr(attr)[:200]})
        return attr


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


NAMES = ("MsgSyncFreqNodeId", "SyncChangeNodeAddr", "MsgSyncData", "MsgSyncChipAndManufactor")
orig = {n: getattr(pd, n, None) for n in NAMES if hasattr(pd, n)}


def run_case(label, fn, alive=(0, 1, 2, 3, 4, 7)):
    sink, wlog, sent = [], [], []
    for name, cls in orig.items():
        rec = Recorder(cls, name, sink)
        setattr(pd, name, rec)
        setattr(DM, name, rec)

    inst = pd.ReadUtil()
    inst.com = ru.com
    inst.workers = Proxy(w, wlog)
    # fake the alive-node query so the assert passes
    def fake_alive(*a, **kw):
        return list(alive) if alive is not None else []
    inst.get_alive_nodes = fake_alive
    # fake send plumbing
    for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list", "send_restart", "send_shutdown", "send_host_restart"):
        if hasattr(inst, meth):
            def mk(meth):
                def fake(*a, **kw):
                    sent.append({"meth": meth, "args": repr(a)[:1000], "kwargs": repr(kw)[:400]})
                    return (True, [])
                return fake
            setattr(inst, meth, mk(meth))
    try:
        r = fn(inst)
        res["calls"][label] = {"ret": repr(r)[:500], "ctor_calls": sink, "send_calls": sent, "worker_log": wlog}
    except Exception:
        res["calls"][label] = {"exc": traceback.format_exc()[-900:], "ctor_calls": sink, "send_calls": sent, "worker_log": wlog}
    finally:
        for name, cls in orig.items():
            setattr(pd, name, cls)
            setattr(DM, name, cls)


try:
    run_case("update_node_id(3, 5)", lambda r: r.update_node_id(3, 5))
except Exception:
    res["errors"]["u35"] = traceback.format_exc()
try:
    run_case("update_node_id(7, 0)", lambda r: r.update_node_id(7, 0))
except Exception:
    res["errors"]["u70"] = traceback.format_exc()
try:
    run_case("update_node_id(3, 3)", lambda r: r.update_node_id(3, 3))
except Exception:
    res["errors"]["u33"] = traceback.format_exc()
try:
    run_case("update_node_id(3, 15)", lambda r: r.update_node_id(3, 15))
except Exception:
    res["errors"]["u315"] = traceback.format_exc()
try:
    run_case("update_node_id(5, 3)", lambda r: r.update_node_id(5, 3), alive=(0, 1, 2, 3, 4, 7))
except Exception:
    res["errors"]["u53"] = traceback.format_exc()
try:
    run_case("update_freq(2405)", lambda r: r.update_freq(2405, [0, 1, 3]))
except Exception:
    res["errors"]["uf"] = traceback.format_exc()
try:
    run_case("update_freq_offset(3, 5)", lambda r: r.update_freq_offset(3, 5))
except Exception:
    res["errors"]["ufo"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
