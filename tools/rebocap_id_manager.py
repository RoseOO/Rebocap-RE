#!/usr/bin/env python3
"""Rebocap Tracker ID Manager (standalone GUI).

Small WinUSB utility to view connected Rebocap trackers, remap their RF node
IDs (normal 0x23 command, verified on firmware v19) and remember each tracker's
chip ID + default node ID so the default IDs can be restored automatically.

Close SlimeVR and the Rebocap app first: only one program should own the dongle.

  python rebocap_id_manager.py
  python rebocap_id_manager.py --probe 5     # headless: list trackers for 5 s
  python rebocap_id_manager.py --state PATH  # override state file

State file: %APPDATA%\\RebocapIDManager\\state.json
"""
from __future__ import annotations

import argparse
import datetime as _dt
import heapq
import json
import os
import struct
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

from rebocap_usb import RebocapDongle

APP_NAME = "RebocapIDManager"
ONLINE_SECONDS = 3.0
WAKE_INTERVAL = 1.5
MIN_WRITE_GAP = 0.03

# Default Rebocap body-part position for each node ID (same mapping as SlimeVR).
NODE_POSITIONS = (
    "Waist", "Left Upper Leg", "Right Upper Leg", "Left Lower Leg", "Right Lower Leg",
    "Left Foot", "Right Foot", "Chest", "Head", "Left Upper Arm", "Right Upper Arm",
    "Left Lower Arm", "Right Lower Arm", "Left Hand", "Right Hand",
)


def position_name(node: int) -> str:
    return NODE_POSITIONS[node] if 0 <= node < len(NODE_POSITIONS) else "Unknown"


# ----------------------------------------------------------------- protocol --
def wrap(body: bytes) -> bytes:
    assert len(body) == 32
    return b"\xea\xea" + body + b"\xaf\xaf"


def crc16_ccitt_false(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def normal_frame(old: int, new: int) -> bytes:
    """Working normal-variant node-ID change frame (0x23 + CRC-16, fw v19)."""
    b = bytearray(32)
    b[0] = 0x23
    b[3] = old & 0xFF
    b[14] = new & 0xFF
    b[15] = (0x23 + sum(b[2:15])) & 0xFF
    data = bytes(b[i] for i in range(30) if i != 1 and not 6 <= i <= 9)
    b[30:32] = crc16_ccitt_false(data).to_bytes(2, "little")
    return wrap(bytes(b))


def wake_frame(seq: int) -> bytes:
    """0x27 dongle-local host-presence heartbeat (target 0xC8, 180 s lease)."""
    b = bytearray(32)
    b[0] = 0x27
    b[2] = 0xC8
    b[3] = 0xC8
    b[4] = seq & 0xFF
    b[5] = (seq >> 8) & 0x7F
    b[12] = 0xB4
    b[13] = 0x00
    return wrap(bytes(b))


# ------------------------------------------------------------------- state ---
def default_state_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME, "state.json")


