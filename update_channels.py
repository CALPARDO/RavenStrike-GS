"""Manual update selection. GitHub lists candidates, platform updaters verify them."""

import json
import queue
import re
import ssl
import threading
from dataclasses import dataclass
from urllib.request import Request, urlopen

import certifi
from PySide6.QtCore import QTimer
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QInputDialog, QMessageBox

from desktop_release import DEV_TAG, version

API = "https://api.github.com/repos/CALPARDO/RavenStrike-GS/releases"
CHANNEL = "updates/channel"


@dataclass(frozen=True)
class Build:
    tag: str
    number: int
    commit: str

    @property
    def label(self):
        name = (
            f"Development #{self.number}" if self.tag.startswith("dev-") else self.tag
        )
        return f"{name}   ·   {self.commit}"


def update_context():
    # Frozen Python may have no usable OpenSSL CA paths on the operator's Mac.
    # Preserve local trust roots and include the roots shipped with the app.
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    return context


def open_update(request, *, timeout):
    return urlopen(request, timeout=timeout, context=update_context())


def catalog(mode, opener=open_update):
    endpoint = "/latest" if mode == "Stable" else "?per_page=100"
    request = Request(API + endpoint, headers={"User-Agent": "RavenStrike-GS"})
    with opener(request, timeout=20) as response:
        rows = json.loads(response.read(8 * 1024 * 1024))
    builds = []
    for row in rows if isinstance(rows, list) else [rows]:
        tag = row["tag_name"]
        if row["draft"]:
            continue
        match = DEV_TAG.fullmatch(tag)
        if match and row["prerelease"] and mode != "Stable":
            builds.append(Build(tag, int(match[1]), match[2]))
        elif not row["prerelease"] and mode != "Development":
            try:
                version(tag)
            except ValueError:
                continue
            marker = re.fullmatch(
                re.escape(tag) + r" · Build ([1-9][0-9]*) · ([0-9a-f]{12})",
                row["name"] or "",
            )
            if marker and not match:
                builds.append(Build(tag, int(marker[1]), marker[2]))
    if not builds:
        raise ValueError("No compatible published builds found.")
    return sorted(builds, key=lambda b: b.number, reverse=True)


class Channels:
    def __init__(self, window, menu, current, choose, available):
        self.window, self.current = window, current
        self.choose, self.available = choose, available
        self.busy = False
        self.results = queue.SimpleQueue()
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.finish)
        self.menu = menu.addMenu("Update Channel")
        self.group = QActionGroup(self.menu)
        default = "Development" if current.startswith("dev-") else "Stable"
        saved = window.settings.value(CHANNEL, default)
        self.channel = saved if saved in ("Stable", "Development") else default
        for name in ("Stable", "Development"):
            action = self.menu.addAction(name)
            self.group.addAction(action)
            action.setCheckable(True)
            action.setChecked(name == self.channel)
        self.group.triggered.connect(self.select)
        self.history = menu.addAction("Choose Build…")
        self.history.triggered.connect(lambda: self.lookup("History"))

    def select(self, action):
        self.channel = action.text()
        self.window.settings.setValue(CHANNEL, self.channel)

    def refresh(self):
        enabled = not self.busy and self.available()
        self.menu.setEnabled(enabled)
        self.history.setEnabled(enabled)

    def check(self):
        if self.channel == "Stable" and not self.current.startswith("dev-"):
            self.choose(None)
        else:
            self.lookup(self.channel)

    def lookup(self, mode):
        if self.busy or not self.available():
            return
        self.busy = True
        self.refresh()

        def run():
            try:
                self.results.put((mode, catalog(mode), None))
            except Exception as exc:  # noqa: BLE001 - relay worker errors to the GUI
                self.results.put((mode, [], str(exc)))

        threading.Thread(target=run, daemon=True).start()
        self.timer.start(150)

    def finish(self):
        try:
            mode, builds, error = self.results.get_nowait()
        except queue.Empty:
            return
        self.timer.stop()
        try:
            if not self.available():
                return
            if error:
                QMessageBox.warning(self.window, "Builds unavailable", error)
                return
            target = builds[0]
            if mode == "History":
                labels = [b.label for b in builds]
                label, ok = QInputDialog.getItem(
                    self.window,
                    "Choose Build",
                    f"Installed: {self.current}\nPublished builds",
                    labels,
                    0,
                    False,
                )
                if not ok or not self.available():
                    return
                target = builds[labels.index(label)]
            if target.tag == self.current or (
                mode == "Development"
                and self.current.startswith("dev-")
                and target.number <= version(self.current)[0]
            ):
                QMessageBox.information(
                    self.window, "Updates", f"{self.current} is current."
                )
                return
            if self.available():
                self.choose(target)
        finally:
            self.busy = False
            self.refresh()
