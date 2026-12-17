"""Exercise the desktop controls. No network or serial device is required."""

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QNativeGestureEvent, QPalette, QPointingDevice
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QPushButton, QWidget

import gs
from demo_site import DEMO_AREA, SITE, demo_obstacles
from station import Journal


@pytest.fixture
def window(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "windows" if sys.platform == "win32" else "offscreen")
    app = QApplication.instance() or QApplication([])
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    monkeypatch.setattr(gs, "Journal", lambda _: Journal(tmp_path))
    monkeypatch.setattr(gs.RunwayMap, "load", lambda *args: None)
    widget = gs.Window()
    widget.timer.stop()
    widget.show()
    app.processEvents()
    yield widget
    widget.disconnect()
    widget.close()
    widget.deleteLater()
    app.sendPostedEvents(widget, QEvent.Type.DeferredDelete)


@pytest.fixture
def layout_window(window):
    # Native Windows caps top-level windows at the runner's desktop size.
    # A child widget can exercise the full layout even on a 1024px display.
    host = QWidget()
    window.setParent(host)
    host.show()
    window.show()
    QApplication.processEvents()
    yield window
    window.setParent(None)
    host.close()


def scroll(widget, delta):
    window = widget.window()
    pos = widget.mapTo(window, widget.rect().center())
    QTest.wheelEvent(window.windowHandle(), pos, QPoint(0, delta))


def test_map_native_pinch(window):
    view = window.runway
    initial = view.zoom
    native = Qt.NativeGestureType
    pos = QPointF(view.rect().center())

    def send(kind, value=0.0):
        event = QNativeGestureEvent(kind, QPointingDevice.primaryPointingDevice(),
                                    2, pos, pos, pos, value, QPointF())
        assert QApplication.sendEvent(view, event)
        assert event.isAccepted()

    anchor = view.location_at(pos)
    send(native.BeginNativeGesture)
    send(native.ZoomNativeGesture, 0.15)
    assert view.zoom == pytest.approx(initial + .3)
    view._motion.setCurrentTime(35)
    assert initial < view._level < view.zoom
    before = view._level
    view.change_zoom(1, pos)
    assert view._level == before
    send(native.ZoomNativeGesture, -0.15)
    assert view._level == before
    send(native.EndNativeGesture)
    QTest.qWait(160)
    assert view._level == pytest.approx(initial + 1)
    assert view.location_at(pos) == pytest.approx(anchor, abs=1e-8)
    send(native.BeginNativeGesture)
    send(native.ZoomNativeGesture, -0.5)
    send(native.EndNativeGesture)
    QTest.qWait(160)
    assert view._level == pytest.approx(initial)
    assert view.center == pytest.approx(SITE, abs=1e-8)
    assert not view.targets


def map_menu(view, pos):
    event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, view.mapToGlobal(pos))
    QApplication.sendEvent(view, event)
    menu = QApplication.activePopupWidget()
    assert event.isAccepted() and menu
    return menu


def choose_map_action(menu, text):
    action = next(a for a in menu.actions() if a.text() == text)
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())


def test_map_menu_and_zoom_anchor(window):
    view = window.runway
    pos = QPoint(75, 65)
    lat, lon = view.location_at(QPointF(pos))
    level = view.zoom
    QTest.wheelEvent(window.windowHandle(), view.mapTo(window, pos), QPoint(0, 120))
    view._motion.setCurrentTime(75)
    assert level < view._level < level + 1
    assert view.location_at(QPointF(pos)) == pytest.approx((lat, lon), abs=1e-8)
    QTest.qWait(250)
    assert view._level == level + 1
    choose_map_action(map_menu(view, pos), "Copy coordinates")
    assert QApplication.clipboard().text() == f"{lat:.7f}, {lon:.7f}"
    choose_map_action(map_menu(view, pos), "Center here")
    assert view.center == pytest.approx((lat, lon), abs=1e-8)
    assert not window.draft_dialog.isVisible() and not window.draft
    view.targets = {"west": view.center}
    menu = map_menu(view, view.rect().center())
    assert menu.actions()[0].text().startswith("Inspect ")
    assert not any("Add FOD" in a.text() for a in menu.actions())
    menu.close()
    view.change_zoom(-2)
    window.locate_site()
    QTest.qWait(250)
    assert view.center == SITE and view._level == level


def test_light_map_preview_without_radio(window):
    w = window
    assert QApplication.palette().color(QPalette.ColorRole.Base).lightness() > 230
    assert not w.submit.isEnabled() and not w.approve.isEnabled()
    w.preview.click()
    assert "finite number for latitude" in w.feedback.text()
    w.coords[0].setText("95")
    w.coords[1].setText("0")
    w.preview.click()
    assert w.runway.center == SITE and "valid latitude" in w.feedback.text()
    w.coords[0].setText("40.25")
    w.preview.click()
    w.tick()
    assert w.runway.center == (40.25, 0.0) and not w.runway.targets
    zoom = w.runway.zoom
    scroll(w.runway, 120)
    assert w.runway.zoom == zoom + 1
    QTest.mousePress(w.runway, Qt.MouseButton.LeftButton, pos=QPoint(28, 28))
    QTest.mouseMove(w.runway, QPoint(68, 28))
    QTest.mouseRelease(w.runway, Qt.MouseButton.LeftButton, pos=QPoint(68, 28))
    assert w.runway.center != w.runway.preview_location == (40.25, 0.0)
    assert w.radio is None


def test_missing_serial_port_is_actionable(window, tmp_path):
    w = window
    # Invalid device path runs the actual transport's open failure on all hosts.
    w.port.setCurrentText(str(tmp_path / "missing" / "serial"))
    w.connect_button.click()
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        w.tick()
        if w.link.text() == "Port unavailable":
            break
        QTest.qWait(20)
    assert w.link.text() == "Port unavailable"
    assert not w.start.isEnabled() and not w.submit.isEnabled()
    w.connect_button.click()
    assert w.link.text() == "Connect…" and w.link_state == "Disconnected" and w.open_logs.isEnabled()
    records = [
        json.loads(line) for line in (w.log_folder / "events.jsonl").read_text().splitlines()
    ]
    assert "port_unavailable" in {row["event"] for row in records}


def test_session_controls_and_reported_queue(window, monkeypatch):
    w = window
    sent = []
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda self, topic, msg: sent.append((topic, msg)) or 1)
    w.port.setCurrentText("fixture")
    w.connect_button.click()
    w.radio.ready = True
    w.tick()

    def fill_start():
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, QDialog)
        for field, value in zip(dialog.findChildren(QLineEdit), ("UGV-1", "test", "1", "2", "90")):
            field.setText(value)
        dialog.accept()

    QTimer.singleShot(0, fill_start)
    w.start.click()
    w.tick()
    assert sent[-1][1].command == "start" and not w.submit.isEnabled()
    w.start.click()
    assert sent[-1][1].session_id == sent[0][1].session_id
    st = w.station

    def receive(active="", queued=(), scanned=False):
        msg = w.codec.types["SessionStatus"](
            w.codec.stamp(),
            st.session,
            "working",
            active,
            list(queued),
            scanned,
            0,
            0,
            "NAVIGATION_MODE",
            "",
        )
        w.radio.receive(8, w.codec.encode(msg))
        w.tick()

    receive()
    for field, value in zip(w.coords, ("40.2", "-83.0", "200")):
        field.setText(value)
    assert not w.submit.isEnabled()
    w.preview.click()
    w.submit.click()
    target = sent[-1][1].mission_id
    w.radio.event("ack", topic=5, wire_id=1)
    w.radio.event("nack", topic=7, wire_id=1)
    w.tick()
    assert "Radio ACK" not in w.timeline.toPlainText()
    w.radio.event("ack", topic=7, wire_id=1)
    w.radio.event("ack", topic=7, wire_id=1)
    receive(target, ["onboard-2"])
    assert w.timeline.toPlainText().count("Radio ACK") == 1
    assert "UGV accepted" in w.timeline.toPlainText() and "Active" in w.timeline.toPlainText()
    w.tasks.selectRow(1)
    assert (
        "UGV accepted" in w.timeline.toPlainText() and "Radio ACK" not in w.timeline.toPlainText()
    )
    receive("onboard-2", [target])
    assert w.tasks.item(w.tasks.currentRow(), 0).text() == "onboard-2"
    receive(target, ["onboard-2"])
    assert w.timeline.toPlainText().count("Active") == 1
    assert w.runway.targets == {target: (40.2, -83.0)} and w.runway.active == target
    assert w.tasks.item(1, 0).text() == "onboard-2" and w.tasks.item(1, 1).text() == "Queue 1"
    w.locate_row(w.tasks.item(1, 0))
    assert "No mappable coordinates" in w.feedback.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    w.scan.click()
    assert not st.scanning_requested
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    w.scan.click()
    assert sent[-1][1].command == "scan_complete" and not w.submit.isEnabled()
    receive(scanned=True)
    assert w.scan.text() == "Scanning closed"
    assert w.stop_menu.actions()[:2] == [w.abort, w.scan.action]
    w.abort.trigger()
    assert sent[-1][1].command == "abort" and not w.abort.isEnabled()
    assert w.halt.isEnabled()
    w.halt.trigger()
    assert sent[-1][0] == 5 and sent[-1][1].command == "cancel"
    assert not w.halt.isEnabled() and w.radio.ready
    count = len(sent)
    w.halt.trigger()
    assert len(sent) == count
    assert "awaiting robot status" in w.feedback.text()
    w.disconnect()
    assert w.tasks.rowCount() == 0 and not w.runway.targets and w.runway.center == SITE


