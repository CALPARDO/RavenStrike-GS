"""Operator indications. All onboard states come from one latest-only status frame."""

import time
from itertools import groupby

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
)

from lidar import STATES as PICO_STATES

# Text describes the evidence each green indication actually represents.
PROBES = (
    ("MISSION", "Mission FSM", "Reporting", "Fault", "Fresh FSM snapshot"),
    ("NAV2", "Nav2", "Active", "Fault", "Navigation lifecycle manager reports active"),
    ("ODOMETRY", "Odometry", "Fresh", "Fault", "Fresh valid pose, orientation and velocity"),
    ("SCAN", "Spatial scan", "Fresh", "Fault", "Fresh scan containing usable ranges"),
    ("GNSS", "GNSS", "Healthy", "Unhealthy", "GNSS receiver health input"),
    (
        "PERCEPTION",
        "Perception",
        "Fresh",
        "Fault",
        "Fresh usable observations; an empty frame is valid",
    ),
    ("GUARD", "Command guard", "Listening", "Fault", "Guard discovered on its input topic"),
    ("CLEANING", "Cleaning", "Available", "Fault", "Cleaning action server is available"),
)
COLORS = (
    ("#eef1f2", "#4c5c63"),
    ("#dff3e9", "#155942"),
    ("#fff0c8", "#775312"),
    ("#ffe2dc", "#8b3027"),
)

LYNX_ROWS = {
    "b": ("Battery pack", 4, "Voltage, net current and temperature"),
    "c": ("Charger", 2, "Charging status and charger current"),
    "d": ("Motor driver", 2, "Driver communication errors and temperature"),
    "i": ("IMU", 3, "Roll, pitch and local yaw in degrees"),
    "o": ("Local pose", 4, "Filtered x, y and yaw relative to odom"),
    "v": ("Wheel odometry", 4, "Wheel estimate in its local frame"),
    "w": ("Wheel speeds", 4, "Front left, front right, rear left, rear right in rad/s"),
    "s": ("Onboard PC", 4, "Lynx CPU load and temperature, RAM and disk usage"),
    "p": ("Power I/O", 5, "Last latched switches from the hardware controller"),
    "ekf": ("EKF monitor", 1, "Vendor topic diagnostic, independent of received odometry"),
    "joy": ("Joystick", 1, "Lynx joystick driver diagnostic"),
}


def lynx_reading(key, row):
    if (not isinstance(row, list) or len(row) != LYNX_ROWS[key][1]
            or any(v is not None and (type(v) is not int or abs(v) >= 1000000) for v in row)):
        return 2, "Incomplete", "—"
    if key == "d":
        flags, temperature = row
        if flags is None or not 0 <= flags <= 255:
            return 2, "Invalid", "—"
        if not flags:
            return 1, "Reporting", f"{temperature} °C" if temperature is not None else "—"
        errors = ("Driver error", "Motor read", "Driver read", "Write", "CAN",
                  "Heartbeat", "Motor timeout", "Driver timeout")
        problems = [name for i, name in enumerate(errors) if flags & (1 << i)]
        if temperature is not None:
            problems.append(f"{temperature} °C")
        return 3, "Fault", " · ".join(problems)
    if key == "b" and row[3] is not None:
        measurements = (f"{row[0]/100:.2f} V" if row[0] is not None else None,
                        f"{row[1]/100:+.2f} A" if row[1] is not None else None,
                        f"{row[2]/10:.1f} °C" if row[2] is not None else None)
        value = " · ".join(v for v in measurements if v) or "—"
        if row[3] != 1:
            return 2, "Check health", value
        if None in measurements:
            return 2, "Incomplete", value
        return 1, "Reporting", value
    if None in row:
        return 2, "Incomplete", "—"
    if key in ("ekf", "joy"):
        return {0: (1, "Normal", "OK"), 1: (2, "Warning", "Check driver"),
                2: (3, "Error", "Check driver"), 3: (2, "Stale", "—")}.get(row[0], (2, "Invalid", "—"))
    if key == "p":
        if any(v not in (0, 1) for v in row):
            return 2, "Invalid", "—"
        active = [label for label, on in zip(("Aux", "Digital", "Motor", "Fan", "Plug"), row) if on]
        return 1, "Latched", "On · " + ", ".join(active) if active else "All off"
    if key == "c":
        if row[0] not in (0, 1):
            return 2, "Invalid", "—"
        return 1, "Charging" if row[0] else "Idle", f"{row[1]/100:.2f} A"
    elif key == "s":
        value = f"CPU {row[0]}% · {row[1]} °C · RAM {row[2]}% · Disk {row[3]}%"
    elif key == "i":
        value = " · ".join(f"{label} {v/10:.1f}°" for label, v in zip(("R", "P", "Yaw"), row))
    elif key == "w":
        value = " / ".join(f"{v/100:.2f}" for v in row) + " rad/s"
    else:
        value = f"{row[0]/100:.2f}, {row[1]/100:.2f} m · {row[2]/10:.1f}° · {row[3]/100:.2f} m/s"
    return 1, "Reporting", value


