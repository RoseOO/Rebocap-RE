# Rebocap Tracker Node-ID -> Body-Part Mapping

This is the logical mapping used by the Rebocap PC application. The index is the tracker node ID reported by the receiver/native core.

## 1. Default/factory mapping

Recovered from the live application (`views.hardware_panel.HardwarePanel.origin_node_names` and `HardwarePanel.get_node_name()`):

| Node ID | Body part |
|---:|---|
| 0 | Waist |
| 1 | Left Upper Leg |
| 2 | Right Upper Leg |
| 3 | Left Lower Leg |
| 4 | Right Lower Leg |
| 5 | Left Foot |
| 6 | Right Foot |
| 7 | Chest |
| 8 | Head |
| 9 | Left Upper Arm |
| 10 | Right Upper Arm |
| 11 | Left Lower Arm |
| 12 | Right Lower Arm |
| 13 | Left Hand |
| 14 | Right Hand |

Node IDs above 14 are invalid in the current UI (`IndexError: list index out of range`). The native API error string also says `node_id must be 0..14`.

## 2. Evidence from the running app

The live `HardwarePanel` object exposes two lists:

```python
origin_node_names = [
    "Waist", "Left Upper Leg", "Right Upper Leg", "Left Lower Leg",
    "Right Lower Leg", "Left Foot", "Right Foot", "Chest", "Head",
    "Left Upper Arm", "Right Upper Arm", "Left Lower Arm",
    "Right Lower Arm", "Left Hand", "Right Hand"
]

node_names = [ ...same length, localized/current display names... ]
```

`HardwarePanel.get_node_name(i)` simply indexes this list:

```python
def get_node_name(self, i):
    return self.node_names[i]
```

The live `FirmwareManager` instance is bound to the same `HardwarePanel` instance as `node_name`, which is how the mapping was queried:

```text
node_name(0) = 'Waist'
node_name(1) = 'Left Upper Leg'
node_name(2) = 'Right Upper Leg'
node_name(3) = 'Left Lower Leg'
node_name(4) = 'Right Lower Leg'
node_name(5) = 'Left Foot'
node_name(6) = 'Right Foot'
node_name(7) = 'Chest'
node_name(8) = 'Head'
node_name(9) = 'Left Upper Arm'
node_name(10) = 'Right Upper Arm'
node_name(11) = 'Left Lower Arm'
node_name(12) = 'Right Lower Arm'
node_name(13) = 'Left Hand'
node_name(14) = 'Right Hand'
```

## 3. Currently connected hardware observed

`data/current_device_info.json` on this machine:

| Node | Name | Battery | RF power | Replace node |
|---:|---|---:|---:|---:|
| 0 | Waist | 3.975 V | 18 | -1 |
| 1 | Left Upper Leg | 3.970 V | 18 | -1 |
| 2 | Right Upper Leg | 3.971 V | 18 | -1 |
| 3 | Left Lower Leg | 3.991 V | 18 | -1 |
| 4 | Right Lower Leg | 3.995 V | 18 | -1 |
| 7 | Chest | 3.975 V | 18 | -1 |

This confirms the app uses the node ID directly as the body-part index. `replace_node = -1` means no replacement mapping is active.

## 4. How the mapping is set / changed

### App-side assignment

- The default list is hard-coded in the app as `HardwarePanel.origin_node_names`.
- The displayed list is `HardwarePanel.node_names` (localized).
- The pose solver receives a `replace_map` dict through the native API:
  - `rebocap_update_replace_nodes`
  - `RebornCapWorker.set_replace_nodes`
- The setting is stored under `node_replace_config` and is passed to the worker/receiver at startup.
- The UI also has a "replace node" workflow (`replace_config`, `tap_assignment_dialog`) and drag/drop sensor assignment. `data/current_device_info.json` records `replace_node` per node.
- So: **node ID → body part is fixed by the 15-entry table by default; the app can remap a logical node to a different body part through the replace-node configuration.**

### Official limitations (important)

From the Rebocap documentation:

