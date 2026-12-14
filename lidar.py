"""Read-only Pico status snapshots and an explicit, single-shot teaching request."""
import json
import math
import re
import time
from dataclasses import dataclass
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

STATES = {"reporting": "Reporting", "offline": "Unavailable", "silent": "No samples",
          "paused": "Paused", "invalid": "Invalid data"}
PHASES = {"idle": "Idle", "sent": "Sent · waiting for TEACH_OK",
          "teaching": "TEACH_OK · input paused", "done": "TEACH_DONE · verify field locally",
          "refused": "Request declined by Jetson", "unknown": "Outcome unknown · check locally"}


@dataclass(frozen=True)
class Reading:
    state: str
    flag: bool | None
    age: int | None
    samples: int
    transitions: int
    rate: float
    ready: bool
    phase: str
    token: str
    elapsed: int

    @classmethod
    def parse(cls, raw):
        if len(raw) > 220:
            return None
        try:
            row = json.loads(raw)
            if not isinstance(row, list) or len(row) != 10:
                return None
            r = cls(*row)
            if (r.state not in STATES or r.phase not in PHASES or type(r.ready) is not bool
                    or not re.fullmatch(r"(?:[a-f0-9]{32})?", r.token)
                    or any(type(n) is not int or n < 0 for n in (r.samples, r.transitions, r.elapsed))
                    or r.transitions > r.samples or r.elapsed > 36
                    or type(r.rate) not in (float, int) or not math.isfinite(r.rate) or r.rate < 0
                    or r.age is not None and (type(r.age) is not int or not 0 <= r.age <= 65535)):
                return None
            if r.state == "reporting":
                if type(r.flag) is not bool or r.age is None or r.age >= 600 or not r.samples:
                    return None
            elif r.flag is not None or r.ready:
                return None
            return r
        except (ValueError, TypeError, OverflowError, RecursionError):
            return None


def label(text, style=""):
    widget = QLabel(text)
    widget.setObjectName(style)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


class LidarDialog(QDialog):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.request = ""
        self.sent = 0
        self.setWindowTitle("LiDAR · Field monitor")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(13)
        head = QHBoxLayout()
        head.addWidget(label("LiDAR", "reviewHeading"))
        head.addStretch()
        self.badge = label("", "summary")
        head.addWidget(self.badge)
        layout.addLayout(head)
        layout.addWidget(label("TiM100   /   Pico USB   /   Input 1", "muted"))
        panel = QFrame()
        panel.setObjectName("picoCard")
        panel.setStyleSheet("QFrame#picoCard {background:#eff5fa; border-radius:10px;}"
                            "QFrame#picoCard QLabel {background:transparent;}")
        grid = QGridLayout(panel)
        grid.setContentsMargins(16, 14, 16, 14)
        grid.setSpacing(12)
        self.metrics = {}
        for i, title in enumerate(("Obstacle flag", "USB rate", "Sample age at send",
                                   "Samples", "Flag changes", "Scanner power")):
            grid.addWidget(label(title, "muted"), i//3*2, i%3)
            self.metrics[title] = label("—", "heading")
            grid.addWidget(self.metrics[title], i//3*2+1, i%3)
            grid.setColumnStretch(i%3, 1)
        layout.addWidget(panel)
        note = label("False can also occur with the scanner powered off. Verify power and coverage "
                     "locally. The Pico sends no range, angle or second field.", "reviewNotice")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addWidget(label("Field teaching", "section"))
        self.feedback = label("", "field")
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)
        buttons = QHBoxLayout()
        self.teach = QPushButton("Teach field…")
        self.teach.setAutoDefault(False)
        self.teach.clicked.connect(self.confirm)
        buttons.addWidget(self.teach)
        buttons.addStretch()
        close = self.close_button = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start(250)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def reading(self):
        w = self.owner
        if w.radio and w.radio.ready and w.station and w.app_fresh():
            return w.health_panel.pico
        return None

    def allowed(self, r):
        w = self.owner
        return bool(r and r.ready and r.state == "reporting" and r.phase not in ("sent", "teaching")
                    and not w.simulation and not w.field_busy() and not w.pending_until
                    and w.app_snapshot.state in ("idle", "stopped", "finished", "failed")
                    and not (w.tests_dialog and w.tests_dialog.timer.isActive())
                    and (not self.request or time.monotonic()-self.sent > 36))

    def refresh(self):
        r = self.reading()
        self.badge.setText("USB · " + (STATES[r.state] if r else "No report"))
        live = r and r.state == "reporting"
        values = [str(r.flag) if live else "—", f"{r.rate:g} Hz" if live else "—",
                  f"{r.age} ms" if live else "—", str(r.samples) if r and r.samples else "—",
                  str(r.transitions) if r and r.samples else "—", "Unknown"]
        for widget, text in zip(self.metrics.values(), values):
            widget.setText(text)
        status = PHASES[r.phase] if r else "No current Pico telemetry"
        if r and r.phase == "teaching":
            status += f" · {r.elapsed} s elapsed"
        if self.request:
            if r and r.token == self.request:
                if r.phase in ("done", "refused", "unknown"):
                    self.request = ""
            else:
                status = ("Waiting for Jetson acknowledgment" if time.monotonic()-self.sent < 6
                          else "No matching reply · check the scanner before retrying")
        self.feedback.setText(status)
        enabled = self.allowed(r)
        self.teach.setEnabled(enabled)
        self.hint.setText("Teaching can replace the stored field. Pico acknowledgments only confirm the USB command cycle."
                          if enabled else "Requires Field mode, an idle standby Jetson and fresh Pico samples. "
                          "Input pauses for 30 seconds during teaching.")

    def confirm(self):
        w = self.owner
        if not self.allowed(self.reading()):
            return
        answer = QMessageBox.warning(
            self, "Replace the scanner field?",
            "Confirm the robot is immobilized, scanner power and teach wiring are verified, "
            "and the existing configuration is backed up.\n\n"
            "This sends TEACH once. The Pico pauses readings for 30 seconds. Closing this window "
            "or disconnecting cannot cancel it. Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes or not self.allowed(self.reading()):
            return
        self.request = uuid4().hex
        self.sent = time.monotonic()
        msg = w.codec.types["AppCommand"](w.codec.stamp(), self.request, "lidar-teach",
                                          "tim100", "confirmed", False)
        try:
            w.station.send(21, msg, "LiDAR · teach field")
        except (ValueError, RuntimeError, OSError) as exc:
            QMessageBox.warning(self, "Teach request unconfirmed", str(exc))
        self.refresh()
