#!/usr/bin/env python3
"""
Minimal WinUSB access to the Rebocap RX dongle (VID_248A:PID_8002, "rebocap_rx_v1").

No Rebocap software or drivers beyond the stock Windows WinUSB binding are
required.  The dongle exposes a single vendor-class interface with two bulk
endpoints:

    EP 0x84 (IN)   - 36-byte RF frames (0xAE 0xAE ... 0xFA 0xFA)
    EP 0x05 (OUT)  - host -> dongle commands

This module only handles the USB plumbing (enumeration, overlapped bulk I/O).
Protocol decoding lives in the callers/tools.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import time
import uuid
from typing import Optional

REBOCAP_VID = 0x248A
REBOCAP_PID = 0x8002

EP_IN = 0x84
EP_OUT = 0x05

# GUID_DEVINTERFACE_USB_DEVICE
GUID_DEVINTERFACE_USB_DEVICE = "a5dcbf10-6530-11d2-901f-00c04fb951ed"

FILE_FLAG_OVERLAPPED = 0x40000000
ERROR_IO_PENDING = 997
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
INFINITE = 0xFFFFFFFF


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    def __init__(self, text: str):
        u = uuid.UUID(text)
        self.Data1 = u.time_low
        self.Data2 = u.time_mid
        self.Data3 = u.time_hi_version
        self.Data4[:] = u.bytes[8:]


class SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("InterfaceClassGuid", GUID),
        ("Flags", wt.DWORD),
        ("Reserved", ctypes.c_void_p),
    ]


class SP_DEVICE_INTERFACE_DETAIL_DATA_W(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("DevicePath", wt.WCHAR * 512)]


class USB_INTERFACE_DESCRIPTOR(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_ubyte),
        ("bDescriptorType", ctypes.c_ubyte),
        ("bInterfaceNumber", ctypes.c_ubyte),
        ("bAlternateSetting", ctypes.c_ubyte),
        ("bNumEndpoints", ctypes.c_ubyte),
        ("bInterfaceClass", ctypes.c_ubyte),
        ("bInterfaceSubClass", ctypes.c_ubyte),
        ("bInterfaceProtocol", ctypes.c_ubyte),
        ("iInterface", ctypes.c_ubyte),
    ]


class WINUSB_PIPE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PipeType", ctypes.c_int),
        ("PipeId", ctypes.c_ubyte),
        ("MaximumPacketSize", ctypes.c_ushort),
        ("Interval", ctypes.c_ubyte),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


_setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
_winusb = ctypes.WinDLL("winusb", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setupapi.SetupDiGetClassDevsW.argtypes = [ctypes.POINTER(GUID), wt.LPCWSTR, wt.HWND, wt.DWORD]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), wt.DWORD, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA)
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p, wt.DWORD,
    ctypes.POINTER(wt.DWORD), ctypes.c_void_p,
]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]

_kernel32.CreateFileW.restype = wt.HANDLE
_kernel32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
_kernel32.CreateEventW.restype = wt.HANDLE
_kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR]
_kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel32.WaitForSingleObject.restype = wt.DWORD
_kernel32.GetOverlappedResult.argtypes = [wt.HANDLE, ctypes.POINTER(OVERLAPPED), ctypes.POINTER(wt.DWORD), wt.BOOL]
_kernel32.GetOverlappedResult.restype = wt.BOOL
_kernel32.ResetEvent.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.argtypes = [wt.HANDLE]
_kernel32.CloseHandle.restype = wt.BOOL
_kernel32.GetLastError.restype = wt.DWORD

_winusb.WinUsb_Initialize.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HANDLE)]
_winusb.WinUsb_Initialize.restype = wt.BOOL
_winusb.WinUsb_Free.argtypes = [wt.HANDLE]
_winusb.WinUsb_Free.restype = wt.BOOL
_winusb.WinUsb_QueryInterfaceSettings.argtypes = [wt.HANDLE, ctypes.c_ubyte, ctypes.POINTER(USB_INTERFACE_DESCRIPTOR)]
_winusb.WinUsb_QueryInterfaceSettings.restype = wt.BOOL
_winusb.WinUsb_QueryPipe.argtypes = [wt.HANDLE, ctypes.c_ubyte, ctypes.c_ubyte, ctypes.POINTER(WINUSB_PIPE_INFORMATION)]
_winusb.WinUsb_QueryPipe.restype = wt.BOOL
_winusb.WinUsb_ReadPipe.argtypes = [wt.HANDLE, ctypes.c_ubyte, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG), ctypes.POINTER(OVERLAPPED)]
_winusb.WinUsb_ReadPipe.restype = wt.BOOL
_winusb.WinUsb_WritePipe.argtypes = [wt.HANDLE, ctypes.c_ubyte, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG), ctypes.POINTER(OVERLAPPED)]
_winusb.WinUsb_WritePipe.restype = wt.BOOL
_winusb.WinUsb_AbortPipe.argtypes = [wt.HANDLE, ctypes.c_ubyte]
_winusb.WinUsb_AbortPipe.restype = wt.BOOL
_winusb.WinUsb_ResetPipe.argtypes = [wt.HANDLE, ctypes.c_ubyte]
_winusb.WinUsb_ResetPipe.restype = wt.BOOL


def find_rebocap_paths() -> list[str]:
    """Return WinUSB-accessible device interface paths for Rebocap RX dongles."""
    g = GUID(GUID_DEVINTERFACE_USB_DEVICE)
    DIGCF_PRESENT, DIGCF_DEVICEINTERFACE = 0x2, 0x10
    h = _setupapi.SetupDiGetClassDevsW(ctypes.byref(g), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if h in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    out: list[str] = []
    try:
        i = 0
        while True:
            did = SP_DEVICE_INTERFACE_DATA()
            did.cbSize = ctypes.sizeof(did)
            if not _setupapi.SetupDiEnumDeviceInterfaces(h, None, ctypes.byref(g), i, ctypes.byref(did)):
                break
            req = wt.DWORD()
            _setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(did), None, 0, ctypes.byref(req), None)
            buf = ctypes.create_string_buffer(req.value)
            det = ctypes.cast(buf, ctypes.POINTER(SP_DEVICE_INTERFACE_DETAIL_DATA_W))
            # Windows expects cbSize of the fixed header (8 on x64, 6 on x86),
            # not the size of our oversized buffer struct.
            det.contents.cbSize = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
            if _setupapi.SetupDiGetDeviceInterfaceDetailW(h, ctypes.byref(did), buf, req.value, ctypes.byref(req), None):
                path = det.contents.DevicePath
                low = path.lower()
                if f"vid_{REBOCAP_VID:04x}" in low and f"pid_{REBOCAP_PID:04x}" in low:
                    out.append(path)
            i += 1
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(h)
    return out


class RebocapDongle:
    """Open WinUSB handle to a Rebocap RX dongle and do bulk transfers on its two endpoints."""

    def __init__(self, path: Optional[str] = None, read_timeout_ms: int = 500):
        self.path = path
        self.read_timeout_ms = read_timeout_ms
        self._file = None
        self._winusb = None
        self._event = None
        self._pipes: list[tuple[int, int, int]] = []

    def open(self) -> "RebocapDongle":
        paths = [self.path] if self.path else find_rebocap_paths()
        if not paths:
            raise OSError("No Rebocap RX dongle found (VID_248A:PID_8002)")
        last_err = 0
        for p in paths:
            h = _kernel32.CreateFileW(
                p,
                0x80000000 | 0x40000000,  # GENERIC_READ | GENERIC_WRITE
                0x1 | 0x2,                # FILE_SHARE_READ | FILE_SHARE_WRITE
                None,
                3,                        # OPEN_EXISTING
                FILE_FLAG_OVERLAPPED,
                None,
            )
            if h == wt.HANDLE(-1).value:
                last_err = _kernel32.GetLastError()
                continue
            wu = wt.HANDLE()
            if not _winusb.WinUsb_Initialize(h, ctypes.byref(wu)):
                last_err = _kernel32.GetLastError()
                _kernel32.CloseHandle(h)
                continue
            self.path, self._file, self._winusb = p, h, wu
            self._event = _kernel32.CreateEventW(None, True, False, None)
            self._pipes = []
            for j in range(4):
                ifs = USB_INTERFACE_DESCRIPTOR()
                ifs.bLength = ctypes.sizeof(ifs)
                if not _winusb.WinUsb_QueryInterfaceSettings(wu, j, ctypes.byref(ifs)):
                    break
                for k in range(ifs.bNumEndpoints):
                    pi = WINUSB_PIPE_INFORMATION()
                    if _winusb.WinUsb_QueryPipe(wu, j, k, ctypes.byref(pi)):
                        self._pipes.append((pi.PipeId, pi.PipeType, pi.MaximumPacketSize))
            return self
        raise OSError(f"Could not open Rebocap dongle (last error {last_err})")

    @property
    def pipes(self) -> list[tuple[int, int, int]]:
        return list(self._pipes)

    def _bulk(self, pipe: int, data, timeout_ms: int) -> Optional[bytes]:
        if self._winusb is None:
            raise RuntimeError("dongle is not open")
        buf = ctypes.create_string_buffer(bytes(data), len(data)) if data is not None else ctypes.create_string_buffer(4096)
        size = len(data) if data is not None else 4096
        ov = OVERLAPPED()
        ov.hEvent = self._event
        _kernel32.ResetEvent(self._event)
        transferred = wt.ULONG(0)
        ctypes.set_last_error(0)
        if data is None:
            ok = _winusb.WinUsb_ReadPipe(self._winusb, pipe, buf, size, ctypes.byref(transferred), ctypes.byref(ov))
        else:
            ok = _winusb.WinUsb_WritePipe(self._winusb, pipe, buf, size, ctypes.byref(transferred), ctypes.byref(ov))
        if not ok:
            err = _kernel32.GetLastError()
            if err != ERROR_IO_PENDING:
                return None
            w = _kernel32.WaitForSingleObject(self._event, timeout_ms)
            if w != WAIT_OBJECT_0:
                _winusb.WinUsb_AbortPipe(self._winusb, pipe)
                return None
            if not _kernel32.GetOverlappedResult(self._winusb, ctypes.byref(ov), ctypes.byref(transferred), False):
                return None
        else:
            _kernel32.GetOverlappedResult(self._winusb, ctypes.byref(ov), ctypes.byref(transferred), False)
        return buf.raw[: transferred.value]

    def read(self, timeout_ms: Optional[int] = None) -> Optional[bytes]:
        """Read one bulk packet from EP 0x84; returns None on timeout."""
        return self._bulk(EP_IN, None, self.read_timeout_ms if timeout_ms is None else timeout_ms)

    def write(self, data: bytes, timeout_ms: int = 500) -> Optional[bytes]:
        """Write one bulk packet to EP 0x05 (host -> dongle command)."""
        return self._bulk(EP_OUT, data, timeout_ms)

    def close(self) -> None:
        if self._winusb is not None:
            _winusb.WinUsb_Free(self._winusb)
            self._winusb = None
        if self._file is not None:
            _kernel32.CloseHandle(self._file)
            self._file = None
        if self._event is not None:
            _kernel32.CloseHandle(self._event)
            self._event = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *exc):
        self.close()
