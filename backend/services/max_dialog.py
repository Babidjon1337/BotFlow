"""Private sales and subscription conversations for connected MAX bots."""

from asyncio import sleep
from decimal import Decimal
from hashlib import sha256
from html import unescape
import re
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from sqlalchemy import select

from config import WEBHOOK_URL
from database.models import BotConfig, Lead, async_session
from database.requests.client_payment_rq import (
    cancel_client_payment_subscription,
    create_client_payment,
    get_client_payment,
    get_messenger_subscription_payment_lead_id,
    get_unlinked_messenger_renewal,
    mark_client_payment_succeeded,
    resume_client_payment_subscription,
)
from database.requests.tariff_rq import list_tariffs_by_bot_id
from database.requests.recurring_identity_rq import RECURRING_HOLD, RecurringIdentityConflict, ensure_recurring_purchase_available
from database.requests.user_rq import create_reminder, get_lead
from handlers.user_bot import (
    _get_lead_active_subscription_cards,
    _get_node_button_text,
    _get_payment_node,
    _get_start_node,
)
from loggers import logger
from schemas.funnel import TariffSchema
from services.funnel_message import to_telegram_html
from services.funnel_schema import parse_stored_funnel_schema
from services.funnel_tariff_sync import _extract_tariff_dict, hydrate_funnel_tariffs
from services.max_access import delivery_items, max_client, verify_groups
from services.max_api import MaxAPIError
from services.payment_fulfillment import process_client_payment_fulfillment
from services.payment_link import (
    RecurringPaymentDisabledError,
    generate_payment_link,
    get_checkout_page_url,
)


def _callback(text, payload):
    return {"type": "callback", "text": text[:128], "payload": payload}


def _link(text, url):
    return {"type": "link", "text": text[:128], "url": url}


def _http_url(value):
    if not value:
        return None
    try:
        url = urlsplit(value.strip())
    except ValueError:
        return None
    return value.strip() if url.scheme in {"http", "https"} and url.netloc else None


def _plain_text(value):
    html = to_telegram_html(value or "")
    html = re.sub(r"<a href=\"([^\"]+)\">(.*?)</a>", r"\2 (\1)", html, flags=re.DOTALL)
    html = re.sub(r"<br\s*/?>|</(?:p|li|div|blockquote)>", "\n", html)
    return unescape(re.sub(r"<[^>]*>", "", html)).strip()


def _node_text(node):
    content = getattr(node, "content", "")
    return _plain_text(content if isinstance(content, str) else content.text)


def _private_action(update):
    kind = update.get("update_type")
    if kind == "bot_started":
        return update.get("user"), "start", None, None
    message = update.get("message") or {}
    if (message.get("recipient") or {}).get("chat_type") != "dialog":
        return None, None, None, None
    body = message.get("body") or {}
    if kind == "message_created":
        command = (body.get("text") or "").strip().split(maxsplit=1)
        action = {"/start": "start", "/sub": "my_subscriptions", "/help": "my_subscriptions"}
        return message.get("sender"), action.get(command[0].lower()) if command else None, None, None
    if kind == "message_callback":
        callback = update.get("callback") or {}
        user = callback.get("user") or {}
        recipient = message["recipient"].get("user_id")
        if recipient is not None and recipient != user.get("user_id"):
            return None, None, None, None
        return user, callback.get("payload"), callback.get("callback_id"), body.get("mid")
    return None, None, None, None