def test_review_follows_current_evidence_and_keeps_original_resolution(
    layout_window, monkeypatch, tmp_path
):
    import hashlib

    import numpy as np
    from PySide6.QtGui import QImage

    w = layout_window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda *args: 17)
    w.port.setCurrentText("fixture")
    w.connect_button.click()
    w.radio.ready = True
    w.station.start("UGV-1", "bench", (0, 0, 0))
    c = w.codec
    session = w.station.session
    status = c.types["SessionStatus"](
        c.stamp(),
        session,
        "working",
        "fod-1",
        [],
        False,
        0,
        0,
        "OK_TO_MOVE_FORWARD",
        "",
    )
    w.radio.receive(8, c.encode(status))
    image = QImage(320, 240, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    path = tmp_path / "test.jpg"
    assert image.save(str(path))
    raw = path.read_bytes()

    def receive(token, kind, data):
        stamp = c.stamp()
        preview = c.store.types["sensor_msgs/msg/CompressedImage"](
            c.types["Header"](stamp, "optical"),
            "jpeg",
            np.frombuffer(data, dtype=np.uint8),
        )
        msg = c.types["Evidence"](
            stamp,
            session,
            "fod-1",
            token,
            kind,
            stamp,
            "optical",
            "",
            "",
            preview,
            hashlib.sha256(data).hexdigest(),
            "",
            c.types["GeoPoint"](0, 0, 0),
            c.types["Point"](0, 0, 0),
            0.23,
        )
        w.radio.receive(19, c.encode(msg))
        w.tick()

    receive("before", "before", raw)
    assert not w.approve.isEnabled()
    w.resize(1366, 768)
    receive("after", "after", raw)
    QApplication.processEvents()
    assert w.size().toTuple() == (1366, 768)
    # The window manager positions the modal independently of the main window.
    button_rect = w.approve.rect()
    button_rect.moveTopLeft(w.approve.mapTo(w.review_page, button_rect.topLeft()))
    assert w.review_page.rect().contains(button_rect)
    assert w.review_page.height() <= w.height()
    assert (
        w.review_page.isVisible() and w.tabs.currentWidget() == w.map_page and w.approve.isEnabled()
    )
    assert w.inspect.isEnabled() and w.pictures[1].original.size() == image.size()
    assert w.scrim.isVisible() and QApplication.activeModalWidget() is w.review_page
    QTest.keyClick(w.review_page, Qt.Key.Key_Escape)
    assert not w.scrim.isVisible() and not w.station.decisions
    for _ in range(3):
        w.tick()
    assert w.open_review.isVisible() and not w.review_page.isVisible()
    w.open_review.click()
    assert w.review_page.isVisible() and w.open_review.text() == "Open operator review"
    w.later.click()
    w.tick()
    assert not w.scrim.isVisible() and not w.review_page.isVisible()
    w.open_review.click()
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    w.inspect.click()
    receive("new-frame", "after", b"unreadable image")
    assert not w.approve.isEnabled() and w.pictures[1].pixmap().isNull()
    receive("cycle", "cycle_complete", b"")
    assert w.approve.isEnabled() and not w.retry.isEnabled()
    w.approve.click()
    assert not w.approve.isEnabled() and w.station.decisions == {"cycle"}
    assert not w.review_page.isVisible() and not w.scrim.isVisible()


def test_location_marker_and_freshness(window, monkeypatch):
    from types import SimpleNamespace

    import location

    now = time.time_ns()
    clock = [now, time.monotonic_ns()]
    monkeypatch.setattr(
        location,
        "time",
        SimpleNamespace(time_ns=lambda: clock[0], monotonic_ns=lambda: clock[1]),
    )
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.port.setCurrentText("fixture")
    w.connect_button.click()
    w.radio.ready = True

    def emit(ts, lat=0, lon=0, hdg=0):
        utc = w.codec.types["Time"](*divmod(ts, 10**9))
        msg = w.codec.types["RobotLocation"](utc, lat, lon, hdg)
        w.radio.receive(20, w.codec.encode(msg))
        w.tick()

    for ts in (now - 10**9, now + 1_000_000_001):
        emit(ts)
        assert w.runway.robot is None
    emit(now + 700_000_000)
    assert w.runway.robot == (0, 0, 0) and w.runway.center == (0, 0)
    assert w.locate.isEnabled() and w.runway.preview_location is None
    w.runway.preview(40, -83)
    clock[0] += 10**9
    for delta, lat, lon, h in [
        (0, 1, 3, 10),
        (10**9, 900000001, 0, 0),
        (10**9, 0, 1800000001, 0),
        (10**9, 0, 0, 36000),
    ]:
        emit(now + delta, lat, lon, h)
        assert w.runway.robot == (0, 0, 0)
    emit(clock[0], -10000000, 1799999999, 65535)
    assert w.runway.robot == (-1, 179.9999999, None)
    assert w.runway.center == (40, -83) and "unavailable" in w.robot_caption.text()
    w.locate.click()
    assert w.runway.center == w.runway.robot[:2]
    clock[1] += 3_100_000_000
    w.tick()
    assert w.runway.robot is None and not w.locate.isEnabled() and "stale" in w.robot_caption.text()
    clock[0] += 4_000_000_000
    emit(clock[0], 899999999, 0, 35999)
    assert w.runway.robot is None and "89.9999999" in w.robot_caption.text()
    w.disconnect()
    assert w.runway.robot is None


def test_copy_diagnostics_without_radio(window):
    window.port.setCurrentText("COM14")
    window.copy_info.click()
    text = QApplication.clipboard().text()
    for value in (
        window.build,
        f"Wire map v{gs.WIRE_MAP_VERSION}",
        "Port: COM14",
        "Disconnected",
        "no connection yet",
    ):
        assert value in text
    assert window.radio is None


def test_jetson_instruments_and_stale_app_controls(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    sent = []
    monkeypatch.setattr(gs.Radio, "send", lambda self, topic, msg: sent.append(msg) or 1)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    msg = w.codec.types["FieldStatus"](w.codec.stamp(), "", "", "idle", "", 75, 1, False, 0, 0)
    msg.stamp.sec += 2
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    w.sim_button.click()
    assert "Sync both clocks" in w.job_label.text() and not w.launch_app.isEnabled()
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    records = [json.loads(line) for line in (w.log_folder / "events.jsonl").read_text().splitlines()]
    warnings = [row for row in records if row["event"] == "status_rejected"]
    assert len(warnings) == 1 and warnings[0]["age_ms"] < -200
    w.field_button.click()
    assert not w.start.isEnabled()
    msg.stamp.sec, msg.stamp.nanosec = divmod(time.time_ns() + 700_000_000, 10**9)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert not w.status_warning
    assert not w.start.isEnabled() and not w.launch_app.isEnabled()
    assert [widget.text() for widget in w.instruments] == ["75%", "Active", "—"]
    w.sim_button.click()
    assert not sent and w.launch_app.isEnabled() and not w.start.isEnabled()
    w.seed.setText("4294967296")
    w.launch_app.click()
    assert not sent
    w.seed.clear()
    w.launch_app.click()
    assert len(sent) == 1 and 0 <= int(sent[0].scenario) <= 4294967295 and not sent[0].wait_timeout
    assert not w.launch_app.isEnabled() and not w.stop_app.isEnabled()
    msg.job_id, msg.state = sent[0].request_id, "running"
    msg.stamp.sec, msg.stamp.nanosec = divmod(time.time_ns() + 700_000_000, 10**9)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert w.stop_app.isEnabled() and not w.launch_app.isEnabled()
    w.app_received -= 4
    w.tick()
    assert not w.launch_app.isEnabled() and not w.stop_app.isEnabled()
    assert [widget.text() for widget in w.instruments] == ["—"] * 3
    w.disconnect()


def test_demo_site_only_changes_map_view(window):
    window.coords[0].setText("40")
    window.site_action.trigger()
    assert window.runway.center == (27.517888, -82.084153)
    assert window.runway.robot is None and window.runway.preview_location is None
    assert not window.runway.targets and window.coords[0].text() == "40"
    assert window.station is None and window.radio is None


def test_offline_replay_and_controls(window, monkeypatch):
    monkeypatch.setattr(gs, "Radio", lambda *args: pytest.fail("Replay opened a serial connection"))
    checked = []

    def inspect():
        dialog = QApplication.activeModalWidget()
        try:
            assert isinstance(dialog, gs.DemoReplay)
            dialog.play.click()
            assert not dialog.timer.isActive()
            dialog.slider.setValue(dialog.slider.maximum())
            assert dialog.phase.text() == "Mission complete at base"
            assert dialog.play.text() == "Replay" and not dialog.grab().isNull()
            dialog.play.click()
            assert dialog.slider.value() == 0 and dialog.timer.isActive()
            checked.append(True)
        finally:
            dialog.accept()

    QTimer.singleShot(0, inspect)
    window.demo_button.trigger()
    assert checked and window.radio is None and window.station is None


def test_health_colors_and_stale_reset(window, monkeypatch):
    panel = window.health_panel
    assert not panel.isVisible() and window.health_summary.text() == "Awaiting system status"
    tools = next(a.menu() for a in window.menuBar().actions() if a.text() == "&Tools")
    toggle = next(a for a in tools.actions() if a.text() == "System health")
    window.tabs.setCurrentWidget(window.fsm_panel)
    toggle.trigger()
    assert panel.isVisible() and isinstance(panel.window(), QDialog)
    assert window.tabs.currentWidget() is window.fsm_panel
    toggle.trigger()
    assert not panel.isVisible()
    toggle.trigger()
    close = next(b for b in window.findChildren(QPushButton)
                 if b.accessibleName() == "Close system health")
    QTest.mouseClick(close, Qt.MouseButton.LeftButton)
    assert not panel.isVisible() and not toggle.isChecked()
    window.health_details.click()
    assert panel.isVisible() and toggle.isChecked()
    window.restore_layout()
    assert not panel.isVisible() and not window.health_details.isChecked()
    kind = window.codec.types["FieldStatus"]
    msg = kind(
        window.codec.stamp(),
        "",
        "",
        "idle",
        "",
        15,
        1,
        True,
        0,
        (1 << kind.NAV2) | (2 << kind.ODOMETRY) | (3 << kind.GNSS),
    )
    assert len(panel.rows) == 25 and panel.columnCount() == 4
    camera = panel.rows["Camera"].row()
    assert panel.isRowHidden(camera)
    group = panel.categories["Perception"][0]
    group.click()
    assert not panel.isRowHidden(camera)
    now = time.time()
    panel.observed["Camera"] = now - 5
    monkeypatch.setattr(time, "time", lambda: now)
    panel.display("Radio ready", msg)
    assert panel.item(camera, 2).text() == "5 seconds ago"
    monkeypatch.setattr(time, "time", lambda: now + 4)
    panel.display("Radio ready", msg)
    assert panel.item(camera, 2).text() == "9 seconds ago"
    group.click()
    assert panel.isRowHidden(camera)
    panel.observed.pop("Camera")
    panel.display("Radio ready", msg)
    assert panel.rows["Radio"].text() == "Ready"
    assert [panel.rows[n].data(Qt.ItemDataRole.UserRole) for n in ("Nav2", "Odometry", "GNSS", "Cleaning")] == [
        1,
        2,
        3,
        0,
    ]
    assert panel.summary() == "Check E-stop, GNSS, Battery, Odometry"
    panel.display("Link lost", None)
    assert panel.rows["Radio"].data(Qt.ItemDataRole.UserRole) == 3
    assert all(w.data(Qt.ItemDataRole.UserRole) == 0 for n, w in panel.rows.items() if n != "Radio")


def test_fsm_tab_follows_radio_and_clears_on_loss(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    panel = w.fsm_panel
    w.tabs.setCurrentWidget(panel)
    kind = w.codec.types["FieldStatus"]
    codes = {getattr(kind, k) for k in dir(kind) if k.startswith("FSM_") and k != "FSM_UNKNOWN"}
    assert set(panel.states) == codes

    def sample(code):
        msg = kind(w.codec.stamp(), "", "", "idle", "", -1, -1, True, code, 0)
        w.radio.receive(24, w.codec.encode(msg))
        w.tick()
        return msg

    w.tick()
    assert panel.current.text() == "Radio standby" and panel.chart.active == "STANDBY_MODE"
    assert panel.chart.inferred and "awaiting onboard" in panel.detail.text()
    sample(kind.FSM_STANDBY_MODE)
    assert panel.current.text() == "Standby" and not panel.chart.inferred
    scale = panel.chart.transform().m11()
    scroll(panel.chart.viewport(), 120)
    assert panel.chart.transform().m11() == pytest.approx(scale * 1.25)
    old = sample(kind.FSM_CLEANING_MODE)
    assert panel.chart.transform().m11() == pytest.approx(scale * 1.25)
    scroll(panel.chart.viewport(), -120)
    assert panel.chart.transform().m11() == pytest.approx(scale)
    panel.fit.click()
    assert not panel.follow.isChecked()
    panel.follow.click()
    sample(kind.FSM_OK_TO_MOVE_FORWARD)
    w.radio.receive(24, w.codec.encode(old))
    w.tick()
    assert panel.current.text() == "Operator review" and "OK_TO_MOVE_FORWARD" in panel.detail.text()
    assert panel.chart.active == "OK_TO_MOVE_FORWARD"
    assert panel.chart.renderer.elementExists(panel.chart.active)
    assert all(panel.chart.renderer.elementExists(state) for _, state in panel.states.values())
    panel.follow.click()
    assert not panel.chart.follow and panel.chart.active == "OK_TO_MOVE_FORWARD"
    panel.follow.click()
    sample(250)
    assert "Unknown state 250" in panel.detail.text()
    sample(kind.FSM_HALTED)
    assert panel.current.text() == "Halted"
    w.app_received -= 4
    w.tick()
    assert panel.current.text() == "FSM unavailable"
    assert panel.chart.active is None
    sample(kind.FSM_REPOSITIONING_MODE)
    w.radio.ready = False
    w.tick()
    assert panel.current.text() == "FSM unavailable"


def test_workspace_map_selection_and_shared_actions(window, monkeypatch):
    w = window
    w.site_action.trigger()
    w.runway.targets["fod-west"] = w.runway.center
    w.update_targets(
        SimpleNamespace(
            queue=["fod-west"], targets={}, timeline={}, final_reports=set(), last_status=0
        ),
        "",
    )
    w.tasks.clearSelection()
    QTest.mouseClick(w.runway, Qt.MouseButton.LeftButton, pos=w.runway.rect().center())
    assert w.tasks.selectedItems()[0].text() == "fod-west"
    QTest.mouseClick(w.runway, Qt.MouseButton.LeftButton, pos=QPoint(20, 40))
    assert not w.draft_dialog.isVisible()
    choose_map_action(map_menu(w.runway, QPoint(20, 40)), "Add FOD here…")
    assert w.draft_dialog.isVisible()
    assert all(field.text() for field in w.coords[:2])
    assert w.draft is not None and not w.submit.action.isEnabled()
    w.preview.click()
    assert w.draft is not None
    w.coords[2].setText("2")
    assert w.draft is None
    w.draft_dialog.close()
    w.runway.targets = {"a": (15, 179.999), "b": (15.001, -179.999)}
    w.fit_targets()
    assert abs(w.runway.center[1]) > 179.9
    for point in w.runway.targets.values():
        assert w.runway.rect().contains(w.runway.screen_point(point).toPoint())
    w.tabs.setCurrentWidget(w.fsm_panel)
    w.restore_layout()
    assert w.tabs.currentWidget() is w.map_page
    mission = next(m.menu() for m in w.menuBar().actions() if m.text() == "&Mission")
    assert mission.actions() == [w.start.action, w.add_target.action, w.scan.action, w.halt, w.abort]
    for action in mission.actions():
        assert not action.isEnabled()
    assert w.station is None


def test_recording_and_evidence_export(window, tmp_path):
    from zipfile import ZipFile

    from session_files import JournalReplay, export_evidence

    log = Journal(tmp_path)
    log.log("connect", "bench")
    log.start -= 1
    log.log("location", "UGV position", pose=[27.5, -82, 45])
    log.log("plan", "Nav2 display waypoints", points=[[27.5, -82], [27.51, -82.01]])
    log.log(
        "sent",
        "FOD",
        topic=7,
        message={
            "mission_id": "fod-1",
            "location": {"latitude": 27.51, "longitude": -82.01},
        },
    )
    log.start -= 4
    log.log("track_clear", "Operator cleared displayed GPS track")
    log.log("fsm_sample", "NAVIGATION_MODE")
    log.close()
    dialog = JournalReplay(log.folder / "events.jsonl", window)
    dialog.slider.setValue(1100)
    assert len(dialog.map.tracks.plan) == 2 and len(dialog.map.tracks.fixes) == 1
    assert dialog.map.robot == (27.5, -82, 45) and "fod-1" in dialog.map.targets
    dialog.slider.setValue(dialog.slider.maximum())
    assert not dialog.map.tracks.fixes and dialog.map.tracks.plan
    assert dialog.map.robot is None and "NAVIGATION_MODE" in dialog.log.toPlainText()
    dialog.slider.setValue(0)
    assert not dialog.map.targets and dialog.map.robot is None
    dialog.close()
    assert window.radio is None
    (log.folder / "ignore.txt").write_text("local note")
    (log.folder / "evidence" / "test.jpg").write_bytes(b"preview")
    dest = tmp_path / "session.zip"
    export_evidence(log.folder, dest)
    with ZipFile(dest) as bundle:
        assert set(bundle.namelist()) == {
            "events.jsonl",
            "console.log",
            "evidence/test.jpg",
        }
        assert bundle.read("events.jsonl") == (log.folder / "events.jsonl").read_bytes()
    bad = tmp_path / "broken.jsonl"
    bad.write_text("{}\n")
    with pytest.raises(ValueError, match="line 1"):
        JournalReplay(bad, window)


def test_route_overlay_replaces_expires_and_clear_is_local(window, monkeypatch):
    import numpy as np

    from map_tracks import PLAN_TTL_NS

    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(
        gs.Radio, "send", lambda *args: pytest.fail("Map tools transmitted a command")
    )
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    data = np.array([400000000, -830000000, 400000050, -830000100], dtype=np.int32)

    start_ns = time.time_ns() + 1_000_000

    def receive(offset_ms, values):
        monkeypatch.setattr(time, "time_ns", lambda: start_ns + offset_ms * 1_000_000)
        stamp = w.codec.stamp()
        msg = w.codec.types["PlanPreview"](stamp, values)
        w.radio.receive(25, w.codec.encode(msg))
        w.tick()

    receive(0, data)
    tracks = w.runway.tracks
    assert tracks.plan == ((40.0, -83.0), (40.000005, -83.00001))
    receive(0, data[::-1].copy())
    assert tracks.plan[0] == (40.0, -83.0)
    tracks.fix(time.time_ns(), (40.0, -83.0))
    w.tick()
    w.clear_track.click()
    assert not tracks.fixes and tracks.plan and not w.clear_track.isEnabled()
    receive(100, np.array([1, 2], dtype=np.int32))
    assert tracks.plan[0] == (40.0, -83.0)
    receive(200, np.array([], dtype=np.int32))
    assert not tracks.plan
    receive(300, data)
    assert tracks.plan
    expiry = start_ns + 300_000_000 + PLAN_TTL_NS
    assert not tracks.expire(expiry)
    assert tracks.expire(expiry + 1) and not tracks.plan
    receive(400, data)
    assert tracks.plan
    w.radio.ready = False
    w.tick()
    assert not tracks.plan


def test_map_advances_sequentially_and_preserves_progress_on_refresh():
    from map_tracks import MapTracks

    route = ((0, 0), (0, 0.00005), (0.000007, 0.00005), (0.000007, 0))
    tracks = MapTracks()
    tracks.replace(1, route)
    tracks.fix(2, (0.000007, 0.000025))  # Close parallel leg, outside outbound corridor.
    assert tracks.segment == 0 and tracks.fraction == 0
    tracks.fix(3, (0, 0.000025))
    assert tracks.segment == 0 and tracks.fraction == pytest.approx(0.5)
    tracks.fix(4, (0, 0.000020))  # A noisy step backwards cannot re-grow the route.
    tracks.replace(5, route)
    assert tracks.fraction == pytest.approx(0.5)
    tracks.fix(6, route[1])
    assert tracks.segment == 1 and tracks.ahead[1:] == route[2:]
    tracks.fixes.clear()
    tracks.fix(7, route[2])
    tracks.fix(8, route[3])
    assert not tracks.ahead and tracks.plan == route
    tracks.replace(9, route)
    assert not tracks.ahead
    tracks.replace(10, tuple(reversed(route)))
    assert tracks.ahead and tracks.segment == 0

    wrapped = MapTracks()
    wrapped.replace(1, ((0, 179.99999), (0, -179.99999)))
    wrapped.fix(2, (0, 180))
    assert wrapped.fraction == pytest.approx(0.5)
    assert abs(wrapped.ahead[0][1]) == pytest.approx(180)
    wrapped.replace(3, ())
    assert not wrapped.ahead


def test_eastern_clock_and_receive_age(window):
    from datetime import datetime

    from display import eastern

    for date, expected in (("2026-01-01", "07:00:00"), ("2026-07-01", "08:00:00")):
        assert eastern(datetime.fromisoformat(date + "T12:00:00+00:00").timestamp()) == expected
    for elapsed, unit in ((0.42, " ms ago"), (1.25, " s ago")):
        window.last_rx = time.monotonic() - elapsed
        window.tick()
        assert window.last_update.text().endswith(unit)
    assert window.clock.text().endswith(" ET")


def test_replay_scrub_restores_remaining_route(window, tmp_path):
    from session_files import JournalReplay

    route = [[30, -82], [30, -81.99995], [30.00005, -81.99995]]
    events = [
        ("plan", {"points": route}),
        ("location", {"pose": [30, -81.99996, 90]}),
        ("location", {"pose": [*route[1], 90]}),
        ("plan", {"points": route}),  # Same plan heartbeat.
        ("track_clear", {}),
        ("location", {"pose": [*route[2], 0]}),
    ]
    path = tmp_path / "events.jsonl"
    with path.open("w") as f:
        for i, (event, fields) in enumerate(events):
            row = dict(
                event=event,
                detail="",
                elapsed_s=i,
                source_ns=i * 10**9,
                utc="2026-11-25T22:00:00Z",
                **fields,
            )
            f.write(json.dumps(row) + "\n")
    replay = JournalReplay(path, window)
    replay.slider.setValue(4000)
    assert replay.map.tracks.segment == 1 and not replay.map.tracks.fixes
    assert replay.map.tracks.ahead[1:] == (tuple(route[2]),)
    replay.slider.setValue(5000)
    assert not replay.map.tracks.ahead
    replay.slider.setValue(1000)
    assert replay.map.tracks.segment == 0 and replay.map.tracks.fraction == pytest.approx(0.8)
    assert replay.map.tracks.ahead[1:] == tuple(map(tuple, route[1:]))
    replay.close()


def test_compact_target_labels_preserve_identity(window):
    w = window
    ids = ["fod-11223344aabb", "fod-11223344bbcc", "onboard-" + "a" * 32]
    st = SimpleNamespace(queue=ids, targets={}, timeline={}, final_reports=set(), last_status=0)
    w.update_targets(st, "")
    for i, raw in enumerate(ids):
        row = w.tasks.item(i, 0)
        assert row.text() == f"FOD {i + 1:02d}" == w.runway.target_name(raw)
        assert row.toolTip() == row.data(Qt.ItemDataRole.UserRole) == raw
        w.select_target(raw)
        assert w.runway.selected == raw
    st.queue = list(reversed(ids))
    w.update_targets(st, "")
    assert w.tasks.item(0, 0).text() == "FOD 03" and w.runway.selected == ids[-1]


def test_fix_pair_can_cross_short_waypoints_but_not_a_telemetry_gap():
    from map_tracks import GPS_GAP_NS, MapTracks

    route = ((0, 0), (0, 0.000005), (0, 0.000010), (0, 0.00005))
    for interval, segment in [(500_000_000, 2), (GPS_GAP_NS + 1, 0)]:
        tracks = MapTracks()
        tracks.replace(1, route)
        tracks.fix(2, route[0])
        tracks.fix(2 + interval, (0, 0.000025))
        assert tracks.segment == segment


def test_satellite_startup_and_layer_switch(window):
    from PySide6.QtCore import QUrlQuery
    from PySide6.QtWidgets import QPushButton

    from runway_map import tile_url

    view = window.runway
    assert view.layer == "Satellite" and view.center == SITE and view.initial_view
    assert view.overview.width() == 2048 and view.overview.height() == 1536
    assert view.robot is None and not view.obstacles and window.link.isVisible()
    center = view.grab().toImage()
    colors = {
        center.pixel(x, y)
        for x in range(50, view.width() - 50, 8)
        for y in range(50, view.height() - 50, 8)
    }
    assert len(colors) > 500
    assert view.zoom == 18
    controls = {b.text(): b for b in window.findChildren(QPushButton, "layerButton")}
    for name in ("Street", "Satellite"):
        controls[name].click()
        assert view.layer == name and controls[name].isChecked() and view.center == SITE
    assert tile_url("Street", 4, 5, 6).path() == "/4/5/6.png"
    assert tile_url("Satellite", 16, 7, 9).path().endswith("/tile/16/9/7")
    adjacent = [
        QUrlQuery(tile_url("Satellite", 18, x, 9)).queryItemValue("bbox").split(",") for x in (7, 8)
    ]
    assert adjacent[0][2] == adjacent[1][0] and adjacent[0][1] == adjacent[1][1]


def test_obstacles_in_connected_preview_only(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda *args: 1)
    w.port.setCurrentText("fixture")
    w.connect_button.click()
    w.radio.ready = True
    w.tick()
    assert not w.runway.obstacles and not w.obstacle_key.isVisible()
    w.station.start("BENCH-test", DEMO_AREA, (0, 0, 0))
    w.tick()
    assert len(w.runway.obstacles) == 3 and w.obstacle_key.isVisible()
    w.fit_route.click()
    img = w.runway.grab().toImage()
    for coord in w.runway.obstacles:
        assert img.pixelColor(w.runway.screen_point(coord).toPoint()).name() == "#ffc15c"
    w.disconnect()
    assert not w.runway.obstacles and not w.obstacle_key.isVisible()


def test_obstacles_follow_demo_session_in_recording(window, tmp_path):
    from session_files import JournalReplay

    points = demo_obstacles(DEMO_AREA, "BENCH-test")
    assert len(points) == 3
    assert points[0] == (SITE[0] + 0.65e-5, SITE[1] + 2.6e-5)
    assert not demo_obstacles(DEMO_AREA, "UGV-1") and not demo_obstacles("field", "BENCH-test")
    log = Journal(tmp_path)
    log.log("connect", "connected")
    log.start -= 1
    log.log(
        "sent",
        "start",
        topic=5,
        message={
            "command": "start",
            "area_of_interest": DEMO_AREA,
            "assigned_callsign": "BENCH-test",
        },
    )
    log.start -= 2
    log.log("disconnect", "disconnected")
    log.close()
    dialog = JournalReplay(log.folder / "events.jsonl", window)
    for ms, expected in [(0, ()), (2000, points), (dialog.slider.maximum(), ()), (2000, points)]:
        dialog.slider.setValue(ms)
        assert dialog.map.obstacles == expected
        if expected:
            dialog.map.fit_targets()
            assert all(
                dialog.map.rect().contains(dialog.map.screen_point(pt).toPoint()) for pt in expected
            )
    dialog.close()


def test_disabled_menu_text_is_visibly_lighter(window):
    from PySide6.QtWidgets import QMenu

    menu = QMenu(window)
    enabled = menu.addAction("Mission command")
    disabled = menu.addAction("Mission command")
    disabled.setEnabled(False)
    menu.ensurePolished()
    menu.resize(menu.sizeHint())
    image = menu.grab().toImage()

    def darkest_text(action):
        area = menu.actionGeometry(action).adjusted(4, 2, -4, -2)
        return min(
            image.pixelColor(x, y).lightness()
            for x in range(area.left(), area.right())
            for y in range(area.top(), area.bottom())
        )

    assert darkest_text(disabled) >= darkest_text(enabled) + 45
    assert not window.fit_route.action.isEnabled()


def test_killed_tile_worker_preserves_map_and_radio(window, monkeypatch):
    from pathlib import Path

    from PySide6.QtCore import QUrl

    import runway_map

    view = window.runway
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda *args: pytest.fail("Map sent a radio command"))
    window.port.setCurrentText("fixture")
    window.connect_radio()
    window.radio.ready = True
    window.tick()
    station = window.station
    overview = Path(runway_map.__file__).parent / "demo/site-overview.jpg"
    monkeypatch.setattr(runway_map, "tile_url", lambda *args: QUrl.fromLocalFile(str(overview)))
    scroll(view, -120)
    key = ("Satellite", 17, 35646, 55108)
    view.wanted.add(key)
    view.fetch_visible()
    assert view.worker.waitForStarted(5000)
    view.worker.kill()
    assert view.worker.waitForFinished(5000)
    assert key in view.failed and not view.pending and view.batch is None
    window.tick()
    assert window.station is station and window.radio.ready
    assert not view.overview.isNull() and view.zoom == 17
    scroll(view, 120)
    assert view.zoom == 18

def test_sim_samples_use_separate_map_and_chart(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    status = w.codec.types["FieldStatus"]
    stamp = w.codec.stamp()
    ms = stamp.sec * 1000 + stamp.nanosec // 1_000_000
    row = [ms, status.FSM_NAVIGATION_MODE, 150, -50, 45, 2, 300, -75]
    msg = status(stamp, "a"*32, "nav2-demo", "running", "sim1:"+json.dumps(row),
                 -1, -1, False, status.FSM_BRING_UP_SYSTEM, 0)
    msg.detail += '|q1:[1,["fod-1","fod-2"]]'
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    view = w.sim_view
    assert w.map_page.currentWidget() is w.field_map
    assert w.fsm_panel.chart.active == "BRING_UP_SYSTEM"
    w.sim_button.click()
    assert w.map_page.currentWidget() is view and view.plot.trace["target"] == (3, -.75)
    assert view.plot.trace["fixes"][-1][1:] == (1.5, -.5, 45)
    assert w.runway.robot is None and not w.runway.tracks.fixes
    assert w.fsm_panel.chart.active == "NAVIGATION_MODE"
    assert view.phase.text() == "Live · Navigation mode"
    assert w.sim_tasks.item(1, 0).text() == "fod-2" and w.sim_tasks.item(1, 1).text() == "Active"
    assert "Controller queue" in w.sim_queue_info.text()
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    w.field_button.click()
    assert w.sim_button.isChecked() and w.simulation
    sent = []
    monkeypatch.setattr(w.radio, "send", lambda topic, cmd: sent.append(cmd) or 1)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    w.field_button.click()
    assert w.simulation and sent[-1].operation == "stop" and sent[-1].request_id == msg.job_id
    msg.stamp, msg.state, msg.detail = w.codec.stamp(), "stopped", ""
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert not w.simulation and w.fsm_panel.chart.active == "BRING_UP_SYSTEM"
    msg.detail = "sim1:" + json.dumps([ms+1, 4, 9999999, 50, 0, 0])
    assert not view.accept(msg, (ms+2)*1_000_000)
    w.app_received -= 4
    w.tick()
    assert view.plot.show_robot and view.plot.historical and w.fsm_panel.chart.active is None
    w.disconnect()
    w.set_workspace(True)
    assert w.fsm_panel.chart.active == "NAVIGATION_MODE" and w.fsm_panel.chart.inferred
    assert "Last known" in view.phase.text() and "last known" in w.sim_queue_info.text()
    assert w.sim_tasks.rowCount() == 2
    w.connect_radio()
    assert not view.plot.trace["fixes"] and w.sim_tasks.rowCount() == 0
    assert not w.fsm_panel.chart.active and w.sim_queue_info.text() == "Awaiting a queue report"



def test_workspace_switch_preserves_navigation_and_field_authority(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    sent = []
    monkeypatch.setattr(gs.Radio, "send", lambda self, topic, msg: sent.append(topic) or 1)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    w.tabs.setCurrentWidget(w.fsm_panel)
    w.sim_button.click()
    assert w.tabs.currentWidget() is w.fsm_panel
    assert w.map_page.currentWidget() is w.sim_view and w.mission_menu.menuAction().isVisible() is False
    assert w.fsm_panel.chart.active is None
    w.start_session()
    w.confirm("cancel", "Halt")
    assert not sent
    w.field_button.click()
    w.station.session, w.station.state = "active-field", "working"
    w.tick()
    assert not w.sim_button.isEnabled()
    w.set_workspace(True)
    assert not w.simulation and w.map_page.currentWidget() is w.field_map
    assert not sent and w.radio.ready


def test_running_job_with_stale_pose_never_shows_it_as_live(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    w.set_workspace(True)
    status = w.codec.types["FieldStatus"]
    stamp = w.codec.stamp()
    ms = stamp.sec * 1000 + stamp.nanosec // 1_000_000
    msg = status(stamp, "b"*32, "nav2-demo", "running",
                 f'sim1:[{ms-2250},7,125,-50,85,1]|q1:[0,["fod-2"]]',
                 -1, -1, False, 0, 0)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert w.sim_view.phase.text() == "Live · Navigation mode"
    monkeypatch.setattr(time, "time_ns", lambda: (ms + 1000) * 1_000_000)
    w.tick()
    assert w.app_fresh() and w.sim_view.plot.historical
    assert "Telemetry stale" in w.sim_view.detail.text()
    assert w.fsm_panel.chart.active == "NAVIGATION_MODE" and w.fsm_panel.chart.inferred
    msg.stamp = w.codec.stamp()
    msg.state = "paused"
    msg.detail = f'sim1:[{ms+1000},7,125,-50,85,0]|q1:[-1,[]]'
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert w.sim_view.phase.text() == "Paused · Navigation mode" and not w.sim_view.plot.historical
    assert w.sim_tasks.rowCount() == 0 and w.sim_queue_info.text() == "No targets queued"
    msg.job_id, msg.state, msg.detail = "a"*32, "running", ""
    msg.stamp.nanosec += 1
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert not w.sim_view.plot.trace["fixes"] and w.fsm_panel.chart.active is None
    assert w.sim_view.phase.text() == "Waiting for first FSM sample"
    assert w.sim_queue_info.text() == "Awaiting a queue report"


def test_sim_queue_uses_order_and_selection_from_the_same_sample(window):
    view = window.sim_view
    ident = "onboard-" + "a" * 32
    assert view.parse_queue(json.dumps([1, [ident, "fod-4"]]), 2) == ((ident, False), ("fod-4", True))
    assert view.parse_queue("[-1,[]]", 0) == ()
    for invalid in ('[2,["a","b"]]', '[true,["a","b"]]', '[0,["a","a"]]',
                    '[-1,["a","bad|id"]]', '[0,["a"]]'):
        assert view.parse_queue(invalid, 2) is None


def test_simulation_layout_is_bounded_and_reset_per_job(window):
    view = window.sim_view
    data = [4294967295, [[1, 2, 3, 4]] * 3, [[10, -30]] * 3]
    for value in ([True, *data[1:]], [0, [], data[2]], [0, [[-900, 0, 2, 3]]*3, data[2]]):
        assert not view.accept_scene("scene1:" + json.dumps(value))
    assert view.accept_scene("scene1:" + json.dumps(data))
    assert view.seed == 4294967295 and view.plot.targets[0] == [.1, -.3]
    assert not view.accept_scene("scene1:" + json.dumps([42, *data[1:]]))
    view.reset()
    assert view.seed is None and not view.plot.targets and not view.plot.barriers



def test_sim_map_obstacles_share_track_projection(window):
    window.sim_button.click()
    plot = window.sim_view.plot
    plot.setFixedSize(600, 480)
    plot.bounds = [-8, 8, -8, 8]
    plot.barriers = [[-6, 3, -4, 5], [3, -5, 5, -3]]
    image = plot.grab().toImage()
    # At 25 px/m, (-5,+4) and (+4,-4) land on opposite sides of base.
    ratio = image.devicePixelRatio()
    for x, y in ((175, 140), (400, 340)):
        assert image.pixelColor(round(x * ratio), round(y * ratio)).name() == "#ded0b8"
    assert image.pixelColor(round(305 * ratio), round(245 * ratio)).name() != "#ded0b8"


def test_field_recording_stop_health_and_playback(window, monkeypatch):
    import base64
    import gzip

    from session_files import JournalReplay

    w = window
    sent = []
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda self, topic, msg: sent.append((topic, msg)) or 1)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    status = w.codec.types["FieldStatus"]
    ages = [0, 1, 1, 1, -1, -1, 0, -1, 1, 0, 0]
    msg = status(w.codec.stamp(), "", "", "idle", "|h1:"+json.dumps(
        [ages, 25, 159, 3, "stale or missing scan"]), 88, 0, True, status.FSM_BRING_UP_SYSTEM, 0)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    assert w.record_button.isVisible() and w.trigger_estop.isEnabled()
    assert w.health_panel.values["Odometry"] == "0.25 m/s"
    assert "stale or missing scan" in w.health_panel.values["Mission FSM"]
    w.record_button.click()
    assert w.journal.recording and w.record_button.text() == "Stop recording"
    actual = b"\x00raw serial\xff"
    w.radio.transport.observe("rx", actual)
    w.station.start("UGV-1", "fixture", (0., 0., 0.))
    w.station.state = "working"
    w.tick()
    w.field_pause.click()
    assert sent[-1][1].command == "pause"
    w.station.state = "paused"
    w.tick()
    w.field_pause.click()
    assert sent[-1][1].command == "continue"
    QTest.mouseClick(w.stops, Qt.MouseButton.LeftButton, pos=QPoint(10, w.stops.height()//2))
    assert sent[-1][1].command == "stop" and all(topic == 5 for topic, _ in sent)
    w.trigger_estop.trigger()
    assert sent[-1][0] == 21 and sent[-1][1].operation == "trigger"

    w.event_line("Command queued", source="GS")
    w.event_line("Collector reporting", source="UGV")
    w.source_filters["UGV"].setChecked(False)
    assert "Collector reporting" not in w.log.toPlainText() and "Command queued" in w.log.toPlainText()
    w.source_filters["GS"].setChecked(False)
    assert not w.log.toPlainText()
    w.source_filters["UGV"].setChecked(True)
    assert "Collector reporting" in w.log.toPlainText() and "Command queued" not in w.log.toPlainText()
    w.journal.log("sim_preview", 'sim1:[1234,7,20,30,90,1]|q1:[0,["fod-5"]]', job_id="job")
    w.journal.log("app_status", "Simulation finished", job_id="job", state="finished")
    w.record_button.click()
    path = w.journal.record_path
    with gzip.open(path, "rt") as clip:
        rows = [json.loads(line) for line in clip]
    assert rows[0]["event"] == "record_start" and rows[-1]["event"] == "record_stop"
    chunk, = [r for r in rows if r["event"] == "serial"]
    assert chunk["direction"] == "rx" and base64.b64decode(chunk["data"]) == actual
    assert all(isinstance(r["utc_ns"], int) for r in rows)
    playback = JournalReplay(path, w)
    assert [playback.speed.itemData(i) for i in range(5)] == [.5, 1, 2, 5, 20]
    playback.seek(5)
    assert playback.views.currentWidget() is playback.sim and playback.sim.plot.trace["fixes"][-1][1:] == (.2,.3,90)
    assert playback.sim.plot.show_robot and playback.sim.plot.historical
    assert "Last known" in playback.sim.detail.text()
    assert any("fod-5 (active)" in line for line in playback.events)
    assert "Record stop" in playback.current_event.text()
    playback.seek(-5)
    assert playback.slider.value() == 0
    playback.close()


def test_lynx_snapshot_over_status_channel(window, monkeypatch):
    w = window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    status = w.codec.types["FieldStatus"]
    data = {"b": [3609, 413, 239, 1], "c": [1, 445], "i": [13, -11, 1117],
            "w": [0, 0, 0, 0], "v": [0, 0, 4, 0], "d": [3, 35],
            "o": [0, 0, -1043, 0], "s": [21, 49, 21, 30],
            "p": [0, 1, 1, 0, 1], "joy": [2], "ekf": [1]}
    msg = status(w.codec.stamp(), "", "", "idle", "|l1:" + json.dumps(data),
                 42, 1, False, status.FSM_BRING_UP_SYSTEM, 17414)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    panel = w.health_panel
    assert panel.rows["Charger"].text() == "Charging"
    assert panel.rows["Joystick"].text() == "Error"
    assert panel.rows["EKF monitor"].text() == "Warning"
    assert panel.values["Power I/O"] == "On · Digital, Motor, Plug"
    assert panel.rows["Motor driver"].text() == "Fault"
    assert "Motor read" in panel.values["Motor driver"]
    assert "36.09 V" in panel.values["Battery pack"]
    assert panel.rows["E-stop"].text() == "Active"
    assert not w.start.isEnabled()
    w.health_details.click()
    assert panel.isRowHidden(panel.rows["Charger"].row())
    w.copy_health.click()
    lines = QApplication.clipboard().text().splitlines()
    assert len(lines) == len(panel.rows) + 2
    assert any(line.startswith("Lynx\tCharger\tCharging\t") and line.endswith("4.45 A") for line in lines)
    assert any("Motor read" in line for line in lines)
    assert panel.isVisible() and panel.isRowHidden(panel.rows["Charger"].row())
    panel.observed["Charger"] -= 9
    panel.display("Radio ready", msg)
    assert panel.rows["Charger"].text() == "Stale" and panel.values["Charger"] == "—"
    panel.lynx_sample({"i": [True, 1, 2], "w": [None], "other": 1}, time.time_ns())
    panel.display("Radio ready", msg)
    assert panel.rows["IMU"].text() == "Incomplete"
    assert panel.rows["Motor driver"].text() == "Stale"
    panel.lynx_sample({"d": [3, None], "b": [3609, None, 239, 1]}, time.time_ns())
    panel.display("Radio ready", msg)
    assert panel.rows["Motor driver"].text() == "Fault"
    assert "Motor read" in panel.values["Motor driver"]
    assert panel.rows["Battery pack"].text() == "Incomplete"
    assert panel.values["Battery pack"] == "36.09 V · 23.9 °C"
    panel.display("Radio ready", None)
    panel.display("Radio ready", msg)
    assert panel.rows["Motor driver"].text() == "Stale"
    assert panel.values["Battery pack"] == "—"
    panel.reset_observations()
    panel.display("Disconnected", None)
    assert panel.values["Battery pack"] == "—"


def test_router_map_only(window):
    w = window
    panel = w.health_panel
    status = w.codec.types["FieldStatus"]
    msg = status(w.codec.stamp(), "", "", "idle", "", 48, 1, False, 2, 0)
    now = time.time_ns()
    age = panel.item(panel.rows["GNSS"].row(), 2)
    panel.display("Radio ready", msg, now/1e9)
    assert panel.rows["GNSS"].text() == "Position only"
    assert age.text() == "Just now"
    panel.display("Radio ready", msg)
    assert panel.rows["GNSS"].text() == "No report" and age.text() == "—"
    panel.lynx_sample({"g": [2, 9, 87, 182, 51]}, now)
    panel.display("Radio ready", msg)
    assert panel.rows["GNSS"].text() == "Waiting for fix"
    panel.display("Radio ready", msg, now/1e9)
    assert panel.rows["GNSS"].text() == "Map only"
    w.strip.update_field(panel, msg)
    gnss = w.strip.buttons["gnss"]
    assert gnss.text() == "Map · 9 sat" and "HDOP 0.87" in gnss.toolTip()
    assert age.text() == "Just now"
    assert panel.values["GNSS"] == "RUTM50 · 9 sat · HDOP 0.87 · 18.2 m MSL · 0.51 m/s"
    msg.health = 3 << status.GNSS
    panel.display("Radio ready", msg, now/1e9)
    assert panel.rows["GNSS"].text() == "Unhealthy" and age.text() == "—"
    w.strip.update_field(panel, msg)
    assert gnss.text() == "GNSS Unhealthy" and "RUTM50" not in gnss.toolTip()
    msg.health = 0
    panel.lynx_sample({"g": [2, 9, 87, 182, 51]}, now - 9_000_000_000)
    panel.display("Radio ready", msg, now/1e9)
    assert panel.rows["GNSS"].text() == "Stale"
    for row, label in [([0], "No stream"), ([1], "No fix"), ([4], "Stale fix"),
                       ([5], "Input offline"), ([6], "RMC only"), ([7], "GGA only"),
                       ([2, True, 87, 182, 51], "Invalid data")]:
        panel.lynx_sample({"g": row}, now)
        panel.display("Radio ready", msg)
        assert panel.rows["GNSS"].text() == label
    panel.display("Link lost", None)
    assert not panel.router


def test_health_cell_copy(window):
    window.health_details.click()
    panel = window.health_panel
    toggle, summary, _ = panel.categories["Lynx"]
    toggle.click()
    row = panel.rows["GNSS"].row()
    panel.item(row, 3).setText("8 sat · HDOP 0.80 · 25.0 m MSL")
    QApplication.processEvents()

    def copy(widget, pos, expected, refresh=None):
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, pos, widget.mapToGlobal(pos))
        QApplication.sendEvent(widget, event)
        menu = QApplication.activePopupWidget()
        assert menu and [a.text() for a in menu.actions()] == ["Copy"]
        if refresh:
            refresh()
        QTest.keyClick(menu, Qt.Key.Key_Down)
        QTest.keyClick(menu, Qt.Key.Key_Return)
        assert QApplication.clipboard().text() == expected

    copy(toggle, toggle.rect().center(), "Lynx")
    assert toggle.isChecked()
    for cell in [summary, *(panel.item(row, col) for col in range(4))]:
        panel.scrollToItem(cell)
        copy(panel.viewport(), panel.visualItemRect(cell).center(), cell.text().strip(),
             (lambda: cell.setText("updated")) if cell.column() == 3 else None)


def test_field_angles_are_independent(window, monkeypatch):
    w = window
    now = time.time_ns()
    monkeypatch.setattr(time, "time", lambda: now / 1e9)
    sample = {"i": [0, 0, -1558], "o": [0, 0, 230, 60],
              "g": [2, 9, 87, 182, 60], "cog": 1200}
    w.health_panel.lynx_sample(sample, now - 2 * 10**9)
    w.update_location(True)
    assert "-155.8° local · 2 s ago" in w.imu_yaw.text()
    assert w.gnss_course.text().endswith("—")
    monkeypatch.setattr(w.track, "current", lambda: (40, -83, None))
    w.update_location(True)
    assert "120.0° true" in w.gnss_course.text()
    assert w.runway.robot == (40, -83, None)
    w.update_location(False)
    assert all(label.text().endswith("—") for label in (w.imu_yaw, w.gnss_course))
    for bad in ({"i": [0, 0, None], "cog": True}, {"i": [], "cog": 3600},
                {"g": [2, 9, 87, 182, 0], "cog": 500}, {}):
        w.health_panel.lynx_sample(bad, now)
        w.update_location(True)
        assert all(label.text().endswith("—") for label in (w.imu_yaw, w.gnss_course))
    w.health_panel.lynx_sample(sample, now - 8 * 10**9)
    w.update_location(True)
    assert all(label.text().endswith("—") for label in (w.imu_yaw, w.gnss_course))
    monkeypatch.setattr(w.track, "current", lambda: (40, -83, 90.0))
    w.health_panel.lynx_sample(sample, now)
    w.update_location(True)
    assert "90.0° true" in w.robot_caption.text()
    assert w.runway.robot == (40, -83, 90.0)


def test_zoom_controls_and_workspace_layout(layout_window):
    w = layout_window
    for width, height in ((1024, 680), (1440, 900)):
        w.resize(width, height)
        QApplication.processEvents()
        assert w.width() == width and w.height() == height
        assert w.sidebar.geometry().left() > w.tabs.geometry().right()
        assert w.runway.height() >= 195
        assert w.empty_targets.isVisible()
        for widget in (w.imu_yaw, w.gnss_course, w.link, w.field_button, w.sim_button):
            assert widget.isVisible() and widget.width() >= widget.minimumSizeHint().width()

    def zoom(panel, name):
        button, = (b for b in panel.findChildren(QPushButton, "zoom")
                   if b.accessibleName() == name)
        assert button.isVisible() and button.isEnabled()
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)

    level = w.runway.zoom
    zoom(w.field_map, "Map · Zoom in")
    assert w.runway.zoom == level + 1
    zoom(w.field_map, "Map · Zoom out")
    assert w.runway.zoom == level and not w.draft and w.radio is None
    panel = w.fsm_panel
    w.tabs.setCurrentWidget(panel)
    QApplication.processEvents()
    scale = panel.chart.transform().m11()
    zoom(panel, "Diagram · Zoom in")
    assert panel.chart.transform().m11() > scale
    zoom(panel, "Diagram · Zoom out")
    assert panel.chart.transform().m11() == pytest.approx(scale)
    panel.fit.click()
    assert not panel.chart.manual_zoom and not panel.follow.isChecked()
    w.sim_button.click()
    w.tabs.setCurrentWidget(w.map_page)
    assert w.sim_view.isVisible() and not w.runway.isVisible()
    assert w.runway.zoom == level


def test_preferences_and_view_menu(window, tmp_path):
    w = window
    w.settings = gs.QSettings(str(tmp_path / "test.ini"), gs.QSettings.Format.IniFormat)
    w.follow.setChecked(False)

    def save_follow():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(gs.QCheckBox).setChecked(True)
        disconnect = dialog.findChild(gs.QCheckBox, "disconnectRadioSSH")
        assert disconnect.isChecked()
        disconnect.setChecked(False)
        dialog.accept()

    QTimer.singleShot(0, save_follow)
    w.preferences()
    assert w.settings.value("follow", type=bool) and w.follow.isChecked()
    assert not w.settings.value("rfssh/disconnectOnBusy", True, type=bool)
    view = next(a.menu() for a in w.menuBar().actions() if a.text() == "&View")
    for index, action in enumerate(view.actions()[:3]):
        action.trigger()
        assert w.tabs.currentIndex() == index
    w.follow.setChecked(False)
    view.actions()[-1].trigger()
    assert w.tabs.currentWidget() == w.map_page and w.follow.isChecked()


def test_tools_and_help_actions(window, monkeypatch):
    w = window
    menus = {a.text(): a.menu() for a in w.menuBar().actions()}
    tools = {a.text(): a for a in menus["&Tools"].actions()}
    tools["Hardware Setup…"].trigger()
    assert w.hardware.isVisible()
    w.hardware.select("Radio")
    radio_tool = w.strip.details
    assert radio_tool.isVisible() and not w.radio_dialog.isVisible()
    assert [radio_tool.tabs.tabText(i) for i in range(3)] == ["Diagnostics", "GS radio", "Lynx radio"]
    w.hardware.reject()
    w.link.click()
    assert w.radio_dialog.isVisible()
    monkeypatch.setattr(gs.list_ports, "comports", lambda: [
        SimpleNamespace(vid=None, device="system"),
        SimpleNamespace(vid=1, device="USB radio"),
    ])
    w.port.setCurrentText("custom")
    w.refresh.click()
    assert w.port.itemText(0) == "USB radio" and w.port.currentText() == "custom"
    w.radio_dialog.reject()
    tools["Run Tests…"].trigger()
    tests = w.tests_dialog
    assert tests.isVisible()
    tests.reject()
    tools["Run Tests…"].trigger()
    assert w.tests_dialog is tests and tests.isVisible()
    tests.reject()
    messages = []
    for method in ("information", "about"):
        monkeypatch.setattr(QMessageBox, method, lambda _, title, body: messages.append((title, body)))
    for action in menus["&Help"].actions():
        action.trigger()
    assert messages[0][0] == "Operator guide"
    assert w.build in messages[1][1]
    assert w.feedback.text() == "Diagnostics copied."
    assert w.radio is None


def test_recording_file_actions(window, tmp_path, monkeypatch):
    w = window
    journal = Journal(tmp_path)
    journal.log("connect", "test")
    journal.start -= 10
    journal.log("disconnect", "test")
    journal.close()
    w.log_folder = journal.folder
    w.tick()
    opened = []
    monkeypatch.setattr(gs.QDesktopServices, "openUrl", lambda url: opened.append(Path(url.toLocalFile())) or True)
    w.open_logs.action.trigger()
    assert opened == [journal.folder]
    dest = tmp_path / "export.zip"
    monkeypatch.setattr(gs.QFileDialog, "getSaveFileName", lambda *a: (str(dest), ""))
    w.export_action.trigger()
    assert dest.is_file()
    monkeypatch.setattr(gs.QFileDialog, "getOpenFileName",
                        lambda *a: (str(journal.folder / "events.jsonl"), ""))
    results = []

    def playback():
        dialog = QApplication.activeModalWidget()
        try:
            dialog.speed.setCurrentIndex(3)
            dialog.play.click()
            results.append((dialog.timer.isActive(), dialog.speed.currentData()))
            buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
            for name in ("+5 s", "-1 s", "+1 s", "-5 s"):
                buttons[name].click()
                results.append(dialog.slider.value())
        finally:
            dialog.reject()

    QTimer.singleShot(0, playback)
    w.open_recording_action.trigger()
    assert results == [(True, 5), 5000, 4000, 5000, 0]
    assert w.radio is None


def test_staged_update_radio_gate(window, monkeypatch):
    from unittest.mock import Mock
    from PySide6.QtWidgets import QMenu
    import mac_updates

    bridge = Mock()
    bridge.rs_ready.return_value = None
    bridge.rs_tag.return_value = b"v1.0.2"
    bridge.rs_number.return_value = 12
    bridge.rs_link.return_value = 1
    monkeypatch.setattr(mac_updates, "load_bridge", lambda: bridge)
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    menu = QMenu(window)
    updates = window.updates = mac_updates.attach(window, menu, window.link.parent().layout())
    assert updates.button.isHidden()
    updates.check.trigger()
    bridge.rs_check.assert_called_once()
    assert not any("Automatically" in a.text() for a in menu.actions())
    bridge.rs_ready.return_value = b"1.4.2"
    updates.refresh()
    assert not updates.button.isHidden()
    window.port.setCurrentText("fixture")

    def connect_during_prompt(*args):
        window.connect_radio()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", connect_during_prompt)
    updates.install()
    bridge.rs_link.assert_called_with(1)
    updates.refresh()
    assert not updates.check.isEnabled() and not updates.button.isEnabled()
    bridge.rs_install.assert_not_called()
    window.disconnect()
    bridge.rs_link.assert_called_with(0)
    updates.refresh()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.No)
    updates.install()
    bridge.rs_install.assert_not_called()
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.StandardButton.Yes)
    updates.button.click()
    bridge.rs_install.assert_called_once()
    bridge.rs_link.return_value = 0
    with pytest.raises(ValueError, match="installing"):
        window.connect_radio()
    assert window.radio is None and window.journal is None


def test_lidar_stream_teach_and_loss(window, monkeypatch):
    w = window
    sent = []
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    monkeypatch.setattr(gs.Radio, "send", lambda self, topic, msg: sent.append((topic, msg)) or 1)
    w.open_tests()
    assert "scan" not in w.tests_dialog.rows
    w.tests_dialog.reject()
    w.open_lidar()
    tool = w.lidar_dialog
    assert not tool.teach.isEnabled()
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    clock_tick = time.time_ns()
    monkeypatch.setattr(time, "time_ns", lambda: clock_tick)

    def receive(row):
        metadata = "|h1:" + json.dumps([[0]*11, 50, None, 0])
        # Consecutive calls on Windows can return the same wall-clock tick.
        ns = max(time.time_ns(), w.app_stamp + 1, w.track.connected + 1)
        stamp = w.codec.types["Time"](*divmod(ns, 10**9))
        status = w.codec.types["FieldStatus"](stamp, "", "", "idle",
                   "|p1:" + json.dumps(row) + metadata, 88, 0, False, 0, 0)
        w.radio.receive(24, w.codec.encode(status))
        w.tick()
        assert w.app_stamp == ns
        tool.refresh()

    row = ["reporting", False, 60, 20, 2, 10, True, "idle", "", 0]
    receive(row)
    assert tool.metrics["Obstacle flag"].text() == "False"
    assert tool.metrics["Scanner power"].text() == "Unknown"
    assert tool.teach.isEnabled()
    assert w.health_panel.categories["LiDAR"][1].text() == "Reporting · Pico USB"
    assert w.health_panel.rows["Spatial scan"].text() == "No report"
    assert w.health_panel.values["Odometry"] == "0.50 m/s"
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: QMessageBox.StandardButton.Cancel)
    tool.teach.click()
    assert not sent
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: QMessageBox.StandardButton.Yes)
    tool.teach.click()
    tool.confirm()
    assert len(sent) == 1
    topic, msg = sent[0]
    assert (topic, msg.operation, msg.app, msg.scenario) == (21, "lidar-teach", "tim100", "confirmed")
    receive(["paused", None, 5010, 21, 2, 0, False, "teaching", msg.request_id, 5])
    assert "TEACH_OK" in tool.feedback.text() and not tool.teach.isEnabled()
    assert tool.metrics["Obstacle flag"].text() == "—"
    receive(["reporting", True, 40, 22, 3, 1, False, "done", msg.request_id, 31])
    assert "TEACH_DONE" in tool.feedback.text() and tool.metrics["Obstacle flag"].text() == "True"
    receive(["reporting", "False", *row[2:]])
    assert not tool.teach.isEnabled() and tool.metrics["Obstacle flag"].text() == "—"
    receive(row)
    w.app_received -= 10
    tool.refresh()
    assert not tool.teach.isEnabled() and tool.metrics["Obstacle flag"].text() == "—"
    tool.close()


