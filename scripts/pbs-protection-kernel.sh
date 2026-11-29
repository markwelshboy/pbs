#!/usr/bin/env bash
set -Eeuo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
COMMON_LIB="/usr/local/lib/pbs-protection/common.sh"
[[ -r "$COMMON_LIB" ]] || COMMON_LIB="$SCRIPT_DIR/lib/common.sh"
source "$COMMON_LIB"
require_root
load_config
ensure_runtime_dirs
acquire_lock
exec python3 "$(dirname "$COMMON_LIB")/kernel_gate.py" --state-dir "$STATE_DIR" \
  --lookback-hours "${KERNEL_ERROR_LOOKBACK_HOURS:-36}" "$@"
