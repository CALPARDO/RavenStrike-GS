"""One field connection per explicit operator connect. A dropped lease ends this connection."""

import queue
import threading
import time

from rfd_bridge.config import load_config
from rfd_bridge.engine import BridgeEngine
from rfd_bridge.protocol import HEADER
from rfd_bridge.reliability import CTRL_ACK, CTRL_NACK, unpack_ack
from rfd_bridge.transport import SerialTransport

from radio_stream import TOPIC, RadioStream
from tail_link import TailTransport
from wire import CONTRACT

# The Jetson timestamps the lease when it receives the first heartbeat.
# Allow one second of GS clock lag plus one heartbeat period before commands.
HEARTBEAT_PERIOD = 0.2
COMMAND_WARMUP = 1.0 + HEARTBEAT_PERIOD


class Capture:
    """Copy observed bytes to a bounded buffer. Serial threads never write to disk."""

    def __init__(self, config):
        super().__init__(config)
        self.capture_lock = threading.Lock()
        self.capturing = False
        self.chunks = []
        self.missed = 0

    def take_capture(self, active):
        with self.capture_lock:
            chunks, missed = self.chunks, self.missed
            self.chunks, self.missed = [], 0
            self.capturing = active
        return chunks, missed

    def observe(self, direction, data):
        if self.capturing:
            with self.capture_lock:
                if self.capturing:
                    if len(self.chunks) < 4096:
                        self.chunks.append((time.time_ns(), direction, data))
                    else:
                        self.missed += 1

    def start(self, receive, state):
        def incoming(data):
            self.observe("rx", data)
            receive(data)
        super().start(incoming, state)

    def write(self, data):
        written = super().write(data)
        # The bridge submits one complete frame per write. Topic 3 is the GS heartbeat.
        if self.capturing and HEADER.unpack_from(data)[3] != 3:
            self.observe("tx" if written else "tx_failed", data)
        return written


class CaptureTransport(Capture, SerialTransport):
    pass


class NetworkTransport(Capture, TailTransport):
    pass


class FieldEngine(BridgeEngine):
    def __init__(self, *args, event):
        super().__init__(*args)
        self.event = event
        self.link_since = None
        self.port_error = ""
        self.command_times = {}
        self.established = False
        self.lost = False

    def check_link(self):
        connected = self.link_state == "CONNECTED" and self.config_match is True
        if not connected:
            self.link_since = None
            if self.established:
                self.lost = True
        elif self.link_since is None:
            self.link_since = time.monotonic()
        elif time.monotonic() - self.link_since >= self.config.link.link_timeout_sec:
            self.established = True
        return self.established and connected and not self.lost

    def receive_bytes(self, data):
        with self._lock:
            self.check_link()
            super().receive_bytes(data)
            self.check_link()

    def _transport_state(self, connected, detail):
        self.port_error = "" if connected else detail
        if not connected and not self.established:
            self.event("port_unavailable", detail=detail)
        if not connected and self.established:
            self.lost = True
        super()._transport_state(connected, detail)

    @property
    def user_data_allowed(self):
        return super().user_data_allowed and not self.lost

    def _handle_control(self, payload):
        if payload and payload[0] in (CTRL_ACK, CTRL_NACK):
            try:
                nack, topic, mid = unpack_ack(payload)
                fields = {}
                if not nack:
                    start = self.command_times.pop((topic, mid), None)
                    if start is not None:
                        fields["turnaround_ms"] = (time.monotonic_ns() - start) / 1e6
                self.event("nack" if nack else "ack", topic=topic, wire_id=mid, **fields)
            except ValueError:
                pass
        super()._handle_control(payload)


class Radio:
    def __init__(self, port, codec, *, network=False):
        self.network = network
        self.terminal = None
        self.codec = codec
        self.events = queue.Queue(maxsize=2048)
        self.overflow = threading.Event()
        self.stop = threading.Event()
        config = load_config(str(CONTRACT / "gs.yaml"), resolve_types=False)
        config.serial.port = port
        config.serial.reconnect = False
        self.transport = NetworkTransport(config) if network else CaptureTransport(config.serial)
        self.engine = FieldEngine(
            config,
            self.transport,
            self.receive,
            lambda level, detail: self.event("tailscale" if network else "radio", level=level, detail=detail.replace("serial ", "Tailscale ", 1) if network else detail),
            event=self.event,
        )
        self.worker = threading.Thread(target=self.run, daemon=True)
        self.ready = False
        self.ui_seen = time.monotonic()

    def start(self):
        self.engine.start()
        self.worker.start()

    def event(self, kind, **fields):
        try:
            self.events.put_nowait((time.time_ns(), kind, fields))
        except queue.Full:
            self.overflow.set()

    def open_terminal(self):
        if self.network:
            raise ValueError("Radio SSH requires a radio connection.")
        if self.terminal:
            self.terminal.close()
        self.terminal = RadioStream(
            self.engine, lambda: self.ready and not self.stop.is_set() and not self.engine.lost
        )
        return self.terminal, self.terminal.connect()

    def receive(self, topic, payload):
        if topic == TOPIC:
            if self.terminal:
                self.terminal.receive(payload)
            return
        self.event("incoming", topic=topic, payload=payload, arrival_mono=time.monotonic())

    def run(self):
        previous = None
        first_heartbeat = None
        while not self.stop.is_set():
            with self.engine._lock:
                if time.monotonic() - self.ui_seen > 3:
                    self.engine.lost = True
                    self.event("operator_timeout", detail="Operator window stopped responding")
                linked = self.engine.check_link()
                if linked and not self.overflow.is_set():
                    if first_heartbeat is None:
                        first_heartbeat = time.monotonic()
                    self.engine.enqueue(
                        self.engine.topics[3], self.codec.encode(self.codec.stamp())
                    )
                stats = (self.engine.reliability.retransmissions, self.engine.reliability.exhausted)
                if previous != stats and previous is not None:
                    self.event("reliability", retransmissions=stats[0], exhausted=stats[1])
                previous = stats
                self.ready = (
                    self.lease_confirmed()
                    and linked
                    and not self.overflow.is_set()
                    and first_heartbeat is not None
                    and time.monotonic() - first_heartbeat >= COMMAND_WARMUP
                )
            if self.engine.lost or self.overflow.is_set():
                self.engine.close()
                self.event("link_lost", detail="Disconnect, reconcile UGV state, then reconnect.")
                return
            self.stop.wait(HEARTBEAT_PERIOD)

    def lease_confirmed(self):
        if not self.network:
            return True
        stamp = self.transport.confirmed_ns
        if stamp and not 0 <= time.time_ns() - stamp < 1_000_000_000:
            self.engine.lost = True
        return self.transport.connected and bool(stamp) and not self.engine.lost

    def send(self, topic, msg):
        with self.engine._lock:
            if not self.ready or not self.lease_confirmed() or not self.engine.check_link() or self.overflow.is_set():
                raise ValueError("A healthy connection is required.")
            queued = time.monotonic_ns()
            mid = self.engine._next_message_id
            if not self.engine.enqueue(self.engine.topics[topic], self.codec.encode(msg)):
                raise ValueError("Transmit queue rejected the command.")
            times = self.engine.command_times
            if len(times) >= self.engine.config.link.max_reliable_pending:
                times.pop(next(iter(times)))
            times[(topic, mid)] = queued
            return mid

    def close(self):
        if self.terminal:
            self.terminal.close()
        self.stop.set()
        self.worker.join()
        self.engine.close()
