# Rebocap Logical Remap Helper

This is a **runtime** helper for the Rebocap PC application. It attaches to the running `rebocap.exe` and calls the app's own `RebornCapWorker.set_replace_nodes()` with an arbitrary logical node map.

It does **not** modify any Rebocap files. It is reversible.

## What it does / does not do

- **Does:** change the *logical* body-part mapping used by the pose solver (the same thing the UI drag-and-drop replacement does).
- **Does not:** change the physical tracker/node ID stored on the tracker/receiver. That is a separate OTP/flash/registration layer.

The official UI only allows nodes 11–14 (lower arms/hands) as replacement *sources*.

The native worker also filters sources: it accepts only **5, 6, 11, 12, 13, 14**. Everything else is silently skipped. This helper temporarily patches that filter in `rebocap_py.pyd` (NOPs the `ja` at RVA `0x14A223`), calls `set_replace_nodes`, then restores the original bytes. That is why the helper can set sources like 3/4 at all.

Even with the filter bypassed, the target body part must be one the current model actually uses. A 6-tracker set only has waist/legs/chest, so mapping to arm/hand targets 11/12 may produce no visible change. For a visible test, use a target the set uses: `--set 1=2` or `--set 3=4`.

### UI patch

The helper also updates the visible UI to match the map:

- changes the node-list label for each mapped source node to the target body-part name
- moves the source node's dot on the 2D body map onto the target position
- hides the target dot so the displayed position is unambiguous
- updates `SkeletonView.replace_config` to match the native map

`--restore` restores the list labels, dot positions/visibility, and both replace maps from the `--set` snapshot. This was tested on the running app.

## Requirements

- Rebocap app running and connected to the receiver/trackers.
- Python 3.9+ with `frida` installed:
  ```text
  pip install frida
  ```
  The analysis environment also has a fallback copy under
  `C:\Users\Games\AppData\Local\Temp\opencode\rebocap-fw\pylibs313`.

## Usage

From this folder:

```bat
run_remap.bat --status
run_remap.bat --list
run_remap.bat --set 3=5
run_remap.bat --set 3=5,7=8
run_remap.bat --restore
run_remap.bat --clear
```

Or directly:

```text
python rebocap_remap.py --status
python rebocap_remap.py --set 13=9
```

### Mapping format

`SRC=DST` where both are node/body-part indices from the table:

| ID | Body part |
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

Example: `--set 3=5` means “use the tracker currently reporting as node 3 (Left Lower Leg) as the Left Foot source.”

The helper assumes the app’s `replace_config` direction is `source node -> target body part`, which is what the UI drag-and-drop documentation describes. If a test appears reversed or has no effect, try swapping the pair (`5=3`) and re-check the 3D preview.

### Backup / restore

`--set` saves the current `PoseManager.replace_config` to `remap_backup.json` in this folder before changing it.

- `--restore` puts that map back.
- `--clear` sets an empty map.
- If the app restarts, the replacement map is lost; use `--set` again.

## Safety notes

- Start with one mapping and a low-risk target.
- After remapping, re-run calibration and check the 3D preview before using it in VR.
- If the app behaves oddly, `--restore` or `--clear`, then restart the app.
- This helper uses the app's in-process Python and the app's existing worker handle. It does not patch the executable.

## Related finding

The `drive.pri_driver.ReadUtil` class also exposes:

```python
update_node_id(origin_node_id, ch_new_node_id)
```

That appears to be a **physical** node-ID change command (RF command with chip ID/access code/signature), not just a logical remap. It is not used by this helper. If you want to pursue physical ID changes, that method is the next thing to test, but treat it as experimental and potentially one-way until proven otherwise.
