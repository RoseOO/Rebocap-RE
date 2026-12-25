# Rebocap Firmware Reverse-Engineering Notes

**Targets:** `firm_16`, `host_firm_9` (plus the other cached Rebocap firmware images for comparison)  
**Source directory:** `C:\Program Files (x86)\Rebocap\data\data`  
**Analysis date:** 2026-12-04

---

## 1. TL;DR

Both firmware files were successfully decrypted and unpacked.

| File | Original size | Decrypted image | Version | Architecture |
|---|---:|---:|---:|---|
| `firm_16` | 61,504 B | 89,460 B | 16 | RISC-V RV32 (Andes V5 / Telink TLSR9) |
| `host_firm_9` | 19,824 B | 28,321 B | 9 | RISC-V RV32 (Andes V5 / Telink TLSR9) |

The **tracker/node firmware** and **USB receiver firmware** both run on the **Telink TLSR9 family** of RISC-V SoCs, not ARM Cortex-M.

The exact IMU part on the tracker is **not yet confirmed from code**. The firmware and app support both 6-axis and 9-axis operation, so the tracker uses an IMU with magnetometer support (either a single 9-axis device or a 6-axis IMU + separate magnetometer). This is the main remaining unknown.

---

## 2. What was recovered

- Full plaintext firmware images for:
  - `firm_7`, `firm_15`, `firm_16`, `firm_18`
  - `host_firm_7`, `host_firm_9`
- The outer firmware container format.
- The decryption pipeline used by the Rebocap application.
- The inner firmware image header layout.
- The CPU architecture, compiler/toolchain, SDK family and vendor.
- Receiver USB/device strings and debug strings.
- Firmware-version/update behavior from the app.

Not yet recovered:
- Full function-by-function disassembly of either image.
- Exact tracker IMU part number and schematic/netlist.
- Exact TLSR9 variant (TLSR921x vs TLSR951x) from silicon markings.

---

## 3. Outer container format

Each `firm_*` / `host_firm_*` file starts with a 16-byte little-endian header:

```text
offset  size  field
0x00    4     version / image number
0x04    4     type = 2
0x08    4     blob 1 size
0x0C    4     blob 2 size
0x10    ...   blob 1
...     ...   blob 2
```

Total file size = `16 + blob1_size + blob2_size`.

### Examples

| File | Version | Type | Blob 1 | Blob 2 | Total |
|---|---:|---:|---:|---:|---:|
| `firm_16` | 16 | 2 | 29,296 | 32,192 | 61,504 |
| `host_firm_9` | 9 | 2 | 9,456 | 10,352 | 19,824 |
| `firm_18` | 18 | 2 | 23,072 | 23,600 | 46,688 |
| `firm_7` | 7 | 2 | 19,216 | 22,960 | 42,192 |
| `host_firm_7` | 7 | 2 | 7,456 | 10,992 | 18,464 |

Each blob is encrypted. The first 16 bytes of a blob are the IV; the remainder is ciphertext. The native code uses OpenSSL EVP for the symmetric decryption (consistent with AES-CBC, but the exact EVP cipher was not separately confirmed). After decryption the payload is a **zstd** frame, which decompresses to the final firmware image.

The application-side class is `drive.ddm.DDM` (Nuitka-compiled Python, `drive/ddm.py`), which wraps the native functions:

- `rebocap_py.rebocap_ddm_decrypt_firmware`
- `rebocap_py.rebocap_ddm_encrypt_firmware`
- `rebocap_py.rebocap_ddm_decrypt_v0`
- `rebocap_py.rebocap_ddm_encrypt_v0`

The high-level decode entry point that worked was:

```python
import drive.ddm as ddm
image_bytes, version = ddm.DDM.decode_file_from_bytes(raw_file_bytes)
```

`decode_file_from_bytes` handles the container split, native decryption, zstd decompression and version extraction automatically. It returned exactly `(decrypted_image, version)`.

### Crypto notes

The native key derivation is in `rebocap_py.pyd`:

- wrapper: RVA `0xBF620` (`rebocap_ddm_decrypt_firmware`)
- internal decrypt: RVA `0x24ADD0`
- key derivation: RVA `0x23AE60`
- key material is built as:

```text
pepper + "_" + decimal(int_argument) + "_" + caller_supplied_key
```

The hard-coded pepper extracted from the native module is:

```text
gv%@!88*e%,BE%hard%@sop[adoia#h%zg%#tt#%??%wr%jr
```

