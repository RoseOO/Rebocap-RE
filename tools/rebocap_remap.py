#!/usr/bin/env python3
"""
Rebocap logical replace-node helper.

This is a runtime mod: it attaches to the running Rebocap app and calls the
app's own RebornCapWorker.set_replace_nodes() with an arbitrary node map.
It does not modify any files in the Rebocap install and can be reverted with
--restore or --clear.

Requirements:
  * Rebocap app running
  * receiver/trackers connected (for the map to have a visible effect)
  * Python 3.9+ with frida installed (`pip install frida`)

Examples:
  python rebocap_remap.py --status
  python rebocap_remap.py --list
  python rebocap_remap.py --set 3=5
  python rebocap_remap.py --set 3=5,7=8
  python rebocap_remap.py --restore
  python rebocap_remap.py --clear
"""

import argparse
import json
import os
import sys
import tempfile
import threading

try:
    import frida
except ImportError:
    # Fallback for this machine's analysis environment.
    _fallback = r"C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\pylibs313"
    if os.path.isdir(_fallback):
        sys.path.insert(0, _fallback)
        import frida
    else:
        print("frida is not installed. Run: pip install frida")
        raise SystemExit(1)

NODE_NAMES = [
    "Waist", "Left Upper Leg", "Right Upper Leg", "Left Lower Leg",
    "Right Lower Leg", "Left Foot", "Right Foot", "Chest", "Head",
    "Left Upper Arm", "Right Upper Arm", "Left Lower Arm", "Right Lower Arm",
    "Left Hand", "Right Hand",
]

HERE = os.path.dirname(os.path.abspath(__file__))
BACKUP_PATH = os.path.join(HERE, "remap_backup.json")


def find_rebocap_pid(explicit=None):
    if explicit:
        return int(explicit)
    procs = frida.get_local_device().enumerate_processes()
    candidates = [p for p in procs if p.name.lower() in ("rebocap.exe", "rebocap")]
    if not candidates:
        raise RuntimeError("rebocap.exe is not running")
    # Prefer the process with the most recent pid if multiple (unlikely).
    return candidates[0].pid


def parse_map(text):
    m = {}
    for part in text.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            a, b = part.split("=", 1)
        elif ":" in part:
            a, b = part.split(":", 1)
        else:
            raise ValueError("bad mapping %r (use src=dst)" % part)
        src, dst = int(a.strip()), int(b.strip())
        if not (0 <= src <= 14 and 0 <= dst <= 14):
            raise ValueError("node IDs must be 0..14: %r" % part)
        m[src] = dst
    return m