- **6-tracker set:**  
  “Trackers have ID numbers on the back, factory-set numbers and positions. **Not modifiable or replaceable**, cannot combine two 6-tracker sets together.”  
  <https://doc.rebocap.com/docs/rebocap-tutorials/6-set-unboxing/>
- **15-tracker set:** only the four arm/hand trackers can be used as replacement sources:  
  - Left Hand (Node 13)
  - Right Hand (Node 14)
  - Left Lower Arm (Node 11)
  - Right Lower Arm (Node 12)
  
  All body parts can be replacement *targets*. Other trackers cannot be dragged.  
  <https://doc.rebocap.com/docs/ui_help_doc/remap>

So the 6-tracker set’s physical IDs/positions are factory-bound, and the supported UI replacement function is intentionally limited to nodes 11–14.

### Native source-ID filter (important)

The native binding for `rebocap_update_replace_nodes` parses **three objects** and builds **two `std::vector<int>` lists**. The wrapper accepts any list, but the native implementation filters entries:

```asm
; source node ID in edx
lea eax, [rdx - 0xb]   ; 11..14
cmp eax, 3
jbe accept
lea eax, [rdx - 5]     ; 5..6
cmp eax, 1
ja  skip               ; everything else is silently ignored
```

So the native worker accepts only source node IDs **5, 6, 11, 12, 13, 14** for logical replacement. Source IDs `0,1,2,3,4,7,8,9,10` are skipped even though the Python wrapper returns success. This is why setting `3=11,4=12` initially produced no change.

The helper now temporarily patches the final `ja` instruction at `rebocap_py.pyd + 0x14A223` to six NOPs, calls `set_replace_nodes`, then restores the original bytes. That makes the native map-write path run for any source 0–14. The patch is in-memory and is reverted after each call.

Even with the filter bypassed, the target body part must be one the current model/solver actually uses. A 6-tracker set only has waist/legs/chest; mapping a source to an arm/hand target such as 11 or 12 may have no visible effect because those joints are not driven by the 6-set model. Use a target that exists in the current set for a visible test (for example `1=2` or `3=4`).

The physical tracker ID is a separate matter from the logical replacement map. Changing the actual ID would require modifying the per-unit OTP/flash registration data, which is not exposed by the app.

### Tracker-side identity

The firmware image is identical for every tracker; there is no per-body-part firmware. The identity is in the per-unit data/registration layer:

- Native core debug fields (strings in `rebocap_py.pyd`):
  ```text
  node_id=
  access_code=
  chip_id_init=
  chip_id=
  flash_error=
  register_check=
  ```
- Native log messages:
  ```text
  node id add suc!!!!!!!!!!!!! %d
  chip id not same, update now:%d
  ```
- Receiver firmware debug string (`host_firm_9`):
  ```text
  host node:%d, otp_addr:%x
  ```
- The native registration code compares a 16-byte chip ID against a stored value (`chip_id_init`) and updates the node record when it differs.

This strongly indicates:

1. Each tracker has a hardware `chip_id` / 16-byte UID and an `access_code`.
2. The receiver/native core registers the tracker and associates it with a logical `node_id` (0–14).
3. The per-unit association is stored outside the firmware image (OTP/flash in the tracker and/or receiver; the receiver debug explicitly mentions an OTP address).
4. The app maps that `node_id` to a body part using the fixed table above, with `node_replace_config` as the override/remap layer.

The exact OTP/flash address and write command are **not yet confirmed** from the current disassembly. The strongest next step is to locate the OTP read/write call in the receiver firmware around the `host node:%d, otp_addr:%x` debug print, or observe `rebocap_update_replace_nodes` during a replace operation.

## 5. Native registration path (packet-level evidence)

The native core (`rebocap_py.pyd`) has a packet dispatcher at RVA `0x484450` that adds/updates a node when a packet arrives.

Key logic from the disassembly:

```asm
; packet byte 0 low nibble == 0xF means "extended ID form"
movzx ebx, byte ptr [r8 + 2]      ; normal node ID byte
movzx eax, byte ptr [r8]
and   al, 0xF
cmp   al, 0xF
jne   .normal
movzx ebx, byte ptr [r8 + 1]      ; extended form: node ID at +1

; valid IDs
cmp   bl, 0xF                     ; 0..14
jb    .valid
cmp   bl, 0xC8                    ; 200 (special/broadcast/host)
je    .valid
```