The caller-supplied key and integer are provided by the application; this is why the raw file is not decryptable with a single static password. The app’s own `DDM.decode_file_from_bytes()` was used as the decryption oracle. No machine-specific cached tokens are included in this folder.

---

## 4. Inner firmware image format

After decompression, all images start with the same 32-byte header.

### `firm_16` first 64 bytes

```text
25 a0 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 74 5d 01 00 00 00 00 00
4b 4e 4c 54 00 00 3b 17 97 01 08 e0 93 81 81 7d
b7 02 10 80 93 82 02 70 13 03 00 04 a3 80 62 50
```

### `host_firm_9` first 64 bytes

```text
25 a0 00 00 00 00 00 00 00 00 00 00 00 00 00 00
00 00 00 00 00 00 00 00 a1 6e 00 00 00 00 00 00
4b 4e 4c 54 00 00 3b 17 b7 02 14 80 93 82 22 1e
13 03 90 03 23 80 62 00 b7 02 14 80 93 82 62 1e
```

### Header layout

| Offset | Size | Meaning |
|---:|---:|---|
| `0x00` | 4 | magic `0x0000A025` |
| `0x04` | 20 | zero/reserved |
| `0x18` | 4 | total image size (little-endian) |
| `0x1C` | 4 | zero |
| `0x20` | 4 | `TLNK` tag (bytes `4B 4E 4C 54`; little-endian word `0x544C4E4B`) |
| `0x24` | 4 | build/format word (e.g. `0x173B0000`) |
| `0x28` | ... | RISC-V code / vectors |

The size field matches the decrypted file length exactly:

- `firm_16`: `0x00015D74` = 89,460
- `host_firm_9`: `0x00006EA1` = 28,321
- `firm_18`: `0x000101B9` = 65,977

The `TLNK` tag is consistent with Telink firmware tooling.

---

## 5. Hardware identification

### 5.1 SoC / CPU: high confidence

The decrypted `firm_18` and `host_firm_9` images contain these strings:

```text
/cygdrive/d/Jenkins/workspace/build-system-3/source-packages/gcc-7.4.0-riscv-bsp-v5_1_0-branch/libgcc/config/riscv/save-restore.S
/cygdrive/d/Jenkins/workspace/build-system-3/build/build-nds32le-elf-mculib-v5f/build-final-gcc-7.4.0-riscv-bsp-v5_1_0-branch/riscv32-elf/mext-dsp/libgcc
GNU AS 2.32.0
riscv
rv32i2p0_m2p0_f2p0_c2p0_xv5-1p1_xdsp2p0
$$$tl_platform_sdk_V3.9.0$$$
```

Interpretation:

- `rv32i2p0_m2p0_f2p0_c2p0` = 32-bit RISC-V, base integer + multiply/divide + single-precision float + compressed instructions.
- `xv5-1p1` = **Andes AndeStar V5** ISA extension.
- `xdsp2p0` = **Andes DSP** extension.
- `nds32le-elf-mculib-v5f` and `riscv-bsp-v5_1_0` = **Andes Technology** RISC-V toolchain/BSP.
- `tl_platform_sdk_V3.9.0` = **Telink `tl_platform_sdk` version 3.9.0**.
- Telink’s `tl_platform_sdk` V3.9.0 targets the **TLSR921x / TLSR951x** family.

**Conclusion:** the device is a **Telink TLSR9-series SoC** with an **AndesCore V5 RISC-V** CPU. The most likely parts are **TLSR9218** / **TLSR9518** (2.4 GHz radio, RISC-V, OTP, USB on the receiver variant). The exact silicon variant needs a package marking/teardown to confirm.

### 5.2 Memory / peripheral map observed in code

From the RISC-V reset/startup code:

- `0x80100000` range = peripheral registers
- `0x80140000` range = USB controller registers
- `0xE0000000` = instruction/local memory (ILM) target of the startup copy
- `0xE0080000` = data/RAM region / global pointer area

The reset vector at image offset `0x28` sets up `gp`, `sp`, `mtvec`, copies sections to `0xE0000000`/`0xE0080000`, then runs the main firmware. This is a typical Telink TLSR9 boot layout.

### 5.3 USB receiver (`host_firm_9`)

The receiver image contains clear USB and RF debug strings:

```text
WINUSB
rebocap_rx_v1
RebocapRX
JXQ Ltd, Co
USB[%d]: h_conn=0x%02x mdev=0x%02x irq_sta=0x%02x ctrl=0x%02x ram=0x%02x cfg=%d
ANA_0b(dp_pull)=0x%02x  ANA_7d(usb_pwr)=0x%02x  swire=0x%02x
v: usb init done: %d
host node:%d, otp_addr:%x
done init!
sync:%u %u %u diff:%u %u %u
v: rx len=%d
v: force clr busy
v: ack sent
MSFT100T
vendor out range
```