def router_reading(row):
    """Decode the optional RUTM50 snapshot. HDOP is dimensionless."""
    invalid = (2, "Invalid data", "Check NMEA forwarding")
    if not isinstance(row, list) or not row or type(row[0]) is not int:
        return invalid
    if len(row) == 1:
        return {
            0: (0, "No stream", "Check UDP forwarding"),
            1: (2, "No fix", "Check antenna and sky view"),
            4: (2, "Stale fix", "Check UTC and forwarding cache"),
            5: (3, "Input offline", "Check Jetson LAN address and port"),
            6: (2, "RMC only", "Enable GGA forwarding"),
            7: (2, "GGA only", "Enable RMC forwarding"),
        }.get(row[0], invalid)
    if len(row) != 5 or row[0] != 2:
        return invalid
    _, sats, hdop, height, speed = row
    if (not all(type(v) is int for v in (sats, hdop, height))
            or not 4 <= sats <= 99 or not 1 <= hdop <= 9999 or not -10000 <= height <= 200000
            or speed is not None and (type(speed) is not int or not 0 <= speed <= 25723)):
        return invalid
    value = f"{sats} sat · HDOP {hdop/100:.2f} · {height/10:.1f} m MSL"
    if speed is not None:
        value += f" · {speed/100:.2f} m/s"
    return 1, "Map only", value


