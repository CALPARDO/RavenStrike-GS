"""RFD900x-US SiK maintenance. Independent of the live telemetry transport.

Register definitions follow RFDesign peer-to-peer manuals 1.4 and 1.5.
Only numeric settings with a known register AND name can produce a write.
"""
from dataclasses import dataclass
import re
import time

import serial


class ModemError(ValueError):
    pass


@dataclass(frozen=True)
class Snapshot:
    model: str
    uid: str
    names: dict
    values: dict

    @property
    def version(self):
        return self.model.split()[2]


# Normalized I5 names vary across firmware releases, especially GPIO and S7.
NAMES = dict(enumerate((
    "FORMAT", "SERIALSPEED", "AIRSPEED", "NETID", "TXPOWER", "RSVD ECC",
    "MAVLINK", "OPPRESEND OPRESEND", "MINFREQ", "MAXFREQ", "NUMCHANNELS",
    "DUTYCYCLE", "LBTRSSI", "RTSCTS", "MAXWINDOW", "ENCRYPTIONLEVEL",
    "GPI11RCIN", "GPO11RCOUT", "GPI11SBUSIN GPO11SBUSIN", "GPO11SBUSOUT",
    "ANTMODE", "GPO13STATLED", "GPO10TXEN485", "RATEFREQBAND",
    "GPI12AUXIN", "GPO13AUXOUT", "AIRFRAMELEN", "RSSIINDBM", "FSFRAMELOSS",
    "AUXSERSPEED", "GPO10STATLED", "SBUSPPMFSAFECFG",
)))
LABELS = dict(enumerate((
    "Packet format", "Host baud code", "Air rate", "Network ID", "TX power",
    "Reserved / legacy ECC", "Serial framing", "Opportunistic resend",
    "Lower limit (kHz)", "Upper limit (kHz)", "Channel count", "Duty cycle (%)",
    "Listen before talk", "RTS/CTS", "Max window (ms)", "AES mode",
    "PPM input", "PPM output", "SBUS input", "SBUS output", "Antenna mode",
    "Status LED · GPIO 3", "RS485 direction", "US frequency band", "Auxiliary RX",
    "Auxiliary TX", "Air frame (bytes)", "RSSI in dBm", "RC loss frames",
    "Auxiliary baud code", "Status LED · GPIO 0", "RC failsafe mode",
)))
# R parameters use distinct register names, never synthesized from device text.
NAMES.update({"R0": "TARGETRSSI TARGETRSSIDBM", "R1": "HYSTERESISRSSI HYSTERESISRSSIDBM"})
LABELS.update({"R0": "Power target (−dBm)", "R1": "Power hysteresis (dB)"})
COMMON = (3, 2, 4, 20, 23, 7)
PAIRED = (0, 2, 3, 5, 8, 9, 10, 12, 14, 15, 23, 26)
TOGGLE = {0: "Off", 1: "On"}
CHOICES = {
    **{k: TOGGLE for k in (7, 16, 17, 18, 21, 22, 24, 25, 27, 30)},
    2: {v: f"{v} kbps" for v in (12, 64, 125, 224)},
    19: dict(enumerate(("Off", "SBUS1", "SBUS2 · 12 ch", "SBUS2 · 18 ch",
                         "SBUS2/1", "SBUS1 · no fail"))),
    20: dict(enumerate(("Diversity", "Antenna 1", "Antenna 2", "Split ports"))),
    23: {0: "Lower · 902–915 MHz", 1: "Upper · 915–928 MHz"},
    29: dict(zip((9, 19, 38, 57, 115, 230, 460, 1200),
                 ("9600", "19200", "38400", "57600", "115200", "230400", "460800", "1200000"))),
    31: {0: "Hold on link loss", 1: "Use recorded failsafe"},
}
LIMITS = {3: (0, 255), 4: (0, 30), 11: (10, 100), 12: (0, 220), 14: (20, 400),
          26: (120, 4000), 28: (5, 50), "R0": (0, 110), "R1": (2, 15)}