This identifies the receiver as:

- A **USB 2.0 Full-Speed vendor device**
- Enumeration name/product string: **`RebocapRX`**
- Firmware build name: **`rebocap_rx_v1`**
- USB manufacturer string: **`JXQ Ltd, Co`**
- Uses the **WINUSB** driver (Microsoft OS descriptor `MSFT100`)
- Uses **OTP** for per-unit data (`otp_addr`)
- 2.4 GHz proprietary link to the trackers (`sync`, `rx len`, `ack`)
- Telink `swire` debug interface present
- USB analog register diagnostics (`ANA_0b`, `ANA_7d`)

This is a custom Telink TLSR9 USB dongle/receiver, not an off-the-shelf USB-UART bridge.

### 5.4 Trackers (`firm_16`, etc.)

The tracker images contain the same RISC-V/TLSR9 toolchain/SDK evidence. `firm_16` is a stripped build (very few human-readable strings); `firm_18` contains the toolchain strings above.

Observed tracker behavior from the app logs and config:

- Wireless 2.4 GHz nodes with IDs `0..4` and `7` (waist, upper/lower legs, chest, etc.).
- Battery voltage around `3.97 V` (single Li-ion / LiPo cell).
- RGB LED per node (`rgb` config), RF power level, anti-magnetic mode.
- Magnetometer-based calibration (`mag_apose`, `mag_tpose`, `uT` values in logs).
- App supports 6-axis and 9-axis modes (`six_axis_output_nodes`, `use_new_nine_axis`, `use_new_six_axis`).
- App firmware versions cached for trackers: `7`, `15`, `16`, `18`; receiver: `7`, `9`.

**IMU part: not confirmed.** The evidence points to a 9-axis-capable IMU, but the firmware does not expose a human-readable sensor name. The likely candidates are common 9-axis parts used in this class of tracker (ICM-20948, BMI270+BMM150, LSM9DS1, etc.); this needs board-level confirmation or deeper register-level driver analysis.

The app's own `data/data/data_hh` and `cache_sensor_calibrate_data.pkl` contain magnetometer/IMU calibration data but did not expose a sensor model string.

### 5.6 Node ID → body-part mapping

The complete 15-slot mapping and the replace/remap mechanism are documented separately in [`NODE_ID_MAPPING.md`](NODE_ID_MAPPING.md). Summary:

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

The app maps node ID → body part with the fixed `HardwarePanel.origin_node_names` list. Per-unit tracker identity is handled separately (`chip_id` / `access_code` / `node_id`, with a receiver debug mention of `otp_addr`), and the app can remap a logical node through `node_replace_config` / `rebocap_update_replace_nodes`.

**Official limitation:** Rebocap documents the 6-tracker set as factory-set IDs/positions, “not modifiable or replaceable”, and the 15-tracker set only allows nodes 11–14 (lower arms/hands) to be used as replacement sources. See `NODE_ID_MAPPING.md` for the exact quotes and the native-API caveat.

A reversible runtime helper for arbitrary logical remapping is included at `tools/rebocap_remap.py` / `tools/run_remap.bat`; it calls the app’s live `RebornCapWorker.set_replace_nodes()` and backs up the previous map before changes.

### 5.5 External confirmation sources

FCC filing for the Rebocap product:

- FCC ID: **`2BA35-REBO-P-S-1`**
- Grantee: **Shenwei Ruowo (Suzhou) Technology Co., LTD**
- Frequency: 2402–2480 MHz, 15C spread-spectrum transmitter
- FCC application ID: `Ymwu7SrTiHuea2ETn54Qfw==`
- Internal photos / test reports are in the FCC OET exhibit list.

The FCC internal photos would be the fastest way to confirm the exact SoC package marking and the IMU part. They were not downloadable from this environment (Akamai/Cloudflare blocked the attachment endpoints).

---

## 6. Firmware version / update behavior observed

From the application logs and `FirmwareManager` state:

- Tracker nodes were updated from v7/v16 to **v18**.
- Receiver was updated to **v9**.
- The app keeps multiple firmware versions cached:
  - trackers: `[18, 16, 15, 7]`
  - receivers: `[9, 7]`
- After a tracker update, the app expects the trackers to restart automatically.
- After a receiver update, the app asks the user to replug the receiver.
- The receiver firmware is applied through the USB/WINUSB interface; tracker firmware is pushed over the 2.4 GHz link.

