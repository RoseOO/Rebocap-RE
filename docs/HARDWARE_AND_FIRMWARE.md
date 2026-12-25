# Rebocap tracker — hardware and firmware analysis notes

> **Provenance:** This document consolidates an external evidence-based RE investigation
> (another AI analysis) into the Rebocap wireless full-body tracker hardware/firmware,
> supplied with the decrypted firmware and FCC documentation. It is a working research
> brief, not a datasheet: keep **confirmed evidence** separate from **candidate/inference**
> items, and mark anything not independently reproduced. All firmware offsets below are
> **raw file offsets** in `decrypted/firm_19.bin` unless stated otherwise, and are not
> necessarily runtime virtual addresses.

## Device information

- Manufacturer/product: Rebocap
- FCC ID: `2BA35-REBO-P-S-1`
- FCC internal photographs: <https://fccid.io/2BA35-REBO-P-S-1/Internal-Photos/Internal-Photos-6722000>
- Firmware file: `firm_19.bin` (in this repo: `firmware/decrypted/firm_19.bin`)
- Firmware size: 66,985 bytes
- SHA-256: `09f542a73b4480d33b8738b45a6d0449683c6270da7bf9923d4170c05a222867`
- State: firmware already decrypted; no physically disassembled tracker was available at time of analysis.
- Battery: RS602525, 3.7 V, 300 mAh.

## Main processor — Telink TLSR9218A / TLSR9218B (B91 family)

Evidence listed by the analysis:

- Telink logo and QFN48 package visible in FCC photographs.
- Firmware magic `0x544C4E4B` at file offset `0x20`.
- SDK marker `$$$tl_platform_sdk_V4.1.0$$$` at `0x1058C`.
- Architecture string `rv32i2p0_m2p0_f2p0_c2p0_xv5-1p1_xdsp2p0` at `0x44AD`.
- Andes GCC 7.4.0 toolchain evidence.
- Peripheral addresses consistent with Telink B91.

Specifications (B91/TLSR9218 family):

- 32-bit RISC-V, up to 96 MHz, Andes DSP extensions, hardware single-precision FPU.
- 256 KB SRAM (128 KB ILM + 128 KB DLM), 1 MB or 2 MB integrated flash.
- Integrated 2.4 GHz transceiver.
- SPI, I²C, PWM, ADC, UART, USB, SWire and JTAG.
- Datasheet: <https://wiki.telink-semi.cn/doc/ds/DS-TLSR9218-E_Datasheet%20for%20Telink%20Multi-Standard%20Wireless%20SoC%20TLSR9218.pdf>

## Primary IMU — ST LSM6DSR-compatible family (exact variant TBD)

Firmware reads SPI register `0x0F` and checks it returns `0x6B`, identifying an
STMicroelectronics LSM6DSR-compatible IMU.

Candidates (not uniquely established): **LSM6DSR** (leading), LSM6DSRX, ISM330DHCX, ASM330LHHX.

Observed configuration:

- Accelerometer range: ±8 g
- Gyroscope range: ±2000 dps
- Accel + gyro ODR: 1660 Hz
- Hardware FIFO enabled, FIFO watermark 36
- SPI interface

Key firmware offsets:

| Offset | Function |
|---|---|
| `0x58A8` | IMU initialization |
| `0x63AC` | SPI register read |
| `0x6448` | SPI register write |
| `0xB2C8` | initial SPI WHO_AM_I read |
| `0xB304` | Andes `BNEC` comparing returned identifier against `0x6B` |

Datasheets:
- <https://www.st.com/resource/en/datasheet/lsm6dsr.pdf>
- <https://www.st.com/resource/en/datasheet/lsm6dsrx.pdf>
- <https://www.st.com/resource/en/datasheet/ism330dhcx.pdf>

## Magnetometer variants

The firmware supports at least two magnetometer types (internal type identifiers), consistent
with different PCB/component variants. Both variants should not be assumed to be fitted on one board.

### Variant A — internal type `0xA1`

Strong candidate: ST **LIS2MDL** or **IIS2MDC**.

- 7-bit I²C address `0x1E`; 8-bit write address `0x3C`
- WHO_AM_I register `0x4F`, expected identifier `0x40`
- Configuration registers `0x60`, `0x61`, `0x62`
- Six-byte magnetic field output beginning at register `0x68`
- Configuration consistent with 100 Hz operation, temperature compensation, block data update and offset cancellation