async def _start_lead(bot_id, user, agreed, start_step):
    """Create or update a MAX lead without scheduling Telegram reminders."""
    async with async_session() as session, session.begin():
        bot = await session.scalar(
            select(BotConfig).where(BotConfig.id == bot_id).with_for_update(of=BotConfig)
        )
        if not bot or bot.platform != "max" or bot.status != "active":
            return None
        lead = await session.scalar(
            select(Lead).where(
                Lead.bot_id == bot_id,
                Lead.telegram_id == user["user_id"],
                Lead.is_archived.is_(False),
            )
        )
        if lead is None:
            lead = Lead(
                bot_id=bot_id,
                telegram_id=user["user_id"],
                agreed_to_tos=False,
                current_step_id="awaiting_agreement",
            )
            session.add(lead)
            bot.users_count = (bot.users_count or 0) + 1
        if agreed and not lead.agreed_to_tos:
            lead.agreed_to_tos = True
            lead.current_step_id = start_step
        lead.username = (user.get("username") or "")[:255] or None
        lead.first_name = (user.get("first_name") or user.get("name") or "")[:255] or None
        return lead


def _legal_rows(bot_config, funnel):
    settings = getattr(funnel, "global_settings", None)
    offer = bot_config.offer_url or getattr(settings, "legal_offer_url", None)
    if bot_config.offer_slug and WEBHOOK_URL:
        offer = f"{WEBHOOK_URL.rstrip('/')}/legal/{bot_config.offer_slug}"
    privacy = getattr(settings, "legal_privacy_url", None)
    return [
        [_link(label, url)]
        for label, candidate in (
            ("Публичная оферта", offer),
            ("Политика конфиденциальности", privacy),
        )
        if (url := _http_url(candidate))
    ]


def _welcome_rows(start_node, checkout, *, show_subscriptions=False):
    mode = getattr(checkout, "payment_mode", "auto")
    old_button = getattr(start_node, "button", None)
    manager_url = _http_url(getattr(checkout, "manager_url", None))
    if old_button and old_button.type == "url" and (url := _http_url(old_button.url)):
        rows = [[_link(old_button.text, url)]]
    elif mode == "application" and manager_url:
        rows = [[_link(_get_node_button_text(start_node, "Связаться с менеджером"), manager_url)]]
    else:
        rows = [[_callback(_get_node_button_text(start_node, "Выбрать тариф"), "tariffs")]]
        if mode == "hybrid" and manager_url:
            rows.append([_link(getattr(start_node, "button_text2", None) or "Связаться с менеджером", manager_url)])
    if show_subscriptions:
        rows.append([_callback("Мои подписки", "my_subscriptions")])
    return rows


async def _has_subscription_view(bot_config, max_user_id):
    """Use the same bot-scoped paid history as /sub, including archived leads."""
    try:
        if await _get_lead_active_subscription_cards(bot_config, telegram_id=max_user_id):
            return True
        return await get_unlinked_messenger_renewal(bot_config.id, max_user_id) is not None
    except Exception:
        # A failed history lookup must not stop the buyer opening the offer.
        logger.warning("Не удалось проверить подписки для приветствия MAX-бота %s", bot_config.id, exc_info=True)
        return False


