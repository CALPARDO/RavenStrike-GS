# Radio terminal

**Tools → Terminal…** opens a separate window. SSH uses the connected Field radio with no IP fallback. Both ends need the updated software. The Jetson needs OpenSSH server and tmux installed. The gateway starts a dedicated sshd on demand without opening a TCP port.

## Pair once

Use a trusted local connection for setup. On the Mac, choose an existing Ed25519 key or create a dedicated passphrase-protected key at an unused path.

```sh
mkdir -p ~/.ssh
ssh-keygen -t ed25519 -f ~/.ssh/ravenstrike_radio
ssh-keygen -lf ~/.ssh/ravenstrike_radio.pub
```

Copy only the public file to the Jetson as `~/ravenstrike_radio.pub`. Compare its fingerprint on the Jetson with the Mac output before authorizing it. Pairing grants a full shell as **raven**.

On the parked Jetson, as raven, verify the operator fingerprint with `ssh-keygen -lf ~/ravenstrike_radio.pub`. Then run these commands from Bash with the existing development overlay.

```bash
cd ~/ravenstrike/ugv-health-preview
source scripts/rosenv.sh
colcon --log-base .colcon/log build --paths src/ugv_comms \
  --build-base .colcon/build --install-base .colcon/install --packages-select ugv_comms
bash scripts/pair_radio_ssh.sh ~/ravenstrike_radio.pub
sudo systemctl restart ravenstrike-field-radio
```

Save the **Jetson radio host fingerprint** printed last. It differs from the operator fingerprint and the regular network host key. Verify any change directly on the Jetson with `ssh-keygen -lf ~/.config/ravenstrike/radio-ssh/host.pub`.

## Connect

1. Run an updated GS build. For source runs, install requirements.txt into the GS virtual environment.
2. Connect the Field radio with the Jetson in standby and wait for idle status.
3. Open **Tools → Terminal…**, select the Mac private key and paste the Jetson host fingerprint including `SHA256:`. Connect and enter the key passphrase if prompted.
4. Run `hostname`, `tty` and `pwd`. Expect the Jetson hostname, a PTY and initially `~/ravenstrike`.

Up to four numbered tmux sessions share one SSH connection. Reopen the same tab number after a radio drop to resume. By default, leaving idle disconnects SSH. To keep an open shell during operation, clear **Disconnect radio SSH when Lynx leaves idle standby** in **Preferences** and save. Rechecking it while busy disconnects the shell immediately. New connections still require idle standby. Stale status or a lost link still closes SSH. **Disconnecting can leave programs running.** Use `exit` in each shell to end it. A gateway restart or reboot can terminate sessions. Limit verbose output on the shared radio. The ACK time measures radio transport latency.

To revoke access while parked, move `~/.config/ravenstrike/radio-ssh/authorized_keys` outside the pairing directory and restart the field radio service. Regular SSH keys are independent.
