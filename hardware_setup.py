"""Hardware setup uses the health panel's field reports and optional private detail reads."""
import time
from collections import deque

from PySide6.QtCore import QBuffer, QIODevice, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from setup_feed import POLL, Feed

PAGES = {
    "Overview": ("Start with the field reports. Open a device for its readings and checks.",
                 ("Mission FSM", "Command guard", "E-stop", "Battery", "Power I/O", "Nav2", "Spatial scan",
                  "Pico USB", "GNSS", "Camera", "Perception", "Cleaning")),
    "Lynx": ("Power switches show the last latched state. Confirm power locally before servicing equipment.",
             ("E-stop", "Battery", "Battery pack", "Charger", "Power I/O", "Motor driver", "Wheel speeds", "Onboard PC")),
    "Jetson": ("Onboard computer, field services and USB enumeration. A USB listing alone cannot verify data flow.",
               ("Jetson", "Command guard", "Mission FSM")),
    "Network": ("Open the Jetson’s device links on Tailscale. Device access may require a separate login.", ("Radio",)),
    "Radio": ("", ()),
    "GNSS": ("RUTM50 positions are for the map only. Course requires movement. Local yaw uses a separate reference.",
             ("GNSS",)),
    "IMU & odometry": ("Local attitude and wheel estimates. Stationary drift uses up to 60 seconds of readings.",
                       ("IMU", "Local pose", "Wheel odometry", "Wheel speeds", "EKF monitor")),
    "LiDAR": ("", ()),
    "Camera": ("A snapshot reads one existing RGB frame. Use the camera test to verify synchronized depth.",
               ("Camera", "Perception")),
    "UR5e": ("Check Lynx AUX separately from arm power. Controller feedback is read-only. No automatic power changes.",
             ("Power I/O", "E-stop")),
    "Collector": ("Cleaning availability comes from the action server. The interface check never sends a goal.",
                  ("Cleaning", "Mission FSM", "Perception")),
    "Lighting": ("Preview of commanded pixels, channel order left to right. Verify physical output at the robot.", ()),
    "Gamepad": ("Raw axes and zero-based button numbers from the Lynx joystick driver.", ("Joystick",)),
}
CHECKS = {"Overview": "mission", "Lynx": "battery", "Jetson": "resources", "Network": "router",
          "GNSS": "geographic", "IMU & odometry": "odom", "Camera": "camera", "UR5e": "arm",
          "Collector": "clean", "Lighting": "led-left"}