async def _show_subscriptions(send, bot_config, lead, action, *, max_user_id=None):
    if lead is None and max_user_id is None:
        await send("У вас нет активных подписок в этом боте.")
        return
    notice = ""
    command, _, target = action.partition(":")
    if command in {"cancel_sub", "resume_sub"}:
        change = (
            cancel_client_payment_subscription
            if command == "cancel_sub"
            else resume_client_payment_subscription
        )
        lead_id = lead.id if max_user_id is None else await get_messenger_subscription_payment_lead_id(
            target, bot_id=bot_config.id, telegram_id=max_user_id,
        )
        if lead_id is None:
            await send("Подписка не найдена.")
            return
        try:
            payment = await change(payment_id=target, lead_id=lead_id, bot_id=bot_config.id)
        except ValueError as exc:
            await send(str(exc))
            return
        if not payment:
            await send("Подписка не найдена.")
            return
        notice = (
            "Автосписание отключено. Уже оплаченный период не изменился."
            if command == "cancel_sub"
            else "Автосписание включено."
        )
    cards = (
        await _get_lead_active_subscription_cards(bot_config, lead)
        if max_user_id is None else
        await _get_lead_active_subscription_cards(bot_config, telegram_id=max_user_id)
    )
    if not cards and max_user_id is not None and not notice:
        payment = await get_unlinked_messenger_renewal(bot_config.id, max_user_id)
        if payment is not None:
            snapshot = payment.tariff_snapshot or {}
            name = snapshot.get("name") or snapshot.get("title") or "Тариф"
            await send(
                f"Оплата за продление подтверждена: {name} · {_price(payment.amount)}.\n"
                "Не удалось связать оплату с исходной подпиской. "
                "Не оплачивайте повторно и обратитесь к владельцу бота."
            )
            return
    if not cards:
        await send(notice or "У вас нет активных подписок в этом боте.")
        return
    if notice:
        await send(notice)
    for payment, _, expires_at in cards:
        snapshot = payment.tariff_snapshot or {}
        name = snapshot.get("name") or snapshot.get("title") or "Тариф"
        renew = snapshot.get("auto_renew", True)
        withheld = bool(snapshot.get("duplicate_recurring_registration"))
        historical = bool(snapshot.get("recurring_paid_without_agreement"))
        rows = []
        if renew:
            rows.append([_callback("Отключить автосписание", f"cancel_sub:{payment.id}")])
        elif not (withheld or historical):
            rows.append([_callback("Включить автосписание", f"resume_sub:{payment.id}")])
        suffix = ""
        if snapshot.get("recurring_identity_conflict"):
            suffix = f"\n\n{RECURRING_HOLD}"
        elif withheld:
            suffix = "\n\nЭта покупка оплачена отдельно. Второе автопродление не подключалось."
        elif historical:
            suffix = "\n\nУ этой оплаты нет отдельного автопродления. Управление находится в актуальной карточке."
        await send(
            f"{name}\nСтоимость: {_price(payment.amount)}\n"
            f"Оплаченный период до: {expires_at:%d.%m.%Y %H:%M} UTC\n"
            f"Автопродление {'включено' if renew else 'отключено'}.{suffix}",
            rows,
        )


def _price(value):
    amount = Decimal(str(value))
    if amount == 0:
        return "Бесплатно"
    precision = ",.0f" if amount == amount.to_integral_value() else ",.2f"
    return format(amount, precision).replace(",", " ").replace(".", ",") + " ₽"


async def _verify_delivery(bot_config, snapshot, http_session=None):
    items = delivery_items(snapshot)
    if any(item.get("type") not in {"group", "link", "text"} for item in items):
        raise ValueError("Тариф содержит тип выдачи, который не поддерживается в MAX.")
    chat_ids = list(dict.fromkeys(
        str(item.get("chatId") or item.get("chat_id") or "")
        for item in items
        if item.get("type") == "group"
    ))
    await verify_groups(bot_config, chat_ids, http_session)


async def _max_photo_tokens(bot_id, node, *, strict=False):
    """Resolve local, bot-owned UUIDs only. A scheduled photo must not disappear silently."""
    from database.requests.media_rq import get_bot_media_asset

    def field(obj, snake, camel):
        return obj.get(camel, obj.get(snake)) if isinstance(obj, dict) else getattr(obj, snake, None)

    tokens = []
    items = list(field(node, "media_assets", "mediaAssets") or [])
    if not items and field(node, "media_file_id", "mediaFileId"):
        items = [node]
    for media in items[:10]:
        ref = field(media, "media_file_id", "mediaFileId")
        local_id = field(media, "media_asset_id", "mediaAssetId")
        if isinstance(ref, str) and ref.startswith("max:"):
            try:
                asset_id = UUID(ref[4:])
            except ValueError:
                asset_id = None
            if asset_id and (not local_id or str(local_id) == str(asset_id)):
                asset = await get_bot_media_asset(bot_id, asset_id)
                if asset and asset.media_type == "photo" and asset.telegram_file_id.startswith("max:") and asset.telegram_file_id[4:]:
                    tokens.append(asset.telegram_file_id[4:])
                    continue
        if strict:
            raise ValueError("Фото MAX не найдено у выбранного бота")
    return tokens


