#!/usr/bin/env python3
"""
Log WinUSB traffic of the running Rebocap app with Frida.

Hooks WinUsb_WritePipe (host -> dongle commands on EP 0x05) and optionally
WinUsb_ReadPipe (counts / first bytes).  Useful for recovering the dongle
init/poll command sequence without an admin-level USB capture driver.

Usage:
    python rb_hook_usb.py --seconds 20 [--pid PID] [--reads]
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time

import frida


def find_pid(explicit=None):
    if explicit:
        return int(explicit)
    procs = frida.get_local_device().enumerate_processes()
    cands = [p for p in procs if p.name.lower() in ("rebocap.exe", "rebocap")]
    if not cands:
        raise RuntimeError("rebocap.exe is not running")
    return cands[0].pid


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=20.0)
    ap.add_argument("--pid", type=int, default=None)
    ap.add_argument("--reads", action="store_true")
    ap.add_argument("--log", default=None)
    ap.add_argument("--spawn", action="store_true", help="kill any running Rebocap and spawn a fresh one with hooks preloaded")
    ap.add_argument("--exe", default=r"C:\\Program Files (x86)\\Rebocap\\rebocap.exe")
    args = ap.parse_args()

    pid = None
    if args.spawn:
        import subprocess
        subprocess.run(["taskkill", "/F", "/IM", "rebocap.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["taskkill", "/F", "/IM", "Rebocap3D.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.8)
        pid = frida.spawn([args.exe], cwd=r"C:\\Program Files (x86)\\Rebocap")
    else:
        pid = find_pid(args.pid)
    js = r"""
let installed = false;
function hookModule(winusb) {
    function hook(name, isWrite) {
        const addr = winusb.findExportByName(name);
        if (!addr) { send({hook: name, error: 'not found'}); return; }
        Interceptor.attach(addr, {
            onEnter(args) {
                this.t0 = Date.now();
                // WinUsb_WritePipe(InterfaceHandle, PipeID, Buffer, Length, BytesWritten, Overlapped)
                // WinUsb_ReadPipe (InterfaceHandle, PipeID, Buffer, Length, BytesRead,    Overlapped)
                this.handle = args[0];
                this.pipe = args[1].toInt32();
                this.buf = args[2];
                this.len = args[3].toInt32();
                let hex = '';
                try {
                    if (isWrite) hex = hexdump(this.buf, {length: Math.min(this.len, 80), ansi: false});
                } catch (e) { hex = 'ERR ' + e; }
                this.hex = hex;
            },
            onLeave(retval) {
                if (isWrite) {
                    send({kind: 'write', t: Date.now(), ret: retval.toInt32(), pipe: this.pipe, len: this.len, hex: this.hex});
                }
            }
        });
        send({hook: name, addr: addr.toString()});
    }
    hook('WinUsb_WritePipe', true);
    if (READ_HOOK) hook('WinUsb_ReadPipe', false);
}
const timer = setInterval(function () {
    if (installed) { clearInterval(timer); return; }
    const m = Process.findModuleByName('winusb.dll');
    if (m) { installed = true; clearInterval(timer); hookModule(m); }
}, 50);
""".replace("READ_HOOK", "true" if args.reads else "false")

    session = frida.attach(pid)
    records = []
    ev = threading.Event()
    script = session.create_script(js)

    def on_message(message, data):
        if message.get("type") == "send":
            p = message.get("payload", {})
            if "hook" in p:
                print("HOOK", p, flush=True)
            elif p.get("kind") == "write":
                rec = {"t": p["t"], "ret": p["ret"], "len": p["len"], "hex": p["hex"]}
                records.append(rec)
                # compact: lines of hexdump
                lines = [ln.strip() for ln in p["hex"].splitlines() if ln.strip()]
                print(f"WRITE t={p['t']} len={p['len']} ret={p['ret']}", flush=True)
                for ln in lines:
                    print("   " + ln, flush=True)
        else:
            print("MSG", message, flush=True)

    script.on("message", on_message)
    script.load()
    if args.spawn:
        frida.resume(pid)
        print("spawned and resumed pid", pid, flush=True)
    try:
        time.sleep(args.seconds)
    finally:
        try:
            script.unload()
        except Exception:
            pass
        try:
            session.detach()
        except Exception:
            pass
    if args.log:
        with open(args.log, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)
        print("wrote", args.log)


if __name__ == "__main__":
    main()