def build_payload(action, mapping, outpath, backup_path):
    mapping_json = json.dumps({str(k): int(v) for k, v in mapping.items()})
    payload = r'''
import gc, json, traceback, os
import rebocap_worker
import manager.poseManager as pm
import manager.firmware_manager as fwm
import views.hardware_panel as hp
from PySide6.QtCore import QPointF

OUT = r"""__OUT__"""
BACKUP = r"""__BACKUP__"""
ACTION = "__ACTION__"
MAP = {int(k): int(v) for k, v in json.loads(r"""__MAP__""").items()}

result = {}
try:
    workers = [o for o in gc.get_objects() if isinstance(o, rebocap_worker.RebornCapWorker)]
    poses = [o for o in gc.get_objects() if isinstance(o, pm.PoseManager)]
    fm = [o for o in gc.get_objects() if isinstance(o, fwm.FirmwareManager)]
    panels = [o for o in gc.get_objects() if isinstance(o, hp.HardwarePanel)]
    views = [o for o in gc.get_objects() if isinstance(o, hp.SkeletonView)]
    if not workers:
        raise RuntimeError("RebornCapWorker instance not found (is the app connected?)")
    if not poses:
        raise RuntimeError("PoseManager instance not found")
    worker = workers[0]
    pose = poses[0]
    panel = panels[0] if panels else None
    sv = views[0] if views else None
    current = {int(k): int(v) for k, v in dict(getattr(pose, "replace_config", {}) or {}).items()}

    def snapshot_ui():
        b = {"node_names": None, "node_views": None, "skeleton_replace_config": None, "items": {}}
        if panel is not None:
            b["node_names"] = list(getattr(panel, "node_names", []) or [])
            b["node_views"] = [
                {"name_text": getattr(v, "name_text", None), "label_text": v.name.text()}
                for v in panel.node_views
            ]
        if sv is not None:
            b["skeleton_replace_config"] = dict(getattr(sv, "replace_config", {}) or {})
            for i, it in enumerate(sv.tracker_items):
                b["items"][str(i)] = {
                    "start": [float(it.start.x()), float(it.start.y())],
                    "center": [float(it.center.x()), float(it.center.y())],
                    "replace_id": int(getattr(it, "replace_id", -1)),
                    "visible": bool(it.isVisible()),
                }
        return b

    def apply_ui(mapping):
        if panel is None or sv is None:
            return
        sv.replace_config = dict(mapping)
        for src, dst in mapping.items():
            src, dst = int(src), int(dst)
            if not (0 <= src < 15 and 0 <= dst < 15):
                continue
            si = sv.tracker_items[src]
            di = sv.tracker_items[dst]
            si.replace_id = dst
            si.start = QPointF(di.start)
            si.center = QPointF(di.center)
            try:
                si.update()
            except Exception:
                pass
            try:
                di.setVisible(False)
                di.update()
            except Exception:
                pass
            if panel is not None and len(getattr(panel, "origin_node_names", [])) > dst:
                target_view = panel.node_views[dst]
                target_label = target_view.name.text() or panel.origin_node_names[dst]
                target_name_text = getattr(target_view, "name_text", None) or target_label
                if len(getattr(panel, "node_names", [])) > src:
                    panel.node_names[src] = target_name_text
                v = panel.node_views[src]
                v.name_text = target_name_text
                v.name.setText(target_label)
        try:
            sv.my_scene.update()
        except Exception:
            pass
        try:
            sv.update()
        except Exception:
            pass

    def restore_ui(backup):
        if panel is None or sv is None:
            return
        names = backup.get("node_names") if isinstance(backup, dict) else None
        if names:
            panel.node_names = list(names)
        nvs = backup.get("node_views") if isinstance(backup, dict) else None
        if nvs:
            for i, v in enumerate(panel.node_views):
                if i < len(nvs):
                    v.name_text = nvs[i].get("name_text", getattr(v, "name_text", None))
                    v.name.setText(nvs[i].get("label_text", v.name.text()))
        elif names:
            for i, v in enumerate(panel.node_views):
                if i < len(panel.node_names):
                    v.name_text = panel.node_names[i]
                    v.name.setText(panel.node_names[i])
        sk = backup.get("skeleton_replace_config") if isinstance(backup, dict) else None
        if sk is not None:
            sv.replace_config = {int(k): int(v) for k, v in dict(sk).items()}
        items = backup.get("items") if isinstance(backup, dict) else None
        if items:
            for k, st in items.items():
                i = int(k)
                it = sv.tracker_items[i]
                it.start = QPointF(float(st["start"][0]), float(st["start"][1]))
                it.center = QPointF(float(st["center"][0]), float(st["center"][1]))
                it.replace_id = int(st.get("replace_id", -1))
                try:
                    it.setVisible(bool(st.get("visible", True)))
                except Exception:
                    pass
                try:
                    it.update()
                except Exception:
                    pass
        try:
            sv.my_scene.update()
        except Exception:
            pass
        try:
            sv.update()
        except Exception:
            pass

    if ACTION == "status":
        result = {
            "ok": True,
            "replace_config": current,
            "node_names": list(getattr(panel, "node_names", [])) if panel is not None else [],
            "origin_node_names": list(getattr(panel, "origin_node_names", [])) if panel is not None else [],
            "skeleton_replace_config": dict(getattr(sv, "replace_config", {}) or {}) if sv is not None else None,
            "snapshot": getattr(fm[0], "snapshot", None) if fm else None,
        }
    elif ACTION == "set":
        backup = {"replace_config": current}
        backup.update(snapshot_ui())
        with open(BACKUP, "w", encoding="utf-8") as f:
            json.dump(backup, f, indent=2)
        pose.replace_config = dict(MAP)
        wr = worker.set_replace_nodes(dict(MAP))
        apply_ui(MAP)
        try:
            pose.update_config_call_back("skeleton")
        except Exception:
            pass
        result = {"ok": True, "old": current, "new": MAP, "worker_result": repr(wr), "backup": BACKUP}
    elif ACTION == "clear":
        pose.replace_config = {}
        wr = worker.set_replace_nodes({})
        if sv is not None:
            sv.replace_config = {}
            for i, it in enumerate(sv.tracker_items):
                it.replace_id = -1
                it.setVisible(True)
                try:
                    it.update()
                except Exception:
                    pass
            try:
                sv.my_scene.update()
            except Exception:
                pass
            try:
                sv.update()
            except Exception:
                pass
        result = {"ok": True, "new": {}, "worker_result": repr(wr)}
    elif ACTION == "restore":
        with open(BACKUP, "r", encoding="utf-8") as f:
            backup = json.load(f)
        if isinstance(backup, dict) and "replace_config" in backup:
            old = {int(k): int(v) for k, v in backup["replace_config"].items()}
        else:
            old = {int(k): int(v) for k, v in dict(backup).items()}
        pose.replace_config = dict(old)
        wr = worker.set_replace_nodes(dict(old))
        if isinstance(backup, dict):
            restore_ui(backup)
        try:
            pose.update_config_call_back("skeleton")
        except Exception:
            pass
        result = {"ok": True, "restored": old, "worker_result": repr(wr)}
    else:
        raise RuntimeError("unknown action %r" % ACTION)
except Exception:
    result = {"ok": False, "error": traceback.format_exc()}

with open(OUT, "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
'''
    return (payload.replace("__OUT__", outpath)
                   .replace("__BACKUP__", backup_path)
                   .replace("__ACTION__", action)
                   .replace("__MAP__", mapping_json))


