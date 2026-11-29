#!/usr/bin/env bash
# Fixed read-only output for a restricted SSH monitor. No secrets or paths.
set -Eeuo pipefail
[[ $# -eq 0 && $EUID -eq 0 ]] || exit 2
source /usr/local/lib/pbs-protection/common.sh
load_config
epoch=null
if [[ -e "$STATE_DIR/last-success.json" ]]; then
  epoch="$(jq -ce 'select(.status == "complete") | .completed_epoch | select(type == "number" and . > 0 and floor == .)' "$STATE_DIR/last-success.json")"
fi
active=false
if systemctl is-active --quiet proxmox-backup-proxy.service &&
   systemctl is-active --quiet proxmox-backup.service; then
  active=true
fi
jq -n --argjson epoch "$epoch" --argjson active "$active" \
  '{schema:1,completed_epoch:$epoch,services_active:$active}'
