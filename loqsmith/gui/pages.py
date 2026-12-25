# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Pranjal Tripathi
"""The pages of the full window that change settings: Tuning, Fans and Device.

They only send requests and show what comes back; every value is checked by the service
(ops.py) again. What the user chose but has not applied yet survives new data.
"""
from PySide6.QtCore import QSize, Qt, Signal, Slot
from PySide6.QtWidgets import QFrame, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from . import controls, theme
from .device_view import DeviceView
from .hologram import number
from .widgets import FanCurveEditor

LABELS = {
    "cpu_spl": ("CPU sustained power limit", "W"),
    "cpu_sppt": ("CPU boost limit (slow PPT)", "W"),
    "cpu_fppt": ("CPU fast boost limit", "W"),
    "cpu_temp": ("CPU temperature limit", "°C"),
    "gpu_boost": ("GPU Dynamic Boost", "W"),
    "gpu_tgp": ("GPU TGP", "W"),
    "gpu_temp": ("GPU temperature limit", "°C"),
    "gpu_aux": ("GPU-related limit (meaning unconfirmed)", "W"),
}
TIPS = {
    "cpu_spl": "The power the processor may use all the time.",
    "cpu_sppt": "The power it may use for a while, until it has to go down to the sustained limit.",
    "cpu_fppt": "The highest peak, for a few seconds.",
    "cpu_temp": "The processor slows down so that it does not get hotter than this.",
    "gpu_boost": "Extra power for the GPU, taken from what the processor does not need.",
    "gpu_tgp": "The power the GPU may use without Dynamic Boost.",
    "gpu_temp": "The GPU slows down so that it does not get hotter than this.",
}
PRESETS = {"cool": "Cooler", "max-gpu": "More GPU power"}
FAN_PRESETS = [("lenovo", "Lenovo"), ("cool", "Cool"), ("max", "Max")]
EDGE = (3, 4, 6, 0)          # in line with the title on the left and the buttons on the right


def limit_name(key: str) -> str:
    return LABELS[key][0] if key in LABELS else key.replace("_", " ").capitalize()


def short_name(key: str) -> str:
    """Without "CPU" or "GPU", which the card already says."""
    name = limit_name(key).removeprefix("CPU ").removeprefix("GPU ")
    return name[:1].upper() + name[1:]


def with_unit(key: str, value) -> str:
    return f"{value} {LABELS[key][1]}" if key in LABELS else str(value)


class Page(QWidget):
    """Its controls follow two facts: whether a change is running, and whether LOQsmith may
    change anything on this laptop at all."""

    def __init__(self):
        super().__init__(objectName="page")
        self.busy = self.read_only = False

    @property
    def free(self) -> bool:
        return not (self.busy or self.read_only)

    def allow(self, busy: bool, read_only: bool) -> None:
        self.busy, self.read_only = busy, read_only
        self.refresh()

    def refresh(self) -> None:
        """Switch the controls on or off."""


def column(widget: QWidget, spacing: int = 8, margins=EDGE) -> QVBoxLayout:
    lay = QVBoxLayout(widget)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return lay


class Scroll(QScrollArea):
    """Scrolls its contents up and down where the window is too low for them. It never gets
    narrower than they are, so nothing is cut off at the side."""

    def __init__(self, inside: QWidget | None = None):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.NoFocus)                # the controls inside take the focus
        if inside:
            self.setWidget(inside)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        inside = self.widget().minimumSizeHint().width() if self.widget() else 0
        return QSize(inside + self.verticalScrollBar().sizeHint().width(), 120)


def titled_card(title: str) -> tuple[QFrame, QVBoxLayout]:
    box = controls.card()
    lay = column(box, 6, (16, 12, 12, 12))
    lay.addWidget(controls.label(title, "h2"))
    return box, lay


# ---- Tuning --------------------------------------------------------------------------------

