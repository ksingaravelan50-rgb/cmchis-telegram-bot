"""Termux-ready Telegram bot for CMCHIS Tamil Nadu member lookup."""

from __future__ import annotations

import asyncio
import html
import logging
import os
import sys
from typing import Optional, Set

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.error import Conflict
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from cmchis_client import CMCHISClient, LookupResult, classify_query, mask_identifier
from ocr_extractor import extract_card_numbers, mask_number

load_dotenv()

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("cmchis-bot")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
_ALLOWED_RAW = os.getenv("ALLOWED_USER_IDS", "").strip()
ALLOWED_USER_IDS: Optional[Set[int]] = (
    {int(x.strip()) for x in _ALLOWED_RAW.split(",") if x.strip().isdigit()}
    if _ALLOWED_RAW
    else None
)

client = CMCHISClient()


def _is_authorized(update: Update) -> bool:
    if not ALLOWED_USER_IDS:
        return True
    user = update.effective_user
    return bool(user and user.id in ALLOWED_USER_IDS)


def format_lookup_result(result: LookupResult, ocr_note: str = "") -> str:
    """Format CMCHIS lookup result safely as Telegram HTML."""
    header_parts = []
    if ocr_note:
        header_parts.append(html.escape(ocr_note))

    label_map = {
        "ration_card": "Ration Card",
        "urn": "CMCHIS URN",
        "mobile": "Mobile No",
    }
    label = label_map.get(result.query_type, "ID")
    header_parts.append(f"<b>{label}:</b> <code>{html.escape(result.query_value)}</code>")

    if result.error:
        header_parts.append(f"\n⚠️ {html.escape(result.error)}")
        return "\n".join(header_parts)

    if not result.found or not result.members:
        msg = result.message or "No matching record found."
        header_parts.append(f"\n❌ {html.escape(msg)}")
        return "\n".join(header_parts)

    lines = header_parts + [f"\n✅ <b>Found {len(result.members)} record(s):</b>"]
    for idx, member in enumerate(result.members, start=1):
        lines.append(f"\n<b>#{idx}</b>")
        for key, value in member.items():
            if key.startswith("_"):
                continue
            lines.append(f"• <b>{html.escape(key)}:</b> {html.escape(value)}")
        if member.get("_detail_url"):
            safe_url = html.escape(member["_detail_url"], quote=True)
            lines.append(f'• <a href="{safe_url}">View Policy Details</a>')

    output = "\n".join(lines)
    # Telegram message limit is 4096 chars
    if len(output) > 4000:
        output = output[:3960] + "\n\n...(truncated)"
    return output


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_authorized(update):
        await update.message.reply_text("⛔ Access restricted.")
        return
    await update.message.reply_text(
        "🏥 <b>CMCHIS Tamil Nadu Lookup Bot</b>\n\n"
        "Send any of these:\n"
        "• <b>Card photo</b> (Smart Ration Card / CMCHIS card) — OCR auto-reads number\n"
        "• <b>12-digit Smart Ration Card No</b> (e.g. <code>333XXXXXXXXX</code>)\n"
        "• <b>22-digit CMCHIS URN No</b>\n"
        "• <b>10-digit Mobile No</b>\n\n"
        "Commands: /start, /help",
        parse_mode=ParseMode.HTML,
    )


async def _run_lookup_and_reply(update: Update, status_msg, query_type: str, query_value: str, ocr_note: str = "") -> None:
    kwargs = {query_type: query_value}
    result = await asyncio.to_thread(client.lookup, **kwargs)
    text = format_lookup_result(result, ocr_note=ocr_note)
    await status_msg.edit_text(text, parse_mode=ParseMode.HTML, disable_web_page_preview=True)


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_authorized(update):
        await update.message.reply_text("⛔ Access restricted.")
        return
    raw = (update.message.text or "").strip()
    classified = classify_query(raw)
    if not classified:
        await update.message.reply_text(
            "❓ Please send a valid:\n"
            "• Ration Card number (8–20 alphanumeric / 12-digit Smart Card)\n"
            "• 22-digit CMCHIS URN\n"
            "• 10-digit mobile number\n"
            "• Or a clear photo of the card!"
        )
        return

    status = await update.message.reply_text("🔍 Checking CMCHIS portal...")
    await _run_lookup_and_reply(update, status, classified["type"], classified["value"])


async def handle_image(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_authorized(update):
        await update.message.reply_text("⛔ Access restricted.")
        return

    status = await update.message.reply_text("📷 Reading card number with OCR...")
    try:
        if update.message.photo:
            tg_file = await update.message.photo[-1].get_file()
        elif update.message.document:
            tg_file = await update.message.document.get_file()
        else:
            await status.edit_text("❌ Could not read image.")
            return

        data = bytes(await tg_file.download_as_bytearray())
        ocr = await asyncio.to_thread(extract_card_numbers, data)
    except Exception as exc:
        logger.exception("OCR processing failed")
        await status.edit_text(f"⚠️ OCR error: {html.escape(str(exc))}")
        return

    if not ocr.found:
        await status.edit_text(
            "❌ Card number read panna mudiyala.\n\n"
            "Tips:\n"
            "• Bright light-la glare illama photo edunga\n"
            "• Card number clear-ah theriyura maari crop pannunga\n"
            "• Illana 12-digit Ration Card / 22-digit URN number-a direct-ah type panni anuppunga"
        )
        return

    if ocr.urns:
        chosen_type, chosen_val = "urn", ocr.urns[0]
        ocr_note = f"📷 OCR detected URN ({ocr.best_angle}°): {mask_number(chosen_val)}"
    else:
        chosen_type, chosen_val = "ration_card", ocr.ration_cards[0]
        ocr_note = f"📷 OCR detected Ration Card ({ocr.best_angle}°): {mask_number(chosen_val)}"

    logger.info("Running OCR lookup type=%s id=%s", chosen_type, mask_identifier(chosen_val))
    await status.edit_text(f"{ocr_note}\n🔍 Checking CMCHIS portal...")
    await _run_lookup_and_reply(update, status, chosen_type, chosen_val, ocr_note=f"📷 OCR angle: {ocr.best_angle}°")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    err = context.error
    if isinstance(err, Conflict):
        logger.error(
            "Telegram 409 Conflict: Another instance of this bot is already running with the same token! "
            "Stop the other instance or create a new token with @BotFather."
        )
        return
    logger.exception("Unhandled bot error: %s", err)


def main() -> None:
    if not TOKEN:
        print("ERROR: TELEGRAM_BOT_TOKEN is missing. Run 'bash setup_termux.sh' or set it in .env.", file=sys.stderr)
        sys.exit(1)

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(MessageHandler(filters.PHOTO, handle_image))
    app.add_handler(MessageHandler(filters.Document.IMAGE, handle_image))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(error_handler)

    logger.info("Starting CMCHIS Telegram Bot (Termux-ready polling)...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
