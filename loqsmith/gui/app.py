# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""LOQsmith tray app: tray icon + quick panel.

Run:  pythonw -m loqsmith.gui        (or loqsmith-tray.cmd)
      python -m loqsmith.gui --panel  (open the panel as a normal window, for debugging)
"""
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from .. import __version__, safety
from .backend import Backend
from .icons import mode_icon
from .panel import MODES, QuickPanel

APP_ID = "LOQsmith-tray"
POLL_OPEN_MS = 2000     # panel visible: live readings incl. GPU power
POLL_CLOSED_MS = 5000   # panel hidden: mode + temperatures only (lets the dGPU sleep)


def _relaunch_as_admin() -> bool:
    """Ask Windows (UAC) to start this app again with admin rights."""
    import ctypes
    root = Path(__file__).resolve().parents[2]
    exe = sys.executable
    pyw = Path(exe).with_name("pythonw.exe")
    if pyw.exists():
        exe = str(pyw)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, "-m loqsmith.gui",
                                             str(root), 1)
    return rc > 32


class TrayApp(QObject):
    _refresh = Signal()
    _set_mode = Signal(str)
    _set_fans = Signal(str)
    _restore = Signal()
    _override = Signal(bool)
    _gpu_details = Signal(bool)

    def __init__(self, app: QApplication, backend: Backend, use_tray: bool = True):
        super().__init__()
        self.app = app
        self.panel = QuickPanel()
        self.state: dict = {}

        # worker thread
        self.thread = QThread()
        self.backend = backend
        self.backend.moveToThread(self.thread)
        self._refresh.connect(self.backend.refresh)
        self._set_mode.connect(self.backend.set_mode)
        self._set_fans.connect(self.backend.set_fans)
        self._restore.connect(self.backend.restore_all)
        self._override.connect(self.backend.set_allow_override)
        self._gpu_details.connect(self.backend.set_gpu_details)
        self.backend.state.connect(self.on_state)
        self.backend.result.connect(self.panel.show_result)
        self.backend.busy.connect(self.panel.set_busy)
        self.backend.alert.connect(self.notify)
        self.thread.start()

        # panel -> backend
        self.panel.request_mode.connect(self._set_mode)
        self.panel.request_fans.connect(self._set_fans)
        self.panel.request_restore.connect(self._restore)
        self.panel.override_changed.connect(self._override)
        self.panel.open_full.connect(self.open_full_window)
        self.panel.visibility_changed.connect(self.on_panel_visible)

        # tray
        self.tray = None
        if use_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(mode_icon(None))
            self.tray.setToolTip("LOQsmith")
            self.tray.activated.connect(self.on_tray_activated)
            self.tray.setContextMenu(self._build_menu())
            self.tray.show()

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        self.timer.start(POLL_CLOSED_MS)
        self._refresh.emit()

    # ---- tray ----------------------------------------------------------------------

    def _build_menu(self) -> QMenu:
        menu = QMenu()
        title = QAction(f"LOQsmith {__version__}", menu)
        title.setEnabled(False)
        menu.addAction(title)
        menu.addSeparator()
        self.mode_actions = {}
        group = QActionGroup(menu)
        for key, text in MODES:
            a = QAction(text, menu, checkable=True)
            a.triggered.connect(lambda _=False, k=key: self._set_mode.emit(k))
            group.addAction(a)
            menu.addAction(a)
            self.mode_actions[key] = a
        menu.addSeparator()
        show = QAction("Open quick panel", menu)
        # wait for the menu to close first, or it takes the focus back
        show.triggered.connect(lambda: QTimer.singleShot(150, self.open_panel))
        menu.addAction(show)
        restore = QAction("Restore all", menu)
        restore.triggered.connect(self._restore)
        menu.addAction(restore)
        menu.addSeparator()
        quit_ = QAction("Quit LOQsmith", menu)
        quit_.triggered.connect(self.quit)
        menu.addAction(quit_)
        return menu

    def on_tray_activated(self, reason) -> None:
        # Single click only: a double click also sends Trigger, which would toggle twice.
        if reason == QSystemTrayIcon.Trigger:
            self.toggle_panel()

    def toggle_panel(self) -> None:
        if self.panel.isVisible():
            self.panel.hide()
        elif time.monotonic() - self.panel.last_auto_hide < 0.3:
            # this click is what just closed the panel (it lost focus to the tray)
            return
        else:
            self.panel.show_near(self.tray.geometry() if self.tray else None)

    def open_panel(self) -> None:
        if not self.panel.isVisible():
            self.panel.show_near(self.tray.geometry() if self.tray else None)

    def on_panel_visible(self, visible: bool) -> None:
        self._gpu_details.emit(visible)
        self.timer.setInterval(POLL_OPEN_MS if visible else POLL_CLOSED_MS)
        if visible:
            self._refresh.emit()

    def on_state(self, st: dict) -> None:
        self.state = st
        self.panel.update_state(st)
        name = st.get("mode_name")
        if self.tray:
            self.tray.setIcon(mode_icon(name))
            s = st.get("sensors") or {}
            self.tray.setToolTip(f"LOQsmith: {str(name).title()}  |  "
                                 f"CPU {s.get('cpu_temp_c', '?')}°C  GPU {s.get('gpu_temp_c', '?')}°C")
            if name in getattr(self, "mode_actions", {}):
                self.mode_actions[name].setChecked(True)

    def notify(self, title: str, message: str) -> None:
        if self.tray:
            self.tray.showMessage(title, message, QSystemTrayIcon.Warning, 8000)

    def open_full_window(self) -> None:
        self.panel.show_result("warn", "The full window is the next milestone.")

    def quit(self) -> None:
        self.timer.stop()
        self.thread.quit()
        self.thread.wait(3000)
        if self.tray:
            self.tray.hide()
        self.app.quit()


def _single_instance(app: QApplication) -> QLocalServer | None:
    """Return a server if we are the first instance; otherwise poke it and return None."""
    sock = QLocalSocket()
    sock.connectToServer(APP_ID)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(300)
        return None
    QLocalServer.removeServer(APP_ID)
    server = QLocalServer(app)
    server.listen(APP_ID)
    return server


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName("LOQsmith")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(mode_icon("balanced"))

    if sys.platform == "win32" and not safety.is_admin():
        box = QMessageBox(QMessageBox.Warning, "LOQsmith needs administrator rights",
                          "Windows only allows Lenovo's hardware controls for administrators, "
                          "even for reading.\n\nRestart LOQsmith as administrator?")
        yes = box.addButton("Restart as administrator", QMessageBox.AcceptRole)
        box.addButton("Quit", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is yes:
            _relaunch_as_admin()
        return 0

    server = _single_instance(app)
    if server is None:
        return 0  # already running; it will open its panel

    debug_panel = "--panel" in argv
    tray = TrayApp(app, Backend(), use_tray=not debug_panel)
    server.newConnection.connect(lambda: (server.nextPendingConnection(), tray.open_panel()))
    if debug_panel or tray.tray is None:
        tray.panel.setWindowFlags(Qt.Window)  # normal window instead of a popup
        tray.panel.setWindowTitle("LOQsmith")
        tray.panel.show_near(None)
    elif os.environ.get("LOQSMITH_OPEN_PANEL"):
        tray.open_panel()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