class TuningRow(QWidget):
    """One limit. If the firmware takes any value in a range: a slider and a number box; if
    it takes only a few: a button for each."""

    edited = Signal()

    def __init__(self, row: dict):
        super().__init__(objectName="clear")
        self.key = row["key"]
        self.setToolTip(TIPS.get(self.key, ""))
        self.choices = self.slider = self.spin = None
        lay = column(self, 0, (0, 0, 0, 0))
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 4, 0)
        head.addWidget(controls.label(short_name(self.key), "name"), 1)
        lay.addLayout(head)
        if row.get("allowed") is not None:
            self.choices = controls.Segments(
                [(v, with_unit(self.key, v)) for v in row["allowed"]], stretch=False)
            self.choices.chosen.connect(self._chosen)
            head.addWidget(self.choices)
        else:
            step = row.get("step") or 1
            self.slider, self.spin = controls.LimitSlider(), controls.Spin()
            self.slider.setAccessibleName(short_name(self.key))
            self.spin.setAccessibleName(short_name(self.key))
            self.slider.setPageStep(step * 5)
            self.spin.setSuffix(with_unit(self.key, ""))
            for w in (self.slider, self.spin):
                w.setRange(row["min"], row["max"])
                w.setSingleStep(step)
            self.slider.valueChanged.connect(self.spin.setValue)
            self.spin.valueChanged.connect(self.slider.setValue)
            self.spin.valueChanged.connect(self.edited)
            head.addWidget(self.spin)
            lay.addWidget(self.slider)
        self.info = controls.label("", "dim")
        lay.addWidget(self.info)
        if row.get("note"):
            note = str(row["note"]).replace("->", "→")
            lay.addWidget(controls.label(note[:1].upper() + note[1:] + ".", "dim", wrap=True))
        self.row, self._shown, self._value = row, None, None
        self.load(row)

    def load(self, row: dict, keep: bool = False) -> None:
        """Show new data. keep: except over a value the user chose and has not applied."""
        chosen = self.value() if keep and self.is_changed() else None
        self.row = row
        now, own = row.get("current"), row["default"]
        words = [f"Now {with_unit(self.key, now)}"] if now is not None else []
        words.append(f"Lenovo's value {with_unit(self.key, own)}")
        if self.slider:
            words.append(f"allowed {row['min']} to {with_unit(self.key, row['max'])}")
            self.slider.set_marks(own, now)
        self.info.setText(", ".join(words))
        self._shown = now if now is not None else own
        self._show(chosen if chosen is not None else self._shown)

    def _show(self, value: int) -> None:
        self._value = value
        if self.choices:
            self.choices.choose(value)
            return
        for w in (self.slider, self.spin):
            w.blockSignals(True)
            w.setValue(int(value))
            w.blockSignals(False)
        self.slider.update()

    def _chosen(self, value: int) -> None:
        self._value = value
        self.edited.emit()

    def value(self) -> int:
        return self._value if self.choices else self.spin.value()

    def is_changed(self) -> bool:
        return self.value() != self._shown


