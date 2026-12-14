"""Exercise real SSH over two framed engines using ephemeral keys only."""

import os
import subprocess
import tempfile
import time
from pathlib import Path

import paramiko
import pytest
from rfd_bridge.config import load_config
from rfd_bridge.engine import BridgeEngine
from rfd_bridge.transport import MemoryTransport

from radio_stream import TOPIC, RadioStream
from ssh_session import authenticate
from wire import CONTRACT


@pytest.fixture
def pair():
    a, b = MemoryTransport(), MemoryTransport()
    a.peer, b.peer = b, a

    def engine(transport):
        return BridgeEngine(
            load_config(str(CONTRACT / "gs.yaml"), resolve_types=False),
            transport,
            lambda topic, data: streams[transport].receive(data),
        )

    left, right = engine(a), engine(b)
    streams = {}
    left.start()
    right.start()
    try:
        until = time.monotonic() + 3
        while not (left.config_match and right.config_match):
            assert time.monotonic() < until
            time.sleep(0.01)
        yield a, b, left, right, streams
    finally:
        for stream in streams.values():
            stream.close()
        left.close()
        right.close()


def test_ordered_stream(pair):
    import socket

    a, b, left, right, streams = pair
    end, peer = socket.socketpair()
    allowed = [True]
    streams[b] = RadioStream(right, lambda: allowed[0], lambda: peer)
    streams[b].start()
    streams[a] = RadioStream(left, lambda: True)
    original = a.write
    from rfd_bridge.protocol import HEADER

    dropped = []

    def drop(data):
        if HEADER.unpack_from(data)[3] == TOPIC and len(data) > 100 and not dropped:
            dropped.append(True)
            return True
        return original(data)

    a.write = drop
    with streams[a].connect() as client, end:
        end.settimeout(8)
        client.settimeout(5)
        payload = os.urandom(1850)
        client.sendall(payload)
        received = b""
        while len(received) < len(payload):
            part = end.recv(256)
            assert part
            received += part
        assert received == payload and dropped
        end.sendall(b"echo")
        assert client.recv(4) == b"echo"
        allowed[0] = False
        assert client.recv(1) == b""


@pytest.mark.skipif(
    not os.getenv("RF_SSH_GATEWAY"), reason="requires local Jetson OpenSSH and UGV checkout"
)
@pytest.mark.parametrize("failure", ["", "wrong_host", "wrong_client"])
def test_openssh(pair, failure):
    import importlib.util

    path = Path(os.environ["RF_SSH_GATEWAY"])
    assert (
        path.with_name("radio_stream.py").read_bytes()
        == (CONTRACT.parent / "radio_stream.py").read_bytes()
    )
    spec = importlib.util.spec_from_file_location("radio_sshd", path)
    sshd = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sshd)
    a, b, left, right, streams = pair
    with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
        d = Path(tmp)
        for name in ["host", "client"]:
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / name)], check=True
            )
        (d / "authorized_keys").write_bytes((d / "client.pub").read_bytes())
        key = paramiko.Ed25519Key.from_private_key_file(str(d / "client"))
        host = paramiko.Ed25519Key.from_private_key_file(str(d / "host"))
        streams[b] = RadioStream(right, lambda: True, lambda: sshd.accept(d))
        streams[b].start()
        streams[a] = RadioStream(left, lambda: True)
        if failure:
            error = ValueError if failure == "wrong_host" else paramiko.AuthenticationException
            with streams[a].connect() as sock, pytest.raises(error):
                authenticate(
                    sock,
                    key.fingerprint if failure == "wrong_host" else host.fingerprint,
                    host if failure == "wrong_client" else key,
                )
            return
        with streams[a].connect() as sock, authenticate(sock, host.fingerprint, key) as transport:
            chan = transport.open_session(timeout=10)
            chan.get_pty("xterm-256color", 92, 28)
            chan.settimeout(12)
            chan.exec_command('tty; stty size; read line; printf "verified-%s" "$line"')
            chan.sendall(b"hello\r")
            out = b""
            while b"verified-hello" not in out:
                data = chan.recv(2048)
                assert data, out
                out += data
            assert b"/dev/pts/" in out and b"28 92" in out