async def send_max_media(api, user_id, text, buttons, tokens):
    """One attempt. Only the durable caller may reschedule a confirmed rejection."""
    if not tokens:
        return await api.send_message(user_id, text, buttons=buttons)
    return await api.send_message(user_id, text, buttons=buttons, image_tokens=tokens)


async def _show_tariff(send, checkout, tariff):
    mode = tariff.sales_mode or getattr(checkout, "payment_mode", "auto")
    manager_url = _http_url(tariff.manager_url or getattr(checkout, "manager_url", None))
    description = _plain_text(tariff.description)
    text = "\n\n".join(filter(None, (_node_text(checkout), tariff.name, description)))
    price = _price(tariff.price)
    if tariff.payment_type == "recurring":
        from keyboard.user_kb import format_period_suffix

        price += f" {format_period_suffix(tariff.recurring_period)}"
    text += f"\n\nСтоимость: {price}"
    rows = []
    if mode not in {"manual", "application"}:
        label = "Получить доступ" if tariff.price == 0 else "Перейти к оплате"
        rows.append([_callback(tariff.button_text or label, f"buy:{tariff.id}")])
    if mode in {"manual", "application", "hybrid"}:
        if manager_url:
            rows.append([_link("Связаться с менеджером", manager_url)])
        elif mode != "hybrid":
            text += "\n\nСвязь с менеджером временно недоступна."
    rows.append([_callback("К тарифам", "tariffs")])
    await send(text, rows, photo_node=tariff if tariff.media_assets else checkout)


async def _create_invoice(send, bot_config, lead, tariff, origin, http_session):
    snapshot = tariff.model_dump(by_alias=True)
    try:
        await _verify_delivery(bot_config, snapshot, http_session)
    except ValueError:
        await send("Сейчас бот не может выдать содержимое тарифа. Обратитесь к владельцу бота.")
        return

    free = tariff.price == 0
    provider = "free" if free else (bot_config.payment_provider or "").lower()
    if provider not in {"free", "yookassa", "robokassa", "prodamus"} or (
        not free and not bot_config.payment_creds_enc
    ):
        await send("Оплата временно недоступна. Обратитесь к владельцу бота.")
        return
    # Repeated clicks on one offer and webhook retries share the same order.
    # A free access grant has one order per active lead and tariff.
    order_scope = "free" if free else origin
    key = sha256(f"max:{bot_config.id}:{lead.id}:{tariff.id}:{order_scope}".encode()).hexdigest()
    payment = await create_client_payment(
        bot_id=bot_config.id,
        lead_id=lead.id,
        provider=provider,
        tariff=snapshot,
        idempotence_key=key,
    )
    await _send_payment(send, bot_config, lead, payment, http_session)


async def _send_payment(send, bot_config, lead, payment, http_session):
    provider = payment.provider
    if provider == "free":
        if payment.fulfillment_status == "succeeded":
            await send("Бесплатный тариф уже оформлен.")
            return
        if payment.status != "succeeded":
            await mark_client_payment_succeeded(
                payment_id=payment.id,
                bot_id=bot_config.id,
                provider="free",
                provider_payment_id=f"free_{payment.id}",
                amount=Decimal("0.00"),
                currency="RUB",
                telegram_id=lead.telegram_id,
            )
        await process_client_payment_fulfillment(payment.id, http_session)
        return
    if payment.status == "succeeded":
        await send("Этот счёт уже оплачен.", [[_callback("Мои подписки", "my_subscriptions")]])
        return

    try:
        if provider == "yookassa":
            await ensure_recurring_purchase_available(payment)
        payment_url = (
            get_checkout_page_url(payment.id)
            if provider == "yookassa"
            else await generate_payment_link(
                bot_config=bot_config,
                amount=float(payment.amount),
                description=payment.tariff_snapshot["name"],
                lead_telegram_id=lead.telegram_id,
                client_payment=payment,
                installments=payment.tariff_snapshot.get("installments", False),
            )
        )
    except RecurringIdentityConflict as exc:
        await send(str(exc), [[_callback("Мои подписки", "my_subscriptions")]])
        return
    except RecurringPaymentDisabledError:
        await send("Оплата по подписке временно недоступна.")
        return
    if not payment_url:
        await send("Не удалось создать ссылку на оплату. Попробуйте ещё раз.")
        return
    await send(
        f"{payment.tariff_snapshot['name']}\nК оплате: {_price(payment.amount)}",
        [[_link("Оплатить", payment_url)]],
    )


