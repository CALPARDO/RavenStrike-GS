"""Live radio diagnostics and explicit, offline RFD maintenance."""

import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from PySide6.QtCore import QEvent, QStandardPaths, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QHBoxLayout,
    QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from modem import (
    CHOICES, COMMON, LABELS, LIMITS, PAIRED, SIDES, ModemError, known, locked, maintain, register, validate,
)


def label(text, role="muted"):
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setObjectName(role)
    return item


def note(text, role="muted"):
    item = label(text, role)
    item.setWordWrap(True)
    return item


def description(key, value):
    return CHOICES.get(key, {}).get(value, str(value)) + (" dBm" if key == 4 else "")


def backup_folder():
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "radio-backups"


def backup(radios, changes):
    folder = backup_folder()
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / datetime.now(timezone.utc).strftime("pair-%Y%m%dT%H%M%S-%fZ.json")
    with path.open("x", encoding="utf-8") as stream:
        json.dump({side: {"before": asdict(radio), "requested": delta}
                   for side, radio, delta in zip(SIDES, radios, changes)}, stream, indent=2)
    return path


class Work(QThread):
    progress = Signal(str)

    def __init__(self, port, before, changes):
        super().__init__()
        self.port, self.before, self.changes = port, before, changes
        self.result = self.path = None
        self.error = ""

    def run(self):
        try:
            if self.before:
                self.path = backup(self.before, self.changes)
            self.result = maintain(self.port, self.before, self.changes, self.progress.emit)
        except Exception as exc:
            self.error = str(exc) or "Maintenance failed. Verify both radios before use."


class Editor(QWidget):
    def __init__(self, side, update):
        super().__init__()
        self.update_summary = update
        self.inputs = {}
        self.side = side
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 8)
        self.identity = note("")
        layout.addWidget(self.identity)
        self.scroll = QScrollArea()
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        layout.addWidget(self.scroll)
        self.populate(None)

    def populate(self, radio):
        self.inputs.clear()
        self.radio = radio
        content = QWidget()
        content.setObjectName("modemForm")
        self.scroll.setWidget(content)
        stack = QVBoxLayout(content)
        stack.setContentsMargins(4, 2, 6, 4)
        if not radio:
            self.identity.setText(("Local modem  ·  USB at the ground station" if self.side == 0 else
                                   "Remote modem  ·  Reached through the GS radio"))
            stack.addStretch()
            stack.addWidget(label("Read the pair to load settings", "heading"))
            stack.addWidget(note("Select the GS serial port using the top-right radio button. Leave "
                                 "the field connection disconnected. Verify both antennas and keep "
                                 "the vehicle stationary with drives disabled."))
            stack.addWidget(note("Both radios must be powered and linked. Reads enter command mode "
                                 "temporarily. Changes stay here until you approve the review."))
            stack.addStretch()
            return
        self.identity.setText(f"{radio.model}    ·    ID {radio.uid}")
        basic = QGridLayout()
        stack.addLayout(basic)
        more = QPushButton("Advanced settings")
        more.setCheckable(True)
        more.setObjectName("mapTool")
        stack.addWidget(more)
        extra = QWidget()
        advanced = QGridLayout(extra)
        advanced.setContentsMargins(0, 0, 0, 0)
        extra.hide()
        stack.addWidget(extra)
        stack.addStretch()
        more.toggled.connect(extra.setVisible)
        more.toggled.connect(lambda on: more.setText("Hide advanced settings" if on else "Advanced settings"))
        for grid, keys in ((basic, COMMON), (advanced, [k for k in radio.values if k not in COMMON])):
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(6)
            grid.setColumnStretch(0, 1)
            for column, title in enumerate(("Parameter", "Current", "Proposed")):
                grid.addWidget(label(title, "section"), 0, column)
            for row, k in enumerate(keys, 1):
                value = radio.values[k]
                title = LABELS.get(k, radio.names[k])
                if not known(radio, k):
                    title = radio.names[k]
                name = label(title + ("  ·  Pair" if k in PAIRED and not locked(radio, k) else ""), "field")
                name.setToolTip(f"{register(k)} · {radio.names[k]}")
                grid.addWidget(name, row, 0)
                grid.addWidget(label(description(k, value)), row, 1)
                reason = locked(radio, k)
                if reason:
                    grid.addWidget(note(reason), row, 2)
                    continue
                if k in CHOICES:
                    entry = QComboBox()
                    for number, text in CHOICES[k].items():
                        entry.addItem(text, number)
                    if entry.findData(value) < 0:
                        entry.addItem(f"Current · {value}", value)
                    entry.setCurrentIndex(entry.findData(value))
                    entry.currentIndexChanged.connect(self.update_summary)
                else:
                    lo, hi = LIMITS[k]
                    if not lo <= value <= hi:
                        grid.addWidget(label("Outside supported range"), row, 2)
                        continue
                    entry = QSpinBox()
                    entry.setRange(lo, hi)
                    entry.setValue(value)
                    if k == 4:
                        entry.setSuffix(" dBm")
                    entry.valueChanged.connect(self.update_summary)
                entry.installEventFilter(self)
                entry.setMinimumWidth(180)
                entry.setAccessibleName(SIDES[self.side] + " " + title)
                entry.setToolTip(name.toolTip() + (" · Must match both radios" if k in PAIRED else ""))
                self.inputs[k] = entry
                grid.addWidget(entry, row, 2)

    def eventFilter(self, obj, event):
        # Scrolling through the form must never adjust settings.
        if event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    def edits(self):
        changes = {}
        for k, entry in self.inputs.items():
            value = entry.currentData() if isinstance(entry, QComboBox) else entry.value()
            changed = value != self.radio.values[k]
            if changed:
                changes[k] = value
            style = "background: #e1f5f0; color: #075e55;" if changed else ""
            if entry.styleSheet() != style:
                entry.setStyleSheet(style)
        return changes