class TuningPage(Page):
    request_features = Signal(dict)
    request_preset = Signal(str)

    def __init__(self):
        super().__init__()
        self.rows: dict[str, TuningRow] = {}
        lay = column(self)
        lay.addWidget(controls.label(
            "These limits work in Custom mode, and applying them switches to it. Only values "
            "that your laptop's firmware allows can be chosen.", wrap=True))
        self.preset_row = QHBoxLayout()
        self.preset_row.setSpacing(0)
        self.preset_buttons: dict[str, controls.Button] = {}
        lay.addLayout(self.preset_row)
        self.scroll = Scroll()
        lay.addWidget(self.scroll, 1)
        foot = QHBoxLayout()
        foot.setSpacing(0)
        self.pending = controls.label()
        self.revert_btn = controls.Button("Discard")
        self.revert_btn.clicked.connect(self._discard)
        self.apply_btn = controls.Button("Apply changes", main=True)
        self.apply_btn.clicked.connect(self._apply)
        foot.addWidget(self.pending, 1)
        foot.addWidget(self.revert_btn)
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)
        self._build([], "Reading the limits from the firmware…")
        self.refresh()

    def update_details(self, d: dict) -> None:
        rows = d.get("tuning") or []
        if rows and [r["key"] for r in rows] == list(self.rows):
            for r in rows:
                self.rows[r["key"]].load(r, keep=True)
        else:
            self._build(rows, "This laptop's firmware offers no limits that can be changed.")
        if list(d.get("presets") or {}) != list(self.preset_buttons):
            self._build_presets(d.get("presets") or {})
        self.refresh()

    def _build(self, rows: list[dict], nothing: str) -> None:
        self.rows = {r["key"]: TuningRow(r) for r in rows}
        inside = QWidget(objectName="clear")
        cards = QHBoxLayout(inside)
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(12)
        order = {key: i for i, key in enumerate(LABELS)}
        for title, of_cpu in (("Processor", True), ("Graphics", False)):
            keys = sorted((k for k in self.rows if k.startswith("cpu_") == of_cpu),
                          key=lambda k: order.get(k, len(order)))
            if not keys:
                continue
            box, lay = titled_card(title)
            for key in keys:
                self.rows[key].edited.connect(self.refresh)
                lay.addWidget(self.rows[key])
            lay.addStretch()
            cards.addWidget(box, 1)
        if not rows:
            cards.addWidget(controls.label(nothing), 1, Qt.AlignTop)
        self.scroll.setWidget(inside)                  # Qt deletes the one before

    def _build_presets(self, presets: dict) -> None:
        while self.preset_row.count():
            w = self.preset_row.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.preset_buttons = {}
        if presets:
            self.preset_row.addWidget(controls.label("Presets", "name"))
            self.preset_row.addSpacing(8)
        for name, values in presets.items():
            b = controls.Button(PRESETS.get(name) or name.replace("-", " ").capitalize())
            b.setToolTip("Sets at once: " + ", ".join(
                f"{limit_name(k)} {with_unit(k, v)}" for k, v in values.items()))
            b.clicked.connect(lambda _=False, n=name: self.request_preset.emit(n))
            self.preset_buttons[name] = b
            self.preset_row.addWidget(b)
        self.preset_row.addStretch()

    def changes(self) -> dict:
        return {k: r.value() for k, r in self.rows.items() if r.isEnabled() and r.is_changed()}

    @Slot()
    def refresh(self) -> None:
        for row in self.rows.values():
            row.setEnabled(bool(row.row.get("writable")) and not self.read_only)
        n = len(self.changes())
        self.pending.setText(f"{n} change{'s' * (n > 1)}, not applied yet" if n else "")
        for b in (self.apply_btn, self.revert_btn):
            b.setEnabled(bool(n) and self.free)
        for b in self.preset_buttons.values():
            b.setEnabled(self.free)

    def _apply(self) -> None:
        if self.changes():
            self.request_features.emit(self.changes())

    def _discard(self) -> None:
        for r in self.rows.values():
            r.load(r.row)
        self.refresh()


# ---- Fans ----------------------------------------------------------------------------------

