"""Webhook server for running the CMCHIS Telegram bot on Render (free, no card)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters

import cb

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("cb-server")

TOKEN = cb._clean_tok(os.getenv("TELEGRAM_BOT_TOKEN", os.getenv("TOKEN", "")))
if not TOKEN:
    raise RuntimeError("TELEGRAM_BOT_TOKEN environment variable is required.")

# Render sets RENDER_EXTERNAL_URL automatically (e.g. https://cmchis-bot.onrender.com)
BASE_URL = (
    os.getenv("WEBHOOK_URL", "").strip()
    or os.getenv("RENDER_EXTERNAL_URL", "").strip()
).rstrip("/")

# Secret header verified on every webhook POST from Telegram
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip() or hashlib.sha256(
    ("cmchis-wh:" + TOKEN).encode("utf-8")
).hexdigest()[:32]

ptb_app: Application = (
    Application.builder()
    .token(TOKEN)
    .updater(None)
    .build()
)
ptb_app.add_handler(CommandHandler(["start", "help"], cb.cmd_start))
ptb_app.add_handler(CommandHandler("id", cb.cmd_id))
ptb_app.add_handler(MessageHandler(filters.PHOTO, cb.on_img))
ptb_app.add_handler(MessageHandler(filters.Document.IMAGE, cb.on_img))
ptb_app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, cb.on_text))
ptb_app.add_error_handler(cb.on_err)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ptb_app.initialize()
    await ptb_app.start()
    if BASE_URL:
        webhook_endpoint = f"{BASE_URL}/webhook"
        try:
            await ptb_app.bot.set_webhook(
                url=webhook_endpoint,
                secret_token=WEBHOOK_SECRET,
                drop_pending_updates=False,
                allowed_updates=["message"],
            )
            log.info("Webhook registered at %s", webhook_endpoint)
        except Exception as exc:
            log.warning("Failed to set webhook at startup: %s", exc)
    else:
        log.warning("RENDER_EXTERNAL_URL / WEBHOOK_URL not set; skipping set_webhook.")
    try:
        yield
    finally:
        await ptb_app.stop()
        await ptb_app.shutdown()


app = FastAPI(title="CMCHIS Telegram Bot", lifespan=lifespan)


@app.get("/")
@app.get("/health")
async def health():
    return {"status": "ok", "service": "cmchis-telegram-bot"}


@app.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default=""),
):
    if not hmac.compare_digest(x_telegram_bot_api_secret_token, WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    payload = await request.json()
    update = Update.de_json(payload, ptb_app.bot)
    if update is not None:
        # Process asynchronously so Telegram gets a fast 200 OK during OCR
        asyncio.create_task(ptb_app.process_update(update))
    return {"ok": True}
