# CMCHIS Tamil Nadu Telegram Bot

Check CMCHIS card availability (`AVAILABLE` / `NOT AVAILABLE`) and family member details using:
- **TN Smart Ration Card photo** (pure-Pillow `box_adaptive` OCR — no OpenCV needed, strictly extracts `333...` 12-digit numbers)
- **12-digit Smart Ration Card number**
- **22-digit CMCHIS URN**
- **10-digit Mobile number**

Commands: `/start`, `/help`, `/id`

## Option 1: Deploy Free on Render (No Credit Card)
1. Go to [render.com](https://render.com) and sign in with GitHub.
2. Click **New + → Blueprint** (or **Web Service**) and select this repository (`cmchis-telegram-bot`).
3. Set Environment Variables:
   - `TELEGRAM_BOT_TOKEN`: your token from `@BotFather`
   - `ALLOWED_USER_IDS`: *(optional)* comma-separated Telegram user IDs (use `/id` in the bot)
   - `SHOW_MEMBER_DETAILS`: `true` (default) or `false`
4. Click **Deploy** — Render builds the Docker image with `tesseract-ocr` and auto-registers the webhook.

> Note: Render Free tier sleeps after ~15 min of inactivity and wakes up automatically on the next Telegram message (~30–60s). You can optionally ping `/health` every 10 minutes using a free uptime monitor.

## Option 2: Oracle Cloud Always Free (24×7, No Sleep)
On an Ubuntu VM (requires a payment card for Oracle sign-up verification):
```bash
git clone <this-repo-url>
cd cmchis-telegram-bot
bash deploy_oracle.sh
```
This installs `tesseract-ocr`, creates a Python venv, prompts for your token securely (`~/cb.env`, `chmod 600`), and enables a `systemd` auto-restart service.

## Option 3: Android Termux
```bash
pkg update -y && pkg upgrade -y
pkg install -y python tesseract python-pillow libjpeg-turbo zlib libc++ git
pip install "python-telegram-bot>=21.0,<23.0" requests beautifulsoup4 python-dotenv pytesseract
python cb.py
```

## Security Notes
- Never commit `.env` or `cb.env` (already in `.gitignore`).
- Stop duplicate polling instances to avoid Telegram `409 Conflict` errors (webhook mode automatically replaces polling).
