import asyncio
from pathlib import Path

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message

from config import MAIN_BOT_TG_ID
from database.requests import create_user_if_not_exists, get_user_by_tg_id
from keyboard.main_kb import main_open_button
from services.main_get_started import send_get_started
from services.main_start_card import card, try_start_widget
from services.main_rich_card import presentation_mode, try_rich_card
from services.main_start_promo import send_start_promo
from loggers import logger

main_bot_router = Router()
main_bot_router.message.filter(F.bot.id == MAIN_BOT_TG_ID)
main_bot_router.callback_query.filter(F.bot.id == MAIN_BOT_TG_ID)

# Bound the lock table and scope the critical section to DB reads/writes. The
# managing bot runs in one event loop/worker; this is not a distributed lock.
_OWNER_START_LOCKS = tuple(asyncio.Lock() for _ in range(64))
_OWNER_START_WAIT_SECONDS = 10.0


async def _open_owner(uid: int):
    user = await get_user_by_tg_id(uid)
    if user is None:
        await create_user_if_not_exists(uid)
    return user


@main_bot_router.message(CommandStart())
async def start_command_handler(message: Message, command: CommandObject | None = None):
    if not message.from_user:
        return

    # Admin gift links keep their separate redemption flow.
    payload = (command.args or "").strip() if command else ""
    if payload.lower().startswith("gl_"):
        from database.requests.access_link_rq import redeem_access_link

        ok, text = await redeem_access_link(payload[3:], message.from_user.id)
        await message.answer(text, parse_mode="HTML")
        if ok:
            await create_user_if_not_exists(message.from_user.id)
            return

    # Customer-configured greetings are handled by the individual client bots.
    try:
        uid = message.from_user.id
        is_main_private = (message.bot and message.bot.id == MAIN_BOT_TG_ID
                           and getattr(getattr(message, "chat", None), "type", None) == "private")
        if is_main_private and not payload.lower().startswith("gl_"):
            lock = _OWNER_START_LOCKS[uid % len(_OWNER_START_LOCKS)]
            await asyncio.wait_for(lock.acquire(), timeout=_OWNER_START_WAIT_SECONDS)
            try:
                user = await _open_owner(uid)
            finally:
                lock.release()
        else:
            user = await _open_owner(uid)
    except asyncio.TimeoutError:
        logger.warning("BOTFLOW_START_ACCOUNT_UNAVAILABLE reason=TIMEOUT")
        await message.answer("Не удалось открыть аккаунт. Попробуйте ещё раз через минуту.")
        return
    except Exception:
        logger.exception("Не удалось открыть аккаунт главного бота: %s", message.from_user.id)
        await message.answer("Не удалось открыть аккаунт. Попробуйте ещё раз через минуту.")
        return

    if is_main_private and not payload.lower().startswith("gl_"):
        await send_start_promo(message, main_bot_id=MAIN_BOT_TG_ID)

    keyboard = main_open_button(help_button=True, button_text="Открыть конструктор")
    mode = presentation_mode()
    if mode == "rich" and await try_rich_card(message, main_bot_id=MAIN_BOT_TG_ID, kind="start", new=user is None, keyboard=keyboard):
        return
    if mode == "widget" and await try_start_widget(message, main_bot_id=MAIN_BOT_TG_ID, new=user is None, keyboard=keyboard):
        return
    if user is not None:
        await message.answer(card(False)[2], parse_mode="HTML", reply_markup=keyboard)
        return
    await _welcome_new_owner(message, keyboard)


_WELCOME_IMAGE = Path(__file__).resolve().parents[1] / "assets" / "botflow-start.jpg"
_WELCOME_TEXT = card(True)[2]
# Telegram file IDs are bot-specific. Keep only the main bot's ID, in memory
# for this process/release, so a replacement asset can never reuse an old ID.
_welcome_file_id: str | None = None


async def _welcome_new_owner(message: Message, keyboard: InlineKeyboardMarkup) -> None:
    global _welcome_file_id

    options = dict(parse_mode="HTML", reply_markup=keyboard)
    if message.bot and message.bot.id == MAIN_BOT_TG_ID and _WELCOME_IMAGE.is_file():
        try:
            cached = _welcome_file_id
            if cached:
                try:
                    await message.answer_photo(photo=cached, caption=_WELCOME_TEXT, **options)
                    return
                except TelegramBadRequest:
                    # A different request may have already refreshed the cache.
                    if _welcome_file_id == cached:
                        _welcome_file_id = None
            sent = await message.answer_photo(
                photo=FSInputFile(_WELCOME_IMAGE), caption=_WELCOME_TEXT, **options
            )
            if sent.photo:
                _welcome_file_id = sent.photo[-1].file_id
            return
        except TelegramBadRequest:
            # The photo was explicitly rejected: one text fallback is safe.
            pass
        except Exception as exc:
            logger.warning("Обложка BotFlow: без повторной отправки (%s)", type(exc).__name__)
            return

    await message.answer(_WELCOME_TEXT, **options)


@main_bot_router.callback_query(F.data == "main_video_learning")
async def main_video_learning_handler(callback_query: CallbackQuery):
    # Keep the old callback working for already delivered welcome messages.
    await callback_query.answer()
    if isinstance(callback_query.message, Message):
        await send_get_started(callback_query.message, main_bot_id=MAIN_BOT_TG_ID)


@main_bot_router.callback_query(F.data == "main_create_bot")
async def main_create_bot_handler(callback_query: CallbackQuery):
    await callback_query.answer()
    await callback_query.message.answer(
        "Откройте BotFlow, чтобы создать бота или продолжить настройку.",
        reply_markup=main_open_button(),
    )
