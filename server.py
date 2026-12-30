"""Webhook server for running the CMCHIS Telegram bot on Render (free, no card)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from telegram import Update
from telegram.error import InvalidToken
from telegram.ext import Application, CommandHandler, MessageHandler, filters

import cb

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("cb-server")


def _extract_token(raw: str) -> str:
    """Clean accidental env prefixes, quotes, spaces, or ANSI escapes from token."""
    s = re.sub(r"\x1b\[[0-9;?]*[A-Za-z~]", "", raw or "").strip()
    s = re.sub(r"^(?:TELEGRAM_BOT_TOKEN|TOKEN)\s*=\s*", "", s, flags=re.I).strip()
    s = s.strip("\"'`").strip()
    return re.sub(r"[^0-9A-Za-z:_-]", "", s)


RAW_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "") or os.getenv("TOKEN", "")
TOKEN = _extract_token(RAW_TOKEN)

BASE_URL = (
    os.getenv("WEBHOOK_URL", "").strip()
    or os.getenv("RENDER_EXTERNAL_URL", "").strip()
).rstrip("/")

_RAW_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
# Telegram setWebhook secret_token ONLY allows [A-Za-z0-9_-] (1-256 chars).
# Render's generateValue: true can contain '+', '/', or '=' which causes BadRequest.
WEBHOOK_SECRET = (
    hashlib.sha256(("cmchis-wh:" + (_RAW_SECRET or TOKEN)).encode("utf-8")).hexdigest()[:32]
    if (_RAW_SECRET or TOKEN)
    else ""
)

state = {
    "ready": False,
    "reason": "initializing",
    "webhook_set": False,
    "token_present": bool(TOKEN),
    "token_has_colon": ":" in TOKEN,
    "token_len": len(TOKEN),
    "has_base_url": bool(BASE_URL),
    "updates_received": 0,
    "last_update_kind": "none",
    "last_ocr": {},
}

_BG_TASKS: set[asyncio.Task] = set()
_UPDATE_LOCK = asyncio.Semaphore(1)

ptb_app: Application | None = None
if TOKEN:
    ptb_app = (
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
    if not TOKEN or ptb_app is None:
        state["reason"] = "missing_telegram_bot_token"
        log.error("Startup config error: TELEGRAM_BOT_TOKEN is empty or missing.")
        yield
        return

    log.info(
        "Starting bot (token_len=%d, has_colon=%s, has_base_url=%s)",
        state["token_len"],
        state["token_has_colon"],
        state["has_base_url"],
    )
    try:
        await ptb_app.initialize()
        await ptb_app.start()
        state["ready"] = True
        state["reason"] = "ok"
    except InvalidToken:
        state["reason"] = "invalid_telegram_bot_token"
        log.error("Startup error: Telegram rejected TELEGRAM_BOT_TOKEN (401 Unauthorized).")
        yield
        return
    except Exception as exc:
        state["reason"] = f"init_error:{type(exc).__name__}"
        log.exception("Startup initialization failed")
        yield
        return

    if BASE_URL:
        webhook_endpoint = f"{BASE_URL}/webhook"
        try:
            await ptb_app.bot.set_webhook(
                url=webhook_endpoint,
                secret_token=WEBHOOK_SECRET,
                drop_pending_updates=False,
                allowed_updates=["message"],
            )
            state["webhook_set"] = True
            log.info("Webhook registered at %s", webhook_endpoint)
        except Exception as exc:
            err_text = str(exc).replace(TOKEN, "<TOKEN>") if TOKEN else str(exc)
            state["reason"] = f"webhook_error:{type(exc).__name__}:{err_text[:120]}"
            log.warning("Failed to set webhook at startup: %s", err_text)
    else:
        log.warning("RENDER_EXTERNAL_URL / WEBHOOK_URL not set; skipping set_webhook.")

    try:
        yield
    finally:
        if state["ready"] and ptb_app is not None:
            await ptb_app.stop()
            await ptb_app.shutdown()


app = FastAPI(title="CMCHIS Telegram Bot", lifespan=lifespan)


@app.get("/")
@app.get("/health")
async def health():
    return {
        "status": "ok" if state["ready"] else "config_error",
        "service": "cmchis-telegram-bot",
        "reason": state["reason"],
        "webhook_set": state["webhook_set"],
        "token_present": state["token_present"],
        "token_has_colon": state["token_has_colon"],
        "has_base_url": state["has_base_url"],
        "updates_received": state["updates_received"],
        "last_update_kind": state["last_update_kind"],
        "last_ocr": cb.LAST_OCR or state["last_ocr"],
    }


async def _handle_update(update: Update) -> None:
    async with _UPDATE_LOCK:
        try:
            await ptb_app.process_update(update)
        except Exception as exc:
            log.exception("Update processing failed: %s", type(exc).__name__)


@app.post("/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default=""),
):
    if not state["ready"] or ptb_app is None:
        return JSONResponse(status_code=503, content={"ok": False, "reason": state["reason"]})
    if not hmac.compare_digest(x_telegram_bot_api_secret_token, WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="Invalid webhook secret")

    payload = await request.json()
    update = Update.de_json(payload, ptb_app.bot)
    if update is not None:
        state["updates_received"] += 1
        msg = update.effective_message
        if msg and msg.photo:
            state["last_update_kind"] = "photo"
        elif msg and msg.document:
            state["last_update_kind"] = "document"
        elif msg and msg.text:
            state["last_update_kind"] = "text"
        else:
            state["last_update_kind"] = "other"
        task = asyncio.create_task(_handle_update(update))
        _BG_TASKS.add(task)
        task.add_done_callback(_BG_TASKS.discard)
    return {"ok": True}
