# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Built-in screen refresh rate (60 / 144 Hz on a LOQ 15ARP9).

This is an ordinary Windows display setting, so the app changes it itself, as the
signed-in user: no admin rights and no service involved (a SYSTEM service could not
change the user's display anyway). It is not written to the hardware journal.

The built-in panel is found by its hardware ID (for example BOE0C29), which Windows
reports as an "internal" or "embedded DisplayPort" connection; if that cannot be read,
the primary display is used.
"""
INTERNAL_TECH = {6, 11, 0x80000000}   # LVDS, embedded DisplayPort (eDP), internal


def internal_panel_ids(wmi) -> list[str]:
    """Hardware IDs of built-in panels, from root\\WMI WmiMonitorConnectionParams."""
    ids = []
    for row in wmi.instances("WmiMonitorConnectionParams"):
        tech = row.get("VideoOutputTechnology")
        if isinstance(tech, int):
            tech &= 0xFFFFFFFF                 # 0x80000000 can arrive as a negative int
        if tech in INTERNAL_TECH:
            parts = str(row.get("InstanceName", "")).split("\\")
            if len(parts) > 1 and parts[1]:
                ids.append(parts[1].upper())
    return ids


class Display:
    """`api` does the Windows calls; tests pass a fake."""

    def __init__(self, api=None):
        self.api = api or Win32DisplayApi()
        self._rates: dict = {}

    def find_internal(self, panel_ids) -> str | None:
        attached = self.api.attached()           # [(device, primary, [monitor ids])]
        ids = [p.upper() for p in panel_ids or []]
        for device, _primary, monitors in attached:
            if ids and any(pid in m.upper() for m in monitors for pid in ids):
                return device
        if ids:
            return None                          # built-in panel known but not active
        return next((d for d, primary, _ in attached if primary), None)

    def rates(self, device: str) -> list[int]:
        w, h, _ = self.api.current(device)
        key = (device, w, h)
        if key not in self._rates:
            # below 60 Hz are variable-refresh helper modes, not useful desktop settings
            self._rates[key] = sorted(r for r in self.api.rates(device, w, h) if r >= 60)
        return self._rates[key]

    def status(self, panel_ids) -> dict | None:
        device = self.find_internal(panel_ids)
        if device is None:
            return None
        _, _, hz = self.api.current(device)
        return {"device": device, "hz": hz, "rates": self.rates(device)}

    def set_hz(self, panel_ids, hz: int) -> dict:
        """Returns a journal-style result dict (not written to the journal)."""
        device = self.find_internal(panel_ids)
        if device is None:
            raise ValueError("the built-in screen is not active")
        allowed = self.rates(device)
        if type(hz) is not int or hz not in allowed:
            raise ValueError(f"{hz} Hz is not offered by this screen ({allowed})")
        old = self.api.current(device)[2]
        result = {"action": "set_refresh_rate", "target": "refresh rate", "old": old,
                  "requested": hz}
        if old == hz:
            return {**result, "readback": old, "status": "noop"}
        if not self.api.apply(device, hz):
            return {**result, "readback": None, "status": "failed",
                    "error": "Windows refused the change"}
        now = self.api.current(device)[2]
        return {**result, "readback": now, "status": "applied" if now == hz else "mismatch"}


class Win32DisplayApi:  # pragma: no cover - Windows only
    def attached(self):
        import pywintypes
        import win32api
        out, i = [], 0
        while i < 16:
            try:
                dev = win32api.EnumDisplayDevices(None, i)
            except pywintypes.error:
                break
            i += 1
            if not dev.StateFlags & 0x1:             # attached to the desktop
                continue
            monitors, j = [], 0
            while j < 8:
                try:
                    mon = win32api.EnumDisplayDevices(dev.DeviceName, j, 1)
                except pywintypes.error:
                    break
                monitors.append(mon.DeviceID or "")
                j += 1
            out.append((dev.DeviceName, bool(dev.StateFlags & 0x4), monitors))
        return out

    def current(self, device):
        import win32api
        import win32con
        m = win32api.EnumDisplaySettings(device, win32con.ENUM_CURRENT_SETTINGS)
        return m.PelsWidth, m.PelsHeight, m.DisplayFrequency

    def rates(self, device, width, height):
        import pywintypes
        import win32api
        found, n = set(), 0
        while n < 5000:
            try:
                m = win32api.EnumDisplaySettings(device, n)
            except pywintypes.error:
                break
            if m is None or not m.PelsWidth:
                break
            if (m.PelsWidth, m.PelsHeight) == (width, height):
                found.add(m.DisplayFrequency)
            n += 1
        return found

    def apply(self, device, hz) -> bool:
        import win32api
        import win32con
        m = win32api.EnumDisplaySettings(device, win32con.ENUM_CURRENT_SETTINGS)
        m.DisplayFrequency = hz
        m.Fields = win32con.DM_PELSWIDTH | win32con.DM_PELSHEIGHT | win32con.DM_DISPLAYFREQUENCY
        return win32api.ChangeDisplaySettingsEx(device, m, win32con.CDS_UPDATEREGISTRY) == \
            win32con.DISP_CHANGE_SUCCESSFUL
