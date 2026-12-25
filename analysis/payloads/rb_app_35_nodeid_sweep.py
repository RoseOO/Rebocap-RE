# Runs INSIDE Rebocap's embedded Python 3.8 (via tools/rb_pyinject.py).
# Safe sweep of ReadUtil.update_node_id args to find one that passes line 590 assert.
import json, os, sys, traceback, importlib, gc, types

OUT = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Temp", "rb_app_35.json")
res = {"passing": [], "sample_exc": None, "tried": 0, "errors": {}}
pd = importlib.import_module("drive.pri_driver")


class W(object):
    def __getattr__(self, name):
        def f(*a, **kw):
            if name == "get_alive_nodes":
                return [0, 1, 2, 3, 4, 7]
            return None
        return f


inst = pd.ReadUtil()
inst.workers = W()
inst.stop_run = False
inst.get_alive_nodes = lambda *a, **k: [0, 1, 2, 3, 4, 7]
for meth in ("send_one_frame", "send_msg_list", "send_with_msgs_with_retry", "broad_cast_msg_list", "send_restart", "send_shutdown", "send_host_restart"):
    if hasattr(inst, meth):
        setattr(inst, meth, lambda *a, **k: (True, []))

vals = list(range(15)) + [-1, 15, 16, 0xC8, 200, 255]
try:
    for o in vals:
        for n in vals:
            res["tried"] += 1
            try:
                r = inst.update_node_id(o, n)
                res["passing"].append({"o": o, "n": n, "ret": repr(r)[:200]})
            except AssertionError:
                if res["sample_exc"] is None:
                    res["sample_exc"] = traceback.format_exc()
            except Exception:
                tb = traceback.format_exc().strip().splitlines()
                res["passing"].append({"o": o, "n": n, "exc": tb[-5:]})
except Exception:
    res["errors"]["main"] = traceback.format_exc()

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=2, default=str)
