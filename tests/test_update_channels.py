import base64
import io
import json
import plistlib
import ssl
import xml.etree.ElementTree as ET
from unittest.mock import Mock

import pytest

from desktop_release import version
from tools.macos.release import NS, appcast, configure
from update_channels import Build, catalog

DEV = "dev-42-123456abcdef"
STABLE = "v1.0.2"


def test_catalog_verifies_tls_without_host_roots(tmp_path, monkeypatch):
    import update_channels

    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "missing.pem"))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))
    opener = Mock(return_value=io.BytesIO(json.dumps([{
        "tag_name": DEV, "draft": False, "prerelease": True,
    }]).encode()))
    monkeypatch.setattr(update_channels, "urlopen", opener)
    assert catalog("History")[0].tag == DEV
    context = opener.call_args.kwargs["context"]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.get_ca_certs()


def test_catalog_order_and_filtering():
    def row(tag, pre=True, draft=False):
        return {
            "tag_name": tag,
            "prerelease": pre,
            "draft": draft,
            "name": f"{tag} · Build 43 · abcdef123456",
        }

    def fetch(request, **kwargs):
        rows = [
            row("dev-9-0123456789ab"),
            row("bad"),
            row(DEV),
            row("dev-45-abcdef123456", draft=True),
            row(STABLE, False),
        ]
        return io.BytesIO(
            json.dumps(
                rows[-1] if request.full_url.endswith("/latest") else rows
            ).encode()
        )

    assert [b.number for b in catalog("History", fetch)] == [43, 42, 9]
    assert [b.tag for b in catalog("Development", fetch)] == [DEV, "dev-9-0123456789ab"]
    assert catalog("Stable", fetch) == [Build(STABLE, 43, "abcdef123456")]
    for malformed in ["dev-42-..", "dev-0-123456abcdef", DEV + "/next", "dev-42-main"]:
        with pytest.raises(ValueError):
            version(malformed)


def test_mac_channels(tmp_path):
    path = tmp_path / "Info.plist"
    path.write_bytes(plistlib.dumps({}))
    key = base64.b64encode(bytes(32)).decode()
    signature = base64.b64encode(bytes(64)).decode()
    for tag, number in [(DEV, 42), (STABLE, 43)]:
        configure(path, tag, key, number)
        info = plistlib.loads(path.read_bytes())
        item = ET.fromstring(appcast(tag, 128, signature, number)).find("channel/item")
        assert info["RavenTag"] == tag
        assert (
            info["CFBundleVersion"]
            == item.findtext(f"{{{NS}}}version")
            == f"100.{number}.0"
        )
        assert item.findtext(f"{{{NS}}}channel") == (
            "development" if tag == DEV else None
        )
        assert f"/download/{tag}/" in item.find("enclosure").get("url")
    with pytest.raises(ValueError):
        configure(path, DEV, key, 43)


def test_mac_selected_build(monkeypatch):
    import mac_updates

    updates = mac_updates.Updates.__new__(mac_updates.Updates)
    updates.bridge = Mock()
    updates.bridge.rs_ready.return_value = None
    updates.bridge.rs_number.return_value = 40
    updates.window = Mock(radio=None)
    updates.choose(Build(DEV, 42, "123456abcdef"))
    updates.bridge.rs_check.assert_called_once_with(DEV.encode())
    monkeypatch.setattr(
        mac_updates.QMessageBox,
        "question",
        lambda *args: mac_updates.QMessageBox.StandardButton.Yes,
    )
    launch = Mock()
    monkeypatch.setattr(mac_updates.QDesktopServices, "openUrl", launch)
    updates.bridge.rs_number.return_value = 44
    updates.choose(Build(STABLE, 43, "abcdef123456"))
    assert launch.call_args.args[0].toString().endswith("/tag/" + STABLE)
    updates.window.radio = object()
    updates.choose(None)
    assert updates.bridge.rs_check.call_count == 1


def test_windows_linux_selected_build_requires_exact_signature(tmp_path):
    signing = pytest.importorskip("nacl.signing")
    from desktop_release import config
    from desktop_updates import check

    key = signing.SigningKey.generate()
    current = config(
        STABLE, "windows-x64", base64.b64encode(bytes(key.verify_key)).decode()
    )

    def fetch(url):
        payload = key.sign(json.dumps({"tag": DEV}).encode())
        return io.BytesIO(
            json.dumps({"signed": base64.b64encode(payload).decode()}).encode()
        )

    with pytest.raises(ValueError, match="stable"):
        check(current, tmp_path, fetch)
    with pytest.raises(ValueError, match="selection"):
        check(current, tmp_path, fetch, target="dev-41-123456abcdef")


def test_menu_selection_persistence_and_disconnect(tmp_path, monkeypatch):
    import sys

    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QInputDialog, QMenu, QWidget

    from update_channels import CHANNEL, Channels

    monkeypatch.setenv(
        "QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen"
    )
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.settings = QSettings(
        str(tmp_path / "channels.ini"), QSettings.Format.IniFormat
    )
    menu = QMenu(window)
    choose = Mock()
    available = Mock(return_value=True)
    channels = Channels(window, menu, STABLE, choose, available)
    assert [a.text() for a in channels.group.actions()] == ["Stable", "Development"]
    channels.check()
    choose.assert_called_once_with(None)
    channels.group.actions()[1].trigger()
    assert window.settings.value(CHANNEL) == "Development"
    target = Build(DEV, 42, "123456abcdef")
    channels.results.put(("History", [target], None))
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args: (target.label, True))
    channels.finish()
    choose.assert_called_with(target)
    available.return_value = False
    channels.results.put(("Development", [target], None))
    channels.finish()
    assert choose.call_count == 2
    assert not channels.history.isEnabled()
    window.deleteLater()
    app.processEvents()