class FansPage(Page):
    request_curve = Signal(list)
    request_verify = Signal()

    def __init__(self):
        super().__init__()
        self.fan: dict = {}
        self.curves: dict[str, list] = {}
        self.custom_mode = False
        lay = column(self)
        lay.addWidget(controls.label(
            "Both fans follow this curve in Custom mode, and applying it switches to it. "
            "No point can go below Lenovo's curve; for quieter fans use Quiet mode.",
            wrap=True))
        self.lock = QFrame(objectName="banner")
        row = QHBoxLayout(self.lock)
        row.setContentsMargins(12, 4, 6, 4)
        row.addWidget(controls.label(
            "Before the first change, LOQsmith has to check how this BIOS stores a fan curve. "
            "It writes the present curve back unchanged.", wrap=True), 1)
        self.verify_btn = controls.Button("Check now", own=theme.WARN)
        self.verify_btn.clicked.connect(self.request_verify)
        row.addWidget(self.verify_btn)
        self.lock.hide()
        lay.addWidget(self.lock)
        self.editor = FanCurveEditor()
        self.editor.changed.connect(self.refresh)
        lay.addWidget(self.editor, 1)
        foot = QHBoxLayout()
        foot.setSpacing(0)
        self.presets = controls.Segments(FAN_PRESETS, stretch=False)
        self.presets.chosen.connect(self._load_preset)
        foot.addWidget(self.presets)
        foot.addSpacing(10)
        self.state = controls.label("", wrap=True)
        foot.addWidget(self.state, 1)
        self.revert_btn = controls.Button("Discard")
        self.revert_btn.clicked.connect(lambda: self.editor.set_levels(self.fan["levels"]))
        foot.addWidget(self.revert_btn)
        self.apply_btn = controls.Button("Apply curve", main=True)
        self.apply_btn.clicked.connect(lambda: self.request_curve.emit(list(self.editor.levels)))
        foot.addWidget(self.apply_btn)
        lay.addLayout(foot)
        self.refresh()

    def update_state(self, st: dict) -> None:
        if self.custom_mode != (st.get("mode_name") == "custom"):
            self.custom_mode = not self.custom_mode
            self.refresh()

    def update_details(self, d: dict) -> None:
        drawn = list(self.editor.levels) if self.unsaved() else None
        self.fan = d.get("fan") or {}
        self.curves = {"lenovo": self.fan.get("baseline"), **(d.get("fan_presets") or {})}
        self.editor.set_data(self.fan.get("levels"), self.fan.get("baseline"),
                             self.fan.get("rpm"), self.fan.get("temps"))
        if drawn and len(drawn) == len(self.editor.levels):
            self.editor.set_levels(drawn)
        self.refresh()

    def unsaved(self) -> bool:
        return bool(self.fan.get("levels")) and self.editor.levels != list(self.fan["levels"])

    def _load_preset(self, name: str) -> None:
        self.editor.set_levels(self.curves.get(name) or self.editor.levels)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        ready = bool(self.fan.get("verified")) and bool(self.editor.levels)
        self.lock.setVisible(bool(self.fan.get("levels")) and not ready and not self.read_only)
        self.verify_btn.setEnabled(self.free)
        self.editor.setEnabled(ready and not self.read_only)
        for b in self.presets.buttons.values():
            b.setEnabled(ready and self.free)
        same = [k for k, curve in self.curves.items() if curve and curve == self.editor.levels]
        self.presets.choose(same[0] if same else None)
        for b in (self.apply_btn, self.revert_btn):
            b.setEnabled(ready and self.free and self.unsaved())
        if "error" in self.fan:
            words = f"The fan data could not be read: {self.fan['error']}"
        elif not self.editor.levels:
            words = ""
        elif self.unsaved():
            words = "Not applied yet"
        else:
            words = ("The fans follow this curve now" if self.custom_mode
                     else "Used as soon as Custom mode is on")
        self.state.setText(words)


# ---- Device: battery, keyboard, touchpad, screen -------------------------------------------

