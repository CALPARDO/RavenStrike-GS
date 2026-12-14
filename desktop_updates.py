"""Manual checks for portable Windows and Linux releases."""

import atexit
import base64
import hashlib
import io
import json
import queue
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import zipfile
from functools import partial
from pathlib import Path
from urllib.request import Request

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QPushButton

from desktop_install import APP, EXE, HELPER, child_env
from desktop_release import FEED, PACKAGES, config, version
from mac_updates import RELEASES
from update_channels import Channels, open_update

STAMP = "desktop-release.json"


def fetch(url):
    return open_update(Request(url, headers={"User-Agent": APP}), timeout=30)


def check(current, live, open_url=fetch, *, target=None):
    from nacl.signing import VerifyKey

    path = "latest/download"
    if target is not None:
        version(target)
        path = f"download/{target}"
    with open_url(f"{RELEASES}/{path}/{FEED}") as response:
        envelope = json.loads(response.read(16384))
    key = VerifyKey(base64.b64decode(current["public"], validate=True))
    signed = base64.b64decode(envelope["signed"], validate=True)
    feed = json.loads(key.verify(signed))
    tag = feed["tag"]
    version(tag)
    if target is not None and tag != target:
        raise ValueError("Signed build does not match selection")
    if target is None and tag.startswith("dev-"):
        raise ValueError("Expected a stable update")
    if tag == current["tag"] or (
        target is None
        and not current["tag"].startswith("dev-")
        and version(tag) <= version(current["tag"])
    ):
        return None
    name = PACKAGES[current["platform"]]
    info = feed["packages"][name]
    if not 0 < info["size"] <= 1024**3:
        raise ValueError("Unexpected update size")
    stage = Path(tempfile.mkdtemp(prefix=".raven-update-", dir=live.parent))
    cleanup = atexit.register(partial(shutil.rmtree, stage, ignore_errors=True))
    try:
        archive = stage / name
        digest = hashlib.sha256()
        with (
            open_url(f"{RELEASES}/download/{tag}/{name}") as response,
            archive.open("xb") as out,
        ):
            while block := response.read(256 * 1024):
                if out.tell() + len(block) > info["size"]:
                    raise ValueError("Oversized update")
                digest.update(block)
                out.write(block)
            if out.tell() != info["size"] or digest.hexdigest() != info["sha256"]:
                raise ValueError("Update checksum failed")
        if name.endswith(".zip"):
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(stage)
        else:
            with tarfile.open(archive, "r:gz") as bundle:
                bundle.extractall(stage, filter="data")
        archive.unlink()
        package = stage / APP
        stamp = json.loads((package / "_internal" / STAMP).read_bytes())
        if stamp != dict(current, tag=tag) or not (package / EXE).is_file():
            raise ValueError("Update does not match this installation")
        if not (package / "_internal" / HELPER).is_file():
            raise ValueError("Missing update helper")
        shutil.copy2(live / "_internal" / HELPER, stage / HELPER)
        return tag, stage, cleanup
    except Exception:
        atexit.unregister(cleanup)
        cleanup()
        raise


def attach(window, menu, bar):
    if not getattr(sys, "frozen", False):
        return None
    if "--self-test" in sys.argv:
        # Exercise the real verifier inside the frozen app, offline and without staging.
        from nacl.signing import SigningKey

        key = SigningKey.generate()
        current = {"tag": "v1.0.0", "public": base64.b64encode(bytes(key.verify_key)).decode()}
        signed = key.sign(b'{"tag":"v1.0.0"}')
        payload = json.dumps({"signed": base64.b64encode(signed).decode()}).encode()
        check(current, Path(sys.executable).parent, lambda url: io.BytesIO(payload))
        return None
    stamp = Path(__file__).with_name(STAMP)
    if not stamp.is_file():
        return None
    try:
        current = config(**json.loads(stamp.read_bytes()))
    except (OSError, TypeError, ValueError):
        menu.addAction("Invalid update configuration").setEnabled(False)
        return None
    return Updates(window, menu, bar, current, Path(sys.executable).parent)


class Updates:
    def __init__(self, window, menu, bar, current, live):
        self.window, self.current, self.live = window, current, live
        self.ready = self.worker = self.installer = None
        self.results = queue.SimpleQueue()
        self.button = QPushButton("Update ready")
        self.button.clicked.connect(self.install)
        bar.insertWidget(bar.indexOf(window.link), self.button)
        menu.addSeparator()
        self.action = menu.addAction("Check for Updates…")
        self.action.triggered.connect(self.manual)
        self.channels = Channels(
            window, menu, current["tag"], self.start, self.available
        )
        menu.addAction("Release Notes").triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl(RELEASES))
        )
        self.poll = QTimer(window)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(500)
        self.refresh()

    def rs_link(self, connected):
        return not (connected and self.installer)

    def radio_idle(self):
        return self.window.radio is None and self.window.property("modemBusy") is not True

    def available(self):
        return self.radio_idle() and not (
            self.worker or self.ready or self.installer
        )

    def manual(self):
        if self.ready:
            self.install()
        elif self.available() and not self.channels.busy:
            self.channels.check()

    def start(self, build):
        if not self.available():
            return
        target = build.tag if build else None

        def run():
            try:
                self.results.put((check(self.current, self.live, target=target), None))
            except Exception as exc:  # noqa: BLE001 - report worker failures to the GUI
                self.results.put((None, str(exc)))

        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()
        self.refresh()

    def refresh(self):
        idle = self.radio_idle() and not self.installer
        try:
            self.ready, error = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            self.worker = None
            if error:
                self.window.event_line(f"Update check failed: {error}")
                if idle:
                    QMessageBox.warning(self.window, "Update failed", error)
            elif idle and not self.ready:
                QMessageBox.information(
                    self.window, "Updates", f"{self.current['tag']} is current."
                )
        self.button.setVisible(bool(self.ready))
        self.button.setEnabled(idle)
        self.button.setToolTip(
            "Restart to install" if idle else "Disconnect the radio first"
        )
        self.channels.refresh()
        self.action.setEnabled(idle and not self.worker and not self.channels.busy)
        self.action.setText(
            "Checking for updates…"
            if self.worker or self.channels.busy
            else "Install Update…"
            if self.ready
            else "Check for Updates…"
        )

    def install(self):
        if not self.ready or not self.radio_idle() or self.installer:
            return
        tag, stage, cleanup = self.ready
        answer = QMessageBox.question(
            self.window,
            "Update ready",
            f"Restart and install RavenStrike GS {tag}?\nPrevious version saved in {stage / 'previous'}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes or not self.radio_idle():
            return
        try:
            self.installer = subprocess.Popen(
                [str(stage / HELPER), str(self.live)],
                cwd=stage,
                stdin=subprocess.PIPE,
                env=child_env(),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if not self.window.close():
                self.installer.stdin.close()
                self.installer = None
                return
            self.installer.stdin.write(b"install\n")
            self.installer.stdin.flush()
            atexit.unregister(cleanup)
            from PySide6.QtWidgets import QApplication

            QApplication.quit()
        except OSError as exc:
            self.installer = None
            QMessageBox.warning(self.window, "Cannot start installer", str(exc))