async def _send_choices(send, text, rows):
    for offset in range(0, len(rows), 30):
        await send(text, rows[offset:offset + 30])


async def send_invoice(bot_config, user_id, tariffs):
    """Send an owner-selected set of invoice choices tied to a specific lead."""
    lead = await get_lead(bot_config.id, user_id)
    if not lead:
        raise ValueError("Клиент MAX не найден.")
    api = await max_client(bot_config.id)
    provider = (bot_config.payment_provider or "").lower()
    if any(Decimal(str(tariff["price"])) > 0 for tariff in tariffs) and (
        provider not in {"yookassa", "robokassa", "prodamus"} or not bot_config.payment_creds_enc
    ):
        raise ValueError("Сначала подключите платёжную систему для платных тарифов.")
    for tariff in tariffs:
        await _verify_delivery(bot_config, tariff)
    batch_id = uuid4()
    rows = []
    for tariff in tariffs:
        if Decimal(str(tariff["price"])) == 0:
            scope = f"max:{bot_config.id}:{lead.id}:{tariff['id']}:free"
            purchase_key = sha256(scope.encode()).hexdigest()
            payment_provider = "free"
        else:
            purchase_key = None
            payment_provider = provider
        payment = await create_client_payment(
            bot_id=bot_config.id,
            lead_id=lead.id,
            provider=payment_provider,
            tariff=tariff,
            invoice_batch_id=batch_id,
            idempotence_key=purchase_key,
        )
        rows.append([_callback(
            f"{tariff['name']} · {_price(payment.amount)}", f"manual_invoice:{payment.id}"
        )])
    async def send(text, buttons):
        await api.send_message(user_id, text, buttons=buttons)

    await _send_choices(send, "Вам выставили счёт. Выберите тариф.", rows)


