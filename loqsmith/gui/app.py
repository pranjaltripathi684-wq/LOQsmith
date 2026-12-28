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
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QPushButton, QSystemTrayIcon

from .. import __version__, journal, package, safety
from . import controls, icons, theme
from .backend import Backend
from .icons import mode_icon
from .osd import Osd
from .overlay import Overlay
from .panel import MODES, QuickPanel

APP_ID = "LOQsmith-tray"
POLL_OPEN_MS = 2000     # panel visible: live readings incl. GPU power
POLL_CLOSED_MS = 5000   # panel hidden: mode + temperatures only (lets the dGPU sleep)
RULES_MS = 2000         # automatic profiles: power source and running apps (cheap checks)
OVERLAY_MS = 1000       # performance overlay showing: refresh every second
GAMES_MS = 300_000      # look for new games every five minutes
QUIT_WAIT_MS = 3000     # how long quitting waits for a slow service


def _relaunch_as_admin() -> bool:
    """Ask Windows (UAC) to start this app again with admin rights."""
    import ctypes
    exe = sys.executable
    pyw = Path(exe).with_name("pythonw.exe")
    if pyw.exists():
        exe = str(pyw)
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, package.app_arguments(),
                                             str(package.ROOT), 1)
    return rc > 32


class TrayApp(QObject):
    _refresh = Signal()
    _set_mode = Signal(str)
    _set_fans = Signal(str)
    _restore = Signal()
    _override = Signal(bool)
    _gpu_details = Signal(bool)
    _fps_wanted = Signal(bool)
    _details_wanted = Signal(bool)
    _set_features = Signal(dict)
    _tuning_preset = Signal(str)
    _fan_curve = Signal(list)
    _verify_fans = Signal()
    _pause_vantage = Signal()
    _resume_vantage = Signal()
    _battery_mode = Signal(str)
    _lock = Signal(str, bool)
    _backlight = Signal(int)
    _refresh_rate = Signal(int)
    _set_rules = Signal(list)
    _rules_tick = Signal()
    _send_rules = Signal()
    _scan_games = Signal()
    _look_for_games = Signal()
    _add_game = Signal(str, str)
    _hide_game = Signal(str)
    _unhide_games = Signal()
    _overlay_auto = Signal(bool)
    _overlay_look = Signal(str, str)
    _send_library = Signal()

    def __init__(self, app: QApplication, backend: Backend, use_tray: bool = True):
        super().__init__()
        self.app = app
        self.panel = QuickPanel()
        self.osd = Osd()
        self.overlay = Overlay()
        self.overlay_auto = False      # show the overlay while a library game runs
        self.overlay_chosen = {}       # what was clicked about the overlay since the start
        self.game_now = ""             # the library game that runs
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
        self._fps_wanted.connect(self.backend.set_fps_wanted)
        self._details_wanted.connect(self.backend.set_details_wanted)
        self._set_features.connect(self.backend.set_features)
        self._tuning_preset.connect(self.backend.apply_tuning_preset)
        self._fan_curve.connect(self.backend.set_fan_curve)
        self._verify_fans.connect(self.backend.verify_fans)
        self._pause_vantage.connect(self.backend.pause_vantage)
        self._resume_vantage.connect(self.backend.resume_vantage)
        self._battery_mode.connect(self.backend.set_battery_mode)
        self._lock.connect(self.backend.set_lock)
        self._backlight.connect(self.backend.set_keyboard_backlight)
        self._refresh_rate.connect(self.backend.set_refresh_rate)
        self._set_rules.connect(self.backend.set_rules)
        self._rules_tick.connect(self.backend.automation_tick)
        self._send_rules.connect(self.backend.send_automation)
        self.backend.automation_state.connect(self.panel.update_automation)
        self._scan_games.connect(self.backend.scan_library)
        self._look_for_games.connect(self.backend.look_for_games)
        self._add_game.connect(self.backend.add_game)
        self._hide_game.connect(self.backend.hide_game)
        self._unhide_games.connect(self.backend.unhide_games)
        self._overlay_auto.connect(self.backend.set_overlay_auto)
        self._overlay_look.connect(self.backend.set_overlay_look)
        self._send_library.connect(self.backend.send_library)
        self.backend.state.connect(self.overlay.update_state)
        self.backend.state.connect(self.osd.update_state)
        self.backend.library_state.connect(self.on_library)
        self.backend.game_running.connect(self.on_game_running)
        self.window = None
        self.backend.state.connect(self.on_state)
        self.backend.result.connect(self.panel.show_result)
        self.backend.busy.connect(self.panel.set_busy)
        self.backend.alert.connect(self.notify)
        self.backend.osd.connect(self.osd.show_message)
        self.thread.start()

        # panel -> backend
        self.panel.request_mode.connect(self._set_mode)
        self.panel.request_fans.connect(self._set_fans)
        self.panel.request_restore.connect(self._restore)
        self.panel.override_changed.connect(self._override)
        self.panel.request_pause_vantage.connect(self._pause_vantage)
        self.panel.request_resume_vantage.connect(self._resume_vantage)
        self.panel.request_battery_mode.connect(self._battery_mode)
        self.panel.request_refresh.connect(self._refresh_rate)
        self.panel.open_full.connect(self.open_full_window)
        self.panel.visibility_changed.connect(self.on_panel_visible)

        # tray
        self.tray = self.menu = None
        if use_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = QSystemTrayIcon(mode_icon(None))
            self.tray.setToolTip("LOQsmith")
            self.tray.activated.connect(self.on_tray_activated)
            self.menu = self._build_menu()
            self.tray.setContextMenu(self.menu)
            self.tray.show()

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self._ask("refresh", self._refresh))
        self.timer.start(POLL_CLOSED_MS)
        self._refresh.emit()
        # rules run all the time, whether or not a window is open
        self.rules_timer = QTimer(self)
        self.rules_timer.timeout.connect(lambda: self._ask("rules", self._rules_tick))
        self.rules_timer.start(RULES_MS)
        self._send_rules.emit()
        # the games known from last time at once, then a look for new ones, now and then again
        self._send_library.emit()
        self.games_timer = QTimer(self)
        self.games_timer.timeout.connect(self.look_for_games)
        self.games_timer.start(GAMES_MS)
        self.look_for_games()

    def look_for_games(self) -> None:
        self._ask("games", self._look_for_games)

    def _ask(self, what: str, question: Signal) -> None:
        """For the timers. While the service is slow, the last question of this kind may still
        wait for its turn; one more would only make the queue longer."""
        if what not in self.backend.waiting:
            self.backend.waiting.add(what)
            question.emit()

    # ---- tray ----------------------------------------------------------------------

    def _build_menu(self) -> QMenu:
        menu = QMenu()
        controls.dress(menu, None)
        title = QAction(f"LOQsmith {__version__}", menu)
        title.setEnabled(False)
        menu.addAction(title)
        menu.addSeparator()
        self.mode_actions = {}
        group = QActionGroup(menu)
        for key, text in MODES:
            a = QAction(icons.menu_icon(key, theme.accent_of(key)), text, menu, checkable=True)
            a.toggled.connect(lambda on, a=a: a.setFont(theme.body(13, 700 if on else 400)))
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
        self.restore_action = QAction("Restore all", menu)
        self.restore_action.triggered.connect(self._restore)
        menu.addAction(self.restore_action)
        # shown only while Vantage is running or paused by LOQsmith (see on_state)
        self.vantage_action = QAction("Pause Lenovo Vantage", menu)
        self.vantage_action.triggered.connect(self._toggle_vantage)
        self.vantage_action.setVisible(False)
        menu.addAction(self.vantage_action)
        self.overlay_action = QAction(icons.menu_icon("check", theme.OK, only_when_on=True),
                                      "Performance overlay", menu, checkable=True)
        self.overlay_action.toggled.connect(lambda on: self.set_overlay(on))
        menu.addAction(self.overlay_action)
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
        overlay = self.overlay.isVisible()
        watching = (self.panel.isVisible() or bool(self.window and self.window.isVisible())
                    or overlay)
        self._gpu_details.emit(watching)
        self._fps_wanted.emit(overlay)
        self.timer.setInterval(OVERLAY_MS if overlay else
                               POLL_OPEN_MS if watching else POLL_CLOSED_MS)
        if watching:
            self._refresh.emit()

    # ---- overlay ---------------------------------------------------------------------

    def set_overlay(self, on: bool, auto: bool = False) -> None:
        if on:
            self.overlay.show_overlay(auto)
        else:
            self.overlay.hide()
        if getattr(self, "overlay_action", None) is not None:
            self.overlay_action.blockSignals(True)
            self.overlay_action.setChecked(on)
            self.overlay_action.blockSignals(False)
        self.on_panel_visible()

    def on_library(self, data: dict) -> None:
        """With the overlay's settings as they were saved. What was clicked since then counts
        more: the worker saves it, but it can be busy for seconds, and what it sends meanwhile
        still has the old ones."""
        data = {**data, **self.overlay_chosen}
        self.overlay.set_look(data["overlay_size"], data["overlay_corner"])
        self._set_overlay_auto(bool(data["overlay_auto"]))
        if self.window is not None:
            self.window.games_page.update_library(data)

    def choose_overlay_auto(self, on: bool) -> None:
        self.overlay_chosen["overlay_auto"] = on
        self._set_overlay_auto(on)
        self._overlay_auto.emit(on)

    def choose_overlay_look(self, size: str, corner: str) -> None:
        self.overlay_chosen.update(overlay_size=size, overlay_corner=corner)
        self.overlay.set_look(size, corner)
        self._overlay_look.emit(size, corner)

    def _set_overlay_auto(self, on: bool) -> None:
        if on != self.overlay_auto:
            self.overlay_auto = on
            self._overlay_with_the_game()

    def on_game_running(self, name: str) -> None:
        self.game_now = name
        self._overlay_with_the_game()

    def _overlay_with_the_game(self) -> None:
        """Only when a game starts or ends, or the setting changes meanwhile. At any other time
        an overlay that was put away by hand would come back."""
        wanted = bool(self.game_now) and self.overlay_auto
        if wanted and not self.overlay.isVisible():
            self.set_overlay(True, auto=True)
        elif not wanted and self.overlay.isVisible() and self.overlay.auto:
            self.set_overlay(False)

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
        if self.menu:
            controls.dress(self.menu, name)
            if name in self.mode_actions:
                self.mode_actions[name].setChecked(True)
        for a in [*getattr(self, "mode_actions", {}).values(),
                  *filter(None, [getattr(self, "restore_action", None)])]:
            a.setEnabled(not st.get("read_only"))
        action = getattr(self, "vantage_action", None)
        if action is not None:
            paused, conflicts = bool(st.get("vantage_paused")), bool(st.get("conflicts"))
            action.setText("Resume Lenovo Vantage" if paused and not conflicts
                           else "Pause Lenovo Vantage")
            action.setVisible(paused or (conflicts and not st.get("read_only")))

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
        w.request_battery_mode.connect(self._battery_mode)
        w.request_lock.connect(self._lock)
        w.request_backlight.connect(self._backlight)
        w.request_refresh.connect(self._refresh_rate)
        w.request_rules.connect(self._set_rules)
        self.backend.automation_state.connect(w.update_automation)
        w.request_scan_games.connect(self._scan_games)
        w.request_look_for_games.connect(self.look_for_games)
        w.request_add_game.connect(self._add_game)
        w.request_hide_game.connect(self._hide_game)
        w.request_unhide_games.connect(self._unhide_games)
        w.request_overlay_auto.connect(self.choose_overlay_auto)
        w.request_overlay_look.connect(self.choose_overlay_look)
        w.game_launched.connect(lambda name: self.osd.show_message("game", "Starting", name))
        w.visibility_changed.connect(self.on_window_visible)
        self.backend.details.connect(w.update_details)
        self.backend.result.connect(w.show_result)
        self.backend.busy.connect(w.set_busy)
        if self.state:
            w.update_state(self.state)
        self._send_rules.emit()
        self._send_library.emit()
        return w

    def open_full_window(self) -> None:
        if self.window is None:
            self.window = self._make_window()
        self.panel.hide()
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()

    def stop(self) -> bool:
        """Take everything off the screen and end the worker thread. False if it still waits
        for an answer of the service."""
        for timer in (self.timer, self.rules_timer, self.games_timer):
            timer.stop()
        for w in (self.overlay, self.osd, self.panel, self.window, self.tray):
            if w is not None:
                w.hide()
        self.thread.quit()
        return self.thread.wait(QUIT_WAIT_MS)

    def quit(self) -> None:
        self.stop()
        self.app.quit()


