"""A single explicit GS connection to the Lynx Tailscale address."""

import secrets
import socket
import threading
import time
from collections import deque
from ipaddress import ip_address, ip_network

from rfd_bridge.protocol import unpack_frame

ADDRESS = ("100.64.0.13", 45821)
MAGIC = b"RS1"
TAILNET = ip_network("100.64.0.0/10")


class TailTransport:
    """One existing bridge frame per datagram, scoped to this connection."""

    def __init__(self, config):
        self.map_hash = config.topic_hash()
        self.mtu = config.link.mtu_payload
        self.stop = threading.Event()
        self.socket = None
        self.cookie = None
        self.thread = None
        self.confirmed_ns = 0
        self.failure = ""
        self.setup_replies = deque(maxlen=64)

    @property
    def connected(self):
        return self.cookie is not None and not self.stop.is_set()

    def start(self, receive, state):
        self.thread = threading.Thread(target=self._run, args=(receive, state), daemon=True)
        self.thread.start()

    def _run(self, receive, state):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                self.socket = sock
                sock.settimeout(0.1)
                sock.connect(ADDRESS)
                if ip_address(sock.getsockname()[0]) not in TAILNET:
                    raise OSError("No Tailscale route to jetson. Check Tailscale and reconnect.")
                self._exchange(sock, receive, state)
        except OSError as error:
            if not self.stop.is_set():
                self.failure = str(error)
                self.stop.set()
                state(False, self.failure)

    def _exchange(self, sock, receive, state):
        nonce = secrets.token_bytes(16)
        deadline = time.monotonic() + 7
        next_open = 0.
        while not self.stop.is_set():
            now = time.monotonic()
            if not self.confirmed_ns and now >= deadline:
                raise OSError("No heartbeat confirmation from jetson. Check Tailscale, gateway and clocks.")
            if not self.cookie and now >= next_open:
                sock.send(MAGIC + b"O" + nonce + self.map_hash)
                next_open = now + 0.35
            try:
                packet = sock.recv(1024)
            except TimeoutError:
                continue
            if not packet.startswith(MAGIC):
                continue
            kind, key, payload = packet[3:4], packet[4:20], packet[20:]
            if key != (self.cookie or nonce):
                continue
            if kind == b"B":
                raise OSError("Jetson busy. Disconnect the other station and wait three seconds.")
            if kind == b"M":
                raise OSError("Contract mismatch. Check the Jetson and GS versions.")
            if self.cookie is None:
                if kind == b"Y" and len(payload) == 16:
                    self.cookie = payload
                    state(True, "Tailscale")
                continue
            if kind == b"X":
                raise OSError("Jetson closed the session. Disconnect and reconcile before reconnecting.")
            if kind == b"H" and len(payload) == 8:
                # Echoed only after Lynx accepted this GS's wall-clock heartbeat.
                stamp = int.from_bytes(payload, "big")
                if 0 <= time.time_ns() - stamp < 1_000_000_000:
                    self.confirmed_ns = max(self.confirmed_ns, stamp)
            if kind == b"R" and 11 < len(payload) <= 971:
                self.setup_replies.append(payload)
            if kind == b"D":
                try:
                    unpack_frame(payload, self.mtu)
                except ValueError:
                    continue
                receive(payload)
        if self.cookie:
            sock.send(MAGIC + b"X" + self.cookie)

    def inspect(self, request):
        if self.connected and len(request) == 9:
            try:
                self.socket.send(MAGIC + b"Q" + self.cookie + request)
                return True
            except OSError:
                pass
        return False

    def write(self, data):
        if not self.connected:
            return False
        try:
            self.socket.send(MAGIC + b"D" + self.cookie + data)
            return True
        except OSError:
            return False

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=1)
