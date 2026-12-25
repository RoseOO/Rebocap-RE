#!/usr/bin/env python3
"""
Trace Python-level callbacks invoked from native (rebocap_py.pyd) threads inside the
running Rebocap app. Hooks PyObject_Call / _PyObject_MakeTpCall / PyObject_Vectorcall
in python38.dll and logs calls whose callable's type name is compiled_method /
compiled_function, resolving the Nuitka compiled_function pointer via a mapping dumped
from inside the app.

Usage: python frida_trace_pycall.py [seconds]
Result: analysis/trace_pycall.json (in cwd)
"""
import json, os, sys, threading, time, traceback

import frida

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "tools"))
import rb_pyinject  # noqa: E402

MAP_PAYLOAD = r'''
import gc, json, os, sys, types
out = {}
def add(modname, cls):
    try:
        mod = __import__(modname, fromlist=["*"])
        c = getattr(mod, cls)
    except Exception as e:
        return
    for n in dir(c):
        try:
            raw = getattr(c, n)
        except Exception:
            continue
        for cand in (raw, getattr(raw, "im_func", None), getattr(raw, "__func__", None)):
            if cand is None:
                continue
            if type(cand).__name__ == "compiled_function":
                out[hex(id(cand))] = modname + "." + cls + "." + n
                break
for mn, cn in [("rebocap_worker", "RebornCapWorker"), ("manager.poseManager", "PoseManager"),
               ("drive.PoseDriver", "PoseDriver"), ("drive.pri_driver", "ReadUtil"),
               ("drive.PoseDriveTemp", "PoseDriver"), ("manager.ui_manager", "UiManager")]:
    add(mn, cn)
# also module-level compiled functions of a few modules
for mn in ("rebocap_worker", "drive.pri_driver", "drive.filters", "drive.cal_analyse", "drive.cal_util",
           "manager.adaptive_calibration", "common.config"):
    try:
        mod = __import__(mn, fromlist=["*"])
    except Exception:
        continue
    for n in dir(mod):
        try:
            v = getattr(mod, n)
        except Exception:
            continue
        if type(v).__name__ == "compiled_function":
            out[hex(id(v))] = mn + "." + n
# keepalive references so ids stay valid
sys._rb_trace_keepalive = []
import rebocap_worker, manager.poseManager as pm
w = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)][0]
p = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)][0]
sys._rb_trace_keepalive += [w, p, w.callback, w.euler_callback, w.usb_callback, w.frame_process, p.rotation_update,
                            w.callback.im_func, p.rotation_update.im_func, w.frame_process.im_func, w.euler_callback.im_func,
                            w.usb_callback.im_func]
# probe layout of a compiled_method object: pointers in first 64 bytes
def dump_ptrs(obj):
    import ctypes
    arr = (ctypes.c_void_p * 8).from_address(id(obj))
    return [hex(x) if x else None for x in arr]
out["_layout_cb"] = {"id": hex(id(w.callback)), "im_func": hex(id(w.callback.im_func)), "ptrs": dump_ptrs(w.callback)}
out["_layout_rot"] = {"id": hex(id(p.rotation_update)), "im_func": hex(id(p.rotation_update.im_func)), "ptrs": dump_ptrs(p.rotation_update)}
out["_layout_func"] = {"id": hex(id(p.rotation_update.im_func)), "ptrs": dump_ptrs(p.rotation_update.im_func)}
with open(os.path.join(os.environ.get("LOCALAPPDATA"), "Temp", "rb_trace_map.json"), "w", encoding="utf-8") as f:
    json.dump(out, f, indent=2)
'''


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
    pid = rb_pyinject.find_rebocap_pid()
    mp = os.path.join(os.environ.get("LOCALAPPDATA"), "Temp", "rb_trace_map_payload.py")
    with open(mp, "w", encoding="utf-8") as f:
        f.write(MAP_PAYLOAD)
    rb_pyinject.run_payload(mp, pid, timeout=30)
    mp_out = os.path.join(os.environ.get("LOCALAPPDATA"), "Temp", "rb_trace_map.json")
    fmap = json.load(open(mp_out, encoding="utf-8"))
    layout = fmap.pop("_layout_cb")
    layout_rot = fmap.pop("_layout_rot")
    layout_func = fmap.pop("_layout_func")
    print("layout cb :", layout)
    print("layout rot:", layout_rot)
    print("layout func:", layout_func)
    print("map entries:", len(fmap))

    js = r"""
const py = Process.getModuleByName('python38.dll');
const fmap = %s;
let log = [];
let counts = {};
let total = 0;
let active = true;

function tnameOf(obj) {
    try {
        const tp = obj.readPointer();
        const np = tp.add(24).readPointer();
        return np.readCString();
    } catch (e) { return null; }
}

function imFuncOf(obj) {
    // Nuitka compiled_method: check every pointer-sized slot for a compiled_function object of the right type
    try {
        for (let off = 8; off <= 48; off += 8) {
            const p = obj.add(off).readPointer();
            if (p.isNull()) continue;
            const t = tnameOf(p);
            if (t === 'compiled_function') return p;
        }
    } catch (e) {}
    return null;
}

function reprObj(obj) {
    try {
        const t = tnameOf(obj);
        if (t === 'bytes' || t === 'bytearray') {
            const sz = obj.add(16).readS64().toNumber();
            let ptr;
            if (t === 'bytes') ptr = obj.add(24);
            else ptr = obj.add(32).readPointer();
            const n = Math.min(sz, 128);
            let hexs = '';
            try {
                const buf = ptr.readByteArray(n);
                if (buf) {
                    const u8 = new Uint8Array(buf);
                    for (let i = 0; i < u8.length; i++) hexs += u8[i].toString(16).padStart(2, '0');
                }
            } catch (e) { hexs = '<readerr>'; }
            return {type: t, len: sz, hex: hexs};
        }
        if (t === 'int' || t === 'float' || t === 'bool' || t === 'NoneType' || t === 'str') {
            const r = new NativeFunction(py.getExportByName('PyObject_Repr'), 'pointer', ['pointer'])(obj);
            if (r.isNull()) return {type: t};
            const u = new NativeFunction(py.getExportByName('PyUnicode_AsUTF8'), 'pointer', ['pointer'])(r);
            const s = u.readCString();
            return {type: t, repr: s.substring(0, 200)};
        }
        return {type: t};
    } catch (e) { return {err: String(e)}; }
}

function handle(call, kind, callable, argsPtr, nargsHeld) {
    try {
        total++;
        const t = tnameOf(callable);
        if (t !== 'compiled_method' && t !== 'compiled_function') return;
        let key, name;
        if (t === 'compiled_function') {
            key = callable.toString();
        } else {
            const imf = imFuncOf(callable);
            key = imf ? imf.toString() : 'unknown';
        }
        name = fmap[key] || (t + '@' + key);
        counts[name] = (counts[name] || 0) + 1;
        if (log.length < 40 && counts[name] <= 6) {
            const ent = {kind: kind, name: name, t: t, tid: this.threadId, nargs: nargsHeld, args: []};
            try {
                if (argsPtr && nargsHeld > 0) {
                    for (let i = 0; i < Math.min(nargsHeld, 6); i++) {
                        const a = argsPtr.add(i * 8).readPointer();
                        ent.args.push(reprObj(a));
                    }
                }
            } catch (e) { ent.args_err = String(e); }
            log.push(ent);
        }
    } catch (e) {}
}

Interceptor.attach(py.getExportByName('PyObject_Call'), {
    onEnter(args) {
        if (!active) return;
        const callable = args[0];
        const tup = args[1];
        let n = 0;
        try { n = tup.isNull() ? 0 : tup.add(16).readS64().toNumber(); } catch (e) {}
        const items = (tup.isNull() || n === 0) ? null : tup.add(24);
        handle.call(this, 'PyObject_Call', callable, items, n);
    }
});

try {
    Interceptor.attach(py.getExportByName('_PyObject_MakeTpCall'), {
        onEnter(args) {
            if (!active) return;
            handle.call(this, '_PyObject_MakeTpCall', args[0], args[1], args[2].toInt32());
        }
    });
} catch (e) {}

try {
    Interceptor.attach(py.getExportByName('PyObject_Vectorcall'), {
        onEnter(args) {
            if (!active) return;
            handle.call(this, 'PyObject_Vectorcall', args[0], args[1], args[2].toInt32());
        }
    });
} catch (e) {}

rpc.exports = {
    get() { active = false; return {total: total, counts: counts, log: log}; }
};
""" % json.dumps(fmap)

    session = frida.attach(pid)
    script = session.create_script(js)
    script.load()
    time.sleep(secs)
    result = script.exports_sync.get()
    try:
        script.unload()
    except Exception:
        pass
    try:
        session.detach()
    except Exception:
        pass
    out_path = os.path.join(os.path.dirname(HERE), "trace_pycall.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"seconds": secs, "total_pycalls_seen": result["total"], "counts": result["counts"], "log": result["log"]}, f, indent=2)
    print("total calls seen:", result["total"])
    print("counts:", json.dumps(result["counts"], indent=1)[:3000])
    for ent in result["log"]:
        print(ent["kind"], ent["name"], "tid", ent["tid"], "nargs", ent["nargs"], json.dumps(ent.get("args"))[:400])


if __name__ == "__main__":
    main()