def _connect_service():
    """Return a ServiceHardware if the LOQsmith service answers, else None."""
    try:
        from ..service.client import ServiceHardware
        from ..service.pipe import PipeClient, service_available
        client = PipeClient()
        if not service_available(client):
            return None
        # read the service's journal (in ProgramData, readable by users) for History
        journal.set_state_dir(journal.SHARED_STATE_DIR)
        return ServiceHardware(client)
    except Exception:  # noqa: BLE001
        return None


def service_missing_box() -> tuple[QMessageBox, QPushButton]:
    """What to show without a service, and its button "Restart as administrator"."""
    box = QMessageBox(QMessageBox.Warning, "LOQsmith", "The LOQsmith service is not running")
    box.setInformativeText(
        "LOQsmith normally runs as a normal user and asks its small background "
        "service to change the hardware.\n\n"
        "To install it (Windows asks for admin rights itself):\n"
        f"{package.install_steps()}\n\n"
        "Or restart LOQsmith as administrator to control the hardware directly.")
    restart = box.addButton("Restart as administrator", QMessageBox.AcceptRole)
    box.addButton("Quit", QMessageBox.RejectRole)
    controls.dress(box, None)
    theme.dress_title_bar(box)
    return box, restart


def _answer(server: QLocalServer, tray: TrayApp) -> None:
    """Someone connected: a second start of LOQsmith says "show", and the installer says
    "quit" before it replaces this version. Only this user and administrators can write to
    the pipe (Qt leaves its permissions at Windows' default)."""
    sock = server.nextPendingConnection()
    if sock is None:
        return

    def read() -> None:
        word = bytes(sock.readAll().data())
        if word == b"quit":
            tray.quit()
        elif word == b"show":
            tray.open_panel()
    sock.readyRead.connect(read)
    sock.disconnected.connect(sock.deleteLater)
    if sock.bytesAvailable():
        read()


