#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ ! -f ".env" ]; then
  echo "ERROR: .env not found. Run 'bash setup_termux.sh' first."
  exit 1
fi

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock
  echo "Acquired Termux wake-lock."
fi

cleanup() {
  echo ""
  echo "Stopping bot..."
  if command -v termux-wake-unlock >/dev/null 2>&1; then
    termux-wake-unlock || true
  fi
  exit 0
}
trap cleanup INT TERM

while true; do
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting bot.py..."
  python bot.py || true
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] Bot exited. Restarting in 5s (Ctrl+C to stop)..."
  sleep 5
done
