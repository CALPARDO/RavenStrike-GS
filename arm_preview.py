"""Local UR5e joint preview. No transport, controller client or command output."""

import re
import time
from itertools import pairwise

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QMatrix4x4, QPainter, QPen, QVector3D
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

JOINTS = ("Base", "Shoulder", "Elbow", "Wrist 1", "Wrist 2", "Wrist 3")
STEPS = (0.1, 0.25, 0.5, 1.0)
# Nominal UR5e Denavit-Hartenberg parameters (a, d, alpha) in mm and degrees.
# https://www.universal-robots.com/developer/hardware-and-motion/robot-motion-dh-parameters/
DH = ((0, 162.5, 90), (-425, 0, 0), (-392.2, 0, 0), (0, 133.3, 90), (0, 99.7, -90), (0, 99.6, 0))


def landmarks(angles):
    frame = QMatrix4x4()
    points = [QVector3D()]
    for angle, (a, d, alpha) in zip(angles, DH, strict=True):
        frame.rotate(angle, 0, 0, 1)
        frame.translate(a, 0, d)
        frame.rotate(alpha, 1, 0, 0)
        points.append(frame.map(QVector3D()))
    # A radial mark makes wrist roll visible even when the flange stays put.
    return points, frame.map(QVector3D(55, 0, 0))


def pose(rows):
    if rows.get("Power / program") not in ("On · stopped", "On · running"):
        return None
    angles = []
    for name in JOINTS:
        match = re.fullmatch(r"([+-]\d{1,3}\.\d{2})° · -?\d{1,3}\.\d °C", rows.get(name, ""))
        if not match or abs(float(match[1])) > 360:
            return None
        angles.append(float(match[1]))
    return tuple(angles)


class Gesture:
    """Exactly one action per excursion, including after an ambiguous input."""

    def __init__(self):
        self.ready = False

    def sample(self, left, right, stick):
        if max(left, right, abs(stick)) <= 0.2:
            self.ready = True
            return None
        if not self.ready:
            return None
        if sum(v > 0.2 for v in (left, right, abs(stick))) > 1:
            self.ready = False
            return None
        if max(left, right, abs(stick)) < 0.7:
            return None
        self.ready = False
        if abs(stick) >= 0.7:
            return ("step", 1 if stick > 0 else -1)
        return ("select", 1 if right > left else -1)


class LocalPad:
    """Read only the single locally connected SDL game controller."""

    def __init__(self):
        import sdl2 as s

        self.s = s
        self.device = None
        if s.SDL_InitSubSystem(s.SDL_INIT_GAMECONTROLLER):
            raise OSError("Gamepad input unavailable")
        try:
            choices = self.devices()
            if len(choices) != 1:
                raise OSError("Connect one supported gamepad to the GS computer.")
            self.device = s.SDL_GameControllerOpen(choices[0])
            if not self.device:
                raise OSError("Cannot open this gamepad.")
            self.name = (s.SDL_GameControllerName(self.device) or b"Gamepad").decode(errors="replace")
        except Exception:
            self.close()
            raise

    def devices(self):
        s = self.s
        s.SDL_PumpEvents()
        s.SDL_FlushEvents(s.SDL_JOYAXISMOTION, s.SDL_CONTROLLERSENSORUPDATE)
        return [i for i in range(s.SDL_NumJoysticks()) if s.SDL_IsGameController(i)]

    def read(self):
        s = self.s
        if len(self.devices()) != 1 or not s.SDL_GameControllerGetAttached(self.device):
            raise OSError("Gamepad changed. Connect one controller and select it again.")
        s.SDL_GameControllerUpdate()
        return tuple(
            s.SDL_GameControllerGetAxis(self.device, axis) / 32768
            for axis in (
                s.SDL_CONTROLLER_AXIS_TRIGGERLEFT,
                s.SDL_CONTROLLER_AXIS_TRIGGERRIGHT,
                s.SDL_CONTROLLER_AXIS_LEFTX,
            )
        )

    def close(self):
        if self.device:
            self.s.SDL_GameControllerClose(self.device)
            self.device = None
        self.s.SDL_QuitSubSystem(self.s.SDL_INIT_GAMECONTROLLER)