The same function then looks up/creates a node object in an `unordered_map` keyed by that byte, and dispatches packet-type-specific handlers. The debug print is:

```text
node id add suc!!!!!!!!!!!!! %d
```

The node-state debug dump exposes the `Node` object layout:

| Offset | Field |
|---:|---|
| `+0x00` | `node_id` |
| `+0x04` | `access_code` |
| `+0x08` | `chip_id_init` |
| `+0x0D` | `chip_id` |
| `+0x18C` | `flash_error` |
| `+0x191` | `register_check` |

Other native debug strings confirm the identity/registration model:

```text
chip id not same, update now:%d
chip_id_init=
chip_id=
access_code=
register_check=
```

The receiver firmware (`host_firm_9`) contains:

```text
host node:%d, otp_addr:%x
```

This is the strongest evidence that the per-unit tracker identity is stored in an OTP/flash-backed node record: the receiver logs both the logical node ID and an OTP address when it sets up a host node. The tracker firmware image itself is identical for all units; the per-unit ID/access code is a registration/OTP layer, not compiled into the image.

The 16-byte chip ID comparison is handled in the native function at RVA `0x48D640`; it compares the packet's 16-byte chip ID (`packet+0x1C`) against a stored chip-ID map and logs/updates when it changes.

## 6. Working logical-remap helper

A reversible runtime helper is included at:

```text
tools/rebocap_remap.py
tools/run_remap.bat
tools/README_REMAP.md
```

It attaches to the running `rebocap.exe` via Frida, finds the live `PoseManager` and `RebornCapWorker` objects, temporarily NOPs the native source-ID filter, sets `PoseManager.replace_config`, and calls:

```python
worker.set_replace_nodes(replace_map)
pose.update_config_call_back("skeleton")
```

The native filter patch is restored immediately after the call. The helper reports `_native_source_filter_patch_applied: true` when the expected bytes were found and patched.

The helper also updates the visible UI: the node-list label for a mapped source changes to the target body-part name, the source dot on the 2D body map moves onto the target position, the target dot is hidden, and `SkeletonView.replace_config` is updated. `--restore` restores the labels, dot positions/visibility, and both maps from the `--set` snapshot. This was tested on the running app.

Usage:

```bat
run_remap.bat --status
run_remap.bat --set 3=5
run_remap.bat --set 3=5,7=8
run_remap.bat --restore
run_remap.bat --clear
```

The `--set` command backs up the current map to `tools/remap_backup.json` first. `--restore` puts it back. The helper was tested with a no-op map (`3=3`) and successfully restored to `{}`.

This changes only the **logical** body-part mapping. It does not change the physical tracker ID.

## 7. Physical ID change API (experimental)

While introspecting the live app, another method was found in `drive.pri_driver.ReadUtil`:

```python
ReadUtil.update_node_id(origin_node_id, ch_new_node_id)
```

The surrounding message classes include fields such as:

```text
ch_node_id
target_chip_id
access_code
sign_value
aes_part_data
```

That looks like a **physical node-ID reassignment command** sent over the RF link, with chip-ID/access-code/signature authentication. It is separate from the logical replace map and has not been tested.

The 6-tracker documentation says the factory IDs are “not modifiable or replaceable”, but the runtime API exists. It may be used for factory provisioning or 15-set replacement. Treat it as experimental and potentially one-way until proven otherwise. The next step would be to test it on a spare tracker with a reversible old↔new pair and a way to recover the tracker if it does not respond.

## 8. Practical implications

- Physical trackers are labeled with their default node IDs/body parts.
- Swapping two trackers without using the replace-node feature will make the solver treat them as their old body parts.
- `rebocap_update_replace_nodes` / `node_replace_config` is the supported way to remap a replacement tracker to an existing logical node.
- The firmware does not need to be reflashed to change a tracker's body part; the mapping is a configuration/registration layer on the PC/receiver side.

---

*Data recovered from the live Rebocap application and its cached/native firmware files, 2026-12-04.*
