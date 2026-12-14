"""One pinned SSH connection per radio, up to four persistent PTYs."""

import queue
import threading

import paramiko

TMUX_SOCKET = "ravenstrike-radio"


def authenticate(sock, fingerprint, key):
    transport = paramiko.Transport(sock, default_window_size=32768)
    try:
        transport.get_security_options().key_types = ("ssh-ed25519",)
        transport.get_security_options().kex = ("curve25519-sha256@libssh.org",)
        transport.use_compression(True)
        transport.banner_timeout = transport.auth_timeout = 30
        transport.start_client(timeout=35)
        if transport.get_remote_server_key().fingerprint != fingerprint:
            raise ValueError(
                "Jetson host key mismatch. Verify the radio fingerprint on the Jetson."
            )
        transport.auth_publickey("raven", key)
        if not transport.is_authenticated():
            raise ValueError("SSH key rejected")
        return transport
    except Exception:
        transport.close()
        raise


def open_pty(transport, number, size):
    if number not in range(1, 5):
        raise ValueError("Invalid terminal number")
    channel = transport.open_session(timeout=20)
    channel.get_pty("xterm-256color", *size)
    # Dedicated tmux socket. Reconnect to the same numbered session after RF loss.
    channel.exec_command(
        f"exec /usr/bin/tmux -L {TMUX_SOCKET} new-session -As rf{number} -c ~/ravenstrike"
    )
    channel.settimeout(0.0)
    return channel


class Session:
    def __init__(self, radio, fingerprint, key):
        self.stream, self.sock = radio.open_terminal()
        self.events = queue.Queue(128)
        self.requests = queue.Queue(128)
        self.stop = threading.Event()
        self.sizes = {}
        self.thread = threading.Thread(target=self.run, args=(fingerprint, key), daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.stream.stop.set()

    def request(self, *request):
        try:
            self.requests.put_nowait(request)
        except queue.Full:
            self.close()
            raise ValueError("Terminal input buffer full. Reconnect and check the session.")

    def run(self, fingerprint, key):
        channels = {}
        sizes = {}
        transport = None
        self.reason = "Disconnected"
        try:
            transport = authenticate(self.sock, fingerprint, key)
            del key
            self.events.put_nowait(("ready", 0, None))
            while not self.stop.is_set() and transport.is_active():
                try:
                    op, number, data = self.requests.get(timeout=0.016)
                except queue.Empty:
                    op = None
                if op == "open":
                    channels[number] = open_pty(transport, number, data)
                    sizes[number] = data
                    self.events.put_nowait(("opened", number, None))
                elif op == "close" and number in channels:
                    channels.pop(number).close()
                elif op == "write" and number in channels:
                    channel = channels[number]
                    channel.settimeout(5.0)
                    channel.sendall(data)
                    channel.settimeout(0.0)
                for i, channel in list(channels.items()):
                    if channel.recv_ready():
                        self.events.put_nowait(("data", i, channel.recv(8192)))
                    elif channel.closed or channel.exit_status_ready():
                        channel.close()
                        del channels[i]
                        self.events.put_nowait(("closed", i, None))
                    elif self.sizes.get(i, sizes[i]) != sizes[i]:
                        sizes[i] = self.sizes[i]
                        channel.resize_pty(*sizes[i])
        except paramiko.AuthenticationException:
            self.reason = "SSH key rejected. Check the paired public key."
        except (OSError, EOFError, ValueError, paramiko.SSHException) as exc:
            self.reason = self.stream.error or str(exc) or "SSH connection closed"
        except queue.Full:
            self.reason = "Terminal display overloaded. Reconnect to resume."
        finally:
            if transport:
                transport.close()
            self.sock.close()
            self.stream.close()
            self.stop.set()
