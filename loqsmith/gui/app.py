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

from .. import __version__, journal, safety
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
    _details_wanted = Signal(bool)
    _set_features = Signal(dict)
    _tuning_preset = Signal(str)
    _fan_curve = Signal(list)
    _verify_fans = Signal()
    _pause_vantage = Signal()
    _resume_vantage = Signal()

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
        self._details_wanted.connect(self.backend.set_details_wanted)
        self._set_features.connect(self.backend.set_features)
        self._tuning_preset.connect(self.backend.apply_tuning_preset)
        self._fan_curve.connect(self.backend.set_fan_curve)
        self._verify_fans.connect(self.backend.verify_fans)
        self._pause_vantage.connect(self.backend.pause_vantage)
        self._resume_vantage.connect(self.backend.resume_vantage)
        self.window = None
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
        self.panel.request_pause_vantage.connect(self._pause_vantage)
        self.panel.request_resume_vantage.connect(self._resume_vantage)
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
        full = QAction("Open LOQsmith", menu)
        full.triggered.connect(lambda: QTimer.singleShot(150, self.open_full_window))
        menu.addAction(full)
        show = QAction("Open quick panel", menu)
        # wait for the menu to close first, or it takes the focus back
        show.triggered.connect(lambda: QTimer.singleShot(150, self.open_panel))
        menu.addAction(show)
        restore = QAction("Restore all", menu)
        restore.triggered.connect(self._restore)
        menu.addAction(restore)
        # shown only while Vantage is running or paused by LOQsmith (see on_state)
        self.vantage_action = QAction("Pause Lenovo Vantage", menu)
        self.vantage_action.triggered.connect(self._toggle_vantage)
        self.vantage_action.setVisible(False)
        menu.addAction(self.vantage_action)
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

    def on_panel_visible(self, _visible: bool = False) -> None:
        watching = self.panel.isVisible() or bool(self.window and self.window.isVisible())
        self._gpu_details.emit(watching)
        self.timer.setInterval(POLL_OPEN_MS if watching else POLL_CLOSED_MS)
        if watching:
            self._refresh.emit()

    def on_window_visible(self, visible: bool) -> None:
        self._details_wanted.emit(visible)
        self.on_panel_visible()

    def on_state(self, st: dict) -> None:
        self.state = st
        self.panel.update_state(st)
        if self.window is not None:
            self.window.update_state(st)
        name = st.get("mode_name")
        if self.tray:
            self.tray.setIcon(mode_icon(name))
            s = st.get("sensors") or {}
            via = "  |  via service" if st.get("via_service") else "  |  admin mode"
            self.tray.setToolTip(f"LOQsmith: {str(name).title()}{via}  |  "
                                 f"CPU {s.get('cpu_temp_c', '?')}°C  GPU {s.get('gpu_temp_c', '?')}°C")
            if name in getattr(self, "mode_actions", {}):
                self.mode_actions[name].setChecked(True)
        action = getattr(self, "vantage_action", None)
        if action is not None:
            paused, conflicts = bool(st.get("vantage_paused")), bool(st.get("conflicts"))
            action.setText("Resume Lenovo Vantage" if paused and not conflicts
                           else "Pause Lenovo Vantage")
            action.setVisible(paused or conflicts)

    def _toggle_vantage(self) -> None:
        # same rule as the menu text in on_state: running again (e.g. after Windows Update)
        # means pause, even if LOQsmith had paused it before
        st = self.state
        if st.get("vantage_paused") and not st.get("conflicts"):
            self._resume_vantage.emit()
        else:
            self._pause_vantage.emit()

    def notify(self, title: str, message: str) -> None:
        if self.tray:
            self.tray.showMessage(title, message, QSystemTrayIcon.Warning, 8000)

    def _make_window(self):
        from .window import MainWindow
        w = MainWindow()
        w.request_mode.connect(self._set_mode)
        w.request_features.connect(self._set_features)
        w.request_tuning_preset.connect(self._tuning_preset)
        w.request_fan_curve.connect(self._fan_curve)
        w.request_verify_fans.connect(self._verify_fans)
        w.request_restore.connect(self._restore)
        w.override_changed.connect(self._override)
        w.request_pause_vantage.connect(self._pause_vantage)
        w.request_resume_vantage.connect(self._resume_vantage)
        w.visibility_changed.connect(self.on_window_visible)
        self.backend.details.connect(w.update_details)
        self.backend.result.connect(w.show_result)
        self.backend.busy.connect(w.set_busy)
        if self.state:
            w.update_state(self.state)
        return w

    def open_full_window(self) -> None:
        if self.window is None:
            self.window = self._make_window()
        self.panel.hide()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def quit(self) -> None:
        self.timer.stop()
        self.thread.quit()
        self.thread.wait(3000)
        if self.tray:
            self.tray.hide()
        self.app.quit()


def _connect_service():
    """Return a ServiceHardware if the LOQsmith service answers, else None."""
    try:
        from ..service.client import ServiceHardware
        from ..service.pipe import PipeClient, service_available
        client = PipeClient(timeout_ms=1500)
        if not service_available(client):
            return None
        # read the service's journal (in ProgramData, readable by users) for History
        journal.set_state_dir(journal.SHARED_STATE_DIR)
        return ServiceHardware(client)
    except Exception:  # noqa: BLE001
        return None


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

    hardware = None
    if sys.platform == "win32":
        hardware = _connect_service()
        if hardware is None:
            journal.use_shared_state_if_installed()
        if hardware is None and not safety.is_admin():
            box = QMessageBox(
                QMessageBox.Warning, "LOQsmith service is not running",
                "LOQsmith normally runs as a normal user and asks its small background "
                "service to change the hardware. That service isn't running.\n\n"
                "To install it once, run in an admin PowerShell in the LOQsmith folder:\n"
                "    .\\scripts\\install_service.ps1\n\n"
                "Or restart LOQsmith as administrator to control the hardware directly.")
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
    tray = TrayApp(app, Backend(hardware), use_tray=not debug_panel)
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
