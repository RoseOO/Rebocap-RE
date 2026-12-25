#!/usr/bin/env python3
"""Count raw frame packet types / sizes seen at the WinUSB read wrapper (RVA 0x1d84e0)."""
import json, os, sys, time
import frida

JS = r"""
const pyd = Process.getModuleByName('rebocap_py.pyd');
const wrapper = pyd.base.add(0x1d84e0);
const types = {};
const lenHist = {};
let reads = 0, total = 0;
const samples = {};
Interceptor.attach(wrapper, {
    onEnter(args) { this.buf = args[1]; this.len = args[2].toInt32(); },
    onLeave(retval) {
        const n = retval.toInt32();
        reads++;
        lenHist[n] = (lenHist[n] || 0) + 1;
        if (n <= 0 || n > 8192) return;
        const data = new Uint8Array(this.buf.readByteArray(n));
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                const t = data[i+2];
                types[t] = (types[t] || 0) + 1;
                if (!samples[t]) {
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    samples[t] = hex;
                }
                total++;
                i += 36;
            } else i += 1;
        }
    }
});
rpc.exports = { get() { return {reads: reads, total: total, types: types, lenHist: lenHist, samples: samples}; } };
"""


def main():
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 3.0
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
    print(json.dumps(r, indent=1)[:4000])


if __name__ == "__main__":
    main()
