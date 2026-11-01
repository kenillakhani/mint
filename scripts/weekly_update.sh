#!/bin/zsh
# Weekly: new quarterly results filings (NSE XBRL) and announcements for the NIFTY 500 (~30-60 min).
set -u
cd "$(dirname "$0")/.."
LOG="data/weekly_$(date +%Y%m%d).log"
run() { echo "== $(date '+%F %T') $*" >> "$LOG"; "$@" >> "$LOG" 2>&1 || echo "!! failed: $*" >> "$LOG"; }
run .venv/bin/mint ingest-results --index "NIFTY 500" --workers 4 --since "$(date -v-15m +%Y-%m-%d)"
run .venv/bin/mint ingest --index "NIFTY 500" --no-fundamentals --announcement-days 10 --bhav-sessions 0 --period 1mo
run .venv/bin/mint analyze
echo "== $(date '+%F %T') done" >> "$LOG"