LOCKED = {
    0: "Defined by firmware", 1: "Bridge requires 460800 baud (460)",
    5: "Reserved or obsolete", 6: "Bridge uses raw serial data (0)",
    8: "Derived from US band", 9: "Derived from US band", 10: "US channel plan",
    13: "Bridge requires hardware flow control (1)",
    15: "Provision matching keys directly on each modem outside the GS",
}
SIDES = ("GS", "Lynx")


def register(key):
    return f"S{key}" if isinstance(key, int) else key


def known(radio, key):
    name = re.sub("[^A-Z0-9]", "", radio.names[key].upper())
    return name in NAMES.get(key, "").split()


def locked(radio, key):
    if not known(radio, key):
        return "Unrecognized or reserved register"
    if key in (30, 31) and radio.version != "3.64":
        return "Requires SiK 3.64"
    if key == 26 and "900X2" not in radio.model.upper():
        return "Requires V2 hardware"
    return LOCKED.get(key, "")


def validate(radios, changes):
    if len(radios) != 2 or len(changes) != 2 or not any(changes):
        raise ModemError("Read both radios and edit at least one setting.")
    if radios[0].uid == radios[1].uid:
        raise ModemError("Both replies identify the same modem.")
    if radios[0].version != radios[1].version:
        raise ModemError("Firmware versions differ. Match them before configuring the pair.")
    warnings = []
    for side, radio, edits in zip(SIDES, radios, changes):
        if any(not known(radio, k)
               for k in (1, 2, 3, 4, 6, 8, 9, 10, 13, 14, 15, 20, 23)):
            raise ModemError(f"{side} · Unexpected register layout. Check firmware before writing.")
        if not edits:
            continue
        for k, v in edits.items():
            if k not in radio.names or locked(radio, k) or type(v) is not int:
                raise ModemError(f"{side} · {register(k)} is protected or unsupported.")
            if k in CHOICES:
                valid = v in CHOICES[k]
            else:
                lo, hi = LIMITS[k]
                valid = lo <= v <= hi and not (k == 12 and 0 < v < 25)
            if not valid:
                raise ModemError(f"{side} · Invalid value for {LABELS[k]}.")
        values = radio.values | edits
        if 2 in edits and values[2] == 12:
            warnings.append(f"{side} · 12 kbps is below the 20 kbps bridge limit. Expect dropped traffic.")
        if 20 in edits and values[20] == 3:
            warnings.append(f"{side} · Verify split-port TX/RX mapping for this hardware and firmware.")
        if values[1] != 460 or values[13] != 1 or values[6] != 0:
            warnings.append(f"{side} · Check host settings. Field operation expects 460800, RTS/CTS and raw serial.")
        if values[2] == 12 and values[20] == 0 and edits.keys() & {2, 20}:
            raise ModemError(f"{side} · Automatic diversity is unreliable at 12 kbps.")
        for group in ((16, 17, 18, 19), (21, 25), (22, 30)):
            if edits.keys() & set(group) and sum(bool(values.get(k)) for k in group) > 1:
                raise ModemError(f"{side} · Multiple functions assigned to the same GPIO pin.")
        if edits.keys() & {4, 20, "R0", "R1"}:
            warnings.append(f"{side} · Check antenna ports, gain, supply rating and permitted power. "
                            "Automatic power control can increase output.")
        if edits.keys() & {16, 17, 18, 19, 21, 22, 24, 25, 28, 29, 30, 31}:
            warnings.append(f"{side} · Pin or failsafe behavior changes. Isolate attached equipment before writing.")
        if edits.keys() & {2, 7, 11, 12, 14, 26}:
            warnings.append(f"{side} · Throughput or delay may change. Recheck heartbeat stability before operation.")
    for k in PAIRED:
        a, b = (delta.get(k, r.values.get(k)) for r, delta in zip(radios, changes))
        if a != b:
            raise ModemError(f"{LABELS[k]} must match on both radios.")
    if any(23 in delta for delta in changes) and any(set(delta) - {23} for delta in changes):
        raise ModemError("Apply the US band separately because it can change other settings.")
    if any(set(delta) & set(PAIRED) for delta in changes):
        warnings.append("Shared settings change. A partial save can require direct USB recovery at both radios.")
    return warnings


