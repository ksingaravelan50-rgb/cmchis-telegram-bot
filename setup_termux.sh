#!/usr/bin/env bash
set -euo pipefail

echo "=== CMCHIS Bot - Termux Setup ==="

if ! command -v python >/dev/null 2>&1 || ! command -v tesseract >/dev/null 2>&1; then
  echo "Installing Termux system packages..."
  pkg update -y
  pkg install -y python tesseract python-pillow libjpeg-turbo zlib git
fi

if ! python -c "import telegram, requests, bs4, dotenv, pytesseract, PIL" >/dev/null 2>&1; then
  echo "Installing missing Python packages..."
  python -m pip install "python-telegram-bot>=21.0,<23.0" requests beautifulsoup4 python-dotenv pytesseract
fi

if [ ! -f ".env" ]; then
  echo ""
  read -rsp "Enter your Telegram Bot Token (hidden): " BOT_TOKEN
  echo ""
  if [ -z "$BOT_TOKEN" ]; then
    echo "ERROR: Token cannot be empty."
    exit 1
  fi
  printf 'TELEGRAM_BOT_TOKEN=%s\n' "$BOT_TOKEN" > .env
  read -rp "Optional: Allowed Telegram User IDs (comma-separated, Enter to allow all): " ALLOWED_IDS
  if [ -n "$ALLOWED_IDS" ]; then
    printf 'ALLOWED_USER_IDS=%s\n' "$ALLOWED_IDS" >> .env
  fi
  chmod 600 .env
  echo "Saved .env securely (chmod 600)."
else
  echo ".env already exists — keeping existing token."
fi

echo ""
echo "Setup complete! Start the bot with:"
echo "  bash start_termux.sh"