def _name_for_windows() -> None:
    """Without this, Windows calls the app "Python" in its notifications and on the taskbar.
    Only for an installed LOQsmith: the name belongs to its Start menu shortcut."""
    if sys.platform == "win32" and package.start_file():
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(package.APP_ID)


def _single_instance(app: QApplication) -> QLocalServer | None:
    """Return a server if we are the first instance; otherwise poke it and return None."""
    sock = QLocalSocket()
    sock.connectToServer(APP_ID)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.waitForBytesWritten(5000)      # until the app reads it, which it may be too busy for
        return None
    QLocalServer.removeServer(APP_ID)
    server = QLocalServer(app)
    server.listen(APP_ID)
    return server


def run(app: QApplication, tray: TrayApp) -> int:
    """Until the user quits, or Windows ends the session."""
    code = app.exec()
    if tray.timer.isActive():
        tray.stop()
    if tray.thread.isRunning():
        # Python would now destroy the thread, and Qt ends a program with a crash for that.
        # Nothing is lost by just leaving: the changes are the service's business.
        os._exit(code)
    return code


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    _name_for_windows()
    app = QApplication(argv)
    app.setApplicationName("LOQsmith")
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(mode_icon("balanced"))
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)     # for the parts Windows draws

    hardware = None
    if sys.platform == "win32":
        hardware = _connect_service()
        if hardware is None:
            journal.use_shared_state_if_installed()
        if hardware is None and not safety.is_admin():
            box, restart = service_missing_box()
            box.exec()
            if box.clickedButton() is restart:
                _relaunch_as_admin()
            return 0

    server = _single_instance(app)
    if server is None:
        return 0  # already running; it will open its panel

    debug_panel = "--panel" in argv
    tray = TrayApp(app, Backend(hardware), use_tray=not debug_panel)
    server.newConnection.connect(lambda: _answer(server, tray))
    if debug_panel or tray.tray is None:
        tray.panel.setWindowFlags(Qt.Window)  # normal window instead of a popup
        tray.panel.setWindowTitle("LOQsmith")
        tray.panel.show_near(None)
    elif os.environ.get("LOQSMITH_OPEN_PANEL"):
        tray.open_panel()
    return run(app, tray)


if __name__ == "__main__":
    sys.exit(main())
