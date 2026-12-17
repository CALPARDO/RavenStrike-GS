"""Hardware setup uses the health panel's field reports and optional private detail reads."""
import json
import time
from collections import deque
from uuid import uuid4

from PySide6.QtCore import QBuffer, QEvent, QIODevice, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from arm_preview import JointPreview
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
    "UR5e": ("Joint controls simulate movement locally. The Lynx E-stop request affects real hardware.",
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


POWER = {"aux": "AUX power", "charger": "Charger enable"}
TONES = {0: "#596a77", 1: "#085427", 2: "#845207", 3: "#a73030"}


def tone(widget, level):
    color = TONES.get(level)
    style = f"color: {color}; font-weight: 600;" if color else ""
    if widget.styleSheet() != style:
        widget.setStyleSheet(style)


def reading_level(key, value):
    if key == "UR safety status":
        return 1 if value == "Normal" else 2 if value == "Reduced" else 3
    state = value.split(" · ")[0]
    if state in ("active", "up", "On", "Normal", "1 publisher", "Reporting", "Tunnel"):
        return 1
    if state in ("failed", "Fault", "down"):
        return 3
    if state in ("inactive", "Unavailable", "0 publishers", "No frame", "No report", "ZED 2i not detected"):
        return 2
    if state == "Off":
        return 0
    return None


class PowerPanel(QFrame):
    """Show reported states only. Each confirmation sends one absolute target."""
    def __init__(self, setup):
        super().__init__()
        self.setup = setup
        self.setObjectName("card")
        self.controls = {}
        self.request = None
        self.result = ""
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.unknown)
        grid = QGridLayout(self)
        grid.setContentsMargins(18, 12, 18, 12)
        grid.setColumnMinimumWidth(0, 144)
        grid.setHorizontalSpacing(20)
        grid.setColumnStretch(1, 1)
        for i, (key, name) in enumerate(POWER.items()):
            state = label()
            action = button("Change…", lambda checked=False, k=key: self.confirm(k))
            self.controls[key] = state, action
            for col, widget in enumerate((label(name, "muted"), state, action)):
                grid.addWidget(widget, i, col)
        self.note = label("", "muted")
        grid.addWidget(self.note, len(POWER), 0, 1, 3)

    def reason(self):
        w = self.setup.owner
        feed = self.setup.feed
        if self.request:
            return "Waiting for Lynx I/O confirmation…"
        if not feed.transport or feed.page != "Lynx":
            return "Connect in Field over Tailscale to change power."
        if (w.field_busy() or w.pending_until or w.app_snapshot.state != "idle"
                or w.app_snapshot.estop != 1 or (w.tests_dialog and w.tests_dialog.timer.isActive())):
            return "Park the Lynx, engage E-stop and finish any running tests or sessions."
        if (feed.message or time.monotonic() - feed.received > 3 or
                any(feed.rows.get(name) not in ("On", "Off") for name in POWER.values())):
            return "Waiting for the Lynx I/O latch."
        return ""

    def display(self):
        reason = self.reason()
        for key, (state, action) in self.controls.items():
            value = self.setup.feed.rows.get(POWER[key], "Unknown")
            if value not in ("On", "Off"):
                value = "Unknown"
            state.setText(value)
            tone(state, 1 if value == "On" else 0)
            action.setEnabled(not reason)
            action.setText({"On": "Turn off…", "Off": "Turn on…"}.get(value, "Change…"))
            action.setAccessibleName(POWER[key] + " · " + action.text())
        discrepancy = (self.setup.feed.rows.get("Charger enable") == "Off"
                       and self.setup.owner.health_panel.rows["Charger"].text() == "Charging")
        warning = "Charger latch is off but the battery driver reports charging. Check locally." if discrepancy else ""
        self.note.setText(" ".join(filter(None, (self.result, reason, warning))) or
                          "Latched states · charger enable is separate from plug detection.")
        tone(self.note, 2 if discrepancy else self.result_level if self.result else None)

    def confirm(self, key):
        self.setup.refresh()
        feed = self.setup.feed
        if self.reason():
            return
        name = POWER[key]
        before = feed.rows[name]
        target = "off" if before == "On" else "on"
        warning = ("AUX can energize the UR5e controller even with E-stop engaged. Check connected equipment."
                   if target == "on" else "This cuts AUX power. Shut down the UR5e controller and other loads first.")
        if key == "charger":
            warning = ("Check the battery and charger before enabling charging." if target == "on" else
                       "Charging will be disabled even if the cable is plugged in.")
        answer = QMessageBox.warning(self, f"Turn {name} {target}?", warning + "\n\nSend once to the parked Lynx?",
                                     QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                     QMessageBox.StandardButton.Cancel)
        self.setup.refresh()
        if (answer != QMessageBox.StandardButton.Yes or self.reason() or feed is not self.setup.feed
                or feed.rows[name] != before):
            return
        w = self.setup.owner
        self.request = uuid4().hex, key + "-" + target
        self.result = ""
        self.timeout.start(10000)
        self.display()
        try:
            token, scenario = self.request
            msg = w.codec.types["AppCommand"](w.codec.stamp(), token, "lynx-io", "commissioning", scenario, False)
            w.station.send(21, msg, f"{name} · {target}")
        except (RuntimeError, ValueError, OSError):
            self.unknown()

    def unknown(self):
        self.finish("Power change unconfirmed. Check the physical state before retrying.", 2)

    def reply(self, raw):
        if not self.request:
            return
        try:
            token, scenario, code, detail = json.loads(raw)
        except (TypeError, ValueError, RecursionError):
            return
        if ((token, scenario) == self.request and code in ("P", "F", "U", "S")
                and isinstance(detail, str) and 0 < len(detail) <= 150):
            self.finish(detail, {"P": 1, "F": 3}.get(code, 2))

    def finish(self, text, level):
        self.request = None
        self.timeout.stop()
        self.result, self.result_level = text, level
        if self.setup.page == "Lynx":
            self.setup.reset(self.setup.feed.transport)
            self.display()
        self.setup.owner.event_line(text)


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
                tone(pair[1], (levels or {}).get(name, reading_level(name, value)))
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
        self.reload_button = button("Refresh", self.reload_page)
        top.addWidget(self.reload_button)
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
        self.power = PowerPanel(self)
        self.safety = QFrame()
        self.safety.setObjectName("card")
        controls = QHBoxLayout(self.safety)
        self.latch = label()
        controls.addWidget(self.latch, 1)
        self.aux = button("Lynx power…", lambda: self.select("Lynx"))
        controls.addWidget(self.aux)
        self.estop = button("Request Lynx E-stop", self.request_stop)
        self.estop.setObjectName("stopSimulation")
        self.estop.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.estop.setToolTip("Request a base stop over the current link. Use the physical stop in an emergency.")
        controls.addWidget(self.estop)
        self.joints = JointPreview()
        self.arm_status = label()
        self.arm_status.setObjectName("field")
        self.base = Readings()
        self.details = Readings()
        self.subtitle = label("", "section")
        self.leds = Strip()
        self.image = label()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.caption = label("", "muted")
        for widget in (self.title, self.safety, self.hint, self.arm_status, self.joints,
                       self.power, self.base, self.subtitle, self.details,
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
        self.power.setVisible(self.page == "Lynx")
        self.safety.setVisible(self.page in ("Lynx", "UR5e"))
        self.aux.setVisible(self.page == "UR5e")
        self.joints.setVisible(self.page == "UR5e")
        self.arm_status.setVisible(self.page == "UR5e")
        if not self.power.request:
            self.power.result = ""
        self.reload_button.setVisible(self.page in POLL and POLL[self.page][1] > 1.)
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

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and hasattr(self, "joints") and self.joints.pad:
            self.joints.stop("Preview closed · window focus changed.")
        return super().event(event)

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

    def request_stop(self):
        if self.owner.can_request_estop():
            self.joints.stop()
            self.owner.trigger_estop.trigger()

    def open_links(self):
        if not QDesktopServices.openUrl(QUrl("http://100.64.0.13:8080/")):
            self.hint.setText("Open http://100.64.0.13:8080/ in a browser on Tailscale.")

    def reload_page(self):
        if self.feed.transport and not self.feed.pending:
            self.feed.next_poll = 0.
            self.refresh()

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
        self.joints.display({}, 0.)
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
                    if self.page == "Lynx" and key == "AUX" and self.feed.transport:
                        continue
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
            if self.connection is not connection:
                if self.power.request:
                    self.power.unknown()
                self.power.result = ""
            self.connection = connection
            self.reset(transport)
        if self.page in self.embedded:
            return
        self.feed.update(time.monotonic())
        if self.page in ("Lynx", "UR5e"):
            stop = getattr(w.app_snapshot, "estop", -1) if active else -1
            self.latch.setText("Lynx E-stop · " + {1: "Active", 0: "Released"}.get(stop, "Unconfirmed"))
            tone(self.latch, {1: 3, 0: 1}.get(stop, 2))
            self.estop.setEnabled(w.can_request_estop() and w.trigger_estop.isEnabled())
        if self.page == "UR5e":
            data = self.feed.rows
            self.joints.display(data, self.feed.received + 3.5 if transport and not self.feed.message else 0.)
            if self.feed.message or time.monotonic() - self.feed.received >= 3.5:
                data = {}
            status = data.get("UR safety status", "Unknown")
            power, _, program = data.get("Power / program", "unknown").partition(" · ")
            mode = data.get("Robot mode", "Unknown")
            line = f"{status}   ·   Power {power}   ·   Program {program or 'unknown'}   ·   Mode {mode}"
            age = int(time.monotonic() - self.feed.received)
            self.arm_status.setText(f"{line}   ·   {age} s ago" if data else "Waiting for controller feedback")
            tone(self.arm_status, reading_level("UR safety status", status) if status != "Unknown" else 2)
        base = self.reports() if active else [("Field telemetry", self.origin.text())]
        levels = {name: cell.data(Qt.ItemDataRole.UserRole) for name, cell in w.health_panel.rows.items()}
        levels["Link"] = levels.get("Radio")
        if self.feed.rows.get("Charger enable") == "Off" and w.health_panel.rows["Charger"].text() == "Charging":
            levels["Charger"] = 2
        self.base.display(base, levels)
        rows = self.readings(time.monotonic())
        self.reload_button.setEnabled(bool(transport and not self.feed.pending and
                                           time.monotonic()-self.feed.received >= (2 if self.page == "UR5e" else 1)))
        if self.page == "Lynx":
            self.power.display()
        self.details.display([] if self.page == "Lynx" else rows)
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