class ArmView(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(188, 210)
        self.angles = self.target = None
        self.drag = QPointF()
        self.yaw = 35
        self.pitch = 22
        self.setToolTip("Drag to orbit · Nominal flange geometry only")
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mousePressEvent(self, event):
        self.drag = event.position()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.position() - self.drag
            self.drag = event.position()
            self.yaw += delta.x() * 0.6
            self.pitch = min(85, max(-65, self.pitch + delta.y() * 0.6))
            self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.fillRect(self.rect(), QColor("#eef3f6"))
            if not self.angles:
                p.setPen(QColor("#51657b"))
                p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No joint sample")
                return
            view = QMatrix4x4()
            view.rotate(self.pitch - 90, 1, 0, 0)
            view.rotate(self.yaw, 0, 0, 1)
            points, mark = landmarks(self.angles)
            cloud = [view.map(q) for q in points + [mark]]
            lo, hi = min(q.x() for q in cloud), max(q.x() for q in cloud)
            bottom, top = min(q.y() for q in cloud), max(q.y() for q in cloud)
            scale = min((self.width() - 52) / max(400, hi - lo), (self.height() - 52) / max(400, top - bottom))

            def project(point):
                q = view.map(point)
                return QPointF(
                    self.width() / 2 + (q.x() - (lo + hi) / 2) * scale,
                    self.height() / 2 - (q.y() - (top + bottom) / 2) * scale,
                )

            p.setPen(QPen(QColor("#d9e3e8"), 1))
            for a in range(-1000, 1001, 200):
                p.drawLine(project(QVector3D(a, -1000, 0)), project(QVector3D(a, 1000, 0)))
                p.drawLine(project(QVector3D(-1000, a, 0)), project(QVector3D(1000, a, 0)))
            for a, b in pairwise(points):
                for width, color in ((13, "#36516b"), (9, "#bacbd8")):
                    p.setPen(QPen(QColor(color), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                    p.drawLine(project(a), project(b))
            p.setPen(QPen(QColor("#214461"), 2))
            p.setBrush(QColor("#fafcfe"))
            for i, q in enumerate(points):
                size = 9 if i == 0 else 6
                p.drawEllipse(project(q), size, size)
            p.drawLine(project(points[-1]), project(mark))
            if self.target:
                preview, tip = landmarks(self.target)
                p.setPen(QPen(QColor("#b4640b"), 2, Qt.PenStyle.DashLine))
                for a, b in zip(preview, preview[1:] + [tip]):
                    p.drawLine(project(a), project(b))


def action(title, slot):
    button = QPushButton(title)
    button.setAutoDefault(False)
    button.setAutoRepeat(False)
    button.clicked.connect(slot)
    return button


class JointPreview(QFrame):
    """Compare one local trial pose to a fresh controller snapshot."""

    def __init__(self):
        super().__init__()
        self.setObjectName("card")
        self.view = ArmView()
        self.pad = self.anchor = None
        self.selected = 0
        self.gesture = Gesture()
        self.until = self.expiry = 0.0
        self.notice = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        head = QHBoxLayout()
        title = QLabel("Joint preview")
        title.setObjectName("section")
        head.addWidget(title)
        head.addStretch()
        head.addWidget(QLabel("Step"))
        self.step = QComboBox()
        for size in STEPS:
            self.step.addItem(f"{size:g}°", size)
        self.step.setCurrentIndex(2)
        self.step.setAccessibleName("Preview step size")
        self.step.currentIndexChanged.connect(self.neutral)
        head.addWidget(self.step)
        self.enable = action("Start preview", self.toggle)
        self.reset = action("Clear", self.clear_target)
        head.addWidget(self.enable)
        head.addWidget(self.reset)
        layout.addLayout(head)

        body = QHBoxLayout()
        body.addWidget(self.view, 1)
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.setHorizontalSpacing(6)
        for i, text in enumerate(("Joint", "Measured", "Preview", "− / +")):
            heading = QLabel(text)
            heading.setObjectName("muted")
            grid.addWidget(heading, 0, i, 1, 2 if i == 3 else 1, Qt.AlignmentFlag.AlignCenter)
        self.cells = []
        for i, name in enumerate(JOINTS):
            joint = action(name, lambda checked=False, index=i: self.select(index))
            joint.setCheckable(True)
            joint.setStyleSheet("QPushButton:checked { background: #174969; color: white; }")
            current, trial = QLabel(), QLabel()
            for value in (current, trial):
                value.setMinimumWidth(value.fontMetrics().horizontalAdvance("+360.00°") + 6)
                value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            trial.setStyleSheet("color: #88500a; font-weight: 600;")
            minus = action("−", lambda checked=False, index=i: self.nudge(index, -1))
            plus = action("+", lambda checked=False, index=i: self.nudge(index, 1))
            for btn, desc in ((minus, "Decrease"), (plus, "Increase")):
                btn.setAccessibleName(f"{desc} {name} preview")
                btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                btn.setFixedWidth(36)
            self.cells.append((joint, current, trial, minus, plus))
            for k, item in enumerate(self.cells[-1]):
                grid.addWidget(item, i + 1, k)
        body.addLayout(grid)
        layout.addLayout(body)
        footer = QHBoxLayout()
        self.gamepad = action("Use gamepad", self.toggle_pad)
        footer.addWidget(self.gamepad)
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        footer.addWidget(self.note, 1)
        layout.addLayout(footer)
        self.paint_values()

    def neutral(self):
        self.gesture.ready = False

    def select(self, index):
        self.selected = index
        self.neutral()
        self.paint_values()

    def toggle_pad(self):
        if self.pad:
            self.close_pad()
        elif self.anchor and time.monotonic() < self.expiry:
            try:
                self.pad = LocalPad()
                self.neutral()
                self.notice = ""
            except (ImportError, OSError, RuntimeError, AttributeError):
                self.notice = "Connect one SDL gamepad to the GS computer and try again."
        self.paint_values()

    def close_pad(self):
        if self.pad:
            self.pad.close()
            self.pad = None
        self.neutral()

    def clear_target(self):
        self.neutral()
        self.view.target = None
        self.notice = ""
        self.paint_values()

    def stop(self, reason=""):
        self.close_pad()
        self.anchor = self.view.target = None
        self.notice = reason
        self.paint_values()

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def toggle(self):
        if self.anchor:
            self.stop()
        elif self.view.angles and time.monotonic() < self.expiry:
            self.anchor = self.view.angles
            self.clear_target()

    def nudge(self, index, direction):
        now = time.monotonic()
        if not self.anchor or now >= self.expiry or now < self.until:
            return
        self.until = now + max(0.65, QApplication.doubleClickInterval() / 1000)
        self.neutral()
        self.selected = index
        target = list(self.view.target or self.anchor)
        target[index] = round(target[index] + direction * self.step.currentData(), 2)
        if abs(target[index]) > 360 or abs(target[index] - self.anchor[index]) > 5.001:
            self.notice = "Preview limit reached · ±5° from start and ±360° absolute."
        else:
            self.view.target = tuple(target)
            self.notice = ""
        self.paint_values()

    def display(self, rows, expiry):
        now = time.monotonic()
        angles = pose(rows) if now < expiry else None
        expired = now >= self.expiry
        self.expiry = expiry
        self.view.angles = angles
        if self.anchor and (
            expired or not angles or any(abs(a - b) > 0.05 for a, b in zip(self.anchor, angles))
        ):
            self.stop("Preview cleared · joint feedback changed or expired.")
        if self.pad:
            if (
                not self.window().isActiveWindow()
                or QApplication.activeModalWidget()
                or QApplication.activePopupWidget()
            ):
                self.stop("Preview closed · window focus changed.")
            else:
                try:
                    event = self.gesture.sample(*self.pad.read())
                    if event and event[0] == "select":
                        self.select((self.selected + event[1]) % len(JOINTS))
                    elif event:
                        self.nudge(self.selected, event[1])
                except (OSError, RuntimeError):
                    self.stop("Preview closed · gamepad disconnected or changed.")
        self.paint_values()

    def paint_values(self):
        v = self.view
        on = bool(self.anchor)
        self.enable.setText("End preview" if on else "Start preview")
        self.enable.setEnabled(bool(v.angles))
        self.gamepad.setEnabled(on)
        self.gamepad.setText("Disconnect pad" if self.pad else "Use gamepad")
        self.gamepad.setToolTip(self.pad.name if self.pad else "Connect one local gamepad to the GS")
        self.reset.setEnabled(bool(v.target))
        for i, (joint, measured, trial, minus, plus) in enumerate(self.cells):
            joint.setChecked(i == self.selected)
            measured.setText(f"{v.angles[i]:+.2f}°" if v.angles else "—")
            trial.setText(f"{v.target[i]:+.2f}°" if v.target else "—")
            minus.setEnabled(on and time.monotonic() >= self.until and not self.pad)
            plus.setEnabled(minus.isEnabled())
        note = "Local only · No commands sent to the arm."
        if self.pad:
            note = f"{JOINTS[self.selected]} · LT / RT select · Left stick ← / → steps once. Return to center."
        elif not v.angles:
            note = "Waiting for all six joint readings over Tailscale."
        elif v.target:
            original, _ = landmarks(self.anchor)
            target, _ = landmarks(v.target)
            delta = (target[-1] - original[-1]).length()
            note = f"Estimated flange displacement {delta:.1f} mm · No collision checks."
        self.note.setText(self.notice or note)
        v.update()
