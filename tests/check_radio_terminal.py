"""Linux bench. Run with GS venv from the GS root, passing the built UGV checkout."""

import os
import signal
import subprocess as sp
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
root = Path(sys.argv[1]).resolve()
assert os.getuid() != 0
os.environ["QT_QPA_PLATFORM"] = "offscreen"
with tempfile.TemporaryDirectory(dir=Path.home()) as folder:
    d = Path(folder)
    os.environ.update(HOME=folder, XDG_CONFIG_HOME=folder, ROS_LOG_DIR=folder + "/log")
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    import gs
    import radio
    import ssh_session

    ssh_session.TMUX_SOCKET = "bench-" + uuid.uuid4().hex
    sp.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / "client")], check=True)
    sp.run(["bash", str(root / "scripts/pair_radio_ssh.sh"), str(d / "client.pub")], check=True)
    pin = sp.check_output(
        ["ssh-keygen", "-lf", str(d / ".config/ravenstrike/radio-ssh/host.pub")], text=True
    ).split()[1]
    cfg = (
        (root / "src/ugv_comms/config/ugv.yaml")
        .read_text()
        .replace("rtscts: true", "rtscts: false")
    )
    (d / "config.yaml").write_text(cfg)
    procs = []

    def launch(*args):
        procs.append(sp.Popen(args, cwd=root, start_new_session=True))

    def wait(test, seconds=15):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            if test():
                return
            time.sleep(0.01)
        raise AssertionError(
            (
                window.status.text(),
                w.link_state,
                [p.toPlainText()[:300] for p in window.pages.values()],
            )
        )

    load = radio.load_config

    def test_config(*args, **kwargs):
        cfg = load(*args, **kwargs)
        cfg.serial.rtscts = False
        return cfg

    radio.load_config = test_config
    original = gs.Journal
    gs.Journal = lambda _: original(d / "journal")
    app = QApplication([])
    w = gs.Window()
    try:
        launch("socat", f"pty,raw,echo=0,link={d}/gs", f"pty,raw,echo=0,link={d}/ugv")
        for _ in range(50):
            if (d / "gs").exists():
                break
            time.sleep(0.05)
        assert str((d / "gs").resolve()).startswith("/dev/pts/")
        assert str((d / "ugv").resolve()).startswith("/dev/pts/")
        (d / "peer.py").write_text("""
import os,rclpy
from ugv_comms.gateway import RadioGateway, FieldStatus
rclpy.init(args=['bench','--ros-args','-p','serial_confirmed:=true','-p','serial_port:='+os.path.realpath(os.environ['HOME']+'/ugv'),'-p','config_file:='+os.environ['HOME']+'/config.yaml'])
node=RadioGateway()
assert node.terminal
def status():
    node.send_workflow(24,FieldStatus(stamp=node.get_clock().now().to_msg(),state='running' if os.path.exists(os.environ['HOME']+'/busy') else 'idle',fsm_state=2))
node.create_timer(1.05,status)
try:
    rclpy.spin(node)
except KeyboardInterrupt:
    pass
finally:
    node.destroy_node()
    rclpy.try_shutdown()
""")
        launch(
            "bash",
            "-ec",
            'source scripts/rosenv.sh; export PYTHONPATH="$PWD/src/ugv_comms:$PYTHONPATH" ROS_DOMAIN_ID=181 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST FIELD_PROFILE=standby; exec /usr/bin/python3 "$HOME/peer.py"',
        )
        w.show()
        w.port.setCurrentText(str((d / "gs").resolve()))
        w.connect_radio()
        w.open_terminal()
        window = w.terminal_window
        wait(window.available)
        window.key.setText(str(d / "client"))
        window.pin.setText(pin)
        window.connect_button.click()
        wait(lambda: 1 in window.opened, 30)
        page = window.pages[1]

        def enter(page, line):
            QTest.keyClicks(page, line)
            QTest.keyClick(page, Qt.Key_Return)

        enter(page, "echo $((169*7)); tty")
        wait(lambda: "1183" in page.toPlainText() and "/dev/pts/" in page.toPlainText())
        print("PASS SSH interactive PTY and Qt keyboard", window.stats.text(), flush=True)
        window.new_tab()
        wait(lambda: 2 in window.opened)
        enter(window.pages[2], "echo $((313*17))")
        wait(lambda: "5321" in window.pages[2].toPlainText())
        assert w.radio.ready
        window.disconnect_session()
        QTest.qWait(3400)
        window.connect_button.click()
        wait(lambda: 1 in window.opened and "1183" in window.pages[1].toPlainText(), 30)
        print("PASS second shell and tmux reconnect", flush=True)
        w.settings.setValue("rfssh/disconnectOnBusy", False)
        (d / "busy").touch()
        wait(lambda: not window.available() and w.app_fresh() and w.app_snapshot.state == "running")
        enter(window.pages[1], "echo $((661*13))")
        wait(lambda: "8593" in window.pages[1].toPlainText())
        print("PASS SSH stays interactive during operation with auto-disconnect off", flush=True)
        w.settings.setValue("rfssh/disconnectOnBusy", True)
        wait(lambda: window.session is None and not window.available())
        assert w.radio.ready
        print("PASS leaving idle closes SSH while field radio stays connected", flush=True)
    finally:
        w.disconnect()
        w.close()
        sp.run(["tmux", "-L", ssh_session.TMUX_SOCKET, "kill-server"], check=False)
        for p in reversed(procs):
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGINT)
                p.wait(timeout=10)
