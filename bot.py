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

WAITING_LINK, WAITING_TEXT, WAITING_TIME, WAITING_REPEAT = range(4)
CHANNELS_FILE = Path(__file__).parent / "channels.json"
DRAFTS: dict[int, dict] = {}
ACTIVE_JOBS: dict[int, dict] = {}
NEXT_JOB_ID = 1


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
    button_rows: list[list[dict]], finished: bool = False
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for idx, row in enumerate(button_rows):
        ui_row = [
            InlineKeyboardButton(text=btn["text"], url=btn["url"]) for btn in row
        ]
        if not finished and len(row) == 1:
            ui_row.append(
                InlineKeyboardButton(text="➕", callback_data=f"add_right:{idx}")
            )
        rows.append(ui_row)
    if not finished:
        rows.append(
            [InlineKeyboardButton(text="➕ Nouvelle ligne", callback_data="add_row")]
        )
        rows.append([InlineKeyboardButton(text="Finish", callback_data="finish")])
    return InlineKeyboardMarkup(rows)


async def send_preview(
    update: Update, context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    draft = DRAFTS.get(user_id)
    if not draft:
        return
    keyboard = build_preview_keyboard(draft["rows"], finished=False)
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
        "• /delcanal <id_ou_lien> — supprimer un canal\n\n"
        "Gestion des pubs programmées :\n"
        "• /pubs — voir les pubs actives avec leur numéro\n"
        "• /stop <numéro> — arrêter une pub programmée",
        parse_mode="Markdown",
    )


async def add_channel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text(
            "Utilisation : /addcanal <id_ou_lien>\n"
            "Exemples : /addcanal -1001234567890 ou /addcanal https://t.me/mon_canal",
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
        "rows": [],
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

    if query.data == "add_row" or query.data.startswith("add_right:"):
        if query.data.startswith("add_right:"):
            context.user_data["target_row"] = int(query.data.split(":", 1)[1])
        else:
            context.user_data["target_row"] = None
        await query.message.reply_text(
            "Envoie-moi le lien (URL) du bouton (ex. https://t.me/ton_canal).\n"
            "Tape /cancel pour annuler.",
        )
        return WAITING_LINK

    if query.data == "finish":
        final_keyboard = build_preview_keyboard(draft["rows"], finished=True)
        await query.message.edit_reply_markup(reply_markup=final_keyboard)
        context.user_data["finish_draft"] = {
            "photo_id": draft["photo_id"],
            "caption": draft["caption"],
            "rows": [list(r) for r in draft["rows"]],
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

    final_keyboard = build_preview_keyboard(post_data["rows"], finished=True)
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
    await bot.send_message(chat_id=chat_id_notify, text=summary)


async def scheduled_publish_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    job_id = context.job.data["job_id"]
    job_info = ACTIVE_JOBS.get(job_id)
    if not job_info:
        context.job.schedule_removal()
        return

    await publish_post(context.bot, job_info["chat_id"], job_info["post_data"])

    if job_info["remaining"] is not None:
        job_info["remaining"] -= 1
        if job_info["remaining"] <= 0:
            context.job.schedule_removal()
            ACTIVE_JOBS.pop(job_id, None)
            await context.bot.send_message(
                chat_id=job_info["chat_id"],
                text=f"La pub #{job_id} est terminée (tous les jours programmés ont été effectués).",
            )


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

    post_data["target_time"] = target_time
    context.user_data["finish_draft"] = post_data
    await update.message.reply_text(
        f"À {target_time.strftime('%H:%M')}, pendant combien de jours veux-tu publier ce contenu ?\n\n"
        "• Envoie un nombre (ex. 1, 7, 30)\n"
        "• Envoie infini pour publier tous les jours sans limite\n"
        "• /cancel pour annuler"
    )
    return WAITING_REPEAT


async def receive_repeat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    global NEXT_JOB_ID
    user_id = update.effective_user.id
    post_data = context.user_data.pop("finish_draft", None)
    if not post_data or "target_time" not in post_data:
        await update.message.reply_text(
            "Session expirée. Renvoie ton image avec un texte."
        )
        return ConversationHandler.END

    raw = update.message.text.strip().lower()
    if raw in ("infini", "∞", "toujours"):
        remaining = None
        repeat_label = "à l'infini (tous les jours)"
    else:
        try:
            remaining = int(raw)
            if remaining < 1:
                raise ValueError
            repeat_label = f"{remaining} jour(s)"
        except ValueError:
            context.user_data["finish_draft"] = post_data
            await update.message.reply_text(
                "Réponse invalide. Envoie un nombre (ex. 1, 7, 30) ou infini."
            )
            return WAITING_REPEAT

    target_time = post_data.pop("target_time")
    chat_id = post_data["chat_id"]
    job_id = NEXT_JOB_ID
    NEXT_JOB_ID += 1

    job = context.job_queue.run_daily(
        scheduled_publish_job,
        time=target_time,
        data={"job_id": job_id},
    )
    ACTIVE_JOBS[job_id] = {
        "job": job,
        "chat_id": chat_id,
        "post_data": post_data,
        "time": target_time.strftime("%H:%M"),
        "remaining": remaining,
    }
    DRAFTS.pop(user_id, None)

    await update.message.reply_text(
        f"Pub #{job_id} programmée à {target_time.strftime('%H:%M')} ({repeat_label}) "
        f"dans {len(load_channels())} canal/canaux.\n\n"
        f"Tape /stop {job_id} pour l'arrêter à tout moment, ou /pubs pour voir la liste."
    )
    return ConversationHandler.END


async def list_pubs(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not ACTIVE_JOBS:
        await update.message.reply_text("Aucune pub programmée en cours.")
        return
    lines = []
    for job_id, info in ACTIVE_JOBS.items():
        rem = "infini" if info["remaining"] is None else f"{info['remaining']} jour(s) restant(s)"
        lines.append(f"• #{job_id} — {info['time']} ({rem})")
    await update.message.reply_text(
        "Pubs programmées actives :\n" + "\n".join(lines) + "\n\nUtilise /stop <numéro> pour arrêter une pub."
    )


async def stop_pub(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not context.args:
        await update.message.reply_text("Utilisation : /stop <numéro> (ex. /stop 1)")
        return
    raw_id = context.args[0].lstrip("#")
    try:
        job_id = int(raw_id)
    except ValueError:
        await update.message.reply_text("Numéro invalide. Exemple : /stop 1")
        return
    info = ACTIVE_JOBS.pop(job_id, None)
    if not info:
        await update.message.reply_text(f"Aucune pub active avec le numéro #{job_id}.")
        return
    info["job"].schedule_removal()
    await update.message.reply_text(f"Pub #{job_id} arrêtée et supprimée.")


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

    new_btn = {"text": update.message.text.strip(), "url": url}
    target_row = context.user_data.pop("target_row", None)
    if target_row is not None and 0 <= target_row < len(draft["rows"]):
        draft["rows"][target_row].append(new_btn)
    else:
        draft["rows"].append([new_btn])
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
            CallbackQueryHandler(button_callback, pattern="^(add_row|add_right:\\d+|finish)$")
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
            WAITING_REPEAT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_repeat)
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("addcanal", add_channel))
    app.add_handler(CommandHandler("canaux", list_channels))
    app.add_handler(CommandHandler("delcanal", del_channel))
    app.add_handler(CommandHandler("pubs", list_pubs))
    app.add_handler(CommandHandler("stop", stop_pub))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(conv_handler)

    logger.info("Bot démarré...")
    app.run_polling()


if __name__ == "__main__":
    main()