async def handle_update(bot_config, update, http_session):
    """Handle a verified MAX webhook for a single bot."""
    if bot_config.platform != "max" or bot_config.status != "active":
        return
    user, action, callback_id, message_id = _private_action(update)
    if (
        not user or user.get("is_bot") or not isinstance(action, str)
        or type(user.get("user_id")) is not int
    ):
        return
    try:
        api = await max_client(bot_config.id)
    except ValueError:
        return

    async def send(text, rows=None, photo_node=None):
        if getattr(photo_node, "kind", None) in {"message","reminder"} and any(
            getattr(m,"media_type",None) != "photo" for m in getattr(photo_node,"media_assets",[]) or []
        ):
            from services.max_media_scope import node_attachments, send_attachments
            typed = await node_attachments(bot_config.id, photo_node, keyboard=bool(rows))
            await send_attachments(api,user["user_id"],text,rows,typed)
            return
        photos = await _max_photo_tokens(bot_config.id, photo_node) if photo_node else []
        if not photos:
            await api.send_message(user["user_id"], text, buttons=rows)
            return
        for delay in (0, 0.4, 0.8):
            if delay:
                await sleep(delay)
            try:
                await api.send_message(user["user_id"], text, buttons=rows, image_tokens=photos)
                return
            except MaxAPIError as exc:
                # Retry only a response that explicitly rejected the attachment.
                if exc.code != "attachment.not.ready":
                    raise
        logger.info("Вложение MAX не обработано для бота %s; отправляем текст", bot_config.id)
        await api.send_message(user["user_id"], text, buttons=rows)

    if callback_id:
        try:
            await api.answer_callback(callback_id)
        except MaxAPIError:
            logger.debug("Не удалось подтвердить callback MAX для бота %s", bot_config.id)

    if action == "my_subscriptions" or action.startswith(("cancel_sub:", "resume_sub:")):
        await _show_subscriptions(send, bot_config, None, action, max_user_id=user["user_id"])
        return
    lead = await get_lead(bot_config.id, user["user_id"])
    if action not in {"start", "agree", "tariffs"} and not action.startswith(
        ("tariff:", "buy:", "manual_invoice:")
    ):
        return

    db_tariffs = await list_tariffs_by_bot_id(bot_config.id)
    raw_funnel = bot_config.funnel_schema
    funnel = parse_stored_funnel_schema(hydrate_funnel_tariffs(raw_funnel, db_tariffs)) if raw_funnel else None
    start_node = _get_start_node(funnel)
    checkout = _get_payment_node(funnel)
    legal_rows = _legal_rows(bot_config, funnel)
    if action in {"start", "agree"}:
        start_step = "node_start" if isinstance(getattr(funnel, "nodes", None), dict) else "start"
        lead = await _start_lead(
            bot_config.id, user, agreed=action == "agree" or not legal_rows, start_step=start_step
        )
        if not lead:
            return
    if not lead or (legal_rows and not lead.agreed_to_tos):
        settings = getattr(funnel, "global_settings", None)
        await send(
            _plain_text(getattr(settings, "agreement_text", None))
            or "Для продолжения ознакомьтесь с документами и подтвердите согласие.",
            legal_rows + [[_callback("Согласен", "agree")]],
        )
        return
    if action in {"start", "agree"}:
        await send(
            _node_text(start_node) or "Добро пожаловать!",
            _welcome_rows(
                start_node,
                checkout,
                show_subscriptions=await _has_subscription_view(bot_config, user["user_id"]),
            ),
            photo_node=start_node,
        )
        if start_node and raw_funnel:
            await create_reminder(bot_id=bot_config.id, lead_id=lead.id, step_just_sent=start_step)
        return
    if action.startswith("manual_invoice:"):
        payment = await get_client_payment(action.partition(":")[2])
        if not payment or payment.bot_id != bot_config.id or payment.lead_id != lead.id:
            await send("Этот счёт больше недоступен. Попросите владельца выставить новый.")
            return
        try:
            await _verify_delivery(bot_config, payment.tariff_snapshot, http_session)
        except ValueError:
            await send("Сейчас бот не может выдать содержимое тарифа. Обратитесь к владельцу бота.")
            return
        await _send_payment(send, bot_config, lead, payment, http_session)
        return

    tariffs = list(getattr(checkout, "tariffs", None) or [])
    if not tariffs:
        tariffs = [
            TariffSchema.model_validate(_extract_tariff_dict(tariff))
            for tariff in db_tariffs
            if tariff.is_active
        ]
    if action == "tariffs":
        if not tariffs:
            await send("Тарифы ещё не настроены. Обратитесь к владельцу бота.")
        elif len(tariffs) == 1:
            await _show_tariff(send, checkout, tariffs[0])
        else:
            await _send_choices(
                send,
                _plain_text(getattr(checkout, "tariff_selection_text", None)) or "Выберите тариф",
                [[_callback(f"{tariff.name} · {_price(tariff.price)}", f"tariff:{tariff.id}")] for tariff in tariffs],
            )
        return
    command, _, tariff_id = action.partition(":")
    tariff = next((item for item in tariffs if item.id == tariff_id), None)
    if tariff is None:
        await send("Тариф больше недоступен.")
    elif command == "tariff":
        await _show_tariff(send, checkout, tariff)
    elif (tariff.sales_mode or getattr(checkout, "payment_mode", "auto")) in {"manual", "application"}:
        await _show_tariff(send, checkout, tariff)
    elif message_id or callback_id:
        await _create_invoice(send, bot_config, lead, tariff, message_id or callback_id, http_session)
