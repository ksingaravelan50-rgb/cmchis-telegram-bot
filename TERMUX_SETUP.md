# CMCHIS Telegram Bot — Termux Setup

## 1. Install dependencies (one time)
```bash
pkg update -y && pkg upgrade -y
pkg install -y python tesseract python-pillow libjpeg-turbo zlib git
pip install --upgrade pip
pip install -r requirements-termux.txt
```

## 2. Configure Bot Token (one time)
```bash
bash setup_termux.sh
```
Enter your token from `@BotFather` (hidden input, saved to `.env` with `chmod 600`).

## 3. Run the Bot
```bash
bash start_termux.sh
```
- Acquires `termux-wake-lock` so Android keeps Termux alive.
- Auto-restarts after transient network drops.
- Press `Ctrl + C` to stop and release wake-lock.

## 4. Battery Tip
Android **Settings -> Apps -> Termux -> Battery -> Unrestricted**

## Note on 409 Conflict
If another VM/phone is running the same bot token, stop that instance first (or generate a fresh token in `@BotFather` with `/revoke`).