The presence of separate v16 and v18 tracker images may indicate different hardware revisions or a newer sensor/algorithm build. `firm_18` contains the visible Telink/Andes toolchain strings; `firm_16` is stripped.

---

## 7. Contents of this folder

```text
rebocap/
├─ REPORT.md                      <- this file
├─ NODE_ID_MAPPING.md             <- tracker ID -> body part mapping / remap notes
├─ original/                      <- untouched encrypted firmware files
│  ├─ firm_7
│  ├─ firm_15
│  ├─ firm_16
│  ├─ firm_18
│  ├─ host_firm_7
│  └─ host_firm_9
├─ decrypted/                     <- plaintext firmware images
│  ├─ firm_7.bin
│  ├─ firm_15.bin
│  ├─ firm_16.bin
│  ├─ firm_18.bin
│  ├─ host_firm_7.bin
│  └─ host_firm_9.bin
├─ analysis/
│  ├─ hashes.txt                  <- SHA-256 for every original/decrypted file
│  ├─ decode_log.txt              <- decode results / tuple structure
│  ├─ strings_firm_16.txt
│  ├─ strings_host_firm_9.txt
│  ├─ strings_*.txt               <- all extracted strings per image
│  ├─ strings_filtered.txt        <- keyword-filtered hardware/string hits
│  ├─ app_ddm_signatures.txt      <- DDM method names/signatures from the live app
│  ├─ app_firmware_modules.txt    <- firmware-related modules found in the app
│  ├─ app_firmware_manager.txt    <- FirmwareManager state/version info
│  ├─ disasm_key_derivation.txt   <- native key-derivation disassembly
│  └─ disasm_peripheral_scan.txt  <- RISC-V peripheral/memory-map scan
└─ tools/
   ├─ rebocap_remap.py            <- runtime logical replace-node helper
   ├─ run_remap.bat               <- launcher for the helper
   ├─ README_REMAP.md             <- usage / safety notes for the helper
   ├─ decode_all.py               <- Frida-based decoder using the app's own DDM class
   ├─ bruteforce_decrypt.py       <- early direct-native decrypt experiment
   ├─ find_pyd_xrefs.py           <- native string/xref finder
   └─ pdata_funcs.py              <- PE .pdata function-boundary helper
```

---

## 8. Reproducing the decryption

The reliable method was to run the application’s own Python code through Frida and call:

```python
import drive.ddm as ddm
raw = open(r"C:\Program Files (x86)\Rebocap\data\data\firm_16", "rb").read()
image, version = ddm.DDM.decode_file_from_bytes(raw)
open("firm_16.bin", "wb").write(image)
```

`tools/decode_all.py` automates this against a running `rebocap.exe` process. It requires:

- the official Rebocap installation (for `rebocap_py` and `drive.ddm`)
- the app running
- Python 3.13 + `frida` (or adapt the injection code to another Frida host)

No Rebocap license keys or machine-specific cache tokens are needed for the final `decode_file_from_bytes()` path; the application handles them internally.

---

## 9. Confidence / limitations

| Finding | Confidence | Notes |
|---|---:|---|
| Firmware container format | High | Verified against six files |
| IV + encrypted zstd payload | High | Decryption via app succeeds; DDM uses zstd |
| RISC-V RV32 / Andes V5 | High | ISA string + toolchain paths |
| Telink TLSR9 family | High | `tl_platform_sdk_V3.9.0`, `TLNK` tag, `swire`, USB/vendor debug |
| Exact TLSR921x vs 951x | Medium | SDK says TLSR921x/951x; package marking needed |
| USB receiver = `RebocapRX` | High | USB/product strings |
| Tracker = 2.4 GHz IMU node | High | App behavior + firmware |
| Exact IMU part number | **Low / unknown** | Not exposed in strings; requires teardown or deeper driver RE |
| Board schematic / pinout | Not recovered | — |

---

## 10. Suggested next steps

1. Obtain the FCC internal photos for `2BA35-REBO-P-S-1` (or open the tracker) and read the SoC and IMU package markings.
2. Load `firm_16.bin` / `firm_18.bin` into Ghidra with the RISC-V RV32 processor and base address `0xE0000000` (or `0` for the reset/ROM view) to map the IMU driver.
3. Search the tracker image for I2C/SPI transactions and WHO_AM_I reads; the sensor address/ID will identify the IMU.
4. Compare `firm_16` vs `firm_18` to see whether the sensor driver or board revision changed.

---

*Generated from local reverse engineering of the installed Rebocap application and its cached firmware files.*
