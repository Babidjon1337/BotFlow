"""R7 broadcast sending engine.

Держится в рамках лимитов Telegram: не быстрее ~20 сообщений в секунду
на один бот-токен, честно обрабатывает flood-wait и блокировки.
Состав получателей зафиксирован снимком при создании рассылки.
"""
import asyncio
from uuid import UUID

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo

from config import PROXY_URL
from database.models import BotConfig
from database.requests.bot_rq import get_bot_by_id
from database.requests.broadcast_rq import (
    defer_max_attachment,
    finalize_broadcast,
    get_broadcast,
    get_broadcast_media,
    get_pending_recipients,
    mark_recipient_failed,
    mark_recipient_sent,
    mark_recipients_batch_failed,
    mark_recipients_batch_sent,
)
from loggers import logger
from services.funnel_message import to_telegram_html
from services.security import crypto

# Порция получателей на один заход в БД.
BROADCAST_CHUNK_SIZE = 100
# Пауза между сообщениями: 20 сообщений/сек — запас до лимита 30/сек.
SEND_GAP_SECONDS = 0.05
# Сколько раз ждём flood-wait для одного получателя, прежде чем пометить failed.
MAX_FLOOD_WAITS_PER_RECIPIENT = 3

_session: AiohttpSession | None = None


def _get_session() -> AiohttpSession:
    """Отдельная сессия для движка рассылок (общая с планировщиком не требуется)."""
    global _session
    if _session is None:
        _session = AiohttpSession(proxy=PROXY_URL) if PROXY_URL else AiohttpSession()
    return _session


async def close_broadcast_session() -> None:
    global _session
    if _session is not None:
        await _session.close()
        _session = None


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, TelegramForbiddenError):
        return "Пользователь заблокировал бота"
    if isinstance(exc, TelegramBadRequest):
        return f"Telegram отклонил сообщение: {exc}"
    return str(exc)[:500]


async def _deliver_one(
    bot: Bot, telegram_id: int, text: str, keyboard: InlineKeyboardMarkup | None = None
) -> None:
    """Отправка одному получателю с ожиданием flood-limits."""
    flood_waits = 0
    while True:
        try:
            await bot.send_message(
                chat_id=telegram_id, text=text, reply_markup=keyboard
            )
            return
        except TelegramRetryAfter as exc:
            flood_waits += 1
            if flood_waits >= MAX_FLOOD_WAITS_PER_RECIPIENT:
                raise
            await asyncio.sleep(exc.retry_after + 1)


async def _deliver_media_then_text(
    bot: Bot, telegram_id: int, media_assets: list, text: str,
    keyboard: InlineKeyboardMarkup | None = None,
) -> None:
    """Медиа-группа (file_id) отдельным сообщением, затем текст.

    В Telegram подпись медиа-группы ограничена 1024 символами и по ТЗ
    текст идёт отдельным сообщением — как обычное сообщение без медиа.
    Кнопка прикрепляется к текстовому сообщению.
    """
    flood_waits = 0
    while True:
        try:
            if len(media_assets) == 1:
                asset = media_assets[0]
                if asset.media_type == "video":
                    await bot.send_video(chat_id=telegram_id, video=asset.telegram_file_id, reply_markup=keyboard if not text else None)
                else:
                    await bot.send_photo(chat_id=telegram_id, photo=asset.telegram_file_id, reply_markup=keyboard if not text else None)
            else:
                media_group = [
                    InputMediaVideo(media=a.telegram_file_id, supports_streaming=True)
                    if a.media_type == "video" else InputMediaPhoto(media=a.telegram_file_id)
                    for a in media_assets
                ]
                # Unknown transport outcomes are not grounds for replaying an album.
                await bot.send_media_group(chat_id=telegram_id, media=media_group)
            break
        except TelegramRetryAfter as exc:
            flood_waits += 1
            if flood_waits >= MAX_FLOOD_WAITS_PER_RECIPIENT:
                raise
            await asyncio.sleep(exc.retry_after + 1)

    if text or (len(media_assets) > 1 and keyboard):
        await _deliver_one(bot, telegram_id, text or "Выберите действие:", keyboard)


def _tariff_button_label(tariff: dict) -> str:
    """Подпись кнопки тарифа: «Название — цена ₽»."""
    name = str(tariff.get("name") or "Тариф").strip()[:48]
    price = tariff.get("price")
    label = str(price).strip() if price is not None else ""
    return f"{name} — {label} ₽" if label else name


