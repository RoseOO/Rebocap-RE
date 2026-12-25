#!/usr/bin/env python3
"""Capture all raw 36-byte frames (any packet type) seen at WinUsb_ReadPipe for selected nodes."""
import json, os, sys, time
import frida

JS = r"""
const winusb = Process.getModuleByName('WINUSB.DLL');
const perNode = {};
let total = 0;
const want = [0, 7];
Interceptor.attach(winusb.getExportByName('WinUsb_ReadPipe'), {
    onEnter(args) { this.buf = args[2]; this.transferred = args[4]; },
    onLeave(retval) {
        if (!retval.equals(ptr(1))) return;
        const n = this.transferred.readU32();
        if (n <= 0 || n > 8192) return;
        const data = new Uint8Array(this.buf.readByteArray(n));
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                const t = data[i+2];
                const node = data[i+4];
                if (want.indexOf(node) >= 0) {
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    const key = String(node);
                    if (!perNode[key]) perNode[key] = [];
                    perNode[key].push([Date.now(), hex]);
                    if (perNode[key].length > 400) perNode[key].shift();
                    total++;
                }
                i += 36;
            } else i += 1;
        }
    }
});
rpc.exports = { get() { return {t: Date.now(), total: total, perNode: perNode}; } };
"""


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 2.0
    out = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.environ.get("TEMP", "."), "rb_raw_all.json")
    pid = [p.pid for p in frida.get_local_device().enumerate_processes() if p.name.lower() == "rebocap.exe"][0]
    session = frida.attach(pid)
    script = session.create_script(JS)
    script.load()
    time.sleep(secs)
    r = script.exports_sync.get()
    try:
        script.unload(); session.detach()
    except Exception:
        pass
    with open(out, "w", encoding="utf-8") as f:
        json.dump(r, f)
    print("wrote", out, "total", r["total"], "nodes", {k: len(v) for k, v in r["perNode"].items()})


if __name__ == "__main__":
    main()
