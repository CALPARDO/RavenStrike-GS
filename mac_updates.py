"""Optional Sparkle support for the signed macOS bundle."""

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QPushButton

from update_channels import Channels

RELEASES = "https://github.com/CALPARDO/RavenStrike-GS/releases"


def load_bridge():
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    path = Path(sys.executable).parents[1] / "Frameworks" / "RavenUpdates.dylib"
    if not path.is_file():
        return None
    lib = ctypes.CDLL(str(path))
    for name in (
        "start",
        "link",
        "ready",
        "can_check",
        "check",
        "install",
        "tag",
        "number",
    ):
        fn = getattr(lib, "rs_" + name)
        fn.argtypes = [ctypes.c_int] if name == "link" else []
        fn.restype = ctypes.c_int
    lib.rs_check.argtypes = [ctypes.c_char_p]
    lib.rs_ready.restype = lib.rs_tag.restype = ctypes.c_char_p
    lib.rs_check.restype = lib.rs_install.restype = None
    return lib


def attach(window, menu, bar):
    try:
        bridge = load_bridge()
        if bridge is None or "--self-test" in sys.argv:
            return None
        if not bridge.rs_start():
            raise RuntimeError("Sparkle initialization failed")
    except (OSError, AttributeError, RuntimeError) as error:
        if "--self-test" in sys.argv:
            raise
        menu.addAction("Updates unavailable").setEnabled(False)
        window.event_line(str(error))
        return None
    return Updates(window, menu, bar, bridge)


class Updates:
    def __init__(self, window, menu, bar, bridge):
        self.window = window
        self.bridge = bridge
        self.rs_link = bridge.rs_link
        self.button = QPushButton("Update ready")
        self.button.clicked.connect(self.install)
        bar.insertWidget(bar.indexOf(window.link), self.button)
        menu.addSeparator()
        self.check = menu.addAction("Check for Updates…")
        self.check.triggered.connect(self.run_check)
        self.channels = Channels(
            window, menu, bridge.rs_tag().decode(), self.choose, self.available
        )
        menu.addAction("Release Notes").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(RELEASES))
        )
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def radio_idle(self):
        return self.window.radio is None and self.window.property("modemBusy") is not True

    def available(self):
        return (
            self.radio_idle()
            and not self.bridge.rs_ready()
            and bool(self.bridge.rs_can_check())
        )

    def choose(self, build):
        if not self.available():
            return
        if build and build.number <= self.bridge.rs_number():
            answer = QMessageBox.question(
                self.window,
                "Install Earlier Build",
                f"{build.label} requires manual installation on macOS. "
                "Open its GitHub release to download the Mac ZIP? "
                "Quit GS before replacing the app in Applications.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes and self.available():
                QDesktopServices.openUrl(QUrl(f"{RELEASES}/tag/{build.tag}"))
            return
        self.bridge.rs_check(build.tag.encode() if build else None)

    def refresh(self):
        self.channels.refresh()
        version = self.bridge.rs_ready()
        idle = self.radio_idle()
        self.button.setVisible(bool(version))
        self.button.setEnabled(idle)
        self.button.setToolTip(
            "Install on exit" if idle else "Disconnect the radio before restarting"
        )
        self.check.setEnabled(
            idle
            and not self.channels.busy
            and bool(version or self.bridge.rs_can_check())
        )
        self.check.setText("Install Update…" if version else "Check for Updates…")

    def run_check(self):
        if not self.radio_idle():
            return
        if self.bridge.rs_ready():
            self.install()
        elif self.available() and not self.channels.busy:
            self.channels.check()

    def install(self):
        version = self.bridge.rs_ready()
        if not version or not self.radio_idle():
            return
        result = QMessageBox.question(
            self.window,
            "Update ready",
            f"Restart now to install RavenStrike GS {version.decode()}? "
            "Otherwise it will install when you quit.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if result == QMessageBox.StandardButton.Yes and self.radio_idle():
            self.bridge.rs_install()
