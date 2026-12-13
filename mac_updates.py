"""Optional Sparkle support for the signed macOS bundle."""

import ctypes
import sys
from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QPushButton

RELEASES = "https://github.com/CALPARDO/RavenStrike-GS/releases"


def load_bridge():
    if sys.platform != "darwin" or not getattr(sys, "frozen", False):
        return None
    path = Path(sys.executable).parents[1] / "Frameworks" / "RavenUpdates.dylib"
    if not path.is_file():
        return None
    lib = ctypes.CDLL(str(path))
    for name in ("start", "link", "ready", "can_check", "check", "install", "auto", "set_auto"):
        fn = getattr(lib, "rs_" + name)
        fn.argtypes = [ctypes.c_int] if name in ("link", "set_auto") else []
        fn.restype = ctypes.c_int
    lib.rs_ready.restype = ctypes.c_char_p
    lib.rs_check.restype = lib.rs_install.restype = lib.rs_set_auto.restype = None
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
        self.button = QPushButton("Update ready")
        self.button.clicked.connect(self.install)
        bar.insertWidget(bar.indexOf(window.link), self.button)
        menu.addSeparator()
        self.check = menu.addAction("Check for Updates…")
        self.check.triggered.connect(self.run_check)
        self.auto = menu.addAction("Check and Download Automatically")
        self.auto.setCheckable(True)
        self.auto.setChecked(bool(bridge.rs_auto()))
        self.auto.triggered.connect(lambda checked: bridge.rs_set_auto(checked))
        menu.addAction("Release Notes").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(RELEASES))
        )
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self.refresh()

    def refresh(self):
        version = self.bridge.rs_ready()
        idle = self.window.radio is None
        self.button.setVisible(bool(version))
        self.button.setEnabled(idle)
        self.button.setToolTip("Install on exit" if idle else "Disconnect the radio before restarting")
        self.check.setEnabled(idle and bool(version or self.bridge.rs_can_check()))
        self.check.setText("Install Update…" if version else "Check for Updates…")

    def run_check(self):
        if self.window.radio is not None:
            return
        if self.bridge.rs_ready():
            self.install()
        elif self.bridge.rs_can_check():
            self.bridge.rs_check()

    def install(self):
        version = self.bridge.rs_ready()
        if not version or self.window.radio is not None:
            return
        result = QMessageBox.question(
            self.window, "Update ready",
            f"Restart now to install RavenStrike GS {version.decode()}? "
            "Otherwise it will install when you quit.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if result == QMessageBox.StandardButton.Yes and self.window.radio is None:
            self.bridge.rs_install()
