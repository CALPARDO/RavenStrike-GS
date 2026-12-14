import json
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QWidget

from commissioning import CommissioningDialog
from station import Journal
from wire import Codec


@pytest.fixture
def tool(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen")
    app = QApplication.instance() or QApplication([])
    owner = QWidget()
    owner.codec = Codec()
    owner.journal = Journal(tmp_path)
    owner.radio = SimpleNamespace(ready=True)
    owner.station = Mock()
    owner.app_fresh = lambda: True
    w = CommissioningDialog(owner)
    yield w
    w.reject()
    owner.journal.close()
    owner.close()
    app.processEvents()


def test_local_codec_recording_and_unavailable(tool):
    tool.owner.radio.ready = False
    tool.start(["codec", "record", "camera"])
    for _ in range(4):
        tool.advance()
    assert [tool.rows[k][0].text(1) for k in ("codec", "record", "camera")] == [
        "Passed", "Passed", "Hardware Unavailable"]
    tool.owner.station.send.assert_not_called()
    assert len(list(tool.owner.journal.folder.parent.iterdir())) == 1
    assert len(tool.owner.journal.folder.joinpath("events.jsonl").read_text().splitlines()) == 3


def test_request_matching_cancel_and_timeout(tool):
    tool.start(["camera", "tf", "odom"])
    token = tool.request
    tool.start(["record"])
    assert tool.owner.station.send.call_count == 1
    sent = tool.owner.station.send.call_args.args[1]
    assert (sent.operation, sent.app, sent.scenario, sent.request_id) == (
        "diagnose", "commissioning", "camera", token)
    for reply in ("[]", "?", json.dumps([token, "tf", "P", "wrong key"]),
                  json.dumps(["wrong", "camera", "P", "old"]),
                  json.dumps([token, "camera", {}, "bad code"])):
        tool.reply(reply)
        assert tool.active == "camera"
    tool.reply(json.dumps([token, "camera", "U", "No stamped frame received"]))
    assert tool.rows["camera"][0].text(1) == "Hardware Unavailable"
    tool.advance()
    tool.started = time.monotonic() - 15
    tool.advance()
    assert tool.rows["tf"][0].text(1) == "Failed"
    tool.advance()
    tool.cancel()
    assert tool.owner.station.send.call_args.args[1].operation == "cancel-check"
    assert tool.rows["odom"][0].text(1) == "Skipped"
    assert not tool.timer.isActive()
    tool.reply(json.dumps([token, "camera", "P", "late"]))
    assert tool.rows["camera"][0].text(1) == "Hardware Unavailable"


def test_close_cancels_active_and_pending(tool):
    tool.start(["resources", "nav"])
    tool.reject()
    assert tool.owner.station.send.call_args.args[1].operation == "cancel-check"
    assert tool.rows["resources"][0].text(1) == tool.rows["nav"][0].text(1) == "Skipped"
    assert not tool.timer.isActive()


def test_leds_are_manual_only(tool):
    from commissioning import LED_TESTS
    tool.run_all.click()
    assert not set(LED_TESTS).intersection(tool.pending)
    tool.cancel()
    for key in LED_TESTS:
        item = tool.rows[key][0]
        assert item.text(1) == "Not Run"
        assert tool.tree.itemWidget(item.parent(), 4) is None
        assert tool.tree.itemWidget(item, 4).text() == "Play"
    tool.start(["led-left", "led-right"])
    assert not tool.timer.isActive()


def test_led_requires_field_and_acceptance_is_not_a_visual_pass(tool):
    tool.owner.field_busy = lambda: False
    tool.owner.simulation = True
    tool.start(["led-achieved"])
    tool.advance()
    tool.owner.station.send.assert_not_called()
    tool.owner.simulation = False
    tool.start(["led-achieved"])
    msg = tool.owner.station.send.call_args.args[1]
    assert (msg.operation, msg.scenario) == ("led-test", "led-achieved")
    tool.reply(json.dumps([msg.request_id, msg.scenario, "A", "Check LEDs"]))
    assert tool.rows["led-achieved"][0].text(1) == "Accepted"


def test_run_keeps_row_and_scroll(tool):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    tool.show()
    tool.tree.expandAll()
    QApplication.processEvents()
    item = tool.rows["camera"][0]
    tool.tree.scrollToItem(item, tool.tree.ScrollHint.PositionAtCenter)
    QApplication.processEvents()
    bar = tool.tree.verticalScrollBar()
    start = bar.value()
    assert start < bar.maximum()
    button = tool.tree.itemWidget(item, 4)
    button.setFocus()
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert tool.active == "camera"
    assert bar.value() == start
    assert tool.tree.currentItem() is item
