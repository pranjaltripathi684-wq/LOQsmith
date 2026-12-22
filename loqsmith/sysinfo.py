# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Facts that any user may read, without the firmware or admin: the power source and the
names of running programs (for automatic profiles), and the program in front (for the FPS
counter). All return "unknown" (None / an empty set) rather than raising, so a failed check
never fires a rule."""
import ctypes
import sys

# Windows and helper processes that are never what a rule is about
NOT_APPS = {
    "[system process]", "system", "registry", "secure system", "memory compression",
    "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe",
    "lsaiso.exe", "svchost.exe", "fontdrvhost.exe", "dwm.exe", "conhost.exe",
    "runtimebroker.exe", "sihost.exe", "taskhostw.exe", "ctfmon.exe", "dllhost.exe",
    "searchhost.exe", "searchindexer.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "smartscreen.exe", "audiodg.exe",
    "spoolsv.exe", "wmiprvse.exe", "msmpeng.exe", "nissrv.exe", "securityhealthservice.exe",
    "securityhealthsystray.exe", "backgroundtaskhost.exe", "applicationframehost.exe",
    "systemsettings.exe", "useroobebroker.exe", "lockapp.exe", "widgets.exe",
    "widgetservice.exe", "phoneexperiencehost.exe", "crossdeviceservice.exe",
    "python.exe", "pythonw.exe", "explorer.exe", "taskmgr.exe", "cmd.exe",
    "powershell.exe", "pwsh.exe", "windowsterminal.exe", "openconsole.exe",
}


def on_ac() -> bool | None:
    """True when plugged in, False on battery, None when Windows does not say."""
    if sys.platform != "win32":
        return None

    class SYSTEM_POWER_STATUS(ctypes.Structure):  # noqa: N801 - Windows name
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte),
                    ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong),
                    ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = SYSTEM_POWER_STATUS()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
    except OSError:
        return None
    return {0: False, 1: True}.get(status.ACLineStatus)


def processes() -> list[tuple[int, str]]:
    """(process ID, program name) of every running process. Names only: no handles are
    opened, so this works for a normal user and for elevated games alike."""
    if sys.platform != "win32":
        return []
    from ctypes import wintypes

    class PROCESSENTRY32W(ctypes.Structure):  # noqa: N801 - Windows name
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    k32 = ctypes.WinDLL("kernel32")
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32W)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)            # TH32CS_SNAPPROCESS
    if not snap or snap == ctypes.c_void_p(-1).value:
        return []
    found = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            found.append((entry.th32ProcessID, entry.szExeFile))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return found


def program_path(pid: int) -> str | None:
    """Full path of a running program; None if it has ended or may not be asked."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                               ctypes.POINTER(wintypes.DWORD)]
    k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenProcess(0x1000, False, pid)           # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        ok = k32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return buffer.value if ok else None
    finally:
        k32.CloseHandle(handle)


def running_exes() -> set[str]:
    """Lower-case program names of every running process."""
    return {name.lower() for _, name in processes()}


def foreground() -> tuple[int, str] | None:
    """(process ID, program name) of the window in front, e.g. (4242, "game.exe")."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes
    u32 = ctypes.WinDLL("user32")
    u32.GetForegroundWindow.argtypes = []
    u32.GetForegroundWindow.restype = wintypes.HWND
    u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u32.GetWindowThreadProcessId.restype = wintypes.DWORD
    window = u32.GetForegroundWindow()
    pid = wintypes.DWORD()
    if not window or not u32.GetWindowThreadProcessId(window, ctypes.byref(pid)):
        return None                              # e.g. while windows are switching
    name = next((n for p, n in processes() if p == pid.value), None)
    return (pid.value, name) if name else None


def apps_to_pick(running: set[str] | None = None) -> list[str]:
    """Running programs worth offering in the rule editor."""
    running = running_exes() if running is None else running
    return sorted(n for n in running if n.endswith(".exe") and n not in NOT_APPS)


def facts() -> dict:
    return {"on_ac": on_ac(), "running": running_exes()}
