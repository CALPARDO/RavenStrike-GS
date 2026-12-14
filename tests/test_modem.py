"""Synthetic SiK peers only. Never enumerate or open physical adapters."""
import os
import sys
import threading
from dataclasses import replace

import pytest

import modem
from modem import ModemError, Session, Snapshot, maintain, register, validate


def pair():
    names = {k: v.split()[0] for k, v in modem.NAMES.items()}
    names.update({1: "SERIAL_SPEED", 2: "AIR_SPEED", 16: "GPI1_1R/CIN", 23: "RATE/FREQBAND"})
    values = dict.fromkeys(names, 0)
    values.update({0: 66, 1: 460, 2: 224, 3: 25, 4: 10, 8: 902000, 9: 915000, 10: 51,
                   11: 100, 13: 1, 14: 131, 26: 120, 28: 50, 29: 57, "R1": 5})
    return tuple(Snapshot("RFD SiK 3.64 on RFD900X2-US", f"ABCDEF012345678{i}", names.copy(),
                          values.copy()) for i in (1, 2))


class Peers:
    def __init__(self):
        self.pair = pair()
        self.commands = []
        self.fail = {}
        self.saved = {}
        self.mode = False

    def answer(self, command):
        self.commands.append(command)
        if command in self.fail:
            return self.fail[command]
        if command == "+++":
            self.mode = True
            return ["OK"]
        assert self.mode
        prefix = command[:2]
        radio = self.pair[prefix == "RT"]
        verb = command[2:]
        if verb == "I":
            return [radio.model]
        if verb == "I8":
            return [radio.uid]
        if verb == "I5":
            return [f"{register(k)}:{radio.names[k]}={v}" for k, v in radio.values.items()]
        if "=" in verb:
            key, value = verb.split("=")
            key = int(key[1:]) if key.startswith("S") else key
            radio.values[key] = int(value)
            return ["OK"]
        if verb == "&W":
            self.saved[prefix] = radio.values.copy()
            return ["OK"]
        if verb in ("Z", "O"):
            if prefix == "AT":
                self.mode = False
            if verb == "Z":
                assert self.saved[prefix] == radio.values
            return []
        raise AssertionError(command)


@pytest.fixture
def peers(monkeypatch):
    peers = Peers()

    class Port:
        in_waiting = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def reset_input_buffer(self):
            pass

        def write(self, data):
            if data == b"+":
                return 1
            self.lines = peers.answer(data.decode().strip())
            return len(data)

    def reply(session, command, remote=False):
        lines = peers.answer(command) if command == "+++" else session.port.lines
        if not lines:
            raise ModemError("Missing response")
        return lines

    monkeypatch.setattr(modem.serial, "Serial", lambda *a, **kw: Port())
    monkeypatch.setattr(Session, "reply", reply)
    monkeypatch.setattr(modem, "time", type("FakeTime", (), {"sleep": lambda t: None}))
    return peers


@pytest.mark.parametrize("edits", [
    ({3: 5}, {}), ({2: 125}, {2: 64}), ({8: 910000}, {}), ({1: 57}, {}),
    ({13: 0}, {}), ({4: 31}, {}), ({7: True}, {}), ({7: "0\rATZ"}, {}),
    ({16: 1, 18: 1}, {}), ({21: 1, 25: 1}, {}), ({30: 1, 22: 1}, {}),
    ({2: 12}, {2: 12}), ({12: 6}, {12: 6}), ({23: 1}, {23: 1, 7: 1}),
    ({15: 1}, {15: 1}), ({"R0": 500}, {}), ({}, {}),
])
def test_reject_before_open(peers, edits):
    with pytest.raises(ModemError):
        maintain("fixture", pair(), edits)
    assert peers.commands == []


def test_unknown_and_reserved():
    radios = pair()
    radios[0].names[7] = "FUTURE"
    with pytest.raises(ModemError):
        validate(radios, ({7: 1}, {}))
    with pytest.raises(ModemError):
        validate((radios[0], replace(radios[1], model="RFD SiK 3.57 on RFD900X-US")), ({4: 9}, {}))
    with pytest.raises(ModemError):
        modem.parse_registers(["S0:FORMAT=66", "S0:FORMAT=65"])
    with pytest.raises(ModemError):
        modem.parse_registers(["S0:FORMAT=66"])