Offsets: `0x737C` init; `0x7394` device-ID compare; `0x6C24` magnetic field data read.

Datasheet: <https://www.st.com/resource/en/datasheet/lis2mdl.pdf>

### Variant B — internal type `0xA2`

Strong candidate: MEMSIC **MMC3680KJ** or **MMC3630KJ**.

- 7-bit I²C address `0x30`; 8-bit write address `0x60`
- Product ID register `0x2F`, expected product ID `0x0A`
- Status register `0x07`; control registers `0x08`, `0x09`, `0x0A`
- Six-byte magnetic field output beginning at register `0x00`
- SET/RESET coil commands observed

OTP sequence observed:

1. Write `0x0F` = `0xE1`
2. Write `0x12` = `0x11`
3. Write `0x13` = `0x80`
4. Write `0x0A` = `0x80`
5. Read two bytes from `0x2A`
6. Write `0x0A` = `0x00`

Offsets: `0x7184` init; `0x71A2` product-ID compare; `0x721C–0x7278` OTP calibration sequence; `0x6CC0` magnetic field data read.

Datasheet: <https://datasheet.lcsc.com/szlcsc/1907260933_MEMSIC-MMC3680KJ_C404325.pdf>

### Common sensor functions

| Offset | Function |
|---|---|
| `0x60A0` | I²C single-register write |
| `0x60F4` | I²C register read |
| `0x714C` | magnetometer initialization dispatch |
| `0xBD20–0xBD34` | fallback sequence: attempts MEMSIC then ST magnetometer initialization |

## Radio / RF (from FCC report)

- Proprietary 2.4 GHz FHSS communication
- Frequency range 2402–2480 MHz
- 40 channels with 2 MHz spacing
- Measured 20 dB bandwidth ≈ 2.2 MHz
- Measured transmitter power ≈ +4.76 dBm
- PCB antenna, stated gain −0.58 dBi
- The FCC report contains conflicting channel-count information elsewhere; verify actual channel configuration from firmware.

FCC report: <https://fccid.io/m/3cd58430661b507f6f62a27016418f732beea8f46ddeb05fcbee8a10005800b4.pdf>

## Required further investigation (open checklist)

1. Fully disassemble/decompile with an Andes-compatible RISC-V toolchain (Ghidra 12 + `RISCV:LE:32:AndeStar_v5`).
2. Establish flash/SRAM memory mapping, relocation scheme, startup code and global pointer initialization.
3. Import Telink B91 SDK headers; identify SDK functions via signature matching.
4. Identify exact ST IMU variant via unique registers, configuration sequences, self-test routines and calibration operations.
5. Distinguish MMC3680KJ from MMC3630KJ using OTP behavior, initialization constants and sensitivity calculations.
6. Recover SPI/I²C GPIO assignments, interrupt pins, LED outputs, button inputs and battery-monitoring inputs.
7. Identify any additional external ICs accessed by firmware.
8. Determine sensor fusion algorithm, quaternion representation, filtering, calibration and magnetic-disturbance handling.
9. Establish raw sensor scaling, axis orientation, FIFO format, sampling frequency and timestamps.
10. Document proprietary radio framing, packet structures, channel configuration, tracker addressing, pairing and synchronization for interoperability.
11. Investigate battery charging and power-management circuitry using FCC photographs and firmware GPIO/ADC usage.
12. Produce reconstructed hardware block diagram, tentative BOM, register initialization tables, annotated function map and evidence-based confidence ratings.

## Related notes in this repository

- Protocol, whitening, calibration and power/RF-control findings: [`calibration_protocol.md`](calibration_protocol.md), [`REPORT.md`](REPORT.md), [`DONGLE_NOTES.md`](DONGLE_NOTES.md)
- Firmware packet builder/AHRS analysis: [`decomp_firmware_report.md`](decomp_firmware_report.md)
- Native app core (sensor calibration, frame parsing): [`decomp_native_report.md`](decomp_native_report.md)
- Node-ID authentication and remaining unreadable flash-mapped library (`0x2000xxxx`): [`decomp_nodeid_auth_report.md`](decomp_nodeid_auth_report.md), [`decomp_nodeid_next.md`](decomp_nodeid_next.md)
- Power/wake/orientation/RF power/RGB echo handlers: [`decomp_power_controls.md`](decomp_power_controls.md)