class HealthPanel(QTableWidget):
    def __init__(self, status_type):
        super().__init__()
        self.status_type = status_type
        self.rows = {}
        self.setColumnCount(4)
        self.setHorizontalHeaderLabels(["Subsystem / signal", "Status", "Last observed", "Value"])
        self.observed = {}
        self.values = {}
        self.field_controls = False
        self.remote_trigger = False
        self.waiting_for = ""
        self.diag_received = 0
        self.lynx = {}
        self.pico = None
        self.switches = self.pack_watts = None
        self.imu_yaw = self.gnss_course = None
        self.router = self.system = self.satellites = None
        self.setAccessibleName("Subsystem health table")
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(27)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        names = [
            ("Radio", "Ground station radio lease"),
            ("Jetson", "Field supervisor status"),
            ("Battery", "Reported percentage. At or below 20% is a display advisory."),
            ("E-stop", "Reported emergency-stop input"),
        ]
        names.extend((name, tip) for _, name, _, _, tip in PROBES)
        names.extend((name, tip) for name, _, tip in LYNX_ROWS.values())
        names.append(("Pico USB", "Fresh Boolean stream only. Scanner power and coverage are unknown."))
        names.append(("Camera", "Fresh stamped camera calibration stream; image pixels are not inspected"))
        groups = {"Radio":"Radio", "Jetson":"Controller", "Battery":"Lynx", "E-stop":"Lynx",
                  "Mission FSM":"FSM", "Nav2":"Controller", "Odometry":"Lynx", "Spatial scan":"LiDAR", "Pico USB":"LiDAR",
                  "GNSS":"Lynx", "Perception":"Perception", "Command guard":"Controller",
                  "Cleaning":"Collector", "Camera":"Perception"}
        groups.update({name: "Lynx" for name, _, _ in LYNX_ROWS.values()})
        order = ("Radio", "Controller", "Lynx", "LiDAR", "Perception", "Collector", "FSM")
        names.sort(key=lambda row: (order.index(groups[row[0]]), row[0]))
        self.categories = {}
        for group, members in groupby(names, key=lambda row: groups[row[0]]):
            index = self.rowCount()
            self.insertRow(index)
            toggle = QToolButton()
            toggle.setText(group)
            toggle.setAutoRaise(True)
            toggle.setObjectName("subsystemGroup")
            toggle.setCheckable(True)
            toggle.setArrowType(Qt.ArrowType.RightArrow)
            toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            toggle.setAccessibleName(f"{group} subsystem signals")
            self.setCellWidget(index, 0, toggle)
            summary = QTableWidgetItem()
            self.setItem(index, 1, summary)
            children = []
            for name, tip in members:
                row = self.rowCount()
                self.insertRow(row)
                title = QTableWidgetItem("   " + name)
                title.setToolTip(tip)
                self.setItem(row, 0, title)
                status = QTableWidgetItem()
                status.setToolTip(tip)
                self.setItem(row, 1, status)
                self.setItem(row, 2, QTableWidgetItem("—"))
                self.setItem(row, 3, QTableWidgetItem("—"))
                self.rows[name] = status
                self.indicate(name, 0, "Unknown")
                children.append(status)
                self.setRowHidden(row, True)
            self.categories[group] = (toggle, summary, children)
            toggle.toggled.connect(lambda opened, key=group: self.expand_group(key, opened))

    def contextMenuEvent(self, event):
        index = self.indexAt(event.pos())
        if not index.isValid():
            event.ignore()
            return
        toggle = self.cellWidget(index.row(), index.column())
        # Capture the complete value before the next telemetry refresh.
        text = toggle.text() if toggle else (index.data() or "").strip()
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        action = menu.addAction("Copy")
        action.triggered.connect(lambda: QApplication.clipboard().setText(text))
        menu.popup(event.globalPos())
        event.accept()

    def expand_group(self, group, opened):
        toggle, _, children = self.categories[group]
        toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        for cell in children:
            self.setRowHidden(cell.row(), not opened)

    def indicate(self, name, level, state):
        cell = self.rows[name]
        if cell.text() != state or cell.data(Qt.ItemDataRole.UserRole) != level:
            cell.setText(state)
            cell.setData(Qt.ItemDataRole.UserRole, level)
            bg, fg = COLORS[level]
            cell.setBackground(QColor(bg))
            cell.setForeground(QColor(fg))

    def reset_observations(self):
        self.pico = None
        self.lynx.clear()
        self.switches = self.pack_watts = None
        self.imu_yaw = self.gnss_course = None
        self.router = self.system = self.satellites = None
        self.observed.clear()
        self.values.clear()
        self.diag_received = 0
        self.field_controls = False
        self.remote_trigger = False
        self.waiting_for = ""

    def lynx_sample(self, data, ns):
        if not isinstance(data, dict):
            return
        self.lynx.clear()
        self.switches = self.pack_watts = None
        self.imu_yaw = self.gnss_course = None
        self.router = (ns / 1e9, router_reading(data["g"])) if "g" in data else None
        self.satellites = data["g"][1] if self.router and self.router[1][0] == 1 else None
        self.system = None
        course = data.get("cog")
        if (self.router and self.router[1][0] == 1 and type(course) is int
                and 0 <= course < 3600 and (data["g"][4] or 0) >= 50):
            self.gnss_course = (ns / 1e9, course / 10)
        for key, (name, _, _) in LYNX_ROWS.items():
            if key in data:
                self.lynx[name] = lynx_reading(key, data[key])
                self.observed[name] = ns / 1e9
                if key == "p" and self.lynx[name][0] == 1:
                    self.switches = tuple(data[key])
                if key == "b" and self.lynx[name][0] == 1:
                    self.pack_watts = data[key][0] * data[key][1] / 10000
                if key == "s" and self.lynx[name][0] == 1:
                    self.system = tuple(data[key])
                if key == "i" and self.lynx[name][0] == 1 and abs(data[key][2]) <= 1800:
                    self.imu_yaw = (ns / 1e9, data[key][2] / 10)

    def diagnostics(self, data, ns):
        if not isinstance(data, list) or len(data) not in (4, 5):
            return
        ages, speed, distance, trigger = data[:4]
        waiting = data[4] if len(data) == 5 else ""
        if not isinstance(waiting, str) or len(waiting) > 96:
            return
        names = ("Mission FSM", "Nav2", "Odometry", "Spatial scan", "GNSS", "Perception",
                 "Command guard", "Cleaning", "Camera", "Battery", "E-stop")
        if (not isinstance(ages, list) or len(ages) != len(names)
                or any(type(age) is not int or not -1 <= age <= 65535 for age in ages)
                or any(v is not None and (type(v) is not int or abs(v) > 100000) for v in (speed, distance))
                or type(trigger) is not int or not 0 <= trigger <= 3):
            return
        for name, age in zip(names, ages):
            if 0 <= age < 65535:
                self.observed[name] = ns / 1e9 - age
            else:
                self.observed.pop(name, None)
        self.diag_received = time.monotonic()
        self.remote_trigger = bool(trigger & 1)
        self.field_controls = bool(trigger & 2)
        self.waiting_for = waiting
        self.values["Odometry"] = f"{speed / 100:.2f} m/s" if speed is not None and ages[2] in range(4) else "—"
        self.values["Spatial scan"] = f"{distance / 100:.2f} m nearest" if distance is not None and ages[3] in range(4) else "—"

    def can_pause(self):
        return self.field_controls and time.monotonic() - self.diag_received < 8

    def can_trigger(self):
        return self.remote_trigger and time.monotonic() - self.diag_received < 8

    def summary(self):
        levels = {name: row.data(Qt.ItemDataRole.UserRole) for name, row in self.rows.items()}
        levels[self.categories["Radio"][0].text()] = levels.pop("Radio")
        faults = sorted(name for name, level in levels.items() if level == 3)
        warnings = sorted(name for name, level in levels.items() if level == 2)
        if faults or warnings:
            return "Check " + ", ".join(faults + warnings)
        count = sum(level == 1 for level in levels.values())
        if count == len(levels):
            return "All systems reporting OK"
        return (
            f"Systems reporting OK · {count} of {len(levels)}"
            if count
            else "Awaiting system status"
        )

    def display(self, link, snap, position_stamp=None, *, network=False):
        if snap is None:
            # A basic status after a gap cannot confirm earlier optional readings.
            self.lynx.clear()
            self.switches = self.pack_watts = None
            self.imu_yaw = self.gnss_course = None
            self.router = self.system = self.satellites = None
            self.field_controls = self.remote_trigger = False
            self.waiting_for = ""
            self.diag_received = 0
            self.values.pop("Odometry", None)
            self.values.pop("Spatial scan", None)
            self.observed.pop("Camera", None)
        level = {
            "Radio ready": 1,
            "Tailscale ready": 1,
            "Jetson busy": 2,
            "Tailscale offline": 3,
            "Waiting for Jetson": 2,
            "Link lost": 3,
            "Port unavailable": 3,
            "Contract mismatch": 3,
        }.get(link, 0)
        transport = "Tailscale" if network else "Radio"
        toggle = self.categories["Radio"][0]
        if toggle.text() != transport:
            toggle.setText(transport)
            toggle.setAccessibleName(f"{transport} subsystem signals")
            cell = self.rows["Radio"]
            title = self.item(cell.row(), 0)
            title.setText("   " + transport)
            title.setToolTip(f"Ground station {transport} lease")
            cell.setToolTip(title.toolTip())
        self.indicate("Radio", level, "Ready" if level == 1 else link or "Disconnected")
        self.indicate("Jetson", 1 if snap else 0, "Reporting" if snap else "Unknown")
        pico = self.pico if snap else None
        reporting = pico and pico.state == "reporting"
        self.indicate("Pico USB", 1 if reporting else 0, PICO_STATES[pico.state] if pico else "No report")
        self.values["Pico USB"] = f"Obstacle flag {pico.flag} · {pico.rate:g} Hz" if reporting else "—"
        battery = snap.battery_percent if snap else -1
        known = 0 <= battery <= 100
        missing_level = 3 if snap and snap.mission_adapter_online else 0
        self.indicate(
            "Battery",
            (2 if battery <= 20 else 1) if known else missing_level,
            ("Low" if battery <= 20 else "Reporting") if known else ("No data" if snap else "Unknown"),
        )
        stop = snap.estop if snap else -1
        self.indicate(
            "E-stop", {0: 1, 1: 3}.get(stop, missing_level), {0: "Released", 1: "Active"}.get(stop, "No data" if snap else "Unknown")
        )
        if snap:
            self.observed["Jetson"] = snap.stamp.sec + snap.stamp.nanosec / 1e9
        camera_time = self.observed.get("Camera")
        camera_ok = bool(snap and camera_time and time.time() - camera_time < 8)
        self.indicate("Camera", 1 if camera_ok else 2 if snap and camera_time else 0,
                      "Calibration stream" if camera_ok else "Stale" if snap and camera_time else "No report")
        self.values["Battery"] = f"{battery}%" if known else "—"
        self.values["E-stop"] = {0:"Released", 1:"Active"}.get(stop, "—")
        now = time.time()
        # A live map point does not certify navigation receiver health.
        no_receiver = snap is not None and not ((snap.health >> self.status_type.GNSS) & 3)
        router = self.router if no_receiver else None
        map_stamp = position_stamp if no_receiver else None
        if router:
            stamp, (level, label, value) = router
            if not -1 <= now-stamp < 8:
                level, label, value = 2, "Stale", "—"
            elif level == 1 and position_stamp is None:
                level, label, value = 2, "Waiting for fix", "—"
            map_stamp = position_stamp if level == 1 else stamp
            self.indicate("GNSS", level, label)
            self.values["GNSS"] = "RUTM50 · " + value
        elif map_stamp is not None:
            self.indicate("GNSS", 0, "Position only")
        for name, _, _ in LYNX_ROWS.values():
            if snap and name in self.lynx and -1 <= now - self.observed[name] < 8:
                level, state, value = self.lynx[name]
            elif snap and name in self.observed:
                level, state, value = 2, "Stale", "—"
            else:
                level, state, value = 0, "No report" if snap else "Unknown", "—"
            self.indicate(name, level, state)
            self.values[name] = value
        for name, cell in self.rows.items():
            observed = map_stamp if name == "GNSS" and map_stamp is not None else self.observed.get(name)
            value = self.values.get(name, "—") if snap else "—"
            if name in ("Spatial scan", "Odometry") and time.monotonic() - self.diag_received >= 8:
                value = "—"
            age = max(0, int(now - observed)) if observed is not None else None
            last_seen = ("—" if age is None else "Just now" if age == 0 else
                         "1 second ago" if age == 1 else f"{age} seconds ago")
            for col, text in ((2, last_seen), (3, value)):
                item = self.item(cell.row(), col)
                if item.text() != text:
                    item.setText(text)
                    item.setToolTip(text)
        for key, name, good, fault, _ in PROBES:
            if key == "GNSS" and map_stamp is not None:
                continue
            state = (snap.health >> getattr(self.status_type, key)) & 3 if snap else 0
            warning = "Not ready" if key == "NAV2" else "Degraded"
            self.indicate(name, state, (("No report" if snap else "Unknown"), good, warning, fault)[state])
        for _, summary, children in self.categories.values():
            levels = [cell.data(Qt.ItemDataRole.UserRole) for cell in children]
            if 3 in levels:
                level, text = 3, "Fault"
            elif 2 in levels:
                level, text = 2, "Check signals"
            elif self.rows["Pico USB"] in children and reporting:
                level, text = 1, "Reporting · Pico USB"
            elif all(level == 1 for level in levels):
                level, text = 1, "Reporting"
            else:
                level, text = 0, f"{levels.count(1)} of {len(children)} reporting"
            if summary.text() != text:
                summary.setText(text)
                summary.setForeground(QColor(COLORS[level][1]))
