# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""Check a built package from the inside. Run by scripts/build_package.py with the
package's own Python:

    runtime\\python.exe -I -B scripts\\package_check.py <package folder> service|app

service: everything the service imports is there, PySide6 is not visible to it, and pywin32
         does not read its cache from the temp folder.
app:     the panel and the full window can be drawn, and game logos load in every format that
         launchers keep them in. Nothing is shown on screen, and neither the service nor the
         hardware is contacted.
Both:    every program library in use comes from the package or from Windows. That catches a
         file missing from the package that this PC happens to have somewhere else. Microsoft's
         C++ libraries must come from the package even though they may also be in Windows:
         other programs put them there, and a new PC does not have them.
"""
import ctypes
import importlib
import importlib.util
import os
import sys
import tempfile

CPP_LIBRARIES = ("msvcp140", "vcruntime140", "concrt140", "vccorlib140")


def loaded_libraries() -> list[str]:
    """Full paths of the .exe, .dll and .pyd files loaded in this process."""
    from ctypes import wintypes as w
    kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
    kernel32.GetCurrentProcess.argtypes = []
    kernel32.GetCurrentProcess.restype = w.HANDLE
    kernel32.GetModuleFileNameW.argtypes = [w.HMODULE, w.LPWSTR, w.DWORD]
    kernel32.GetModuleFileNameW.restype = w.DWORD
    psapi.EnumProcessModules.argtypes = [w.HANDLE, ctypes.POINTER(w.HMODULE), w.DWORD,
                                         ctypes.POINTER(w.DWORD)]
    psapi.EnumProcessModules.restype = w.BOOL
    found, needed = (w.HMODULE * 4096)(), w.DWORD()
    if not psapi.EnumProcessModules(kernel32.GetCurrentProcess(), found,
                                    ctypes.sizeof(found), ctypes.byref(needed)):
        raise SystemExit("could not list the loaded libraries")
    paths, buf = [], ctypes.create_unicode_buffer(32768)
    for handle in found[:needed.value // ctypes.sizeof(w.HMODULE)]:
        if kernel32.GetModuleFileNameW(handle, buf, len(buf)):
            paths.append(buf.value)
    return paths


def foreign(paths, root: str, windows: str) -> list[str]:
    """Those that a new PC would not have: neither in the package nor part of Windows."""
    def prefix(folder):
        return os.path.normcase(os.path.realpath(folder)).rstrip("\\") + "\\"

    def fine(path):
        path = os.path.normcase(os.path.realpath(path))
        return path.startswith(prefix(root)) or (
            path.startswith(prefix(windows))
            and not os.path.basename(path).startswith(CPP_LIBRARIES))
    return [p for p in paths if not fine(p)]


def check_service(root: str) -> None:
    import win32com                          # finds its cache; win32com.client reads it
    cache = os.path.normcase(os.path.realpath(win32com.__gen_path__))
    if not cache.startswith(os.path.normcase(os.path.realpath(root)) + os.sep):
        raise SystemExit(f"pywin32 would load its cache from {cache}, outside the package")
    from loqsmith.installer import SERVICE_PARTS
    for name in SERVICE_PARTS:
        importlib.import_module(name)
    for name in ("PySide6", "shiboken6"):
        if importlib.util.find_spec(name):
            raise SystemExit(f"the service can see {name}; only the app may")


def check_app(root: str) -> None:
    sys.path.insert(1, os.path.join(root, "qt"))
    os.environ["LOQSMITH_USER_DIR"] = tempfile.mkdtemp(prefix="loqsmith-check-")
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication
    app = QApplication(sys.argv[:1])
    from loqsmith.gui import app as tray                     # imports every part of the app
    from loqsmith.gui import games, rules                    # noqa: F401
    from loqsmith.gui.panel import QuickPanel
    from loqsmith.gui.window import MainWindow
    for make in (QuickPanel, MainWindow):
        widget = make()
        if widget.grab().isNull():
            raise SystemExit(f"{make.__name__} could not be drawn")
    tray.QLocalServer(app)
    image = QImage(8, 8, QImage.Format_RGB32)
    image.fill(0)
    for kind in ("PNG", "JPG", "ICO"):                # Qt reads the last two through a plugin
        data = QByteArray()
        out = QBuffer(data)
        out.open(QIODevice.WriteOnly)
        if not image.save(out, kind) or QImage.fromData(data, kind).isNull():
            raise SystemExit(f"{kind} pictures (game logos) do not load")
    os.rmdir(os.environ["LOQSMITH_USER_DIR"])


def main() -> int:
    root, what = os.path.abspath(sys.argv[1]), sys.argv[2]
    sys.path.insert(0, root)
    if what == "service":
        check_service(root)
    else:
        check_app(root)
    bad = foreign(loaded_libraries(), root, os.environ["SystemRoot"])
    if bad:
        raise SystemExit("loaded from outside the package:\n  " + "\n  ".join(bad))
    print(f"{what}: OK")
    sys.stdout.flush()
    os._exit(0)          # skip Qt's teardown; everything has been checked


if __name__ == "__main__":
    sys.exit(main())
