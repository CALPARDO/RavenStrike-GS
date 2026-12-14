import base64
import plistlib
import xml.etree.ElementTree as ET
from unittest.mock import Mock

import pytest

import mac_updates
from tools.macos.release import ARCHIVE, NS, RELEASES, appcast, configure, version


def test_signed_feed_matches_app(tmp_path):
    path = tmp_path / "Info.plist"
    path.write_bytes(plistlib.dumps({"CFBundleExecutable": "RavenStrike-GS"}))
    key = base64.b64encode(bytes(range(32))).decode()
    sig = base64.b64encode(bytes(range(64))).decode()
    configure(path, "v1.10.3", key)
    info = plistlib.loads(path.read_bytes())
    assert info["CFBundleExecutable"] == "RavenStrike-GS"
    assert info["SUFeedURL"] == RELEASES + "/latest/download/appcast.xml"
    assert info["SUPublicEDKey"] == key and info["SURequireSignedFeed"]
    assert info["SUVerifyUpdateBeforeExtraction"] and not info["SUAutomaticallyUpdate"]
    assert not info["SUEnableAutomaticChecks"]
    assert info["SUSignedFeedFailureExpirationInterval"] == 0
    item = ET.fromstring(appcast("v1.10.3", 815, sig)).find("channel/item")
    assert item.findtext(f"{{{NS}}}version") == info["CFBundleVersion"] == "1.10.3"
    enc = item.find("enclosure")
    assert enc.get(f"{{{NS}}}edSignature") == sig
    assert enc.get("length") == "815"
    assert enc.get("url") == f"{RELEASES}/download/v1.10.3/{ARCHIVE}"
    with pytest.raises(ValueError):
        configure(path, "v1.0.0", sig)
    with pytest.raises(ValueError):
        appcast("v1.0.0", 815, key)


@pytest.mark.parametrize("tag", ["main", "v1.0", "v1.2.3-beta", "v1.02.3", "v1.2.3/other"])
def test_reject_nonrelease(tag):
    with pytest.raises(ValueError):
        version(tag)


def test_offline_smoke_does_not_start_updater(monkeypatch):
    bridge = Mock()
    monkeypatch.setattr(mac_updates, "load_bridge", lambda: bridge)
    monkeypatch.setattr(mac_updates.sys, "argv", ["gs", "--self-test"])
    assert mac_updates.attach(None, None, None) is None
    bridge.rs_start.assert_not_called()
