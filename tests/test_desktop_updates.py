import atexit
import base64
import io
import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from desktop_install import APP, EXE, HELPER, replace
from desktop_release import FEED, PACKAGES, config, manifest
from desktop_updates import STAMP, Updates, check


def package(folder, stamp):
    internal = folder / "_internal"
    internal.mkdir(parents=True)
    (internal / STAMP).write_text(json.dumps(stamp))
    (internal / HELPER).touch()
    (folder / EXE).write_text(stamp["tag"])


@pytest.mark.parametrize("platform", PACKAGES)
def test_signed_package(tmp_path, platform):
    signing = pytest.importorskip("nacl.signing")
    key = signing.SigningKey.generate()
    public = base64.b64encode(bytes(key.verify_key)).decode()
    current = config("v1.0.9", platform, public)
    live = tmp_path / "live"
    package(live, current)
    package(tmp_path / APP, dict(current, tag="v1.0.10"))
    for name in PACKAGES.values():
        (tmp_path / name).touch()
    name = PACKAGES[platform]
    shutil.make_archive(
        str(tmp_path / name.split(".")[0]),
        "zip" if name.endswith(".zip") else "gztar",
        tmp_path,
        APP,
    )
    data = (tmp_path / name).read_bytes()
    payload = manifest("v1.0.10", tmp_path)
    envelope = json.dumps(
        {"signed": base64.b64encode(key.sign(payload)).decode()}
    ).encode()
    urls = []

    def fetch(url):
        urls.append(url)
        if url.endswith(FEED):
            return io.BytesIO(envelope)
        assert url.endswith("/download/v1.0.10/" + name)
        return io.BytesIO(data)

    tag, stage, cleanup = check(current, live, fetch)
    assert tag == "v1.0.10"
    assert (stage / APP / EXE).read_text() == tag
    assert (stage / HELPER).is_file()
    atexit.unregister(cleanup)
    cleanup()
    urls.clear()
    assert check(dict(current, tag="v1.1.0"), live, fetch) is None
    assert len(urls) == 1
    # Older signed builds require an explicit, exact selection.
    tag, stage, cleanup = check(dict(current, tag="v1.1.0"), live, fetch, target="v1.0.10")
    assert tag == "v1.0.10" and urls[-2].endswith("/download/v1.0.10/" + FEED)
    atexit.unregister(cleanup)
    cleanup()
    data = b"!" + data[1:]
    with pytest.raises(ValueError, match="checksum"):
        check(current, live, fetch)
    assert not list(tmp_path.glob(".raven-update-*"))
    envelope = json.dumps(
        {"signed": base64.b64encode(key.sign(payload) + b"!").decode()}
    ).encode()
    from nacl.exceptions import BadSignatureError

    with pytest.raises(BadSignatureError):
        check(current, live, fetch)
    assert (live / EXE).read_text() == "v1.0.9"


def test_failed_self_test_rolls_back(tmp_path, monkeypatch):
    live, stage = tmp_path / "live", tmp_path / "stage"
    package(live, {"tag": "old"})
    package(stage / APP, {"tag": "new"})

    def fail(cmd, **kwargs):
        assert Path(cmd[0]).read_text() == "new"
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, "run", fail)
    launch = Mock()
    with pytest.raises(subprocess.CalledProcessError):
        replace(stage, live, launch)
    assert (live / EXE).read_text() == "old"
    assert (stage / APP / EXE).read_text() == "new"
    launch.assert_called_once()


def test_disconnect_required_during_prompt(monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    updates = Updates.__new__(Updates)
    updates.window = Mock(radio=None)
    updates.installer = None
    updates.ready = ("v1.2.3", Path("stage"), None)

    def connect(*args):
        updates.window.radio = object()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", connect)
    updates.install()
    updates.window.close.assert_not_called()
    updates.start(True)
    updates.installer = object()
    assert not updates.rs_link(1)


def test_help_menu_download_and_radio_gate(tmp_path, monkeypatch):
    import sys

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QHBoxLayout, QMenu, QPushButton, QWidget

    import desktop_updates

    monkeypatch.setenv(
        "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
    )
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.link = QPushButton("link")
    window.radio = None
    window.settings = QSettings(str(tmp_path / "test.ini"), QSettings.Format.IniFormat)
    layout = QHBoxLayout(window)
    layout.addWidget(window.link)
    menu = QMenu(window)
    ready = ("v1.5.0", tmp_path, Mock())
    download = Mock(return_value=ready)
    monkeypatch.setattr(desktop_updates, "check", download)
    updates = Updates(window, menu, layout, {"tag": "v1.0.2"}, tmp_path)
    assert not any("Automatically" in a.text() for a in menu.actions())
    download.assert_not_called()
    updates.action.trigger()
    if updates.worker:
        updates.worker.join(timeout=5)
    updates.refresh()
    assert updates.ready == ready and not updates.button.isHidden()
    assert updates.action.text() == "Install Update…"
    window.radio = object()
    updates.refresh()
    assert not updates.action.isEnabled() and not updates.button.isEnabled()
    window.radio = None
    updates.refresh()
    assert updates.action.isEnabled() and updates.button.isEnabled()
    window.close()
    window.deleteLater()
    app.processEvents()
