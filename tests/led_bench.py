"""Isolated ROS LED controller and offscreen desktop for tests/bench.sh."""
import os
from pathlib import Path
import socket
import sys
import time

if os.getenv("ROS_DOMAIN_ID") != "187" or {n for _, n in socket.if_nameindex()} != {"lo"}:
    raise RuntimeError("Run only through tests/bench.sh in the isolated namespace")

if sys.argv[1] == "source":
    import rclpy
    from husarion_ugv_msgs.srv import SetLEDAnimation
    from nav_msgs.msg import Odometry

    rclpy.init()
    node = rclpy.create_node("fake_lynx_leds")
    publisher = node.create_publisher(Odometry, "/lynx/odometry/filtered", 1)

    def parked():
        msg = Odometry()
        msg.header.frame_id = "odom"
        msg.child_frame_id = "base_link"
        msg.header.stamp = node.get_clock().now().to_msg()
        msg.pose.pose.orientation.w = 1.
        publisher.publish(msg)

    def play(request, response):
        assert not request.repeating and not request.animation.param
        with (Path(sys.argv[2]) / "led_ids").open("a") as log:
            print(request.animation.id, file=log)
        response.success = True
        return response

    node.create_timer(.05, parked)
    node.create_service(SetLEDAnimation, "/lynx/lights/set_animation", play)
    try:
        rclpy.spin(node)
    except rclpy.executors.ExternalShutdownException:
        pass
    sys.exit()

from PySide6.QtWidgets import QApplication
import radio
from gs import Window

port = Path(sys.argv[1])
assert port.resolve().parent == Path("/dev/pts")
radio.CONTRACT = port.parent
app = QApplication([])
w = Window()
w.port.setCurrentText(str(port))
w.connect_radio()


def wait(condition):
    end = time.monotonic() + 25
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return
        time.sleep(.02)
    raise RuntimeError("Timed out waiting for field supervisor")


try:
    wait(lambda: w.radio.ready and w.app_fresh())
    w.open_tests()
    dialog = w.tests_dialog
    for key, delay in (("led-left", 6), ("led-right", 6), ("led-achieved", 4), ("led-failed", 0)):
        item, info, _ = dialog.rows[key]
        dialog.tree.itemWidget(item, 4).click()
        wait(lambda: not dialog.timer.isActive())
        assert item.text(1) == "Accepted", (item.text(1), info.text(0))
        until = time.monotonic() + delay
        wait(lambda: time.monotonic() >= until)
    assert (port.parent / "led_ids").read_text().splitlines() == ["14", "15", "13", "16"]
    print("PASS: all four factory LED requests via virtual radios")
finally:
    w.disconnect()
    w.close()
