import json
import logging
import os
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

WAITING_LINK, WAITING_TEXT, WAITING_TIME = range(3)
CHANNELS_FILE = Path(__file__).parent / "channels.json"
DRAFTS: dict[int, dict] = {}


def load_channels() -> list[str]:
    if not CHANNELS_FILE.exists():
        return []
    try:
        data = json.loads(CHANNELS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_channels(channels: list[str]) -> None:
    CHANNELS_FILE.write_text(
        json.dumps(channels, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def normalize_channel(value: str) -> str:
    raw = value.strip()
    if raw.startswith("https://t.me/") or raw.startswith("http://t.me/"):
        username = raw.split("t.me/", 1)[1].split("/", 1)[0].split("?", 1)[0]
        if username and not username.startswith("+"):
            return f"@{username}"
    if raw.startswith("t.me/"):
        username = raw.split("t.me/", 1)[1].split("/", 1)[0].split("?", 1)[0]
        if username and not username.startswith("+"):
            return f"@{username}"
    return raw


def is_valid_url(url: str) -> bool:
    try:
        parsed = urlparse(url.strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def build_preview_keyboard(
    buttons: list[dict], finished: bool = False
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for btn in buttons:
        rows.append([InlineKeyboardButton(text=btn["text"], url=btn["url"])])
    if not finished:
        rows.append(
            [InlineKeyboardButton(text="➕ Ajouter un bouton", callback_data="add_btn")]
        )
        rows.append([InlineKeyboardButton(text="Finish", callback_data="finish")])
    return InlineKeyboardMarkup(rows)


async def send_preview(
    update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    draft = DRAFTS.get(user_id)
    if not draft:
        return
    keyboard = build_preview_keyboard(draft["buttons"], finished=False)
    await context.bot.send_photo(
        chat_id=update.effective_chat.id,
        photo=draft["photo_id"],
        caption=draft["caption"],
        reply_markup=keyboard,
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(
        "Salut ! Envoie-moi une image avec un texte (légende) pour préparer ta pub de cross.\n\n"
        "Tu pourras ensuite cliquer sur ➕ Ajouter un bouton pour ajouter un bouton (lien + texte), "
        "puis sur Finish pour choisir l'heure et publier dans tes canaux.\n\n"
        "Gestion des canaux :\n"
        "• /addcanal <id_ou_lien> — enregistrer un canal\n"
        "• /canaux — voir la liste des canaux\n"
        "• /delcanal <id_ou_lien> — supprimer un canal",
        parse_mode="Markdown",
    )


async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            "Utilisation : /addcanal <id_ou_lien>\n"
            "Exemples : /addcanal -1001234567890 ou /addcanal https://t.me/mon_canal",
            parse_mode="Markdown",
        )
        return
    channel = normalize_channel(context.args[0])
    channels = load_channels()
    if channel in channels:
        await update.message.reply_text(
            f"Le canal {channel} est déjà enregistré.", parse_mode="Markdown"
        )
        return
    channels.append(channel)
    save_channels(channels)
    await update.message.reply_text(
        f"Canal {channel} enregistré !\nAssure-toi que le bot est bien administrateur de ce canal.",
        parse_mode="Markdown",
    )


async def list_channels(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    channels = load_channels()
    if not channels:
        await update.message.reply_text(
            "Aucun canal enregistré. Ajoute-en un avec /addcanal <id_ou_lien>.",
            parse_mode="Markdown",
        )
        return
    lines = "\n".join(f"• {c}" for c in channels)
    await update.message.reply_text(
        f"Canaux enregistrés ({len(channels)}) :\n{lines}",
        parse_mode="Markdown",
    )


async def del_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            "Utilisation : /delcanal <id_ou_lien>", parse_mode="Markdown"
        )
        return
    channel = normalize_channel(context.args[0])
    channels = load_channels()
    if channel not in channels:
        await update.message.reply_text(
            f"Canal {channel} introuvable.", parse_mode="Markdown"
        )
        return
    channels.remove(channel)
    save_channels(channels)
    await update.message.reply_text(
        f"Canal {channel} supprimé.", parse_mode="Markdown"
    )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    DRAFTS[user_id] = {
        "photo_id": update.message.photo[-1].file_id,
        "caption": update.message.caption or "",
        "buttons": [],
    }
    await send_preview(update, context, user_id)
    return ConversationHandler.END


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id
    draft = DRAFTS.get(user_id)
    if not draft:
        await query.message.reply_text("Envoie d'abord une image avec un texte.")
        return ConversationHandler.END

    if query.data == "add_btn":
        await query.message.reply_text(
            "Envoie-moi le lien (URL) du bouton (ex. https://t.me/ton_canal).\n"
            "Tape /cancel pour annuler.",
            parse_mode="Markdown",
        )
        return WAITING_LINK

    if query.data == "finish":
        final_keyboard = build_preview_keyboard(draft["buttons"], finished=True)
        await query.message.edit_reply_markup(reply_markup=final_keyboard)
        context.user_data["finish_draft"] = {
            "photo_id": draft["photo_id"],
            "caption": draft["caption"],
            "buttons": list(draft["buttons"]),
            "chat_id": query.message.chat_id,
        }
        await query.message.reply_text(
            "À quelle heure veux-tu publier ce contenu ?\n\n"
            "• **HH:MM** (ex. 14:30 ou 20:00)\n"
            "• **maintenant** pour publier tout de suite\n"
            "• /cancel pour annuler",
            parse_mode="Markdown",
        )
        return WAITING_TIME

    return ConversationHandler.END


async def publish_post(bot, chat_id_notify: int, post_data: dict) -> None:
    channels = load_channels()
    if not channels:
        await bot.send_message(
            chat_id=chat_id_notify,
            text="Aucun canal enregistré. Ajoute des canaux avec /addcanal <id_ou_lien>.",
            parse_mode="Markdown",
        )
        return

    final_keyboard = build_preview_keyboard(post_data["buttons"], finished=True)
    sent_ok, failed = [], []
    for ch in channels:
        try:
            await bot.send_photo(
                chat_id=ch,
                photo=post_data["photo_id"],
                caption=post_data["caption"],
                reply_markup=final_keyboard,
            )
            sent_ok.append(ch)
        except Exception as e:
            logger.warning("Échec d'envoi vers %s : %s", ch, e)
            failed.append(f"{ch} ({e})")

    summary = f"Publication terminée ! Envoyé dans {len(sent_ok)}/{len(channels)} canal/canaux."
    if failed:
        summary += "\n\nÉchecs :\n" + "\n".join(f"• {f}" for f in failed)
    await bot.send_message(
        chat_id=chat_id_notify, text=summary, parse_mode="Markdown"
    )


async def scheduled_publish_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data
    await publish_post(context.bot, data["chat_id"], data["post_data"])


async def receive_time(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    post_data = context.user_data.pop("finish_draft", None)
    if not post_data:
        await update.message.reply_text(
            "Session expirée. Renvoie ton image avec un texte."
        )
        return ConversationHandler.END

    raw_time = update.message.text.strip().lower()
    chat_id = post_data["chat_id"]

    if raw_time in ("maintenant", "now"):
        await publish_post(context.bot, chat_id, post_data)
        DRAFTS.pop(user_id, None)
        return ConversationHandler.END

    try:
        target_time = datetime.strptime(raw_time, "%H:%M").time()
    except ValueError:
        context.user_data["finish_draft"] = post_data
        await update.message.reply_text(
            "Format invalide. Envoie **HH:MM** (ex. 18:30) ou **maintenant**.",
            parse_mode="Markdown",
        )
        return WAITING_TIME

    now = datetime.now()
    run_at = datetime.combine(now.date(), target_time)
    if run_at <= now:
        run_at += timedelta(days=1)

    context.job_queue.run_once(
        scheduled_publish_job,
        when=(run_at - now).total_seconds(),
        data={"chat_id": chat_id, "post_data": post_data},
    )
    DRAFTS.pop(user_id, None)
    await update.message.reply_text(
        f"Publication programmée pour **{run_at.strftime('%H:%M')} ({run_at.strftime('%d/%m/%Y')})** "
        f"dans **{len(load_channels())}** canal/canaux.",
        parse_mode="Markdown",
    )
    return ConversationHandler.END


async def receive_link(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    url = update.message.text.strip()
    if not is_valid_url(url):
        await update.message.reply_text(
            "Lien invalide. Envoie un lien qui commence par https:// ou http://.",
            parse_mode="Markdown",
        )
        return WAITING_LINK
    context.user_data["pending_url"] = url
    await update.message.reply_text("Super ! Maintenant envoie-moi le texte du bouton.")
    return WAITING_TEXT


async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user_id = update.effective_user.id
    draft = DRAFTS.get(user_id)
    url = context.user_data.pop("pending_url", None)
    if not draft or not url:
        await update.message.reply_text(
            "Session expirée. Renvoie ton image avec un texte."
        )
        return ConversationHandler.END

    draft["buttons"].append({"text": update.message.text.strip(), "url": url})
    await send_preview(update, context, user_id)
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("pending_url", None)
    context.user_data.pop("finish_draft", None)
    await update.message.reply_text("Action annulée.")
    return ConversationHandler.END


def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Variable d'environnement BOT_TOKEN manquante.")

    app = Application.builder().token(token).build()

    conv_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(button_callback, pattern="^(add_btn|finish)$")
        ],
        states={
            WAITING_LINK: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_link)
            ],
            WAITING_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_text)
            ],
            WAITING_TIME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_time)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("addcanal", add_channel))
    app.add_handler(CommandHandler("canaux", list_channels))
    app.add_handler(CommandHandler("delcanal", del_channel))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(conv_handler)

    logger.info("Bot démarré...")
    app.run_polling()


if __name__ == "__main__":
    main()