class RadioTool(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.owner = window
        self.worker = self.radios = self.source = None
        self.setWindowTitle("Radio")
        self.resize(730, 595)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(10)
        self.port_label = note("")
        outer.addWidget(self.port_label)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs, 1)
        page = QWidget()
        self.tabs.addTab(page, "Diagnostics")
        grid = QGridLayout(page)
        grid.setContentsMargins(18, 18, 18, 18)
        grid.setSpacing(10)
        self.readings = {}
        for i, title in enumerate(("Connection", "Link traffic", "Total sent", "Total received",
                                   "GS transmit budget", "Command ACK", "Retries", "Exhausted")):
            card = QFrame()
            card.setObjectName("card")
            layout = QVBoxLayout(card)
            layout.addWidget(label(title))
            value = label("—", "heading")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(value)
            self.readings[title] = value
            grid.addWidget(card, i // 2, i % 2)
        grid.addWidget(note("Totals include bridge framing and control messages. ACK measures queue to "
                            "peer acknowledgement. Exhausted counts messages that ran out of retries."), 4, 0, 1, 2)
        self.editors = [Editor(i, self.summary) for i in range(2)]
        for side, editor in zip(SIDES, self.editors):
            self.tabs.addTab(editor, side + " radio")
        self.notice = note("", "summary")
        outer.addWidget(self.notice)
        actions = QHBoxLayout()
        outer.addLayout(actions)
        self.files = QPushButton("Backups")
        self.files.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(backup_folder()))))
        actions.addWidget(self.files)
        actions.addStretch()
        self.match = QPushButton("Match pair")
        self.match.setToolTip("Copy this tab’s edited pair settings to the other radio for review")
        self.match.clicked.connect(self.match_pair)
        actions.insertWidget(1, self.match)
        self.read = QPushButton("Read pair…")
        self.read.clicked.connect(self.read_pair)
        self.reset = QPushButton("Discard edits")
        self.reset.clicked.connect(lambda: self.populate(self.radios))
        self.apply = QPushButton("Review changes…")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self.review)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for button in (self.read, self.reset, self.apply, close):
            button.setAutoDefault(False)
            actions.addWidget(button)
        for button in (self.match, self.files):
            button.setAutoDefault(False)
        self.tabs.currentChanged.connect(self.summary)
        window.port.currentTextChanged.connect(self.invalidate)
        self.previous_state = None
        self.summary()

    def open_diagnostics(self):
        self.tabs.setCurrentIndex(0)
        self.summary()
        self.show()
        self.raise_()
        self.activateWindow()

    def invalidate(self):
        if self.radios:
            self.populate(None)
        else:
            self.summary()

    def populate(self, radios):
        self.radios = radios
        for index, editor in enumerate(self.editors):
            editor.populate(radios[index] if radios else None)
        self.summary()

    def connection(self, connected):
        if connected != self.previous_state:
            self.previous_state = connected
            if connected:
                self.invalidate()
            else:
                for value in self.readings.values():
                    value.setText("—")
                self.readings["Connection"].setText("Disconnected")
            self.summary()

    def summary(self):
        port = self.owner.port.currentText().strip()
        active = self.owner.radio is not None
        busy = self.worker is not None
        offline = bool(port and not active and not busy)
        configuring = self.tabs.currentIndex() != 0
        if getattr(self.owner.radio, "network", False) and not configuring:
            self.port_label.setText("Lynx Jetson    ·    Tailscale")
        else:
            self.port_label.setText(f"{port or 'No port selected'}    ·    460800 baud    ·    RTS/CTS")
        self.files.setVisible(backup_folder().is_dir())
        self.match.setVisible(configuring and bool(self.radios))
        self.match.setEnabled(False)
        self.read.setVisible(configuring)
        self.read.setEnabled(offline)
        self.reset.setVisible(configuring and bool(self.radios))
        self.apply.setVisible(configuring and bool(self.radios))
        if busy:
            return
        self.reset.setEnabled(False)
        self.apply.setEnabled(False)
        if not configuring:
            text = ("Live readings from the current field connection." if active else
                    "Connect from the top-right radio button for live diagnostics. Configuration requires a disconnected GS.")
        elif active:
            text = "End the mission and disconnect with the top-right radio button before maintenance."
        elif not port:
            text = "Select a serial port with the top-right radio button first."
        elif not self.radios:
            text = "Offline maintenance  ·  Read both modems before making changes."
        else:
            changes = tuple(e.edits() for e in self.editors)
            text = "Pair settings must match. Review both tabs before saving."
            if any(changes):
                self.reset.setEnabled(True)
                source = self.tabs.currentIndex() - 1
                self.match.setEnabled(any(k in PAIRED and k in self.editors[1-source].inputs
                                          and changes[1-source].get(k) != v
                                          for k, v in changes[source].items()))
                try:
                    validate(self.radios, changes)
                except ModemError as exc:
                    text = str(exc)
                else:
                    text = f"Unsaved changes    ·    GS {len(changes[0])}    ·    Lynx {len(changes[1])}"
                    self.apply.setEnabled(offline and port == self.source)
        self.notice.setText(text)

    def match_pair(self):
        index = self.tabs.currentIndex() - 1
        if index not in (0, 1) or self.worker or not self.radios:
            return
        target = self.editors[1-index]
        for key, value in self.editors[index].edits().items():
            if key in PAIRED and key in target.inputs:
                entry = target.inputs[key]
                if isinstance(entry, QComboBox):
                    entry.setCurrentIndex(entry.findData(value))
                else:
                    entry.setValue(value)

    def read_pair(self):
        port = self.owner.port.currentText().strip()
        answer = QMessageBox.warning(self, "Enter radio maintenance?",
            f"Use {port} to query both radios? This interrupts data and transmits over RF. "
            "Any pending edits will be discarded.\n\nProceed only after verifying antennas, "
            "power, the intended modem pair and that all drives and outputs are isolated.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer == QMessageBox.StandardButton.Yes:
            self.start(port)

    def review(self):
        changes = tuple(e.edits() for e in self.editors)
        try:
            warnings = validate(self.radios, changes)
        except ModemError as exc:
            self.notice.setText(str(exc))
            return
        radios = self.radios
        dialog = QDialog(self)
        dialog.setWindowTitle("Review radio changes")
        dialog.resize(620, 480)
        layout = QVBoxLayout(dialog)
        layout.addWidget(note("Changed radios will save to flash and restart, Lynx first. "
                              "The GS will check both IDs and read settings back after relinking.", "summary"))
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("modemForm")
        rows = QVBoxLayout(content)
        for side, radio, delta in zip(SIDES, radios, changes):
            rows.addWidget(label(f"{side}   ·   {radio.uid}" + ("" if delta else "   ·   unchanged"), "section"))
            for k, value in delta.items():
                rows.addWidget(label(f"{LABELS[k]}    {description(k, radio.values[k])}  →  {description(k, value)}", "field"))
        for warning in warnings:
            rows.addWidget(note(warning, "reviewNotice"))
        rows.addStretch()
        area.setWidget(content)
        layout.addWidget(area)
        confirm = QCheckBox("Both modems have correct antennas, isolated outputs and direct recovery access.")
        layout.addWidget(confirm)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        save = buttons.addButton("Save and restart", QDialogButtonBox.ButtonRole.AcceptRole)
        save.setEnabled(False)
        save.setAutoDefault(False)
        confirm.toggled.connect(save.setEnabled)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() and self.radios is radios:
            self.start(self.source, radios, changes)
        dialog.deleteLater()

    def start(self, port, before=None, changes=None):
        if (self.worker or self.owner.radio or not port or port != self.owner.port.currentText().strip()
                or (before and self.radios is not before)):
            self.notice.setText("Port or connection changed. Disconnect and read again.")
            return
        if self.owner.updates and not self.owner.updates.rs_link(1):
            self.notice.setText("An update is installing. Retry after restart.")
            return
        self.owner.setProperty("modemBusy", True)
        self.worker = Work(port, before, changes)
        self.worker.progress.connect(self.notice.setText)
        self.worker.finished.connect(self.finished_work)
        self.owner.radio_dialog.hide()
        self.owner.link.setEnabled(False)
        self.tabs.setEnabled(False)
        self.match.setEnabled(False)
        self.apply.setEnabled(False)
        self.reset.setEnabled(False)
        self.read.setEnabled(False)
        self.notice.setText("Starting radio maintenance…")
        self.worker.start()

    def finished_work(self):
        work, self.worker = self.worker, None
        self.owner.setProperty("modemBusy", False)
        if self.owner.updates:
            self.owner.updates.rs_link(0)
        self.owner.link.setEnabled(True)
        self.tabs.setEnabled(True)
        self.source = work.port
        self.populate(work.result if work.port == self.owner.port.currentText().strip() else None)
        if work.error:
            self.notice.setText(work.error)
            QMessageBox.warning(self, "Radio maintenance incomplete", work.error +
                                (f"\n\nBackup saved to {work.path}" if work.path else ""))
        elif work.before:
            self.notice.setText("Pair verified by readback. Reconnect from the top-right button to verify field telemetry.")
        work.deleteLater()

    def reject(self):
        if not self.worker:
            super().reject()

    def closeEvent(self, event):
        if self.worker:
            event.ignore()
        else:
            super().closeEvent(event)