class DevicePage(Page):
    request_battery_mode = Signal(str)
    request_lock = Signal(str, bool)
    request_backlight = Signal(int)
    request_refresh = Signal(int)

    LOCKS = (("fn_lock", "Fn lock", "F1 to F12 work without holding Fn", ""),
             ("win_key_lock", "Windows key lock", "The key does nothing, so it can't stop a game",
              "Only the key on the built-in keyboard."),
             ("touchpad_lock", "Touchpad lock", "The touchpad stops responding",
              "Keep a mouse handy. Without one, press Space to unlock it again. If you have "
              "used something else since, press Tab until you are back here first."))

    def __init__(self):
        super().__init__()
        self.st: dict = {}
        lay = QHBoxLayout(self)
        lay.setContentsMargins(*EDGE)
        lay.setSpacing(12)
        cards = QWidget(objectName="clear")
        left = column(cards, 10, (0, 0, 0, 0))

        box, inside = titled_card("Battery")
        self.battery = controls.Segments([("normal", "Normal"), ("conservation", "Conservation"),
                                          ("rapid", "Rapid charge")])
        for key, tip in (("normal", "Charges to 100%."),
                         ("conservation", "Stops at about 80% while plugged in, so the battery "
                                          "ages more slowly. Best if the laptop is mostly on "
                                          "its charger."),
                         ("rapid", "Charges faster, with more heat. Turns conservation off.")):
            self.battery.buttons[key].setToolTip(tip)
        self.battery.chosen.connect(lambda key: self.request_battery_mode.emit(key))
        self.battery_info = controls.label("", "dim", wrap=True)
        inside.addWidget(self.battery)
        inside.addWidget(self.battery_info)
        left.addWidget(box)

        box, inside = titled_card("Keyboard and touchpad")
        row = QHBoxLayout()
        row.addWidget(controls.label("Light", "name"))
        row.addSpacing(12)
        self.backlight = controls.Segments([(0, "Off"), (1, "Low"), (2, "High")])
        self.backlight.chosen.connect(lambda level: self.request_backlight.emit(level))
        row.addWidget(self.backlight, 1)
        inside.addLayout(row)
        self.locks: dict[str, controls.Switch] = {}
        for key, name, note, tip in self.LOCKS:
            switch = controls.Switch(name, note, tip)
            switch.clicked.connect(lambda on, k=key: self.request_lock.emit(k, on))
            self.locks[key] = switch
            inside.addWidget(switch)
        left.addWidget(box)

        box, inside = titled_card("Built-in screen")
        self.screen = controls.Segments()
        self.screen.chosen.connect(lambda hz: self.request_refresh.emit(hz))
        self.screen_info = controls.label("", "dim", wrap=True)
        inside.addWidget(self.screen)
        inside.addWidget(self.screen_info)
        left.addWidget(box)
        left.addStretch()
        lay.addWidget(Scroll(cards))

        right = QVBoxLayout()
        lay.addLayout(right, 1)
        self.view = DeviceView()
        right.addWidget(self.view, 1)
        right.addWidget(controls.label(
            "Battery, keyboard and touchpad changes are read back and logged, and Restore all "
            "puts them back. The refresh rate is a normal Windows setting.", "dim", wrap=True))
        self.refresh()

    def update_state(self, st: dict) -> None:
        self.st = st
        dev, shown = st.get("devices") or {}, st.get("display")
        self.view.update_state(st)
        self.battery.choose(dev.get("battery_mode"))
        self.battery_info.setText(self._battery_words())
        light = dev.get("keyboard_backlight") or {}
        for level, b in self.backlight.buttons.items():
            b.setVisible(level <= light.get("max", 2))
        self.backlight.choose(light.get("level"))
        for key, switch in self.locks.items():
            switch.setChecked(bool(dev.get(key)))
        self.screen.set_options((hz, f"{hz} Hz") for hz in (shown or {}).get("rates") or [])
        self.screen.choose((shown or {}).get("hz"))
        self.screen_info.setText(
            "The built-in screen is off." if shown is None else
            "A lower rate saves battery, a higher one makes games and scrolling smoother.")
        self.refresh()

    def _battery_words(self) -> str:
        b = self.st.get("battery") or {}
        words = []
        if number(b.get("percent")) is not None:
            words.append(f"{b['percent']}% charged, "
                         f"{'plugged in' if b.get('on_ac') else 'on battery'}.")
        if number(b.get("health_percent")) is not None:
            full, new = number(b.get("full_mwh")), number(b.get("design_mwh"))
            size = f" ({full / 1000:.1f} of {new / 1000:.1f} Wh)" if full and new else ""
            words.append(f"Health {b['health_percent']:.0f}%{size}.")
        if number(b.get("cycles")) is not None:
            words.append(f"Charged {b['cycles']} times.")
        if (self.st.get("devices") or {}).get("battery_mode") is None and self.st:
            words.append("Its charging mode can't be changed on this laptop.")
        return " ".join(words)

    def refresh(self) -> None:
        dev = self.st.get("devices") or {}
        for buttons, known in ((self.battery.buttons, dev.get("battery_mode")),
                               (self.backlight.buttons, dev.get("keyboard_backlight"))):
            for b in buttons.values():
                b.setEnabled(known is not None and self.free)
        for key, switch in self.locks.items():
            switch.setEnabled(dev.get(key) is not None and self.free)
        for b in self.screen.buttons.values():         # a Windows setting, never read-only
            b.setEnabled(not self.busy)