def test_system_ports_are_only_hidden_on_mac(monkeypatch):
    items = [SimpleNamespace(device="/dev/cu."+device, vid=None) for device in
             ("Bluetooth-Incoming-Port", "Bluetooth-Debug", "debug-console", "wlan-debug",
              "usbserial-123", "usbmodem123", "unknown")]
    items.append(SimpleNamespace(device="/dev/tty.debug-console", vid=1027))
    for platform in ("linux", "win32"):
        monkeypatch.setattr(sys, "platform", platform)
        assert gs.visible_ports(items) == items
    monkeypatch.setattr(sys, "platform", "darwin")
    assert gs.visible_ports(items) == items[4:]


@pytest.fixture
def strip_window(layout_window, monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings

    w = layout_window
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.strip.settings = QSettings(str(tmp_path / "strip.ini"), QSettings.Format.IniFormat)
    w.strip.show_all()
    w.resize(1440, 900)
    w.port.setCurrentText("fixture")
    w.connect_radio()
    w.radio.ready = True
    status = w.codec.types["FieldStatus"]
    detail = '|h1:[[0,0,0,0,0,0,0,0,0,0,0],42,200,0]|l1:{"s":[24,46,38,22]}'
    msg = status(w.codec.stamp(), "", "", "idle", detail, 88, 0, True,
                 status.FSM_NAVIGATION_MODE, 0x5555)
    w.radio.receive(24, w.codec.encode(msg))
    w.tick()
    QApplication.processEvents()
    return w


def test_status_strip_passive_traffic_and_reset(strip_window):
    w = strip_window
    strip = w.strip
    engine = w.radio.engine
    engine.bytes_tx, engine.bytes_rx = 300, 1200
    start = time.monotonic()
    strip.previous = (start, 0, 0)
    strip.update_radio(engine, "Radio ready", start + 2)
    assert strip.history[-1][1:] == pytest.approx((1.2, 4.8))
    assert not strip.buttons["traffic"].icon().isNull()
    w.radio.event("ack", topic=7, wire_id=12, turnaround_ms=82.2)
    w.tick()
    assert strip.buttons["ack"].text() == "ACK 82 ms"
    strip.buttons["traffic"].click()
    assert strip.details.isVisible()
    assert strip.readings["Total received"].text() == "1.2 kB"
    assert not engine.ping_replies
    strip.ack = (time.time() - 11, 82)
    w.tick()
    assert strip.buttons["ack"].text() == "ACK —"
    w.disconnect()
    assert strip.details.isVisible() and strip.readings["Connection"].text() == "Disconnected"
    assert all(b.isHidden() for k, b in strip.buttons.items() if k != "clock")
    w.connect_radio()
    assert not strip.history and strip.ack is None
    assert strip.buttons["traffic"].icon().isNull()


def test_status_strip_field_sources_and_age(strip_window):
    w = strip_window
    buttons = w.strip.buttons
    panel = w.health_panel
    assert buttons["speed"].text() == "0.42 m/s"
    assert "CPU 24%" in buttons["pc"].text() and "46°C" in buttons["pc"].text()
    assert buttons["gnss"].text() == "GNSS Healthy"
    buttons["pc"].click()
    assert panel.isVisible() and not panel.isRowHidden(panel.rows["Onboard PC"].row())
    panel.window().close()
    panel.diag_received -= 9
    panel.observed["Onboard PC"] -= 9
    w.tick()
    assert buttons["speed"].text() == "— m/s"
    assert "24%" not in buttons["pc"].text()
    w.app_received -= 4
    w.tick()
    assert buttons["gnss"].text() == "GNSS —"
    w.simulation = True
    w.tick()
    assert all(buttons[k].isHidden() for k in ("speed", "pc", "gnss"))


def test_status_strip_adapts_and_preserves_activity(strip_window):
    w = strip_window
    strip = w.strip
    buttons = strip.buttons
    w.event_line("Long event " * 100)
    for width in (1024, 1440):
        w.resize(width, 800)
        w.tick()
        QApplication.processEvents()
        assert w.width() == width
        assert strip.event.width() >= 150
        assert buttons["age"].isVisible() and buttons["speed"].isVisible()
        assert all(b.width() >= b.sizeHint().width() for b in buttons.values() if b.isVisible())
    assert buttons["pc"].isVisible()
    strip.options["speed"].setChecked(False)
    assert buttons["speed"].isHidden()
    assert not strip.settings.value("footer/speed", True, type=bool)
    strip.show_all()
    assert buttons["speed"].isVisible()
    strip.event.click()
    assert w.tabs.currentWidget() == w.activity
    w.journal.start_recording()
    w.tick()
    assert buttons["log"].text().startswith("● REC ")
    w.journal.stop_recording()
    w.tick()
    assert buttons["log"].text().startswith("LOG ")


def test_radio_editor(window, monkeypatch, tmp_path):
    import radio_tool
    from test_modem import pair

    w = window
    tool = w.strip.details
    monkeypatch.setattr(radio_tool, "backup_folder", lambda: tmp_path / "backups")
    tool.open_diagnostics()
    tool.tabs.setCurrentIndex(1)
    w.port.setCurrentText("fixture")
    assert tool.read.isEnabled()
    tool.source = "fixture"
    tool.populate(pair())
    local, remote = tool.editors
    assert not set(local.inputs) & {0, 1, 5, 6, 8, 9, 10, 13, 15}
    local.inputs[3].setValue(88)
    assert not tool.apply.isEnabled() and tool.match.isEnabled()
    assert "must match" in tool.notice.text()
    local.inputs[4].setValue(8)
    tool.match.click()
    assert remote.edits() == {3: 88} and tool.apply.isEnabled()
    tool.reset.click()
    assert not local.edits() and not remote.edits()
    w.port.setCurrentText("different")
    assert not tool.radios and not tool.apply.isVisible()
    monkeypatch.setattr(gs.Radio, "start", lambda self: None)
    monkeypatch.setattr(gs.Radio, "close", lambda self: None)
    w.connect_radio()
    assert not tool.read.isEnabled()
    tool.start("different")
    assert tool.worker is None


def test_radio_maintenance_worker(window, monkeypatch, tmp_path):
    import radio_tool
    import threading
    from test_modem import pair

    tool = window.strip.details
    window.port.setCurrentText("fixture")
    tool.open_diagnostics()
    tool.tabs.setCurrentIndex(2)
    monkeypatch.setattr(radio_tool, "backup_folder", lambda: tmp_path)
    gate = threading.Event()
    calls = []

    def run(port, before, changes, progress):
        calls.append((port, changes))
        gate.wait(3)
        return pair()

    monkeypatch.setattr(radio_tool, "maintain", run)
    tool.populate(pair())
    tool.start("fixture", tool.radios, ({}, {7: 1}))
    try:
        assert window.property("modemBusy")
        assert not window.link.isEnabled()
        with pytest.raises(ValueError, match="maintenance"):
            window.connect_radio()
        assert not tool.close() and not window.close()
        tool.start("fixture")
    finally:
        gate.set()
        assert tool.worker.wait(4000)
        QApplication.processEvents()
    assert tool.worker is None and window.link.isEnabled()
    assert not window.property("modemBusy")
    assert calls == [("fixture", ({}, {7: 1}))]
    backup, = tmp_path.glob("pair-*.json")
    saved = json.loads(backup.read_text())
    assert saved["Lynx"]["requested"] == {"7": 1}
    assert saved["GS"]["before"]["uid"] == pair()[0].uid


def test_radio_review_requires_confirmation(window, monkeypatch):
    from PySide6.QtWidgets import QCheckBox
    from test_modem import pair

    tool = window.strip.details
    window.port.setCurrentText("fixture")
    tool.open_diagnostics()
    tool.tabs.setCurrentIndex(1)
    tool.source = "fixture"
    tool.populate(pair())
    tool.editors[0].inputs[7].setCurrentIndex(1)
    calls = []
    monkeypatch.setattr(tool, "start", lambda *args: calls.append(args))
    states = []

    def inspect():
        dialog = QApplication.activeModalWidget()
        try:
            save = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Save and restart")
            states.append(save.isEnabled())
            dialog.findChild(QCheckBox).click()
            states.append(save.isEnabled())
            save.click()
        finally:
            if dialog.isVisible():
                dialog.reject()

    QTimer.singleShot(0, inspect)
    tool.apply.click()
    assert states == [False, True]
    assert calls == [("fixture", tool.radios, ({7: 1}, {}))]


def test_standalone_radio_terminal(window):
    tools = next(a.menu() for a in window.menuBar().actions() if a.text() == "&Tools")
    action = next(a for a in tools.actions() if a.text() == "Terminal…")
    action.trigger()
    terminal = window.terminal_window
    assert terminal.isWindow() and terminal.isVisible()
    terminal.connect_button.click()
    assert terminal.session is None and "standby" in terminal.status.text()
    terminal.close()
    action.trigger()
    assert window.terminal_window is terminal
    terminal.close()


def test_terminal_keys_and_rendering(window):
    from terminal_view import TerminalView

    view = TerminalView()
    view.resize(720, 400)
    view.show()
    QApplication.processEvents()
    sent = []
    view.inputBytes.connect(sent.append)
    view.feed(b"\x1b[c\x1b[32mjetson\x1b[0m$ ")
    assert not sent and view.toPlainText().startswith("jetson$ ")
    QTest.keyClicks(view, "ls")
    QTest.keyClick(view, Qt.Key_Tab)
    QTest.keyClick(view, Qt.Key_Return)
    QTest.keyClick(view, Qt.Key_C, Qt.MetaModifier if sys.platform == "darwin" else Qt.ControlModifier)
    QTest.keyClick(view, Qt.Key_Up)
    assert b"".join(sent) == b"ls\t\r\x03\x1b[A"
    assert "ls" not in view.toPlainText()
    view.feed(b"\x1b[?1049hfull-screen\x1b[?1049l")
    assert view.toPlainText().startswith("jetson$ ")
    view.feed(b"\r\n" + b"test\r\n" * 80)
    assert view.blockCount() > view.screen.lines and "jetson$" in view.toPlainText()
    view.close()


def test_tailscale_connection_choices_and_busy(window, monkeypatch):
    import serial
    import socket
    from ipaddress import ip_network
    import tail_link

    monkeypatch.setattr(serial, "Serial", lambda *a, **kw: pytest.fail("Opened a physical port"))
    w = window
    w.link.click()
    assert w.link_tabs.currentIndex() == 0 and w.refresh.isVisible()
    w.port.setCurrentText("preserved")
    w.link_tabs.setCurrentIndex(1)
    assert not w.refresh.isVisible()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
        peer.bind(("127.0.0.1", 0))
        peer.settimeout(3)
        monkeypatch.setattr(tail_link, "ADDRESS", peer.getsockname())
        monkeypatch.setattr(tail_link, "TAILNET", ip_network("127.0.0.0/8"))
        w.connect_button.click()
        request, address = peer.recvfrom(1024)
        assert request[:4] == b"RS1O" and request[20:] == w.radio.engine.config.topic_hash()
        assert not w.link_tabs.isTabEnabled(0)
        assert not w.radio.ready
        with pytest.raises(ValueError):
            w.radio.open_terminal()
        peer.sendto(b"RS1B" + request[4:20], address)
        w.radio.transport.thread.join(timeout=2)
        w.tick()
        assert w.link.text() == "Jetson busy"
        assert not w.radio.ready and not w.start.isEnabled()
        w.connect_button.click()
        assert w.radio is None and w.link_tabs.isTabEnabled(0)
        assert w.port.currentText() == "preserved"


def test_tailscale_requires_confirmed_heartbeat_and_expires(window):
    r = gs.Radio("jetson", window.codec, network=True)
    assert not r.lease_confirmed()
    r.transport.cookie = bytes(16)
    assert not r.lease_confirmed()
    r.transport.confirmed_ns = time.time_ns()
    assert r.lease_confirmed()
    r.transport.confirmed_ns -= 2_000_000_000
    assert not r.lease_confirmed() and r.engine.lost
    r.transport.confirmed_ns = time.time_ns()
    assert not r.lease_confirmed()


def test_setup_navigation_and_checks(window):
    from hardware_setup import CHECKS
    w = window
    w.open_hardware()
    d = w.hardware
    for page in d.pages:
        d.select(page)
        QApplication.processEvents()
        assert d.stack.currentWidget().isVisible()
        assert not d.capture.isEnabled() or d.capture.isHidden()
        if page in CHECKS:
            d.checks.click()
            tests = w.tests_dialog
            assert tests.tree.currentItem() == tests.rows[CHECKS[page]][0]
            assert not tests.timer.isActive()
            tests.reject()
    d.select("Overview")
    d.copy.click()
    assert "Disconnected" in QApplication.clipboard().text()
    d.close()
    assert not d.timer.isActive()
    w.open_lidar()
    assert w.lidar_dialog.isVisible() and w.lidar_dialog.timer.isActive()
    w.strip.details.open_diagnostics()
    assert w.strip.details.isVisible() and not w.lidar_dialog.timer.isActive()


def test_hardware_summary_and_transport_guard(window, monkeypatch):
    from collections import deque
    w = window
    w.open_hardware("Lynx")
    d = w.hardware
    sent = []
    transport = SimpleNamespace(connected=True, confirmed_ns=time.time_ns(), setup_replies=deque(),
                                inspect=lambda token: sent.append(token) or True)
    with monkeypatch.context() as patch:
        patch.setattr(w, "radio", SimpleNamespace(ready=True, network=False, transport=transport))
        patch.setattr(w, "station", object())
        patch.setattr(w, "app_fresh", lambda: True)
        panel = w.health_panel
        ns = time.time_ns()
        stamp = w.codec.types["Time"](*divmod(ns, 10**9))
        msg = w.codec.types["FieldStatus"](stamp, "", "", "idle", "", 91, 1, False, 0, 0)
        panel.lynx_sample({"p": [1, 1, 0, 1, 1], "b": [3600, -120, 220, 1]}, ns)
        panel.display("Radio ready", msg)
        d.refresh()
        assert dict(d.summary)["AUX · latched"] == "On"
        assert dict(d.summary)["Net battery power"] == "-43.2 W"
        d.select("UR5e")
        assert not sent
        w.radio.network = True
        d.refresh()
        assert len(sent) == 1 and sent[0][-1:] == b"U"
        transport.setup_replies.append(sent[0]+bytes([0, 1])+b'{"Robot mode":"Idle"}')
        d.refresh()
        assert dict(d.summary)["Robot mode"] == "Idle"
        transport.confirmed_ns -= 2_000_000_000
        d.refresh()
        assert "Robot mode" not in dict(d.summary)
        w.radio.ready = False
        d.refresh()
        assert "AUX · latched" not in dict(d.summary)
    d.hide()


def test_lynx_power_requires_live_confirmed_standby(window, monkeypatch):
    from collections import deque
    from unittest.mock import Mock
    w = window
    w.open_hardware("Lynx")
    d = w.hardware
    sent = []
    transport = SimpleNamespace(connected=True, confirmed_ns=time.time_ns(), setup_replies=deque(),
                                inspect=lambda token: sent.append(token) or True)
    with monkeypatch.context() as patch:
        patch.setattr(w, "radio", SimpleNamespace(ready=True, network=True, transport=transport))
        patch.setattr(w, "station", Mock(session=None))
        patch.setattr(w, "app_fresh", lambda: True)
        patch.setattr(w, "app_snapshot", SimpleNamespace(state="idle", estop=0))
        patch.setattr(w, "event_line", Mock())
        d.refresh()
        assert sent[-1][-1:] == b"B"
        state, action = d.power.controls["aux"]
        assert not action.isEnabled()
        transport.setup_replies.append(sent[-1]+bytes([0, 1])+b'{"AUX power":"On","Charger enable":"Off"}')
        d.refresh()
        assert not action.isEnabled() and state.text() == "On"
        w.app_snapshot.estop = 1
        w.health_panel.rows["Charger"].setText("Charging")
        d.refresh()
        assert "reports charging" in d.power.note.text()
        assert "#085427" in state.styleSheet()
        assert action.isEnabled() and "off" in action.text()
        patch.setattr(QMessageBox, "warning", lambda *a: QMessageBox.StandardButton.Cancel)
        action.click()
        w.station.send.assert_not_called()
        patch.setattr(QMessageBox, "warning", lambda *a: QMessageBox.StandardButton.Yes)
        action.click()
        msg = w.station.send.call_args.args[1]
        assert msg.operation == "lynx-io" and msg.scenario == "aux-off"
        assert state.text() == "On" and not action.isEnabled()
        d.power.reply(json.dumps(["wrong", "aux-off", "P", "OK"]))
        assert d.power.request
        d.power.reply(json.dumps([msg.request_id, msg.scenario, "U", "Unconfirmed"]))
        assert not d.power.request and not action.isEnabled() and state.text() == "Unknown"
        assert "Unconfirmed" in d.power.note.text()
        w.radio.network = False
        d.refresh()
        assert not d.power.controls["charger"][1].isEnabled()
        w.station.send.assert_called_once()
    d.hide()


def test_joint_preview_local_only_and_lynx_stop(window, monkeypatch):
    from collections import deque
    from unittest.mock import Mock

    from arm_preview import JOINTS
    w = window
    w.open_hardware("UR5e")
    d = w.hardware
    d.timer.stop()
    j = d.joints
    tokens = []
    transport = SimpleNamespace(connected=True, confirmed_ns=time.time_ns(), setup_replies=deque(),
                                inspect=lambda token: tokens.append(token) or True)
    rows = dict.fromkeys(JOINTS, "+10.00° · 23.5 °C")
    rows.update({"Robot mode": "Running", "UR safety status": "Safeguard stop", "Power / program": "On · stopped"})
    with monkeypatch.context() as patch:
        patch.setattr(w, "radio", SimpleNamespace(ready=True, network=True, transport=transport))
        patch.setattr(w, "station", Mock(session=None))
        patch.setattr(w, "app_fresh", lambda: True)
        patch.setattr(w, "app_snapshot", SimpleNamespace(state="idle", estop=1))
        patch.setattr(w, "event_line", Mock())
        patch.setattr(w.health_panel, "can_trigger", lambda: True)
        w.trigger_estop.setEnabled(True)
        d.refresh()
        assert not j.enable.isEnabled()
        transport.setup_replies.append(tokens[-1]+bytes([0, 1])+json.dumps(rows).encode())
        d.refresh()
        assert "Active" in d.latch.text() and "Safeguard stop" in d.arm_status.text()
        assert "#a73030" in d.arm_status.styleSheet()
        j.enable.click()
        plus = j.cells[0][-1]
        assert plus.isEnabled() and not plus.autoRepeat()
        plus.click()
        plus.click()
        j.nudge(1, 1)
        assert j.view.target == (10.5, 10., 10., 10., 10., 10.)
        assert not j.view.grab().isNull()
        j.step.setCurrentIndex(3)
        for _ in range(6):
            j.until = 0
            j.nudge(0, 1)
        assert j.view.target[0] == 14.5 and "limit" in j.note.text()
        j.reset.click()
        assert not j.view.target and j.anchor
        j.display({**rows, "Base": "+11.00° · 23.5 °C"}, time.monotonic()+3)
        assert not j.anchor
        j.enable.click()
        j.expiry = time.monotonic()-1
        j.display(rows, time.monotonic()+3)
        assert not j.anchor
        j.enable.click()
        w.radio.ready = False
        d.refresh()
        assert not j.anchor and not j.enable.isEnabled()
        assert not d.estop.isEnabled()
        d.request_stop()
        w.station.send.assert_not_called()
        w.radio.ready = True
        w.app_snapshot.estop = 0
        d.refresh()
        assert "Released" in d.latch.text()
        d.estop.click()
        w.station.send.assert_called_once()
        msg = w.station.send.call_args.args[1]
        assert msg.operation == "trigger" and msg.app == "lynx-estop"
        assert "Released" in d.latch.text()
        d.aux.click()
        assert d.page == "Lynx"
        w.station.send.assert_called_once()
    d.hide()


def test_preview_pad_focus_disconnect_hide(window, monkeypatch):
    from unittest.mock import Mock

    from arm_preview import JOINTS
    window.open_hardware("UR5e")
    d = window.hardware
    d.timer.stop()
    j = d.joints
    rows = dict.fromkeys(JOINTS, "+10.00° · 23.5 °C")
    rows["Power / program"] = "On · stopped"
    monkeypatch.setattr(d, "isActiveWindow", lambda: True)
    for end in ("disconnect", "focus", "page"):
        pad = Mock()
        pad.name = "Virtual"
        monkeypatch.setattr("arm_preview.LocalPad", lambda pad=pad: pad)
        j.until = 0
        j.select(0)
        expiry = time.monotonic()+5
        j.display(rows, expiry)
        j.enable.click()
        j.gamepad.click()
        assert not j.cells[0][-1].isEnabled()
        for axes in [(0, 0, 1), (0, 0, 0), (0, 1, 0), (0, 1, 0), (0, 0, 0), (0, 0, -1)]:
            pad.read.return_value = axes
            j.display(rows, expiry)
        assert j.selected == 1 and j.view.target[1] == 9.5
        j.until = 0
        j.display(rows, expiry)
        assert j.view.target[1] == 9.5
        if end == "disconnect":
            pad.read.side_effect = OSError
            j.display(rows, expiry)
        elif end == "focus":
            QApplication.sendEvent(d, QEvent(QEvent.Type.WindowDeactivate))
        else:
            d.select("Overview")
        assert not j.pad and not j.anchor and not j.view.target
        pad.close.assert_called_once()
    d.hide()
