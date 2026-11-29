#!/usr/bin/env python3
"""Independent PBS observer: no PBS write/admin credential."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time

def probe(c):
    try:
        with socket.create_connection((c["host"], c.get("https_port", 8007)), timeout=8):
            pass
        command = ["ssh", "-F", "/dev/null", "-o", "BatchMode=yes",
                   "-o", "StrictHostKeyChecking=yes", "-o", "IdentitiesOnly=yes",
                   "-o", "UserKnownHostsFile=" + c["known_hosts"],
                   "-o", "ConnectTimeout=8", "-i", c["identity"],
                   "-p", str(c.get("ssh_port", 5225)),
                   "pbs-monitor@" + c["host"]]
        result = subprocess.run(command, capture_output=True, text=True,
                                check=True, timeout=20)
        data = json.loads(result.stdout)
        if data.get("schema") != 1 or data.get("services_active") is not True:
            print("PBS status reports inactive services or an unsupported schema", flush=True)
            return False, None
        epoch = data["completed_epoch"]
        if epoch is not None and (type(epoch) is not int or not 0 < epoch <= time.time()+60):
            return False, None
        return True, epoch
    except (OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.SubprocessError) as exc:
        print("PBS probe failed: " + type(exc).__name__, flush=True)
        return False, None

def evaluate(state, ok, epoch, now, c):
    """Update observed state and return separate availability/freshness states."""
    if ok:
        state.pop("down_since", None)
        state["epoch"] = epoch
        availability = "up"
    else:
        state.setdefault("down_since", now)
        availability = ("down" if now - state["down_since"] >= c.get("down_seconds", 300)
                        else "pending")
    if "epoch" not in state or state["epoch"] is None:
        freshness = "unknown" if not ok else "critical"
    else:
        age = max(0, now-state["epoch"])
        freshness = ("critical" if age >= c.get("critical_hours", 36)*3600 else
                     "warning" if age >= c.get("warn_hours", 26)*3600 else "fresh")
    return availability, freshness

def save(path, state):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def deliver(c, message):
    try:
        subprocess.run([c.get("telegram_send", "/usr/bin/telegram-send"),
                        "--config", c["telegram_config"], message],
                       check=True, timeout=25, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        print("Telegram notification failed; will retry", flush=True)
        return False

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--test-alert", action="store_true")
    a = p.parse_args()
    c = json.loads(a.config.read_text())
    if not 0 < c.get("warn_hours", 26) < c.get("critical_hours", 36):
        p.error("invalid freshness thresholds")
    if c.get("down_seconds", 300) <= 0:
        p.error("invalid outage threshold")
    if a.test_alert:
        return 0 if deliver(c, "PBS independent monitor: test notification") else 1
    try:
        state = json.loads(a.state.read_text())
    except FileNotFoundError:
        state = {}
    ok, epoch = probe(c)
    now = int(time.time())
    availability, freshness = evaluate(state, ok, epoch, now, c)
    notified = state.setdefault("notified", {})
    # Initial healthy state is silent; unhealthy transitions are retried until sent.
    messages = {
        "availability": {"up": "PBS reachable again", "down": "PBS unavailable: HTTPS/SSH/service/status probe failed"},
        "freshness": {"fresh": "PBS promotion freshness restored", "warning": "PBS promotion is stale (warning)", "critical": "PBS promotion is stale or missing (critical)"}
    }
    save(a.state, state)
    failed = False
    for name, value, healthy in (("availability", availability, "up"),
                                  ("freshness", freshness, "fresh")):
        if value not in messages[name] or notified.get(name) == value:
            continue
        if name not in notified and value == healthy:
            notified[name] = value
        elif deliver(c, messages[name][value] + (" (last known promotion; live probe failed)" if name == "freshness" and not ok else "")):
            notified[name] = value
        else:
            failed = True
        save(a.state, state)
    print(f"PBS availability={availability} freshness={freshness}", flush=True)
    return int(failed)

if __name__ == "__main__":
    raise SystemExit(main())