def parse_registers(lines):
    names, values = {}, {}
    for line in lines:
        match = re.fullmatch(r"([SR])(\d{1,2}):\s*([\w /().\-]{1,40}?)\s*=\s*(-?\d{1,9})", line, re.ASCII)
        if not match:
            raise ModemError("Unexpected register response. Read the radios again.")
        kind, number, name, value = match.groups()
        key = int(number) if kind == "S" else "R" + number
        if key in names:
            raise ModemError("Duplicate register response.")
        names[key], values[key] = name, int(value)
    if not set(range(24)) <= values.keys():
        raise ModemError("Incomplete modem settings. Check the serial and RF links.")
    return names, values


class Session:
    def __init__(self, port):
        self.port = port
        self.command_mode = False

    def send(self, data):
        if self.port.write(data) != len(data):
            raise ModemError("Short serial write.")

    def reply(self, command, remote=False):
        # I5 has no mandatory terminator. Bound both inter-line silence and total time.
        deadline = time.monotonic() + (7 if remote else 3)
        data = bytearray()
        last = 0
        while time.monotonic() < deadline:
            chunk = self.port.read(min(4096, self.port.in_waiting + 1))
            if chunk:
                data.extend(chunk)
                last = time.monotonic()
                if len(data) > 8192:
                    raise ModemError("Unexpected serial stream in command mode.")
            elif data and time.monotonic() - last >= (0.65 if remote else 0.18):
                # The Jetson can still be transmitting bridge frames before the escape.
                # Accept only a final OK and demand a clean, recognized ATI immediately after.
                if command == "+++":
                    tail = bytes(data).rstrip(b"\r\n")
                    if re.search(rb"(?:^|[\r\n\x00]|\+\+\+)OK$", tail):
                        return ["OK"]
                lines = [s.strip() for s in data.decode("ascii", "replace").splitlines()
                         if s.strip() and s.strip() != command]
                if lines:
                    if lines[-1] == "OK" and len(lines) > 1:
                        lines.pop()
                    if any("ERROR" in line.upper() for line in lines):
                        raise ModemError(f"Modem rejected {command}.")
                    return lines
        raise ModemError(f"No complete reply to {command}. Check port, baud, antennas and pairing.")

    def enter(self):
        time.sleep(1.2)
        self.port.reset_input_buffer()
        for _ in range(3):
            self.send(b"+")
            time.sleep(0.05)
        time.sleep(1.15)
        if self.reply("+++") != ["OK"]:
            raise ModemError("No clean command-mode acknowledgement. No settings written.")
        self.command_mode = True

    def exit(self):
        if self.command_mode:
            self.send(b"ATO\r\n")
            time.sleep(0.15)
            self.command_mode = False

    def ask(self, command):
        if not self.command_mode or self.port.in_waiting:
            raise ModemError("Unexpected serial input. Check modem state before retrying.")
        self.send((command + "\r\n").encode("ascii"))
        return self.reply(command, command.startswith("RT"))

    def identity(self, prefix):
        lines = self.ask(prefix + "I8")
        raw = re.sub(r"^(?:device |unique )?(?:id|uid)\s*[:=]\s*", "", lines[0], flags=re.I)
        uid = re.sub(r"[-: ]", "", raw.lower().removeprefix("0x"))
        if (len(lines) != 1 or not re.fullmatch("[0-9a-f]{16}", uid)
                or int(uid, 16) in (0, 2**64 - 1)):
            raise ModemError(f"{prefix}I8 did not return a unique 64-bit device ID.")
        return uid.upper()

    def read(self, prefix):
        model = self.ask(prefix + "I")
        if len(model) != 1 or not re.fullmatch(
            r"RFD SiK 3\.(?:16|5[67]|64) on RFD900X2?(?: R\d+\.\d+)?-US", model[0], re.I
        ):
            raise ModemError(f"{prefix}I · Expected RFD900x-US SiK 3.16, 3.56, 3.57 or 3.64.")
        uid = self.identity(prefix)
        names, values = parse_registers(self.ask(prefix + "I5"))
        if "3.64" in model[0] and not set(range(32)) <= values.keys():
            raise ModemError("Incomplete SiK 3.64 snapshot.")
        return Snapshot(model[0], uid, names, values)

    def pair(self):
        local = self.read("AT")
        remote = self.read("RT")
        if local.uid == remote.uid:
            raise ModemError("Remote returned the local identity. Check the pair.")
        return local, remote

    def save(self, prefix, radio, edits):
        if self.identity(prefix) != radio.uid:
            raise ModemError("Modem identity changed during maintenance.")
        # Release occupied pins before assigning a new function.
        for key, value in sorted(edits.items(), key=lambda item: bool(item[1])):
            command = f"{prefix}{register(key)}={value}"
            if self.ask(command) != ["OK"]:
                raise ModemError(f"Unconfirmed change to {register(key)}.")
        # A bare OK is insufficient evidence that the requested values were staged.
        staged = self.read(prefix)
        if (staged.uid != radio.uid or staged.model != radio.model or staged.names != radio.names
                or any(staged.values[k] != v for k, v in edits.items())):
            raise ModemError("Staged register readback failed before saving.")
        allowed = set(edits) | ({8, 9, 10} if 23 in edits else set())
        if any(staged.values[k] != v for k, v in radio.values.items() if k not in allowed):
            raise ModemError("Additional registers changed before saving.")
        if self.ask(prefix + "&W") != ["OK"]:
            raise ModemError(f"Save was not acknowledged on {prefix}.")
        self.send((prefix + "Z\r\n").encode("ascii"))
        if prefix == "AT":
            self.command_mode = False
        else:
            time.sleep(1.2)
            waiting = self.port.in_waiting
            if waiting:
                response = self.port.read(min(waiting, 1024)).splitlines()
                if any(line.strip() not in (b"", b"RTZ", b"OK") for line in response):
                    raise ModemError("Unexpected reply to the Lynx restart command.")

    def verify(self, before, changes):
        # Only read operations may be retried. Never replay a save or reboot.
        time.sleep(4)
        self.enter()
        local = self.read("AT")
        for attempt in range(4):
            try:
                remote = self.read("RT")
                break
            except ModemError:
                if attempt == 3:
                    raise
                time.sleep(2)
                self.port.reset_input_buffer()
        for side, old, new, delta in zip(SIDES, before, (local, remote), changes):
            expected = old.values | delta
            if old.uid != new.uid or old.model != new.model or old.names != new.names:
                raise ModemError(f"{side} identity or register layout changed.")
            if 23 in delta:
                low = 915000 if delta[23] else 902000
                if not (low <= new.values[8] < new.values[9] <= low + 13000 and new.values[10] == 51):
                    raise ModemError(f"{side} US band readback failed.")
                expected.update({k: new.values[k] for k in (8, 9, 10)})
            if expected != new.values:
                raise ModemError(f"{side} settings differ from the expected readback.")
        if any(local.values.get(k) != remote.values.get(k) for k in PAIRED):
            raise ModemError("Readback mismatch between radios.")
        return local, remote


