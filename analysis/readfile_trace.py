#!/usr/bin/env python3
"""Check whether the running Rebocap app reads sensor frames through ReadFile (CDC COM port) as well as WinUSB."""
import json, sys, time
import frida

JS = r"""
const k32 = Process.getModuleByName('KERNEL32.DLL');
const handles = {};
let readCalls = 0, frameReads = 0;
const frameTypes = {};
const samples = {};
Interceptor.attach(k32.getExportByName('CreateFileW'), {
    onEnter(args) {
        try { this.name = args[0].readUtf16String(); } catch (e) { this.name = '?'; }
    },
    onLeave(retval) {
        if (!retval.isNull() && retval.toInt32() !== -1) {
            handles[retval.toString()] = this.name;
        }
    }
});
Interceptor.attach(k32.getExportByName('ReadFile'), {
    onEnter(args) {
        this.h = args[0];
        this.buf = args[1];
        this.len = args[2].toInt32();
        this.ov = args[4];
    },
    onLeave(retval) {
        const h = handles[this.h.toString()] || 'unknown';
        if (h.indexOf('COM') < 0 && h.indexOf('USB') < 0 && h.indexOf('VID_') < 0) return;
        readCalls++;
        let n = 0;
        try { n = this.ov.readU32(); } catch (e) { n = 0; }
        if (n <= 0) n = this.len;
        if (n > 8192) n = 8192;
        let data;
        try { data = new Uint8Array(this.buf.readByteArray(n)); } catch (e) { return; }
        let i = 0;
        while (i + 36 <= n) {
            if (data[i] === 0xAE && data[i+1] === 0xAE && data[i+34] === 0xFA && data[i+35] === 0xFA) {
                frameReads++;
                const t = data[i+2];
                frameTypes[t] = (frameTypes[t] || 0) + 1;
                if (!samples[t]) {
                    let hex = '';
                    for (let k = 0; k < 36; k++) hex += data[i+k].toString(16).padStart(2, '0');
                    samples[t] = hex;
                }
                i += 36;
            } else i += 1;
        }
    }
});
rpc.exports = { get() { return {readCalls: readCalls, frameReads: frameReads, frameTypes: frameTypes, samples: samples, handles: handles}; } };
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
