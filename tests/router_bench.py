"""Synthetic RUTX50 sentences through isolated UDP, ROS, paired PTYs and the real Qt UI."""
from datetime import datetime, timezone
from functools import reduce
import operator
from pathlib import Path
import socket
import sys
import time

from PySide6.QtWidgets import QApplication
import radio
from gs import Window

if ({n for _, n in socket.if_nameindex()} != {'lo'}
        or Path(sys.argv[1]).resolve().parent != Path('/dev/pts')):
    raise RuntimeError('Use tests/bench.sh UGV_CHECKOUT router')
radio.CONTRACT = Path(sys.argv[1]).parent
app = QApplication([])
w = Window()
w.port.setCurrentText(sys.argv[1])
w.connect_radio()
udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)


def wait(condition, stream=True, timeout=20):
    until = time.monotonic()+timeout
    previous = None
    while time.monotonic() < until:
        now = datetime.now(timezone.utc)
        if stream and now.second != previous:
            previous = now.second
            for body in (f'GPRMC,{now:%H%M%S},A,2731.07328,N,08205.04918,W,1,120,{now:%d%m%y},,,A',
                         f'GPGGA,{now:%H%M%S},2731.07328,N,08205.04918,W,1,09,0.87,18.2,M,-30,M,,'):
                checksum = reduce(operator.xor, body.encode())
                udp.sendto(f'${body}*{checksum:02X}\r\n'.encode(), ('127.0.0.1', 8500))
        app.processEvents()
        if condition():
            return
        time.sleep(.02)
    raise RuntimeError((w.link.text(), w.robot_caption.text(), w.health_panel.values))


try:
    wait(lambda: w.radio.ready and w.app_fresh() and w.health_panel.rows['GNSS'].text() == 'Map only')
    assert w.track.current() == (27.517888, -82.084153, None)
    assert w.runway.robot == w.track.current()
    wait(lambda: '120.0° true' in w.gnss_course.text())
    assert '9 sat' in w.health_panel.values['GNSS']
    print(w.robot_caption.text(), w.health_panel.values['GNSS'], flush=True)
    w.open_tests()
    d = w.tests_dialog
    d.start(['gnss'])
    wait(lambda: not d.timer.isActive())
    assert d.rows['gnss'][0].text(1) == 'Passed', d.rows['gnss'][1].text(0)
    print(d.rows['gnss'][1].text(0), flush=True)
    wait(lambda: w.runway.robot is None and w.health_panel.rows['GNSS'].text() == 'No stream', False)
    assert w.track.current() is None and w.radio.ready
    wait(lambda: w.runway.robot is not None and w.health_panel.rows['GNSS'].text() == 'Map only')
    print('PASS: router telemetry, map, diagnostic, loss and recovery', w.journal.folder)
finally:
    udp.close()
    w.disconnect()
    w.close()