def run_in_app(pid, action, mapping):
    outpath = os.path.join(tempfile.gettempdir(), "rebocap_remap_result.json")
    try:
        os.remove(outpath)
    except OSError:
        pass
    payload = build_payload(action, mapping, outpath, BACKUP_PATH)

    js = r'''
function run() {
    // Temporarily bypass the native source-ID filter in rebocap_update_replace_nodes.
    // The native check accepts sources 5,6,11..14 and skips everything else.
    // Patching the final "ja" to NOPs lets the existing map-write path run for any 0..14 source.
    var py = Process.getModuleByName('python38.dll');
    var pyd = Process.getModuleByName('rebocap_py.pyd');
    var patchAddr = pyd.base.add(0x14a223);
    var expected = [0x0f, 0x87, 0x9e, 0x00, 0x00, 0x00];
    var match = true;
    for (var i = 0; i < 6; i++) {
        if (patchAddr.add(i).readU8() !== expected[i]) match = false;
    }
    var patched = false;
    if (match) {
        Memory.protect(patchAddr, 6, 'rwx');
        for (var i = 0; i < 6; i++) patchAddr.add(i).writeU8(0x90);
        patched = true;
    }

    var ge = new NativeFunction(py.findExportByName('PyGILState_Ensure'), 'int', []);
    var gr = new NativeFunction(py.findExportByName('PyGILState_Release'), 'void', ['int']);
    var rs = new NativeFunction(py.findExportByName('PyRun_SimpleStringFlags'), 'int', ['pointer', 'pointer']);
    var code = %s;
    var s = Memory.allocUtf8String(code);
    var st = ge();
    var r = rs(s, ptr(0));
    gr(st);

    if (patched) {
        for (var i = 0; i < 6; i++) patchAddr.add(i).writeU8(expected[i]);
        Memory.protect(patchAddr, 6, 'r-x');
    }
    send({ok: true, patched: patched, result: r});
}
run();
''' % json.dumps(payload)

    session = frida.attach(pid)
    done = threading.Event()
    messages = []

    def on_message(message, data):
        messages.append(message)
        done.set()

    script = session.create_script(js)
    script.on("message", on_message)
    script.load()
    if not done.wait(20):
        raise RuntimeError("timed out waiting for the Rebocap process")
    try:
        script.unload()
    except Exception:
        pass
    try:
        session.detach()
    except Exception:
        pass

    patch_applied = None
    for msg in messages:
        payload = msg.get("payload") if isinstance(msg, dict) else None
        if isinstance(payload, dict) and "patched" in payload:
            patch_applied = payload["patched"]

    if not os.path.exists(outpath):
        raise RuntimeError("no result file written; messages=%r" % (messages,))
    with open(outpath, "r", encoding="utf-8") as f:
        result = json.load(f)
    if patch_applied is not None:
        result["_native_source_filter_patch_applied"] = patch_applied
    return result


def main():
    ap = argparse.ArgumentParser(description="Rebocap logical replace-node helper")
    ap.add_argument("--pid", type=int, help="rebocap.exe PID (auto-detected if omitted)")
    ap.add_argument("--status", action="store_true", help="show current replace map and node list")
    ap.add_argument("--list", action="store_true", help="print the default node-ID -> body-part table")
    ap.add_argument("--set", metavar="SRC=DST[,SRC=DST...]", help="set arbitrary logical replacements")
    ap.add_argument("--clear", action="store_true", help="clear all replacements")
    ap.add_argument("--restore", action="store_true", help="restore the map saved by the last --set")
    args = ap.parse_args()

    if args.list:
        for i, name in enumerate(NODE_NAMES):
            print("%2d  %s" % (i, name))
        return

    if not any([args.status, args.set, args.clear, args.restore]):
        ap.print_help()
        return

    if args.restore and not os.path.exists(BACKUP_PATH):
        print("No backup found at %s" % BACKUP_PATH)
        raise SystemExit(2)

    pid = find_rebocap_pid(args.pid)
    action = "status"
    mapping = {}
    if args.set:
        action = "set"
        mapping = parse_map(args.set)
    elif args.clear:
        action = "clear"
    elif args.restore:
        action = "restore"

    result = run_in_app(pid, action, mapping)
    print(json.dumps(result, indent=2, ensure_ascii=False))

    if not result.get("ok"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
