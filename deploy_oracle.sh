#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
echo "=== Oracle Cloud Always Free (Ubuntu) Setup ==="

sudo apt-get update -y
sudo apt-get install -y python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-eng

if [ ! -d "$APP_DIR/.venv" ]; then
  python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements-termux.txt"

if [ ! -f "$HOME/cb.env" ]; then
  read -rsp "Enter Telegram Bot Token (hidden): " BOT_TOKEN
  echo ""
  [ -z "$BOT_TOKEN" ] && { echo "ERROR: Token empty."; exit 1; }
  printf 'TOKEN=%s\n' "$BOT_TOKEN" > "$HOME/cb.env"
  chmod 600 "$HOME/cb.env"
fi

SERVICE_FILE="/etc/systemd/system/cmchis-bot.service"
sudo tee "$SERVICE_FILE" >/dev/null <<EOF
[Unit]
Description=CMCHIS Telegram Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$APP_DIR
Environment=HOME=$HOME
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/cb.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now cmchis-bot
sudo systemctl status cmchis-bot --no-pager
echo ""
echo "Done! Bot runs 24/7 automatically even after reboot."
echo "Logs: sudo journalctl -u cmchis-bot -f"