def _selected_broadcast_tariffs(broadcast, bot_config) -> list[dict]:
    """Тарифы, выбранные в кнопке рассылки, в порядке tariffIds (любого actionType —
    ссылка оплаты генерируется ботом на ходу, а не берётся из воронки)."""
    tariff_ids = [str(t) for t in (broadcast.button or {}).get("tariffIds") or []]
    schema = bot_config.funnel_schema or {}
    tariffs: list[dict] = []
    for node in schema.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        # Узел оплаты: kind="payment" в V2, type="payment" в старых записях.
        if node.get("kind") == "payment" or node.get("type") == "payment":
            tariffs.extend(t for t in (node.get("tariffs") or []) if isinstance(t, dict))
    by_id = {str(t.get("id")): t for t in tariffs}
    return [by_id[i] for i in tariff_ids if i in by_id]


def _max_broadcast_text(broadcast) -> str:
    # New MAX broadcasts are plain text. Legacy ones were stored as Telegram HTML.
    if broadcast.platform == "max":
        return broadcast.text
    from services.max_dialog import _plain_text

    return _plain_text(broadcast.text)


def _max_broadcast_keyboard(broadcast, bot_config) -> list[list[dict]]:
    from services.max_dialog import _callback, _http_url, _link

    button = broadcast.button or {}
    if button.get("type") == "consult" and _http_url(button.get("url")):
        return [[_link(button.get("text") or "Написать автору", button["url"])]]
    if button.get("type") != "tariffs":
        return []
    # Never substitute the entire catalog when a selected tariff was removed.
    return [
        [_callback(_tariff_button_label(t), f"tariff:{t['id']}")]
        for t in _selected_broadcast_tariffs(broadcast, bot_config)
        if t.get("isActive", t.get("is_active", True)) is not False
    ]


async def _broadcast_keyboard(broadcast, bot_config) -> InlineKeyboardMarkup | None:
    """Inline-клавиатура рассылки: ссылка-консультация или callback на оплату тарифов.

    Тарифы больше не отдают сырую ссылку из воронки: кнопка ведёт в платёжный флоу
    бота (1 тариф — сразу счёт со ссылкой оплаты; несколько — выбор тарифов с
    описаниями), чтобы рассылка продавала, а не выдавала доступ.
    """
    button = broadcast.button if isinstance(broadcast.button, dict) else None
    if not button:
        return None
    try:
        if button.get("type") == "consult":
            url = str(button.get("url") or "")
            label = str(button.get("text") or "Написать автору")
            if url.startswith(("https://", "http://")):
                return InlineKeyboardMarkup(
                    inline_keyboard=[[InlineKeyboardButton(text=label[:64], url=url[:256])]]
                )
        if button.get("type") == "tariffs":
            schema = getattr(bot_config, "funnel_schema", {}) or {}
            nodes = schema.get("nodes") or []
            payment_node = next((n for n in nodes if isinstance(n, dict) and (n.get("kind") == "payment" or n.get("type") == "payment")), None)
            if payment_node and payment_node.get("payment_mode") == "application":
                return None
            selected = _selected_broadcast_tariffs(broadcast, bot_config)
            if not selected:
                return None
            bid = str(broadcast.id)
            if len(selected) == 1:
                label = _tariff_button_label(selected[0])
                return InlineKeyboardMarkup(
                    inline_keyboard=[[
                        InlineKeyboardButton(text=label[:64], callback_data=f"bc_tariff:{bid}:0")
                    ]]
                )
            return InlineKeyboardMarkup(
                inline_keyboard=[[
                    InlineKeyboardButton(text="Выбрать тариф", callback_data=f"bc_tariffs:{bid}")
                ]]
            )
    except Exception as exc:  # кнопка не должна ломать доставку текста
        logger.warning("Рассылка %s: не удалось собрать клавиатуру: %s", broadcast.id, exc)
    return None


