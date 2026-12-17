"""On-demand setup data outside the mission map. No serial transport dependency."""
import json
import math
import secrets
import time

# Minimum polling intervals. Snapshot is always a single explicit request.
POLL = {"Lynx": (b"B", 2.), "Jetson": (b"J", 5.), "UR5e": (b"U", 2.25), "Lighting": (b"L", .2),
        "IMU & odometry": (b"I", .4), "Gamepad": (b"P", .2), "GNSS": (b"G", 1.),
        "Camera": (b"C", 2.), "Network": (b"N", 10.)}


def decode(data):
    rows = json.loads(data)
    if not isinstance(rows, dict) or len(rows) > 32:
        raise ValueError
    for key, value in rows.items():
        if not 0 < len(key) <= 48 or not key.isprintable():
            raise ValueError
        if key in ("Attitude", "Wheels", "Fused"):
            if not (isinstance(value, list) and len(value) == 3 and all(
                    type(v) in (int, float) and -10000 <= v <= 10000 and math.isfinite(v) for v in value)):
                raise ValueError
        elif not isinstance(value, str) or len(value) > 200 or not value.isprintable() or key in ("Channel 1", "Channel 2") and (len(value) != 144 or len(bytes.fromhex(value)) != 72):
            raise ValueError
    return rows


class Feed:
    def __init__(self, transport, page):
        self.transport = transport
        self.page = page
        self.pending = None
        self.parts = {}
        self.next_poll = self.received = 0.
        self.rows = {}
        self.message = "Waiting for Jetson"
        self.snapshot = None
        self.snapshot_status = ""

    def ask(self, code, now):
        self.parts.clear()
        self.pending = secrets.token_bytes(8) + code
        self.sent = now
        if not self.transport.inspect(self.pending):
            self.pending = None
            self.message = "Request unavailable"

    def capture(self):
        if self.page == "Camera" and self.transport and not self.pending:
            self.snapshot = None
            self.snapshot_status = "Waiting for one RGB frame"
            self.ask(b"S", time.monotonic())
            if not self.pending:
                self.snapshot_status = "Snapshot unavailable"

    def update(self, now):
        if self.page not in POLL or not self.transport:
            return
        code, interval = POLL[self.page]
        if self.pending and now-self.sent > (3.5 if self.pending[-1:] in (b"S", b"U") else 1.5):
            if self.pending[-1:] == b"S":
                self.snapshot_status = "Snapshot timed out"
            self.pending = None
            self.message = "No reply · check Jetson gateway version and link"
            self.rows = {}
        while self.transport.setup_replies:
            part = self.transport.setup_replies.popleft()
            if not self.pending or part[:9] != self.pending or not 11 < len(part) <= 971:
                continue
            index, count = part[9:11]
            image = self.pending[-1:] == b"S"
            if not 0 <= index < count <= (50 if image else 1):
                continue
            if self.parts and count != self.count:
                continue
            self.count = count
            self.parts[index] = part[11:]
            if len(self.parts) != count:
                continue
            data = b"".join(self.parts[i] for i in range(count))
            self.pending = None
            try:
                if image:
                    if data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9"):
                        self.snapshot = data
                        self.snapshot_status = "Captured at " + time.strftime("%H:%M:%S") + " local"
                    else:
                        self.snapshot_status = decode(data).get("Snapshot", "No valid RGB frame")
                else:
                    rows = decode(data)
                    if rows.get("Inspection") == "Waiting for the next sample":
                        self.next_poll = now + min(interval, .6)
                        continue
                    self.rows = rows
                    self.received = now
                    self.message = "No fresh samples" if not self.rows else ""
            except (ValueError, RecursionError):
                if image:
                    self.snapshot_status = "Invalid snapshot"
                else:
                    self.message, self.rows = "Invalid setup report", {}
        if self.rows and now-self.received > max(2., interval+1.5):
            self.message, self.rows = "Stale · waiting for Jetson", {}
        if not self.pending and now >= self.next_poll:
            self.ask(code, now)
            self.next_poll = now+interval
