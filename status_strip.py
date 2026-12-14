"""Passive field readouts. No timers or requests of their own."""

import time
from collections import deque

from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QMenu,
    QSizePolicy, QStyle, QStyleOptionToolButton, QStylePainter, QToolButton,
)

from display import eastern
from radio_tool import RadioTool


def duration(seconds):
    minutes, seconds = divmod(max(0, int(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


def file_size(size):
    if size < 1000:
        return f"{size} B"
    if size < 1_000_000:
        return f"{size / 1000:.1f} kB"
    return f"{size / 1_000_000:.1f} MB"


def traffic_icon(history):
    # Fixed time axis, shared vertical scale. Render at 2x for Retina displays.
    image = QPixmap(128, 36)
    image.setDevicePixelRatio(2)
    image.fill(Qt.GlobalColor.transparent)
    peak = max(1, max(max(tx, rx) for _, tx, rx in history))
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor("#d5e2e9"))
        painter.drawLine(0, 16, 64, 16)
        for index, color in enumerate(("#3565b5", "#085427")):
            points = QPolygonF([
                QPointF(62 - 2 * (history[-1][0] - sample[0]), 16 - 14 * sample[index + 1] / peak)
                for sample in reversed(history)
            ])
            painter.setPen(QPen(QColor(color), 1.5))
            painter.drawPolyline(points)
            painter.drawEllipse(points.first(), 1.5, 1.5)
    return QIcon(image)


class EventButton(QToolButton):
    """Keep the full event accessible while eliding long messages on screen."""

    def paintEvent(self, event):
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        with QStylePainter(self) as painter:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)
            rect = self.rect().adjusted(8, 0, -8, 0)
            text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                                 max(0, rect.width()))
            painter.setPen(self.palette().buttonText().color())
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)