def test_read_pair(peers):
    assert maintain("fixture") == pair()
    assert peers.commands == ["+++", "ATI", "ATI8", "ATI5", "RTI", "RTI8", "RTI5", "ATO"]


@pytest.mark.parametrize("command,bad", [
    ("ATI", ["RFD SiK 3.64 on RFD900X2-AU"]), ("ATI", ["RFD Multipoint"]),
    ("RTI8", ["0000000000000000"]), ("RTI8", ["ABCDEF0123456781"]),
    ("RTI8", ["ABCDEF0123456789"]), ("RTI5", []), ("ATI8", ["OK"]),
])
def test_preflight_rejects_wrong_or_missing_peer(peers, command, bad):
    peers.fail[command] = bad
    with pytest.raises(ModemError):
        maintain("fixture", pair(), ({7: 1}, {}))
    assert not peers.saved and peers.commands[-1] == "ATO"
    assert all("=" not in cmd for cmd in peers.commands)


def test_remote_first_and_readback(peers):
    result = maintain("fixture", pair(), ({3: 20, 7: 1}, {3: 20, 4: 8}))
    assert peers.commands.index("RT&W") < peers.commands.index("RTZ") < peers.commands.index("ATS3=20")
    assert peers.commands.count("ATZ") == peers.commands.count("RTZ") == 1
    assert result[1].values[4] == 8
    assert result[0].values[7] == 1 and result[1].values[7] == 0
    assert peers.commands[-1] == "ATO"


@pytest.mark.parametrize("side", [0, 1])
def test_independent(peers, side):
    edits = ({}, {})
    edits[side][7] = 1
    result = maintain("fixture", pair(), edits)
    assert list(peers.saved) == [("AT", "RT")[side]]
    assert result[side].values[7] == 1 and result[1 - side].values[7] == 0


@pytest.mark.parametrize("command", ["RT&W", "RTS3=20"])
def test_partial_failure_never_saves_local(peers, command):
    peers.fail[command] = []
    with pytest.raises(ModemError, match="partial"):
        maintain("fixture", pair(), ({3: 20}, {3: 20}))
    assert peers.commands.count(command) == 1
    assert "ATS3=20" not in peers.commands and "RTZ" not in peers.commands


def test_unconfirmed_readback(peers):
    peers.fail["ATS7=1"] = ["OK"]  # accepts, but did not persist
    with pytest.raises(ModemError, match="readback"):
        maintain("fixture", pair(), ({7: 1}, {}))
    assert "AT&W" not in peers.commands


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Requires Linux PTYs with 460800 baud")
def test_virtual_serial_pair():
    # Full pyserial path including timeouts, fragmented command echoes and reboot.
    import pty
    import select

    master, slave = pty.openpty()
    peers = Peers()
    done = threading.Event()

    def emulate():
        data = b""
        while not done.is_set():
            if not select.select([master], [], [], 0.05)[0]:
                continue
            data += os.read(master, 1024)
            if data == b"+++" or data.endswith(b"\r\n"):
                command = data.strip().decode()
                lines = peers.answer(command)
                if lines:
                    if command != "+++":
                        os.write(master, data)
                    for line in lines:
                        os.write(master, (line + "\r\n").encode())
                data = b""

    worker = threading.Thread(target=emulate, daemon=True)
    worker.start()
    try:
        result = maintain(os.ttyname(slave), pair(), ({3: 20}, {3: 20, 7: 1}))
        assert result[1].values[7] == 1 and result[0].values[3] == 20
        assert peers.commands[-1] == "ATO"
        assert not any("S4=" in s for s in peers.commands)
    finally:
        done.set()
        worker.join(1)
        os.close(master)
        os.close(slave)


def test_unexpected_post_reboot_change(peers):
    answer = peers.answer

    def reset(command):
        result = answer(command)
        if command == "RTZ":
            peers.pair[1].values[7] = 0
        return result

    peers.answer = reset
    with pytest.raises(ModemError, match="readback"):
        maintain("fixture", pair(), ({}, {7: 1}))
    assert peers.commands.count("RT&W") == 1


def test_lost_peer_after_save(peers):
    answer = peers.answer

    def lose(command):
        if command == "RTZ":
            peers.fail["RTI"] = []
        return answer(command)

    peers.answer = lose
    with pytest.raises(ModemError, match="partial"):
        maintain("fixture", pair(), ({}, {7: 1}))
    assert peers.commands.count("RT&W") == 1
    assert peers.commands[-1] == "ATO"