def maintain(port_name, before=None, changes=None, progress=lambda text: None):
    if before is not None:
        validate(before, changes)
    stage = "Opening the selected GS modem"
    wrote = False
    try:
        with serial.Serial(port_name, 460800, timeout=0.05, write_timeout=1,
                           rtscts=True, exclusive=True) as port:
            session = Session(port)
            try:
                stage = "Reading both modem identities and settings"
                progress(stage)
                session.enter()
                current = session.pair()
                if before is None:
                    return current
                if current != before:
                    raise ModemError("The pair changed since the last read. Review fresh settings.")
                for i, prefix in ((1, "RT"), (0, "AT")):
                    if changes[i]:
                        stage = f"Saving and restarting {SIDES[i]}"
                        progress(stage)
                        wrote = True
                        session.save(prefix, before[i], changes[i])
                session.exit()
                stage = "Waiting for the pair to relink and checking both radios"
                progress(stage)
                return session.verify(before, changes)
            finally:
                session.exit()
    except (OSError, ValueError) as exc:
        recovery = ("A partial change is possible. Keep the vehicle idle. Power-cycle both modems and check each directly "
                    "against the backup before retrying." if wrote else
                    "No settings sent. If command mode persists, power-cycle the idle GS modem.")
        raise ModemError(f"{stage} · {exc} {recovery}") from exc