class StatusStrip(QFrame):
    sections = {
        "traffic": "Link traffic",
        "ack": "Command acknowledgement",
        "pc": "Lynx computer",
        "speed": "Odometry speed",
        "gnss": "GNSS health",
        "log": "Logs and recording",
        "elapsed": "Connection duration",
        "age": "Last UGV message",
        "clock": "Eastern time",
    }

    def __init__(self, window):
        super().__init__()
        self.setObjectName("footer")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.settings = window.settings
        self.connected = self.field = self.recording = False
        self.previous = self.ack = None
        self.history = deque(maxlen=31)
        self.next_size = 0
        self.warning_until = 0
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(2)
        self.event = EventButton()
        self.event.setObjectName("latestEvent")
        self.event.setText("Activity")
        self.event.setToolTip("Open activity")
        self.event.setCursor(Qt.CursorShape.PointingHandCursor)
        self.event.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.event.clicked.connect(lambda: window.tabs.setCurrentWidget(window.activity))
        row.addWidget(self.event, 1)

        self.menu = QMenu(self)
        self.options = {}
        self.buttons = {}
        for key, title in self.sections.items():
            button = QToolButton()
            button.setAccessibleName(title)
            button.setToolTip(title)
            button.setObjectName(key)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            row.addWidget(button)
            self.buttons[key] = button
            option = self.menu.addAction(title)
            option.setCheckable(True)
            option.setChecked(self.settings.value("footer/" + key, True, type=bool))
            option.toggled.connect(lambda on, k=key: self.set_section(k, on))
            self.options[key] = option
        self.menu.addSeparator()
        self.menu.addAction("Show all", self.show_all)
        # Reserve space for changing digits to avoid moving click targets on every tick.
        for key, sample in (("age", "UGV 888 ms ago"), ("log", "LOG 88.8 MB"),
                            ("ack", "ACK 888 ms"), ("speed", "0.00 m/s")):
            button = self.buttons[key]
            button.setText(sample)
            button.ensurePolished()
            button.setMinimumWidth(button.sizeHint().width())
            button.setText("")
        self.buttons["ack"].setToolTip("Last command queue-to-ACK time · expires after 10 s")
        self.buttons["elapsed"].setToolTip("Time since connection attempt · Open activity")
        self.buttons["speed"].setToolTip("Odometry velocity · Open subsystem health")
        self.buttons["traffic"].setIconSize(QSize(64, 18))
        self.buttons["clock"].setToolTip("US Eastern time · right-click to customize")
        self.buttons["clock"].clicked.connect(lambda: self.menu.popup(
            self.buttons["clock"].mapToGlobal(self.buttons["clock"].rect().topLeft())))
        self.buttons["log"].clicked.connect(window.open_logs.click)
        self.buttons["elapsed"].clicked.connect(lambda: window.tabs.setCurrentWidget(window.activity))
        for key, name in (("pc", "Onboard PC"), ("speed", "Odometry"), ("gnss", "GNSS")):
            self.buttons[key].clicked.connect(lambda checked=False, n=name: window.show_signal(n))
        self.details = RadioTool(window)
        self.readings = self.details.readings
        for key in ("traffic", "ack", "age"):
            self.buttons[key].clicked.connect(self.details.open_diagnostics)

    def show_all(self):
        for option in self.options.values():
            option.setChecked(True)

    def contextMenuEvent(self, event):
        self.menu.popup(event.globalPos())

    def set_section(self, key, on):
        self.settings.setValue("footer/" + key, on)
        self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()

    def fit(self):
        # Keep feedback legible and never let optional readings impose a window minimum.
        reserve = 170
        if time.monotonic() < self.warning_until:
            reserve = min(self.width() // 2, max(reserve, self.event.fontMetrics().horizontalAdvance(
                self.event.text()) + 24))
        remaining = self.width() - reserve - 16
        for key in ("log", "age", "clock", "speed", "gnss", "traffic", "pc", "elapsed", "ack"):
            button = self.buttons[key]
            available = key == "clock" or self.connected
            if key in ("pc", "speed", "gnss"):
                available = self.field
            width = max(button.minimumWidth(), button.sizeHint().width()) + 2
            show = available and self.options[key].isChecked() and width <= remaining
            button.setVisible(show)
            if show:
                remaining -= width

    def begin(self, radio):
        self.previous = (time.monotonic(), radio.engine.bytes_tx, radio.engine.bytes_rx)
        self.ack = None
        self.history.clear()
        self.next_size = 0
        self.buttons["traffic"].setIcon(QIcon())
        self.buttons["traffic"].setText("↑ —   ↓ — kbps")
        self.buttons["traffic"].setToolTip("Serial traffic · TX blue, RX green · last 30 seconds")
        self.warning_until = 0

    def update_radio(self, engine, state, now):
        last, tx, rx = self.previous
        sent, received = engine.bytes_tx, engine.bytes_rx
        if now - last >= 1:
            scale = 8 / (1000 * (now - last))
            up, down = (sent - tx) * scale, (received - rx) * scale
            if now - last > 2:
                self.history.clear()
            while self.history and now - self.history[0][0] > 30:
                self.history.popleft()
            self.history.append((now, up, down))
            self.previous = (now, sent, received)
            self.buttons["traffic"].setIcon(traffic_icon(self.history))
            self.buttons["traffic"].setText(f"  ↑ {up:.1f}   ↓ {down:.1f} kbps")
        ack = "—"
        if self.ack and 0 <= time.time() - self.ack[0] < 10 and state in ("Radio ready", "Tailscale ready"):
            ack = f"{self.ack[1]:.0f} ms"
        self.buttons["ack"].setText("ACK " + ack)
        reliability = engine.reliability
        budget = engine.config.link.bandwidth_limit_bps
        values = (state, self.buttons["traffic"].text(), file_size(sent), file_size(received),
                  f"{budget / 1000:g} kbps", ack, str(reliability.retransmissions),
                  str(reliability.exhausted))
        for label, value in zip(self.readings.values(), values):
            label.setText(value)

    def update_logs(self, journal, now):
        recording = bool(journal.recording)
        if recording != self.recording or now >= self.next_size:
            self.next_size = now + 1
            self.recording = recording
            paths = ([journal.record_path] if recording else
                     [journal.folder / "events.jsonl", journal.folder / "console.log"])
            try:
                size = file_size(sum(path.stat().st_size for path in paths))
            except OSError:
                size = "—"
            log = self.buttons["log"]
            log.setText(("● REC " if recording else "LOG ") + size)
            style = "color: #ad302c; background: #ffebe7;" if recording else ""
            if log.styleSheet() != style:
                log.setStyleSheet(style)
            log.setToolTip(("Compressed link capture on disk" if recording else "Event and console logs")
                           + " · Open session folder")
        self.buttons["elapsed"].setText(duration(now - journal.start))

    def update_field(self, panel, snap):
        pc = self.buttons["pc"]
        speed = self.buttons["speed"]
        gnss = self.buttons["gnss"]
        system = panel.system if snap else None
        if system and -1 <= time.time() - panel.observed["Onboard PC"] < 8:
            cpu, temp, ram, disk = system
            pc.setText(f"CPU {cpu}%   RAM {ram}%   {temp}°C")
            pc.setToolTip(f"Lynx onboard PC · CPU temperature · Disk {disk}% used")
        else:
            pc.setText("CPU —   RAM —")
            pc.setToolTip("Waiting for Lynx onboard PC readings")
        velocity = "—"
        if (snap and (snap.health >> snap.ODOMETRY) & 3 == snap.OK
                and time.monotonic() - panel.diag_received < 8):
            velocity = panel.values.get("Odometry", "—")
        speed.setText(velocity if velocity != "—" else "— m/s")
        status = panel.rows["GNSS"].text() if snap else "Unknown"
        text = "GNSS " + ("—" if status in ("Unknown", "No report") else status)
        tip = ("RUTM50 · Map only · " if panel.router and snap and not ((snap.health >> snap.GNSS) & 3)
               else "Navigation receiver health · ") + status
        if status == "Map only" and panel.router and panel.satellites:
            text = f"Map · {panel.satellites} sat"
            tip = "RUTM50 · Map only · " + panel.router[1][2]
        level = panel.rows["GNSS"].data(Qt.ItemDataRole.UserRole) if snap else 0
        color = {2: "color: #965909;", 3: "color: #ad302c;"}.get(level, "")
        if gnss.styleSheet() != color:
            gnss.setStyleSheet(color)
        gnss.setText(text)
        gnss.setToolTip(tip)

    def refresh(self, window, state, snap):
        now = time.monotonic()
        self.connected = window.radio is not None
        self.field = self.connected and not window.simulation
        self.buttons["clock"].setText(eastern() + " ET")
        age = max(0, now - window.last_rx) if window.last_rx is not None else None
        age_text = "" if age is None else (f"{int(age * 1000)} ms" if age < 1 else f"{age:.1f} s")
        age_button = self.buttons["age"]
        age_button.setText(f"UGV {age_text} ago" if age_text else "UGV —")
        failed = state in ("Link lost", "Port unavailable", "Contract mismatch", "Jetson busy", "Tailscale offline")
        alert = failed or (
            self.connected and age is not None and age >= 3)
        color = "color: #94311d; background: #ffebe7;" if alert else ""
        if age_button.styleSheet() != color:
            age_button.setStyleSheet(color)
        if failed or window.status_warning:
            self.warning_until = max(self.warning_until, now + 1)
        if self.connected:
            self.update_radio(window.radio.engine, state, now)
            self.update_logs(window.journal, now)
            if self.field:
                self.update_field(window.health_panel, snap)
        self.details.connection(self.connected)
        self.fit()