def label(text="", role=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    widget.setWordWrap(True)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return widget


def button(text, action):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    return widget


class Readings(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(18, 14, 18, 14)
        self.grid.setHorizontalSpacing(20)
        self.grid.setVerticalSpacing(12)
        self.grid.setColumnMinimumWidth(0, 144)
        self.grid.setColumnStretch(1, 1)
        self.cells = []

    def display(self, rows, levels=None):
        while len(self.cells) < len(rows):
            pair = (label("", "muted"), label())
            for i, widget in enumerate(pair):
                self.grid.addWidget(widget, len(self.cells), i)
            self.cells.append(pair)
        for i, pair in enumerate(self.cells):
            for widget in pair:
                widget.setVisible(i < len(rows))
            if i < len(rows):
                name, value = rows[i]
                pair[0].setText(name)
                pair[1].setText(value or "—")
                tone = (levels or {}).get(name)
                color = {2: "#845207", 3: "#a73030"}.get(tone, "")
                style = f"color: {color}; font-weight: 600;" if color else ""
                if pair[1].styleSheet() != style:
                    pair[1].setStyleSheet(style)
        self.setVisible(bool(rows))


class Strip(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(68)
        self.frames = {}

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            step = self.width()/24
            for row, name in enumerate(("Channel 1", "Channel 2")):
                frame = self.frames.get(name)
                for i in range(24):
                    color = "#" + frame[i*6:i*6+6] if frame else "#dce4ec"
                    painter.setBrush(QColor(color))
                    painter.drawRoundedRect(int(i*step), 5+32*row, max(2, int(step)-3), 24, 4, 4)


def picture(data):
    source = QBuffer()
    source.setData(data)
    source.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(source, b"JPEG")
    size = reader.size()
    if 0 < size.width() <= 384 and 0 < size.height() <= 384:
        return QPixmap.fromImage(reader.read())
    return QPixmap()


class HardwareSetup(QDialog):
    pages = tuple(PAGES)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setWindowTitle("Hardware Setup")
        self.resize(960, 670)
        self.page = ""
        self.feed = Feed(None, "")
        self.drift = deque(maxlen=200)
        self.connection = None
        self.fixes = deque(maxlen=15)
        self.last_picture = None
        self.summary = []
        shell = QVBoxLayout(self)
        shell.setContentsMargins(18, 16, 18, 14)
        shell.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("Hardware Setup", "heading"))
        top.addStretch()
        self.origin = label("", "muted")
        top.addWidget(self.origin)
        shell.addLayout(top)
        body = QHBoxLayout()
        body.setSpacing(16)
        shell.addLayout(body, 1)
        self.nav = QListWidget()
        self.nav.setAccessibleName("Hardware pages")
        self.nav.setObjectName("hardwareNav")
        self.nav.addItems(self.pages)
        self.nav.setFixedWidth(max(172, self.nav.sizeHintForColumn(0)+32))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.addWidget(self.nav)
        self.stack = QStackedWidget()
        body.addWidget(self.stack, 1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.stack.addWidget(self.scroll)
        content = QWidget()
        content.setStyleSheet("QWidget#setupPage { background: #fcfdfd; }")
        content.setObjectName("setupPage")
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 2, 8, 8)
        layout.setSpacing(12)
        self.title = label("", "heading")
        self.hint = label("", "muted")
        self.base = Readings()
        self.details = Readings()
        self.subtitle = label("", "section")
        self.leds = Strip()
        self.image = label()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption = label("", "muted")
        for widget in (self.title, self.hint, self.base, self.subtitle, self.details,
                       self.leds, self.image, self.caption):
            layout.addWidget(widget)
        layout.addStretch()
        self.embedded = {"Radio": owner.strip.details, "LiDAR": owner.lidar_dialog}
        for child in self.embedded.values():
            child.setParent(self.stack, Qt.WindowType.Widget)
            child.close_button.hide()
            self.stack.addWidget(child)
        footer = QHBoxLayout()
        self.checks = button("View checks", self.show_checks)
        self.links = button("Device links ↗", self.open_links)
        self.capture = button("Take snapshot", self.snapshot)
        self.copy = button("Copy readings", self.copy_readings)
        for widget in (self.checks, self.links, self.capture, self.copy):
            footer.addWidget(widget)
        footer.addStretch()
        footer.addWidget(button("Close", self.reject))
        shell.addLayout(footer)
        self.copied = QTimer(self)
        self.copied.setSingleShot(True)
        self.copied.timeout.connect(lambda: self.copy.setText("Copy readings"))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.nav.currentRowChanged.connect(self.changed)
        self.select("Overview")

    def select(self, page):
        if not self.owner.strip.details.worker:
            self.nav.setCurrentRow(self.pages.index(page))

    def changed(self, index):
        if index < 0:
            return
        self.page = self.pages[index]
        self.stack.setCurrentWidget(self.embedded.get(self.page, self.scroll))
        self.scroll.verticalScrollBar().setValue(0)
        self.title.setText(self.page)
        self.hint.setText(PAGES[self.page][0])
        self.checks.setVisible(self.page in CHECKS)
        self.checks.setText("Factory patterns…" if self.page == "Lighting" else "View checks…")
        self.links.setVisible(self.page in ("Network", "UR5e", "GNSS", "Lynx"))
        self.capture.setVisible(self.page == "Camera")
        self.copy.setVisible(self.page not in self.embedded)
        self.copy.setText("Copy readings")
        self.leds.setVisible(self.page == "Lighting")
        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start(100)

    def hideEvent(self, event):
        self.timer.stop()
        self.reset(None)
        super().hideEvent(event)

    def reject(self):
        if not self.owner.strip.details.worker:
            super().reject()

    def closeEvent(self, event):
        if self.owner.strip.details.worker:
            event.ignore()
        else:
            super().closeEvent(event)

    def show_checks(self):
        self.owner.open_tests()
        tests = self.owner.tests_dialog
        item = tests.rows[CHECKS[self.page]][0]
        item.parent().setExpanded(True)
        tests.tree.setCurrentItem(item)
        tests.tree.scrollToItem(item)

    def open_links(self):
        if not QDesktopServices.openUrl(QUrl("http://100.64.0.13:8080/")):
            self.hint.setText("Open http://100.64.0.13:8080/ in a browser on Tailscale.")

    def snapshot(self):
        self.refresh()
        if self.capture.isEnabled():
            self.feed.capture()
            self.refresh()

    def copy_readings(self):
        self.refresh()
        lines = [self.page + " · " + self.origin.text(), time.strftime("%Y-%m-%d %H:%M:%S %Z")]
        lines.extend(f"{name}\t{value}" for name, value in self.summary)
        QApplication.clipboard().setText("\n".join(lines))
        self.copy.setText("Copied")
        self.copied.start(1200)

    def reset(self, transport):
        self.feed = Feed(transport, self.page)
        self.drift.clear()
        self.fixes.clear()
        self.last_picture = None
        self.image.clear()
        self.image.hide()
        self.caption.clear()
        self.summary = []

    def reports(self):
        w = self.owner
        panel = w.health_panel
        rows = []
        for name in PAGES[self.page][1]:
            status = panel.rows[name]
            value = panel.item(status.row(), 3).text()
            age = panel.item(status.row(), 2).text()
            if name == "Power I/O" and self.page in ("UR5e", "Lynx") and panel.switches:
                value = "Last report " + age.lower()
                age = "—"
            parts = dict.fromkeys(v for v in (status.text(), value, age) if v and v != "—")
            rows.append(("Link" if name == "Radio" else name, " · ".join(parts)))
        if self.page == "GNSS":
            pose = w.track.current()
            if pose:
                rows.append(("Map position", f"{pose[0]:.7f}°, {pose[1]:.7f}°"))
                if not self.fixes or w.track.stamp > self.fixes[-1]:
                    self.fixes.append(w.track.stamp)
                if len(self.fixes) >= 2:
                    hz = (len(self.fixes)-1)*1e9/(self.fixes[-1]-self.fixes[0])
                    rows.append(("Map update rate", f"{hz:.2f} Hz · observed in GS"))
            else:
                self.fixes.clear()
            for title, sample in (("IMU yaw · local", panel.imu_yaw),
                                  ("Course · true", panel.gnss_course if pose else None)):
                rows.append((title, f"{sample[1]:.1f}°" if sample and -1 <= time.time()-sample[0] < 8 else "—"))
        if self.page in ("Lynx", "UR5e"):
            if panel.rows["Power I/O"].text() == "Latched" and panel.switches:
                for key, flag in zip(("AUX", "Digital", "Motor", "Fan", "Charger plug"), panel.switches):
                    if self.page == "Lynx" or key == "AUX":
                        rows.append((key + " · latched", "On" if flag else "Off"))
            if self.page == "Lynx" and panel.pack_watts is not None and panel.rows["Battery pack"].text() == "Reporting":
                rows.append(("Net battery power", f"{panel.pack_watts:+.1f} W"))
        return rows

    def readings(self, now):
        data = self.feed.rows.copy()
        angles = data.pop("Attitude", None)
        fused = data.pop("Fused", None)
        wheels = data.pop("Wheels", None)
        if angles:
            data["Roll / pitch / yaw"] = "   ".join(f"{v/10:+.1f}°" for v in angles)
        for title, sample in (("Fused", fused), ("Wheels", wheels)):
            if sample:
                data[title] = f"{sample[0]/10:.1f}° · {sample[1]:+.3f} m/s · {sample[2]:+.3f} rad/s"
        if self.page == "IMU & odometry":
            if angles and wheels and fused and all(abs(v) < .01 for v in wheels[1:]+fused[1:]):
                if not self.drift or self.drift[-1][0] != self.feed.received:
                    self.drift.append((self.feed.received, angles[2]/10, fused[0]/10, wheels[0]/10))
                while self.drift and now-self.drift[0][0] > 60:
                    self.drift.popleft()
                if self.drift:
                    start, *initial = self.drift[0]
                    delta = [(v-ref+180) % 360-180 for v, ref in zip(self.drift[-1][1:], initial)]
                    data[f"Yaw Δ · {self.feed.received-start:.0f} s"] = (
                        f"IMU {delta[0]:+.1f}°   Fused {delta[1]:+.1f}°   Wheels {delta[2]:+.1f}°")
            else:
                self.drift.clear()
        if self.page == "Lighting":
            self.leds.frames = data.copy()
            self.leds.update()
            for name in ("Channel 1", "Channel 2"):
                data[name] = "24 pixels" if name in data else "No frame"
        return list(data.items())

    def refresh(self):
        w = self.owner
        active = bool(w.radio and w.station and w.radio.ready and not w.simulation and w.app_fresh())
        network = active and w.radio.network
        transport = w.radio.transport if network and self.isVisible() else None
        if transport and not (transport.connected and 0 <= time.time_ns()-transport.confirmed_ns < 10**9):
            transport = None
        self.origin.setText("Simulation · hardware paused" if w.simulation else
                            "Tailscale · jetson" if network else "Radio · field reports" if active else
                            "Waiting for field reports" if w.radio else "Disconnected")
        self.nav.setEnabled(not w.strip.details.worker)
        if w.strip.details.worker and self.page != "Radio":
            self.nav.setCurrentRow(self.pages.index("Radio"))
            return
        connection = w.radio if active else None
        if self.feed.page != self.page or self.feed.transport is not transport or self.connection is not connection:
            self.connection = connection
            self.reset(transport)
        if self.page in self.embedded:
            return
        base = self.reports() if active else [("Field telemetry", self.origin.text())]
        levels = {name: cell.data(Qt.ItemDataRole.UserRole) for name, cell in w.health_panel.rows.items()}
        self.base.display(base, levels)
        self.feed.update(time.monotonic())
        rows = self.readings(time.monotonic())
        self.details.display(rows, {"UR safety status": 2} if self.feed.rows.get("UR safety status") != "Normal" else {})
        self.summary = base + rows
        self.subtitle.setVisible(self.page in POLL)
        if self.page in POLL:
            status = self.feed.message
            if status == "No fresh samples":
                status = {"GNSS": "No fresh screened RTK fix", "Gamepad": "No fresh joystick samples",
                          "Lighting": "No fresh LED frames"}.get(self.page, status)
            age = max(0, int(time.monotonic()-self.feed.received))
            update = f"updated {age} s ago" if age else "updated just now"
            self.subtitle.setText("Jetson · " + (status or update) if transport
                                  else "Connect in Field over Tailscale for detailed readings")
        if self.page == "Camera":
            available = bool(transport and self.feed.rows.get("RGB") == "1 publisher")
            self.capture.setEnabled(available and not self.feed.pending)
            self.capture.setToolTip("Requires exactly one active RGB publisher" if not available else "Request one RGB image")
            if self.last_picture is not self.feed.snapshot:
                self.last_picture = self.feed.snapshot
                pixmap = picture(self.last_picture) if self.last_picture else QPixmap()
                self.image.setPixmap(pixmap)
                self.image.setVisible(not pixmap.isNull())
                if self.last_picture and pixmap.isNull():
                    self.feed.snapshot_status = "Unreadable snapshot"
            self.caption.setText(self.feed.snapshot_status)
