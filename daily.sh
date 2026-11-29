#!/usr/bin/env bash
# Autonomous daily run for the combined ETF rotation paper account.
# Called by launchd (com.hezhenlin.etf-rotation-daily) on weekdays at 18:00
# and once at login; also safe to run by hand at any time (idempotent).
#
#   bash daily.sh            # full run: panels -> ledger catch-up (+ auto
#                            #   rebalance) -> dashboard -> commit + push
#   NO_GIT=1 bash daily.sh   # skip the commit/push step
set -u
cd "$(dirname "$0")"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
export PYTHONPATH=src
PY="/Users/hezhenlin/Documents/量化/.venv/bin/python"

LOGDIR="$HOME/Library/Logs/etf-rotation"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/daily.log"
if [ -f "$LOG" ] && [ "$(stat -f%z "$LOG")" -gt 5242880 ]; then
  mv "$LOG" "$LOG.1"
fi

{
  echo "===== $(date '+%Y-%m-%d %H:%M:%S') daily run start ====="
  if [ "${NO_GIT:-0}" = "1" ]; then
    "$PY" -u -m regime_expert.overseas_rotation.daily --no-git 2>&1
  else
    "$PY" -u -m regime_expert.overseas_rotation.daily 2>&1
  fi
  echo "exit=$?"
} >> "$LOG" 2>&1
