#!/usr/bin/env python3
"""
Run a Python 3.8 snippet inside the running Rebocap process via Frida.

The Rebocap app embeds CPython (python38.dll) plus Nuitka-compiled modules.
We attach with Frida, take the GIL and call PyRun_SimpleStringFlags with a
small bootstrap that execs the given payload file inside the app.

Usage:
    python rb_pyinject.py payload.py [--pid PID] [--timeout 30]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading

try:
    import frida
except ImportError:
    print("frida is not installed. Run: pip install frida")
    raise SystemExit(1)


def find_rebocap_pid(explicit=None):
    if explicit:
        return int(explicit)
    procs = frida.get_local_device().enumerate_processes()
    cands = [p for p in procs if p.name.lower() in ("rebocap.exe", "rebocap")]
    if not cands:
        raise RuntimeError("rebocap.exe is not running")
    return cands[0].pid


def run_payload(payload_path: str, pid: int | None = None, timeout: float = 30.0) -> dict:
    payload_path = os.path.abspath(payload_path)
    pid = find_rebocap_pid(pid)
    # Bootstrap runs inside Rebocap's embedded Python 3.8.
    bootstrap = (
        "import traceback\n"
        "try:\n"
        "    exec(compile(open(r'''%s''', 'rb').read(), r'''%s''', 'exec'), {'__name__': '__main__', '__file__': r'''%s'''})\n"
        "except BaseException:\n"
        "    open(r'''%s.err''', 'w').write(traceback.format_exc())\n"
        % (payload_path, payload_path, payload_path, payload_path)
    )

    js = r"""
function run() {
    var py = Process.getModuleByName('python38.dll');
    var ge = new NativeFunction(py.findExportByName('PyGILState_Ensure'), 'int', []);
    var gr = new NativeFunction(py.findExportByName('PyGILState_Release'), 'void', ['int']);
    var rs = new NativeFunction(py.findExportByName('PyRun_SimpleStringFlags'), 'int', ['pointer', 'pointer']);
    var code = %s;
    var s = Memory.allocUtf8String(code);
    var st = ge();
    var r = rs(s, ptr(0));
    gr(st);
    send({ok: true, result: r});
}
run();
""" % json.dumps(bootstrap)

    session = frida.attach(pid)
    done = threading.Event()
    messages = []

    def on_message(message, data):
        messages.append(message)
        done.set()

    script = session.create_script(js)
    script.on("message", on_message)
    script.load()
    if not done.wait(timeout):
        raise RuntimeError("timed out waiting for the Rebocap process")
    try:
        script.unload()
    except Exception:
        pass
    try:
        session.detach()
    except Exception:
        pass
    err_path = payload_path + ".err"
    if os.path.exists(err_path):
        err = open(err_path, encoding="utf-8", errors="replace").read()
        os.remove(err_path)
        raise RuntimeError("payload raised in Rebocap:\n" + err)
    return messages[0] if messages else {}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("payload")
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--timeout", type=float, default=30.0)
    args = ap.parse_args()
    print(json.dumps(run_payload(args.payload, args.pid, args.timeout), indent=2))
