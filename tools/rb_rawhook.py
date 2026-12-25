#!/usr/bin/env python3
"""
Capture raw EP 0x84 frames *from inside the running Rebocap app* via Frida.

Hooks the native WinUSB read wrapper (rebocap_py.pyd RVA 0x1d84e0) and logs
the 0x18 sensor packets per node, so they can be correlated with the app's
decoded values (get_hist / get_state) at the same instant.

Usage:
    python rb_rawhook.py --seconds 4 --out analysis/app_raw_0x18.json
"""

from __future__ import annotations

import argparse
import json
import threading
import time

import frida


def find_pid():
    procs = frida.get_local_device().enumerate_processes()
    cands = [p for p in procs if p.name.lower() == "rebocap.exe"]
    if not cands:
        raise RuntimeError("rebocap.exe is not running")
    return cands[0].pid


JS = r"""
const pyd = Process.getModuleByName('rebocap_py.pyd');
const base = pyd.base;
const wrapper = base.add(0x1d84e0);
const perNode = {};
const buf = new Uint8Array(1024);
let total = 0;
Interceptor.attach(wrapper, {
    onEnter(args) {
        this.buf = args[1];
        this.len = args[2].toInt32();
    },
    onLeave(retval) {
        const n = retval.toInt32();
        if (n <= 0 || n > 1024) return;
        // read n bytes from this.buf
        const data = new Uint8Array(this.buf.readByteArray(n));
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                const t = data[i+2];
                if (t === 0x18) {
                    const node = data[i+4];
                    const row = [data[i+3], data[i+5], data[i+8]];
                    for (let k = 0; k < 10; k++) {
                        const lo = data[i+10+2*k], hi = data[i+10+2*k+1];
                        let v = lo | (hi << 8);
                        if (v >= 0x8000) v -= 0x10000;
                        row.push(v);
                    }
                    if (!perNode[node]) perNode[node] = [];
                    perNode[node].push(row);
                    if (perNode[node].length > 90) perNode[node].shift();
                    total++;
                }
                i += 36;
            } else {
                i += 1;
            }
        }
    }
});
setInterval(function () {
    send({kind: 'data', t: Date.now(), total: total, perNode: perNode});
}, 250);
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=4.0)
    ap.add_argument("--out", default="analysis/app_raw_0x18.json")
    args = ap.parse_args()
    pid = find_pid()
    session = frida.attach(pid)
    state = {"perNode": {}, "t": 0, "total": 0}
    ev = threading.Event()
    script = session.create_script(JS)

    def on_message(message, data):
        if message.get("type") == "send":
            p = message.get("payload", {})
            if p.get("kind") == "data":
                state["perNode"] = p.get("perNode", {})
                state["t"] = p.get("t", 0)
                state["total"] = p.get("total", 0)
                ev.set()
        else:
            print("MSG", message)

    script.on("message", on_message)
    script.load()
    try:
        time.sleep(args.seconds)
    finally:
        # snapshot the last state
        snap = json.loads(json.dumps(state))
        try:
            script.unload()
        except Exception:
            pass
        try:
            session.detach()
        except Exception:
            pass
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(snap, f)
    print("wrote", args.out, "total frames seen:", snap["total"], "nodes:", sorted(snap["perNode"], key=int))
    for node in sorted(snap["perNode"], key=int):
        rows = snap["perNode"][node]
        print(f" node {node}: {len(rows)} rows; last sample: {rows[-1] if rows else None}")


if __name__ == "__main__":
    main()
