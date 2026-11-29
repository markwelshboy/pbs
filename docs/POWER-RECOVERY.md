# Power recovery and independent monitoring

## November 2026 incident

PBS VM 2510 on mini was not configured to auto-start after power loss. After
startup on November 28 the protection cycle on November 29 aborted because
the HBA message "Setting default host page size to 4k" matched the substring
"fault" in "default". SMART was healthy, 13 expected backup groups were current,
and the corrected cycle 20261129T180926Z completed NAS and S3 promotion.

## Recovery checklist

- On mini, check VM 2510 onboot and startup order; confirm firmware restores
  power as appropriate. On the NAS host, confirm its VM/export recovers.
- On PBS, check datastore mount, SMART, NAS and logs. Do not clear the journal
  or edit last-success.json to make a gate pass.
- Run pbs-protection-cycle --check; catch up stale PVE backup groups if needed.
- Run the full service and check pbs-protection-status and last-success.json.
- Inspect any persistent datastore maintenance mode after an abrupt stop;
  do not clear it while another operation is legitimately running.

## Upgrade an existing PBS installation

From ddraigPC, in the existing checkout, pull main and run the tests first.
Check that no protection cycle, monthly verification or daily report is active.
Do not interrupt an active promotion. Existing timers need not be disabled
permanently, and the installer preserves existing configuration and token.

    git pull --ff-only
    python3 -m unittest discover -s tests -v
    bash ./deploy.sh pbs-mini-direct

After deployment, run pbs-protection-kernel list and pbs-protection-cycle
--check on PBS. Verify existing timers remain enabled. A cross-boot scan
may surface an older real event; investigate before acknowledging it.
Do not use --rotate-reader-token or --disable-legacy for this upgrade.

## Kernel gate

The scan uses the retained system journal across boots, since the last genuine
successful promotion (or the configured lookback on first run). A journal
command or parsing failure blocks promotion. Matching is on MESSAGE only.
The HBA fault term has a leading word boundary; faulted and fault_state still
match. Rechecks occur after verification and before the promotion marker.
A late error cannot undo mirror writes already made; destinations remain
unversioned. Retention gaps cannot be reconstructed; enable persistent
journaling and adequate retention on PBS and check the host's own logs too.

Review exact events with:

    sudo pbs-protection-kernel list

Only after investigating and resolving the underlying issue, reviewing SMART
and relevant filesystem/host logs, acknowledge specific event IDs:

    sudo pbs-protection-kernel ack --id FULL_EVENT_ID --reason 'Documented resolution'

Multiple --id arguments are supported. The audit JSON is root-only, written
atomically, and does not modify last-success.json. New events, even identical
messages with a different cursor, remain blocking. Run --check again, followed
by normal verification/promotion. The command shares the protection lock.

## Independent monitor on Docker VM

Runs as a host systemd timer, separate from PBS. It checks TCP 8007, a
host-key-verified SSH probe, PBS services and the last genuine promotion marker.
It does not grant access to backups or S3. Alert after five minutes of continuous
observed probe failure, on recovery, and at 26/36 hours since promotion.
The monitor retains last observed freshness during outages. Initial healthy
state is silent. Notifications are retried on failure. A shared power outage
or loss of the Docker VM/Telegram path cannot be detected by this monitor itself.

### Docker VM: create monitor credentials

    sudo install -d -m 0700 /etc/pbs-monitor
    sudo ssh-keygen -t ed25519 -N '' -f /etc/pbs-monitor/id_ed25519
    sudo cat /etc/pbs-monitor/id_ed25519.pub

### PBS: create narrowly restricted monitoring account

Run as root; use the Docker VM's public key only. Ensure sudo is installed.
The account needs a usable shell for SSH forced commands, but a locked password.

    useradd -m -s /bin/sh pbs-monitor
    passwd -l pbs-monitor
    install -d -o root -g root -m 0755 /etc/ssh/pbs-monitor-keys
    install -m 0644 /dev/null /etc/ssh/pbs-monitor-keys/authorized_keys
    # Write one line into the file above:
    # restrict,command="/usr/bin/sudo -n /usr/local/sbin/pbs-protection-monitor-status" ssh-ed25519 PUBLIC_KEY_FROM_DOCKER
    printf '%s\n' 'pbs-monitor ALL=(root) NOPASSWD: /usr/local/sbin/pbs-protection-monitor-status ""' > /etc/sudoers.d/pbs-monitor
    chmod 0440 /etc/sudoers.d/pbs-monitor
    visudo -cf /etc/sudoers.d/pbs-monitor

Append a Match block to the END of /etc/ssh/sshd_config (or integrate it with
existing Match blocks, avoiding changes to other users):

    Match User pbs-monitor
        AuthorizedKeysFile /etc/ssh/pbs-monitor-keys/authorized_keys
        AuthenticationMethods publickey
        PasswordAuthentication no
        PermitTTY no
        DisableForwarding yes
        ForceCommand /usr/bin/sudo -n /usr/local/sbin/pbs-protection-monitor-status

Validate with sshd -t and reload ssh (keep existing session open).
If SSH account policy disallows locked accounts, review PAM/sshd policy rather
than enabling password login. Confirm effective configuration with sshd -T
-C user=pbs-monitor,host=pbs-mini,addr=DOCKER_IP. Restrict firewall access
to Docker VM -> PBS TCP 5225 and 8007; do not open broad VLAN access.
On PBS, obtain the actual host key fingerprint:

    ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub

### Docker VM: install and test

From the repo root on Docker VM, as root:

    install -d -m 0755 /usr/local/lib/pbs-monitor
    install -m 0644 monitor/pbs_monitor.py /usr/local/lib/pbs-monitor/
    install -m 0644 monitor/pbs-monitor.{service,timer} /etc/systemd/system/
    test -e /etc/pbs-monitor/config.json || install -m 0600 monitor/pbs-monitor.json.example /etc/pbs-monitor/config.json
    # Set actual PBS address and port in config.json (example is not verified).
    # Install telegram-send if needed and configure a dedicated or existing bot
    # using telegram-send --config /etc/pbs-monitor/telegram-send.conf --configure.
    chmod 0600 /etc/pbs-monitor/telegram-send.conf
    ssh-keyscan -t ed25519 -p 5225 192.168.30.251 > /etc/pbs-monitor/known_hosts
    ssh-keygen -lf /etc/pbs-monitor/known_hosts
    # Compare fingerprint to the one obtained directly on PBS; STOP if different.
    ssh -F /dev/null -o BatchMode=yes -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes \
      -o UserKnownHostsFile=/etc/pbs-monitor/known_hosts \
      -i /etc/pbs-monitor/id_ed25519 -p 5225 pbs-monitor@192.168.30.251
    # Expected: JSON schema 1, services_active true, completed_epoch integer.
    python3 /usr/local/lib/pbs-monitor/pbs_monitor.py --config /etc/pbs-monitor/config.json \
      --state /var/lib/pbs-monitor/state.json --test-alert
    systemctl daemon-reload
    systemctl start pbs-monitor.service
    journalctl -u pbs-monitor.service -n 20 --no-pager
    systemctl enable --now pbs-monitor.timer

Do not enable until the restricted probe and test alert work. Test outage
and recovery using an isolated test config/state and an intentionally invalid
address (short test threshold), rather than stopping production PBS.
The timer's one-minute polling makes notification latency approximately
five to six minutes plus probe runtime. A TCP check is not a full API test.
