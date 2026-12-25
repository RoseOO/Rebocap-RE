#!/usr/bin/env python3
"""Capture full raw 36-byte 0x18 frames (hex) from the running Rebocap app via the existing
WinUSB read-wrapper hook (rebocap_py.pyd RVA 0x1d84e0) for correlation with get_hist()."""
import json, os, sys, threading, time
import frida

JS = r"""
const pyd = Process.getModuleByName('rebocap_py.pyd');
const wrapper = pyd.base.add(0x1d84e0);
const perNode = {};
let total = 0;
let t0 = Date.now();
Interceptor.attach(wrapper, {
    onEnter(args) { this.buf = args[1]; this.len = args[2].toInt32(); },
    onLeave(retval) {
        const n = retval.toInt32();
        if (n <= 0 || n > 4096) return;
        const data = new Uint8Array(this.buf.readByteArray(n));
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                if (data[i+2] === 0x18) {
                    const node = data[i+4];
                    if (!perNode[node]) perNode[node] = [];
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    perNode[node].push([Date.now(), hex]);
                    if (perNode[node].length > 120) perNode[node].shift();
                    total++;
                }
                i += 36;
            } else i += 1;
        }
    }
});
setInterval(function () { send({kind: 'data', t: Date.now(), total: total, perNode: perNode}); }, 250);
"""


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 4.0
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get("TEMP", "."), "rb_raw_hex.json")
    pid = [p.pid for p in frida.get_local_device().enumerate_processes() if p.name.lower() == "rebocap.exe"][0]
    session = frida.attach(pid)
    state = {"perNode": {}, "t": 0, "total": 0}
    script = session.create_script(JS)

    def on_message(message, data):
        if message.get("type") == "send":
            p = message.get("payload", {})
            if p.get("kind") == "data":
                state["perNode"] = p.get("perNode", {})
                state["t"] = p.get("t", 0)
                state["total"] = p.get("total", 0)

    script.on("message", on_message)
    script.load()
    time.sleep(secs)
    snap = json.loads(json.dumps(state))
    try:
        script.unload(); session.detach()
    except Exception:
        pass
    with open(out, "w", encoding="utf-8") as f:
        json.dump(snap, f)
    print("wrote", out, "total", snap["total"], "nodes", sorted(snap["perNode"], key=int))


if __name__ == "__main__":
    main()