async def _send_pending_chunk(
    bot: Bot,
    broadcast_id: UUID,
    text: str,
    chunk: list,
    media_assets: list | None = None,
    keyboard: InlineKeyboardMarkup | None = None,
    media_error: str | None = None,
) -> bool:
    media_assets = media_assets or []
    sent_batch: list[int] = []
    failed_batch: list[tuple[int, str]] = []

    async def _flush_batches():
        nonlocal sent_batch, failed_batch
        if sent_batch:
            await mark_recipients_batch_sent(sent_batch, broadcast_id)
            sent_batch = []
        if failed_batch:
            await mark_recipients_batch_failed(failed_batch, broadcast_id)
            failed_batch = []

    from services.max_api import MaxAPI, MaxAPIError
    for recipient in chunk:
        try:
            if media_error:
                raise ValueError(media_error)
            if isinstance(bot, MaxAPI):
                from services.max_media_scope import db_attachment, send_attachments
                await send_attachments(bot, recipient.telegram_id, text, keyboard,
                                       [db_attachment(a) for a in media_assets])
            elif media_assets:
                await _deliver_media_then_text(
                    bot, recipient.telegram_id, media_assets, text, keyboard=keyboard
                )
            else:
                await _deliver_one(bot, recipient.telegram_id, text, keyboard=keyboard)
            sent_batch.append(recipient.id)
        except MaxAPIError as exc:
            if exc.code == "attachment.not.ready" and media_assets:
                # The provider explicitly rejected this send. Persist prior deliveries first.
                await _flush_batches()
                if await defer_max_attachment(broadcast_id):
                    return False
            failed_batch.append((recipient.id, "MAX не подтвердил доставку"))
        except TelegramRetryAfter as exc:
            # Persistent flood limit on this bot: flush what's sent, keep remaining pending, and stop
            await _flush_batches()
            logger.warning(
                "Рассылка %s: флуд-лимит Telegram (ждать %s с). Прерываем текущую отправку.",
                broadcast_id,
                exc.retry_after,
            )
            return False
        except Exception as exc:  # один получатель не должен остановить рассылку
            reason = "MAX не подтвердил доставку" if isinstance(bot, MaxAPI) else _friendly_error(exc)
            failed_batch.append((recipient.id, media_error or reason))
            logger.info(
                "Рассылка %s: получатель %s не доставлен: %s",
                broadcast_id,
                recipient.telegram_id,
                media_error or reason,
            )

        if len(sent_batch) + len(failed_batch) >= 20:
            await _flush_batches()

        await asyncio.sleep(SEND_GAP_SECONDS)

    await _flush_batches()
    return True


async def run_broadcast_sending(broadcast_id: UUID, bot_session: AiohttpSession | None = None) -> str:
    """Досылает все pending-получатели рассылки и финализирует статус.

    Безопасно вызывать повторно: обрабатывает только pending-записи,
    поэтому после сбоя отправка продолжается с места остановки.
    """
    broadcast = await get_broadcast(broadcast_id)
    if broadcast is None:
        return "missing"
    if broadcast.status != "sending":
        return broadcast.status

    bot_config: BotConfig | None = await get_bot_by_id(broadcast.bot_id)
    is_max = getattr(bot_config, "platform", None) == "max"
    if bot_config is None or (not is_max and not bot_config.bot_token_enc):
        logger.error("Рассылка %s: у бота нет токена, помечаем failed", broadcast_id)
        for recipient in await get_pending_recipients(broadcast_id, limit=500):
            await mark_recipient_failed(
                recipient.id, broadcast_id, "У бота не настроен токен"
            )
        final_status = await finalize_broadcast(broadcast_id)
        try:
            from services.event_bus import event_bus
            await event_bus.publish_bot(
                broadcast.bot_id,
                "broadcast:status_changed",
                {"botId": broadcast.bot_id, "broadcastId": str(broadcast_id), "status": final_status},
            )
        except Exception as exc:
            logger.warning("SSE: ошибка отправки статуса рассылки: %s", exc)
        return final_status

    if is_max:
        from services.max_access import max_client
        bot = await max_client(bot_config.id)
        text = _max_broadcast_text(broadcast)
        keyboard = _max_broadcast_keyboard(broadcast, bot_config)
    else:
        token = crypto.decrypt(bot_config.bot_token_enc)
        bot = Bot(
            token=token,
            session=bot_session or _get_session(),
            default=DefaultBotProperties(parse_mode="HTML"),
        )
        # Текст рассылки может содержать HTML из композера (жирный/курсив/ссылки).
        # Санитизируем до недопустимых Telegram-тегов и отправляем одним текстом.
        text = to_telegram_html(broadcast.text)
        keyboard = await _broadcast_keyboard(broadcast, bot_config)
    media_error = None
    try:
        media_assets = await get_broadcast_media(broadcast, "max" if is_max else "telegram")
    except ValueError:
        # Never deliver text masquerading as a successful photo broadcast.
        media_assets = []
        media_error = "Медиа рассылки недоступно для выбранного бота"
    try:
        while True:
            chunk = await get_pending_recipients(broadcast_id, BROADCAST_CHUNK_SIZE)
            if not chunk:
                break
            chunk_ok = await _send_pending_chunk(
                bot,
                broadcast_id,
                text,
                chunk,
                media_assets=media_assets,
                keyboard=keyboard,
                media_error=media_error,
            )
            if not chunk_ok:
                logger.info("Рассылка %s временно приостановлена", broadcast_id)
                break
    finally:
        final_status = await finalize_broadcast(broadcast_id)
        logger.info("Рассылка %s завершена со статусом %s", broadcast_id, final_status)
        try:
            from services.event_bus import event_bus
            await event_bus.publish_bot(
                broadcast.bot_id,
                "broadcast:status_changed",
                {"botId": broadcast.bot_id, "broadcastId": str(broadcast_id), "status": final_status},
            )
        except Exception as exc:
            logger.warning("SSE: ошибка отправки статуса завершения рассылки: %s", exc)
    return final_status
