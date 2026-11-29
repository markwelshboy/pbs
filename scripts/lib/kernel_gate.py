#!/usr/bin/env python3
"""Cross-boot kernel storage gate. Acknowledgements are exact journal events."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

PATTERN = re.compile(
    r"I/O error|Buffer I/O|blk_update_request|EXT4-fs (error|warning)|"
    r"medium error|uncorrected|mpt[23]sas.*(\bfault|timeout|failed|abort)|"
    r"scsi.*(abort|timeout|offline)|sas.*timeout", re.I | re.ASCII
)

def atomic_json(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def read_json(path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default

def scan(since, runner=subprocess.run):
    # Do not use -k: journalctl -k implies the current boot.
    result = runner(["journalctl", "--since", "@" + str(since), "--no-pager",
                     "--quiet", "--all", "--output=json", "_TRANSPORT=kernel"],
                    capture_output=True, text=True, check=True, timeout=120)
    events = {}
    for line in result.stdout.splitlines():
        row = json.loads(line)
        message = row.get("MESSAGE", "")
        if isinstance(message, list):
            message = bytes(message).decode("utf-8", errors="replace")
        if not isinstance(message, str):
            raise ValueError("invalid journal MESSAGE")
        if PATTERN.search(message):
            cursor = row["__CURSOR"]
            if not isinstance(cursor, str) or not cursor:
                raise ValueError("missing journal cursor")
            event_id = hashlib.sha256(cursor.encode()).hexdigest()
            events[event_id] = {"id": event_id, "boot": row["_BOOT_ID"],
                                "timestamp_us": row["__REALTIME_TIMESTAMP"],
                                "message": message}
    return events

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--state-dir", type=Path, required=True)
    p.add_argument("--lookback-hours", type=int, default=36)
    p.add_argument("action", choices=["check", "list", "ack"])
    p.add_argument("--id", action="append", default=[])
    p.add_argument("--reason")
    args = p.parse_args()
    if os.geteuid() != 0:
        p.error("must run as root")
    if args.lookback_hours <= 0:
        p.error("lookback must be positive")
    if args.action == "ack":
        if not args.id or not args.reason or not args.reason.strip():
            p.error("ack requires at least one --id and a nonempty --reason")
    elif args.id or args.reason:
        p.error("--id and --reason are only valid with ack")
    now = int(time.time())
    success = read_json(args.state_dir / "last-success.json", {})
    since = success.get("completed_epoch", now - args.lookback_hours * 3600)
    if type(since) is not int or not 0 < since <= now:
        raise ValueError("invalid promotion timestamp; check system clock/state")
    path = args.state_dir / "kernel-acknowledgements.json"
    acks = read_json(path, {})
    if not isinstance(acks, dict):
        raise ValueError("invalid acknowledgement state")
    events = scan(since)
    pending = {k: v for k, v in events.items() if k not in acks}
    if args.action == "ack":
        if any(k not in pending for k in args.id):
            p.error("every ID must identify a currently unacknowledged matching event")
        for k in args.id:
            acks[k] = {**pending[k], "reason": args.reason.strip(),
                       "acknowledged_epoch": now}
        atomic_json(path, acks)
        print("Acknowledged exact reviewed events: " + ", ".join(args.id))
        return 0
    for k, event in events.items():
        print(json.dumps({**event, "acknowledged": k in acks}, ensure_ascii=True))
    print(f"Kernel scan since {since}: {len(pending)} unacknowledged, "
          f"{len(events)-len(pending)} acknowledged")
    return 1 if args.action == "check" and pending else 0

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as exc:
        print("Kernel gate could not complete: " + str(exc), file=sys.stderr)
        sys.exit(2)
