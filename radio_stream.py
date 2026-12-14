"""Optional RF SSH byte stream. Keep identical in GS and ugv_comms.

One frame per segment. Cumulative ACKs refer to bytes delivered to the local
socket, never merely queued. Independent of ROS/CDR and mission ACK capacity.
"""

import queue
import secrets
import socket
import struct
import threading
import time

from rfd_bridge.config import TopicConfig

TOPIC = 240
HEADER = struct.Struct("!2sQII")
MAGIC = b"S1"
CLOSE = 0xFFFFFFFF
CHUNK = 224
WINDOW = 6
RATE = 1150  # wire bytes/sec per sender, including framing and retries


class RadioStream:
    def __init__(self, engine, allowed, accept=None):
        self.engine = engine
        self.allowed = allowed
        self.accept = accept
        if (
            TOPIC in engine.topics
            and engine.topics[TOPIC].type != "ssh-v1"
            or engine.config.link.mtu_payload < HEADER.size + CHUNK
        ):
            raise ValueError("Incompatible RF terminal channel")
        # Optional extension, deliberately outside the v8 mission map. Never
        # publish SSH bytes to ROS or dispatch them through the mission decoder.
        self.topic = TopicConfig(
            "ssh",
            TOPIC,
            "",
            "",
            "ssh-v1",
            "bidirectional",
            priority=7,
            queue_depth=2,
            drop_policy="newest",
        )
        with engine._lock:
            engine.topics[TOPIC] = self.topic
        self.inbox = queue.Queue(32)
        self.stop = threading.Event()
        self.thread = None
        self.sock = None
        self.error = ""
        self.rx = self.tx = 0
        self.rtt = None
        self.next_open = 0.0
        self.sid = 0

    def receive(self, data):
        if HEADER.size <= len(data) <= HEADER.size + CHUNK and data.startswith(MAGIC):
            try:
                self.inbox.put_nowait(data)
            except queue.Full:
                pass  # peer retries

    def connect(self):
        if self.accept or self.thread or not self.allowed():
            raise OSError("Radio SSH requires idle standby and a fresh link")
        local, peer = socket.socketpair()
        self._begin(local, secrets.randbits(64) or 1)
        self.start()
        return peer

    def start(self):
        self.thread = threading.Thread(target=self._run, name="rf-ssh", daemon=True)
        self.thread.start()

    def _begin(self, sock, sid):
        self.sock = sock
        sock.setblocking(False)
        self.sid = sid
        self.sent = self.delivered = 0
        self.pending = {}
        self.buffer = {}
        self.last_rx = time.monotonic()
        self.last_tx = self.credit_at = 0.0
        self.ack = False
        self.opened = bool(self.accept)

    def _send(self, seq, data=b""):
        engine = self.engine
        with engine._lock:
            if not engine.user_data_allowed or engine.scheduler.queued_bytes > 512:
                return False
            frame = HEADER.pack(MAGIC, self.sid, seq, self.delivered) + data
            if not engine.enqueue(self.topic, frame):
                return False
        self.last_tx = time.monotonic()
        self.credit_at = self.last_tx + (len(frame) + 20) / RATE
        self.ack = False
        return True

    def _end(self, reason, notify=True):
        if self.sock is None:
            return
        self.error = reason
        self.sock.close()
        self.sock = None
        if notify:
            self._send(CLOSE)
        if not self.accept:
            self.stop.set()

    def _receive(self, frame, now):
        _, sid, seq, ack = HEADER.unpack_from(frame)
        data = frame[HEADER.size :]
        if self.sock is None:
            if (
                not self.accept
                or not sid
                or sid == self.sid
                or seq
                or ack
                or data
                or now < self.next_open
                or not self.allowed()
            ):
                return
            self.next_open = now + 3
            self._begin(self.accept(), sid)
            self.ack = True
            return
        if sid != self.sid or ack > self.sent:
            return
        if seq == CLOSE:
            self._end("Remote terminal closed", False)
            return
        self.opened = True
        self.last_rx = now
        for offset, (chunk, stamp, attempts) in list(self.pending.items()):
            if offset + len(chunk) <= ack and attempts:
                del self.pending[offset]
                if attempts == 1:
                    self.rtt = now - stamp
        if data:
            self.ack = True
            if (
                self.delivered <= seq < self.delivered + WINDOW * CHUNK
                and len(self.buffer) < WINDOW
            ):
                self.buffer.setdefault(seq, data)
        elif self.accept and seq == 0:
            self.ack = True

    def _step(self, now):
        if not self.allowed():
            self._end("Standby or radio lease lost")
            return
        if now - self.last_rx > 12:
            self._end("No radio SSH response. Check pairing and gateway version.")
            return
        if self.delivered in self.buffer:
            data = self.buffer[self.delivered]
            try:
                n = self.sock.send(data)
            except BlockingIOError:
                n = 0
            if n:
                del self.buffer[self.delivered]
                self.rx += n
                self.delivered += n
                if n < len(data):
                    self.buffer[self.delivered] = data[n:]
                self.ack = True
        if now < self.credit_at:
            return
        if not self.opened:
            if now - self.last_tx >= 0.75:
                self._send(0)
            return
        if len(self.pending) < WINDOW:
            try:
                data = self.sock.recv(CHUNK)
            except BlockingIOError:
                data = None
            if data == b"" and not self.pending:
                self._end("Local terminal closed")
                return
            if data:
                self.pending[self.sent] = (data, 0.0, 0)
                self.sent += len(data)
                self.tx += len(data)
        for seq, (chunk, stamp, attempts) in self.pending.items():
            if attempts and now - stamp < max(1.4, 3 * (self.rtt or 0)):
                continue
            if attempts >= 8:
                self._end("Radio SSH delivery timed out")
            elif self._send(seq, chunk):
                self.pending[seq] = (chunk, now, attempts + 1)
            return
        if self.ack or now - self.last_tx > 2:
            self._send(self.sent)

    def _run(self):
        try:
            while not self.stop.is_set():
                try:
                    frame = self.inbox.get(timeout=0.01 if self.sock else 0.2)
                except queue.Empty:
                    frame = None
                try:
                    if frame:
                        self._receive(frame, time.monotonic())
                    if self.sock:
                        self._step(time.monotonic())
                except OSError as exc:
                    self._end(str(exc))
        finally:
            self._end("Disconnected")

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=1)
