#!/bin/zsh
# After-close daily update: prices, full-market bhavcopy, analysis, paper decision when due.
# Safe to re-run: every step is idempotent. Logs to data/daily_YYYYMMDD.log.
set -u
cd "$(dirname "$0")/.."
LOG="data/daily_$(date +%Y%m%d).log"
run() { echo "== $(date '+%F %T') $*" >> "$LOG"; "$@" >> "$LOG" 2>&1 || echo "!! failed: $*" >> "$LOG"; }
run .venv/bin/mint ingest --index "NIFTY 500" --no-fundamentals --announcement-days 3 --bhav-sessions 3 --period 1y
run .venv/bin/mint ingest-market --since "$(date -v-20d +%Y-%m-%d)"
run .venv/bin/mint analyze
run .venv/bin/mint paper record
echo "== $(date '+%F %T') done" >> "$LOG"
