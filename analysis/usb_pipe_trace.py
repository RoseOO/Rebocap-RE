#!/usr/bin/env python3
"""Trace WinUSB_ReadPipe (+ WinUsb_WritePipe) calls in the running Rebocap app and
summarize the raw 36-byte frame stream (types, node ids, sample frames)."""
import json, sys, time
import frida

JS = r"""
const winusb = Process.getModuleByName('WINUSB.DLL');
const types = {};
const nodes = {};
let reads = 0, total = 0;
const samples = {};
const firstFrames = [];
Interceptor.attach(winusb.getExportByName('WinUsb_ReadPipe'), {
    onEnter(args) {
        this.pipeId = args[1].toInt32();
        this.buf = args[2];
        this.len = args[3].toInt32();
        this.transferred = args[4];
    },
    onLeave(retval) {
        if (!retval.equals(ptr(1))) return;
        const n = this.transferred.readU32();
        reads++;
        if (n <= 0 || n > 8192) return;
        const data = new Uint8Array(this.buf.readByteArray(n));
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                const t = data[i+2];
                types[t] = (types[t] || 0) + 1;
                const key = t + ':' + data[i+4];
                nodes[key] = (nodes[key] || 0) + 1;
                if (!samples[t]) {
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    samples[t] = hex;
                }
                if (firstFrames.length < 12) {
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    firstFrames.push(hex);
                }
                total++;
                i += 36;
            } else i += 1;
        }
    }
});
rpc.exports = { get() { return {reads: reads, total: total, types: types, nodes: nodes, samples: samples, firstFrames: firstFrames}; } };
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
    print(json.dumps(r, indent=1)[:5000])


if __name__ == "__main__":
    main()