def load_state(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("trackers"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"version": 1, "trackers": {}}


def save_state(path: str, state: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except OSError:
        pass


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


# ----------------------------------------------------------------- session --
class TrackerSession:
    """Owns the WinUSB dongle: background reader, paced writer, state."""

    def __init__(self, state: dict, state_path: str, log=None):
        self.state = state
        self.state_path = state_path
        self._log_cb = log or (lambda msg: None)
        self._state_lock = threading.RLock()
        self._lock = threading.RLock()
        self._trackers: dict[str, dict] = {}   # chip hex -> runtime info
        self._node_to_chip: dict[int, str] = {}
        self._queue: list[tuple[float, int, bytes]] = []
        self._queue_seq = 0
        self._queue_lock = threading.Lock()
        self._stop = threading.Event()
        self.connected = False
        self.status = "Starting..."
        self._wake_seq = 0
        self._thread = threading.Thread(target=self._run, name="rebocap-session", daemon=True)

    def log(self, msg: str) -> None:
        try:
            self._log_cb(msg)
        except Exception:
            pass

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def set_state_path(self, path: str) -> None:
        self.state_path = path

    # -- outbound frames (paced by reader thread) --
    def send(self, frame: bytes, delay_s: float = 0.0) -> None:
        with self._queue_lock:
            self._queue_seq += 1
            heapq.heappush(self._queue, (time.time() + delay_s, self._queue_seq, frame))

    # -- persistent remember --
    def _remember(self, chip: str, node: int, fw: int | None = None) -> bool:
        with self._state_lock:
            book = self.state.setdefault("trackers", {})
            rec = book.get(chip)
            changed = False
            if rec is None:
                book[chip] = {
                    "default_id": int(node),
                    "last_node": int(node),
                    "first_seen": _now_iso(),
                    "last_seen": _now_iso(),
                    **({"firmware": int(fw)} if fw is not None else {}),
                }
                changed = True
                self.log(f"Remembered new tracker {chip[:8]}... at node {node}; default ID = {node}")
            else:
                if rec.get("last_node") != node:
                    rec["last_node"] = int(node)
                    changed = True
                if fw is not None and rec.get("firmware") != fw:
                    rec["firmware"] = int(fw)
                    changed = True
            if changed:
                save_state(self.state_path, self.state)
        return changed

    def get_default(self, chip: str) -> int | None:
        with self._state_lock:
            rec = self.state.get("trackers", {}).get(chip)
            return int(rec["default_id"]) if rec and "default_id" in rec else None

    def set_default(self, chip: str, node: int) -> None:
        with self._state_lock:
            book = self.state.setdefault("trackers", {})
            rec = book.setdefault(chip, {"last_node": int(node), "first_seen": _now_iso()})
            rec["default_id"] = int(node)
            rec["last_seen"] = _now_iso()
            save_state(self.state_path, self.state)

    # -- snapshot for UI / planner --
    def snapshot(self) -> list[dict]:
        now = time.time()
        with self._lock, self._state_lock:
            book = self.state.get("trackers", {})
            chips = sorted(set(book.keys()) | set(self._trackers.keys()))
            rows = []
            for chip in chips:
                rec = book.get(chip, {})
                rt = self._trackers.get(chip)
                age = (now - rt["last_seen"]) if rt else None
                online = bool(rt and age is not None and age <= ONLINE_SECONDS)
                node = rt["node"] if rt else rec.get("last_node")
                rows.append({
                    "chip": chip,
                    "node": int(node) if node is not None else -1,
                    "default_id": int(rec["default_id"]) if "default_id" in rec else (int(node) if node is not None else -1),
                    "firmware": rt.get("fw") if rt and rt.get("fw") is not None else rec.get("firmware"),
                    "rssi": rt.get("rssi") if rt else None,
                    "age": age,
                    "online": online,
                    "raw_frames": rt.get("frames", 0) if rt else 0,
                })
            rows.sort(key=lambda r: (r["node"] if r["node"] >= 0 else 99, r["chip"]))
            return rows

    def wait_for_chip(self, chip: str, node: int, after: float, timeout: float) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline and not self._stop.is_set():
            with self._lock:
                rt = self._trackers.get(chip)
                if rt is not None and rt["node"] == node and rt["last_seen"] > after:
                    return True
                if rt is not None and rt["node"] == node and rt["last_seen"] >= after:
                    return True
            time.sleep(0.05)
        return False

    def remap(self, chip: str, old: int, new: int, timeout_per_attempt: float = 1.0) -> bool:
        if old == new:
            return True
        frame = normal_frame(old, new)
        for attempt in range(3):
            t0 = time.time()
            self.send(frame)
            if self.wait_for_chip(chip, new, t0, timeout_per_attempt):
                self._remember(chip, new)
                self.log(f"Node ID changed: {chip[:8]}... {old} -> {new}")
                return True
            if self._stop.is_set():
                break
        self.log(f"FAILED to change {chip[:8]}... {old} -> {new} (no confirmation)")
        return False

    # -- reader thread --
    def _parse(self, frame: bytes) -> None:
        if len(frame) < 36 or frame[:2] != b"\xae\xae" or frame[-2:] != b"\xfa\xfa":
            return
        body = frame[2:34]
        t = body[0]
        lo, hi = t & 0x0F, t & 0xF0
        if lo == 9 and hi != 0xE0:
            node = body[2]
            if node > 14:
                return
            chip = body[11:27].hex()
            flags = body[7]
            rssi = struct.unpack_from("<b", body, 8)[0] - 110
            now = time.time()
            old_node = None
            with self._lock:
                rt = self._trackers.get(chip)
                if rt is None:
                    rt = {"node": node, "fw": None, "rssi": rssi, "flags": flags,
                          "last_seen": now, "frames": 0}
                    self._trackers[chip] = rt
                else:
                    if rt["node"] != node:
                        old_node = rt["node"]
                        self.log(f"Tracker {chip[:8]}... moved {old_node} -> {node}")
                        self._node_to_chip.pop(old_node, None)
                    rt["node"] = node
                    rt["rssi"] = rssi
                    rt["flags"] = flags
                    rt["last_seen"] = now
                rt["frames"] += 1
                self._node_to_chip[node] = chip
            self._remember(chip, node)
        elif lo == 9 and hi == 0xE0:
            node = body[2]
            if node > 14:
                return
            fw = struct.unpack_from("<H", body, 23)[0]
            with self._lock:
                chip = self._node_to_chip.get(node)
                if chip:
                    rt = self._trackers.get(chip)
                    if rt is not None:
                        rt["last_seen"] = max(rt["last_seen"], time.time())
                        if rt.get("fw") != fw:
                            rt["fw"] = fw
                            self._remember(chip, rt["node"], fw)
        elif lo == 8:
            # 0x18 / 0x08 / 0x98 live IMU: only refresh last-seen for the node.
            node = body[2]
            if node > 14:
                return
            with self._lock:
                chip = self._node_to_chip.get(node)
                rt = self._trackers.get(chip) if chip else None
                if rt is not None:
                    rt["last_seen"] = time.time()

    def _run(self) -> None:
        while not self._stop.is_set():
            dongle = None
            try:
                dongle = RebocapDongle(read_timeout_ms=40).open()
                self.connected = True
                self.status = "Connected"
                self.log("Dongle connected")
                last_wake = 0.0
                last_write = 0.0
                seq = 0
                while not self._stop.is_set():
                    now = time.time()
                    if now - last_wake >= WAKE_INTERVAL:
                        seq += 1
                        self._wake_seq = seq
                        self.send(wake_frame(seq))
                        last_wake = now
                    # paced write of at most one due frame
                    frame = None
                    if now - last_write >= MIN_WRITE_GAP:
                        with self._queue_lock:
                            if self._queue and self._queue[0][0] <= now:
                                frame = heapq.heappop(self._queue)[2]
                        if frame is not None:
                            dongle.write(frame)
                            last_write = now
                    try:
                        packet = dongle.read(40)
                    except Exception:
                        packet = None
                    if packet:
                        self._parse(packet)
            except Exception as exc:
                self.connected = False
                self.status = f"Dongle unavailable: {exc}"
                if not self._stop.is_set():
                    time.sleep(2.0)
            finally:
                if dongle is not None:
                    try:
                        dongle.close()
                    except Exception:
                        pass
                self.connected = False
                if not self._stop.is_set():
                    self.status = "Dongle unavailable - close SlimeVR/Rebocap app; retrying..."


# ---------------------------------------------------------- restore planner --
def plan_and_restore(session: TrackerSession, log) -> bool:
    """Move every online remembered tracker back to its remembered default ID.

    Uses a free temporary ID to break swaps/cycles and avoids moving a tracker
    onto an ID still held by another remembered tracker.
    """
    snap = session.snapshot()
    if not snap:
        log("No remembered trackers")
        return False
    online = {r["chip"] for r in snap if r["online"]}
    if not online:
        log("No online trackers")
        return False
    default = {r["chip"]: r["default_id"] for r in snap}
    cur = {r["chip"]: r["node"] for r in snap}
    failed: set[str] = set()
    changed = False
    ok_all = True

    def occupancy() -> dict[int, str]:
        return {node: chip for chip, node in cur.items() if node >= 0}

    while True:
        occ = occupancy()
        moved = False
        # 1) direct moves whose target is free
        for chip in sorted(online, key=lambda c: cur.get(c, 99)):
            if chip in failed:
                continue
            target = default.get(chip)
            if target is None or target < 0 or cur.get(chip) == target:
                continue
            holder = occ.get(target)
            if holder is not None and holder != chip:
                continue
            old = cur[chip]
            log(f"Restoring {chip[:8]}... {old} ({position_name(old)}) -> {target} ({position_name(target)})")
            if session.remap(chip, old, target):
                cur[chip] = target
                changed = True
                moved = True
                break
            failed.add(chip)
            ok_all = False
        if moved:
            continue
        # 2) break a cycle/chain by moving one blocked tracker to a free temp ID
        pending = [c for c in online if c not in failed and cur.get(c) != default.get(c)]
        victim = None
        unresolvable = False
        for chip in sorted(pending):
            target = default.get(chip)
            holder = occ.get(target) if target is not None else None
            if holder is None or holder == chip:
                continue
            # If the holder is offline, already failed, or sitting on its own
            # default ID, moving this chip cannot free the target -> give up on it.
            if holder not in online or holder in failed or cur.get(holder) == default.get(holder):
                failed.add(chip)
                ok_all = False
                unresolvable = True
                log(f"Cannot restore {chip[:8]}... to node {target} ({position_name(target)}): "
                    f"held by {holder[:8]}... ({'offline' if holder not in online else 'unmovable'})")
                break
            if victim is None:
                victim = chip
        if unresolvable:
            continue
        if victim is None:
            break
        free = next((i for i in range(15) if i not in occ), None)
        if free is None:
            log("No free temporary node ID to break a swap")
            ok_all = False
            break
        old = cur[victim]
        log(f"Temporary move {victim[:8]}... {old} ({position_name(old)}) -> {free} ({position_name(free)}) (breaks ID swap)")
        if session.remap(victim, old, free):
            cur[victim] = free
            changed = True
        else:
            failed.add(victim)
            ok_all = False
            if len(failed) >= len(online):
                break
    if changed:
        log("Restore defaults finished" if ok_all else "Restore defaults finished with errors")
    else:
        log("All online trackers already at their default IDs" if ok_all else "Restore defaults failed")
    return ok_all


# --------------------------------------------------------------------- GUI ---
class IdManagerApp:
    def __init__(self, root: tk.Tk, session: TrackerSession, state_path: str):
        self.root = root
        self.session = session
        self.state_path = state_path
        self.busy = False
        self.selected_chip: str | None = None
        self.pending_change: tuple[str, int, int] | None = None
        self._log_lines: list[str] = []

        root.title("Rebocap Tracker ID Manager")
        root.geometry("1100x660")
        root.minsize(980, 580)

        top = ttk.Frame(root, padding=(10, 8))
        top.pack(fill="x")
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(top, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Label(top, text="  Close SlimeVR and the Rebocap app before using this tool.",
                  foreground="#a04000").pack(side="left")

        mid = ttk.Frame(root, padding=(10, 0))
        mid.pack(fill="both", expand=True)
        cols = ("node", "position", "chip", "default", "fw", "rssi", "age", "state")
        self.tree = ttk.Treeview(mid, columns=cols, show="headings", selectmode="browse", height=12)
        heads = [
            ("node", "Node ID", 70), ("position", "Position (by ID)", 130),
            ("chip", "Chip ID", 260), ("default", "Default ID", 135),
            ("fw", "Firmware", 70), ("rssi", "RSSI (dBm)", 90), ("age", "Last seen", 90),
            ("state", "State", 190),
        ]
        for key, text, width in heads:
            self.tree.heading(key, text=text)
            self.tree.column(key, width=width, anchor="w" if key in ("chip", "state") else "center")
        ysb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double_click)

        ctl = ttk.LabelFrame(root, text="Selected tracker", padding=(10, 8))
        ctl.pack(fill="x", padx=10, pady=(8, 0))
        self.sel_var = tk.StringVar(value="Select a tracker above")
        ttk.Label(ctl, textvariable=self.sel_var).grid(row=0, column=0, columnspan=8, sticky="w", pady=(0, 6))
        ttk.Label(ctl, text="New node ID (0-14):").grid(row=1, column=0, sticky="w")
        self.new_id_var = tk.StringVar(value="0")
        self.spin = ttk.Spinbox(ctl, from_=0, to=14, width=5, textvariable=self.new_id_var, state="readonly",
                                command=self._update_target_position)
        self.spin.grid(row=1, column=1, padx=(4, 10))
        self.new_id_var.trace_add("write", lambda *_: self._update_target_position())
        self.btn_change = ttk.Button(ctl, text="Change node ID", command=self._arm_change, state="disabled")
        self.btn_change.grid(row=1, column=2, padx=4)
        self.btn_confirm = ttk.Button(ctl, text="Confirm change", command=self._confirm_change, state="disabled")
        self.btn_confirm.grid(row=1, column=3, padx=4)
        self.btn_cancel = ttk.Button(ctl, text="Cancel", command=self._cancel_change, state="disabled")
        self.btn_cancel.grid(row=1, column=4, padx=4)
        self.btn_set_default = ttk.Button(ctl, text="Set default to node", command=self._set_default_from_spin, state="disabled")
        self.btn_set_default.grid(row=1, column=5, padx=(12, 4))
        self.btn_set_current = ttk.Button(ctl, text="Set default = current", command=self._set_default_current, state="disabled")
        self.btn_set_current.grid(row=1, column=6, padx=4)
        self.btn_restore = ttk.Button(ctl, text="Restore default IDs", command=self._restore_defaults)
        self.btn_restore.grid(row=1, column=7, padx=(12, 4))
        self.target_pos_var = tk.StringVar(value="")
        ttk.Label(ctl, textvariable=self.target_pos_var, foreground="#1a4a8a").grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.note_var = tk.StringVar(value="")
        ttk.Label(ctl, textvariable=self.note_var, foreground="#a04000").grid(row=2, column=2, columnspan=6, sticky="w", pady=(6, 0))
        ttk.Label(ctl, text=f"State file: {state_path}", foreground="#666666").grid(
            row=3, column=0, columnspan=8, sticky="w", pady=(4, 0))

        logf = ttk.LabelFrame(root, text="Log", padding=(8, 6))
        logf.pack(fill="both", expand=False, padx=10, pady=(8, 10))
        self.log_text = tk.Text(logf, height=7, state="disabled", wrap="word", font=("Consolas", 9))
        lsy = ttk.Scrollbar(logf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=lsy.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        lsy.pack(side="right", fill="y")

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._refresh)

    # -- logging --
    def log(self, msg: str) -> None:
        line = time.strftime("%H:%M:%S ") + msg
        self._log_lines.append(line)
        if len(self._log_lines) > 400:
            self._log_lines = self._log_lines[-400:]
        try:
            self.root.after(0, self._render_log)
        except Exception:
            pass

    def _render_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("end", "\n".join(self._log_lines[-200:]) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # -- periodic refresh --
    def _refresh(self) -> None:
        try:
            self.status_var.set(self.session.status)
            rows = self.session.snapshot()
            wanted = {r["chip"]: r for r in rows}
            for iid in self.tree.get_children():
                if iid not in wanted:
                    self.tree.delete(iid)
            for chip, r in wanted.items():
                age = r["age"]
                age_txt = "--" if age is None or not r["online"] else f"{age:.1f} s ago"
                state_txt = "Online / streaming" if r["online"] else "Offline / remembered"
                if r["online"] and r["age"] is not None and r["age"] > 1.0:
                    state_txt = f"Online (last {r['age']:.1f}s)"
                node_now = r["node"]
                def_now = r["default_id"]
                vals = (
                    (f"{node_now}" if node_now >= 0 else "--"),
                    (position_name(node_now) if node_now >= 0 else "--"),
                    chip,
                    (f"{def_now} ({position_name(def_now)})" if def_now >= 0 else "--"),
                    (f"v{r['firmware']}" if r["firmware"] else "--"),
                    (f"{r['rssi']}" if r["rssi"] is not None else "--"),
                    age_txt,
                    state_txt,
                )
                if self.tree.exists(chip):
                    self.tree.item(chip, values=vals)
                else:
                    self.tree.insert("", "end", iid=chip, values=vals)
            if self.tree.selection():
                self.selected_chip = self.tree.selection()[0]
            self._update_buttons()
        except Exception:
            pass
        self.root.after(300, self._refresh)

    def _selected_row(self) -> dict | None:
        chip = self.selected_chip
        if not chip:
            return None
        for r in self.session.snapshot():
            if r["chip"] == chip:
                return r
        return None

    def _update_buttons(self) -> None:
        row = self._selected_row()
        online = bool(row and row["online"] and self.session.connected)
        change_ok = online and not self.busy and self.pending_change is None
        for b in (self.btn_change, self.btn_set_default, self.btn_set_current):
            b.configure(state="normal" if change_ok else "disabled")
        confirm_ok = self.pending_change is not None and not self.busy
        for b in (self.btn_confirm, self.btn_cancel):
            b.configure(state="normal" if confirm_ok else "disabled")
        self.btn_restore.configure(state="normal" if not self.busy and self.session.connected else "disabled")
        if row:
            sel = (f"Node {row['node']} ({position_name(row['node'])})  |  chip {row['chip']}  |  "
                   f"default ID {row['default_id']} ({position_name(row['default_id'])})  |  "
                   f"{'online' if row['online'] else 'offline'}")
            self.sel_var.set(sel)
        else:
            self.sel_var.set("Select a tracker above")
        self._update_target_position()

    def _update_target_position(self) -> None:
        try:
            n = int(self.new_id_var.get())
            self.target_pos_var.set(f"Target ID {n} = {position_name(n)}")
        except Exception:
            self.target_pos_var.set("")

    # -- selection / actions --
    def _on_select(self, _event=None) -> None:
        sel = self.tree.selection()
        if sel:
            self.selected_chip = sel[0]
            row = self._selected_row()
            if row:
                self.new_id_var.set(str(max(0, row["node"] if row["node"] >= 0 else 0)))
            self._cancel_change()
            self._update_buttons()

    def _on_double_click(self, _event=None) -> None:
        self._on_select()

    def _arm_change(self) -> None:
        row = self._selected_row()
        if row is None or not row["online"]:
            self.note_var.set("Select an online tracker first")
            return
        try:
            n = int(self.new_id_var.get())
        except ValueError:
            self.note_var.set("Enter a node ID between 0 and 14")
            return
        if n < 0 or n > 14:
            self.note_var.set("Enter a node ID between 0 and 14")
            return
        old = row["node"]
        if n == old:
            self.note_var.set("That is already the tracker's node ID")
            return
        for other in self.session.snapshot():
            if other["chip"] != row["chip"] and other["node"] == n:
                self.note_var.set(f"Node {n} is remembered for another tracker ({other['chip'][:8]}...); choose another ID")
                return
        self.pending_change = (row["chip"], old, n)
        self.note_var.set(
            f"Confirm: change {row['chip'][:8]}... from {old} ({position_name(old)}) "
            f"to {n} ({position_name(n)})? Written permanently to the tracker."
        )
        self._update_buttons()

    def _cancel_change(self) -> None:
        if self.pending_change is not None:
            self.pending_change = None
            self.note_var.set("")
        self._update_buttons()

    def _confirm_change(self) -> None:
        if self.pending_change is None or self.busy:
            return
        chip, old, new = self.pending_change
        self.pending_change = None
        self.note_var.set("")
        self._run_worker(lambda: self._do_remap(chip, old, new))

    def _do_remap(self, chip: str, old: int, new: int) -> None:
        ok = self.session.remap(chip, old, new)
        self._ui_after(lambda: self.note_var.set(
            f"Changed {chip[:8]}... {old} ({position_name(old)}) -> {new} ({position_name(new)})" if ok else
            f"Failed to change {chip[:8]}... {old} ({position_name(old)}) -> {new} ({position_name(new)}); see log"
        ))

    def _set_default_from_spin(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        try:
            n = int(self.new_id_var.get())
        except ValueError:
            return
        if not (0 <= n <= 14):
            self.note_var.set("Enter a node ID between 0 and 14")
            return
        if any(r["chip"] != row["chip"] and r["default_id"] == n for r in self.session.snapshot()):
            self.note_var.set(f"Another remembered tracker already has default ID {n}")
            return
        self.session.set_default(row["chip"], n)
        self.log(f"Default ID for {row['chip'][:8]}... set to {n} ({position_name(n)})")
        self.note_var.set(f"Default ID for {row['chip'][:8]}... set to {n} ({position_name(n)})")

    def _set_default_current(self) -> None:
        row = self._selected_row()
        if row is None or row["node"] < 0:
            return
        if any(r["chip"] != row["chip"] and r["default_id"] == row["node"] for r in self.session.snapshot()):
            self.note_var.set(f"Another remembered tracker already has default ID {row['node']}")
            return
        self.session.set_default(row["chip"], row["node"])
        self.log(f"Default ID for {row['chip'][:8]}... set to current node {row['node']} ({position_name(row['node'])})")
        self.note_var.set(f"Default ID for {row['chip'][:8]}... set to {row['node']} ({position_name(row['node'])})")

    def _restore_defaults(self) -> None:
        if self.busy:
            return
        self.note_var.set("")
        self._run_worker(lambda: plan_and_restore(self.session, self.log))

    def _run_worker(self, fn) -> None:
        self.busy = True
        self._update_buttons()

        def run() -> None:
            try:
                fn()
            except Exception as exc:
                self.log(f"Operation error: {exc}")
            finally:
                def done() -> None:
                    self.busy = False
                    self._update_buttons()
                self._ui_after(done)
        threading.Thread(target=run, daemon=True).start()

    def _ui_after(self, fn) -> None:
        try:
            self.root.after(0, fn)
        except Exception:
            pass

    def _on_close(self) -> None:
        self.session.stop()
        try:
            save_state(self.state_path, self.session.state)
        except Exception:
            pass
        self.root.destroy()


# --------------------------------------------------------------- headless ---
def probe(state_path: str, seconds: float) -> int:
    state = load_state(state_path)
    session = TrackerSession(state, state_path, log=print)
    session.start()
    time.sleep(seconds)
    rows = session.snapshot()
    session.stop()
    print(f"state file: {state_path}")
    if not rows:
        print("No trackers seen. Is the dongle connected and WinUSB-bound?")
        return 1
    for r in rows:
        print(f"node {r['node']:>2} ({position_name(r['node'])})  chip {r['chip']}  "
              f"default {r['default_id']:>2} ({position_name(r['default_id'])})  "
              f"fw {r['firmware'] or '?'}  rssi {r['rssi']}  online={r['online']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Rebocap Tracker ID Manager")
    ap.add_argument("--state", default=default_state_path(), help="state JSON path")
    ap.add_argument("--probe", type=float, default=0, help="headless: list trackers for N seconds and exit")
    args = ap.parse_args()
    if args.probe > 0:
        return probe(args.state, args.probe)
    state = load_state(args.state)
    root = tk.Tk()
    try:
        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except Exception:
        pass
    session = TrackerSession(state, args.state)
    app = IdManagerApp(root, session, args.state)
    session._log_cb = app.log
    session.start()
    root.mainloop()
    session.stop()
    save_state(args.state, session.state)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
