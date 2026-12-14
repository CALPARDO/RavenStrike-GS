"""Standalone, radio-only SSH window."""

import queue
import re
import time
from pathlib import Path

import paramiko
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ssh_session import Session
from terminal_view import TerminalView


class TerminalWindow(QWidget):
    def __init__(self, gs):
        super().__init__(gs, Qt.WindowType.Window)
        self.gs = gs
        self.setWindowTitle("Radio Terminal · RavenStrike")
        self.resize(970, 620)
        self.setMinimumSize(700, 430)
        self.session = None
        self.pages = {}
        self.opened = set()
        self.points = 12
        self.setObjectName("radioTerminal")
        self.setStyleSheet("""
        #radioTerminal {background:#101923;}
        #radioTerminal QLabel {color:#c8d7e3;background:transparent;}
        #radioTerminal QLabel#brand {color:#f5f9fc;font-weight:600;font-size:15px;}
        #radioTerminal QLabel#heading {font-weight:600;font-size:21px;color:white;}
        #radioTerminal QLabel#status {color:#80d9c8;}
        #radioTerminal QFrame#card {background:#172432;border:1px solid #324151;border-radius:12px;}
        #radioTerminal QPushButton, #radioTerminal QLineEdit {background:#203040;color:#eef5fa;border:1px solid #3b4a59;border-radius:6px;padding:6px 10px;}
        #radioTerminal QPushButton:hover {background:#32485b;}
        #radioTerminal QPushButton:disabled {color:#8192a7;}
        #radioTerminal QPushButton#connect {background:#63dec5;color:#102831;font-weight:600;border:none;padding:9px;}
        #radioTerminal QPushButton#connect:hover {background:#96efda;}
        #radioTerminal QLineEdit:focus {border-color:#63dec5;}
        #radioTerminal QScrollBar:vertical {background:#101923; width:10px; margin:0;}
        #radioTerminal QScrollBar::handle:vertical {background:#3a5066; min-height:24px; border-radius:4px;}
        #radioTerminal QScrollBar::add-line:vertical, #radioTerminal QScrollBar::sub-line:vertical {height:0;}
        #radioTerminal QScrollBar::add-page:vertical, #radioTerminal QScrollBar::sub-page:vertical {background:none;}
        #radioTerminal QTabWidget::pane {border:0;}
        #radioTerminal QTabBar::tab {background:#172432;color:#9fb2c4;padding:7px 14px;}
        #radioTerminal QTabBar::tab:selected {color:white;background:#203040;border-bottom:2px solid #63dec5;}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 10)
        layout.setSpacing(10)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        brand = QLabel("Terminal    /    raven@jetson")
        brand.setObjectName("brand")
        bar.addWidget(brand)
        bar.addStretch()
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find in terminal")
        self.find.returnPressed.connect(self.search)
        self.find.setMaximumWidth(180)
        bar.addWidget(self.find)
        self.controls = [self.find]
        for text, fn, hint in (
            ("−", lambda: self.scale(-1), "Smaller text"),
            ("+", lambda: self.scale(1), "Larger text"),
            ("New tab", self.new_tab, "Open another shell"),
            ("Disconnect", self.disconnect_session, "Detach all shells"),
        ):
            button = QPushButton(text)
            button.setToolTip(hint)
            button.clicked.connect(fn)
            bar.addWidget(button)
            self.controls.append(button)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.tabCloseRequested.connect(self.remove_tab)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        setup = QWidget()
        panel = QVBoxLayout(setup)
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(524)
        panel.addWidget(card, 0, Qt.AlignCenter)
        form = QVBoxLayout(card)
        form.setContentsMargins(28, 24, 28, 26)
        form.setSpacing(12)
        title = QLabel("Connect to Jetson")
        title.setObjectName("heading")
        form.addWidget(title)
        form.addWidget(QLabel("SSH over the field radio   ·   Connect while idle"))
        form.addSpacing(6)
        form.addWidget(QLabel("Ed25519 private key on this computer"))
        row = QHBoxLayout()
        self.key = QLineEdit(gs.settings.value("rfssh/key", str(Path.home() / ".ssh/id_ed25519")))
        row.addWidget(self.key)
        choose = QPushButton("Browse…")
        choose.clicked.connect(self.browse)
        row.addWidget(choose)
        form.addLayout(row)
        form.addWidget(QLabel("Radio host fingerprint from the Jetson"))
        self.pin = QLineEdit(gs.settings.value("rfssh/pin", ""))
        self.pin.setPlaceholderText("SHA256:…")
        form.addWidget(self.pin)
        self.connect_button = QPushButton("Connect over radio")
        self.connect_button.setObjectName("connect")
        self.connect_button.clicked.connect(self.connect_session)
        form.addWidget(self.connect_button)
        self.stack.addWidget(setup)
        self.stack.addWidget(self.tabs)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.status = QLabel()
        self.status.setObjectName("status")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        footer.addWidget(self.status, 1)
        self.stats = QLabel("RF")
        footer.addWidget(self.stats)
        QShortcut(QKeySequence.StandardKey.Find, self, activated=self.find_focus)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.show_setup(
            "Ready" if self.available() else "Connect the field radio and wait for idle standby."
        )

    def available(self, *, continuing=False):
        gs = self.gs
        return bool(
            gs.radio
            and not getattr(gs.radio, "network", False)
            and gs.radio.ready
            and gs.app_fresh()
            and not gs.simulation
            and (
                (
                    gs.app_snapshot.state == "idle"
                    and gs.app_snapshot.fsm_state in (1, 2, 3)
                    and not (gs.station and gs.station.operating)
                )
                or (continuing and not gs.settings.value("rfssh/disconnectOnBusy", True, type=bool))
            )
        )

    def show_setup(self, message):
        self.stack.setCurrentIndex(0)
        self.status.setText(message)
        self.stats.setText("RF")
        for widget in self.controls:
            widget.hide()
        self.connect_button.setText("Connect over radio")
        self.key.setEnabled(True)
        self.pin.setEnabled(True)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose Ed25519 private key", self.key.text())
        if path and not self.session:
            self.key.setText(path)

    def connect_session(self):
        if self.session:
            self.disconnect_session()
            return
        if not self.available():
            self.status.setText("Connect the field radio and wait for idle standby.")
            return
        fingerprint = self.pin.text().strip()
        if not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", fingerprint):
            self.status.setText("Enter the SHA256 fingerprint printed during radio pairing.")
            return
        try:
            path = str(Path(self.key.text()).expanduser())
            try:
                key = paramiko.Ed25519Key.from_private_key_file(path)
            except paramiko.PasswordRequiredException:
                password, ok = QInputDialog.getText(
                    self, "Unlock SSH key", "Key passphrase", QLineEdit.Password
                )
                if not ok:
                    return
                key = paramiko.Ed25519Key.from_private_key_file(path, password=password)
                del password
            if not self.available():
                raise ValueError("Radio standby unavailable")
            self.session = Session(self.gs.radio, fingerprint, key)
        except (OSError, ValueError, paramiko.SSHException) as exc:
            self.status.setText(str(exc))
            return
        self.key.setEnabled(False)
        self.pin.setEnabled(False)
        self.status.setText("Verifying Jetson host key over RF…")
        self.connect_button.setText("Cancel")
        self.last = time.monotonic(), 0, 0
        self.timer.start(40)

    def disconnect_session(self, checked=False, *, reason="Disconnected"):
        self.timer.stop()
        if self.session:
            self.session.close()
            self.session = None
        while self.tabs.count():
            self.tabs.widget(0).deleteLater()
            self.tabs.removeTab(0)
        self.pages.clear()
        self.opened.clear()
        self.find.clear()
        self.show_setup(reason)

    def request(self, *args):
        if self.session:
            try:
                self.session.request(*args)
            except ValueError as exc:
                self.disconnect_session(reason=str(exc))

    def new_tab(self):
        if len(self.pages) >= 4 or not self.session:
            return
        number = next(i for i in range(1, 5) if i not in self.pages)
        page = TerminalView()
        page.set_size(self.points)
        self.pages[number] = page
        self.tabs.addTab(page, f"Shell {number}")
        self.tabs.setCurrentWidget(page)
        page.inputBytes.connect(lambda data: self.write(page, number, data))
        page.resized.connect(lambda w, h: self.resize_pty(page, number, w, h))
        page.setFocus()
        self.controls[-2].setEnabled(len(self.pages) < 4)
        self.session.sizes[number] = page.dimensions()
        self.status.setText("Opening shell…")
        self.request("open", number, page.dimensions())

    def resize_pty(self, page, number, w, h):
        if self.session and self.pages.get(number) is page:
            self.session.sizes[number] = (w, h)

    def write(self, page, number, data):
        if self.pages.get(number) is page and number in self.opened:
            self.request("write", number, data)

    def remove_tab(self, index, remote=False):
        page = self.tabs.widget(index)
        number = next(i for i, v in self.pages.items() if v is page)
        self.tabs.removeTab(index)
        page.deleteLater()
        self.pages.pop(number)
        self.opened.discard(number)
        self.controls[-2].setEnabled(True)
        if not self.pages:
            self.disconnect_session()
        elif not remote:
            self.request("close", number, None)

    def scale(self, delta):
        self.points = max(8, min(22, self.points + delta))
        for page in self.pages.values():
            page.set_size(self.points)

    def find_focus(self):
        if self.pages:
            self.find.setFocus()
            self.find.selectAll()

    def search(self):
        page = self.tabs.currentWidget()
        if page and not page.find(self.find.text()):
            cursor = page.textCursor()
            cursor.setPosition(0)
            page.setTextCursor(cursor)
            page.find(self.find.text())

    def poll(self):
        s = self.session
        if not s:
            return
        if not self.available(continuing=bool(self.opened)) or self.gs.radio.terminal is not s.stream:
            self.disconnect_session(reason="Radio, field status or idle standby lost. Reconnect while idle.")
            return
        if not s.thread.is_alive():
            self.disconnect_session(reason=s.reason)
            return
        for _ in range(16):
            try:
                event, i, data = s.events.get_nowait()
            except queue.Empty:
                break
            if event == "ready":
                self.gs.settings.setValue("rfssh/key", self.key.text())
                self.gs.settings.setValue("rfssh/pin", self.pin.text().strip())
                for widget in self.controls:
                    widget.show()
                self.stack.setCurrentWidget(self.tabs)
                self.new_tab()
            elif i in self.pages:
                if event == "opened":
                    self.opened.add(i)
                    self.status.setText("Encrypted   ·   SSH over radio")
                elif event == "data":
                    self.pages[i].feed(data)
                elif event == "closed":
                    self.remove_tab(self.tabs.indexOf(self.pages[i]), True)
            if self.session is not s:
                return
        then, rx, tx = self.last
        now = time.monotonic()
        if now - then >= 1:
            link = s.stream
            rtt = f"{link.rtt * 1000:.0f} ms" if link.rtt else "—"
            self.stats.setText(
                f"RF {rtt}     RX {(link.rx - rx) / (now - then):.0f} B/s     TX {(link.tx - tx) / (now - then):.0f} B/s"
            )
            self.last = now, link.rx, link.tx

    def closeEvent(self, event):
        self.disconnect_session()
        super().closeEvent(event)
