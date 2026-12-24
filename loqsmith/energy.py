# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Lenovo's Energy Management driver (\\\\.\\EnergyDrv): battery charge mode, Fn lock and
the white keyboard backlight.

Every request is one 32-bit value sent with DeviceIoControl to one of three control
codes. Only the exact requests listed in allowed() are ever sent, reads and writes
alike; anything else raises ValueError before it reaches the driver. The codes and
values are the ones Lenovo Legion Toolkit (GPL-3.0) uses; the reads were checked on a
LOQ 15ARP9 (BIOS PQCN31WW) with probe_daily.py, and every write is read back.

Battery: 0x03/0x05 turn conservation on/off, 0x07/0x08 turn rapid charge on/off. Each
mode first turns the other one off, so the two are never on together.
"""
import contextlib
import struct

DEVICE = r"\\.\EnergyDrv"
BATTERY = 0x831020F8
SETTINGS = 0x831020E8
KEYBOARD = 0x83102144

BATTERY_READ = 0xFF
BATTERY_COMMANDS = {
    "conservation": (0x08, 0x03),   # rapid charge off, conservation on
    "normal": (0x05, 0x08),         # conservation off, rapid charge off
    "rapid": (0x05, 0x07),          # conservation off, rapid charge on
}
BATTERY_MODES = tuple(BATTERY_COMMANDS)

SETTINGS_READ = 0x2
FN_LOCK_ON, FN_LOCK_OFF = 0xE, 0xF

KB_READ_CAPABILITY, KB_READ_STATUS, KB_WRITE_STATUS = 0x1, 0x2, 0x3
KB_LEVEL_SHIFT = 16
U32 = 0xFFFFFFFF


# ---- decoding -------------------------------------------------------------------

def battery_mode(raw: int) -> str:
    if raw & 0x20:
        return "conservation"
    if raw & 0x04:
        return "rapid"
    return "normal"


def fn_lock(raw: int) -> bool:
    return bool(raw >> 10 & 1)


def kb_max_level(capability: int) -> int | None:
    return capability >> 1 if capability & 1 else None


def kb_level(status: int) -> int | None:
    return (status & 0xF) >> 1 if status & 1 else None


def _kb_guard(capability: int) -> int:
    return ((capability & ~1) << 3) & U32


def kb_status_request(capability: int) -> int:
    return (_kb_guard(capability) | KB_READ_STATUS) & U32


def kb_write_request(capability: int, level: int) -> int:
    return (_kb_guard(capability) | (level << KB_LEVEL_SHIFT) | KB_WRITE_STATUS) & U32


# ---- the allowlist ----------------------------------------------------------------

def allowed(code: int, value: int, kb_capability: int | None = None) -> bool:
    if code == BATTERY:
        return value == BATTERY_READ or value in {v for cmd in BATTERY_COMMANDS.values()
                                                  for v in cmd}
    if code == SETTINGS:
        return value in (SETTINGS_READ, FN_LOCK_ON, FN_LOCK_OFF)
    if code == KEYBOARD:
        if value == KB_READ_CAPABILITY:
            return True
        top = kb_max_level(kb_capability) if kb_capability is not None else None
        if top is None:
            return False      # status and writes need a valid capability first
        return value == kb_status_request(kb_capability) or any(
            value == kb_write_request(kb_capability, lv) for lv in range(top + 1))
    return False


def _ioctl(handle, code: int, value: int) -> int:  # pragma: no cover - Windows only
    import win32file
    try:
        out = win32file.DeviceIoControl(handle, code, struct.pack("<I", value), 4)
    except OverflowError:  # pywin32 builds that read the code as a signed 32-bit int
        out = win32file.DeviceIoControl(handle, code - (1 << 32), struct.pack("<I", value), 4)
    return int.from_bytes(bytes(out)[:4], "little")


class EnergyDriver:
    """`transport(code, value) -> int` does the actual request; tests pass a fake."""

    def __init__(self, transport=None):
        self._transport = transport
        self._handle = None
        self.kb_capability: int | None = None

    def _send_raw(self, code: int, value: int) -> int:
        if self._transport is not None:
            return self._transport(code, value)
        if self._handle is None:  # pragma: no cover - Windows only
            import win32file
            self._handle = win32file.CreateFile(
                DEVICE, 0x0001 | 0x0002,                 # FILE_READ_DATA | FILE_WRITE_DATA
                win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE, None,
                win32file.OPEN_EXISTING, win32file.FILE_ATTRIBUTE_NORMAL, None)
        try:
            return _ioctl(self._handle, code, value)
        except Exception:
            # Windows can replace the driver while LOQsmith runs: open it again next time
            with contextlib.suppress(Exception):
                self.close()
            raise

    def send(self, code: int, value: int) -> int:
        if not allowed(code, value, self.kb_capability):
            raise ValueError(f"refusing to send 0x{value:X} to driver code 0x{code:X}: "
                             "not one of LOQsmith's known requests")
        return self._send_raw(code, value)

    # reads
    def battery_mode(self) -> str:
        return battery_mode(self.send(BATTERY, BATTERY_READ))

    def fn_lock(self) -> bool:
        return fn_lock(self.send(SETTINGS, SETTINGS_READ))

    def kb_capability_read(self) -> int | None:
        cap = self.send(KEYBOARD, KB_READ_CAPABILITY)
        self.kb_capability = cap if kb_max_level(cap) is not None else None
        return self.kb_capability

    def kb_max(self) -> int | None:
        if self.kb_capability is None:
            self.kb_capability_read()
        return kb_max_level(self.kb_capability) if self.kb_capability is not None else None

    def kb_level(self) -> int | None:
        if self.kb_max() is None:
            return None
        return kb_level(self.send(KEYBOARD, kb_status_request(self.kb_capability)))

    # writes
    def set_battery_mode(self, mode: str) -> None:
        for value in BATTERY_COMMANDS[mode]:
            self.send(BATTERY, value)

    def set_fn_lock(self, on: bool) -> None:
        self.send(SETTINGS, FN_LOCK_ON if on else FN_LOCK_OFF)

    def set_kb_level(self, level: int) -> None:
        top = self.kb_max()
        if top is None or not 0 <= level <= top:
            raise ValueError(f"keyboard backlight level must be 0-{top}")
        self.send(KEYBOARD, kb_write_request(self.kb_capability, level))

    def close(self) -> None:  # pragma: no cover - Windows only
        if self._handle is not None:
            try:
                self._handle.Close()
            finally:
                self._handle = None
